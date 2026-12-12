import json
from pathlib import Path

SLOT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "llm_slots.json"


def test_primary_openai_slot_pins_gpt_5_5() -> None:
    primary_slot = json.loads(SLOT_CONFIG_PATH.read_text(encoding="utf-8"))["slots"][0]

    assert primary_slot["provider"] == "openai"
    assert primary_slot["model"] == "gpt-5.5"


def test_slot_config_has_no_unmarked_gpt_5_4_references() -> None:
    config_lines = SLOT_CONFIG_PATH.read_text(encoding="utf-8").splitlines()
    unmarked_references = [
        f"{line_number}:{line}"
        for line_number, line in enumerate(config_lines, start=1)
        if "gpt-5.4" in line and "model-pin: not-a-pin" not in line
    ]

    assert not unmarked_references, "\n".join(unmarked_references)
