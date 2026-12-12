import json
from pathlib import Path

import pytest

from tools.llm_registry import (
    DEFAULT_SELECTION_PROFILE,
    ENV_MODEL_REGISTRY_CONFIG,
    ENV_SLOT_CONFIG,
    PROVIDER_OPENAI,
    SlotDefinition,
    load_slot_config,
    select_model_for_profile,
)

SLOT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "llm_slots.json"


def test_primary_openai_slot_pins_gpt_5_5() -> None:
    primary_slot = json.loads(SLOT_CONFIG_PATH.read_text(encoding="utf-8"))["slots"][0]

    assert primary_slot["provider"] == "openai"
    assert primary_slot["model"] == "gpt-5.5"


def test_primary_openai_slot_uses_reviewed_runtime_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(ENV_SLOT_CONFIG, raising=False)
    monkeypatch.delenv(ENV_MODEL_REGISTRY_CONFIG, raising=False)

    slot_config = json.loads(SLOT_CONFIG_PATH.read_text(encoding="utf-8"))
    # Give the bundled slot a name that the registry fallback cannot produce.
    slot_config["slots"][0]["name"] = "bundled-openai"
    bundled_path = tmp_path / SLOT_CONFIG_PATH.name
    bundled_path.write_text(json.dumps(slot_config), encoding="utf-8")
    monkeypatch.setattr("tools.llm_registry.DEFAULT_SLOT_CONFIG_PATH", bundled_path)

    reviewed_model = select_model_for_profile(
        provider=PROVIDER_OPENAI, profile=DEFAULT_SELECTION_PROFILE
    )

    assert reviewed_model
    assert load_slot_config()[0] == SlotDefinition(
        "bundled-openai", PROVIDER_OPENAI, reviewed_model
    )


def test_explicit_slot_config_loads_gpt_5_5_when_registry_allows_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry_path = tmp_path / "model_registry.json"
    registry = {
        "models": [{"provider": PROVIDER_OPENAI, "model_id": "gpt-5.5", "lifecycle": "current"}],
        "selections": [],
    }
    registry_path.write_text(json.dumps(registry), encoding="utf-8")
    monkeypatch.setenv(ENV_MODEL_REGISTRY_CONFIG, str(registry_path))
    monkeypatch.setenv(ENV_SLOT_CONFIG, str(SLOT_CONFIG_PATH))

    assert load_slot_config()[:1] == [SlotDefinition("slot1", PROVIDER_OPENAI, "gpt-5.5")]


def test_slot_config_has_no_unmarked_gpt_5_4_references() -> None:
    config_lines = SLOT_CONFIG_PATH.read_text(encoding="utf-8").splitlines()
    unmarked_references = [
        f"{line_number}:{line}"
        for line_number, line in enumerate(config_lines, start=1)
        if "gpt-5.4" in line and "model-pin: not-a-pin" not in line
    ]

    assert not unmarked_references, "\n".join(unmarked_references)
