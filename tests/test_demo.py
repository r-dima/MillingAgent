"""Демо для учебной детали: проходит все проверки и даёт те же файлы, что лежат в репозитории."""

import shutil
from pathlib import Path

import pytest

from milling_agent.demo import EXAMPLE, DemoError, make


def test_demo_gives_the_published_files() -> None:
    files, built, measured = make(EXAMPLE)
    published = {p.name: p.read_text(encoding="utf-8") for p in (EXAMPLE / "nc").iterdir()}
    assert files == published
    assert not built.verdict.problems
    assert measured.endswith("26 из 26")


def test_demo_stops_when_the_blind_reading_differs(tmp_path: Path) -> None:
    folder = tmp_path / "demo"
    shutil.copytree(EXAMPLE, folder)
    reading = folder / "reading.json"
    text = reading.read_text(encoding="utf-8")
    assert '"diameter_mm": 11.0' in text
    reading.write_text(text.replace('"diameter_mm": 11.0', '"diameter_mm": 12.0'), encoding="utf-8")
    with pytest.raises(DemoError, match="Измерение"):
        make(folder)
