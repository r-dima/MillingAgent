"""Учебный постпроцессор: простой текст, который читает независимая проверка."""

import pytest

from milling_agent.core.machine import Machine
from milling_agent.core.program import Arc, Drill, Line, Operation, Rapid, SetupProgram
from milling_agent.post import PostError, post_for
from milling_agent.post.generic import GenericPost
from milling_agent.sim.gcode import GCodeError, parse


def operation(*moves: object, **changes: object) -> Operation:
    data = {"name": "SIDE", "tool_number": 1, "tool_name": "ENDMILL D10", "rpm": 1000}
    path = (Rapid(x=0, y=0, z=50), *moves, Rapid(z=50))
    return Operation.model_validate(data | {"moves": path} | changes)


def generate(machine: Machine, *operations: Operation) -> str:
    program = SetupProgram(number=7, name="TEST", safe_z=50, operations=operations)
    return GenericPost(machine).generate(program)


def test_whole_program(machine: Machine) -> None:
    tap = Drill(cycle="tap", points=((1, 1), (9, 1)), z_bottom=-5, z_retract=2, feed=100)
    text = generate(
        machine,
        operation(
            Rapid(z=-2),
            Line(x=5, feed=100, compensation="on"),
            Arc(x=5, y=0, i=-5, j=0, clockwise=False, feed=80),
            Line(x=0, feed=100, compensation="off"),
        ),
        operation(Rapid(z=5), tap, tool_number=2, tool_name="TAP M6", name="THREAD"),
    )
    assert (
        text
        == """%
O7
(TEST)
(DEMO POST. NOT FOR A REAL MACHINE)
(T1: ENDMILL D10)
(T2: TAP M6)
G21 G17 G40 G49 G80 G90

T1 M06 (ENDMILL D10)
(SIDE)
S1000 M03
G54 G00 X0. Y0.
G43 H1 Z50.
M08
G00 Z-2.
G01 G41 D1 X5. F100.
G03 X5. Y0. I-5. J0. F80.
G01 G40 X0. F100.
G00 Z50.
M09
M05
G91 G28 Z0.
G90

T2 M06 (TAP M6)
(THREAD)
S1000 M03
G54 G00 X0. Y0.
G43 H2 Z50.
M08
G00 Z5.
G98 G84 Z-5. R2. F100. X1. Y1.
X9. Y1.
G80
G00 Z50.
M09
M05
G91 G28 Z0.
G90
G91 G28 X0. Y0.
G90
M30
%
"""
    )
    path = parse(text)
    assert {s.tool for s in path} == {1, 2}
    assert min(s.end[2] for s in path) == -5


def test_stop_keeps_tool_and_restores_everything(machine: Machine) -> None:
    text = generate(
        machine,
        operation(Line(x=5, feed=100), stop_after="MOVE BOLTS"),
        operation(Line(x=9, feed=100), name="SECOND"),
    )
    tail = text[text.index("M00") :]
    assert tail.startswith("M00\n(MOVE BOLTS)\n(SECOND)\nS1000 M03\nG54 G00 X0. Y0.\nG43 H1 Z50.\n")
    assert text.count("M06") == 1
    parse(text)


def test_never_moves_diagonally_in_rapid(machine: Machine) -> None:
    text = generate(machine, operation(Rapid(x=20, z=5), Line(x=30, feed=100), Rapid(x=0, z=40)))
    assert "G00 X20.\nG00 Z5." in text  # вниз: сначала место
    assert "G00 Z40.\nG00 X0." in text  # вверх: сначала высота


@pytest.mark.parametrize(
    ("moves", "changes", "message"),
    [
        ([Line(x=5, feed=100)], {"rpm": 20000}, "об/мин"),
        ([Line(x=5, feed=99999)], {}, "Подача"),
        ([Line(x=900, feed=100)], {}, "Размах по X"),
        ([Arc(x=10, y=0, i=3, j=0, clockwise=True, feed=100)], {}, "Радиусы"),
        ([Line(x=5, feed=100, compensation="on")], {}, "коррекци"),
        ([Line(x=5, feed=100, compensation="off")], {}, "не переключить"),
        ([Line(z=5, feed=100, compensation="on")], {}, "не переключить"),
    ],
)
def test_unsafe_program_is_rejected(
    machine: Machine, moves: list[object], changes: dict[str, object], message: str
) -> None:
    with pytest.raises(PostError, match=message):
        generate(machine, operation(*moves, **changes))


def test_low_approach_and_retract_are_rejected(machine: Machine) -> None:
    low = operation(moves=(Rapid(x=0, y=0, z=1), Line(x=5, feed=100)))
    with pytest.raises(PostError, match="безопасной"):
        generate(machine, low)
    end = operation(moves=(Rapid(x=0, y=0, z=50), Rapid(z=5), Line(x=5, feed=100)))
    with pytest.raises(PostError, match="закончилась"):
        generate(machine, end)


def test_reader_checks_radius_offset(machine: Machine) -> None:
    on, off = (Line(x=x, feed=100, compensation=c) for x, c in ((5, "on"), (0, "off")))
    text = generate(machine, operation(on, off))
    for bad in (text.replace("D1", "D2"), text.replace("G40 X0.", "X0.")):
        with pytest.raises(GCodeError):
            parse(bad)


def test_post_is_chosen_by_machine(machine: Machine) -> None:
    assert isinstance(post_for(machine), GenericPost)
    with pytest.raises(PostError, match="нет постпроцессора"):
        post_for(machine.model_copy(update={"post": "missing"}))
