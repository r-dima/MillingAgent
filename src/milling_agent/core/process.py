"""Всё, что печатается в документе обработки. Собирается кодом из решений агентов."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from milling_agent.core.program import SetupProgram
from milling_agent.core.stock import Stock


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FixturePlate(_Model):
    """Плита-приспособление. Без программы её подготовки план неполный."""

    stock: Stock
    material: str
    holding: str
    """Что должно остаться свободным: сама плита стоит на столе всегда."""
    zero: str
    before: tuple[str, ...] = ()
    """Что проверить перед пуском программы: просвет под плитой."""
    parts: tuple[str, ...] = ()
    """Пальцы, болты, прихваты: что поставить и с какими размерами."""
    program: SetupProgram


class Setup(_Model):
    number: Annotated[int, Field(ge=1)]
    title: str
    holding: Literal["vise", "fixture_plate"]
    description: str
    """Как лежит деталь, чем зажата, что должно быть свободно."""
    zero: str
    before: tuple[str, ...] = ()
    program: SetupProgram
    plate: FixturePlate | None = None

    @model_validator(mode="after")
    def _plate_is_prepared(self) -> "Setup":
        if self.holding == "fixture_plate" and self.plate is None:
            raise ValueError("Для крепления на плите нужна программа подготовки плиты")
        if self.holding == "vise" and self.plate is not None:
            raise ValueError("В тисках плита не нужна")
        return self


class ProcessPlan(_Model):
    part: str
    material: str
    stock: Stock
    tools: tuple[str, ...] = ()
    """Номер T, название и обозначение по каталогу."""
    manual_work: tuple[str, ...] = ()
    """Что сделать руками после станка."""
    setups: Annotated[tuple[Setup, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _numbers(self) -> "ProcessPlan":
        if [s.number for s in self.setups] != list(range(1, len(self.setups) + 1)):
            raise ValueError("Установки нумеруются по порядку с 1")
        programs = [s.program.number for s in self.setups]
        programs += [s.plate.program.number for s in self.setups if s.plate]
        if len(set(programs)) != len(programs):
            raise ValueError("Номера программ повторяются")
        return self
