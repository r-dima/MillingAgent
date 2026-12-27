"""Деталь целиком: план -> G-код -> симуляция трёх установок и плиты. Команда claude подменена."""

import json
import math
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from milling_agent.agents import toolpath_planner
from milling_agent.agents.toolpath_planner import Task, try_build
from milling_agent.cam.build import Builder
from milling_agent.cam.shapes import points, polygon
from milling_agent.core.drawing import DrawingReport, Feature
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.plan_check import check_plan, part_size, stock_of
from milling_agent.core.strategy import Shape, ToolpathDraft
from milling_agent.core.tool_choice import needs_of
from milling_agent.core.tools import load_tools
from milling_agent.sim.gcode import parse
from milling_agent.sim.verify import verify
from test_process_planner import BASIS, dim, feature, op

ROOT = Path(__file__).parents[1]
TABLES = {g: load_tools(ROOT / "config/tools", g) for g in ("P1", "N1")}  # type: ignore[arg-type]
MASS = 7.85 * 18 * (200 * 100 - 2 * math.pi * 36 - 2 * math.pi * 49) / 1e6

REPORT = DrawingReport.model_validate(
    {
        "title": None, "material": None, "mass_kg": MASS, "scale": None, "views": [],
        "overall": [dim("length", 200), dim("length", 100), dim("length", 18)],
        "features": [
            feature("outer_contour", "Контур", dim("length", 200), dim("length", 100)),
            feature("face", "Верх"),
            feature("face", "Низ"),
            feature("hole", "Пальцы", dim("diameter", 12, upper=0.018), dim("length", 160))
            | {"quantity": 2},
            feature("threaded_hole", "Резьба", dim("thread", 16, "M16"), dim("length", 80))
            | {"quantity": 2},
        ],
        "general_roughness": None, "general_tolerance": None, "notes": [], "questions": [],
    }
)  # fmt: skip


def setup(number: int, holding: str, *operations: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": number, "title": f"Установка {number}", "holding": holding, "up_side": "верх",
        "locating": "база", "clamping": "зажим", "zero": "центр", "basis": BASIS,
        "preparation": None, "operations": list(operations),
    }  # fmt: skip


def bolts(
    name: str, place: str, feature: str | None, thread: float, count: int, first: int, last: int
) -> dict[str, Any]:
    return {
        "name": name, "place": place, "feature": feature, "thread_mm": thread, "count": count,
        "first_operation": first, "last_operation": last, "reason": "",
    }  # fmt: skip


PLAN: dict[str, Any] = {
    "stock": {
        "material_group": "P1", "material": "Сталь 20", "side_mm": 5, "top_mm": 1,
        "bottom_mm": 1, "sheet_thickness_mm": 20, "basis": BASIS,
    },
    "setups": [
        setup(
            1, "vise",
            op("face_milling", "face_mill", 63, "Верх"),
            op("drilling", "drill", 11.8, "Пальцы", stage="rough"),
            op("drilling", "drill", 14, "Резьба"),
            op("reaming", "reamer", 12, "Пальцы", stage="finish"),
            op("tapping", "tap", 16, "Резьба", pitch=2),
        ),
        setup(2, "vise", op("face_milling", "face_mill", 63, "Низ")),
        setup(
            3, "fixture_plate",
            op("contour_milling", "end_mill", 16, "Контур", stage="rough"),
            op("contour_milling", "end_mill", 16, "Контур", stage="finish"),
        )
        | {
            "preparation": {
                "material": "Алюминий", "material_group": "N1", "requirements": [],
                "holding": "прихваты",
                "operations": [
                    op("face_milling", "face_mill", 63, ""),
                    op("drilling", "drill", 10.2, ""),
                    op("tapping", "tap", 12, "", pitch=1.75),
                    op("pocket_milling", "end_mill", 16, ""),
                ],
            },
            "bolts": [bolts("Болты", "part_holes", "Резьба", 12, 2, 1, 2)],
        },
    ],
    "manual_work": ["Снять заусенцы с контура"], "questions": [],
}  # fmt: skip


def shape(name: str, kind: str, side: str = "through", **more: Any) -> dict[str, Any]:
    center = {"pattern": "center", "distance_mm": 0, "count": 1, "angle_deg": 0}
    base = {
        "name": name, "shape": kind, "side": side, "positions": center, "diameter_mm": 0,
        "depth_mm": 0, "width_mm": 0, "end_distance_mm": 0, "sides": [],
    }  # fmt: skip
    return base | more


def row(distance: float) -> dict[str, Any]:
    return {"pattern": "line", "distance_mm": distance, "count": 2, "angle_deg": 0}


def choice(step: str, *features: str, **more: Any) -> dict[str, Any]:
    base = {
        "step": step, "features": list(features), "diameter_mm": 0, "depth_mm": 0,
        "breakthrough_mm": 1, "leave_mm": 0, "step_down_mm": 1, "chamfer_mm": 0, "inset_mm": 0,
        "slot_width_mm": 0, "reason": "",
    }  # fmt: skip
    return base | more


def side(x: float, y: float, direction: float) -> dict[str, float]:
    return {"x": x, "y": y, "direction_deg": direction}


DRAFT: dict[str, Any] = {
    "geometry": [
        shape("Контур", "contour",
              sides=[side(100, 0, 90), side(-100, 0, 90), side(0, 50, 0), side(0, -50, 0)]),
        shape("Верх", "face", "top"),
        shape("Низ", "face", "bottom"),
        shape("Пальцы", "hole", positions=row(160), diameter_mm=12),
        shape("Резьба", "hole", positions=row(80), diameter_mm=16),
    ],
    "frames": [
        {"setup": 1, "up": "top", "turned_about": "none"},
        {"setup": 2, "up": "bottom", "turned_about": "x"},
        {"setup": 3, "up": "bottom", "turned_about": "x"},
    ],
    "fixtures": [
        {
            "setup": 3, "plate_x_mm": 400, "plate_y_mm": 200, "plate_z_mm": 50, "face_off_mm": 0.5,
            "clamps_from_x_mm": 160,
            "standing": [
                {"feature": "Пальцы", "diameter_mm": 12, "height_mm": 12},
            ],
        }
    ],
    "operations": [
        choice("1.1", "Верх"),
        choice("1.2", "Пальцы"),
        choice("1.3", "Резьба"),
        choice("1.4", "Пальцы"),
        choice("1.5", "Резьба", breakthrough_mm=5),
        choice("2.1", "Низ"),
        choice("3P.1"),
        choice("3P.2", "Болты"),
        choice("3P.3", "Болты"),
        choice("3P.4", "Контур", depth_mm=4, inset_mm=2),
        choice("3.1", "Контур", leave_mm=0.3, step_down_mm=10),
        choice("3.2", "Контур"),
    ],
    "questions": [],
}  # fmt: skip


def task(machine: Machine, source: dict[str, Any] = PLAN) -> Task:
    plan = PlanDraft.model_validate(source)
    result = Task(REPORT, plan, {}, machine)
    for need in needs_of(plan):
        table = TABLES[need.group]
        tool = next(
            t for t in table.values()
            if t.type == need.tool.kind and t.diameter == need.tool.diameter_mm
            and t.hole != ("blind" if need.group == "P1" else "through")
        )  # fmt: skip
        for step in need.steps:
            result.tools[step.key] = tool.model_copy(update={"number": need.number})
    return result


def errors_after(machine: Machine, change: Any) -> str:
    data = deepcopy(DRAFT)
    change(data)
    return " ".join(try_build(ToolpathDraft.model_validate(data), task(machine))[1])


def test_good_draft_makes_the_part(machine: Machine) -> None:
    built, errors = try_build(ToolpathDraft.model_validate(DRAFT), task(machine))
    assert errors == []
    assert built is not None
    assert built.verdict.mass_kg == pytest.approx(MASS, rel=0.01)
    assert built.verdict.clamps == {3: 48}  # фреза до прихватов не доходит
    assert list(built.codes) == [1001, 1002, 1013, 1003]  # плита готовится до своей установки
    assert [p.work_offset for p in built.programs.values()] == [54, 55, 56, 57]
    assert all(code.isascii() for code in built.codes.values())


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["geometry"][3]["positions"].update(distance_mm=150), "150 нет среди"),
        (lambda d: d["geometry"][3]["positions"].update(count=3), "отверстий 3"),
        (lambda d: d["geometry"].pop(4), "нет элемента «Резьба»"),
        (lambda d: d["geometry"][0]["sides"][0].update(x=90), "от -100 до 90"),
        (lambda d: d["frames"][1].update(turned_about="none"), "поворот"),
        (lambda d: d["operations"].pop(), "не хватает 3.2"),
        (lambda d: d["operations"][11].update(leave_mm=0.3), "последняя обработка"),
        (lambda d: d["operations"][10].update(step_down_mm=30), "глубже допустимого"),
        (lambda d: d["operations"][10].update(breakthrough_mm=20), "режет плиту"),
        (lambda d: d["operations"][2].update(depth_mm=5), "нет отверстия"),
        (lambda d: d["operations"][9].update(depth_mm=0.5), "режет плиту"),
        (lambda d: d["fixtures"][0].update(clamps_from_x_mm=110), "прихватам"),
        (lambda d: d["fixtures"][0]["standing"][0].update(height_mm=19), "пальцы"),
    ],
)
def test_bad_draft_is_found(machine: Machine, change: Any, message: str) -> None:
    assert message in errors_after(machine, change)


def test_octagon_and_polar_hole() -> None:
    """Восьмиугольник 400x160: торцы 60, скосы по 15 градусов, отверстие в полярных координатах."""
    sides = [
        side(200, 0, 90), side(-200, 0, 90), side(0, 80, 0), side(0, -80, 0),
        side(200, 30, 165), side(200, -30, 15), side(-200, 30, 15), side(-200, -30, 165),
    ]  # fmt: skip
    corners = polygon(Shape.model_validate(shape("К", "contour", sides=sides)))
    flat = 200 - 50 / math.tan(math.radians(15))
    assert len(corners) == 8
    assert any(math.dist(c, (flat, 80)) < 1e-6 for c in corners)
    polar = {"pattern": "polar", "distance_mm": 60, "count": 1, "angle_deg": -67.5}
    hole = Shape.model_validate(shape("О", "hole", positions=polar, diameter_mm=8))
    assert points(hole.positions)[0] == pytest.approx((22.9610, -55.4328), abs=1e-3)


def test_errors_return_to_agent_and_files_appear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, machine: Machine
) -> None:
    monkeypatch.setattr(toolpath_planner, "MACHINE", ROOT / "config/machines/demo.toml")
    monkeypatch.chdir(tmp_path)
    for folder in ("drawing", "process", "tools"):
        Path("out", folder, "part").mkdir(parents=True)
    Path("out/drawing/part/report.json").write_text(REPORT.model_dump_json(), encoding="utf-8")
    plan = PlanDraft.model_validate(PLAN)
    Path("out/process/part/plan.json").write_text(plan.model_dump_json(), encoding="utf-8")
    ready = task(machine)
    chosen = {n.number: ready.tools[n.steps[0].key].model_dump() for n in needs_of(plan)}
    Path("out/tools/part/chosen.json").write_text(json.dumps(chosen), encoding="utf-8")

    bad = deepcopy(DRAFT)
    bad["operations"][9]["depth_mm"] = 0.5
    replies = [bad, DRAFT]
    tasks = []

    def fake(role: Path, text: str, folder: Path, answer: type) -> ToolpathDraft:
        tasks.append(text)
        return ToolpathDraft.model_validate(replies.pop(0))

    monkeypatch.setattr(toolpath_planner, "run_agent", fake)
    assert toolpath_planner.main(["part.png"]) == 0
    assert "режет плиту" in tasks[1] and "previous_draft.json" in tasks[1]
    names = sorted(p.name for p in Path("part_nc").iterdir())
    assert "O1013_FIXTURE_PLATE_3.nc" in names and "O1001_SETUP_1.txt" in names
    text = Path("part_nc/SETUP_SHEET.txt").read_text(encoding="utf-8")
    assert "прихваты дальше X160 от центра, не выше 48 мм" in text
    assert "длина под головкой не больше 36 мм" in text  # деталь 18 + резьба 18
    assert "Z выше на 18 мм" in text and "ПОСЛЕ СТАНКА, ВРУЧНУЮ" in text
    assert "SNPX-MM WP40PM" in text and "SNHX-ALP WN25PM" in text
    assert "под деталь на 5 мм, просвет под сквозными отверстиями не меньше 7 мм" in text
    assert "Настроить" not in text and "поставить пластины" not in text  # решает оператор
    assert "номер D равен номеру T" in text
    Path("part_nc/SETUP_SHEET.txt").unlink()
    Path("part_nc/O1012_FIXTURE_PLATE_2.nc").write_text("старая программа", encoding="utf-8")
    assert toolpath_planner.main(["part.png", "--rebuild"]) == 0  # агент больше не вызывается
    assert not Path("part_nc/O1012_FIXTURE_PLATE_2.nc").exists()
    assert Path("part_nc/SETUP_SHEET.txt").read_text(encoding="utf-8") == text
    assert "на плите" in text and "D12: X-80.000 Y0.000; X80.000 Y0.000" in text
    assert "M16: X-40.000 Y0.000" in text


def test_nothing_is_written_when_check_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    assert toolpath_planner.main(["part.png"]) == 1
    assert "drawing_analyst" in capsys.readouterr().err


def test_plate_is_always_50_mm(machine: Machine) -> None:
    assert "всегда 50 мм" in errors_after(machine, lambda d: d["fixtures"][0].update(plate_z_mm=25))


def test_finish_passes_have_radius_compensation(machine: Machine) -> None:
    """G41 уводит фрезу влево по ходу. Слева от чистового прохода должна быть пустота."""
    ready, draft = task(machine), ToolpathDraft.model_validate(DRAFT)
    built, _ = try_build(draft, ready)
    assert built is not None
    path = [s for s in parse(built.codes[1003]) if s.compensated and s.end[2] < 0]
    side_x, side_y = 100, 50  # контур 200x100
    on_wall = [s for s in path if s.start[0] == s.end[0] or s.start[1] == s.end[1]]
    assert on_wall
    for s in on_wall:
        dx, dy = s.end[0] - s.start[0], s.end[1] - s.start[1]
        x, y = (s.start[0] + s.end[0]) / 2, (s.start[1] + s.end[1]) / 2
        if abs(x) > side_x and dx == 0 or abs(y) > side_y and dy == 0:
            assert -dy * x + dx * y > 0  # нормаль слева смотрит наружу

    builder = Builder(
        ready.plan, draft, ready.tools, machine, part_size(REPORT), stock_of(ready.plan, REPORT)
    )
    plain = re.sub(r"G41 D\d+ |G40 (?=X|Y)", "", built.codes[1003])
    problems = verify(built.codes | {1003: plain}, builder, REPORT).problems
    assert any("нет коррекции на радиус" in p for p in problems)


def test_chamfer_is_cut_on_its_holes(machine: Machine) -> None:
    """Фаски записаны на чертеже отдельным элементом: своего места у него нет."""
    note = feature("chamfer", "Фаски", dim("length", 0.1))
    report = REPORT.model_copy(
        update={"features": [*REPORT.features, Feature.model_validate(note)]}
    )
    plan, draft = deepcopy(PLAN), deepcopy(DRAFT)
    chamfer = op("chamfering", "chamfer_mill", 10, "Фаски")
    chamfer["tool"]["min_cutting_length_mm"] = 1
    plan["setups"][0]["operations"].append(chamfer)
    draft["operations"].append(choice("1.6", "Резьба", chamfer_mm=0.1))

    def build() -> tuple[Any, str]:
        ready = task(machine, plan)
        ready.report = report
        built, errors = try_build(ToolpathDraft.model_validate(draft), ready)
        return built, " ".join(errors)

    planned = check_plan(PlanDraft.model_validate(plan), report, machine)
    assert any("назови в features и отверстия" in e for e in planned)
    chamfer["features"].append("Резьба")
    assert not any("фаск" in e for e in check_plan(PlanDraft.model_validate(plan), report, machine))

    built, errors = build()
    assert errors == ""
    code = built.codes[1001]
    assert "X-40. Y0." in code[code.index("CHAMFERING") :]
    draft["operations"][-1]["features"] = []
    assert "не хватает элементов" in build()[1]
    draft["geometry"].append(shape("Фаски", "hole", diameter_mm=0.1))
    assert "место фаски задают её отверстия" in build()[1]


@pytest.mark.parametrize("start", [0, 200])  # плита 400: 200 это её край
def test_plate_without_clamps(machine: Machine, start: float) -> None:
    draft = deepcopy(DRAFT)
    draft["fixtures"][0]["clamps_from_x_mm"] = start
    ready, ok = task(machine), ToolpathDraft.model_validate(draft)
    built, errors = try_build(ok, ready)
    assert errors == [] and built is not None
    assert "прихваты дальше" not in toolpath_planner.sheet(ready, ok, built)
