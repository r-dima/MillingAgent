"""Снятие материала по карте высот. Инструмент - цилиндр, у сверла конус на конце.

Сетка грубая: проверка ловит зарезы, недорез и столкновения, но не допуски в сотках.
Держатель, зажимы и стол не моделируются.
"""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from milling_agent.core.tools import Tool
from milling_agent.sim.gcode import Segment

Grid = NDArray[np.float64]


@dataclass
class Workpiece:
    """Верх материала height над сеткой; внутри заготовки изначально top."""

    size: tuple[float, float]
    top: float
    bottom: float
    step: float = 0.5
    margin: float = 5.0
    height: Grid = field(init=False)
    x: Grid = field(init=False)
    y: Grid = field(init=False)

    def __post_init__(self) -> None:
        def axis(length: float) -> Grid:
            n = round((length + 2 * self.margin) / self.step)
            return (np.arange(n, dtype=np.float64) + 0.5) * self.step - length / 2 - self.margin

        self.x, self.y = axis(self.size[0]), axis(self.size[1])
        gx, gy = np.meshgrid(self.x, self.y, indexing="ij")
        inside = (abs(gx) < self.size[0] / 2) & (abs(gy) < self.size[1] / 2)
        self.height = np.where(inside, self.top, self.bottom)


@dataclass
class RemovalReport:
    problems: list[str]
    """Ускоренный ход через металл или чистовой инструмент в сплошном материале."""
    max_depth: dict[int, float]
    """Наибольшая высота снимаемого слоя по каждому инструменту."""
    cutting_minutes: float


def simulate(
    part: Workpiece,
    segments: Iterable[Segment],
    tools: Mapping[int, Tool],
    radii: Mapping[int, float] | None = None,
) -> RemovalReport:
    """Снимает материал с part. radii заменяет радиус, например для метчика."""
    profiles = {n: _profile(t, (radii or {}).get(n, t.radius), part.step) for n, t in tools.items()}
    problems: dict[int, str] = {}
    finishing = {n for n, t in tools.items() if t.kind in ("tap", "ream", "bore")}
    depth: dict[int, float] = {}
    minutes = 0.0
    for s in segments:
        dx, dy, profile, core = profiles[s.tool]
        if not s.rapid:
            minutes += s.length / s.feed
        n = max(1, math.ceil(math.dist(s.start[:2], s.end[:2]) / part.step))
        for k in range(1, n + 1):
            t = k / n
            x, y, z = (a + (b - a) * t for a, b in zip(s.start, s.end, strict=True))
            i0 = round((x - part.x[0]) / part.step)
            j0 = round((y - part.y[0]) / part.step)
            i, j = i0 + dx, j0 + dy
            ok = (i >= 0) & (i < len(part.x)) & (j >= 0) & (j < len(part.y))
            if not ok.any():
                continue
            i, j, floor = i[ok], j[ok], z + profile[ok]
            cut = part.height[i, j] - np.maximum(floor, part.bottom)
            deepest = float(cut.max())
            if deepest <= 1e-6:
                continue
            if s.rapid:
                problems.setdefault(s.line, f"строка {s.line}: T{s.tool} на ускоренном ходу")
            elif s.tool in finishing and float(cut[core[ok]].max(initial=0.0)) > 1e-6:
                problems.setdefault(s.line, f"строка {s.line}: T{s.tool} нет отверстия под него")
            depth[s.tool] = max(depth.get(s.tool, 0.0), deepest)
            part.height[i, j] = np.minimum(part.height[i, j], np.maximum(floor, part.bottom))
    return RemovalReport(list(problems.values()), depth, minutes)


def _profile(
    tool: Tool, radius: float, step: float
) -> tuple[NDArray[np.int64], NDArray[np.int64], Grid, NDArray[np.bool]]:
    n = math.ceil(radius / step)
    dx, dy = np.meshgrid(np.arange(-n, n + 1), np.arange(-n, n + 1), indexing="ij")
    distance = np.hypot(dx, dy) * step
    inside = distance <= radius
    slope = tool.tip_length / tool.radius
    d = distance[inside]
    return dx[inside], dy[inside], d * slope, d < radius * 0.8
