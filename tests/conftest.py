from pathlib import Path

import pytest

from milling_agent.core.machine import Machine, load_machine

ROOT = Path(__file__).parents[1]


@pytest.fixture
def machine() -> Machine:
    return load_machine(ROOT / "config/machines/demo.toml")
