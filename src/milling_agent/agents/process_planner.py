"""Process Planner: отчёт о чертеже -> установки, крепление и операции.

python -m milling_agent.agents.process_planner data/drawings/part.png
"""

import argparse
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from milling_agent.agents import answers, returned
from milling_agent.agents.claude import AgentError, run_agent
from milling_agent.core.drawing import DrawingReport
from milling_agent.core.machine import load_machine, machine_file
from milling_agent.core.plan import PlanDraft, PlannedOperation
from milling_agent.core.plan_check import check_plan, stock_of

NAME = "Process Planner"
DRAWINGS = Path("out/drawing")
OUT = Path("out/process")
MACHINE = machine_file()
SHOP_RULES = Path("config/shop_rules.md")
ROLE = Path(__file__).with_suffix(".md")
ATTEMPTS = 3
_HOLDING = {"vise": "в тисках", "fixture_plate": "на плите-приспособлении"}


def result_path(drawing: Path) -> Path:
    return drawing.with_name(f"{drawing.stem}_process.txt")


def make_plan(
    folder: Path, report: DrawingReport, machine_file: Path, note: str = ""
) -> tuple[PlanDraft, list[str]]:
    """План и замечания, которые агент не исправил за отведённые попытки."""
    machine = load_machine(machine_file)
    previous = folder / "previous_plan.json"
    if not note:
        previous.unlink(missing_ok=True)
    task = "Составь план обработки." + note
    for attempt in range(1, ATTEMPTS + 1):
        files = "\n".join(str(f.resolve()) for f in sorted(folder.iterdir()))
        plan = run_agent(ROLE, f"{task}\nФайлы:\n{files}", folder, PlanDraft)
        errors = check_plan(plan, report, machine)
        if not errors or attempt == ATTEMPTS:
            break
        print(f"Проверка нашла ошибок: {len(errors)}. Агент исправляет план.", flush=True)
        previous.write_text(plan.model_dump_json(indent=2), encoding="utf-8")
        task = "Исправь previous_plan.json. Ошибки:\n- " + "\n- ".join(errors)
    return plan, errors


def _operation(number: int, op: PlannedOperation) -> list[str]:
    t = op.tool
    bound = "" if t.diameter_is == "exact" else "не больше "
    pitch = f", шаг {t.thread_pitch_mm:g}" if t.thread_pitch_mm else ""
    lines = [
        f"  {number:>2}. {op.name}",
        f"      {op.description}",
        f"      Инструмент: {t.kind}, {bound}D{t.diameter_mm:g}{pitch}, "
        f"режущая часть от {t.min_cutting_length_mm:g} мм. {t.requirements}",
        f"      Почему: {op.basis.text}",
    ]
    if op.stop_after:
        lines.append(f"      >>> M00, СТОП: {op.stop_after}")
    return lines


def as_text(plan: PlanDraft, report: DrawingReport, errors: list[str]) -> str:
    title = report.title.written if report.title else "деталь"
    lines = [f"ПЛАН ОБРАБОТКИ: {title}", "ДЕМО. На реальном станке не запускать.", ""]
    s = plan.stock
    lines.append(f"Материал: {s.material}, группа {s.material_group}")
    try:
        stock = stock_of(plan, report)
        size = stock.size
        lines.append(f"Заготовка: {size.x:g} x {size.y:g} x {size.z:g} мм, {stock.mass_kg:.1f} кг")
    except ValueError as error:
        lines.append(f"Заготовка не посчитана: {error}")
    lines += [f"Почему: {s.basis.text}", f"Установок: {len(plan.setups)}"]
    lines += [f"  {p.number}. {p.title}: {_HOLDING[p.holding]}" for p in plan.setups]
    if errors:
        lines += ["", "ПЛАН НЕ ПРОШЁЛ ПРОВЕРКУ", *(f"  - {e}" for e in errors)]
    if plan.alternatives:
        lines += ["", "СХЕМЫ КРЕПЛЕНИЯ", *(f"  - {a}" for a in plan.alternatives)]
    for p in plan.setups:
        if p.preparation:
            lines += ["", f"ПОДГОТОВКА ПЛИТЫ ДЛЯ УСТАНОВКИ {p.number}"]
            lines += [f"Материал плиты: {p.preparation.material}, {p.preparation.material_group}"]
            lines += [f"Крепление плиты: {p.preparation.holding}"]
            lines += [f"  - {r}" for r in p.preparation.requirements]
            for n, op in enumerate(p.preparation.operations, 1):
                lines += _operation(n, op)
        lines += ["", f"УСТАНОВКА {p.number}: {p.title}", f"Крепление: {_HOLDING[p.holding]}"]
        lines += [f"Сверху: {p.up_side}", f"База: {p.locating}", f"Зажим: {p.clamping}"]
        lines += [f"Ноль: {p.zero}", f"Почему: {p.basis.text}"]
        for b in p.bolts:
            many = f"по {b.count} в угол" if b.place == "offcut_corners" else f"{b.count} шт."
            lines.append(
                f"Болты «{b.name}»: M{b.thread_mm:g}, {many}, операции {b.first_operation}-"
                f"{b.last_operation}. {b.reason}"
            )
        for n, op in enumerate(p.operations, 1):
            lines += _operation(n, op)
    if plan.manual_work:
        lines += ["", "ПОСЛЕ СТАНКА, ВРУЧНУЮ", *(f"  - {w}" for w in plan.manual_work)]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Составляет план обработки по отчёту о чертеже")
    parser.add_argument("drawing", type=Path, help="тот же файл, что для drawing_analyst")
    drawing: Path = parser.parse_args(argv).drawing
    source = DRAWINGS / drawing.stem / "report.json"
    if not source.is_file():
        print(f"Сначала прочитайте чертёж: нет {source}", file=sys.stderr)
        return 2
    folder = OUT / drawing.stem
    folder.mkdir(parents=True, exist_ok=True)
    qa = answers.answers_path(drawing)
    try:
        report = DrawingReport.model_validate_json(source.read_text(encoding="utf-8"))
        if not qa.is_file():
            answers.add(qa, "Drawing Analyst", report.questions)
        open_questions = [i for i in answers.load(qa) if not i.answer]
        previous = folder / "previous_plan.json"
        if (folder / "plan.json").is_file():
            (folder / "plan.json").replace(previous)
        note = returned.note(drawing.stem, "process_planner", previous)
        shutil.copyfile(source, folder / "drawing.json")
        shutil.copyfile(SHOP_RULES, folder / "shop_rules.md")
        shutil.copyfile(MACHINE, folder / "machine.toml")
        text = qa.read_text(encoding="utf-8") if qa.is_file() else "Вопросов не было.\n"
        (folder / "answers.txt").write_text(text, encoding="utf-8")
        print("Агент составляет план, это займёт несколько минут. Делать ничего не нужно.")
        if open_questions:
            print(f"Без ответа вопросов: {len(open_questions)}, агент возьмёт запасной вариант.")
        sys.stdout.flush()
        plan, errors = make_plan(folder, report, MACHINE, note)
        items = answers.add(qa, NAME, plan.questions)
    except (AgentError, ValueError) as error:
        print(f"Не получилось. {error}", file=sys.stderr)
        return 1
    (folder / "plan.json").write_text(plan.model_dump_json(indent=2), encoding="utf-8")
    text = as_text(plan, report, errors)
    waiting = [i for i in items if not i.answer]
    if waiting:
        text += f"\nЖДУТ ОТВЕТА, файл {qa.name}\n"
        text += "".join(f"  - {i.question}\n" for i in waiting)
    target = result_path(drawing)
    target.write_text(text, encoding="utf-8")
    print(f"\n{text}\nГотово. Записано в {target}")
    if errors:
        print("План не прошёл проверку:\n- " + "\n- ".join(errors), file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
