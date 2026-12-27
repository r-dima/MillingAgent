"""Проверка плана и цикл исправления. Команда claude подменена."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from milling_agent.agents import answers, process_planner
from milling_agent.core.drawing import DrawingReport, Question
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.plan_check import check_plan, stock_of

ROOT = Path(__file__).parents[1]


def dim(kind: str, nominal: float, written: str = "", upper: float | None = None) -> dict[str, Any]:
    return {
        "kind": kind, "meaning": "размер", "written": written or f"{nominal:g}", "unit": "mm",
        "nominal": nominal, "upper": upper, "lower": None, "quantity": 1, "location": "вид",
        "confidence": "certain",
    }  # fmt: skip


def feature(kind: str, name: str, *dimensions: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": kind, "name": name, "quantity": 1, "through": True, "side": None,
        "roughness": None, "dimensions": list(dimensions),
    }  # fmt: skip


REPORT = DrawingReport.model_validate(
    {
        "title": None, "material": None, "mass_kg": None, "scale": None, "views": [],
        "overall": [dim("length", 18), dim("length", 200), dim("length", 100)],
        "features": [
            feature("threaded_hole", "Резьба", dim("thread", 16, "M16-7H")),
            feature("hole", "Отверстие", dim("diameter", 12, upper=0.018)),
        ],
        "general_roughness": None, "general_tolerance": None, "notes": [],
        "questions": [{"subject": "Фаска", "question": "Нужна?", "options": ["да", "нет"]}],
    }
)  # fmt: skip
BASIS = {"kind": "decision", "text": "потому что"}


def op(kind: str, tool: str, diameter: float, name: str, **more: Any) -> dict[str, Any]:
    pitch = more.pop("pitch", None)
    base = {
        "name": f"{kind.upper()} D{diameter:g}", "kind": kind, "stage": "single",
        "features": [name] if name else [], "description": "", "stop_after": None, "basis": BASIS,
        "tool": {
            "kind": tool, "diameter_mm": diameter, "diameter_is": "exact", "requirements": "",
            "min_cutting_length_mm": 1 if tool == "face_mill" else 20, "thread_pitch_mm": pitch,
        },
    }  # fmt: skip
    return base | more


GOOD: dict[str, Any] = {
    "stock": {
        "material_group": "P1", "material": "Сталь 20", "side_mm": 5, "top_mm": 1,
        "bottom_mm": 1, "sheet_thickness_mm": 20, "basis": BASIS,
    },
    "setups": [
        {
            "number": 1, "title": "Верх", "holding": "vise", "up_side": "верх", "locating": "низ",
            "clamping": "губки", "zero": "центр", "basis": BASIS, "preparation": None,
            "operations": [
                op("drilling", "drill", 14, "Резьба"),
                op("tapping", "tap", 16, "Резьба", pitch=2),
                op("drilling", "drill", 11.8, "Отверстие"),
                op("reaming", "reamer", 12, "Отверстие"),
            ],
        }
    ],
    "questions": [{"subject": "Тиски", "question": "Раскрытие?", "options": []}],
}  # fmt: skip


def broken(change: str) -> PlanDraft:
    data = deepcopy(GOOD)
    setup = data["setups"][0]
    ops = setup["operations"]
    if change == "no feature":
        del ops[2:]
    elif change == "ream first":
        ops[2], ops[3] = ops[3], ops[2]
    elif change == "no ream":
        del ops[3]
    elif change == "tap drill":
        ops[0]["tool"]["diameter_mm"] = 15
    elif change == "fine pitch":
        ops[1]["tool"]["thread_pitch_mm"] = 1.5
    elif change == "russian":
        ops[0]["name"] = "Сверлить"
    elif change == "wrong tool":
        ops[0]["tool"]["kind"] = "tap"
    elif change == "no plate":
        setup["holding"] = "fixture_plate"
    elif change == "thin sheet":
        data["stock"]["sheet_thickness_mm"] = 18
    elif change == "last stop":
        ops[-1]["stop_after"] = "MOVE BOLTS"
    return PlanDraft.model_validate(data)


def test_good_plan_passes(machine: Machine) -> None:
    plan = PlanDraft.model_validate(GOOD)
    assert check_plan(plan, REPORT, machine) == []
    size = stock_of(plan, REPORT).size
    assert (size.x, size.y, size.z) == (210, 110, 20)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("no feature", "«Отверстие» не обрабатывается"),
        ("ream first", "не просверлено"),
        ("no ream", "нет развёртки"),
        ("tap drill", "сверло около 14"),
        ("fine pitch", "крупный 2"),
        ("russian", "английское название"),
        ("wrong tool", "не подходит"),
        ("no plate", "нет операций её подготовки"),
        ("thin sheet", "Нет толщины"),
        ("last stop", "не нужна"),
    ],
)
def test_bad_plan_is_found(machine: Machine, change: str, message: str) -> None:
    assert message in " ".join(check_plan(broken(change), REPORT, machine))


def test_answers_survive_and_open_questions_are_replaced(tmp_path: Path) -> None:
    path = tmp_path / "part_answers.txt"
    first = [Question(subject=s, question="Как?", options=["а", "б"]) for s in ("Один", "Два")]
    answers.add(path, "A", first)
    text = path.read_text(encoding="utf-8").replace("\nОтвет:", "\nОтвет: да\nи ещё строка", 1)
    path.write_text(text, encoding="utf-8")
    items = answers.add(path, "A", [Question(subject="Три", question="Как?", options=[])])
    assert [(i.question, i.answer) for i in items] == [
        ("Один. Как?", "да\nи ещё строка"),
        ("Три. Как?", ""),
    ]
    assert answers.load(path) == items


def test_plan_is_returned_to_agent_until_it_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_planner, "SHOP_RULES", ROOT / "config/shop_rules.md")
    monkeypatch.setattr(process_planner, "MACHINE", ROOT / "config/machines/demo.toml")
    monkeypatch.chdir(tmp_path)
    source = Path("out/drawing/part/report.json")
    source.parent.mkdir(parents=True)
    source.write_text(REPORT.model_dump_json(), encoding="utf-8")
    replies = [broken("no feature"), PlanDraft.model_validate(GOOD)]
    tasks = []

    def fake(role: Path, task: str, folder: Path, answer: type) -> PlanDraft:
        tasks.append(task)
        return replies.pop(0)

    monkeypatch.setattr(process_planner, "run_agent", fake)
    assert process_planner.main(["part.png"]) == 0
    assert "answers.txt" in tasks[0] and "shop_rules.md" in tasks[0]
    assert "«Отверстие» не обрабатывается" in tasks[1] and "previous_plan.json" in tasks[1]
    text = Path("part_process.txt").read_text(encoding="utf-8")
    assert "Заготовка: 210 x 110 x 20 мм" in text and "Тиски. Раскрытие?" in text
    questions = Path("part_answers.txt").read_text(encoding="utf-8")
    assert "[Drawing Analyst] Фаска" in questions and f"[{process_planner.NAME}] Тиски" in questions
    assert json.loads(Path("out/process/part/plan.json").read_text(encoding="utf-8"))["setups"]


def test_drawing_must_be_read_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert process_planner.main(["part.png"]) == 2
