"""Документ обработки в .txt: сколько установок, как крепим, что делаем."""

from milling_agent.core.process import ProcessPlan, Setup
from milling_agent.core.program import SetupProgram
from milling_agent.core.stock import Stock

_HOLDING = {"vise": "в тисках", "fixture_plate": "на плите"}

_OFFSETS = (
    "H, длина: у каждого инструмента, номер H равен номеру T",
    "D, износ по радиусу: на чистовых проходах G41, номер D равен номеру T. Траектория построена",
    "по центру фрезы номинального диаметра, поэтому без поправки D = 0",
)


def _stock(stock: Stock) -> str:
    s = stock.size
    return f"{s.x:g} x {s.y:g} x {s.z:g} мм, {stock.mass_kg:.1f} кг"


def _program(program: SetupProgram, before: tuple[str, ...]) -> list[str]:
    lines = [f"Перед пуском: {item}" for item in before]
    lines += [f"Программа: O{program.number}, ноль G{program.work_offset}", ""]
    for n, op in enumerate(program.operations, 1):
        lines.append(f"  {n:>2}. {op.name}: T{op.tool_number} {op.tool_name}, S{op.rpm}")
        if op.stop_after is not None:
            lines.append(f"      >>> M00, СТОП: {op.stop_after}")
    return lines


def _setup(setup: Setup) -> list[str]:
    head = f"УСТАНОВКА {setup.number}: {setup.title}"
    lines = [head, "-" * len(head), f"Крепление: {_HOLDING[setup.holding]}"]
    lines += [f"Положение: {setup.description}", f"Ноль: {setup.zero}"]
    if setup.number > 1:
        lines.append("Перед установкой: снять заусенцы на базовой плоскости и в базовых отверстиях")
    if not any(op.stop_after for op in setup.program.operations):
        lines.append("Остановки M00: не нужны, крепление по ходу программы не меняется")
    lines += _program(setup.program, setup.before)
    return lines


def setup_sheet(plan: ProcessPlan) -> str:
    title = f"ДОКУМЕНТ ОБРАБОТКИ: {plan.part}"
    lines = [title, "=" * len(title), "ДЕМО. На реальном станке не запускать.", ""]
    lines += [f"Материал: {plan.material}", f"Заготовка: {_stock(plan.stock)}"]
    lines.append(f"Установок: {len(plan.setups)}")
    lines += [f"  {s.number}. {s.title}: {_HOLDING[s.holding]}" for s in plan.setups]
    if plan.tools:
        lines += ["", "ИНСТРУМЕНТ", *(f"  {item}" for item in plan.tools)]
    lines += ["", "КОРРЕКЦИИ, значения вносит оператор"]
    lines += [f"  {item}" for item in _OFFSETS]
    for setup in plan.setups:
        if setup.plate is not None:
            head = f"ПОДГОТОВКА ПЛИТЫ для установки {setup.number}"
            lines += ["", head, "-" * len(head), f"Материал: {setup.plate.material}"]
            lines += [f"Заготовка: {_stock(setup.plate.stock)}"]
            lines += [f"Крепление: {setup.plate.holding}", f"Ноль: {setup.plate.zero}"]
            lines += _program(setup.plate.program, setup.plate.before)
            if setup.plate.parts:
                lines += ["", "  Поставить на плиту:", *(f"  - {p}" for p in setup.plate.parts)]
        lines += ["", *_setup(setup)]
    if plan.manual_work:
        lines += ["", "ПОСЛЕ СТАНКА, ВРУЧНУЮ", *(f"  - {item}" for item in plan.manual_work)]
    return "\n".join(lines) + "\n"
