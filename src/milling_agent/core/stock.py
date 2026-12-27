"""Размер заготовки и масса материала на одну деталь.

Припуски выбирает Process Planner, здесь только арифметика.
"""

import math

from pydantic import BaseModel, ConfigDict, NonNegativeFloat, PositiveFloat


class Size(BaseModel):
    model_config = ConfigDict(frozen=True)

    x: PositiveFloat
    y: PositiveFloat
    z: PositiveFloat

    @property
    def volume_mm3(self) -> float:
        return self.x * self.y * self.z


class Allowance(BaseModel):
    """Припуск в мм. По X и Y на каждую сторону, по Z отдельно сверху и снизу."""

    model_config = ConfigDict(frozen=True)

    side: NonNegativeFloat
    top: NonNegativeFloat
    bottom: NonNegativeFloat


class Stock(BaseModel):
    model_config = ConfigDict(frozen=True)

    size: Size
    mass_kg: PositiveFloat
    utilization: PositiveFloat
    """Доля габарита детали в объёме заготовки, 0..1."""


def _round_up(value: float, step: float) -> float:
    return round(math.ceil(round(value / step, 6)) * step, 6)


def calculate_stock(
    part: Size,
    allowance: Allowance,
    *,
    density_g_cm3: float,
    xy_step_mm: float = 5.0,
    thicknesses_mm: tuple[float, ...] = (),
) -> Stock:
    """Габарит + припуск с округлением вверх.

    Толщина берётся из складского ряда `thicknesses_mm`; без него округляется до 1 мм.
    """
    if density_g_cm3 <= 0 or xy_step_mm <= 0:
        raise ValueError("Плотность и шаг округления должны быть больше нуля")
    needed_z = part.z + allowance.top + allowance.bottom
    if thicknesses_mm:
        suitable = [t for t in thicknesses_mm if t >= needed_z - 1e-6]
        if not suitable:
            raise ValueError(f"Нет толщины не меньше {needed_z:g} мм в складском ряду")
        z = min(suitable)
    else:
        z = _round_up(needed_z, 1.0)
    size = Size(
        x=_round_up(part.x + 2 * allowance.side, xy_step_mm),
        y=_round_up(part.y + 2 * allowance.side, xy_step_mm),
        z=z,
    )
    return Stock(
        size=size,
        mass_kg=size.volume_mm3 / 1000 * density_g_cm3 / 1000,
        utilization=part.volume_mm3 / size.volume_mm3,
    )
