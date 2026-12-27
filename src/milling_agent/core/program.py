"""Нейтральная программа одной установки: граница между траекториями и постпроцессором.

Координаты абсолютные, в мм, от нуля детали. Источник траекторий не важен:
сейчас это будет свой генератор, позже может быть CAM.
"""

import math
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    PositiveInt,
    model_validator,
)


def _english(text: str) -> str:
    if not text.isascii() or not text.strip() or any(c in text for c in "()%\n"):
        raise ValueError(f"Название в G-коде пишется по-английски и без скобок: {text!r}")
    return text


EnglishText = Annotated[str, AfterValidator(_english)]
"""Текст, который попадёт в комментарий программы. Транслитерация запрещена."""

PositiveMm = Annotated[float, Field(gt=0, allow_inf_nan=False)]


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Rapid(_Model):
    kind: Literal["rapid"] = "rapid"
    x: FiniteFloat | None = None
    y: FiniteFloat | None = None
    z: FiniteFloat | None = None


class Line(_Model):
    kind: Literal["line"] = "line"
    x: FiniteFloat | None = None
    y: FiniteFloat | None = None
    z: FiniteFloat | None = None
    feed: PositiveMm
    compensation: Literal["on", "off"] | None = None
    """Коррекция на радиус слева, G41: включить или выключить на этом ходу. Координаты остаются
    координатами центра фрезы, в корректоре D только износ: его вносит наладчик."""


class Arc(_Model):
    """Дуга в плоскости XY. i, j - центр относительно начальной точки."""

    kind: Literal["arc"] = "arc"
    x: FiniteFloat
    y: FiniteFloat
    z: FiniteFloat | None = None
    i: FiniteFloat
    j: FiniteFloat
    clockwise: bool
    feed: PositiveMm

    @model_validator(mode="after")
    def _has_radius(self) -> "Arc":
        if math.hypot(self.i, self.j) < 1e-6:
            raise ValueError("Нулевой радиус дуги")
        return self


class Drill(_Model):
    """Осевой цикл. Для tap подача равна обороты * шаг; bore выводит инструмент на подаче."""

    kind: Literal["drill"] = "drill"
    cycle: Literal["drill", "peck", "tap", "bore"]
    points: Annotated[tuple[tuple[FiniteFloat, FiniteFloat], ...], Field(min_length=1)]
    z_bottom: FiniteFloat
    z_retract: FiniteFloat
    feed: PositiveMm
    peck: PositiveMm | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "Drill":
        if self.z_bottom >= self.z_retract:
            raise ValueError("Дно отверстия должно быть ниже плоскости отвода")
        if (self.cycle == "peck") != (self.peck is not None):
            raise ValueError("peck задаётся для цикла peck и только для него")
        return self


Move = Annotated[Rapid | Line | Arc | Drill, Field(discriminator="kind")]


class Operation(_Model):
    """Одна операция одним инструментом. Первое движение - ускоренный подвод X, Y, Z."""

    name: EnglishText
    tool_number: Annotated[int, Field(ge=1, le=200)]
    tool_name: EnglishText
    rpm: PositiveInt
    coolant: bool = True
    stop_after: EnglishText | None = None
    """M00 после операции: что должен сделать оператор, например переставить болты."""
    moves: Annotated[tuple[Move, ...], Field(min_length=2)]

    @model_validator(mode="after")
    def _starts_with_approach(self) -> "Operation":
        first = self.moves[0]
        if not isinstance(first, Rapid) or None in (first.x, first.y, first.z):
            raise ValueError("Операция должна начинаться с Rapid с X, Y и Z")
        return self


class SetupProgram(_Model):
    """Программа одной установки: один файл и один ноль детали."""

    number: Annotated[int, Field(ge=1, le=9999)]
    name: EnglishText
    work_offset: Annotated[int, Field(ge=54, le=59)] = 54
    safe_z: FiniteFloat
    operations: Annotated[tuple[Operation, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _stop_is_not_last(self) -> "SetupProgram":
        if self.operations[-1].stop_after is not None:
            raise ValueError(
                "После последней операции остановка не нужна: программа и так кончается"
            )
        return self
