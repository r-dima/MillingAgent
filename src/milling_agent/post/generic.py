"""Учебный постпроцессор: простой G-код без привязки к станку.

Только общепринятые коды. Номеров кадров нет, каждое движение - отдельная строка. Для реального
станка нужен постпроцессор под его стойку.
"""

import math

from milling_agent.core.machine import Machine
from milling_agent.core.program import Arc, Drill, Line, Operation, Rapid, SetupProgram
from milling_agent.post import PostError

CYCLES = {"drill": "G81", "peck": "G83", "tap": "G84", "bore": "G85"}
SAME = 5e-5  # координаты ближе этого считаются одинаковыми
ARC_TOLERANCE = 0.01


def create(machine: Machine) -> "GenericPost":
    return GenericPost(machine)


def number(value: float) -> str:
    text = f"{value:.3f}".rstrip("0")
    return "0." if text in ("0.", "-0.") else text


class GenericPost:
    def __init__(self, machine: Machine) -> None:
        self.machine = machine

    def generate(self, program: SetupProgram) -> str:
        self._check(program)
        self.offset = program.work_offset
        self.lines = ["%", f"O{program.number}", f"({program.name.upper()})"]
        self.lines.append("(DEMO POST. NOT FOR A REAL MACHINE)")
        self.lines += [f"(T{n}: {name.upper()})" for n, name in self._tools(program).items()]
        self.lines.append("G21 G17 G40 G49 G80 G90")
        self.at: dict[str, float] = {}
        self.reach: dict[str, list[float]] = {"X": [], "Y": [], "Z": []}
        self.offset_on = False
        before: Operation | None = None
        for op in program.operations:
            self._start(op, before)
            for move in op.moves[1:]:
                self._move(op, move)
            if self.offset_on:
                raise PostError(f"{op.name}: коррекция на радиус не выключена")
            if self.at["Z"] < program.safe_z - SAME:
                raise PostError(f"{op.name}: операция закончилась ниже безопасной высоты")
            before = op
        self._retract(program.operations[-1])
        self.lines += ["G91 G28 X0. Y0.", "G90", "M30", "%"]
        self._check_travel()
        return "\n".join(self.lines) + "\n"

    # --- проверки -------------------------------------------------------------------

    def _check(self, program: SetupProgram) -> None:
        for op in program.operations:
            if op.rpm > self.machine.max_rpm:
                raise PostError(f"{op.name}: {op.rpm} об/мин больше {self.machine.max_rpm}")
            first = op.moves[0]
            if not isinstance(first, Rapid) or (first.z or 0) < program.safe_z - SAME:
                raise PostError(f"{op.name}: подвод ниже безопасной высоты")
            for move in op.moves:
                feed = 0 if isinstance(move, Rapid) else move.feed
                if feed > self.machine.max_feed_mm_min:
                    raise PostError(
                        f"Подача {feed:g} больше предела {self.machine.max_feed_mm_min:g}"
                    )

    @staticmethod
    def _tools(program: SetupProgram) -> dict[int, str]:
        tools: dict[int, str] = {}
        for op in program.operations:
            if tools.setdefault(op.tool_number, op.tool_name) != op.tool_name:
                raise PostError(f"T{op.tool_number}: два разных инструмента под одним номером")
        return tools

    def _check_travel(self) -> None:
        m = self.machine
        for axis, limit in (("X", m.travel_x_mm), ("Y", m.travel_y_mm), ("Z", m.travel_z_mm)):
            span = max(self.reach[axis]) - min(self.reach[axis])
            if span > limit:
                raise PostError(f"Размах по {axis} {span:g} мм больше хода {limit:g} мм")

    # --- начало и конец операции ------------------------------------------------------

    def _start(self, op: Operation, before: Operation | None) -> None:
        new_tool = before is None or before.tool_number != op.tool_number
        stop = before.stop_after if before else None
        if before and (new_tool or stop):
            self._retract(before)
        if stop:
            self.lines += ["M00", f"({stop.upper()})"]
        if new_tool:
            self.lines += ["", f"T{op.tool_number} M06 ({op.tool_name.upper()})"]
        self.lines.append(f"({op.name.upper()})")
        first = op.moves[0]
        assert isinstance(first, Rapid)
        if new_tool or stop:
            assert first.x is not None and first.y is not None and first.z is not None
            self._go(first.x, first.y, first.z)
            self.lines += [
                f"S{op.rpm} M03",
                f"G{self.offset} G00 X{number(first.x)} Y{number(first.y)}",
                f"G43 H{op.tool_number} Z{number(first.z)}",
                "M08" if op.coolant else "M09",
            ]
            return
        assert before is not None
        if op.rpm != before.rpm:
            self.lines.append(f"S{op.rpm} M03")
        if op.coolant != before.coolant:
            self.lines.append("M08" if op.coolant else "M09")
        self._rapid(first)

    def _retract(self, op: Operation) -> None:
        self.lines += ["M09"] if op.coolant else []
        self.lines += ["M05", "G91 G28 Z0.", "G90"]

    # --- движения ---------------------------------------------------------------------

    def _go(self, x: float | None, y: float | None, z: float | None) -> str:
        """Запоминает точку и возвращает слова только для осей, которые сдвинулись."""
        words = []
        for axis, value in (("X", x), ("Y", y), ("Z", z)):
            if value is None:
                continue
            if abs(self.at.get(axis, math.inf) - value) > SAME:
                words.append(f"{axis}{number(value)}")
            self.at[axis] = value
            self.reach[axis].append(value)
        return " ".join(words)

    def _move(self, op: Operation, move: Rapid | Line | Arc | Drill) -> None:
        if self.offset_on and isinstance(move, Rapid | Drill):
            raise PostError(f"{op.name}: ускоренный ход или цикл с коррекцией на радиус")
        if isinstance(move, Rapid):
            self._rapid(move)
        elif isinstance(move, Line):
            self._line(op, move)
        elif isinstance(move, Arc):
            self._arc(move)
        else:
            self._drill(op, move)

    def _rapid(self, move: Rapid) -> None:
        """Вверх - сначала Z, вниз - сначала X и Y: по диагонали фреза не ходит."""
        up = move.z is not None and move.z > self.at["Z"]
        parts = [(move.x, move.y, None), (None, None, move.z)]
        for part in reversed(parts) if up else parts:
            if words := self._go(*part):
                self.lines.append(f"G00 {words}")

    def _line(self, op: Operation, move: Line) -> None:
        sideways = any(
            v is not None and abs(self.at[a] - v) > SAME for a, v in (("X", move.x), ("Y", move.y))
        )
        words = self._go(move.x, move.y, move.z)
        code = "G01"
        if move.compensation:
            on = move.compensation == "on"
            if not sideways or on == self.offset_on:
                raise PostError(f"{op.name}: коррекцию на радиус здесь не переключить")
            self.offset_on = on
            code += f" G41 D{op.tool_number}" if on else " G40"
        if words:
            self.lines.append(f"{code} {words} F{number(move.feed)}")

    def _arc(self, move: Arc) -> None:
        cx, cy = self.at["X"] + move.i, self.at["Y"] + move.j
        r, end = math.hypot(move.i, move.j), math.hypot(move.x - cx, move.y - cy)
        if abs(r - end) > ARC_TOLERANCE:
            raise PostError(f"Радиусы дуги не совпадают: {r:.3f} и {end:.3f}")
        self._go(move.x, move.y, None)
        height = self._go(None, None, move.z)
        self.reach["X"] += [cx - r, cx + r]  # с запасом: как для полного круга
        self.reach["Y"] += [cy - r, cy + r]
        words = [f"X{number(move.x)} Y{number(move.y)}", height]
        words += [f"I{number(move.i)} J{number(move.j)} F{number(move.feed)}"]
        self.lines.append(" ".join(["G02" if move.clockwise else "G03", *filter(None, words)]))

    def _drill(self, op: Operation, move: Drill) -> None:
        if move.z_retract > self.at["Z"] + SAME:
            raise PostError(f"{op.name}: плоскость отвода выше исходной высоты цикла")
        peck = f" Q{number(move.peck)}" if move.peck is not None else ""
        cycle = (
            f"G98 {CYCLES[move.cycle]} Z{number(move.z_bottom)} R{number(move.z_retract)}{peck} "
            f"F{number(move.feed)}"
        )
        for i, (x, y) in enumerate(move.points):
            self._go(x, y, None)
            place = f"X{number(x)} Y{number(y)}"
            self.lines.append(f"{cycle} {place}" if i == 0 else place)
        self.lines.append("G80")
        self.reach["Z"].append(move.z_bottom)
