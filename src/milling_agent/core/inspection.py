"""Что решает Independent QA: независимое чтение чертежа и заключение."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from milling_agent.core.drawing import Question
from milling_agent.core.strategy import Shape


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Expected(_Model):
    shape: Shape
    written: str
    """Размер, допуск и количество так, как на чертеже."""
    thread: bool
    chamfer_mm: float = 0
    """Фаска на кромках отверстия из чертежа или ответа человека; 0 - не требуется."""
    roughness: str
    certain: bool


class BlindReading(_Model):
    """Чертёж, прочитанный без знания результата."""

    size_x_mm: float
    size_y_mm: float
    thickness_mm: float
    items: list[Expected]
    requirements: list[str]


class Finding(_Model):
    severity: Literal["reject", "remark"]
    subject: str
    evidence: str
    """Что на чертеже и что в результате."""
    return_to: Literal[
        "drawing_analyst", "process_planner", "tool_finder", "toolpath_planner", "human", "nobody"
    ]


class QaVerdict(_Model):
    decision: Literal["accept", "reject"]
    summary: str
    findings: list[Finding]
    not_checked: list[str]
    questions: list[Question]
