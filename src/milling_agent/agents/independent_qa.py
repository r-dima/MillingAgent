"""Independent QA: чертёж и готовый G-код -> заключение, с правом вето.

python -m milling_agent.agents.independent_qa data/drawings/part.png
"""

import argparse
import json
import re
import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from milling_agent.agents import answers
from milling_agent.agents.claude import AgentError, run_agent
from milling_agent.agents.drawing_input import prepare
from milling_agent.agents.toolpath_planner import OUT as TOOLPATHS
from milling_agent.agents.toolpath_planner import Task, load_task, result_folder
from milling_agent.cam.build import FIXTURE_PROGRAM, Builder
from milling_agent.core.inspection import BlindReading, QaVerdict
from milling_agent.core.plan_check import part_size, stock_of
from milling_agent.core.strategy import ToolpathDraft
from milling_agent.sim.gcode import GCodeError, parse
from milling_agent.sim.measure import Measured, Setup, measure
from milling_agent.sim.verify import verify

NAME = "Independent QA"
OUT = Path("out/qa")
SHOP_RULES = Path("config/shop_rules.md")
READER = Path(__file__).with_name("qa_reader.md")
ROLE = Path(__file__).with_suffix(".md")
_RETURN = {
    "drawing_analyst": "Drawing Analyst",
    "process_planner": "Process Planner",
    "tool_finder": "Tool Finder",
    "toolpath_planner": "Toolpath Planner",
    "human": "человек",
    "nobody": "",
}


def result_path(drawing: Path) -> Path:
    return drawing.with_name(f"{drawing.stem}_qa.txt")


def load_codes(folder: Path) -> dict[int, str]:
    """Проверяются сами файлы, которые получит станок, а не то, что помнит программа."""
    codes = {}
    for path in sorted(folder.glob("O*.nc")):
        number = re.match(r"O(\d+)_", path.name)
        if number is None:
            raise ValueError(f"Непонятное имя программы: {path.name}")
        codes[int(number[1])] = path.read_text(encoding="ascii")
        twin = path.with_suffix(".txt")
        if not twin.is_file() or twin.read_text(encoding="ascii") != codes[int(number[1])]:
            raise ValueError(f"{path.name} и {twin.name} отличаются")
    if not codes:
        raise ValueError(f"Сначала запустите toolpath_planner: нет программ в {folder}")
    return codes


def load_builder(stem: str, task: Task) -> Builder:
    source = TOOLPATHS / stem / "draft.json"
    if not source.is_file():
        raise ValueError(f"Сначала запустите toolpath_planner: нет {source}")
    try:
        draft = ToolpathDraft.model_validate_json(source.read_text(encoding="utf-8"))
    except ValidationError:
        raise ValueError("Задание старого формата, запустите toolpath_planner ещё раз") from None
    stock = stock_of(task.plan, task.report)
    return Builder(task.plan, draft, task.tools, task.machine, part_size(task.report), stock)


def setups_of(codes: dict[int, str], builder: Builder) -> list[Setup]:
    result = []
    for s in builder.plan.setups:
        if 1000 + s.number not in codes:
            raise ValueError(f"Нет программы установки {s.number}")
        if s.preparation and FIXTURE_PROGRAM + s.number not in codes:
            raise ValueError(f"Нет программы плиты для установки {s.number}")
        tools = {
            builder.tools[k.key].number: builder.tools[k.key]
            for k in builder.steps
            if k.setup == s.number and not k.preparation
        }
        path = parse(codes[1000 + s.number])
        if unknown := {seg.tool for seg in path} - tools.keys():
            raise ValueError(f"Установка {s.number}: в программе неизвестный инструмент {unknown}")
        result.append(Setup(s.number, builder.jobs[s.number].frame, path, tools))
    return result


def protocol(reading: BlindReading, measured: Measured) -> str:
    lines = [f"ПРОТОКОЛ ИЗМЕРЕНИЙ: сошлось {len(measured.rows) - len(measured.failed)}"]
    lines[0] += f" из {len(measured.rows)}"
    for r in measured.rows:
        lines.append(f"  {'OK ' if r.ok else 'НЕТ'} {r.what}: нужно {r.expected}; {r.measured}")
    unsure = [i.written for i in reading.items if not i.certain]
    if unsure:
        lines += ["", "На чертеже прочитано неуверенно: " + "; ".join(unsure)]
    rough = [f"{i.written}: {i.roughness}" for i in reading.items if i.roughness]
    if rough:
        lines += ["", "Шероховатость по чертежу, по G-коду не измеряется:"]
        lines += [f"  - {r}" for r in rough]
    if reading.requirements:
        lines += ["", "Другие требования чертежа:", *(f"  - {r}" for r in reading.requirements)]
    return "\n".join(lines) + "\n"


def blockers(measured: Measured, problems: list[str], reading: BlindReading) -> list[str]:
    """Причины не выпускать, которые агент отменить не может."""
    found = [f"{r.what}: нужно {r.expected}, получилось {r.measured}" for r in measured.failed]
    found += problems
    found += [f"прочитано неуверенно: {i.written}" for i in reading.items if not i.certain]
    return found


def as_text(verdict: QaVerdict, stops: list[str], table: str) -> str:
    accepted = verdict.decision == "accept" and not stops
    lines = [f"ЗАКЛЮЧЕНИЕ КОНТРОЛЯ: {'ПРИНЯТО' if accepted else 'НЕ ПРИНЯТО'}"]
    lines += ["ДЕМО. На реальном станке не запускать.", "", verdict.summary]
    if stops:
        lines += ["", "Не сошлось при измерении и симуляции:", *(f"  - {s}" for s in stops)]
    for title, level in (("Причины отказа", "reject"), ("Замечания", "remark")):
        chosen = [f for f in verdict.findings if f.severity == level]
        if chosen:
            lines += ["", f"{title}:"]
        for f in chosen:
            back = _RETURN[f.return_to]
            lines.append(f"  - {f.subject}. {f.evidence}" + (f" Вернуть: {back}." if back else ""))
    if verdict.not_checked:
        lines += ["", "Проверить нельзя, только на готовой детали:"]
        lines += [f"  - {n}" for n in verdict.not_checked]
    return "\n".join(lines) + f"\n\n{table}"


def _files(folder: Path) -> str:
    return "Файлы:\n" + "\n".join(str(f.resolve()) for f in sorted(folder.iterdir()))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Независимый контроль готового G-кода")
    parser.add_argument("drawing", type=Path, help="тот же файл, что для drawing_analyst")
    drawing: Path = parser.parse_args(argv).drawing
    folder, qa = OUT / drawing.stem, answers.answers_path(drawing)
    try:
        task = load_task(drawing.stem)
        builder = load_builder(drawing.stem, task)
        codes = load_codes(result_folder(drawing))
        setups = setups_of(codes, builder)
        if folder.exists():
            shutil.rmtree(folder)  # чтение вслепую: старых результатов рядом быть не должно
        prepare(drawing, folder)
        known = "\n\n".join(
            f"Вопрос: {i.question}\nОтвет: {i.answer}" for i in answers.load(qa) if i.answer
        )
        (folder / "answers.txt").write_text(known or "Ответов нет.\n", encoding="utf-8")
        print("Шаг 1. Контролёр читает чертёж вслепую. Делать ничего не нужно.", flush=True)
        reading = run_agent(
            READER, f"Прочитай чертёж для контроля.\n{_files(folder)}", folder, BlindReading
        )
        print("Шаг 2. Код измеряет деталь по файлам G-кода.", flush=True)
        measured = measure(reading, setups, builder.size.z)
        checked = verify(codes, builder, task.report)
        table = protocol(reading, measured)
        (folder / "protocol.txt").write_text(table, encoding="utf-8")
        problems = "\n".join(f"- {p}" for p in checked.problems) or "Замечаний нет."
        (folder / "simulation.txt").write_text(
            f"Симуляция всех программ: зарез, недорез, губки, плита, пальцы, болты, прихваты.\n"
            f"{problems}\nМасса детали {checked.mass_kg:.2f} кг\n",
            encoding="utf-8",
        )
        shutil.copyfile(SHOP_RULES, folder / "shop_rules.md")
        shutil.copyfile(result_folder(drawing) / "SETUP_SHEET.txt", folder / "SETUP_SHEET.txt")
        for program in result_folder(drawing).glob("O*.txt"):
            shutil.copyfile(program, folder / program.name)
        print("Шаг 3. Контролёр выносит решение.", flush=True)
        verdict = run_agent(ROLE, f"Вынеси заключение.\n{_files(folder)}", folder, QaVerdict)
        waiting = [i for i in answers.add(qa, NAME, verdict.questions) if not i.answer]
    except (AgentError, GCodeError, ValueError, OSError) as error:
        print(f"Не получилось. {error}", file=sys.stderr)
        return 2
    stops = blockers(measured, checked.problems, reading)
    (folder / "reading.json").write_text(reading.model_dump_json(indent=2), encoding="utf-8")
    (folder / "stops.json").write_text(json.dumps(stops, ensure_ascii=False), encoding="utf-8")
    (folder / "verdict.json").write_text(verdict.model_dump_json(indent=2), encoding="utf-8")
    text = as_text(verdict, stops, table)
    if waiting:
        text += f"\nЖДУТ ОТВЕТА, файл {qa.name}\n"
        text += "".join(f"  - [{i.agent}] {i.question}\n" for i in waiting)
    target = result_path(drawing)
    target.write_text(text, encoding="utf-8")
    print(f"\n{text}\nЗаписано в {target}")
    return 0 if verdict.decision == "accept" and not stops else 1


if __name__ == "__main__":
    raise SystemExit(main())
