"""Описание станка."""

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, PositiveFloat, PositiveInt


class Machine(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    travel_x_mm: PositiveFloat
    travel_y_mm: PositiveFloat
    travel_z_mm: PositiveFloat
    max_rpm: PositiveInt
    max_feed_mm_min: PositiveFloat
    fixture_plate_mm: PositiveFloat
    """Толщина плиты-приспособления, она всегда стоит на столе."""
    post: str
    """Постпроцессор: имя модуля в milling_agent/post."""


def machine_file() -> Path:
    """Свой станок описывают в local.toml: он в git не попадает. Нет его - условный станок."""
    own = Path("config/machines/local.toml")
    return own if own.is_file() else own.with_name("demo.toml")


def load_machine(path: Path) -> Machine:
    return Machine.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
