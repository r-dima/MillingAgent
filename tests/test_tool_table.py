"""Общая таблица: каждая строка читается, у каждой есть источник, пробелы известны."""

from pathlib import Path
from typing import get_args

from milling_agent.core.tools import MaterialGroup, load_tools, tool_rows

FOLDER = Path(__file__).parents[1] / "config/tools"
TABLES = {g: load_tools(FOLDER, g) for g in get_args(MaterialGroup)}
THREADS = {5: "4_2", 6: "5", 8: "6_8", 10: "8_5", 12: "10_2", 16: "14"}


def test_every_tool_has_rates() -> None:
    assert set(tool_rows(FOLDER)) == {i for table in TABLES.values() for i in table}


def test_numbers_come_from_links() -> None:
    tools = [t for table in TABLES.values() for t in table.values()]
    assert not [t.id for t in tools if t.status == "assumption"]
    for tool in tools:
        if tool.status != "assumption":
            assert tool.source.startswith("https://") and tool.tool_source.startswith("https://")
        assert (tool.status == "analog") == bool(tool.analog_of), tool.id
        assert tool.vc_max is None or tool.vc <= tool.vc_max


def test_steel_and_aluminium_cover_common_threads() -> None:
    for group in ("P1", "N1"):
        for thread, drill in THREADS.items():
            assert f"tap{thread}" in TABLES[group] and f"drill{drill}" in TABLES[group]


def test_known_rows() -> None:
    mill = TABLES["P1"]["em10"]
    assert (mill.vc, mill.feed, mill.cutting_length) == (150, 0.072, 22)
    assert TABLES["N1"]["alu10"].feed == 0.09
    assert "em10" not in TABLES["N1"]
