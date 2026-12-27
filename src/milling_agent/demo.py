"""Демо без ИИ и без подписки: от готовых решений агентов до проверенного G-кода.

python -m milling_agent.demo

Решения, которые обычно принимают агенты, лежат в `examples/demo_plate/*.json`. Всё остальное здесь
настоящее: режимы, траектории, G-код, симуляция и измерение детали по G-коду.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from milling_agent.agents.independent_qa import blockers, protocol, setups_of
from milling_agent.agents.tool_finder import TABLES
from milling_agent.agents.toolpath_planner import Built, Task, coordinates, sheet, try_build
from milling_agent.core.drawing import DrawingReport
from milling_agent.core.inspection import BlindReading
from milling_agent.core.machine import load_machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.plan_check import check_plan
from milling_agent.core.strategy import ToolpathDraft
from milling_agent.core.tool_choice import ToolSelection, check_table_choice, needs_of
from milling_agent.core.tools import load_tools, tool_rows
from milling_agent.sim.measure import measure

EXAMPLE = Path("examples/demo_plate")
MACHINE = Path("config/machines/demo.toml")
OUT = Path("out/demo")

Model = TypeVar("Model", bound=BaseModel)


class DemoError(ValueError):
    """Одна из проверок не пройдена."""


def _read(folder: Path, name: str, model: type[Model]) -> Model:
    return model.model_validate_json((folder / f"{name}.json").read_text(encoding="utf-8"))


def _need(problems: list[str], where: str) -> None:
    if problems:
        raise DemoError(f"{where}:\n- " + "\n- ".join(problems))


def make(folder: Path) -> tuple[dict[str, str], Built, str]:
    """Файлы демо по именам, сборка и протокол измерений."""
    machine = load_machine(MACHINE)
    report, plan = _read(folder, "report", DrawingReport), _read(folder, "plan", PlanDraft)
    _need(check_plan(plan, report, machine), "План")

    needs = needs_of(plan)
    tables = {group: load_tools(TABLES, group) for group in {n.group for n in needs}}
    known = {i: float(row["diameter"]) for i, row in tool_rows(TABLES).items()}
    choice = check_table_choice(_read(folder, "selection", ToolSelection), needs, tables, known)
    _need(choice.errors, "Инструмент")

    task = Task(report, plan, {}, machine)
    for need in needs:
        task.tools.update({step.key: choice.chosen[need.number] for step in need.steps})
    draft = _read(folder, "draft", ToolpathDraft)
    built, problems = try_build(draft, task)
    _need(problems, "Симуляция")
    assert built is not None

    reading = _read(folder, "reading", BlindReading)
    measured = measure(reading, setups_of(built.codes, built.builder), built.builder.size.z)
    _need(blockers(measured, built.verdict.problems, reading), "Измерение")
    files = {f"O{number}.nc": code for number, code in built.codes.items()}
    files["SETUP_SHEET.txt"] = sheet(task, draft, built) + coordinates(draft, report)
    files["PROTOCOL.txt"] = protocol(reading, measured)
    return files, built, files["PROTOCOL.txt"].splitlines()[0]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Демо: G-код для учебной детали, без ИИ")
    parser.add_argument("--out", type=Path, default=OUT, help="куда записать файлы")
    out: Path = parser.parse_args(argv).out
    if not EXAMPLE.is_dir():
        print("Запустите из папки проекта: python -m milling_agent.demo", file=sys.stderr)
        return 2
    print(f"Деталь: {EXAMPLE / 'demo_plate.png'}. Строю траектории и проверяю их.", flush=True)
    try:
        files, built, measured = make(EXAMPLE)
    except ValueError as error:
        print(f"Не прошло проверку. {error}", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8")
    print("\nСимуляция: зарезов, недорезов и столкновений нет")
    print(measured.capitalize())
    print(f"Масса детали: {built.verdict.mass_kg:.2f} кг")
    for number, minutes in built.verdict.minutes.items():
        lines = built.codes[number].count("\n")
        print(f"  O{number}.nc: {lines} строк, резание {minutes:.1f} мин")
    print(f"\nФайлы в папке {out}. Это демо: на реальном станке не запускать.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
