"""Tool Finder: план обработки -> инструмент и режимы для каждой операции.

python -m milling_agent.agents.tool_finder data/drawings/part.png
"""

import argparse
import json
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import ValidationError

from milling_agent.agents import answers, returned
from milling_agent.agents.claude import AgentError, run_agent
from milling_agent.core.machine import Machine, load_machine, machine_file
from milling_agent.core.plan import PlanDraft
from milling_agent.core.tool_choice import (
    Need,
    Result,
    Step,
    Tables,
    ToolSelection,
    check_selection,
    check_table_choice,
    cutting_for,
    needs_json,
    needs_of,
    save_found,
    steps_of,
)
from milling_agent.core.tools import Tool, load_tools, tool_rows

NAME = "Tool Finder"
PLANS = Path("out/process")
OUT = Path("out/tools")
MACHINE = machine_file()
CATALOGS = Path("config/catalogs.md")
TABLES = Path("config/tools")
ROLE = Path(__file__).with_suffix(".md")
ATTEMPTS = 3
_STATUS = {
    "datasheet": "режимы из каталога",
    "analog": "режимы от похожего инструмента",
    "assumption": "ДОПУЩЕНИЕ, источника нет",
}


def result_path(drawing: Path) -> Path:
    return drawing.with_name(f"{drawing.stem}_tools.txt")


def find_tools(
    folder: Path, needs: list[Need], tables: Tables, note: str = ""
) -> tuple[ToolSelection, Result]:
    """Сначала только таблица, интернет закрыт. Каталоги - лишь для того, чего в ней нет."""
    previous = folder / "previous_selection.json"
    if not note:
        previous.unlink(missing_ok=True)
    known = {i: float(row["diameter"]) for i, row in tool_rows(TABLES).items()}

    def ask(
        task: str, check: Callable[[ToolSelection], Result], *, web: bool
    ) -> tuple[ToolSelection, Result]:
        for attempt in range(1, ATTEMPTS + 1):
            files = "\n".join(str(f.resolve()) for f in sorted(folder.iterdir()))
            answer = run_agent(ROLE, f"{task}\nФайлы:\n{files}", folder, ToolSelection, web=web)
            result = check(answer)
            if not result.errors or attempt == ATTEMPTS:
                break
            print(f"Проверка нашла ошибок: {len(result.errors)}. Агент исправляет.", flush=True)
            previous.write_text(answer.model_dump_json(indent=2), encoding="utf-8")
            task = "Исправь previous_selection.json. Ошибки:\n- " + "\n- ".join(result.errors)
            task += "" if web else "\nПока только таблица, интернета нет."
        return answer, result

    chosen, result = ask(
        "Шаг 1. Подбери инструмент только из таблицы, интернета нет." + note,
        lambda s: check_table_choice(s, needs, tables, known),
        web=False,
    )
    missing = {c.need: c.reason for c in chosen.choices if c.tool_id is None}
    if result.errors:
        return chosen, result
    if not missing:
        print("Всё нашлось в таблице, интернет не понадобился.", flush=True)
        return chosen, result
    print("В таблице нет, агент ищет в каталогах только это:", flush=True)
    for need in needs:
        if need.number in missing:
            t = need.tool
            print(
                f"  - {t.kind} D{t.diameter_mm:g}, {need.group}: {missing[need.number]}", flush=True
            )
    kept = {c.need: c.tool_id for c in chosen.choices if c.tool_id is not None}

    def complete(answer: ToolSelection) -> Result:
        full = check_selection(answer, needs, tables, known)
        now = {c.need: c.tool_id for c in answer.choices}
        full.errors.extend(
            f"требование {n}: уже выбран {i} из таблицы, не меняй"
            for n, i in kept.items()
            if now.get(n) != i
        )
        return full

    previous.write_text(chosen.model_dump_json(indent=2), encoding="utf-8")
    numbers = ", ".join(str(n) for n in sorted(missing))
    return ask(
        f"Шаг 2. Найди в каталогах инструмент для требований {numbers}. Остальные ответы перенеси "
        "из previous_selection.json без изменений." + note,
        complete,
        web=True,
    )


def _table_json(needs: list[Need], tables: Tables) -> str:
    """Только те виды инструмента, которые нужны плану: вся таблица агенту ни к чему."""
    wanted = {(n.group, n.tool.kind) for n in needs}
    rows = {
        group: [
            t.model_dump(
                exclude_none=True, exclude={"number", "group", "kind", "source", "tool_source"}
            )
            for t in table.values()
            if (group, t.type) in wanted
        ]
        for group, table in tables.items()
    }
    return json.dumps(rows, ensure_ascii=False, indent=1)


def _tool_lines(tool: Tool, need: Need, reason: str, new: bool) -> list[str]:
    head = f"T{tool.number} {tool.name}" + (f", {tool.order_code}" if tool.order_code else "")
    lines = [head + ("  <-- НОВЫЙ, проверьте по ссылке" if new else "")]
    unit = "мм/зуб" if tool.kind == "mill" else "мм/об"
    feed = f", подача {tool.feed:g} {unit}" if tool.feed else f", шаг {tool.pitch:g} мм"
    lines.append(f"    {tool.group}: Vc {tool.vc:g} м/мин{feed}, {_STATUS[tool.status]}")
    if tool.analog_of:
        lines.append(f"    Режимы взяты у: {tool.analog_of}")
    if tool.cutting_length is None:
        lines.append(f"    Длина не проверена, нужно от {need.tool.min_cutting_length_mm:g} мм")
    lines.append(f"    Почему: {reason}")
    if tool.source:
        lines.append(f"    Режимы: {tool.source}")
    if tool.tool_source and tool.tool_source != tool.source:
        lines.append(f"    Размеры: {tool.tool_source}")
    if tool.note:
        lines.append(f"    {tool.note}")
    return lines


def _step_line(step: Step, tool: Tool | None, machine: Machine) -> str:
    head = f"  {step.index:>2}. {step.operation.name}: "
    if tool is None:
        return head + "ИНСТРУМЕНТ НЕ НАЙДЕН"
    data = cutting_for(step.operation, tool, machine)
    limit = f"  (ограничено: {', '.join(data.limited_by)})" if data.limited_by else ""
    return head + f"T{tool.number} {tool.name}, S{data.rpm} F{data.feed_mm_min:.0f}{limit}"


def as_text(
    plan: PlanDraft,
    needs: list[Need],
    selection: ToolSelection,
    result: Result,
    machine: Machine,
) -> str:
    lines = ["ИНСТРУМЕНТ И РЕЖИМЫ", "ДЕМО. На реальном станке не запускать.", ""]
    lines.append(f"Материал детали: {plan.stock.material}, {plan.stock.material_group}")
    for p in (s.preparation for s in plan.setups if s.preparation):
        lines.append(f"Материал плиты: {p.material}, {p.material_group}")
    lines.append(f"Станок: {machine.name}")
    if result.errors:
        lines += ["", "ПОДБОР НЕ ПРОШЁЛ ПРОВЕРКУ", *(f"  - {e}" for e in result.errors)]
    chosen = {c.need: c for c in selection.choices}
    new = {(t.id, t.material_group) for t in selection.new_tools}
    tool_for: dict[str, Tool | None] = {}
    lines += ["", "ИНСТРУМЕНТ"]
    shown: set[tuple[str, str]] = set()
    for need in needs:
        choice = chosen.get(need.number)
        tool = result.chosen.get(need.number)
        tool_for |= {s.key: tool for s in need.steps}
        if tool is None:
            t = need.tool
            reason = choice.reason if choice else "агент не ответил"
            lines += ["", f"НЕ НАЙДЕН: {t.kind} D{t.diameter_mm:g}, {need.group}", f"    {reason}"]
        elif choice and (tool.id, tool.group) not in shown:
            shown.add((tool.id, tool.group))
            is_new = (tool.id, tool.group) in new
            lines += ["", *_tool_lines(tool, need, choice.reason, is_new)]
    place: tuple[int, bool] | None = None
    for step in steps_of(plan):
        if (step.setup, step.preparation) != place:
            place = (step.setup, step.preparation)
            title = "ПОДГОТОВКА ПЛИТЫ ДЛЯ УСТАНОВКИ" if step.preparation else "УСТАНОВКА"
            lines += ["", f"{title} {step.setup}"]
        lines.append(_step_line(step, tool_for.get(step.key), machine))
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Подбирает инструмент и считает режимы")
    parser.add_argument("drawing", type=Path, help="тот же файл, что для drawing_analyst")
    drawing: Path = parser.parse_args(argv).drawing
    source = PLANS / drawing.stem / "plan.json"
    if not source.is_file():
        print(f"Сначала составьте план: нет {source}", file=sys.stderr)
        return 2
    folder = OUT / drawing.stem
    folder.mkdir(parents=True, exist_ok=True)
    qa = answers.answers_path(drawing)
    try:
        machine = load_machine(MACHINE)
        try:
            plan = PlanDraft.model_validate_json(source.read_text(encoding="utf-8"))
        except ValidationError:
            raise ValueError("План старого формата, запустите process_planner ещё раз") from None
        needs = needs_of(plan)
        tables = {n.group: load_tools(TABLES, n.group) for n in needs}
        previous = folder / "previous_selection.json"
        if (folder / "selection.json").is_file():
            (folder / "selection.json").replace(previous)
        note = returned.note(drawing.stem, "tool_finder", previous)
        for old in ("selection.json", "chosen.json"):
            (folder / old).unlink(missing_ok=True)
        (folder / "needs.json").write_text(needs_json(needs), encoding="utf-8")
        (folder / "tools.json").write_text(_table_json(needs, tables), encoding="utf-8")
        shutil.copyfile(CATALOGS, folder / "catalogs.md")
        text = qa.read_text(encoding="utf-8") if qa.is_file() else "Вопросов не было.\n"
        (folder / "answers.txt").write_text(text, encoding="utf-8")
        print(
            f"Требований к инструменту: {len(needs)}. Агент подбирает из таблицы. "
            "Делать ничего не нужно.",
            flush=True,
        )
        selection, result = find_tools(folder, needs, tables, note)
        items = answers.add(qa, NAME, selection.questions)
    except (AgentError, ValueError) as error:
        print(f"Не получилось. {error}", file=sys.stderr)
        return 1
    (folder / "selection.json").write_text(selection.model_dump_json(indent=2), encoding="utf-8")
    text = as_text(plan, needs, selection, result, machine)
    waiting = [i for i in items if not i.answer]
    if waiting:
        text += f"\nЖДУТ ОТВЕТА, файл {qa.name}\n"
        text += "".join(f"  - [{i.agent}] {i.question}\n" for i in waiting)
    target = result_path(drawing)
    target.write_text(text, encoding="utf-8")
    print(f"\n{text}")
    if selection.new_tools and not result.errors:
        save_found(TABLES, selection.new_tools)
        print(f"Новых строк: {len(selection.new_tools)}. Добавлены в {TABLES}")
    chosen = {str(n): t.model_dump(mode="json") for n, t in result.chosen.items()}
    (folder / "chosen.json").write_text(
        json.dumps(chosen, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Готово. Записано в {target}")
    if result.errors:
        print("Подбор не прошёл проверку:\n- " + "\n- ".join(result.errors), file=sys.stderr)
    return 1 if result.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
