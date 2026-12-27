"""Вопросы агентов и ответы человека в одном текстовом файле рядом с чертежом.

[Drawing Analyst] Отверстие Ø8: сквозное или глухое?
Варианты: сквозное; глухое
Ответ: сквозное
"""

from dataclasses import dataclass
from pathlib import Path

from milling_agent.core.drawing import Question

HEAD = "Впишите ответ после слова «Ответ:». Где ответа нет, вопрос останется открытым.\n"


@dataclass(frozen=True)
class Item:
    agent: str
    question: str
    options: str
    answer: str

    def as_text(self) -> str:
        return (
            f"[{self.agent}] {self.question}\nВарианты: {self.options}\nОтвет: {self.answer}"
        ).rstrip()


def answers_path(drawing: Path) -> Path:
    return drawing.with_name(f"{drawing.stem}_answers.txt")


def load(path: Path) -> list[Item]:
    if not path.is_file():
        return []
    items = []
    for block in ("\n" + path.read_text(encoding="utf-8")).split("\n[")[1:]:
        agent, _, rest = block.partition("]")
        before, mark, answer = rest.partition("\nОтвет:")
        question, _, options = before.partition("\nВарианты:")
        if not mark:
            raise ValueError(
                f"{path.name}: у вопроса «{question.strip()[:60]}» нет строки «Ответ:»"
            )
        items.append(Item(agent, _flat(question), _flat(options), answer.strip()))
    return items


def _flat(text: str) -> str:
    return " ".join(text.split())


def add(path: Path, agent: str, questions: list[Question]) -> list[Item]:
    """Обновляет вопросы агента. Ответы человека никогда не удаляются."""
    kept = [i for i in load(path) if i.answer or i.agent != agent]
    known = {i.question for i in kept}
    for q in questions:
        text = _flat(f"{q.subject}. {q.question}").replace("[", "(").replace("]", ")")
        if text not in known:
            kept.append(Item(agent, text, _flat("; ".join(q.options)) or "нет", ""))
    if kept:
        body = "\n\n".join(i.as_text() for i in kept)
        path.write_text(f"{HEAD}\n{body}\n", encoding="utf-8")
    return kept
