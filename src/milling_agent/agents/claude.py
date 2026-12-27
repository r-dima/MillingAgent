"""Запуск агента: Claude Code без диалога, по подписке пользователя.

Агент видит только папку с входными файлами и умеет только читать, а Tool Finder ещё и
искать в интернете. Ответ возвращается по схеме, файлы пишет наш код.
"""

import json
import os
import subprocess
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from milling_agent.agents import instructions

TIMEOUT_S = 1800
T = TypeVar("T", bound=BaseModel)


class AgentError(RuntimeError):
    """Агент не дал пригодного ответа."""


def run_agent(role: Path, task: str, folder: Path, answer: type[T], *, web: bool = False) -> T:
    """web разрешает ещё и поиск в интернете."""
    command = [
        "claude", "--print", task,
        "--system-prompt", instructions(role.read_text(encoding="utf-8")),
        "--model", "opus",
        "--tools", "Read,WebSearch,WebFetch" if web else "Read",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--output-format", "json",
        "--json-schema", json.dumps(answer.model_json_schema(), ensure_ascii=False),
    ]  # fmt: skip
    if web:
        command += ["--allowedTools", "WebSearch,WebFetch"]
    # С ключом в окружении Claude Code списывал бы деньги с API, а не лимит подписки.
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    try:
        done = subprocess.run(
            command, cwd=folder, env=env, capture_output=True, text=True, timeout=TIMEOUT_S,
            stdin=subprocess.DEVNULL, check=False,
        )  # fmt: skip
    except FileNotFoundError:
        raise AgentError("Не найдена команда claude. Установите Claude Code") from None
    except subprocess.TimeoutExpired:
        raise AgentError(f"Агент не ответил за {TIMEOUT_S // 60} минут") from None
    return _parse(done, answer)


def _parse(done: subprocess.CompletedProcess[str], answer: type[T]) -> T:
    try:
        result = json.loads(done.stdout)
    except json.JSONDecodeError:
        text = (done.stderr or done.stdout).strip()
        raise AgentError(f"Claude Code не запустился: {text[:500]}") from None
    if result.get("is_error") or "structured_output" not in result:
        reason = result.get("result") or result.get("subtype")
        raise AgentError(f"Claude Code вернул ошибку: {reason}")
    try:
        return answer.model_validate(result["structured_output"])
    except ValidationError as error:
        raise AgentError(f"Ответ не соответствует схеме:\n{error}") from None
