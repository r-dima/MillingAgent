"""Болты сквозь материал в резьбу плиты: размеры под головку и места в отходе.

Технолог решает, где, сколько и какие. Координаты считает код: как можно дальше друг от друга и от
пути фрезы.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from milling_agent.cam.toolpath import Point, offset_polygon
from milling_agent.core.stock import Size

SINK = 1.0  # головка ниже готовой плоскости
EDGE = 2.0  # перемычка от цековки до края обрезка
MIN_FLOOR = 5.0  # материал под головкой
WASHER = 0.25  # толщина шайбы в диаметрах резьбы


@dataclass(frozen=True)
class Head:
    """Винт с внутренним шестигранником, ISO 4762: высота головки равна диаметру резьбы."""

    diameter: float
    counterbore: float
    clearance: float
    """Сквозное отверстие, средний ряд ISO 273."""


HEADS = {
    5: Head(8.5, 10, 5.5),
    6: Head(10, 11, 6.6),
    8: Head(13, 15, 9),
    10: Head(16, 18, 11),
    12: Head(18, 20, 13.5),
}


def head_of(thread: float) -> Head:
    if thread not in HEADS:
        raise ValueError(f"болт M{thread:g} не поддерживается, есть M{', M'.join(map(str, HEADS))}")
    return HEADS[int(thread)]


def counterbore_depth(thread: float) -> float:
    return thread + SINK


def in_corners(
    contour: Sequence[Point], stock: Size, kerf: float, lane: float, thread: float, count: int
) -> list[Point]:
    """По count болтов в каждом из четырёх углов заготовки за линией реза.

    lane - ширина дорожки вдоль оси X, по которой фреза заходит снаружи на контур и в пазы.
    """
    r = head_of(thread).counterbore / 2 + EDGE
    border = offset_polygon(contour, kerf + r)
    result: list[Point] = []
    for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        free = [
            (float(sx * x), float(sy * y))
            for x in range(1, math.floor(stock.x / 2 - r) + 1)
            for y in range(1, math.floor(stock.y / 2 - r) + 1)
            if y >= lane / 2 + r and _outside((sx * x, sy * y), border)
        ]
        chosen = _spread(free, count)
        if len(chosen) < count or _closest(chosen) < 2 * r - EDGE:
            raise ValueError(
                f"в угол отхода не помещаются {count} болта M{thread:g}: линия реза {kerf:g} мм, "
                f"место под головку D{2 * r:g}. Меньше болт, меньше болтов или тоньше фреза"
            )
        result += chosen
    return result


def in_disc(center: Point, diameter: float, thread: float, count: int) -> list[Point]:
    """Болты по окружности в диске, который останется внутри отверстия после реза."""
    r = head_of(thread).counterbore / 2 + EDGE
    ring = diameter / 2 - r
    gap = 2 * ring * math.sin(math.pi / count) if count > 1 else math.inf
    if ring < 0 or gap < 2 * r - EDGE:
        raise ValueError(
            f"в диск D{diameter:g} не помещаются {count} болта M{thread:g}, место под головку "
            f"D{2 * r:g}. Меньше болт, меньше болтов или тоньше фреза"
        )
    if count == 1:
        return [center]
    # Два болта стоят вдоль детали, остальные начинаются с диагонали.
    first = 0.0 if count == 2 else math.pi / count
    angles = [first + 2 * math.pi * i / count for i in range(count)]
    return [
        (round(center[0] + ring * math.cos(a), 3), round(center[1] + ring * math.sin(a), 3))
        for a in angles
    ]


def _outside(q: Point, corners: Sequence[Point]) -> bool:
    x, y = q
    return any(
        (bx - ax) * (y - ay) - (by - ay) * (x - ax) >= 0
        for (ax, ay), (bx, by) in zip(corners, [*corners[1:], corners[0]], strict=True)
    )


def _spread(free: list[Point], count: int) -> list[Point]:
    """Точки как можно дальше друг от друга; одна - ближе всего к середине места."""
    if not free:
        return []
    cx, cy = (sum(q[i] for q in free) / len(free) for i in (0, 1))
    if count == 1:
        return [min(free, key=lambda q: math.dist(q, (cx, cy)))]
    first = max(free, key=lambda q: math.dist(q, (cx, cy)))
    chosen = [max(free, key=lambda q: math.dist(q, first))]
    while len(chosen) < count:
        chosen.append(max(free, key=lambda q: min(math.dist(q, c) for c in chosen)))
    return chosen


def _closest(chosen: list[Point]) -> float:
    pairs = [math.dist(a, b) for i, a in enumerate(chosen) for b in chosen[i + 1 :]]
    return min(pairs, default=math.inf)
