import pytest
from pydantic import ValidationError

from milling_agent.core.process import FixturePlate, ProcessPlan, Setup
from milling_agent.core.program import Line, Operation, Rapid, SetupProgram
from milling_agent.core.stock import Allowance, Size, calculate_stock
from milling_agent.report.setup_sheet import setup_sheet

STOCK = calculate_stock(
    Size(x=100, y=60, z=20), Allowance(side=5, top=1, bottom=1), density_g_cm3=7.85
)


def program(number: int, stop: str | None = None) -> SetupProgram:
    moves = (Rapid(x=0, y=0, z=50), Line(x=5, feed=100))
    first = Operation(
        name="FACE", tool_number=1, tool_name="FACEMILL D63", rpm=1000, moves=moves, stop_after=stop
    )
    last = first.model_copy(update={"name": "CONTOUR", "stop_after": None})
    return SetupProgram(number=number, name="TEST", safe_z=50, operations=(first, last))


def setup(number: int, **changes: object) -> Setup:
    data = {
        "number": number,
        "title": "Верх",
        "holding": "vise",
        "description": "Лежит на подкладках",
        "zero": "центр",
        "program": program(number),
    }
    return Setup.model_validate(data | changes)


def test_sheet_shows_holding_plate_program_and_stops() -> None:
    plate = FixturePlate(
        stock=STOCK,
        material="Сталь 20",
        holding="в тисках",
        zero="опора",
        parts=("болт M16",),
        program=program(900),
    )
    on_plate = setup(
        2,
        title="Контур",
        holding="fixture_plate",
        plate=plate,
        program=program(2, "MOVE BOLTS TO SLOTS"),
    )
    text = setup_sheet(
        ProcessPlan(
            part="Плита",
            material="Сталь 20",
            stock=STOCK,
            setups=(setup(1), on_plate),
            tools=("T1 FACEMILL D63, 123",),
            manual_work=("Снять заусенцы",),
        )
    )
    assert "Установок: 2" in text
    assert "1. Верх: в тисках" in text
    assert "2. Контур: на плите" in text
    assert text.index("ПОДГОТОВКА ПЛИТЫ") < text.index("O900") < text.index("УСТАНОВКА 2")
    assert "Ноль: опора" in text and "болт M16" in text
    assert "T1 FACEMILL D63, 123" in text
    assert text.index("УСТАНОВКА 2") < text.index("ПОСЛЕ СТАНКА, ВРУЧНУЮ")
    assert "M00, СТОП: MOVE BOLTS TO SLOTS" in text


def test_plate_without_its_program_is_rejected() -> None:
    with pytest.raises(ValidationError, match="программа подготовки"):
        setup(1, holding="fixture_plate")
