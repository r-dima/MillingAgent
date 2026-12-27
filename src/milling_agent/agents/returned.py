"""Возврат работы: что контроль велел исправить. Пишет CAM Orchestrator, читает сам агент."""

import json
from pathlib import Path

RETURNS = Path("out/returns")


def _path(stem: str, agent: str) -> Path:
    return RETURNS / stem / f"{agent}.json"


def send(stem: str, agent: str, reasons: list[str]) -> None:
    path = _path(stem, agent)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reasons, ensure_ascii=False, indent=2), encoding="utf-8")


def pending(stem: str, agent: str) -> bool:
    return _path(stem, agent).is_file()


def done(stem: str, agent: str) -> None:
    _path(stem, agent).unlink(missing_ok=True)


def note(stem: str, agent: str, previous: Path | None) -> str:
    """Приписка к заданию агента. Возврата не было - пустая строка."""
    if not pending(stem, agent):
        return ""
    reasons = json.loads(_path(stem, agent).read_text(encoding="utf-8"))
    text = "\nТвою прошлую работу вернули. Причины:\n- " + "\n- ".join(reasons)
    if previous is not None and previous.is_file():
        text += f"\nПрошлая работа в {previous.name}. Исправь причины, остальное не меняй."
    return text + "\nНе согласен с причиной - оставь как было и задай вопрос человеку."
