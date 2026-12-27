"""Контроль готового G-кода: хорошее проходит, испорченное нет. Команда claude подменена."""

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from milling_agent.agents import independent_qa, toolpath_planner
from milling_agent.agents.toolpath_planner import try_build
from milling_agent.core.inspection import BlindReading, QaVerdict
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.strategy import ToolpathDraft
from milling_agent.core.tool_choice import needs_of
from test_toolpath_planner import DRAFT, PLAN, REPORT, ROOT, choice, row, shape, side, task


def expected(written: str, form: dict[str, Any], thread: bool = False) -> dict[str, Any]:
    return {
        "shape": form, "written": written, "thread": thread, "roughness": "", "certain": True,
    }  # fmt: skip


READING: dict[str, Any] = {
    "size_x_mm": 200, "size_y_mm": 100, "thickness_mm": 18, "requirements": [],
    "items": [
        expected("200x100", shape("К", "contour",
                 sides=[side(100, 0, 90), side(-100, 0, 90), side(0, 50, 0), side(0, -50, 0)])),
        expected("верх", shape("В", "face", "top")),
        expected("низ", shape("Н", "face", "bottom")),
        expected("2 отв. D12", shape("П", "hole", positions=row(160), diameter_mm=12)),
        expected("2 отв. M16", shape("Р", "hole", positions=row(80), diameter_mm=16), True),
    ],
}  # fmt: skip
ACCEPT = {
    "decision": "accept", "summary": "Всё сошлось.", "findings": [], "not_checked": ["Ra"],
    "questions": [],
}  # fmt: skip


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: Machine) -> Path:
    """Готовая работа остальных агентов на диске."""
    monkeypatch.setattr(toolpath_planner, "MACHINE", ROOT / "config/machines/demo.toml")
    monkeypatch.setattr(independent_qa, "SHOP_RULES", ROOT / "config/shop_rules.md")
    monkeypatch.chdir(tmp_path)
    ready = task(machine)
    plan = PlanDraft.model_validate(PLAN)
    draft = ToolpathDraft.model_validate(DRAFT)
    chosen = {n.number: ready.tools[n.steps[0].key].model_dump() for n in needs_of(plan)}
    for path, text in {
        "out/drawing/part/report.json": REPORT.model_dump_json(),
        "out/process/part/plan.json": plan.model_dump_json(),
        "out/tools/part/chosen.json": json.dumps(chosen),
        "out/toolpath/part/draft.json": draft.model_dump_json(),
    }.items():
        Path(path).parent.mkdir(parents=True)
        Path(path).write_text(text, encoding="utf-8")
    built = try_build(draft, ready)[0]
    assert built is not None
    folder = Path("part_nc")
    folder.mkdir()
    for number, code in built.codes.items():
        for suffix in ("nc", "txt"):
            (folder / f"O{number}_X.{suffix}").write_text(code)
    (folder / "SETUP_SHEET.txt").write_text("документ", encoding="utf-8")
    Image.new("RGB", (300, 200), "white").save("part.png")
    return folder


def run(monkeypatch: pytest.MonkeyPatch, reading: dict[str, Any], verdict: dict[str, Any]) -> int:
    def fake(role: Path, text: str, folder: Path, answer: type) -> Any:
        if answer is BlindReading:
            assert "SETUP_SHEET" not in text and "protocol" not in text  # чтение вслепую
            return BlindReading.model_validate(reading)
        assert "protocol.txt" in text and "report.json" not in text and "plan.json" not in text
        return QaVerdict.model_validate(verdict)

    monkeypatch.setattr(independent_qa, "run_agent", fake)
    return independent_qa.main(["part.png"])


def test_good_part_is_accepted(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(monkeypatch, READING, ACCEPT) == 0
    text = Path("part_qa.txt").read_text(encoding="utf-8")
    assert "ЗАКЛЮЧЕНИЕ КОНТРОЛЯ: ПРИНЯТО" in text and "сошлось 11 из 11" in text


def edit(project: Path, number: int, old: str, new: str) -> None:
    for path in project.glob(f"O{number}_*"):
        text = path.read_text()
        assert old in text
        path.write_text(text.replace(old, new))


@pytest.mark.parametrize(
    ("number", "old", "new", "message"),
    [
        (1001, "X-80. Y0.", "X-81. Y0.", "D12"),  # отверстие сдвинуто
        (1001, "X-40. Y0.", "X-41. Y0.", "M16"),
        (1003, "Y58.", "Y57.", "сторона"),  # зарез контура 1 мм
    ],
)
def test_agent_cannot_accept_a_bad_part(
    project: Path, monkeypatch: pytest.MonkeyPatch, number: int, old: str, new: str, message: str
) -> None:
    edit(project, number, old, new)
    assert run(monkeypatch, READING, ACCEPT) == 1  # агент сказал «принять»
    text = Path("part_qa.txt").read_text(encoding="utf-8")
    assert "НЕ ПРИНЯТО" in text and message in text


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda r: r["items"].pop(3), "лишний элемент"),
        (lambda r: r["items"][3]["shape"]["positions"].update(distance_mm=150), "НЕТ 2 отв. D12"),
        (lambda r: r["items"][4].update(thread=False), "НЕТ 2 отв. M16"),
        (lambda r: r.update(thickness_mm=20), "НЕТ толщина"),
        (lambda r: r["items"][4].update(chamfer_mm=0.1), "фаски нет"),
        (lambda r: r["items"][0].update(certain=False), "неуверенно"),
        (lambda r: r["items"][3]["shape"].update(depth_mm=5, side="top"), "глубина 5"),
    ],
)
def test_different_reading_stops_release(
    project: Path, monkeypatch: pytest.MonkeyPatch, change: Any, message: str
) -> None:
    reading = deepcopy(READING)
    change(reading)
    assert run(monkeypatch, reading, ACCEPT) == 1
    assert message in Path("part_qa.txt").read_text(encoding="utf-8")


def test_agent_can_veto(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    finding = {
        "severity": "reject", "subject": "Порядок", "evidence": "метчик до сверла",
        "return_to": "process_planner",
    }  # fmt: skip
    assert run(monkeypatch, READING, ACCEPT | {"decision": "reject", "findings": [finding]}) == 1
    assert "Вернуть: Process Planner" in Path("part_qa.txt").read_text(encoding="utf-8")


def test_txt_copy_must_match(project: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    path = project / "O1001_X.txt"
    path.write_text(path.read_text() + "\n")
    assert run(monkeypatch, READING, ACCEPT) == 2
    assert "отличаются" in capsys.readouterr().err


def test_mirror_mistake_is_found(
    project: Path, monkeypatch: pytest.MonkeyPatch, machine: Machine
) -> None:
    """Размеры те же, сторона другая: симуляция это пропускает, контроль нет."""
    assert choice("1.1")["step"] == "1.1"
    reading = deepcopy(READING)
    polar = {"pattern": "polar", "distance_mm": 80, "count": 1}
    pins = reading["items"].pop(3)
    for angle in (0, 90):  # второе отверстие «должно» быть сверху, а сделано слева
        item = deepcopy(pins)
        item["shape"]["positions"] = polar | {"angle_deg": angle}
        reading["items"].append(item)
    assert run(monkeypatch, reading, ACCEPT) == 1
    text = Path("part_qa.txt").read_text(encoding="utf-8")
    assert "элемента нет" in text and "лишний элемент" in text
