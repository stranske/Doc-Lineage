#!/usr/bin/env python3
"""Identity-check and apply the resolve-pr snapshot onto GITHUB_EVENT_PATH."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def _binding_identity(pull_request: dict[str, Any] | None) -> tuple[Any, Any, Any]:
    if not pull_request:
        return (None, None, None)
    head = pull_request.get("head") or {}
    repo = head.get("repo") or {}
    return (
        pull_request.get("number"),
        head.get("sha"),
        repo.get("full_name"),
    )


def apply_resolved_pr_event(*, event_path: Path, gate_pr_json: str) -> None:
    """Refresh the webhook event file from Gate PR metadata when present."""
    raw = gate_pr_json
    if not raw or raw == "null":
        return
    event = json.loads(event_path.read_text(encoding="utf-8"))
    if not isinstance(event, dict):
        raise RuntimeError("GitHub event payload is not a JSON object")
    resolved = json.loads(raw)
    number = resolved.get("number") if isinstance(resolved, dict) else None
    if not isinstance(resolved, dict) or not isinstance(number, int) or isinstance(number, bool):
        raise RuntimeError("Resolved Gate PR metadata is missing a PR number")
    original = event.get("pull_request")
    if original and _binding_identity(original) != _binding_identity(resolved):
        raise RuntimeError("Resolved Gate PR identity differs from the original event")
    event["pull_request"] = resolved
    event["number"] = resolved["number"]
    event_path.write_text(json.dumps(event), encoding="utf-8")


def main() -> int:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        print("GITHUB_EVENT_PATH is required", file=sys.stderr)
        return 1
    try:
        apply_resolved_pr_event(
            event_path=Path(event_path),
            gate_pr_json=os.environ.get("GATE_PR_JSON", ""),
        )
    except json.JSONDecodeError as exc:
        print(f"Gate PR metadata is malformed: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Gate PR event file is unreadable: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
