"""Код вокруг агента. Команда claude подменена, качество чтения здесь не проверяется."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from milling_agent.agents.drawing_analyst import as_text, main, problems
from milling_agent.agents.drawing_input import prepare, tiles
from milling_agent.agents.drawing_score import score
from milling_agent.core.drawing import DrawingReport
from test_model3d import save_part


def dimension(nominal: float, **changes: Any) -> dict[str, Any]:
    base = {
        "kind": "length", "meaning": "размер", "written": f"{nominal:g}", "nominal": nominal,
        "unit": "mm", "upper": None, "lower": None, "quantity": 1, "location": "вид сверху",
        "confidence": "certain",
    }  # fmt: skip
    return base | changes


def report(**changes: Any) -> DrawingReport:
    text = {"written": "Сталь 20", "location": "надпись", "confidence": "certain"}
    base = {
        "title": text, "material": text, "mass_kg": 1.0, "scale": "1:1", "views": ["сверху"],
        "overall": [dimension(100), dimension(50), dimension(10)], "features": [],
        "general_roughness": None, "general_tolerance": None, "notes": [], "questions": [],
    }  # fmt: skip
    return DrawingReport.model_validate(base | changes)


@pytest.fixture
def drawing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    path = Path("part.png")
    Image.new("RGB", (740, 530), "white").save(path)
    return path


def fake_claude(monkeypatch: pytest.MonkeyPatch, answer: dict[str, Any]) -> Path:
    """Подставная команда claude: запоминает аргументы и печатает answer."""
    bin_dir = Path("bin").resolve()
    bin_dir.mkdir()
    (bin_dir / "answer.json").write_text(json.dumps(answer), encoding="utf-8")
    script = bin_dir / "claude"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, sys\n"
        f"seen = [sys.argv[1:], os.getcwd(), 'ANTHROPIC_API_KEY' in os.environ]\n"
        f"json.dump(seen, open({str(bin_dir / 'seen.json')!r}, 'w'))\n"
        f"print(open({str(bin_dir / 'answer.json')!r}).read())\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    return bin_dir / "seen.json"


def test_one_command_writes_result_next_to_drawing(
    drawing: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    Path("evals").mkdir()
    reference = {"dimensions": [{"name": "длина", "kind": "length", "nominal": 100}]}
    Path("evals/part.json").write_text(json.dumps(reference), encoding="utf-8")
    seen = fake_claude(monkeypatch, {"structured_output": report().model_dump()})
    assert main([str(drawing)]) == 0
    result = Path("part_analysis.txt").read_text(encoding="utf-8")
    assert "Сталь 20" in result and "ЭТАЛОН" not in result
    assert "верно 1 из 1" in capsys.readouterr().out

    arguments, folder, has_key = json.loads(seen.read_text(encoding="utf-8"))
    system = arguments[arguments.index("--system-prompt") + 1]
    assert system.index("Ничего не додумывай") < system.index("Ты Drawing Analyst")
    assert arguments[arguments.index("--tools") + 1] == "Read"
    assert "evals" not in " ".join(arguments)  # об эталоне агент не знает
    assert folder == str(Path("out/drawing/part").resolve())
    assert len(list(Path(folder).glob("*.png"))) == 7
    assert not has_key


def test_model_next_to_drawing_is_used(
    drawing: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    pytest.importorskip("OCP", reason="нужен пакет cad")
    save_part(Path("part.step"))
    seen = fake_claude(monkeypatch, {"structured_output": report().model_dump()})
    assert main([str(drawing)]) == 0
    assert "part.step" in capsys.readouterr().out
    assert "model.json" in seen.read_text(encoding="utf-8")
    assert json.loads(Path("out/drawing/part/model.json").read_text())["cylinders"]


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ({"is_error": True, "result": "not signed in"}, "not signed in"),
        ({"structured_output": {}}, "не соответствует схеме"),
    ],
)
def test_failure_is_explained(
    drawing: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
    answer: dict[str, Any],
    message: str,
) -> None:
    fake_claude(monkeypatch, answer)
    assert main([str(drawing)]) == 1
    assert message in capsys.readouterr().err
    assert not Path("part_analysis.txt").exists()


def test_unknown_file_type_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="dwg"):
        prepare(tmp_path / "part.dwg", tmp_path)


def test_tiles_overlap() -> None:
    parts = [t for _, t in tiles(Image.new("RGB", (3000, 2000)))]
    assert sum(t.width for t in parts[:3]) > 3000


def test_doubt_goes_to_a_human() -> None:
    assert problems(report()) == []
    bad = report(overall=[dimension(100), dimension(50, confidence="unsure")])
    found = " ".join(problems(bad))
    assert "неуверенно" in found and "ни одного вопроса" in found and "габарит" in found
    assert "НУЖЕН ОТВЕТ ЧЕЛОВЕКА" in as_text(bad)


def test_score_finds_missing_wrong_and_extra(tmp_path: Path) -> None:
    reference = tmp_path / "ref.json"
    items = [
        {"name": "длина", "kind": "length", "nominal": 100},
        {"name": "ширина", "kind": "length", "nominal": 50, "upper": 0.1},
        {"name": "отверстие", "kind": "diameter", "nominal": 10},
    ]
    reference.write_text(json.dumps({"dimensions": items}), encoding="utf-8")
    result = score(report(), reference)
    assert result.missing == ["отверстие"]  # длина 10 не засчитана за диаметр 10
    assert [w.split(":")[0] for w in result.wrong_details] == ["ширина"]
    assert result.extra == ["размер: 10"]
    assert "верно 1 из 3" in result.as_text()
