"""Траектория -> G-код -> снятие материала. Часть тестов портит программу."""

from pathlib import Path

import pytest

from milling_agent.cam import toolpath as tp
from milling_agent.core.machine import Machine
from milling_agent.core.program import Operation, SetupProgram
from milling_agent.core.tools import Tool, load_tools, renumber
from milling_agent.post.generic import GenericPost
from milling_agent.sim.gcode import GCodeError, parse
from milling_agent.sim.removal import RemovalReport, Workpiece, simulate

TOOLS = renumber(
    load_tools(Path(__file__).parents[1] / "config/tools", "P1"), ("em10", "ream12", "em16")
)


def run(machine: Machine, *operations: Operation) -> tuple[str, Workpiece, RemovalReport]:
    program = SetupProgram(number=1, name="TEST", safe_z=tp.SAFE_Z, operations=operations)
    code = GenericPost(machine).generate(program)
    return code, *cut(code)


def cut(code: str) -> tuple[Workpiece, RemovalReport]:
    part = Workpiece((100, 100), top=0, bottom=-20)
    by_number: dict[int, Tool] = {t.number: t for t in TOOLS.values()}
    return part, simulate(part, parse(code), by_number)


def pocket(machine: Machine) -> Operation:
    return tp.circular_pocket(
        TOOLS["em16"],
        machine,
        center=(0, 0),
        diameter=60,
        top=0,
        bottom=-15,
        max_ap=8,
        helix_pitch=1.5,
        name="POCKET",
    )


def test_pocket_has_right_size_and_depth(machine: Machine) -> None:
    _, part, report = run(machine, pocket(machine))
    inside = (abs(part.x) < 50)[:, None] & (abs(part.y) < 50)
    removed = inside & (part.height < -1e-6)
    assert report.problems == []
    assert part.height[inside].min() == pytest.approx(-15)
    area = removed.sum() * part.step**2
    assert area == pytest.approx(3.14159 * 30**2, rel=0.02)
    assert part.height[removed].max() == pytest.approx(-15)


def test_rapid_into_material_is_found(machine: Machine) -> None:
    code, _, _ = run(machine, pocket(machine))
    bad = code.replace("Z1.\n", "Z-3.\n", 1)
    assert bad != code
    assert "ускоренном" in cut(bad)[1].problems[0]


def test_reamer_without_hole_is_found(machine: Machine) -> None:
    ream = tp.holes(
        TOOLS["ream12"], machine, points=[(0, 0)], z_bottom=-22, cycle="bore", name="REAM"
    )
    assert "нет отверстия" in run(machine, ream)[2].problems[0]


def test_reader_rejects_unsafe_programs(machine: Machine) -> None:
    code, _, _ = run(machine, pocket(machine))
    for old, new, message in (
        ("G43 H3", "G43 H2", "корректор"),
        (" M03", "", "без шпинделя"),
        ("G17", "G18", "неизвестные"),
    ):
        assert old in code
        with pytest.raises(GCodeError, match=message):
            parse(code.replace(old, new, 1))
