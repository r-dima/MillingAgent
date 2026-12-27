"""Агенты. Пока здесь только общие правила, обязательные для каждого."""

from pathlib import Path


def instructions(role: str) -> str:
    """Полная инструкция агента: сначала общие правила, затем его роль."""
    rules = (Path(__file__).parent / "RULES.md").read_text(encoding="utf-8")
    return f"{rules.rstrip()}\n\n# Твоя роль\n\n{role.strip()}\n"
