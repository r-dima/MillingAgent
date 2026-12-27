"""Геометрия детали: из размеров чертежа в координаты и проверка, что размеры не выдуманы."""

import math

from milling_agent.cam.toolpath import Point
from milling_agent.core.drawing import Dimension, DrawingReport, Feature
from milling_agent.core.stock import Size
from milling_agent.core.strategy import Positions, Shape

NEEDED = {
    "face": ("face",),
    "hole": ("hole",),
    "threaded_hole": ("hole",),
    "counterbore": ("hole",),
    "outer_contour": ("contour",),
    "slot": ("end_slots",),
}


def points(p: Positions) -> list[Point]:
    a = math.radians(p.angle_deg)
    if p.pattern == "center":
        return [(0.0, 0.0)]
    if p.pattern == "polar":
        return [(p.distance_mm * math.cos(a), p.distance_mm * math.sin(a))]
    if p.pattern == "circle":
        r = p.distance_mm / 2
        step = 2 * math.pi / p.count
        return [(r * math.cos(a + i * step), r * math.sin(a + i * step)) for i in range(p.count)]
    offsets = [(i - (p.count - 1) / 2) * p.distance_mm for i in range(p.count)]
    return [(d * math.cos(a), d * math.sin(a)) for d in offsets]


def polygon(shape: Shape) -> list[Point]:
    """Пересечение полуплоскостей, в которых лежит центр. Вершины по часовой стрелке."""
    planes = []
    for s in shape.sides:
        a = math.radians(s.direction_deg)
        nx, ny = -math.sin(a), math.cos(a)
        d = nx * s.x + ny * s.y
        if abs(d) < 1e-6:
            raise ValueError(f"«{shape.name}»: сторона проходит через центр детали")
        planes.append((nx, ny, d) if d > 0 else (-nx, -ny, -d))
    found: list[Point] = []
    for i, (a1, b1, d1) in enumerate(planes):
        for a2, b2, d2 in planes[i + 1 :]:
            det = a1 * b2 - a2 * b1
            if abs(det) < 1e-9:
                continue
            x, y = (d1 * b2 - d2 * b1) / det, (a1 * d2 - a2 * d1) / det
            inside = all(a * x + b * y <= d + 1e-6 for a, b, d in planes)
            if inside and all(math.dist((x, y), q) > 1e-6 for q in found):
                found.append((x, y))
    if len(found) != len(planes):
        raise ValueError(f"«{shape.name}»: сторон {len(planes)}, а вершин получилось {len(found)}")
    return sorted(found, key=lambda q: -math.atan2(q[1], q[0]))


def with_start(corners: list[Point]) -> list[Point]:
    """Контур, начатый на правом вертикальном торце: там фреза входит снаружи."""
    right = max(x for x, _ in corners)
    edge = [i for i, (x, _) in enumerate(corners) if right - x < 1e-6]
    if len(edge) != 2:
        raise ValueError("Контур без вертикального правого торца пока не поддерживается")
    lower = min(edge, key=lambda i: corners[i][1])
    ordered = corners[lower:] + corners[:lower]
    middle = sum(corners[i][1] for i in edge) / 2
    return [(right, middle), *((right if right - x < 1e-6 else x, y) for x, y in ordered)]


def area(corners: list[Point]) -> float:
    pairs = zip(corners, [*corners[1:], corners[0]], strict=True)
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairs)) / 2


def check_shapes(shapes: list[Shape], report: DrawingReport, size: Size) -> list[str]:
    """Каждое число геометрии должно быть на чертеже у этого же элемента."""
    found: list[str] = []
    by_name = {s.name: s for s in shapes}
    if len(by_name) != len(shapes):
        found.append("геометрия: имя элемента повторяется")
    features = {f.name: f for f in report.features}
    # У фаски нет своего места: её снимают с кромок отверстий, которые назвал план.
    found += [
        f"геометрия: нет элемента «{n}»"
        for n, f in features.items()
        if n not in by_name and f.kind != "chamfer"
    ]
    found += [f"геометрия: элемента «{n}» нет на чертеже" for n in by_name if n not in features]
    overall = [d.nominal for d in report.overall]
    everything = [d for f in report.features for d in f.dimensions]
    for name, feature in features.items():
        if name in by_name and feature.kind == "chamfer":
            found.append(f"геометрия: «{name}» убери, место фаски задают её отверстия")
        elif name in by_name:
            found += _check(by_name[name], feature, overall, everything, size)
    return found


def _check(
    shape: Shape, feature: Feature, overall: list[float], everything: list[Dimension], size: Size
) -> list[str]:
    name = f"«{shape.name}»"
    allowed = NEEDED.get(feature.kind, ("face", "hole", "contour", "end_slots"))
    if shape.shape not in allowed:
        return [f"{name}: на чертеже это {feature.kind}, а не {shape.shape}"]
    lengths = [d.nominal for d in feature.dimensions if d.unit == "mm"] + overall
    # Место цековки обычно задано размерами её отверстия.
    placing = everything if feature.kind in ("counterbore", "countersink") else feature.dimensions
    distances = [d.nominal for d in placing if d.unit == "mm"]
    angles = [d.nominal for d in placing if d.unit == "deg"]
    found: list[str] = []

    def need(value: float, what: str) -> None:
        if not any(abs(value - n) < 1e-6 for n in lengths):
            found.append(f"{name}: {what} {value:g} нет среди размеров этого элемента")

    if shape.shape == "hole":
        need(shape.diameter_mm, "диаметра")
        if shape.depth_mm:
            need(shape.depth_mm, "глубины")
        p = shape.positions
        if p.count != feature.quantity and p.pattern in ("line", "circle"):
            found.append(f"{name}: отверстий {p.count}, а на чертеже {feature.quantity}")
        known = p.pattern == "center" or any(abs(p.distance_mm - n) < 1e-6 for n in distances)
        if not known:
            found.append(f"{name}: расстояния {p.distance_mm:g} нет среди размеров")
        if p.pattern == "polar" and angles:
            rest = p.angle_deg % 90
            if not any(min(abs(rest - a), abs(90 - rest - a)) < 1e-6 for a in angles):
                found.append(f"{name}: угол {p.angle_deg:g} не получается из угла на чертеже")
    elif shape.shape == "end_slots":
        need(shape.width_mm, "ширины")
        need(shape.end_distance_mm, "расстояния от торца")
    elif shape.shape == "contour":
        try:
            corners = polygon(shape)
        except ValueError as error:
            return [str(error)]
        for i, (axis, full) in enumerate((("X", size.x), ("Y", size.y))):
            values = [c[i] for c in corners]
            if abs(max(values) - full / 2) > 1e-6 or abs(min(values) + full / 2) > 1e-6:
                found.append(
                    f"{name}: по {axis} от {min(values):g} до {max(values):g}, а не {full:g}"
                )
        for s in shape.sides:
            for value in (s.x, s.y):
                if value and not any(abs(2 * abs(value) - n) < 1e-6 for n in lengths):
                    found.append(f"{name}: координата {value:g} не половина размера с чертежа")
            rest = s.direction_deg % 90
            slopes = [0.0, *angles, *(a / 2 for a in angles)]
            if not any(min(abs(rest - a), abs(90 - rest - a)) < 1e-6 for a in slopes):
                found.append(f"{name}: направление {s.direction_deg:g} не следует из чертежа")
    return found


def turn(point: Point, turned: str) -> Point:
    x, y = point
    if turned == "x":
        return (x, -y + 0.0)
    if turned == "y":
        return (-x + 0.0, y)
    return point
