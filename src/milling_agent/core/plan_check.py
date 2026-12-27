"""Проверка плана кодом: полнота, порядок, резьба, крепление, стол станка."""

from collections.abc import Iterable, Mapping

from milling_agent.core.drawing import DrawingReport, Feature
from milling_agent.core.machine import Machine
from milling_agent.core.plan import BoltGroup, PlanDraft, PlannedOperation, PlannedSetup
from milling_agent.core.stock import Allowance, Size, Stock, calculate_stock

DENSITY = {"P": 7.85, "M": 7.9, "K": 7.2, "N": 2.7}
# Крупный шаг метрической резьбы, ГОСТ 8724 / ISO 261
COARSE_PITCH = {
    3: 0.5, 4: 0.7, 5: 0.8, 6: 1.0, 8: 1.25, 10: 1.5, 12: 1.75, 14: 2.0, 16: 2.0, 18: 2.5, 20: 2.5,
    22: 2.5, 24: 3.0, 27: 3.0, 30: 3.5,
}  # fmt: skip
_TOOLS = {
    "face_milling": {"face_mill", "end_mill"},
    "contour_milling": {"end_mill"},
    "pocket_milling": {"end_mill"},
    "slot_milling": {"end_mill"},
    "spot_drilling": {"spot_drill"},
    "drilling": {"drill"},
    "counterboring": {"end_mill"},
    "boring": {"boring_head"},
    "reaming": {"reamer"},
    "tapping": {"tap"},
    "chamfering": {"chamfer_mill", "spot_drill"},
}
_HOLES = {"hole", "threaded_hole", "counterbore", "countersink"}
_OPENING = {"drilling", "pocket_milling"}
_PRECISE = {"reaming", "boring", "pocket_milling"}


def part_size(report: DrawingReport) -> Size:
    """Две большие стороны габарита - X и Y, меньшая - толщина."""
    values = sorted((d.nominal for d in report.overall), reverse=True)
    if len(values) != 3:
        raise ValueError(f"В отчёте о чертеже {len(values)} габаритных размера вместо трёх")
    return Size(x=values[0], y=values[1], z=values[2])


def stock_of(plan: PlanDraft, report: DrawingReport) -> Stock:
    s = plan.stock
    return calculate_stock(
        part_size(report),
        Allowance(side=s.side_mm, top=s.top_mm, bottom=s.bottom_mm),
        density_g_cm3=DENSITY[s.material_group[0]],
        thicknesses_mm=(s.sheet_thickness_mm,) if s.sheet_thickness_mm else (),
    )


def check_plan(plan: PlanDraft, report: DrawingReport, machine: Machine) -> list[str]:
    found = _structure(plan)
    try:
        size = stock_of(plan, report).size
        if size.x > machine.travel_x_mm or size.y > machine.travel_y_mm:
            found.append(f"заготовка {size.x:g}x{size.y:g} больше хода станка")
    except ValueError as error:
        found.append(f"заготовка: {error}")

    part_operations = [op for s in plan.setups for op in s.operations]
    plate_operations = [op for s in plan.setups if s.preparation for op in s.preparation.operations]
    for op in (*part_operations, *plate_operations):
        found += _operation(op)

    holes = {f.name for f in report.features if f.kind in _HOLES}
    found += [
        f"{op.name}: назови в features и отверстия, у которых снимается фаска"
        for op in part_operations
        if op.kind == "chamfering" and not holes & set(op.features)
    ]
    found += _bolts(plan, report)
    names = {f.name for f in report.features}
    groups = {b.name for s in plan.setups for b in s.bolts}
    found += [f"болты «{n}» названы как элемент чертежа" for n in sorted(groups & names)]
    used = {name for op in part_operations for name in op.features}
    found += [f"элемент «{n}» не обрабатывается ни в одной операции" for n in sorted(names - used)]
    found += [f"элемента «{n}» нет в отчёте о чертеже" for n in sorted(used - names - groups)]
    for feature in report.features:
        found += _feature(feature, [op for op in part_operations if feature.name in op.features])
    return found


def _structure(plan: PlanDraft) -> list[str]:
    found = []
    if not plan.setups or [s.number for s in plan.setups] != list(range(1, len(plan.setups) + 1)):
        found.append("установки должны нумероваться по порядку с 1")
    for s in plan.setups:
        where = f"установка {s.number}"
        if not s.operations:
            found.append(f"{where}: нет операций")
        elif s.operations[-1].stop_after:
            found.append(f"{where}: остановка после последней операции не нужна")
        if s.holding == "fixture_plate" and not (s.preparation and s.preparation.operations):
            found.append(f"{where}: крепление на плите, но нет операций её подготовки")
        if s.holding == "fixture_plate" and not s.bolts:
            found.append(f"{where}: не указаны болты, которыми прижата деталь")
        if s.holding == "vise" and s.bolts:
            found.append(f"{where}: в тисках болты не нужны")
        if s.holding == "vise" and s.preparation:
            found.append(f"{where}: в тисках плита не нужна")
    return found


def _bolts(plan: PlanDraft, report: DrawingReport) -> list[str]:
    found: list[str] = []
    names = [b.name for s in plan.setups for b in s.bolts]
    if len(set(names)) != len(names):
        found.append("имена групп болтов повторяются")
    kinds = {f.name: f.kind for f in report.features}
    for s in plan.setups:
        where, last = f"установка {s.number}", len(s.operations)
        if s.holding != "fixture_plate" or not s.bolts:
            continue
        for b in s.bolts:
            if not 1 <= b.first_operation <= b.last_operation <= last or b.count < 1:
                return [*found, f"{where}: у болтов «{b.name}» неверные операции или количество"]
            found += [f"{where}: {text}" for text in _bolt_group(plan, s, b, kinds)]
        for i in range(1, last + 1):
            if not any(b.first_operation <= i <= b.last_operation for b in s.bolts):
                found.append(f"{where}: на операции {i} деталь ничем не прижата")
        changes = {b.first_operation - 1 for b in s.bolts} | {b.last_operation for b in s.bolts}
        for i in sorted(changes - {0, last}):
            if not s.operations[i - 1].stop_after:
                found.append(f"{where}: после операции {i} меняются болты, нужен stop_after")
    return found


def _bolt_group(
    plan: PlanDraft, setup: PlannedSetup, bolt: BoltGroup, kinds: Mapping[str, str]
) -> list[str]:
    name, found = f"болты «{bolt.name}»", []
    plate = setup.preparation.operations if setup.preparation else []
    if not any(op.kind == "tapping" and op.tool.diameter_mm == bolt.thread_mm for op in plate):
        found.append(f"{name}: в плите нет операции нарезания M{bolt.thread_mm:g}")
    stand = setup.operations[bolt.first_operation - 1 : bolt.last_operation]
    earlier = [op for s in plan.setups if s.number < setup.number for op in s.operations]
    if bolt.place == "part_holes":
        if kinds.get(bolt.feature or "") not in ("hole", "threaded_hole"):
            return [*found, f"{name}: feature должен быть отверстием детали"]
        before = [*earlier, *setup.operations[: bolt.first_operation - 1]]
        if not any(bolt.feature in op.features and op.kind in _OPENING for op in before):
            found.append(f"{name}: отверстия «{bolt.feature}» к этому времени ещё нет")
        if any(op.kind == "face_milling" for op in stand):
            found.append(f"{name}: головки лежат на плоскости, а её фрезеруют")
        if any(bolt.feature in op.features for op in stand):
            found.append(f"{name}: отверстие занято болтом, а его обрабатывают")
        return found
    for kind, text in (("drilling", "сверление"), ("counterboring", "цековка под головку")):
        if not any(bolt.name in op.features and op.kind == kind for op in earlier):
            found.append(f"{name}: до установки на плиту нужна операция: {text}")
    if bolt.place == "offcut_disc":
        if kinds.get(bolt.feature or "") != "hole":
            return [*found, f"{name}: feature должен быть большим отверстием детали"]
        cut = [op for op in stand if bolt.feature in op.features]
        if not any(op.kind == "pocket_milling" and op.stage == "rough" for op in cut):
            found.append(
                f"{name}: диск держат, пока его вырезают: черновая выборка «{bolt.feature}» "
                "должна идти, пока болты стоят"
            )
        if any(op.kind == "boring" and bolt.feature in op.features for op in setup.operations):
            found.append(
                f"{name}: под диском в плите остаётся опора, расточная головка в неё упрётся. "
                "Чистовую сделай фрезой по кругу после снятия диска или в другой установке"
            )
    return found


def _operation(op: PlannedOperation) -> list[str]:
    found = []
    for text in (op.name, op.stop_after or "OK"):
        if not text.isascii() or not text.strip() or any(c in text for c in "()%\n"):
            found.append(f"«{text}»: для G-кода нужно английское название без скобок")
    if op.tool.kind not in _TOOLS[op.kind]:
        found.append(f"{op.name}: инструмент {op.tool.kind} не подходит для {op.kind}")
    if op.kind == "contour_milling" and op.stage == "single":
        found.append(f"{op.name}: контур делится на черновую и чистовую операции")
    if op.tool.diameter_mm <= 0 or op.tool.min_cutting_length_mm <= 0:
        found.append(f"{op.name}: диаметр и длина режущей части должны быть больше нуля")
    return found


def _feature(feature: Feature, operations: list[PlannedOperation]) -> list[str]:
    found: list[str] = []
    for i, op in enumerate(operations):
        opened = any(before.kind in _OPENING for before in operations[:i])
        if op.kind in ("reaming", "boring", "tapping") and not opened:
            found.append(f"{op.name}: до неё «{feature.name}» не просверлено и не выфрезеровано")
    if feature.kind == "threaded_hole":
        found += _thread(feature, operations)
    if feature.kind == "hole" and operations and _is_precise(feature):
        kinds = {op.kind for op in operations if op.stage != "rough"}
        if not kinds & _PRECISE:
            found.append(f"«{feature.name}»: точное отверстие, но нет развёртки или расточки")
    return found


def _is_precise(feature: Feature) -> bool:
    widths = [
        (d.upper or 0) - (d.lower or 0)
        for d in feature.dimensions
        if d.kind == "diameter" and (d.upper is not None or d.lower is not None)
    ]
    return any(w <= 0.05 for w in widths)


def _thread(feature: Feature, operations: Iterable[PlannedOperation]) -> list[str]:
    sizes = {d.nominal for d in feature.dimensions if d.kind == "thread"}
    if len(sizes) != 1:
        return [f"«{feature.name}»: не понятен размер резьбы"]
    size = sizes.pop()
    taps = [op.tool for op in operations if op.kind == "tapping"]
    if not taps:
        return [f"«{feature.name}»: нет операции нарезания резьбы"]
    found = []
    pitch = taps[0].thread_pitch_mm
    coarse = COARSE_PITCH.get(int(size)) if size == int(size) else None
    written = " ".join(d.written for d in feature.dimensions if d.kind == "thread").lower()
    if pitch is None:
        return [f"«{feature.name}»: у метчика не указан шаг"]
    if not any(c in written for c in "x×х") and coarse is not None and pitch != coarse:
        found.append(f"«{feature.name}»: шаг не указан, значит крупный {coarse:g}, а не {pitch:g}")
    if taps[0].diameter_mm != size:
        found.append(f"«{feature.name}»: метчик D{taps[0].diameter_mm:g} вместо M{size:g}")
    drills = [op.tool.diameter_mm for op in operations if op.kind == "drilling"]
    if not any(abs(d - (size - pitch)) <= 0.3 for d in drills):
        found.append(f"«{feature.name}»: нужно сверло около {size - pitch:g} мм под резьбу")
    return found
