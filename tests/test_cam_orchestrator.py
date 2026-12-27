"""Вся цепочка одной командой. Команда claude подменена, код и проверки настоящие."""

import json
import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from milling_agent.agents import (
    answers,
    cam_orchestrator,
    drawing_analyst,
    independent_qa,
    process_planner,
    tool_finder,
    toolpath_planner,
)
from milling_agent.agents.claude import AgentError
from milling_agent.core.drawing import DrawingReport, Question
from milling_agent.core.inspection import BlindReading, QaVerdict
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.strategy import ToolpathDraft
from milling_agent.core.tool_choice import ToolSelection, needs_of
from test_independent_qa import ACCEPT, READING
from test_toolpath_planner import DRAFT, PLAN, REPORT, ROOT, task

ASK = {"subject": "Глубина", "question": "Какая?", "options": ["5"]}


def reject(*back: str) -> dict[str, Any]:
    findings = [
        {"severity": "reject", "subject": f"Причина {b}", "evidence": "число", "return_to": b}
        for b in back
    ]
    return ACCEPT | {"decision": "reject", "findings": findings}


class Agents:
    """Ответы агентов по очереди; последний повторяется."""

    def __init__(self, machine: Machine) -> None:
        plan = PlanDraft.model_validate(PLAN)
        ready = task(machine)
        choices = [
            {"need": n.number, "tool_id": ready.tools[n.steps[0].key].id, "reason": "есть"}
            for n in needs_of(plan)
        ]
        self.replies: dict[type, list[Any]] = {
            DrawingReport: [REPORT.model_dump()],
            PlanDraft: [PLAN],
            ToolSelection: [{"choices": choices, "new_tools": [], "questions": []}],
            ToolpathDraft: [DRAFT],
            BlindReading: [READING],
            QaVerdict: [ACCEPT],
        }
        self.calls: list[tuple[str, str]] = []

    def __call__(self, role: Path, text: str, folder: Path, answer: type, **_: Any) -> Any:
        self.calls.append((answer.__name__, text))
        queue = self.replies[answer]
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(reply, Exception):
            raise reply
        return answer.model_validate(deepcopy(reply))  # type: ignore[attr-defined]

    def names(self) -> list[str]:
        names = [n for n, _ in self.calls]
        self.calls.clear()
        return names


ALL = ["DrawingReport", "PlanDraft", "ToolSelection", "ToolpathDraft", "BlindReading", "QaVerdict"]


@pytest.fixture
def agents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: Machine) -> Agents:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    Image.new("RGB", (300, 200), "white").save("part.png")
    fake = Agents(machine)
    for module in (drawing_analyst, process_planner, tool_finder, toolpath_planner, independent_qa):
        monkeypatch.setattr(module, "run_agent", fake)
    return fake


def run(*more: str) -> tuple[int, str]:
    code = cam_orchestrator.main(["part.png", *more])
    return code, Path("part_result.txt").read_text(encoding="utf-8")


def answer(text: str) -> None:
    path = Path("part_answers.txt")
    old = path.read_text(encoding="utf-8")
    assert old.rstrip().endswith("Ответ:")
    path.write_text(f"{old.rstrip()} {text}\n", encoding="utf-8")


def test_one_command_makes_accepted_part(agents: Agents) -> None:
    code, text = run()
    assert code == 0 and "ДЕТАЛЬ ПРИНЯТА" in text
    assert agents.names() == ALL
    assert Path("part_nc/O1013_FIXTURE_PLATE_3.nc").is_file()

    assert run()[0] == 0  # ничего не изменилось: ни одного обращения к агентам
    assert agents.names() == []

    rules = Path("config/shop_rules.md")
    rules.write_text(rules.read_text(encoding="utf-8") + "15. Новое.\n", encoding="utf-8")
    assert run()[0] == 0  # план вышел прежний, поэтому инструмент и траектории не переделаны
    assert agents.names() == ["PlanDraft", "BlindReading", "QaVerdict"]
    assert run("--fresh")[0] == 0
    assert agents.names() == ALL


def test_rejected_work_goes_back_with_reasons(agents: Agents) -> None:
    agents.replies[QaVerdict] = [reject("toolpath_planner", "tool_finder"), ACCEPT]
    code, text = run()
    assert code == 0 and "Возврат 1 из 3" in text
    back = agents.calls[6:]
    assert [n for n, _ in back] == ["ToolSelection", "ToolpathDraft", "BlindReading", "QaVerdict"]
    assert "Причина tool_finder. число" in back[0][1] and "previous_selection.json" in back[0][1]
    assert "Причина toolpath_planner. число" in back[1][1] and "previous_draft.json" in back[1][1]
    assert "Причина" not in back[2][1] + back[3][1]  # контролёр прошлого решения не знает
    assert not list(Path("out/returns").rglob("*.json"))


def test_number_of_returns_is_limited(agents: Agents) -> None:
    agents.replies[QaVerdict] = [reject("process_planner")]
    code, text = run()
    assert code == 1 and "НЕ ГОТОВО" in text and "Возвратов уже 3" in text
    assert agents.names().count("PlanDraft") == 4
    assert "пользоваться ими нельзя" in text


def test_only_human_can_decide(agents: Agents) -> None:
    agents.replies[QaVerdict] = [reject("human")]
    code, text = run()
    assert code == 1 and "Причина human" in text
    agents.names()
    agents.replies[QaVerdict] = [ACCEPT]
    assert run()[0] == 0  # продолжает с контроля
    assert agents.names() == ["BlindReading", "QaVerdict"]


def test_unclear_drawing_stops_the_work(agents: Agents) -> None:
    agents.replies[DrawingReport] = [REPORT.model_dump() | {"questions": [ASK]}]
    code, text = run()
    assert code == 1 and "Глубина. Какая?" in text and "part_answers.txt" in text
    assert run()[0] == 1
    assert agents.names() == ["DrawingReport"]
    answer("5 мм")
    assert run()[0] == 0
    assert agents.names() == ALL[1:]
    run("--fresh")
    assert "Ответ: 5 мм" in agents.calls[0][1]  # второй раз не спросит


def test_answer_repeats_only_what_depends_on_it(agents: Agents) -> None:
    selection = agents.replies[ToolSelection][0]
    agents.replies[ToolSelection] = [selection | {"questions": [ASK]}, selection]
    code, text = run()
    assert code == 0 and "запасной вариант" in text and "[Tool Finder] Глубина" in text
    agents.names()
    answer("5")
    assert run()[0] == 0
    names = agents.names()
    assert names[0] == "ToolSelection" and "PlanDraft" not in names and "QaVerdict" in names


def test_impossible_plan_returns_to_planner(agents: Agents) -> None:
    bad = deepcopy(DRAFT)
    bad["operations"][9]["depth_mm"] = 0.5
    agents.replies[ToolpathDraft] = [bad] * toolpath_planner.ATTEMPTS + [DRAFT]
    assert run()[0] == 0
    texts = [t for n, t in agents.calls if n == "PlanDraft"]
    assert len(texts) == 2 and "режет плиту" in texts[1] and "previous_plan.json" in texts[1]


def test_broken_connection_is_not_lost_work(agents: Agents) -> None:
    agents.replies[ToolpathDraft] = [AgentError("лимит подписки"), DRAFT]
    code, text = run()
    assert code == 1 and "лимит подписки" in text and "Возврат" not in text
    agents.names()
    assert run()[0] == 0
    assert agents.names() == ["ToolpathDraft", "BlindReading", "QaVerdict"]


def test_failed_measurement_is_not_accepted(agents: Agents) -> None:
    reading = deepcopy(READING) | {"thickness_mm": 20}
    agents.replies[BlindReading] = [reading]
    code, text = run()  # агент согласен, а размеры не сошлись
    assert code == 1 and "толщина" in text
    assert json.loads(Path("out/qa/part/stops.json").read_text(encoding="utf-8"))
    assert answers.load(Path("part_answers.txt")) == [] and Question.model_validate(ASK)
