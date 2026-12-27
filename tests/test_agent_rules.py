from milling_agent.agents import instructions


def test_every_agent_starts_with_common_rules() -> None:
    text = instructions("Ты Чертёжник.")
    assert text.startswith("# Common rules")
    assert "Invent nothing" in text
    assert text.index("Invent nothing") < text.index("Ты Чертёжник.")
