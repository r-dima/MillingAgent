from milling_agent.agents import instructions


def test_every_agent_starts_with_common_rules() -> None:
    text = instructions("Ты Чертёжник.")
    assert text.startswith("# Общие правила")
    assert "Ничего не додумывай" in text
    assert text.index("Ничего не додумывай") < text.index("Ты Чертёжник.")
