import json
from pathlib import Path


def test_primary_openai_slot_pins_gpt_5_5() -> None:
    config_path = Path(__file__).resolve().parents[1] / "config" / "llm_slots.json"
    primary_slot = json.loads(config_path.read_text(encoding="utf-8"))["slots"][0]

    assert primary_slot["provider"] == "openai"
    assert primary_slot["model"] == "gpt-5.5"
