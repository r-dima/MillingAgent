"""Что прочитано с чертежа. Эту схему заполняет Drawing Analyst."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Confidence = Literal["certain", "unsure"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Text(_Model):
    written: str
    location: str
    confidence: Confidence


class Dimension(_Model):
    kind: Literal["length", "diameter", "radius", "angle", "thread", "depth", "pitch"]
    meaning: str
    written: str
    nominal: float
    unit: Literal["mm", "deg"]
    upper: float | None
    lower: float | None
    quantity: int
    location: str
    confidence: Confidence
    source: Literal["drawing", "model"] = "drawing"
    """model - на чертеже размера нет, взят из 3D-модели."""


class Feature(_Model):
    kind: Literal[
        "outer_contour", "face", "hole", "threaded_hole", "counterbore", "countersink", "slot",
        "pocket", "chamfer", "fillet", "other",
    ]  # fmt: skip
    name: str
    quantity: int
    through: bool | None
    side: str | None
    roughness: str | None
    from_model: str | None = None
    """Что об элементе известно только из 3D-модели: сторона, сквозное, форма."""
    dimensions: list[Dimension]


class Question(_Model):
    subject: str
    question: str
    options: list[str]


class DrawingReport(_Model):
    title: Text | None
    material: Text | None
    mass_kg: float | None
    scale: str | None
    views: list[str]
    overall: list[Dimension]
    features: list[Feature]
    general_roughness: Text | None
    general_tolerance: Text | None
    notes: list[str]
    questions: list[Question]

    def dimensions(self) -> list[Dimension]:
        return [*self.overall, *(d for f in self.features for d in f.dimensions)]
