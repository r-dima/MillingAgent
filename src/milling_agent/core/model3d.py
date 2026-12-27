"""Чтение 3D-модели STEP: габарит, цилиндры, плоскости. Нужен пакет: pip install -e ".[cad]".

Модель только поясняет чертёж: глубину, сторону, сквозное или глухое. Размеры берутся с чертежа.
Координаты считаются от центра габарита.
"""

import importlib
import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

Vector = tuple[float, float, float]
SUFFIXES = (".step", ".stp")


@dataclass(frozen=True)
class Cylinder:
    kind: str
    """hole - отверстие, boss - выступ, arc - скругление или дно паза, не полный круг."""
    diameter: float
    axis: str
    center: Vector
    start: float
    end: float
    length: float
    open_at_start: bool | None
    open_at_end: bool | None
    axis_open_through_part: bool | None
    """Ось свободна через всю деталь. Для цековки это сквозное отверстие под ней."""


@dataclass(frozen=True)
class Model3D:
    size: Vector
    volume_mm3: float
    cylinders: list[Cylinder]
    plane_levels: dict[str, list[float]]
    """Координаты плоских граней поперёк каждой оси."""
    cones: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def find_model(drawing: Path) -> Path | None:
    """Модель лежит рядом с чертежом и называется так же."""
    for path in sorted(drawing.parent.iterdir()):
        if path.stem == drawing.stem and path.suffix.lower() in SUFFIXES:
            return path
    return None


def _ocp(name: str) -> Any:
    try:
        return importlib.import_module(f"OCP.{name}")
    except ModuleNotFoundError:
        raise ValueError('Для модели STEP нужен пакет: pip install -e ".[cad]"') from None


def _axis_name(direction: Vector) -> str | None:
    for i, name in enumerate("XYZ"):
        if abs(abs(direction[i]) - 1) < 1e-6:
            return name
    return None


def read_model(path: Path) -> Model3D:
    reader = _ocp("STEPControl").STEPControl_Reader()
    if reader.ReadFile(str(path)) != _ocp("IFSelect").IFSelect_ReturnStatus.IFSelect_RetDone:
        raise ValueError(f"Не удалось прочитать модель {path.name}")
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape.IsNull():
        raise ValueError(f"В модели {path.name} нет тела")

    box = _ocp("Bnd").Bnd_Box()
    _ocp("BRepBndLib").BRepBndLib.AddOptimal_s(shape, box, False, False)
    low, high = box.CornerMin(), box.CornerMax()
    lows = (low.X(), low.Y(), low.Z())
    highs = (high.X(), high.Y(), high.Z())
    middle: Vector = tuple((a + b) / 2 for a, b in zip(lows, highs, strict=True))
    size: Vector = tuple(round(b - a, 4) for a, b in zip(lows, highs, strict=True))
    props = _ocp("GProp").GProp_GProps()
    _ocp("BRepGProp").BRepGProp.VolumeProperties_s(shape, props)

    kinds = _ocp("GeomAbs").GeomAbs_SurfaceType
    reversed_face = _ocp("TopAbs").TopAbs_Orientation.TopAbs_REVERSED
    levels: dict[str, set[float]] = {"X": set(), "Y": set(), "Z": set()}
    parts: dict[tuple[Any, ...], list[tuple[float, float, float]]] = defaultdict(list)
    cones = []
    for face in _faces(shape):
        surface = _ocp("BRepAdaptor").BRepAdaptor_Surface(face)
        kind = surface.GetType()
        if kind == kinds.GeomAbs_Plane:
            normal, point = surface.Plane().Axis().Direction(), surface.Plane().Location()
            name = _axis_name((normal.X(), normal.Y(), normal.Z()))
            if name:
                i = "XYZ".index(name)
                levels[name].add(round((point.X(), point.Y(), point.Z())[i] - middle[i], 3) + 0.0)
        elif kind == kinds.GeomAbs_Cone:
            cone = surface.Cone()
            at = surface.Value(surface.FirstUParameter(), surface.FirstVParameter())
            to = surface.Value(surface.FirstUParameter(), surface.LastVParameter())
            center = cone.Location()
            cones.append(
                {
                    "full_angle_deg": round(abs(2 * math.degrees(cone.SemiAngle())), 2),
                    "center": _relative(center, middle),
                    "from": _relative(at, middle),
                    "to": _relative(to, middle),
                }
            )
        elif kind == kinds.GeomAbs_Cylinder:
            cylinder = surface.Cylinder()
            direction, origin = cylinder.Axis().Direction(), cylinder.Axis().Location()
            vector = (direction.X(), direction.Y(), direction.Z())
            name = _axis_name(vector)
            inside = (face.Orientation() == reversed_face) == cylinder.Direct()
            place = _relative(origin, middle)
            v0, v1 = surface.FirstVParameter(), surface.LastVParameter()
            if name:
                i = "XYZ".index(name)
                sign = 1 if vector[i] > 0 else -1
                ends = sorted((place[i] + sign * v0, place[i] + sign * v1))
                place = tuple(0.0 if k == i else c for k, c in enumerate(place))  # type: ignore[assignment]
                label = name
            else:
                ends, label = [v0, v1], "наклонная " + ", ".join(f"{c:.4f}" for c in vector)
            key = (inside, round(2 * cylinder.Radius(), 4), label, _rounded(place))
            sweep = surface.LastUParameter() - surface.FirstUParameter()
            parts[key].append((ends[0], ends[1], sweep))

    inside_of = _classifier(shape)
    cylinders = []
    for (inside, diameter, label, place), pieces in parts.items():
        for start, end, sweep in _joined(pieces):
            full = sweep > 2 * math.pi - 0.01
            opened: tuple[bool | None, bool | None] = (None, None)
            through = None
            if inside and full and label in "XYZ":
                i = "XYZ".index(label)

                def free(z: float, i: int = i, place: Vector = place) -> bool:
                    point = [c + m for c, m in zip(place, middle, strict=True)]
                    point[i] = z + middle[i]
                    return not inside_of(point)

                opened = (free(start - 0.01), free(end + 0.01))
                half = size[i] / 2
                steps = max(20, math.ceil(size[i]))
                through = all(free(-half + size[i] * (k + 0.5) / steps) for k in range(steps))
            cylinders.append(
                Cylinder(
                    "arc" if not full else "hole" if inside else "boss",
                    diameter, label, place, round(start, 3), round(end, 3),
                    round(end - start, 3), *opened, through,
                )
            )  # fmt: skip
    cylinders.sort(key=lambda c: (c.kind, -c.diameter, c.center))
    return Model3D(
        size, round(props.Mass(), 1), cylinders, {k: sorted(v) for k, v in levels.items()}, cones
    )


def _faces(shape: Any) -> list[Any]:
    top = _ocp("TopAbs").TopAbs_ShapeEnum
    explorer = _ocp("TopExp").TopExp_Explorer(shape, top.TopAbs_FACE)
    faces = []
    while explorer.More():
        faces.append(_ocp("TopoDS").TopoDS.Face(explorer.Current()))
        explorer.Next()
    return faces


def _relative(point: Any, middle: Vector) -> Vector:
    return _rounded((point.X() - middle[0], point.Y() - middle[1], point.Z() - middle[2]))


def _rounded(v: Vector) -> Vector:
    return (round(v[0], 3) + 0.0, round(v[1], 3) + 0.0, round(v[2], 3) + 0.0)


def _joined(pieces: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    """STEP часто делит отверстие на две половины: складывает куски с одинаковыми концами."""
    sums: dict[tuple[float, float], float] = defaultdict(float)
    for start, end, sweep in pieces:
        sums[(round(start, 3), round(end, 3))] += sweep
    return [(a, b, s) for (a, b), s in sums.items()]


def _classifier(shape: Any) -> Any:
    solid = _ocp("BRepClass3d").BRepClass3d_SolidClassifier(shape)
    point = _ocp("gp").gp_Pnt
    state = _ocp("TopAbs").TopAbs_State.TopAbs_IN

    def inside(p: list[float]) -> bool:
        solid.Perform(point(*p), 1e-6)
        return bool(solid.State() == state)

    return inside
