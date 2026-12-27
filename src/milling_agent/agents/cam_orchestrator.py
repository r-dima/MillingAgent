"""CAM Orchestrator: одна команда от чертежа до принятого G-кода.

python -m milling_agent.agents.cam_orchestrator data/drawings/part.png

Запускает агентов по очереди. Independent QA вернул работу - передаёт причины тому, кого он назвал,
и повторяет всё, что от этого зависит. Повторный запуск продолжает с места остановки.
"""

import argparse
import hashlib
import io
import json
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path

from milling_agent.agents import (
    answers,
    drawing_analyst,
    independent_qa,
    process_planner,
    returned,
    tool_finder,
    toolpath_planner,
)
from milling_agent.core.inspection import QaVerdict
from milling_agent.core.model3d import find_model

OUT = Path("out/orchestrator")
MAX_RETURNS = 3


@dataclass(frozen=True)
class Stage:
    key: str
    """То же имя, которым Independent QA называет, кому вернуть работу."""
    name: str
    run: Callable[[Sequence[str]], int]
    inputs: tuple[Path, ...]
    """Изменился любой - этап повторяется."""
    output: Path
    tables: tuple[Path, ...] = ()
    """Входы, которые этап дополняет сам."""


@dataclass
class Stop(Exception):
    """Дальше нужен человек."""

    reason: str
    details: list[str]


def stages_of(drawing: Path) -> list[Stage]:
    stem = drawing.stem
    model = find_model(drawing)
    report = drawing_analyst.OUT / stem / "report.json"
    plan = process_planner.OUT / stem / "plan.json"
    chosen = tool_finder.OUT / stem / "chosen.json"
    programs = toolpath_planner.result_folder(drawing)
    rules, machine = process_planner.SHOP_RULES, process_planner.MACHINE
    csv = tuple(tool_finder.TABLES / f"{n}.csv" for n in ("tools", "rates", "sources"))
    return [
        Stage(
            "drawing_analyst", "Drawing Analyst", drawing_analyst.main,
            (drawing, *([model] if model else [])), report,
        ),
        Stage(
            "process_planner", process_planner.NAME, process_planner.main,
            (report, rules, machine), plan,
        ),
        Stage(
            "tool_finder", tool_finder.NAME, tool_finder.main,
            (plan, machine, tool_finder.CATALOGS), chosen, csv,
        ),
        Stage(
            "toolpath_planner", toolpath_planner.NAME, toolpath_planner.main,
            (report, plan, chosen, machine), programs / "SETUP_SHEET.txt",
        ),
        Stage(
            "independent_qa", independent_qa.NAME, independent_qa.main,
            (drawing, report, plan, chosen, rules, *sorted(programs.glob("*"))),
            independent_qa.result_path(drawing),
        ),
    ]  # fmt: skip


def _digest(paths: Sequence[Path], extra: str = "") -> str:
    total = hashlib.sha256(extra.encode())
    for path in paths:
        total.update(path.name.encode())
        total.update(path.read_bytes() if path.is_file() else b"-")
    return total.hexdigest()


class Orchestrator:
    def __init__(self, drawing: Path, *, fresh: bool = False) -> None:
        self.drawing = drawing
        self.stem = drawing.stem
        self.folder = OUT / self.stem
        self.folder.mkdir(parents=True, exist_ok=True)
        self.answers = answers.answers_path(drawing)
        self.journal: list[str] = []
        self.returns = 0
        self.state_file = self.folder / "state.json"
        if fresh:
            self.state_file.unlink(missing_ok=True)
            for stage in stages_of(drawing):
                returned.done(self.stem, stage.key)
        self.state: dict[str, list[str]] = (
            json.loads(self.state_file.read_text(encoding="utf-8"))
            if self.state_file.is_file()
            else {}
        )

    # --- что нужно повторить ------------------------------------------------------

    def _before(self, stage: Stage) -> str:
        """Входы этапа и ответы на вопросы: этого агента и тех, кто работал до него."""
        if stage.key == "drawing_analyst":  # его ответы берёт из файла следующий агент
            return _digest(stage.inputs)
        names = [s.name for s in stages_of(self.drawing)]
        asked = names[: names.index(stage.name) + 1]
        known = [i for i in answers.load(self.answers) if i.answer and i.agent in asked]
        text = "\n".join(f"{i.question}={i.answer}" for i in known)
        return _digest(stage.inputs, text)

    def _is_done(self, stage: Stage) -> bool:
        return (
            not returned.pending(self.stem, stage.key)
            and stage.output.is_file()
            and self.state.get(stage.key) == [self._before(stage), _digest(stage.tables)]
        )

    def _save(self, stage: Stage, before: str) -> None:
        self.state[stage.key] = [before, _digest(stage.tables)]
        self.state_file.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    # --- работа ---------------------------------------------------------------------

    def _say(self, text: str) -> None:
        self.journal.append(text)
        print(text, flush=True)

    def work(self) -> None:
        """До принятия детали или до Stop."""
        while True:
            for number in range(5):
                stage = stages_of(self.drawing)[number]  # заново: набор программ мог измениться
                title = f"[{number + 1}/5] {stage.name}"
                if self._is_done(stage):
                    self._say(f"{title}: готово раньше, ничего не изменилось")
                    self._check(stage)
                    continue
                if not self._run(stage, title):
                    break  # работа возвращена, начинаем с того, кому вернули
            else:
                return

    def _run(self, stage: Stage, title: str) -> bool:
        print(f"{title}: работает, это займёт несколько минут", flush=True)
        if stage.key != "independent_qa":
            # Старое «принято» к новой работе не относится.
            independent_qa.result_path(self.drawing).unlink(missing_ok=True)
        self.state.pop(stage.key, None)
        before, start = self._before(stage), time.monotonic()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = stage.run([str(self.drawing)])
        spent = max(1, round((time.monotonic() - start) / 60))
        with (self.folder / "log.txt").open("a", encoding="utf-8") as log:
            log.write(f"=== {title}, {spent} мин, код {code}\n{out.getvalue()}{err.getvalue()}\n")
        if stage.key == "independent_qa" and code == 1:
            self._say(f"{title}: не принято, {spent} мин")
            self._send_back(*self._verdict())
            return False
        if code:
            self._say(f"{title}: не получилось")
            self._failed(stage, err.getvalue().strip() or out.getvalue().strip()[-1500:])
            return False
        returned.done(self.stem, stage.key)
        self._save(stage, before)
        self._say(f"{title}: готово, {spent} мин")
        self._check(stage)
        return True

    def _check(self, stage: Stage) -> None:
        """Без чего дальше идти нельзя."""
        waiting = [
            i.question for i in answers.load(self.answers)
            if i.agent == stage.name and not i.answer
        ]  # fmt: skip
        if stage.key == "drawing_analyst" and waiting:
            raise Stop("Чертёж прочитан не полностью, нужны ваши ответы", waiting)
        if stage.key == "tool_finder":
            selection = tool_finder.OUT / self.stem / "selection.json"
            choices = json.loads(selection.read_text(encoding="utf-8"))["choices"]
            if missing := [c["reason"] for c in choices if c["tool_id"] is None]:
                raise Stop("Нет подходящего инструмента, нужен ваш ответ", waiting or missing)

    def _failed(self, stage: Stage, text: str) -> None:
        errors = toolpath_planner.OUT / self.stem / "errors.json"
        if stage.key == "toolpath_planner" and errors.is_file():
            found = json.loads(errors.read_text(encoding="utf-8"))
            reasons = [f"по плану не удалось построить обработку: {e}" for e in found]
            self._send_back({"process_planner": reasons}, found)
            return
        # Лимит подписки, нет связи, сбой: сделанное сохранено, продолжать можно той же командой.
        raise Stop(f"{stage.name} не закончил работу", [text])

    def _verdict(self) -> tuple[dict[str, list[str]], list[str]]:
        """Кому что вернуть и что остаётся человеку."""
        folder = independent_qa.OUT / self.stem
        verdict = QaVerdict.model_validate_json((folder / "verdict.json").read_text("utf-8"))
        stops = json.loads((folder / "stops.json").read_text(encoding="utf-8"))
        back: dict[str, list[str]] = {}
        human = list(stops)
        for f in verdict.findings:
            if f.severity != "reject":
                continue
            text = f"{f.subject}. {f.evidence}"
            if f.return_to in ("human", "nobody"):
                human.append(text)
            else:
                back.setdefault(f.return_to, []).append(text)
        return back, human or [verdict.summary]

    def _send_back(self, back: dict[str, list[str]], human: list[str]) -> None:
        if not back:
            raise Stop("Контроль не принял деталь, решить можете только вы", human)
        if self.returns == MAX_RETURNS:
            reasons = [r for found in back.values() for r in found]
            raise Stop(f"Возвратов уже {MAX_RETURNS}, дальше решаете вы", reasons)
        self.returns += 1
        names = {s.key: s.name for s in stages_of(self.drawing)}
        for agent, reasons in back.items():
            returned.send(self.stem, agent, reasons)
            self._say(f"Возврат {self.returns} из {MAX_RETURNS}: {names[agent]}")
            for reason in reasons:
                self._say(f"  - {reason}")

    # --- итог -----------------------------------------------------------------------

    def finish(self, stop: Stop | None) -> int:
        programs = toolpath_planner.result_folder(self.drawing)
        waiting = [i for i in answers.load(self.answers) if not i.answer]
        lines = [
            "ИТОГ: ДЕТАЛЬ ПРИНЯТА" if stop is None else "ИТОГ: НЕ ГОТОВО",
            "ДЕМО. На реальном станке не запускать.",
            "",
        ]
        if stop is None:
            lines += [f"Программы и документ обработки: {programs}"]
            lines += [f"Заключение контроля: {independent_qa.result_path(self.drawing)}"]
            if waiting:
                lines += ["", "Без ответа остались вопросы, агенты взяли запасной вариант:"]
                lines += [f"  - [{i.agent}] {i.question}" for i in waiting]
                lines += [f"Ответите в {self.answers.name} - та же команда переделает затронутое."]
        else:
            lines += [f"{stop.reason}:", *(f"  - {d}" for d in stop.details), ""]
            if waiting:
                lines += [f"Ответы впишите в {self.answers}."]
            lines += ["Запустите ту же команду ещё раз: она продолжит с этого места."]
            lines += [f"Подробности: {self.folder / 'log.txt'}"]
            if programs.is_dir():
                lines += [f"Программы в {programs.name} не приняты, пользоваться ими нельзя."]
        text = "\n".join(lines) + "\n"
        report = f"{text}\nХОД РАБОТЫ\n" + "\n".join(self.journal) + "\n"
        target = result_path(self.drawing)
        target.write_text(report, encoding="utf-8")
        print(f"\n{text}\nЗаписано в {target}")
        return 0 if stop is None else 1


def result_path(drawing: Path) -> Path:
    return drawing.with_name(f"{drawing.stem}_result.txt")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="От чертежа до принятого G-кода одной командой")
    parser.add_argument("drawing", type=Path, help="PNG, JPG, WEBP или PDF")
    parser.add_argument("--fresh", action="store_true", help="забыть сделанное и начать с чертежа")
    args = parser.parse_args(argv)
    if not args.drawing.is_file():
        print(f"Нет файла {args.drawing}", file=sys.stderr)
        return 2
    orchestrator = Orchestrator(args.drawing, fresh=args.fresh)
    try:
        orchestrator.work()
    except Stop as stop:
        return orchestrator.finish(stop)
    except KeyboardInterrupt:
        print("\nОстановлено. Та же команда продолжит с незаконченного этапа.", file=sys.stderr)
        return 130
    return orchestrator.finish(None)


if __name__ == "__main__":
    raise SystemExit(main())
