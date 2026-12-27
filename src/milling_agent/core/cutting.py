"""Режимы резания по каталожным Vc и fz.

Идеальный мир: вылет, вибрация, мощность и сила зажима не учитываются.
"""

import math
from dataclasses import dataclass

from milling_agent.core.machine import Machine


@dataclass(frozen=True)
class CuttingData:
    rpm: int
    feed_mm_min: float
    vc_m_min: float
    """Фактическая скорость резания: ниже каталожной, если упёрлись в предел шпинделя."""
    limited_by: tuple[str, ...] = ()


def _require_positive(**values: float) -> None:
    for name, value in values.items():
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} должно быть больше нуля, получено {value}")


def _spindle(vc_m_min: float, diameter_mm: float, machine: Machine) -> tuple[int, bool]:
    rpm = 1000 * vc_m_min / (math.pi * diameter_mm)
    if rpm > machine.max_rpm:
        return machine.max_rpm, True
    return max(1, round(rpm)), False


def _actual_vc(rpm: int, diameter_mm: float) -> float:
    return math.pi * diameter_mm * rpm / 1000


def milling(
    *, vc_m_min: float, fz_mm: float, diameter_mm: float, teeth: int, machine: Machine
) -> CuttingData:
    """n = 1000*Vc/(pi*D), F = n*z*fz."""
    _require_positive(vc_m_min=vc_m_min, fz_mm=fz_mm, diameter_mm=diameter_mm, teeth=teeth)
    return _with_feed(vc_m_min, fz_mm * teeth, diameter_mm, machine)


def drilling(*, vc_m_min: float, fn_mm: float, diameter_mm: float, machine: Machine) -> CuttingData:
    """F = n*fn, где fn - подача на оборот."""
    _require_positive(vc_m_min=vc_m_min, fn_mm=fn_mm, diameter_mm=diameter_mm)
    return _with_feed(vc_m_min, fn_mm, diameter_mm, machine)


def tapping(
    *, vc_m_min: float, pitch_mm: float, diameter_mm: float, machine: Machine
) -> CuttingData:
    """F = n*шаг. Подачу нельзя ограничить отдельно от оборотов: сорвёт резьбу."""
    _require_positive(vc_m_min=vc_m_min, pitch_mm=pitch_mm, diameter_mm=diameter_mm)
    rpm, limited = _spindle(vc_m_min, diameter_mm, machine)
    reasons = ["max_rpm"] if limited else []
    if rpm * pitch_mm > machine.max_feed_mm_min:
        rpm = math.floor(machine.max_feed_mm_min / pitch_mm)
        reasons.append("max_feed")
    return CuttingData(rpm, rpm * pitch_mm, _actual_vc(rpm, diameter_mm), tuple(reasons))


def _with_feed(
    vc_m_min: float, feed_per_rev: float, diameter_mm: float, machine: Machine
) -> CuttingData:
    rpm, limited = _spindle(vc_m_min, diameter_mm, machine)
    reasons = ["max_rpm"] if limited else []
    feed = rpm * feed_per_rev
    if feed > machine.max_feed_mm_min:
        feed = machine.max_feed_mm_min
        reasons.append("max_feed")
    return CuttingData(rpm, feed, _actual_vc(rpm, diameter_mm), tuple(reasons))
