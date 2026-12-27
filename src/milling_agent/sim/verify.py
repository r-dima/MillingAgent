"""Проверка готового G-кода: снять материал по всем установкам и сравнить с чертежом."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from milling_agent.cam.bolts import SINK, WASHER, head_of
from milling_agent.cam.build import FIXTURE_PROGRAM, INSET, MILLING, Builder
from milling_agent.cam.shapes import points, polygon, turn
from milling_agent.cam.toolpath import SAFE_Z, offset_polygon
from milling_agent.core.drawing import DrawingReport
from milling_agent.core.plan import PlannedSetup
from milling_agent.core.plan_check import DENSITY
from milling_agent.core.tools import Tool
from milling_agent.sim.gcode import GCodeError, Segment, parse
from milling_agent.sim.pieces import Pieces, split
from milling_agent.sim.removal import Grid, Workpiece, simulate

Mask = NDArray[np.bool_]
CLAMP_GAP = 2.0  # зазор между прихватом и инструментом
MIN_CLAMP = 10  # ниже прихватов почти не бывает


@dataclass
class Verdict:
    problems: list[str]
    mass_kg: float
    minutes: dict[int, float]
    clamps: dict[int, int]
    """Наибольшая высота прихватов над опорой плиты, по номеру установки."""


def verify(codes: dict[int, str], builder: Builder, report: DrawingReport) -> Verdict:
    paths = {n: parse(code) for n, code in codes.items()}
    problems: list[str] = []
    for n, path in paths.items():
        for axis, travel in ((0, builder.machine.travel_x_mm), (1, builder.machine.travel_y_mm)):
            values = [p[axis] for s in path for p in (s.start, s.end)]
            if max(values) - min(values) > travel:
                problems.append(f"O{n}: ход по {'XY'[axis]} больше {travel:g} мм")

    for step in builder.steps:
        if (
            step.preparation
            or step.operation.kind not in MILLING
            or step.operation.stage == "rough"
            or set(step.operation.features) <= set(builder.bolts)  # отход, размер не важен
        ):
            continue
        tool = builder.tools[step.key].number
        if not any(s.compensated for s in paths[1000 + step.setup] if s.tool == tool):
            problems.append(f"{step.operation.name}: нет коррекции на радиус G41 D{tool}")

    size, stock = builder.size, builder.stock.size
    minutes: dict[int, float] = {}
    clamps: dict[int, int] = {}
    # Высоты обеих сторон в координатах вида сверху
    top: Grid | None = None
    bottom: Grid | None = None
    for setup in builder.plan.setups:
        number, job = 1000 + setup.number, builder.jobs[setup.number]
        tools, radii = _tools(builder, setup.number, preparation=False)
        work = Workpiece((stock.x, stock.y), top=job.top, bottom=job.bottom)
        other = bottom if job.frame.up == "top" else top
        same = top if job.frame.up == "top" else bottom
        for before in (same, other):
            if before is not None:
                through = _turn(before, job.frame.turned_about) <= -size.z + 1e-6
                work.height = np.where(through, job.bottom, work.height)
        if same is not None:
            work.height = np.minimum(work.height, _turn(same, job.frame.turned_about))
        if job.fixture:
            problems += _fixture(codes, paths, builder, setup.number, minutes, clamps)
        elif setup.holding == "vise":
            problems += _vise(paths[number], tools, stock.y, number)
        facing_down = bottom if job.frame.up == "top" else top
        under: Grid | float = -job.bottom - size.z
        if facing_down is not None:
            under = _turn(facing_down, job.frame.turned_about)
        minutes[number] = 0.0
        for index, path in enumerate(
            _by_operation(codes[number], paths[number], builder, setup), 1
        ):
            if job.fixture:
                problems += _held(work, under, builder, setup, index, "перед")
            result = simulate(work, path, tools, radii)
            problems += [f"O{number}: {p}" for p in result.problems]
            minutes[number] += result.cutting_minutes
            if job.fixture:
                problems += _held(work, under, builder, setup, index, "после")
        if not job.fixture and len(_pieces(work, under, size.z).areas) > 1:
            problems.append(f"O{number}: в тисках остаётся свободный обрезок")
        height = _turn(work.height, job.frame.turned_about)
        if job.frame.up == "top":
            top = height
        else:
            bottom = height
    blank = Workpiece((stock.x, stock.y), top=0, bottom=-size.z)
    top = np.full_like(blank.height, builder.plan.stock.top_mm) if top is None else top
    bottom = np.full_like(blank.height, builder.plan.stock.bottom_mm) if bottom is None else bottom
    thickness = np.maximum(top + size.z + bottom, 0)
    inside = (abs(blank.x) < stock.x / 2)[:, None] & (abs(blank.y) < stock.y / 2)
    thickness = np.where(inside, thickness, 0)
    if any(b.place != "part_holes" for _, b in builder.bolts.values()):
        found = split(thickness > 0.05, blank.step)
        thickness = np.where(found.labels == found.main, thickness, 0)  # обрезки снял оператор

    ideal = _ideal(builder, blank)
    near = _neighbours(ideal)
    lowest = _neighbours(_chamfered(ideal, builder, blank)).min(axis=0)
    for text, bad in (
        ("зарез", thickness < lowest - 0.05),
        ("не дорезано", thickness > near.max(axis=0) + 0.05),
    ):
        if bad.any():
            problems.append(f"{text}: {_where(bad, blank)}")
    density = DENSITY[builder.plan.stock.material_group[0]]
    mass = float(thickness.sum()) * blank.step**2 / 1e6 * density
    if report.mass_kg and abs(mass - report.mass_kg) > 0.02 * report.mass_kg:
        problems.append(f"масса детали {mass:.2f} кг, на чертеже {report.mass_kg:g}")
    return Verdict(problems, mass, minutes, clamps)


def _by_operation(
    code: str, path: list[Segment], builder: Builder, setup: PlannedSetup
) -> list[list[Segment]]:
    """Ходы каждой операции: её название стоит в G-коде перед первым ходом."""
    lines = code.splitlines()
    at = next(i for i, text in enumerate(lines) if "M06" in text)
    starts = []
    for op in setup.operations:
        at = next(
            (i for i in range(at, len(lines)) if lines[i].endswith(f"({op.name.upper()})")), -1
        )
        if at < 0:
            raise GCodeError(f"в программе нет операции {op.name}")
        starts.append(at + 1)
        at += 1
    ends = [*starts[1:], len(lines) + 1]
    return [[s for s in path if a <= s.line < b] for a, b in zip(starts, ends, strict=True)]


def _pieces(work: Workpiece, under: Grid | float, thickness: float) -> Pieces:
    solid = work.height + thickness + under > 0.05
    inside = (abs(work.x) < work.size[0] / 2)[:, None] & (abs(work.y) < work.size[1] / 2)
    return split(solid & inside, work.step)


def _held(
    work: Workpiece,
    under: Grid | float,
    builder: Builder,
    setup: PlannedSetup,
    index: int,
    when: str,
) -> list[str]:
    """Каждый кусок держат хотя бы два болта. Один болт не мешает обрезку повернуться."""
    turned = builder.jobs[setup.number].frame.turned_about
    found = _pieces(work, under, builder.size.z)
    if len(found.areas) == 0:
        return []
    x, y = np.meshgrid(work.x, work.y, indexing="ij")

    def owners(points: list[tuple[float, float]], reach: float) -> list[int]:
        result = []
        for px, py in points:
            near = found.labels[np.hypot(x - px, y - py) < reach]
            near = near[near > 0]
            if len(near):
                result.append(int(np.bincount(near).argmax()))
        return result

    bolts: list[int] = []
    for b in setup.bolts:
        if b.first_operation <= index <= b.last_operation:
            hole = builder.shapes[b.feature or ""].diameter_mm if b.place == "part_holes" else 0
            reach = max(hole, head_of(b.thread_mm).diameter) / 2 + 3
            bolts += owners(builder.where([b.name], turned), reach)
    pins: list[int] = []
    fixture = builder.jobs[setup.number].fixture
    for pin in fixture.standing if fixture else []:
        if pin.feature in builder.shapes:
            pins += owners(builder.where([pin.feature], turned), pin.diameter_mm / 2 + 3)
    problems = []
    for piece, area in found.areas.items():
        count = bolts.count(piece)
        cells = found.labels == piece
        if piece != found.main and count == 0 and when == "перед" and index > 1:
            work.height[cells] = np.minimum(work.height[cells], work.bottom)  # сняли на M00
            continue
        if count >= 2 or (count == 1 and pins.count(piece) >= 2):
            continue
        name = "деталь" if piece == found.main else "обрезок"
        problems.append(
            f"установка {setup.number}, {when} операцией {index}: {name} {area / 100:.0f} см2 "
            f"у X{x[cells].mean():.0f} Y{y[cells].mean():.0f} держат болтов: {count}, нужно от 2"
        )
    return problems


def _tools(
    builder: Builder, setup: int, *, preparation: bool
) -> tuple[dict[int, Tool], dict[int, float]]:
    tools = {
        builder.tools[s.key].number: builder.tools[s.key]
        for s in builder.steps
        if s.setup == setup and s.preparation == preparation
    }
    radii = {n: (t.diameter - (t.pitch or 0)) / 2 for n, t in tools.items() if t.kind == "tap"}
    return tools, radii


def _turn(grid: Grid, turned: str) -> Grid:
    return grid[:, ::-1] if turned == "x" else grid[::-1] if turned == "y" else grid


def _neighbours(grid: Grid) -> Grid:
    shifts = (-1, 0, 1)
    return np.stack([np.roll(grid, (i, j), (0, 1)) for i in shifts for j in shifts])


def _where(bad: Mask, work: Workpiece) -> str:
    i, j = np.nonzero(bad)
    x, y = work.x[i], work.y[j]
    return (
        f"{len(i) * work.step**2:.0f} мм2, X {x.min():.0f}..{x.max():.0f}, "
        f"Y {y.min():.0f}..{y.max():.0f}"
    )


def _ideal(builder: Builder, work: Workpiece) -> Grid:
    """Толщина детали по чертежу. Фаски мельче клетки сетки."""
    x, y = np.meshgrid(work.x, work.y, indexing="ij")
    stock = builder.stock.size
    grid = np.where((abs(x) < stock.x / 2) & (abs(y) < stock.y / 2), builder.size.z, 0.0)
    taps = {
        n: s.operation.tool.thread_pitch_mm or 0.0
        for s in builder.steps
        if s.operation.kind == "tapping"
        for n in s.operation.features
    }
    for shape in builder.shapes.values():
        if shape.shape == "contour":
            grid = np.where(_inside(polygon(shape), x, y), grid, 0.0)
        elif shape.shape == "end_slots":
            center = builder.size.x / 2 - shape.end_distance_mm
            r = shape.width_mm / 2
            cut = ((abs(x) > center) & (abs(y) < r)) | (np.hypot(abs(x) - center, y) < r)
            grid = np.where(cut, 0.0, grid)
        elif shape.shape == "hole":
            r = (shape.diameter_mm - taps.get(shape.name, 0.0)) / 2
            left = builder.size.z - shape.depth_mm if shape.depth_mm else 0.0
            for px, py in points(shape.positions):
                grid = np.where(np.hypot(x - px, y - py) < r, np.minimum(grid, left), grid)
    return grid


def _chamfered(ideal: Grid, builder: Builder, work: Workpiece) -> Grid:
    """Толщина с фасками из плана: на чертеже их может не быть, но это не зарез."""
    x, y = np.meshgrid(work.x, work.y, indexing="ij")
    grid = ideal.copy()
    for step in builder.steps:
        if step.operation.kind != "chamfering" or step.preparation:
            continue
        choice = builder.choices[step.key]
        for name in choice.features:
            shape = builder.shapes[name]
            for px, py in points(shape.positions):
                depth = shape.diameter_mm / 2 + choice.chamfer_mm - np.hypot(x - px, y - py)
                grid -= np.maximum(depth, 0)
    return grid


def _inside(corners: list[tuple[float, float]], x: Grid, y: Grid) -> Mask:
    inside: Mask = np.ones_like(x, dtype=bool)
    for (ax, ay), (bx, by) in zip(corners, [*corners[1:], corners[0]], strict=True):
        inside &= (bx - ax) * (y - ay) - (by - ay) * (x - ax) <= 0
    return inside


def _vise(path: list[Segment], tools: dict[int, Tool], width: float, number: int) -> list[str]:
    for s in path:
        for _, y, z in (s.start, s.end):
            if z < -0.01 and abs(y) + tools[s.tool].radius > width / 2:
                return [f"O{number}, строка {s.line}: T{s.tool} ниже верха детали у губок тисков"]
    return []


def _fixture(
    codes: dict[int, str],
    paths: dict[int, list[Segment]],
    builder: Builder,
    setup: int,
    minutes: dict[int, float],
    clamps: dict[int, int],
) -> list[str]:
    """Плиту обработать, проверить опору и что установка её не режет."""
    job = builder.jobs[setup]
    plate = job.fixture
    assert plate is not None
    prep, main = FIXTURE_PROGRAM + setup, 1000 + setup
    tools, radii = _tools(builder, setup, preparation=True)
    work = Workpiece(
        (plate.plate_x_mm, plate.plate_y_mm),
        top=plate.face_off_mm,
        bottom=plate.face_off_mm - plate.plate_z_mm,
        margin=20,
    )
    result = simulate(work, paths[prep], tools, radii)
    minutes[prep] = result.cutting_minutes
    problems = [f"O{prep}: {p}" for p in result.problems]
    limit = _clamp_limit(paths[prep], tools, plate.clamps_from_x_mm, 0)

    x, y = np.meshgrid(work.x, work.y, indexing="ij")
    inset = max(
        (builder.choices[s.key].inset_mm or INSET for s in builder.steps
         if s.setup == setup and s.preparation), default=0.0,
    )  # fmt: skip
    for shape in builder.shapes.values():
        if shape.shape != "contour":
            continue
        corners = polygon(shape)
        support = _turn_points(offset_polygon(corners, -inset - 1), job.frame.turned_about)
        flat = _inside(support, x, y) & (work.height > 0.01)
        if flat.any():
            problems.append(f"O{prep}: опорная площадка не обработана, {_where(flat, work)}")

    # Плита под деталью: Z0 установки выше опоры на толщину детали.
    work.height = work.height - builder.size.z
    work.bottom -= builder.size.z
    threads = {
        name: builder.tools[s.key].diameter
        for s in builder.steps
        if s.setup == setup and s.preparation and s.operation.kind == "tapping"
        for name in builder.choices[s.key].features
    }
    planned = next(s for s in builder.plan.setups if s.number == setup)
    for pin in plate.standing:
        if pin.feature not in builder.shapes:
            problems.append(f"standing: нет элемента «{pin.feature}»")
            continue
        if pin.height_mm > builder.size.z:
            problems.append(f"пальцы выше детали: {pin.height_mm:g} больше {builder.size.z:g} мм")
        for px, py in builder.where([pin.feature], job.frame.turned_about):
            here = np.hypot(x - px, y - py) < pin.diameter_mm / 2
            work.height[here] = pin.height_mm - builder.size.z
    for b in planned.bolts:
        if threads.get(b.name) != b.thread_mm:
            problems.append(f"болты «{b.name}»: в плите нет резьбы M{b.thread_mm:g} под них")
        if b.place == "part_holes" and not builder.bolt_fits(b.feature or "", b.thread_mm):
            problems.append(f"болт M{b.thread_mm:g} не проходит через «{b.feature}»")
    tools, radii = _tools(builder, setup, preparation=False)
    for index, path in enumerate(_by_operation(codes[main], paths[main], builder, planned), 1):
        before = work.height.copy()
        for b in planned.bolts:
            if not b.first_operation <= index <= b.last_operation:
                continue
            # Утопленная головка ниже плоскости, в отверстии детали - сверху вместе с шайбой.
            sunk = b.place != "part_holes"
            radius = head_of(b.thread_mm).diameter / 2 if sunk else b.thread_mm
            height = -SINK if sunk else (1 + WASHER) * b.thread_mm
            for px, py in builder.where([b.name], job.frame.turned_about):
                here = np.hypot(x - px, y - py) < radius
                before[here] = np.maximum(before[here], height)
        clean = work.height
        work.height = before.copy()
        simulate(work, path, tools, radii)
        cut = work.height < before - 1e-6
        if cut.any():
            deep = float((before - work.height).max())
            name = planned.operations[index - 1].name
            problems.append(
                f"O{main} {name} режет плиту, пальцы или болты на {deep:.1f} мм: "
                f"{_where(cut, work)}"
            )
        work.height = clean
    limit = min(limit, _clamp_limit(paths[main], tools, plate.clamps_from_x_mm, -builder.size.z))
    clamps[setup] = math.floor(min(limit, SAFE_Z) - CLAMP_GAP)
    if plate.clamps_from_x_mm and clamps[setup] < MIN_CLAMP:
        problems.append(
            f"установка {setup}: прихватам от X{plate.clamps_from_x_mm:g} остаётся высота "
            f"{max(limit, 0):.0f} мм, инструмент заходит в их зону"
        )
    return problems


def _turn_points(corners: list[tuple[float, float]], turned: str) -> list[tuple[float, float]]:
    return sorted((turn(q, turned) for q in corners), key=lambda q: -math.atan2(q[1], q[0]))


def _clamp_limit(path: list[Segment], tools: dict[int, Tool], from_x: float, base: float) -> float:
    """До какой высоты над опорой прихваты никому не мешают."""
    if not from_x:
        return math.inf
    heights = [
        z - base
        for s in path
        for x, _, z in (s.start, s.end)
        if abs(x) + tools[s.tool].radius > from_x
    ]
    return min(heights, default=math.inf)
