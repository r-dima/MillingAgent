"""Подбор инструмента: что нужно плану, что выбрал Tool Finder и проверка выбора кодом."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from milling_agent.core.cutting import CuttingData
from milling_agent.core.drawing import Question
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft, PlannedOperation, ToolNeed
from milling_agent.core.tools import (
    KIND_OF,
    MaterialGroup,
    Tool,
    ToolKind,
    append_row,
    tool_rows,
)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FoundTool(_Model):
    """Новая строка таблицы: инструмент и его режимы для одной группы материала."""

    id: str
    material_group: MaterialGroup
    type: ToolKind
    name: str
    manufacturer: str
    order_code: str
    diameter_mm: float
    teeth: int | None
    pitch_mm: float | None
    point_angle_deg: float | None
    cutting_length_mm: float
    hole: Literal["", "through", "blind", "any"]
    max_ap_mm: float | None
    vc_m_min: float
    feed: float | None
    """Фрезы - мм/зуб, осевой инструмент - мм/об, метчик - null."""
    feed_slot: float | None
    coolant: bool
    status: Literal["datasheet", "analog"]
    analog_of: str | None
    source: str
    page: str
    note: str


class Choice(_Model):
    need: int
    tool_id: str | None
    reason: str


class ToolSelection(_Model):
    choices: list[Choice]
    new_tools: list[FoundTool]
    questions: list[Question]


@dataclass(frozen=True)
class Step:
    """Операция плана и её место: установка или подготовка плиты к ней."""

    setup: int
    preparation: bool
    group: MaterialGroup
    index: int
    operation: PlannedOperation

    @property
    def key(self) -> str:
        return f"{self.setup}{'P' if self.preparation else ''}.{self.index}"


@dataclass(frozen=True)
class Need:
    number: int
    group: MaterialGroup
    tool: ToolNeed
    steps: tuple[Step, ...]


def steps_of(plan: PlanDraft) -> list[Step]:
    result = []
    for s in plan.setups:
        if s.preparation:
            group = s.preparation.material_group
            for i, op in enumerate(s.preparation.operations, 1):
                result.append(Step(s.number, True, group, i, op))
        for i, op in enumerate(s.operations, 1):
            result.append(Step(s.number, False, plan.stock.material_group, i, op))
    return result


def needs_of(plan: PlanDraft) -> list[Need]:
    """Одинаковые требования объединяются: длина берётся наибольшая."""
    groups: dict[tuple[object, ...], list[Step]] = {}
    for step in steps_of(plan):
        t = step.operation.tool
        key = (step.group, t.kind, t.diameter_mm, t.diameter_is, t.thread_pitch_mm)
        groups.setdefault(key, []).append(step)
    needs = []
    for number, steps in enumerate(groups.values(), 1):
        tools = [s.operation.tool for s in steps]
        merged = tools[0].model_copy(
            update={
                "min_cutting_length_mm": max(t.min_cutting_length_mm for t in tools),
                "requirements": "; ".join(dict.fromkeys(t.requirements for t in tools)),
            }
        )
        needs.append(Need(number, steps[0].group, merged, tuple(steps)))
    return needs


def needs_json(needs: list[Need]) -> str:
    rows = [
        {
            "need": n.number,
            "material_group": n.group,
            **n.tool.model_dump(),
            "operations": [s.operation.name for s in n.steps],
        }
        for n in needs
    ]
    return json.dumps(rows, ensure_ascii=False, indent=2)


def as_tool(found: FoundTool) -> Tool:
    return Tool(
        number=1,
        id=found.id,
        group=found.material_group,
        type=found.type,
        kind=KIND_OF[found.type],
        name=found.name.upper(),
        manufacturer=found.manufacturer,
        order_code=found.order_code,
        diameter=found.diameter_mm,
        teeth=found.teeth,
        pitch=found.pitch_mm,
        point_angle=found.point_angle_deg,
        cutting_length=found.cutting_length_mm,
        hole=found.hole,
        vc=found.vc_m_min,
        feed=found.feed,
        feed_slot=found.feed_slot,
        max_ap=found.max_ap_mm,
        coolant=found.coolant,
        status=found.status,
        analog_of=found.analog_of or "",
        source=found.source,
        tool_source=found.source,
        note=f"{found.page}. {found.note}".strip(),
    )


@dataclass(frozen=True)
class Result:
    chosen: dict[int, Tool]
    """Инструмент по номеру требования. T присвоен в порядке первого применения."""
    errors: list[str]


Tables = Mapping[MaterialGroup, Mapping[str, Tool]]


def check_selection(
    selection: ToolSelection,
    needs: list[Need],
    tables: Tables,
    known: Mapping[str, float],
    *,
    final: bool = True,
) -> Result:
    """known - диаметры всего инструмента из tools.csv, в том числе без режимов для этих групп."""
    errors: list[str] = []
    tools = {(group, i): t for group, table in tables.items() for i, t in table.items()}
    group_of = {n.number: n.group for n in needs}
    used = {(group_of.get(c.need), c.tool_id) for c in selection.choices}
    for found in selection.new_tools:
        key = (found.material_group, found.id)
        where = f"{found.id}, {found.material_group}"
        if key in tools:
            errors.append(f"{where}: такая строка в таблице уже есть")
            continue
        if found.id in known and abs(known[found.id] - found.diameter_mm) > 1e-6:
            errors.append(f"{where}: этот id занят инструментом D{known[found.id]:g}")
        if key not in used:
            errors.append(f"{where}: новый инструмент никуда не выбран")
        if not found.source.startswith("https://"):
            errors.append(f"{where}: нужна ссылка на страницу или PDF каталога")
        if found.status == "analog" and not found.analog_of:
            errors.append(f"{where}: режимы от похожего инструмента, не указано от какого")
        try:
            tools[key] = as_tool(found)
        except ValueError as error:
            errors.append(f"{where}: {_short(error)}")

    by_need = {c.need: c for c in selection.choices}
    if len(by_need) != len(selection.choices) or set(by_need) != set(group_of):
        errors.append("на каждое требование нужен ровно один ответ")
    chosen: dict[int, Tool] = {}
    numbers: dict[str, int] = {}
    for need in needs:
        choice = by_need.get(need.number)
        if choice is None or choice.tool_id is None:
            continue
        tool = tools.get((need.group, choice.tool_id))
        if tool is None:
            errors.append(
                f"требование {need.number}: для {choice.tool_id} нет режимов по {need.group}"
            )
            continue
        errors += [f"требование {need.number}, {tool.id}: {e}" for e in _mismatch(need.tool, tool)]
        number = numbers.setdefault(tool.id, len(numbers) + 1)
        chosen[need.number] = tool.model_copy(update={"number": number})
    if final and any(c.tool_id is None for c in selection.choices) and not selection.questions:
        errors.append("инструмент не найден, но вопроса человеку нет")
    return Result(chosen, errors)


def check_table_choice(
    selection: ToolSelection, needs: list[Need], tables: Tables, known: Mapping[str, float]
) -> Result:
    """Первый проход, без интернета: только строки таблицы."""
    result = check_selection(selection, needs, tables, known, final=False)
    if selection.new_tools:
        result.errors.append("сейчас выбирай только из таблицы, new_tools должен быть пустым")
    empty = {c.need for c in selection.choices if c.tool_id is None}
    for need in needs:
        # Сквозной или глухой решает агент, остальное видно по числам.
        fit = [
            t.id
            for t in tables[need.group].values()
            if t.hole in ("", "any") and not _mismatch(need.tool, t)
        ]
        if need.number in empty and fit:
            result.errors.append(
                f"требование {need.number}: в таблице подходят {', '.join(fit)}, выбери из них"
            )
    return result


def _short(error: ValueError) -> str:
    return " ".join(line.strip() for line in str(error).splitlines()[1:3]) or str(error)


def _mismatch(need: ToolNeed, tool: Tool) -> list[str]:
    errors = []
    if tool.type != need.kind:
        errors.append(f"нужен {need.kind}, а это {tool.type}")
    if need.diameter_is == "exact" and abs(tool.diameter - need.diameter_mm) > 1e-6:
        errors.append(f"нужен D{need.diameter_mm:g}, а это D{tool.diameter:g}")
    if need.diameter_is == "maximum" and tool.diameter > need.diameter_mm:
        errors.append(f"диаметр D{tool.diameter:g} больше допустимого D{need.diameter_mm:g}")
    if need.thread_pitch_mm and tool.pitch != need.thread_pitch_mm:
        errors.append(f"шаг должен быть {need.thread_pitch_mm:g}")
    if tool.cutting_length is not None and tool.cutting_length < need.min_cutting_length_mm:
        errors.append(
            f"режущая часть {tool.cutting_length:g} мм короче нужной {need.min_cutting_length_mm:g}"
        )
    return errors


def cutting_for(operation: PlannedOperation, tool: Tool, machine: Machine) -> CuttingData:
    """Обороты и подача. Паз режется полной шириной фрезы, у него своя подача."""
    slot = operation.kind == "slot_milling" and operation.stage != "finish"
    return tool.cutting(machine, slot=slot)


def save_found(folder: Path, found: list[FoundTool]) -> None:
    """Дописывает найденное в общую таблицу с пометкой, что строку добавил агент."""
    known = tool_rows(folder).keys()
    added = set(known)
    for f in found:
        common = {"source": f.source, "page": f.page, "added_by": "agent", "note": f.note}
        if f.id not in added:
            added.add(f.id)
            append_row(
                folder / "tools.csv",
                {
                    "id": f.id, "type": f.type, "name": f.name.upper(),
                    "manufacturer": f.manufacturer, "order_code": f.order_code,
                    "diameter": f.diameter_mm, "teeth": f.teeth, "pitch": f.pitch_mm,
                    "point_angle": f.point_angle_deg, "cutting_length": f.cutting_length_mm,
                    "hole": f.hole,
                } | common,
            )  # fmt: skip
        append_row(
            folder / "rates.csv",
            {
                "tool_id": f.id, "group": f.material_group, "vc": f.vc_m_min, "feed": f.feed,
                "feed_slot": f.feed_slot, "max_ap": f.max_ap_mm,
                "coolant": "yes" if f.coolant else "no", "status": f.status,
                "analog_of": f.analog_of,
            } | common,
        )  # fmt: skip
