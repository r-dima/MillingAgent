"""Drawing Analyst: чертёж -> файл с анализом рядом с чертежом.

python -m milling_agent.agents.drawing_analyst data/drawings/part.png
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from milling_agent.agents import answers, returned
from milling_agent.agents.claude import AgentError, run_agent
from milling_agent.agents.drawing_input import prepare
from milling_agent.agents.drawing_score import score
from milling_agent.core.drawing import Dimension, DrawingReport
from milling_agent.core.model3d import find_model, read_model

OUT = Path("out/drawing")
EVALS = Path("evals")
ROLE = Path(__file__).with_suffix(".md")


def result_path(drawing: Path) -> Path:
    """Итог анализа лежит рядом с чертежом."""
    return drawing.with_name(f"{drawing.stem}_analysis.txt")


def problems(report: DrawingReport) -> list[str]:
    """Проверка кодом: что нельзя передавать дальше без человека."""
    found = [f"вопрос: {q.subject}. {q.question}" for q in report.questions]
    unsure = [d for d in report.dimensions() if d.confidence == "unsure"]
    found += [f"прочитано неуверенно: {d.meaning}, «{d.written}»" for d in unsure]
    if unsure and not report.questions:
        found.append("агент нарушил правило: есть сомнения, но нет ни одного вопроса")
    if report.material is None or report.material.confidence == "unsure":
        found.append("материал не прочитан уверенно")
    if len(report.overall) < 3:
        found.append("габарит неполный: нужны три размера")
    return found


def _line(d: Dimension) -> str:
    count = f"{d.quantity} x " if d.quantity > 1 else ""
    mark = "" if d.confidence == "certain" else "  <-- НЕУВЕРЕННО"
    mark += "  (из 3D-модели)" if d.source == "model" else ""
    return f"  - {d.meaning}: {count}{d.written} [{d.nominal:g} {d.unit}] ({d.location}){mark}"


def as_text(report: DrawingReport) -> str:
    title = report.title.written if report.title else "не прочитано"
    material = report.material.written if report.material else "не прочитан"
    lines = [f"ЧЕРТЁЖ: {title}", f"Материал: {material}", f"Масса: {report.mass_kg} кг"]
    lines += ["", "Габарит", *map(_line, report.overall)]
    for f in report.features:
        through = {True: "сквозное", False: "глухое", None: "сквозное или нет, не указано"}
        lines += ["", f"{f.name}, {f.quantity} шт., {through[f.through]}"]
        lines += [f"  сторона: {f.side}"] if f.side else []
        lines += [f"  шероховатость: {f.roughness}"] if f.roughness else []
        lines += [f"  из 3D-модели: {f.from_model}"] if f.from_model else []
        lines += map(_line, f.dimensions)
    lines += ["", "Требования", *(f"  - {n}" for n in report.notes)]
    found = problems(report)
    lines += ["", "НУЖЕН ОТВЕТ ЧЕЛОВЕКА" if found else "Вопросов нет", *(f"  - {p}" for p in found)]
    for q in report.questions:
        lines += [f"  {q.subject}: варианты: {', '.join(q.options) or 'нет'}"]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Читает чертёж и записывает результат рядом с ним")
    parser.add_argument("drawing", type=Path, help="PNG, JPG, WEBP или PDF")
    drawing: Path = parser.parse_args(argv).drawing
    if not drawing.is_file():
        print(f"Нет файла {drawing}", file=sys.stderr)
        return 2
    folder = OUT / drawing.stem
    try:
        files = prepare(drawing, folder)
        print(
            "Агент читает чертёж, это займёт несколько минут. Делать ничего не нужно.", flush=True
        )
        model_file = find_model(drawing)
        data = folder / "model.json"
        data.unlink(missing_ok=True)
        if model_file:
            facts = json.dumps(read_model(model_file).as_dict(), ensure_ascii=False, indent=1)
            data.write_text(facts, encoding="utf-8")
            files.append(data)
            print(f"Рядом найдена 3D-модель {model_file.name}, главным остаётся чертёж.")
        task = "Прочитай чертёж. Файлы:\n" + "\n".join(str(f.resolve()) for f in files)
        previous = folder / "previous_report.json"
        if not returned.pending(drawing.stem, "drawing_analyst"):
            previous.unlink(missing_ok=True)
        elif (folder / "report.json").is_file():
            (folder / "report.json").replace(previous)
        if previous.is_file():
            task += f"\n{previous.resolve()}"
        known = [i for i in answers.load(answers.answers_path(drawing)) if i.answer]
        if asked := [i for i in known if i.agent == "Drawing Analyst"]:
            task += "\nЧеловек уже ответил, об этом больше не спрашивай:"
            task += "".join(f"\n- {i.question} Ответ: {i.answer}" for i in asked)
        task += returned.note(drawing.stem, "drawing_analyst", previous)
        report = run_agent(ROLE, task, folder, DrawingReport)
    except (AgentError, ValueError) as error:
        print(f"Не получилось. {error}", file=sys.stderr)
        return 1
    (folder / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    text = as_text(report)
    qa = answers.answers_path(drawing)
    answers.add(qa, "Drawing Analyst", report.questions)
    target = result_path(drawing)
    target.write_text(text, encoding="utf-8")
    print(f"\n{text}")
    reference = EVALS / f"{drawing.stem}.json"
    if reference.is_file():
        print(score(report, reference).as_text())
    print(f"Готово. Записано в {target}")
    if report.questions:
        print(f"Ответы на вопросы впишите в {qa}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
