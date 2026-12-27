"""Чтение G-кода. Намеренно не использует код постпроцессора: иначе он проверял бы сам себя."""

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass

_WORD = re.compile(r"([A-Z])(-?(?:\d+\.?\d*|\.\d+))")
_KNOWN_G = {0, 1, 2, 3, 17, 21, 28, 40, 41, 43, 49, *range(54, 60), 80, 81, 83, 84, 85, 90, 91, 98}
_KNOWN_M = {0, 1, 3, 5, 6, 8, 9, 30}


class GCodeError(ValueError):
    pass


@dataclass(frozen=True)
class Segment:
    """Прямой отрезок пути. Дуги разбиты на хорды."""

    line: int
    tool: int
    rapid: bool
    start: tuple[float, float, float]
    end: tuple[float, float, float]
    feed: float
    compensated: bool = False
    """Включена коррекция на радиус G41."""

    @property
    def length(self) -> float:
        return math.dist(self.start, self.end)


@dataclass
class _State:
    x: float = math.nan
    y: float = math.nan
    z: float = math.nan
    feed: float = 0.0
    tool: int = 0
    motion: int = 0
    spindle: bool = False
    height: int = 0
    cycle: dict[str, float] | None = None
    initial_z: float = math.nan
    compensated: bool = False


def parse(text: str, *, chord: float = 0.02) -> list[Segment]:
    state = _State()
    result: list[Segment] = []
    ended = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"\(.*?\)", "", raw).strip()
        if not line or line == "%" or line.startswith("O"):
            continue
        compact = line.replace(" ", "")
        words = _WORD.findall(compact)
        if "".join(a + b for a, b in words) != compact:
            raise GCodeError(f"Строка {number}: не разобрано «{raw}»")
        result += _block(state, [(a, float(b)) for a, b in words], number, chord)
        ended = ended or ("M", "30") in words
    if not ended:
        raise GCodeError("Нет M30 в конце программы")
    return result


def _block(
    state: _State, words: list[tuple[str, float]], number: int, chord: float
) -> Iterator[Segment]:
    gs = [int(v) for a, v in words if a == "G"]
    ms = [int(v) for a, v in words if a == "M"]
    args = {a: v for a, v in words if a not in "GMN"}
    if unknown := (set(gs) - _KNOWN_G) | (set(ms) - _KNOWN_M):
        raise GCodeError(f"Строка {number}: неизвестные коды {sorted(unknown)}")
    if state.compensated and (ms or {0, 28, 43, 81, 83, 84, 85} & set(gs)):
        raise GCodeError(f"Строка {number}: не выключена коррекция на радиус")
    if 41 in gs:
        if int(args.get("D", 0)) != state.tool:
            raise GCodeError(f"Строка {number}: корректор D не от этого инструмента")
        if state.motion != 1 and 1 not in gs or {2, 3} & set(gs) or not {"X", "Y"} & args.keys():
            raise GCodeError(f"Строка {number}: G41 включается только на прямом рабочем ходу")
        state.compensated = True
    if 40 in gs:
        state.compensated = False
    if 6 in ms:
        if state.spindle:
            raise GCodeError(f"Строка {number}: смена инструмента при вращении шпинделя")
        state.tool, state.height, state.z = int(args["T"]), 0, math.nan
        return
    if 0 in ms and state.spindle:
        raise GCodeError(f"Строка {number}: остановка M00 при вращении шпинделя")
    if 3 in ms:
        state.spindle = True
    if 5 in ms:
        state.spindle = False
    if 28 in gs:
        state.cycle = None
        if 0 in gs:
            state.motion = 0
        for axis in {"X", "Y", "Z"} & args.keys():  # после возврата в ноль станка
            setattr(state, axis.lower(), math.nan)
        return
    if 80 in gs:
        state.cycle = None
    for g in gs:
        if g in (0, 1, 2, 3):
            state.motion, state.cycle = g, None
    state.feed = args.get("F", state.feed)
    if 43 in gs:
        if int(args["H"]) != state.tool:
            raise GCodeError(f"Строка {number}: корректор H не от этого инструмента")
        state.height = state.tool
        state.z = args["Z"]
        return
    cycles = [g for g in gs if g in (81, 83, 84, 85)]
    if cycles:
        state.cycle = {"Z": args["Z"], "R": args["R"], "G": cycles[0]}
        state.initial_z = state.z
    if not {"X", "Y", "Z", "I", "J"} & args.keys():
        return
    if state.cycle is not None:
        yield from _drill(state, args, number)
        return
    start = (state.x, state.y, state.z)
    end = (args.get("X", state.x), args.get("Y", state.y), args.get("Z", state.z))
    state.x, state.y, state.z = end
    if any(math.isnan(v) for v in (*start, *end)):
        if state.motion != 0:
            raise GCodeError(f"Строка {number}: рабочий ход из неизвестной точки")
        return
    if state.motion != 0:
        _ready(state, number)
    points = [start, end]
    if state.motion in (2, 3):
        points = _arc(start, end, args.get("I", 0), args.get("J", 0), state.motion == 2, chord)
    for a, b in zip(points, points[1:], strict=False):
        yield Segment(number, state.tool, state.motion == 0, a, b, state.feed, state.compensated)


def _ready(state: _State, number: int) -> None:
    if not state.spindle or not state.height or state.feed <= 0:
        raise GCodeError(f"Строка {number}: резание без шпинделя, коррекции длины или подачи")


def _drill(state: _State, args: dict[str, float], number: int) -> Iterator[Segment]:
    _ready(state, number)
    assert state.cycle is not None
    x, y = args.get("X", state.x), args.get("Y", state.y)
    top, r, z = state.initial_z, state.cycle["R"], state.cycle["Z"]
    slow_exit = state.cycle["G"] in (84, 85)
    path = [
        ((state.x, state.y, top), (x, y, top), True),
        ((x, y, top), (x, y, r), True),
        ((x, y, r), (x, y, z), False),
        ((x, y, z), (x, y, r), not slow_exit),
        ((x, y, r), (x, y, top), True),
    ]
    state.x, state.y, state.z = x, y, top
    for a, b, rapid in path:
        if a != b:
            yield Segment(number, state.tool, rapid, a, b, state.feed)


def _arc(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    i: float,
    j: float,
    clockwise: bool,
    chord: float,
) -> list[tuple[float, float, float]]:
    cx, cy, r = start[0] + i, start[1] + j, math.hypot(i, j)
    a0 = math.atan2(start[1] - cy, start[0] - cx)
    a1 = math.atan2(end[1] - cy, end[0] - cx)
    sweep = (a0 - a1 if clockwise else a1 - a0) % (2 * math.pi)
    if math.dist(start[:2], end[:2]) < 1e-6:
        sweep = 2 * math.pi
    step = 2 * math.acos(max(0.0, 1 - chord / r)) if r > chord else math.pi / 4
    n = max(2, math.ceil(sweep / step))
    sign = -1 if clockwise else 1
    points = [start]
    for k in range(1, n):
        a = a0 + sign * sweep * k / n
        z = start[2] + (end[2] - start[2]) * k / n
        points.append((cx + r * math.cos(a), cy + r * math.sin(a), z))
    return [*points, end]
