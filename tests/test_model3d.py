"""Плита с тем, чего не видно на чертеже: глухое отверстие и цековка снизу."""

from pathlib import Path
from typing import Any

import pytest

from milling_agent.core.model3d import find_model, read_model

pytest.importorskip("OCP", reason="нужен пакет cad")


def save_part(path: Path) -> None:
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    from OCP.STEPControl import STEPControl_StepModelType, STEPControl_Writer

    def drill(shape: Any, x: float, y: float, z: float, r: float, h: float) -> Any:
        axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1))
        return BRepAlgoAPI_Cut(shape, BRepPrimAPI_MakeCylinder(axis, r, h).Shape()).Shape()

    part = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(100, 60, 18)).Shape()
    part = drill(part, 20, 30, -1, 4, 30)  # сквозное D8
    part = drill(part, 20, 30, -1, 6.5, 6)  # цековка D13x5 снизу
    part = drill(part, 70, 30, 8, 5, 30)  # глухое D10 глубиной 10 сверху
    part = drill(part, 100, 30, -1, 9, 30)  # открытый паз: половина круга
    writer = STEPControl_Writer()
    writer.Transfer(part, STEPControl_StepModelType.STEPControl_AsIs)
    writer.Write(str(path))


def test_depth_side_and_through(tmp_path: Path) -> None:
    path = tmp_path / "part.STEP"
    save_part(path)
    assert find_model(tmp_path / "part.png") == path
    model = read_model(path)
    assert model.size == pytest.approx((100, 60, 18))
    found = {c.diameter: c for c in model.cylinders}

    blind = found[10]
    assert (blind.kind, blind.length, blind.axis_open_through_part) == ("hole", 10, False)
    assert (blind.open_at_start, blind.open_at_end) == (False, True)  # открыто сверху
    assert blind.center == (20, 0, 0)

    counterbore, hole = found[13], found[8]
    assert (counterbore.length, counterbore.start) == (5, -9)  # от нижней плоскости
    assert (hole.length, hole.axis_open_through_part) == (13, True)
    assert found[18].kind == "arc"
    assert model.plane_levels["Z"] == [-9, -4, -1, 9]


def test_no_model_and_broken_model(tmp_path: Path) -> None:
    assert find_model(tmp_path / "part.png") is None
    bad = tmp_path / "part.stp"
    bad.write_text("not a step file")
    with pytest.raises(ValueError, match="модел"):
        read_model(bad)
