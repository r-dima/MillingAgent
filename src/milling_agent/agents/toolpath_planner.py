"""Toolpath Planner: план и инструмент -> траектории, G-код и документ обработки.

python -m milling_agent.agents.toolpath_planner data/drawings/part.png
"""

import argparse
import json
import math
import re
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from milling_agent.agents import answers, returned
from milling_agent.agents.claude import AgentError, run_agent
from milling_agent.cam.bolts import counterbore_depth
from milling_agent.cam.build import FIXTURE_PROGRAM, Builder, jobs_of
from milling_agent.cam.shapes import check_shapes, points, polygon
from milling_agent.core.drawing import DrawingReport
from milling_agent.core.machine import Machine, load_machine, machine_file
from milling_agent.core.plan import BoltGroup, PlanDraft, PlannedSetup
from milling_agent.core.plan_check import DENSITY, part_size, stock_of
from milling_agent.core.process import FixturePlate, ProcessPlan, Setup
from milling_agent.core.program import Drill, SetupProgram
from milling_agent.core.stock import Allowance, Size, calculate_stock
from milling_agent.core.strategy import ToolpathDraft
from milling_agent.core.tool_choice import needs_of, steps_of
from milling_agent.core.tools import Tool
from milling_agent.post import PostError, post_for
from milling_agent.report.setup_sheet import setup_sheet
from milling_agent.sim.gcode import GCodeError
from milling_agent.sim.verify import Verdict, verify

NAME = "Toolpath Planner"
DRAWINGS = Path("out/drawing")
PLANS = Path("out/process")
TOOLS = Path("out/tools")
OUT = Path("out/toolpath")
MACHINE = machine_file()
ROLE = Path(__file__).with_suffix(".md")
ATTEMPTS = 4


@dataclass
class Task:
    report: DrawingReport
    plan: PlanDraft
    tools: dict[str, Tool]
    machine: Machine


@dataclass
class Built:
    programs: dict[int, SetupProgram]
    codes: dict[int, str]
    verdict: Verdict
    builder: Builder


def result_folder(drawing: Path) -> Path:
    return drawing.with_name(f"{drawing.stem}_nc")


def load_task(stem: str) -> Task:
    """Всё, что сделали предыдущие агенты. Инструмент - по номеру операции."""
    files = {
        "drawing_analyst": DRAWINGS / stem / "report.json",
        "process_planner": PLANS / stem / "plan.json",
        "tool_finder": TOOLS / stem / "chosen.json",
    }
    for agent, path in files.items():
        if not path.is_file():
            raise ValueError(f"Сначала запустите {agent}: нет {path}")
    report, plan, chosen = (p.read_text(encoding="utf-8") for p in files.values())
    try:
        draft = PlanDraft.model_validate_json(plan)
        by_need = {int(k): Tool.model_validate(v) for k, v in json.loads(chosen).items()}
        task = Task(DrawingReport.model_validate_json(report), draft, {}, load_machine(MACHINE))
    except ValidationError:
        raise ValueError("Файлы старого формата, запустите агентов заново") from None
    for need in needs_of(draft):
        for step in need.steps:
            if need.number not in by_need or by_need[need.number].type != need.tool.kind:
                name = step.operation.name
                raise ValueError(f"Нет инструмента для {name}: запустите tool_finder ещё раз")
            task.tools[step.key] = by_need[need.number]
    return task


def steps_json(task: Task) -> str:
    rows = []
    for step in steps_of(task.plan):
        tool, op = task.tools[step.key], step.operation
        rows.append(
            {
                "step": step.key,
                "on": "fixture_plate" if step.preparation else "part",
                "name": op.name,
                "kind": op.kind,
                "stage": op.stage,
                "features": op.features,
                "tool": tool.name,
                "diameter_mm": tool.diameter,
                "max_ap_mm": tool.max_ap,
                "tip_mm": round(tool.tip_length, 2),
                "length_mm": tool.cutting_length,
            }
        )
    return json.dumps(rows, ensure_ascii=False, indent=1)


def try_build(draft: ToolpathDraft, task: Task) -> tuple[Built | None, list[str]]:
    size = part_size(task.report)
    errors = check_shapes(draft.geometry, task.report, size)
    if errors:
        return None, errors
    try:
        stock = stock_of(task.plan, task.report)
        builder = Builder(task.plan, draft, task.tools, task.machine, size, stock)
        programs = builder.programs()
        codes = {n: post_for(task.machine).generate(p) for n, p in programs.items()}
        verdict = verify(codes, builder, task.report)
    except (ValueError, PostError, GCodeError) as error:
        return None, [str(error)]
    return Built(programs, codes, verdict, builder), verdict.problems


def make_toolpaths(
    folder: Path, task: Task, note: str = ""
) -> tuple[ToolpathDraft, Built | None, list[str]]:
    previous = folder / "previous_draft.json"
    if not note:
        previous.unlink(missing_ok=True)
    text = "Подготовь задание для траекторий." + note
    for attempt in range(1, ATTEMPTS + 1):
        files = "\n".join(str(f.resolve()) for f in sorted(folder.iterdir()))
        draft = run_agent(ROLE, f"{text}\nФайлы:\n{files}", folder, ToolpathDraft)
        print("Код строит траектории и проверяет их симуляцией.", flush=True)
        built, errors = try_build(draft, task)
        if not errors or attempt == ATTEMPTS:
            break
        print(f"Проверка нашла ошибок: {len(errors)}. Агент исправляет.", flush=True)
        previous.write_text(draft.model_dump_json(indent=2), encoding="utf-8")
        text = "Исправь previous_draft.json. Ошибки:\n- " + "\n- ".join(errors)
    return draft, built, errors


CLEARANCE = 2.0  # запас под инструментом, мм


def _number(value: float) -> str:
    return f"{round(value, 3):g}".replace(".", ",")


def _describe(tool: Tool) -> tuple[str, str]:
    """Обозначение по каталогу и пластина. У одного корпуса пластины бывают разные."""
    insert = re.search(r"[Пп]ластина ([^.,;]+)", tool.note)
    maker = f"{tool.manufacturer} {tool.order_code}".strip() or "обозначение не найдено"
    return maker, insert[1].strip() if insert else ""


def tool_list(task: Task) -> tuple[str, ...]:
    makers: dict[int, str] = {}
    inserts: dict[int, list[str]] = {}
    for step in steps_of(task.plan):
        t = task.tools[step.key]
        maker, insert = _describe(t)
        text = f"T{t.number} {t.name}: {maker}"
        makers.setdefault(t.number, text)
        mark = f"{insert} для {'плиты' if step.preparation else 'детали'}" if insert else ""
        if mark and mark not in inserts.setdefault(t.number, []):
            inserts[t.number].append(mark)
    return tuple(
        text + (f". Пластины: {'; '.join(inserts[n])}" if inserts.get(n) else "")
        for n, text in sorted(makers.items())
    )


def _deepest(program: SetupProgram) -> float:
    zs = [0.0]
    for op in program.operations:
        for m in op.moves:
            z = m.z_bottom if isinstance(m, Drill) else m.z
            zs += [z] if z is not None else []
    return min(zs)


def _before(program: SetupProgram, bottom: float, under: str) -> tuple[str, ...]:
    below = bottom - _deepest(program)
    if below <= 0:
        return ()
    return (
        f"инструмент выходит под {under} на {_number(below)} мм, просвет под сквозными "
        f"отверстиями не меньше {math.ceil(below + CLEARANCE)} мм, опор под ними нет",
    )


def _bolt_text(builder: Builder, bolt: BoltGroup, setup: PlannedSetup, relief: float) -> str:
    where = "; ".join(
        f"X{round(x, 3) + 0.0:g} Y{round(y, 3) + 0.0:g}" for x, y in builder.spots[bolt.name]
    )
    size, thread = builder.size.z, bolt.thread_mm
    if bolt.place == "part_holes":
        place, under = f"через «{bolt.feature}», с шайбой", size + relief
    else:
        place, under = "головка утоплена", size - counterbore_depth(thread)
    ops = setup.operations
    first = "сразу" if bolt.first_operation == 1 else f"на M00 перед {bolt.first_operation}"
    last = (
        "до конца" if bolt.last_operation == len(ops)
        else f"снять на M00 после операции {bolt.last_operation}"
    )  # fmt: skip
    return (
        f"{bolt.name}: {len(builder.spots[bolt.name])} x M{thread:g}, {place}, {where}. "
        f"Поставить {first}, {last}. Резьба в плите {1.5 * thread:g} мм, длина под головкой не "
        f"больше {under + 1.5 * thread:g} мм"
    )


def plate_parts(builder: Builder, built: Built, setup: PlannedSetup) -> tuple[str, ...]:
    """Пальцы, болты и прихваты с размерами, посчитанными по плите."""
    fixture = next(f for f in builder.draft.fixtures if f.setup == setup.number)
    limit = built.verdict.clamps[setup.number]
    parts = [
        _bolt_text(builder, b, setup, builder.relief_under(setup.number, b.name))
        for b in setup.bolts
    ]
    for pin in fixture.standing:
        shape = builder.shapes[pin.feature]
        where = "; ".join(
            f"X{round(x, 3) + 0.0:g} Y{round(y, 3) + 0.0:g}" for x, y in points(shape.positions)
        )
        parts.append(
            f"пальцы D{pin.diameter_mm:g} под отверстия D{shape.diameter_mm:g}, {where}: "
            f"высота над опорой не больше {pin.height_mm:g} мм"
        )
    if 0 < fixture.clamps_from_x_mm < fixture.plate_x_mm / 2:  # за краем плиты их не поставить
        parts.append(
            f"прихваты дальше X{fixture.clamps_from_x_mm:g} от центра, "
            f"не выше {limit} мм над опорой"
        )
    return tuple(parts)


def sheet(task: Task, draft: ToolpathDraft, built: Built) -> str:
    """Документ обработки: установки, крепление, программы."""
    fixtures, programs = {f.setup: f for f in draft.fixtures}, built.programs
    thickness = part_size(task.report).z
    jobs = jobs_of(task.plan, draft, thickness)
    setups = []
    for s in task.plan.setups:
        plate = None
        if s.preparation:
            f = fixtures[s.number]
            plate = FixturePlate(
                stock=calculate_stock(
                    Size(x=f.plate_x_mm, y=f.plate_y_mm, z=f.plate_z_mm - f.face_off_mm),
                    Allowance(side=0, top=f.face_off_mm, bottom=0),
                    density_g_cm3=DENSITY[s.preparation.material_group[0]],
                ),
                material=s.preparation.material,
                holding=s.preparation.holding,
                zero=(
                    f"X0 Y0 центр плиты, он же X0 Y0 установки {s.number}. Z0 опорная плоскость, "
                    f"на {f.face_off_mm:g} мм ниже верха заготовки плиты. Ноль установки "
                    f"{s.number}: X и Y те же, Z выше на {thickness:g} мм"
                ),
                before=_before(
                    programs[FIXTURE_PROGRAM + s.number],
                    f.face_off_mm - f.plate_z_mm,
                    "плиту",
                ),
                parts=plate_parts(built.builder, built, s),
                program=programs[FIXTURE_PROGRAM + s.number],
            )
        setups.append(
            Setup(
                number=s.number,
                title=s.title,
                holding=s.holding,
                description=f"{s.up_side}\nБаза: {s.locating}\nЗажим: {s.clamping}",
                zero=s.zero,
                before=_before(
                    programs[1000 + s.number],
                    # На плите выход инструмента уже проверен симуляцией понижения.
                    jobs[s.number].bottom if plate is None else -math.inf,
                    "деталь",
                ),
                program=programs[1000 + s.number],
                plate=plate,
            )
        )
    title = task.report.title.written if task.report.title else "деталь"
    return setup_sheet(
        ProcessPlan(
            part=title,
            material=task.plan.stock.material,
            stock=stock_of(task.plan, task.report),
            setups=tuple(setups),
            tools=tool_list(task),
            manual_work=tuple(task.plan.manual_work),
        )
    )


def coordinates(draft: ToolpathDraft, report: DrawingReport) -> str:
    """Координаты для сверки с чертежом глазами: зеркальную ошибку размеры не покажут."""
    lines = ["", "КООРДИНАТЫ НА ВИДЕ СВЕРХУ, ноль в центре детали"]
    threads = {f.name for f in report.features if f.kind == "threaded_hole"}
    for shape in draft.geometry:
        if shape.shape == "hole":
            where = "; ".join(
                f"X{round(x, 3) + 0.0:.3f} Y{round(y, 3) + 0.0:.3f}"
                for x, y in points(shape.positions)
            )
            letter = "M" if shape.name in threads else "D"
            lines.append(f"  {letter}{shape.diameter_mm:g}: {where}")
        elif shape.shape == "contour":
            corners = "; ".join(
                f"X{round(x, 3) + 0.0:.3f} Y{round(y, 3) + 0.0:.3f}" for x, y in polygon(shape)
            )
            lines.append(f"  Контур: {corners}")
    return "\n".join(lines) + "\n"


def prepare_folder(folder: Path, drawing: Path, task: Task) -> None:
    if folder.exists():
        shutil.rmtree(folder)  # прошлая попытка не должна попасть к агенту
    folder.mkdir(parents=True)
    shutil.copyfile(DRAWINGS / drawing.stem / "report.json", folder / "drawing.json")
    shutil.copyfile(PLANS / drawing.stem / "plan.json", folder / "plan.json")
    for picture in (DRAWINGS / drawing.stem).glob("sheet.*"):
        shutil.copyfile(picture, folder / picture.name)
    (folder / "steps.json").write_text(steps_json(task), encoding="utf-8")
    qa = answers.answers_path(drawing)
    text = qa.read_text(encoding="utf-8") if qa.is_file() else "Вопросов не было.\n"
    (folder / "answers.txt").write_text(text, encoding="utf-8")
    print(
        f"Операций: {len(task.tools)}. Агент готовит траектории, это займёт несколько минут. "
        "Делать ничего не нужно.",
        flush=True,
    )


def rebuild(folder: Path, task: Task) -> tuple[ToolpathDraft, Built | None, list[str]]:
    """Тот же замысел агента, заново собранные программы и документ."""
    source = folder / "draft.json"
    if not source.is_file():
        raise ValueError(f"Нечего собирать, нет {source}: запустите без --rebuild")
    try:
        draft = ToolpathDraft.model_validate_json(source.read_text(encoding="utf-8"))
    except ValidationError:
        raise ValueError("Задание старого формата, запустите без --rebuild") from None
    print("Собираю файлы заново из готового задания, без агента.", flush=True)
    return draft, *try_build(draft, task)


def file_name(number: int, program: SetupProgram) -> str:
    return f"O{number}_{program.name.replace(' ', '_')}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Строит траектории и G-код")
    parser.add_argument("drawing", type=Path, help="тот же файл, что для drawing_analyst")
    parser.add_argument(
        "--rebuild", action="store_true", help="без агента: собрать файлы заново из draft.json"
    )
    args = parser.parse_args(argv)
    drawing: Path = args.drawing
    folder, qa = OUT / drawing.stem, answers.answers_path(drawing)
    try:
        (folder / "errors.json").unlink(missing_ok=True)
        task = load_task(drawing.stem)
        if args.rebuild:
            draft, built, errors = rebuild(folder, task)
        else:
            saved = [folder / "draft.json", folder / "previous_draft.json"]
            before = next((f.read_text(encoding="utf-8") for f in saved if f.is_file()), "")
            prepare_folder(folder, drawing, task)
            previous = folder / "previous_draft.json"
            if before:
                previous.write_text(before, encoding="utf-8")
            note = returned.note(drawing.stem, "toolpath_planner", previous)
            draft, built, errors = make_toolpaths(folder, task, note)
        if not args.rebuild:
            answers.add(qa, NAME, draft.questions)
        waiting = [i for i in answers.load(qa) if not i.answer]
    except (AgentError, ValueError) as error:
        print(f"Не получилось. {error}", file=sys.stderr)
        return 1
    (folder / "draft.json").write_text(draft.model_dump_json(indent=2), encoding="utf-8")
    (folder / "errors.json").write_text(json.dumps(errors, ensure_ascii=False), encoding="utf-8")
    if errors or built is None:
        print("G-код не записан, проверка не пройдена:\n- " + "\n- ".join(errors), file=sys.stderr)
        return 1

    target = result_folder(drawing)
    target.mkdir(exist_ok=True)
    for old in target.glob("O[0-9]*_*"):  # номера программ могли измениться
        if old.suffix in (".nc", ".txt"):
            old.unlink()
    for number, code in built.codes.items():
        name = file_name(number, built.programs[number])
        for suffix in (".nc", ".txt"):
            (target / f"{name}{suffix}").write_text(code, encoding="ascii")
    text = sheet(task, draft, built) + coordinates(draft, task.report)
    (target / "SETUP_SHEET.txt").write_text(text, encoding="utf-8")
    print(f"\n{text}")
    print("Проверка симуляцией пройдена: зарезов и недореза нет, плита, пальцы и болты не задеты.")
    print(f"Масса детали по G-коду {built.verdict.mass_kg:.2f} кг")
    for number, minutes in built.verdict.minutes.items():
        print(f"{file_name(number, built.programs[number])}: резание {minutes:.1f} мин")
    if waiting:
        print(f"Ждут ответа, файл {qa.name}:")
        print("\n".join(f"  - [{i.agent}] {i.question}" for i in waiting))
    print(f"Готово. Записано в {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
