"""Технологический план. Эту схему заполняет Process Planner.

Конкретного инструмента, режимов и координат здесь нет: их дают Tool Finder и код.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from milling_agent.core.drawing import Question
from milling_agent.core.tools import MaterialGroup, ToolKind

OperationKind = Literal[
    "face_milling", "contour_milling", "pocket_milling", "slot_milling", "spot_drilling",
    "drilling", "counterboring", "boring", "reaming", "tapping", "chamfering",
]  # fmt: skip


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Basis(_Model):
    kind: Literal["shop_rule", "drawing", "answer", "decision"]
    text: str


class ToolNeed(_Model):
    kind: ToolKind
    diameter_mm: float
    diameter_is: Literal["exact", "maximum"]
    min_cutting_length_mm: float
    thread_pitch_mm: float | None
    requirements: str


class PlannedOperation(_Model):
    name: str
    """Английское имя: оно попадёт в G-код."""
    kind: OperationKind
    stage: Literal["rough", "finish", "single"]
    features: list[str]
    """Имена элементов из отчёта о чертеже, буква в букву."""
    description: str
    tool: ToolNeed
    stop_after: str | None
    basis: Basis


class Preparation(_Model):
    """Плита-приспособление и её обработка до установки детали."""

    material: str
    material_group: MaterialGroup
    requirements: list[str]
    holding: str
    operations: list[PlannedOperation]


class BoltGroup(_Model):
    """Болты сверху сквозь материал в резьбу плиты. Места считает код."""

    name: str
    """Русское имя группы. Им же называют её отверстия в features операций."""
    place: Literal["offcut_corners", "offcut_disc", "part_holes"]
    """Углы заготовки за контуром, диск внутри большого отверстия или готовые отверстия детали."""
    feature: str | None
    """offcut_disc и part_holes: имя элемента чертежа."""
    thread_mm: float
    count: int
    """offcut_corners: в каждый угол; offcut_disc: всего; part_holes: сколько отверстий."""
    first_operation: int
    last_operation: int
    """Номера операций этой установки, на которых болты стоят, включительно."""
    reason: str


class PlannedSetup(_Model):
    number: int
    title: str
    holding: Literal["vise", "fixture_plate"]
    up_side: str
    locating: str
    clamping: str
    zero: str
    basis: Basis
    preparation: Preparation | None
    bolts: list[BoltGroup] = []
    """Только для плиты. Пусто - значит, установка в тисках."""
    operations: list[PlannedOperation]


class StockChoice(_Model):
    material_group: MaterialGroup
    material: str
    side_mm: float
    top_mm: float
    bottom_mm: float
    sheet_thickness_mm: float | None
    basis: Basis


class PlanDraft(_Model):
    stock: StockChoice
    setups: list[PlannedSetup]
    alternatives: list[str] = []
    """Какие схемы крепления сравнивались и почему выбрана эта."""
    manual_work: list[str] = []
    """Что сделать руками после станка: оператор увидит это в документе обработки."""
    questions: list[Question]
