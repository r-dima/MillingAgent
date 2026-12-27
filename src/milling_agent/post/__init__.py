"""Постпроцессоры: нейтральная программа -> G-код.

Какой взять, указано в файле станка, поле `post`: это имя модуля в этой папке. В модуле есть
функция `create(machine)`.
"""

from importlib import import_module
from typing import Protocol, cast

from milling_agent.core.machine import Machine
from milling_agent.core.program import SetupProgram


class PostError(ValueError):
    """Программу нельзя безопасно вывести в G-код."""


class Post(Protocol):
    def generate(self, program: SetupProgram) -> str: ...


def post_for(machine: Machine) -> Post:
    name = f"{__name__}.{machine.post}"
    try:
        module = import_module(name)
    except ModuleNotFoundError as error:
        if error.name != name:
            raise
        raise PostError(f"нет постпроцессора «{machine.post}»") from None
    return cast(Post, module.create(machine))
