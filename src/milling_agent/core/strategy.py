"""Что решает Toolpath Planner. Траектории по этим данным строит `cam/build.py`.

Ноль геометрии - центр габарита, X вправо, Y вверх на виде сверху. Ноль вместо значения означает
«не нужно»: например, `depth_mm = 0` - насквозь.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from milling_agent.core.drawing import Question


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Positions(_Model):
    pattern: Literal["center", "line", "circle", "polar"]
    """line - ряд через центр; circle - на окружности; polar - одно отверстие по радиусу и углу."""
    distance_mm: float
    """line: шаг; circle: диаметр окружности; polar: радиус; center: 0."""
    count: int
    angle_deg: float
    """От оси X против часовой: направление ряда, первое отверстие или само отверстие."""


class ContourSide(_Model):
    """Прямая сторона: точка на ней и направление. Деталь по ту сторону, где центр."""

    x: float
    y: float
    direction_deg: float


class Shape(_Model):
    name: str
    """Имя элемента из отчёта о чертеже, буква в букву."""
    shape: Literal["face", "hole", "end_slots", "contour"]
    side: Literal["top", "bottom", "through"]
    positions: Positions
    diameter_mm: float
    depth_mm: float
    width_mm: float
    end_distance_mm: float
    """end_slots: от торца до центра скругления."""
    sides: list[ContourSide]


class Frame(_Model):
    setup: int
    up: Literal["top", "bottom"]
    turned_about: Literal["none", "x", "y"]


class Standing(_Model):
    """Палец из плиты в отверстии детали. Болты задаёт план."""

    feature: str
    diameter_mm: float
    height_mm: float
    """Высота над опорой."""


class Fixture(_Model):
    setup: int
    plate_x_mm: float
    plate_y_mm: float
    plate_z_mm: float
    face_off_mm: float
    clamps_from_x_mm: float
    """Откуда начинаются прихваты. 0 - прихватов нет."""
    standing: list[Standing]


class Strategy(_Model):
    step: str
    """Номер операции из steps.json."""
    features: list[str]
    """По чьим координатам работать."""
    diameter_mm: float
    """Круглая выемка: диаметр после операции."""
    depth_mm: float
    """Глубина от Z0 установки. Для центровки и фаски - глубина острия. 0 - насквозь."""
    breakthrough_mm: float
    """Насколько выйти ниже материала при сквозной обработке."""
    leave_mm: float
    """Припуск под следующую операцию: по Z для плоскости, на сторону для контура и паза."""
    step_down_mm: float
    chamfer_mm: float
    inset_mm: float
    """Понижение в плите: насколько опорная площадка меньше контура детали."""
    slot_width_mm: float
    """Понижение в плите: ширина под пазами детали."""
    reason: str


class ToolpathDraft(_Model):
    geometry: list[Shape]
    frames: list[Frame]
    fixtures: list[Fixture]
    operations: list[Strategy]
    questions: list[Question]
