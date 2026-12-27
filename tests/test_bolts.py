"""Болты в отходе: места, порядок и чем держится каждый кусок."""

import math
from copy import deepcopy
from typing import Any

import numpy as np
import pytest

from milling_agent.agents import toolpath_planner
from milling_agent.agents.toolpath_planner import try_build
from milling_agent.cam.bolts import in_corners, in_disc
from milling_agent.core.drawing import DrawingReport
from milling_agent.core.machine import Machine
from milling_agent.core.plan import PlanDraft
from milling_agent.core.plan_check import check_plan
from milling_agent.core.stock import Size
from milling_agent.core.strategy import ToolpathDraft
from milling_agent.sim.pieces import split
from test_process_planner import dim, feature, op
from test_toolpath_planner import DRAFT, PLAN, REPORT, bolts, choice, row, setup, shape, task

HOLE = "Окно"
CORNERS, DISC, THROUGH = "Болты в углах", "Болты в диске", "Болты через резьбу"
OCTAGON = [(30.0, 80.0), (200.0, 30.0), (200.0, -30.0), (30.0, -80.0),
           (-30.0, -80.0), (-200.0, -30.0), (-200.0, 30.0), (-30.0, 80.0)]  # fmt: skip


def scheme() -> tuple[DrawingReport, dict[str, Any], dict[str, Any]]:
    """Углы и середина на болтах, всё за одно закрепление на плите, одна остановка."""
    window = feature("hole", HOLE, dim("diameter", 60))
    data = REPORT.model_dump()
    data["mass_kg"] -= 7.85 * 18 * math.pi * 900 / 1e6
    data["overall"][0]["nominal"], data["overall"][1]["nominal"] = 260, 180
    wide = [d for f in data["features"] for d in f["dimensions"] if d["nominal"] in (200, 100)]
    for d in data["features"][4]["dimensions"]:
        d["nominal"] = {80: 100}.get(d["nominal"], d["nominal"])
    for d in wide:
        d["nominal"] = {200: 260, 100: 180}[d["nominal"]]
    data["mass_kg"] += 7.85 * 18 * (260 * 180 - 200 * 100) / 1e6
    report = DrawingReport.model_validate(data | {"features": [*data["features"], window]})

    plan = deepcopy(PLAN)
    plan["stock"]["side_mm"] = 45
    first = setup(
        1, "vise",
        op("drilling", "drill", 6.6, CORNERS) | {"features": [CORNERS, DISC]},
        op("counterboring", "end_mill", 10, CORNERS) | {"features": [CORNERS, DISC]},
    )  # fmt: skip
    first["operations"][1]["tool"]["min_cutting_length_mm"] = 10
    main = setup(
        3, "fixture_plate",
        *deepcopy(PLAN["setups"][0]["operations"]),
        op("pocket_milling", "end_mill", 10, HOLE, stage="rough")
        | {"stop_after": "INSTALL 2X M12, REMOVE 4X M6 AND DISC"},
        op("pocket_milling", "end_mill", 10, HOLE, stage="finish"),
        *deepcopy(PLAN["setups"][2]["operations"]),
    )  # fmt: skip
    main["bolts"] = [
        bolts(CORNERS, "offcut_corners", None, 6, 2, 1, 9),
        bolts(DISC, "offcut_disc", HOLE, 6, 4, 1, 6),
        bolts(THROUGH, "part_holes", "Резьба", 12, 2, 7, 9),
    ]
    main["preparation"] = deepcopy(PLAN["setups"][2]["preparation"]) | {
        "operations": [
            op("face_milling", "face_mill", 63, ""),
            op("pocket_milling", "end_mill", 8, ""),
            op("pocket_milling", "end_mill", 16, ""),
            op("drilling", "drill", 5, ""),
            op("tapping", "tap", 6, "", pitch=1),
            op("drilling", "drill", 10.2, ""),
            op("tapping", "tap", 12, "", pitch=1.75),
        ]
    }
    plan["setups"] = [first, deepcopy(PLAN["setups"][1]), main]

    draft = deepcopy(DRAFT)
    for s in draft["geometry"][0]["sides"]:
        s["x"], s["y"] = s["x"] * 1.3, s["y"] * 1.8
    draft["geometry"][4]["positions"] = row(100)  # шайбы M12 не должны закрывать окно
    draft["geometry"].append(shape(HOLE, "hole", diameter_mm=60))
    draft["frames"][2] = {"setup": 3, "up": "top", "turned_about": "none"}
    draft["fixtures"][0] |= {
        "plate_x_mm": 500, "plate_y_mm": 300, "clamps_from_x_mm": 0, "standing": [],
    }  # fmt: skip
    old = {o["step"]: o for o in DRAFT["operations"]}
    draft["operations"] = [
        choice("1.1", CORNERS, DISC),
        choice("1.2", CORNERS, DISC),
        choice("2.1", "Низ"),
        *(old[f"1.{i}"] | {"step": f"3.{i}"} for i in range(1, 6)),
        choice("3.6", HOLE, diameter_mm=59.5, step_down_mm=10),
        choice("3.7", HOLE, diameter_mm=60),
        old["3.1"] | {"step": "3.8"},
        old["3.2"] | {"step": "3.9"},
        choice("3P.1"),
        choice("3P.2", "Пальцы", "Резьба", HOLE),
        choice("3P.3", "Контур"),
        choice("3P.4", CORNERS, DISC),
        choice("3P.5", CORNERS, DISC),
        choice("3P.6", THROUGH),
        choice("3P.7", THROUGH),
    ]
    return report, plan, draft


def built_with(machine: Machine, change: Any = None) -> tuple[Any, str, Any, Any]:
    report, plan, draft = scheme()
    if change:
        change(plan, draft)
    ready = task(machine, plan)
    ready.report = report
    ok = ToolpathDraft.model_validate(draft)
    built, errors = try_build(ok, ready)
    return built, " ".join(errors), ready, ok


def test_everything_in_one_clamping(machine: Machine) -> None:
    report, plan, _ = scheme()
    assert check_plan(PlanDraft.model_validate(plan), report, machine) == []
    built, errors, ready, draft = built_with(machine)
    assert errors == ""
    assert built.builder.bolt_fits("Резьба", 12) and not built.builder.bolt_fits("Резьба", 14)
    spots = built.builder.spots
    assert (len(spots[CORNERS]), len(spots[DISC]), len(spots[THROUGH])) == (8, 4, 2)
    text = toolpath_planner.sheet(ready, draft, built)
    assert "8 x M6, головка утоплена" in text and "снять на M00 после операции 6" in text
    assert "через «Резьба», с шайбой" in text and "Поставить на M00 перед 7" in text


def test_without_corner_bolts_everything_becomes_chips(machine: Machine) -> None:
    built, errors, *_ = built_with(machine, lambda p, d: group(p, 0, last_operation=7))
    whole = built_with(machine)[0]
    assert errors == ""
    assert built.verdict.minutes[1003] > whole.verdict.minutes[1003] * 1.5


def group(plan: dict[str, Any], index: int, **change: Any) -> None:
    plan["setups"][2]["bolts"][index].update(change)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda p, d: group(p, 1, count=1), "обрезок"),  # один болт не удержит диск
        (lambda p, d: group(p, 2, last_operation=8), "деталь"),
        (lambda p, d: group(p, 1, thread_mm=10, count=4), "не помещаются"),
        (lambda p, d: group(p, 0, count=60), "не помещаются"),
        (lambda p, d: d["operations"][13]["features"].pop(), "режет плиту"),  # нет понижения
        (lambda p, d: d["operations"][16]["features"].pop(), "в плите нет резьбы M6"),
        (lambda p, d: d["frames"][2].update(up="bottom", turned_about="x"), "сверху"),
        (lambda p, d: group(p, 2, first_operation=1), "режет плиту, пальцы или болты"),
    ],
)
def test_bad_clamping_is_found(machine: Machine, change: Any, message: str) -> None:
    assert message in built_with(machine, change)[1]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: s[2]["operations"][5].update(stop_after=None), "нужен stop_after"),
        (lambda s: s[2]["bolts"].pop(), "ничем не прижата") ,
        (lambda s: s[2]["bolts"].clear(), "не указаны болты"),
        (lambda s: s[0]["operations"].pop(), "цековка под головку"),
        (lambda s: s[2]["preparation"]["operations"].pop(), "нет операции нарезания M12"),
        (lambda s: s[2]["bolts"][2].update(first_operation=1), "а её фрезеруют"),
        (lambda s: s[2]["bolts"][2].update(first_operation=1), "к этому времени ещё нет"),
        (lambda s: s[2]["bolts"][1].update(last_operation=5), "диск держат"),
        (lambda s: s[2]["operations"][6].update(kind="boring"), "расточная головка"),
        (lambda s: s[2]["bolts"][0].update(last_operation=99), "неверные операции"),
    ],
)  # fmt: skip
def test_bad_plan_of_bolts_is_found(machine: Machine, change: Any, message: str) -> None:
    report, plan, _ = scheme()
    change(plan["setups"])
    if message == "ничем не прижата":
        plan["setups"][2]["bolts"][0]["last_operation"] = 6
    assert message in " ".join(check_plan(PlanDraft.model_validate(plan), report, machine))


def test_places_are_symmetric_and_apart() -> None:
    places = in_corners(OCTAGON, Size(x=410, y=170, z=20), 16.5, 18, 10, 2)
    assert len(places) == 8
    assert {(-x, y) for x, y in places} == set(places) == {(x, -y) for x, y in places}
    assert min(math.dist(a, b) for a in places for b in places if a != b) > 40
    disc = in_disc((0, 0), 49.5, 8, 4)
    assert [math.hypot(x, y) for x, y in disc] == pytest.approx([15.25] * 4, abs=0.01)
    with pytest.raises(ValueError, match="не помещаются 4 болта M8"):
        in_disc((0, 0), 37.5, 8, 4)


def test_pieces() -> None:
    grid = np.zeros((40, 40), dtype=bool)
    grid[2:30, 2:30] = True
    grid[10:20, 10:20] = False
    grid[12:18, 12:18] = True  # диск внутри
    found = split(grid, 1.0)
    assert sorted(found.areas.values()) == [36.0, 684.0]
    assert found.areas[found.main] == 684
