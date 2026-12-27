"""Измерение детали по G-коду для Independent QA.

Размеры берутся из ходов инструмента, а не из задания, по которому эти ходы построены.
Все координаты приводятся к виду сверху.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import groupby

from milling_agent.cam.shapes import points, polygon, turn
from milling_agent.cam.toolpath import Point
from milling_agent.core.inspection import BlindReading, Expected
from milling_agent.core.strategy import Frame
from milling_agent.core.tools import Tool
from milling_agent.sim.gcode import Segment

EXACT = 0.002  # G-код округлён до 0,0001
FITTED = 0.03  # дуги разбиты на хорды


@dataclass(frozen=True)
class Made:
    """Круглый элемент, который оставил инструмент."""

    center: Point
    diameter: float
    depth: float
    """Полный диаметр до этой глубины от верха установки."""
    tool: Tool
    setup: int


@dataclass
class Row:
    what: str
    expected: str
    measured: str
    ok: bool


@dataclass
class Setup:
    number: int
    frame: Frame
    path: list[Segment]
    tools: dict[int, Tool]


@dataclass
class Measured:
    rows: list[Row] = field(default_factory=list)

    def add(self, what: str, expected: str, measured: str, ok: bool) -> None:
        self.rows.append(Row(what, expected, measured, ok))

    @property
    def failed(self) -> list[Row]:
        return [r for r in self.rows if not r.ok]


def round_features(setup: Setup) -> list[Made]:
    """Отверстия из осевых циклов и полных кругов фрезы. Центровки и фаски сюда не входят."""
    made: dict[tuple[float, ...], Made] = {}
    for _, group in groupby(
        (s for s in setup.path if not s.rapid), key=lambda s: (s.line, s.start[:2] == s.end[:2])
    ):
        part = list(group)
        first, tool = part[0], setup.tools[part[0].tool]
        if tool.type in ("spot_drill", "chamfer_mill", "face_mill"):
            continue
        if tool.kind != "mill":
            down = [s for s in part if s.end[2] < s.start[2]]
            if not down:
                continue
            x, y = down[0].end[:2]
            diameter, z = tool.diameter, min(s.end[2] for s in down) + tool.tip_length
        else:
            if len(part) < 3 or math.dist(part[0].start[:2], part[-1].end[:2]) > 1e-6:
                continue
            x = sum(s.start[0] for s in part) / len(part)
            y = sum(s.start[1] for s in part) / len(part)
            diameter = 2 * math.dist((x, y), first.start[:2]) + tool.diameter
            z = part[-1].end[2]
        center = turn((x, y), setup.frame.turned_about)
        key = (round(center[0], 2), round(center[1], 2), round(diameter, 2), tool.number)
        if key not in made or made[key].depth < -z:
            made[key] = Made(center, diameter, -z, tool, setup.number)
    return list(made.values())


def _at(q: Point) -> str:
    return f"X{round(q[0], 3) + 0.0:.3f} Y{round(q[1], 3) + 0.0:.3f}"


def _samples(setups: list[Setup], thickness: float) -> list[tuple[float, float, float]]:
    """Точки, где фреза режет во всю толщину: X, Y на виде сверху и радиус."""
    result = []
    for setup in setups:
        for s in setup.path:
            tool = setup.tools[s.tool]
            if s.rapid or tool.type != "end_mill" or max(s.start[2], s.end[2]) > -thickness:
                continue
            n = max(1, math.ceil(math.dist(s.start[:2], s.end[:2])))
            for k in range(n + 1):
                x = s.start[0] + (s.end[0] - s.start[0]) * k / n
                y = s.start[1] + (s.end[1] - s.start[1]) * k / n
                result.append((*turn((x, y), setup.frame.turned_about), tool.radius))
    return result


def measure(reading: BlindReading, setups: list[Setup], thickness: float) -> Measured:
    out = Measured()
    t = reading.thickness_mm
    out.add("толщина", f"{t:g}", f"{thickness:g}", abs(t - thickness) < EXACT)
    made = [m for s in setups for m in round_features(s)]
    ups = {s.number: s.frame.up for s in setups}
    explained: list[Point] = []
    for item in reading.items:
        kind = item.shape.shape
        if kind == "hole":
            for q in points(item.shape.positions):
                explained.append(q)
                _hole(out, item, q, made, ups, thickness)
                if item.chamfer_mm:
                    _chamfer(out, item, q, setups)
        elif kind == "face":
            _face(out, item, setups)
    for m in made:
        if _in_waste(m, reading):
            continue
        if m.depth >= thickness and any(math.dist(m.center, q) < 1 for q in explained):
            continue
        if not any(math.dist(m.center, q) < 1 for q in explained):
            where = _at(m.center)
            out.add("лишний элемент", "нет на чертеже", f"D{m.diameter:g} в {where}", False)
    samples = _samples(setups, thickness)
    slots = [i.shape for i in reading.items if i.shape.shape == "end_slots"]
    band = max((s.width_mm / 2 for s in slots), default=0.0)
    for item in reading.items:
        if item.shape.shape == "contour":
            _contour(out, item, samples, band)
        elif item.shape.shape == "end_slots":
            _slots(out, item, samples, reading.size_x_mm)
    return out


def _in_waste(m: Made, reading: BlindReading) -> bool:
    """Отверстие под болт в отходе: целиком за контуром или внутри большего отверстия детали."""
    r = m.diameter / 2
    for item in reading.items:
        shape = item.shape
        if shape.shape == "contour":
            corners = polygon(shape)
            for (ax, ay), (bx, by) in zip(corners, [*corners[1:], corners[0]], strict=True):
                length = math.dist((ax, ay), (bx, by))
                cross = (bx - ax) * (m.center[1] - ay) - (by - ay) * (m.center[0] - ax)
                if cross / length >= r - EXACT:
                    return True
        elif shape.shape == "hole" and not shape.depth_mm and r < shape.diameter_mm / 4:
            for q in points(shape.positions):
                if math.dist(m.center, q) + r <= shape.diameter_mm / 2 and (
                    math.dist(m.center, q) > 1
                ):
                    return True
    return False


def _hole(
    out: Measured,
    item: Expected,
    q: Point,
    made: list[Made],
    ups: Mapping[int, str],
    thickness: float,
) -> None:
    shape = item.shape
    here = [m for m in made if math.dist(m.center, q) < 1]
    what = f"{item.written}, {_at(q)}"
    through = not shape.depth_mm
    good = [
        m for m in here
        if abs(m.diameter - shape.diameter_mm) < EXACT
        and math.dist(m.center, q) < EXACT
        and (m.tool.kind == "tap") == item.thread
        and (m.depth >= thickness if through else abs(m.depth - shape.depth_mm) < EXACT)
        and (through or shape.side == "through" or ups[m.setup] == shape.side)
    ]  # fmt: skip
    want = f"D{shape.diameter_mm:g} {'насквозь' if through else f'глубина {shape.depth_mm:g}'}"
    want += f", сторона {shape.side}" if not through else ""
    # Больше нужного на той же глубине: деталь испорчена, даже если размер потом «сделан».
    larger = [
        m for m in here
        if m.diameter > shape.diameter_mm + EXACT
        and (m.depth >= thickness if through else m.depth > shape.depth_mm + EXACT)
    ]  # fmt: skip
    if good and not larger:
        m = good[0]
        out.add(what, want, f"D{m.diameter:g}, {m.tool.name}, установка {m.setup}", True)
        return
    seen = ", ".join(
        f"D{m.diameter:g} глубина {m.depth:.2f} в {_at(m.center)}" for m in (larger or here)
    )
    out.add(what, want, seen or "элемента нет", False)


def _chamfer(out: Measured, item: Expected, q: Point, setups: list[Setup]) -> None:
    """Диаметр фаски у плоскости: острие 90 градусов на глубине t режет радиус r + t."""
    want = item.shape.diameter_mm + 2 * item.chamfer_mm
    found: dict[int, float] = {}
    for setup in setups:
        for s in setup.path:
            if s.rapid or setup.tools[s.tool].type != "chamfer_mill":
                continue
            x, y = turn((s.end[0], s.end[1]), setup.frame.turned_about)
            if math.dist((x, y), q) < want:
                size = 2 * (math.dist((x, y), q) - s.end[2])
                found[setup.number] = max(found.get(setup.number, 0.0), size)
    text = ", ".join(f"D{d:.3f} в установке {n}" for n, d in found.items())
    ok = bool(found) and all(abs(d - want) < EXACT for d in found.values())
    out.add(f"фаска, {_at(q)}", f"D{want:g}", text or "фаски нет", ok)


def _face(out: Measured, item: Expected, setups: list[Setup]) -> None:
    levels = {
        (s.number, seg.end[2])
        for s in setups
        if s.frame.up == item.shape.side
        for seg in s.path
        if not seg.rapid and s.tools[seg.tool].type == "face_mill"
    }
    if not levels:
        out.add(item.written or item.shape.name, "обработана", "не обработана", False)
        return
    number, z = min(levels, key=lambda v: v[1])
    text = f"обработана в Z{z:g}, установка {number}"
    out.add(item.written or item.shape.name, "Z0 установки", text, abs(z) < EXACT)


def _contour(
    out: Measured, item: Expected, samples: list[tuple[float, float, float]], band: float
) -> None:
    corners = polygon(item.shape)
    for (ax, ay), (bx, by) in zip(corners, [*corners[1:], corners[0]], strict=True):
        length = math.dist((ax, ay), (bx, by))
        ux, uy = (bx - ax) / length, (by - ay) / length
        nx, ny = -uy, ux  # наружу при обходе по часовой
        gaps = []
        for x, y, r in samples:
            along = (x - ax) * ux + (y - ay) * uy
            outward = (x - ax) * nx + (y - ay) * ny
            # У паза фреза заходит внутрь торца по делу: эту полосу меряет _slots.
            if 0 <= along <= length and outward > 0 and not (band and abs(y) < band):
                gaps.append(outward - r)
        name = f"контур, сторона X{ax:.1f} Y{ay:.1f} - X{bx:.1f} Y{by:.1f}"
        gap = min(gaps, default=math.inf)
        text = f"отклонение {round(gap, 3) + 0.0:.3f}" if gaps else "не обработана"
        out.add(name, "отклонение 0", text, abs(gap) < FITTED)


def _slots(
    out: Measured, item: Expected, samples: list[tuple[float, float, float]], size_x: float
) -> None:
    shape = item.shape
    center = size_x / 2 - shape.end_distance_mm
    for sign, side in ((1, "справа"), (-1, "слева")):
        inside = [
            (sign * x, y, r) for x, y, r in samples
            if 0 < sign * x <= size_x / 2 and abs(y) + r < shape.width_mm and sign * x > center - 20
        ]  # fmt: skip
        want = f"ширина {shape.width_mm:g}, до центра {shape.end_distance_mm:g}"
        if not inside:
            out.add(f"паз {side}", want, "паза нет", False)
            continue
        up = max(y + r for _, y, r in inside)
        down = min(y - r for _, y, r in inside)
        end = min(x - r for x, _, r in inside)
        distance = size_x / 2 - (end + (up - down) / 2)
        ok = (
            abs(up - shape.width_mm / 2) < FITTED
            and abs(down + shape.width_mm / 2) < FITTED
            and abs(distance - shape.end_distance_mm) < FITTED
        )
        text = f"ширина {up - down:.3f}, до центра {distance:.3f}"
        out.add(f"паз {side}", want, text, ok)
