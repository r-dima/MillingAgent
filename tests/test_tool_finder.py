"""Подбор инструмента и пополнение таблицы. Команда claude подменена."""

import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from milling_agent.agents import tool_finder
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.tool_choice import ToolSelection, check_selection, cutting_for, needs_of
from milling_agent.core.tools import load_tools, tool_rows
from test_process_planner import GOOD, op

ROOT = Path(__file__).parents[1]
FOLDER = ROOT / "config/tools"
TABLES = {"P1": load_tools(FOLDER, "P1")}
KNOWN = {i: float(r["diameter"]) for i, r in tool_rows(FOLDER).items()}
# Нужны: сверло 14, метчик M16, сверло 11.8, развёртка 12, сверло 17.25 (его в таблице нет)
DATA: dict[str, Any] = deepcopy(GOOD)
DATA["setups"][0]["operations"].append(op("drilling", "drill", 17.25, ""))
PLAN = PlanDraft.model_validate(DATA)
DRILL = {
    "id": "drill17_25", "material_group": "P1", "hole": "any",
    "type": "drill", "name": "Drill D17.25", "manufacturer": "WIDIA",
    "order_code": "123", "diameter_mm": 17.25, "teeth": None, "pitch_mm": None,
    "point_angle_deg": 140, "cutting_length_mm": 60, "max_ap_mm": None, "vc_m_min": 70,
    "feed": 0.22, "feed_slot": None, "coolant": True, "status": "analog",
    "analog_of": "VDS4 D16", "source": "https://example.com/catalog.pdf", "page": "F84", "note": "",
}  # fmt: skip


def selection(*ids: str | None, new: list[dict[str, Any]] | None = None) -> ToolSelection:
    return ToolSelection.model_validate(
        {
            "choices": [{"need": i, "tool_id": t, "reason": "ок"} for i, t in enumerate(ids, 1)],
            "new_tools": [DRILL] if new is None else new,
            "questions": [],
        }
    )


GOOD_IDS = ("drill14", "tap16", "drill11_8", "ream12", "drill17_25")


def errors_of(chosen: ToolSelection) -> str:
    return " ".join(check_selection(chosen, needs_of(PLAN), TABLES, KNOWN).errors)


def test_good_selection_passes() -> None:
    result = check_selection(selection(*GOOD_IDS), needs_of(PLAN), TABLES, KNOWN)
    assert result.errors == []
    assert [t.number for t in result.chosen.values()] == [1, 2, 3, 4, 5]
    assert result.chosen[5].name == "DRILL D17.25"


@pytest.mark.parametrize(
    ("chosen", "message"),
    [
        (selection("drill5", *GOOD_IDS[1:]), "нужен D14"),
        (selection("ream12", *GOOD_IDS[1:]), "нужен drill"),
        (selection("drill14", "tap6", *GOOD_IDS[2:]), "шаг должен быть 2"),
        (selection(*GOOD_IDS[:4]), "ровно один ответ"),
        (selection(*GOOD_IDS[:4], None, new=[]), "вопроса человеку нет"),
        (selection(*GOOD_IDS, new=[]), "нет режимов по P1"),
        (selection(*GOOD_IDS, new=[DRILL | {"cutting_length_mm": 15}]), "короче нужной 20"),
        (selection(*GOOD_IDS, new=[DRILL | {"analog_of": None}]), "не указано от какого"),
        (selection(*GOOD_IDS, new=[DRILL | {"source": "каталог"}]), "нужна ссылка"),
        (selection(*GOOD_IDS, new=[DRILL | {"feed": None}]), "не хватает данных"),
        (selection("alu16", *GOOD_IDS[1:]), "нет режимов по P1"),
        (
            selection(
                *GOOD_IDS[:4], "chamfer6", new=[DRILL | {"id": "chamfer6", "material_group": "K2"}]
            ),
            "id занят",
        ),
    ],
)
def test_bad_selection_is_found(chosen: ToolSelection, message: str) -> None:
    assert message in errors_of(chosen)


def test_slot_has_its_own_feed(machine: Machine) -> None:
    def feed(kind: str, stage: str) -> float:
        data = deepcopy(DATA)
        data["setups"][0]["operations"] = [op(kind, "end_mill", 16, "", stage=stage)]
        operation = PlanDraft.model_validate(data).setups[0].operations[0]
        return cutting_for(operation, TABLES["P1"]["em16"], machine).feed_mm_min

    assert feed("slot_milling", "rough") == pytest.approx(0.8 * feed("slot_milling", "finish"))
    assert feed("contour_milling", "rough") == feed("slot_milling", "finish")


def test_found_tool_is_saved_and_used_next_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.copytree(ROOT / "config", tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    source = Path("out/process/part/plan.json")
    source.parent.mkdir(parents=True)
    source.write_text(PLAN.model_dump_json(), encoding="utf-8")
    table = [*GOOD_IDS[:4], None]
    replies = [
        selection(None, *table[1:], new=[]),  # сверло 14 в таблице есть
        selection(*table, new=[]),
        selection("drill14", "tap16", "drill11_8", None, "drill17_25"),  # потерял готовое
        selection(*GOOD_IDS),
        selection(*GOOD_IDS, new=[]),
    ]
    internet = []
    tasks = []

    def fake(role: Path, task: str, folder: Path, answer: type, *, web: bool) -> ToolSelection:
        internet.append(web)
        tasks.append((task, (folder / "tools.json").read_text(encoding="utf-8")))
        return replies.pop(0)

    monkeypatch.setattr(tool_finder, "run_agent", fake)
    assert tool_finder.main(["part.png"]) == 0
    assert "в таблице подходят drill14" in tasks[1][0]
    assert "требований 5." in tasks[2][0]
    assert "уже выбран ream12" in tasks[3][0]
    assert internet == [False, False, True, True]
    text = Path("part_tools.txt").read_text(encoding="utf-8")
    assert "T5 DRILL D17.25, 123  <-- НОВЫЙ" in text and "Режимы взяты у: VDS4 D16" in text
    assert "S1292 F284" in text  # 1000*70/(pi*17.25) = 1292, 1292*0.22 = 284

    assert ",agent," in Path("config/tools/rates.csv").read_text(encoding="utf-8")
    assert "drill17_25" not in tasks[0][1]
    assert tool_finder.main(["part.png"]) == 0  # второй раз каталог не нужен
    assert internet[4:] == [False]
    assert "drill17_25" in tasks[4][1]
    assert "НОВЫЙ" not in Path("part_tools.txt").read_text(encoding="utf-8")


def test_fixture_has_its_own_material() -> None:
    data = deepcopy(GOOD)
    setup = data["setups"][0]
    setup["holding"] = "fixture_plate"
    setup["operations"] = [op("reaming", "reamer", 12, "Отверстие")]
    setup["preparation"] = {
        "material": "Алюминий", "material_group": "N1", "requirements": [], "holding": "",
        "operations": [op("reaming", "reamer", 12, "")],
    }  # fmt: skip
    needs = needs_of(PlanDraft.model_validate(data))
    assert [n.group for n in needs] == ["N1", "P1"]
    tables = TABLES | {"N1": load_tools(FOLDER, "N1")}
    result = check_selection(selection("ream12", "ream12", new=[]), needs, tables, KNOWN)
    assert result.errors == []
    aluminium, steel = result.chosen.values()
    assert aluminium.number == steel.number == 1
    assert (aluminium.vc, steel.vc) == (20, 15)
