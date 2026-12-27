"""План, инструмент и решения Toolpath Planner -> программы установок."""

import math
from dataclasses import dataclass

from milling_agent.cam import toolpath as tp
from milling_agent.cam.bolts import (
    MIN_FLOOR,
    counterbore_depth,
    head_of,
    in_corners,
    in_disc,
)
from milling_agent.cam.shapes import points, polygon, turn, with_start
from milling_agent.core.machine import Machine
from milling_agent.core.plan import BoltGroup, PlanDraft
from milling_agent.core.plan_check import COARSE_PITCH
from milling_agent.core.program import Drill, Line, Operation, SetupProgram
from milling_agent.core.stock import Size, Stock
from milling_agent.core.strategy import Fixture, Frame, Shape, Strategy, ToolpathDraft
from milling_agent.core.tool_choice import Step, steps_of
from milling_agent.core.tools import Tool

RELIEF_GAP = 1.0  # плита ниже самой глубокой точки инструмента
INSET = 2.0  # опора не доходит до линии реза
MILLING = {"pocket_milling", "contour_milling", "counterboring", "slot_milling"}
FIXTURE_PROGRAM = 1010


class BuildError(ValueError):
    """Решения агента нельзя превратить в траектории. Текст уходит агенту."""


@dataclass(frozen=True)
class Job:
    """Всё об одной установке, от Z0 этой установки."""

    frame: Frame
    fixture: Fixture | None
    top: float
    """Верх материала: припуск этой стороны или 0."""
    bottom: float
    """Низ материала в начале установки."""


def jobs_of(plan: PlanDraft, draft: ToolpathDraft, thickness: float) -> dict[int, Job]:
    frames = {f.setup: f for f in draft.frames}
    fixtures = {f.setup: f for f in draft.fixtures}
    numbers = {s.number for s in plan.setups}
    on_plate = {s.number for s in plan.setups if s.preparation}
    if set(frames) != numbers or len(frames) != len(draft.frames):
        raise BuildError("frames: нужна ровно одна запись на каждую установку")
    if set(fixtures) != on_plate or len(fixtures) != len(draft.fixtures):
        raise BuildError("fixtures: нужна ровно одна запись на каждую установку с плитой")
    allowance = {"top": plan.stock.top_mm, "bottom": plan.stock.bottom_mm}
    result = {}
    for setup in plan.setups:
        frame = frames[setup.number]
        if (frame.up == "top") != (frame.turned_about == "none"):
            raise BuildError(
                f"установка {setup.number}: сверху {frame.up}, а поворот {frame.turned_about}"
            )
        down = "bottom" if frame.up == "top" else "top"
        result[setup.number] = Job(
            frame, fixtures.get(setup.number), allowance[frame.up], -thickness - allowance[down]
        )
        if any(op.kind == "face_milling" for op in setup.operations):
            allowance[frame.up] = 0.0
    return result


@dataclass
class Builder:
    plan: PlanDraft
    draft: ToolpathDraft
    tools: dict[str, Tool]
    """Инструмент по номеру операции."""
    machine: Machine
    size: Size
    stock: Stock

    def __post_init__(self) -> None:
        self.shapes = {s.name: s for s in self.draft.geometry}
        self.jobs = jobs_of(self.plan, self.draft, self.size.z)
        plate = self.machine.fixture_plate_mm
        if wrong := [f.plate_z_mm for f in self.draft.fixtures if f.plate_z_mm != plate]:
            raise BuildError(f"plate_z_mm {wrong[0]:g}, а плита на станке всегда {plate:g} мм")
        self.steps = steps_of(self.plan)
        self.choices = {o.step: o for o in self.draft.operations}
        expected = {s.key for s in self.steps}
        if set(self.choices) != expected or len(self.choices) != len(self.draft.operations):
            missing = ", ".join(sorted(expected - set(self.choices))) or "нет"
            extra = ", ".join(sorted(set(self.choices) - expected)) or "нет"
            raise BuildError(f"operations: не хватает {missing}; лишние {extra}")
        self.bolts = {b.name: (s.number, b) for s in self.plan.setups for b in s.bolts}
        self.spots = {name: self._spots(setup, b) for name, (setup, b) in self.bolts.items()}

    # --- болты -------------------------------------------------------------------

    def _spots(self, setup: int, bolt: BoltGroup) -> list[tp.Point]:
        """Места болтов на виде сверху."""
        try:
            if bolt.place == "part_holes":
                return points(self._shape(bolt).positions)
            rough = [
                s for s in self.steps
                if s.setup == setup and not s.preparation and s.operation.stage == "rough"
            ]  # fmt: skip
            if bolt.place == "offcut_corners":
                contour = next(s for s in self.shapes.values() if s.shape == "contour")
                cuts = [s for s in rough if s.operation.kind == "contour_milling"
                        and contour.name in s.operation.features]  # fmt: skip
                if not cuts:
                    raise BuildError("в этой установке нет чернового контура, углы не отрезаются")
                kerf = self._kerf(cuts[0])
                return in_corners(
                    polygon(contour),
                    self.stock.size,
                    kerf,
                    max([kerf, *(s.width_mm for s in self.shapes.values())]),
                    bolt.thread_mm,
                    bolt.count,
                )
            hole = self._shape(bolt)
            cuts = [s for s in rough if s.operation.kind == "pocket_milling"
                    and hole.name in s.operation.features]  # fmt: skip
            if not cuts or not self.active(setup, cuts[0].index, "offcut_disc", hole.name):
                raise BuildError(f"диск из «{hole.name}» не вырезается, пока стоят эти болты")
            disc = self.choices[cuts[0].key].diameter_mm - 2 * self.tools[cuts[0].key].diameter
            return in_disc(points(hole.positions)[0], disc, bolt.thread_mm, bolt.count)
        except ValueError as error:
            raise BuildError(f"болты «{bolt.name}»: {error}") from None

    def _shape(self, bolt: BoltGroup) -> Shape:
        shape = self.shapes.get(bolt.feature or "")
        if shape is None or shape.shape != "hole":
            raise BuildError(f"нет отверстия «{bolt.feature}»")
        return shape

    def _kerf(self, step: Step) -> float:
        """Ширина реза от готового контура, вместе с припуском."""
        return self.tools[step.key].diameter + self.choices[step.key].leave_mm

    def active(self, setup: int, index: int, place: str, feature: str | None = None) -> bool:
        """Стоят ли на этой операции болты такого вида."""
        return any(
            number == setup and b.place == place and (feature is None or b.feature == feature)
            and b.first_operation <= index <= b.last_operation
            for number, b in self.bolts.values()
        )  # fmt: skip

    def where(self, names: list[str], turned: str) -> list[tp.Point]:
        """Координаты элементов и болтов в системе установки: деталь может быть перевёрнута."""
        found = [self.spots[n] if n in self.spots else points(self.shapes[n].positions)
                 for n in names]  # fmt: skip
        return [turn(q, turned) for group in found for q in group]

    def programs(self) -> dict[int, SetupProgram]:
        """Номер программы и программа. Программа плиты идёт перед своей установкой."""
        errors: list[str] = []
        built: dict[str, Operation] = {}
        for step in sorted(self.steps, key=lambda s: s.preparation):  # плита зависит от установки
            try:
                built[step.key] = self._operation(step, built)
            except ValueError as error:
                errors.append(f"{step.key} {step.operation.name}: {error}")
        if errors:
            raise BuildError("\n- ".join(errors))
        self._built = built
        result: dict[int, SetupProgram] = {}
        offset = 54
        for setup in self.plan.setups:
            for preparation in (True, False):
                chosen = [
                    s for s in self.steps
                    if s.setup == setup.number and s.preparation == preparation
                ]  # fmt: skip
                if not chosen:
                    continue
                number = (FIXTURE_PROGRAM if preparation else 1000) + setup.number
                title = "FIXTURE PLATE" if preparation else "SETUP"
                result[number] = SetupProgram(
                    number=number,
                    name=f"{title} {setup.number}",
                    work_offset=offset,
                    safe_z=tp.SAFE_Z,
                    operations=tuple(built[s.key] for s in chosen),
                )
                offset += 1
        return result

    def _operation(self, step: Step, built: dict[str, Operation]) -> Operation:
        choice, tool = self.choices[step.key], self.tools[step.key]
        if not step.preparation:
            extra = set(choice.features) - set(step.operation.features)
            if extra:
                raise BuildError(f"элементов {sorted(extra)} нет в этой операции плана")
            wanted = {n for n in step.operation.features if n in self.shapes or n in self.spots}
            if step.operation.kind == "chamfering" and not wanted:
                raise BuildError("в плане не названы отверстия, у которых снимается фаска")
            if lost := wanted - set(choice.features):
                raise BuildError(f"не хватает элементов {sorted(lost)}")
        if step.operation.stage != "rough" and choice.leave_mm:
            raise BuildError("это последняя обработка, а leave_mm не ноль")
        unknown = [n for n in choice.features if n not in self.shapes and n not in self.spots]
        if unknown:
            raise BuildError(f"нет геометрии для {unknown}")
        operation = (
            self._plate(step, choice, tool, built)
            if step.preparation
            else self._part(step, choice, tool)
        )
        stop = step.operation.stop_after
        return operation.model_copy(update={"name": step.operation.name, "stop_after": stop})

    # --- деталь ------------------------------------------------------------------

    def _part(self, step: Step, choice: Strategy, tool: Tool) -> Operation:
        job, op = self.jobs[step.setup], step.operation
        if groups := [n for n in choice.features if n in self.spots]:
            if len(groups) != len(choice.features):
                raise BuildError("отверстия под болты делаются отдельной операцией")
            return self._bolt_holes(step, choice, tool, job)
        shapes = [self.shapes[n] for n in choice.features]
        for shape in shapes:
            if shape.side not in ("through", job.frame.up):
                raise BuildError(f"«{shape.name}» с другой стороны детали")
        kinds = {s.shape for s in shapes}
        if not shapes:
            raise BuildError("не указаны элементы")
        name = op.name
        stock = (self.stock.size.x, self.stock.size.y)
        if op.kind == "face_milling":
            levels = [z + choice.leave_mm for z in self._levels(job.top, choice, tool)]
            return tp.face(tool, self.machine, size=stock, levels=levels, name=name)
        if kinds == {"hole"}:
            return self._holes(step, choice, tool, job)
        if len(shapes) != 1:
            raise BuildError("контур и пазы обрабатываются отдельными операциями")
        bottom = job.bottom - choice.breakthrough_mm
        down = self._step_down(choice, tool)
        lead = stock[0] / 2 + tool.radius + 5
        if kinds == {"contour"}:
            corners = [turn(q, job.frame.turned_about) for q in polygon(shapes[0])]
            contour = with_start(sorted(corners, key=lambda q: -math.atan2(q[1], q[0])))
            if op.stage == "finish":
                self._reaches(tool, -bottom)
                return tp.contour_finish(
                    tool, self.machine, polygon=contour, lead_x=lead, bottom=bottom, name=name
                )
            return tp.contour_rough(
                tool, self.machine, polygon=contour, stock=stock, lead_x=lead, top=0,
                bottom=bottom, max_ap=down, allowance=choice.leave_mm, name=name,
                cutout=self.active(step.setup, step.index, "offcut_corners"),
            )  # fmt: skip
        if kinds == {"end_slots"}:
            shape = shapes[0]
            return tp.open_slot(
                tool, self.machine, mouth=lead, arc_center=self.size.x / 2 - shape.end_distance_mm,
                width=shape.width_mm, top=0, bottom=bottom, max_ap=down, name=name,
                leave=choice.leave_mm, walls_only=op.stage == "finish",
                compensate=op.stage != "rough",
            )  # fmt: skip
        raise BuildError(f"{op.kind} для {sorted(kinds)} не поддерживается")

    def _bolt_holes(self, step: Step, choice: Strategy, tool: Tool, job: Job) -> Operation:
        """Отверстия в заготовке под болты: диаметры и глубины по стандарту на винт."""
        op, name = step.operation, step.operation.name
        groups = [self.bolts[n] for n in choice.features]
        where = self.where(choice.features, job.frame.turned_about)
        threads = {b.thread_mm for _, b in groups}
        if len(threads) != 1:
            raise BuildError("болты разного размера делаются разными операциями")
        thread = threads.pop()
        head = head_of(thread)
        for number, b in groups:
            if b.place == "part_holes":
                raise BuildError(f"«{b.name}» стоят в отверстиях детали, сверлить нечего")
            if number <= step.setup or self.jobs[number].frame.up != job.frame.up:
                raise BuildError(f"«{b.name}»: отверстия нужны до установки на плиту и с той же "
                                 "стороны, которая потом будет сверху")  # fmt: skip
        faced = any(
            s.setup == step.setup and not s.preparation and s.index < step.index
            and s.operation.kind == "face_milling" for s in self.steps
        )  # fmt: skip
        top = 0.0 if faced else job.top
        if op.kind == "counterboring":
            depth = counterbore_depth(thread)
            if self.size.z - depth < MIN_FLOOR:
                raise BuildError(f"под головкой M{thread:g} остаётся меньше {MIN_FLOOR:g} мм")
            self._reaches(tool, depth + top)
            return tp.join(
                [
                    tp.circular_pocket(
                        tool, self.machine, center=q, diameter=head.counterbore, top=top,
                        bottom=-depth, max_ap=self._step_down(choice, tool),
                        helix_pitch=min(1.5, 0.1 * tool.diameter), name=name,
                    )
                    for q in where
                ]
            )  # fmt: skip
        if op.kind not in ("drilling", "spot_drilling"):
            raise BuildError(f"{op.kind} для болтов не нужна")
        if op.kind == "drilling":
            if not thread + 0.4 <= tool.diameter <= thread + 2:
                raise BuildError(f"под M{thread:g} нужно сверло D{head.clearance:g}")
            bottom = job.bottom - max(choice.breakthrough_mm, 1) - tool.tip_length
        else:
            bottom = top - (choice.depth_mm or 2)
        self._reaches(tool, top - bottom)
        return tp.holes(tool, self.machine, points=where, z_bottom=bottom, name=name)

    def _levels(self, top: float, choice: Strategy, tool: Tool) -> list[float]:
        if top <= choice.leave_mm:
            return [0.0]
        return tp.depth_levels(top - choice.leave_mm, 0.0, self._step_down(choice, tool))

    def _step_down(self, choice: Strategy, tool: Tool) -> float:
        limit = tool.max_ap or 0.0
        if choice.step_down_mm <= 0:
            raise BuildError("step_down_mm должен быть больше нуля")
        if choice.step_down_mm > limit + 1e-9:
            raise BuildError(f"проход {choice.step_down_mm:g} глубже допустимого {limit:g}")
        return choice.step_down_mm

    @staticmethod
    def _reaches(tool: Tool, depth: float) -> None:
        if tool.cutting_length is not None and depth > tool.cutting_length + 1e-6:
            raise BuildError(f"глубина {depth:.1f} больше длины {tool.cutting_length:g}")

    def _holes(self, step: Step, choice: Strategy, tool: Tool, job: Job) -> Operation:
        op, name = step.operation, step.operation.name
        where = self.where(choice.features, job.frame.turned_about)
        if op.kind == "chamfering":
            circles = [
                (q, self.shapes[n].diameter_mm + 2 * choice.chamfer_mm)
                for n in choice.features
                for q in self.where([n], job.frame.turned_about)
            ]
            if choice.chamfer_mm <= 0:
                raise BuildError("для фаски нужен chamfer_mm")
            return tp.chamfer_holes(
                tool, self.machine, circles=circles, tip_depth=min(2.0, tool.radius / 2), name=name
            )
        through = not choice.depth_mm
        bottom = job.bottom - choice.breakthrough_mm if through else -choice.depth_mm
        if op.kind in MILLING:
            wanted = {self.shapes[n].diameter_mm for n in choice.features}
            if op.stage != "rough" and wanted != {choice.diameter_mm}:
                raise BuildError(f"последняя обработка: нужен D{sorted(wanted)}")
            if op.stage == "finish":
                self._reaches(tool, -bottom)
                return tp.join(
                    [tp.round_wall(tool, self.machine, center=q, diameter=choice.diameter_mm,
                                   bottom=bottom, name=name) for q in where]
                )  # fmt: skip
            if any(self.active(step.setup, step.index, "offcut_disc", n) for n in choice.features):
                self._reaches(tool, -bottom)
                return tp.join(
                    [tp.trepan(tool, self.machine, center=q, diameter=choice.diameter_mm,
                               bottom=bottom, pitch=min(3.0, self._step_down(choice, tool)),
                               name=name) for q in where]
                )  # fmt: skip
            return self._pockets(choice, tool, where, bottom, name, op.stage != "rough")
        exact = {self.shapes[n].diameter_mm for n in choice.features}
        sized = op.kind in ("reaming", "boring", "tapping") and op.stage != "rough"
        if sized and exact != {tool.diameter}:
            raise BuildError(f"инструмент D{tool.diameter:g}, а размер {sorted(exact)}")
        cycle = {"reaming": "bore", "boring": "bore", "tapping": "tap"}.get(op.kind, "drill")
        if op.kind == "drilling":
            bottom -= tool.tip_length  # полный диаметр до заданной глубины
        self._reaches(tool, -bottom)
        return tp.holes(
            tool, self.machine, points=where, z_bottom=bottom, name=name,
            cycle=cycle,  # type: ignore[arg-type]
        )  # fmt: skip

    def _pockets(
        self,
        choice: Strategy,
        tool: Tool,
        where: list[tp.Point],
        bottom: float,
        name: str,
        compensate: bool,
    ) -> Operation:
        if choice.diameter_mm <= 0:
            raise BuildError("для круглой выемки нужен diameter_mm")
        limits = {self.shapes[n].diameter_mm for n in choice.features}
        if choice.diameter_mm > min(limits) + 1e-6:
            raise BuildError(f"диаметр {choice.diameter_mm:g} больше размера {min(limits):g}")
        self._reaches(tool, -bottom)
        return tp.join(
            [
                tp.circular_pocket(
                    tool, self.machine, center=q, diameter=choice.diameter_mm, top=0,
                    bottom=bottom, max_ap=self._step_down(choice, tool),
                    helix_pitch=min(1.5, 0.1 * tool.diameter), name=name,
                    compensate=compensate,
                )
                for q in where
            ]
        )  # fmt: skip

    # --- плита-приспособление ------------------------------------------------------

    def _plate(
        self, step: Step, choice: Strategy, tool: Tool, built: dict[str, Operation]
    ) -> Operation:
        job, op = self.jobs[step.setup], step.operation
        assert job.fixture is not None
        plate, turned = job.fixture, job.frame.turned_about
        contour = next((s for s in self.shapes.values() if s.shape == "contour"), None)
        if op.kind == "face_milling":
            if contour is None:
                raise BuildError("нужен контур детали, чтобы знать размер площадки")
            area = (
                max(self.size.x + 10, self.stock.size.x),
                max(self.size.y + 10, self.stock.size.y),
            )
            return tp.plate_face(
                tool, self.machine, area=area, plate_y=plate.plate_y_mm, level=0, name=op.name
            )
        shapes = [self.shapes[n] for n in choice.features if n in self.shapes]
        if op.kind in MILLING and any(s.shape in ("contour", "end_slots") for s in shapes):
            return self._relief(step, choice, tool, shapes, built)
        if not choice.features or any(s.shape != "hole" for s in shapes):
            raise BuildError("укажите болты или отверстия, под которыми работать")
        if op.kind in MILLING:
            return self._hole_relief(step, choice, tool, built)
        thickness = plate.plate_z_mm - plate.face_off_mm
        depth = self._plate_depth(step, choice, tool)
        cycle = {"reaming": "bore", "boring": "bore", "tapping": "tap"}.get(op.kind, "drill")
        parts = []
        for feature in choice.features:
            begin = self._relief_under(step.setup, feature, built)
            bottom = -begin - depth
            if op.kind == "drilling":
                bottom -= tool.tip_length
                if bottom < -thickness + 1:
                    raise BuildError("глухое отверстие проходит плиту насквозь")
            # Понижение шире инструмента, поэтому длина нужна только от его дна.
            self._reaches(tool, -bottom - begin)
            parts.append(
                tp.holes(
                    tool, self.machine, points=self.where([feature], turned), z_bottom=bottom,
                    name=op.name, cycle=cycle,  # type: ignore[arg-type]
                )
            )  # fmt: skip
        return tp.join(parts)

    def _plate_depth(self, step: Step, choice: Strategy, tool: Tool) -> float:
        """Правило 14: резьба на 1,5 диаметра болта, отверстие под неё на 2 диаметра."""
        kind = step.operation.kind
        threads = {self.bolts[n][1].thread_mm for n in choice.features if n in self.bolts}
        if not threads:
            if not choice.depth_mm:
                raise BuildError("отверстия в плите глухие, нужен depth_mm")
            return choice.depth_mm
        if kind == "spot_drilling":
            return choice.depth_mm or 2.0
        if len(threads) != 1 or any(n not in self.bolts for n in choice.features):
            raise BuildError("резьбы разного размера делаются разными операциями")
        thread = threads.pop()
        if kind == "tapping":
            if tool.diameter != thread:
                raise BuildError(f"метчик M{tool.diameter:g}, а болты M{thread:g}")
            return 1.5 * thread
        if kind == "drilling":
            pitch = COARSE_PITCH[int(thread)]
            if abs(tool.diameter - (thread - pitch)) > 0.3:
                raise BuildError(f"под резьбу M{thread:g} нужно сверло D{thread - pitch:g}")
            return 2 * thread
        raise BuildError(f"{kind} для болтов не нужна")

    def bolt_fits(self, feature: str, bolt: float) -> bool:
        """Проходит ли болт через отверстие детали. У резьбы свободен только внутренний диаметр."""
        pitch = max(
            (s.operation.tool.thread_pitch_mm or 0.0 for s in self.steps
             if s.operation.kind == "tapping" and feature in s.operation.features), default=0.0,
        )  # fmt: skip
        return self.shapes[feature].diameter_mm - 1.0825 * pitch >= bolt + 0.5

    # --- понижения в плите под сквозной обработкой ---------------------------------

    def _exit(self, setup: int, feature: str, built: dict[str, Operation]) -> float:
        """Насколько ниже детали выходит инструмент, который обрабатывает этот элемент."""
        lowest = 0.0
        for step in self.steps:
            if (
                step.setup != setup
                or step.preparation
                or step.key not in built
                or feature not in self.choices[step.key].features
            ):
                continue
            for m in built[step.key].moves:
                z = m.z_bottom if isinstance(m, Drill) else m.z
                lowest = min(lowest, z if z is not None else 0.0)
        return max(0.0, -lowest - self.size.z)

    def _relief_under(self, setup: int, name: str, built: dict[str, Operation]) -> float:
        """Глубина понижения над болтом в отверстии детали: резьба начинается от его дна."""
        if name not in self.bolts or self.bolts[name][1].place != "part_holes":
            return 0.0
        feature = self.bolts[name][1].feature or ""
        return self._relief_depth(setup, feature, built)

    def relief_under(self, setup: int, name: str) -> float:
        """То же после programs(): для документа обработки."""
        return self._relief_under(setup, name, self._built)

    def _relief_depth(self, setup: int, feature: str, built: dict[str, Operation]) -> float:
        below = self._exit(setup, feature, built)
        return math.ceil(2 * (below + RELIEF_GAP)) / 2 if below > 0 else 0.0

    def _hole_relief(
        self, step: Step, choice: Strategy, tool: Tool, built: dict[str, Operation]
    ) -> Operation:
        job = self.jobs[step.setup]
        parts = []
        for name in choice.features:
            if name in self.spots:
                raise BuildError(f"под болтами «{name}» понижение не нужно")
            depth = self._relief_depth(step.setup, name, built)
            if not depth:
                raise BuildError(f"«{name}» на плите насквозь не обрабатывается, понижение лишнее")
            size = self.shapes[name].diameter_mm
            inner = 0.0
            for s in self.steps:
                if (
                    s.setup == step.setup
                    and not s.preparation
                    and s.operation.kind == "pocket_milling"
                    and s.operation.stage == "rough"
                    and name in s.operation.features
                    and self.active(s.setup, s.index, "offcut_disc", name)
                ):
                    cut = self.choices[s.key].diameter_mm / 2 - self.tools[s.key].diameter
                    inner = cut - RELIEF_GAP
            outer = size / 2 + RELIEF_GAP if inner else max(size / 2 + 1, 0.65 * tool.diameter)
            if depth > (tool.max_ap or 0):
                raise BuildError(f"понижение {depth:g} глубже прохода {tool.max_ap}")
            parts += [
                tp.ring_relief(
                    tool, self.machine, center=q, inner=inner, outer=outer, depth=depth,
                    name=step.operation.name,
                )
                for q in self.where([name], job.frame.turned_about)
            ]  # fmt: skip
        return tp.join(parts)

    def _relief(
        self, step: Step, choice: Strategy, tool: Tool, shapes: list[Shape],
        built: dict[str, Operation],
    ) -> Operation:  # fmt: skip
        job, op = self.jobs[step.setup], step.operation
        assert job.fixture is not None
        plate, turned = job.fixture, job.frame.turned_about
        contours = [s for s in shapes if s.shape == "contour"]
        if len(contours) != 1:
            raise BuildError("для понижения нужен контур")
        # Числа агента необязательны: по готовым программам их посчитает код.
        inset = choice.inset_mm or INSET
        depth = choice.depth_mm or max(
            self._relief_depth(step.setup, s.name, built) for s in shapes
        )
        if not depth:
            raise BuildError("контур и пазы на этой плите не обрабатываются")
        if depth > (tool.max_ap or 0):
            raise BuildError(f"понижение {depth:g} глубже прохода {tool.max_ap}")
        corners = [turn(q, turned) for q in polygon(contours[0])]
        corners.sort(key=lambda q: -math.atan2(q[1], q[0]))
        reach = self._reach_below_part(step.setup, built)
        slots = [s for s in shapes if s.shape == "end_slots"]
        cuts = [
            s for s in self.steps
            if s.setup == step.setup and not s.preparation and s.operation.stage == "rough"
            and s.operation.kind == "contour_milling"
            and contours[0].name in s.operation.features
            and self.active(s.setup, s.index, "offcut_corners")
        ]  # fmt: skip
        if cuts:
            widest = max([self.tools[cuts[0].key].diameter, *(s.width_mm for s in slots)])
            return tp.contour_channel(
                tool, self.machine, contour=corners, inset=inset, kerf=self._kerf(cuts[0]),
                reach_x=reach + 2, mouth=widest + 2 * INSET,
                slot_center=self.size.x / 2 - slots[0].end_distance_mm if slots else None,
                depth=depth, name=op.name,
            )  # fmt: skip
        parts = [
            tp.plate_relief(
                tool, self.machine, support=tp.offset_polygon(corners, -inset),
                reach_x=reach + 2, plate_y=plate.plate_y_mm, depth=depth, name=op.name,
            )
        ]  # fmt: skip
        for shape in shapes:
            if shape.shape != "end_slots":
                continue
            width = choice.slot_width_mm or shape.width_mm + 2 * INSET
            if width <= shape.width_mm:
                raise BuildError(f"понижение под пазом должно быть шире {shape.width_mm:g}")
            parts.append(
                tp.open_slot(
                    tool, self.machine, mouth=reach + 2 - tool.radius,
                    arc_center=self.size.x / 2 - shape.end_distance_mm,
                    width=width, top=0, bottom=-depth,
                    max_ap=depth, name=op.name,
                )
            )  # fmt: skip
        return tp.join(parts)

    def _reach_below_part(self, setup: int, built: dict[str, Operation]) -> float:
        """Докуда по X доходит инструмент этой установки ниже опорной плоскости."""
        reach = self.size.x / 2
        for step in self.steps:
            if step.setup != setup or step.preparation or step.key not in built:
                continue
            x, z = 0.0, tp.SAFE_Z
            for move in built[step.key].moves:
                if hasattr(move, "x") and move.x is not None:
                    x = move.x
                if hasattr(move, "z") and move.z is not None:
                    z = move.z
                if z < -self.size.z and (isinstance(move, Line) or hasattr(move, "x")):
                    reach = max(reach, abs(x) + self.tools[step.key].radius)
        return reach
