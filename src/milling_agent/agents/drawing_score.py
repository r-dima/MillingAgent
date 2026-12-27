"""Сверка отчёта с эталоном. Эталон агенту не показывают."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from milling_agent.core.drawing import Dimension, DrawingReport

_ROUND = {"diameter", "thread"}


@dataclass(frozen=True)
class Score:
    total: int
    missing: list[str]
    wrong_details: list[str]
    extra: list[str]

    def as_text(self) -> str:
        ok = self.total - len(self.missing) - len(self.wrong_details)
        lines = [f"СВЕРКА С ЭТАЛОНОМ: верно {ok} из {self.total}"]
        for title, items in (
            ("не найдено", self.missing),
            ("число верное, отклонение или количество нет", self.wrong_details),
            ("нет в эталоне, проверьте", self.extra),
        ):
            lines += [f"  {title}: {item}" for item in items]
        return "\n".join(lines) + "\n"


def _same(a: float | None, b: float | None, tolerance: float = 1e-6) -> bool:
    """Пустое отклонение равно нулю: «+0,018» и «+0,018 / 0» означают одно и то же."""
    return abs((a or 0.0) - (b or 0.0)) < tolerance


def _exact(d: Dimension, item: dict[str, Any]) -> bool:
    tolerance = 0.005 if d.unit == "deg" else 1e-6  # 10' записывают как 0.1667 или 0.17
    return (
        _same(d.upper, item.get("upper"), tolerance)
        and _same(d.lower, item.get("lower"), tolerance)
        and item.get("quantity", d.quantity) == d.quantity
    )


def _fits(d: Dimension, kind: str, nominal: float) -> bool:
    if not _same(d.nominal, nominal):
        return False
    if kind == "angle" or d.unit == "deg":
        return kind == "angle" and d.unit == "deg"
    return (d.kind in _ROUND) == (kind in _ROUND)


def score(report: DrawingReport, reference: Path) -> Score:
    expected = json.loads(reference.read_text(encoding="utf-8"))["dimensions"]
    actual = report.dimensions()
    missing, wrong, used = [], [], set()
    for item in expected:
        found = [i for i, d in enumerate(actual) if _fits(d, item["kind"], item["nominal"])]
        used.update(found)
        if not found:
            missing.append(item["name"])
            continue
        if not any(_exact(actual[i], item) for i in found):
            wrong.append(f"{item['name']}: прочитано «{actual[found[0]].written}»")
    extra = [f"{d.meaning}: {d.written}" for i, d in enumerate(actual) if i not in used]
    return Score(len(expected), missing, wrong, extra)
