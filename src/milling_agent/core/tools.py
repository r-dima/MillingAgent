"""Общая таблица инструмента, `config/tools`.

tools.csv - размеры, rates.csv - режимы по группам материала, sources.csv - ссылки на каталоги.
Каждая строка помнит, откуда взяты числа.
"""

import csv
import math
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, PositiveFloat, PositiveInt, model_validator

from milling_agent.core import cutting
from milling_agent.core.cutting import CuttingData
from milling_agent.core.machine import Machine
from milling_agent.core.program import EnglishText

ToolKind = Literal[
    "face_mill", "end_mill", "spot_drill", "drill", "boring_head", "reamer", "tap", "chamfer_mill"
]
KIND_OF: dict[ToolKind, Literal["mill", "drill", "bore", "ream", "tap"]] = {
    "face_mill": "mill", "end_mill": "mill", "chamfer_mill": "mill", "spot_drill": "drill",
    "drill": "drill", "boring_head": "bore", "reamer": "ream", "tap": "tap",
}  # fmt: skip

MaterialGroup = Literal["P1", "P2", "P3", "P4", "M1", "M2", "K1", "K2", "N1", "N2"]
"""Группы WIDIA: P сталь, M нержавеющая, K чугун, N алюминий."""


class Tool(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    number: PositiveInt
    """Номер T в программе. В таблице его нет, назначается под каждую деталь."""
    group: MaterialGroup
    id: str
    kind: Literal["mill", "drill", "bore", "ream", "tap"]
    type: ToolKind
    name: EnglishText
    diameter: PositiveFloat
    vc: PositiveFloat
    vc_max: PositiveFloat | None = None
    feed: PositiveFloat | None = None
    feed_slot: PositiveFloat | None = None
    teeth: PositiveInt | None = None
    pitch: PositiveFloat | None = None
    point_angle: PositiveFloat | None = None
    max_ap: PositiveFloat | None = None
    cutting_length: PositiveFloat | None = None
    hole: Literal["", "through", "blind", "any"] = ""
    manufacturer: str = ""
    order_code: str = ""
    analog_of: str = ""
    """Инструмент, у которого взяты режимы, если своих в каталоге нет."""
    coolant: bool = True
    status: Literal["datasheet", "analog", "assumption"]
    source: str = ""
    """Откуда режимы."""
    tool_source: str = ""
    """Откуда размеры и номер для заказа."""
    note: str = ""

    @model_validator(mode="after")
    def _complete(self) -> Self:
        needed = {
            "mill": (self.feed, self.teeth, self.max_ap),
            "drill": (self.feed, self.point_angle),
            "bore": (self.feed,),
            "ream": (self.feed,),
            "tap": (self.pitch,),
        }[self.kind]
        if None in needed:
            raise ValueError(f"{self.id}: не хватает данных для {self.kind}")
        if KIND_OF[self.type] != self.kind:
            raise ValueError(f"{self.id}: {self.type} не бывает {self.kind}")
        if self.status != "assumption" and not self.source:
            raise ValueError(f"{self.id}: нужна ссылка на источник")
        return self

    @property
    def radius(self) -> float:
        return self.diameter / 2

    @property
    def tip_length(self) -> float:
        """Высота конуса на конце сверла."""
        if self.point_angle is None:
            return 0.0
        return self.radius / math.tan(math.radians(self.point_angle / 2))

    def cutting(self, machine: Machine, *, slot: bool = False) -> CuttingData:
        if self.kind == "tap":
            assert self.pitch is not None
            return cutting.tapping(
                vc_m_min=self.vc, pitch_mm=self.pitch, diameter_mm=self.diameter, machine=machine
            )
        assert self.feed is not None
        if self.kind == "mill":
            assert self.teeth is not None
            fz = self.feed_slot if slot and self.feed_slot else self.feed
            return cutting.milling(
                vc_m_min=self.vc,
                fz_mm=fz,
                diameter_mm=self.diameter,
                teeth=self.teeth,
                machine=machine,
            )
        return cutting.drilling(
            vc_m_min=self.vc, fn_mm=self.feed, diameter_mm=self.diameter, machine=machine
        )


_TOOL_FIELDS = (
    "id", "type", "name", "manufacturer", "order_code", "diameter", "teeth", "pitch",
    "point_angle", "cutting_length", "hole",
)  # fmt: skip
_RATE_FIELDS = ("vc", "vc_max", "feed", "feed_slot", "max_ap", "status", "analog_of")


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def tool_rows(folder: Path) -> dict[str, dict[str, str]]:
    rows = _read(folder / "tools.csv")
    result = {row["id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("В tools.csv повторяется id")
    return result


def load_tools(folder: Path, group: MaterialGroup) -> dict[str, Tool]:
    """Инструмент, для которого в таблице есть режимы по этой группе материала."""
    urls = {row["key"]: row["url"] for row in _read(folder / "sources.csv")}
    rows = tool_rows(folder)
    tools: dict[str, Tool] = {}
    seen = set()
    for rate in _read(folder / "rates.csv"):
        key = (rate["tool_id"], rate["group"])
        if key in seen:
            raise ValueError(f"В rates.csv повторяется строка {key}")
        seen.add(key)
        if rate["tool_id"] not in rows:
            raise ValueError(f"В tools.csv нет инструмента {rate['tool_id']}")
        if rate["group"] != group:
            continue
        row = rows[rate["tool_id"]]
        data: dict[str, object] = {k: row[k] for k in _TOOL_FIELDS if row[k]}
        data |= {k: rate[k] for k in _RATE_FIELDS if rate[k]}
        notes = (row["note"], rate["page"] and f"Режимы: {rate['page']}", rate["note"])
        data |= {
            "number": len(tools) + 1,
            "group": group,
            "kind": KIND_OF.get(row["type"]),  # type: ignore[call-overload]
            "coolant": rate["coolant"] == "yes",
            "source": urls.get(rate["source"], rate["source"]),
            "tool_source": urls.get(row["source"], row["source"]),
            "note": ". ".join(n for n in notes if n),
        }
        tools[row["id"]] = Tool.model_validate(data)
    return tools


def renumber(tools: Mapping[str, Tool], ids: Iterable[str]) -> dict[str, Tool]:
    """Отбирает инструмент для детали и нумерует его с T1 в заданном порядке."""
    return {i: tools[i].model_copy(update={"number": n}) for n, i in enumerate(ids, 1)}


def append_row(path: Path, values: Mapping[str, object]) -> None:
    """Дописывает строку, порядок столбцов берёт из заголовка файла."""
    with path.open(encoding="utf-8", newline="") as file:
        header = next(csv.reader(file))
    if unknown := values.keys() - set(header):
        raise ValueError(f"В {path.name} нет столбцов: {', '.join(sorted(unknown))}")
    with path.open("a", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, header, lineterminator="\n")
        writer.writerow({k: "" if v is None else v for k, v in values.items()})
