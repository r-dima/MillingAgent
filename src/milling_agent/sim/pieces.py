"""На какие куски распался металл и чем держится каждый."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

SMALLEST = 30.0  # мм2: крошки мельче не считаем


@dataclass(frozen=True)
class Pieces:
    labels: NDArray[np.int64]
    """0 - пусто, иначе номер куска."""
    areas: dict[int, float]

    @property
    def main(self) -> int:
        """Деталь - самый большой кусок."""
        return max(self.areas, key=lambda n: self.areas[n])


def split(solid: NDArray[np.bool_], step: float) -> Pieces:
    """Связные области. Строки сетки собираются в отрезки, соседние отрезки объединяются."""
    parent = [0]

    def root(n: int) -> int:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    labels = np.zeros(solid.shape, dtype=np.int64)
    before: list[tuple[int, int, int]] = []
    for i, row in enumerate(solid):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], row.view(np.int8), [0]))))
        runs = []
        for a, b in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
            touching = [n for c, d, n in before if c < b and a < d]
            if touching:
                number = root(touching[0])
                for n in touching[1:]:
                    parent[root(n)] = number
            else:
                number = len(parent)
                parent.append(number)
            labels[i, a:b] = number
            runs.append((a, b, number))
        before = runs
    roots = np.array([root(n) for n in range(len(parent))], dtype=np.int64)
    labels = roots[labels]
    numbers, counts = np.unique(labels[labels > 0], return_counts=True)
    areas = {int(n): float(c) * step**2 for n, c in zip(numbers, counts, strict=True)}
    return Pieces(labels, {n: a for n, a in areas.items() if a >= SMALLEST})
