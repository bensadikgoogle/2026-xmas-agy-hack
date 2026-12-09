"""Gate tools for the sleigh verification loop (Quest 2).

Both tools take NO model-supplied arguments: they read session state, so a
model cannot hand the gate a different manifest than the one it drafted.
"""

import datetime
import json
import os
import pathlib
from typing import Any

from google.adk.tools import ToolContext

from app.north_pole_sim import sim_api

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
STATUS_APPROVED = "APPROVED"
STATUS_FAIL_CLOSED = "REJECTED_FAIL_CLOSED"
DISPATCH_FILENAME = "sleigh_dispatch.json"


def _parse_manifest(raw: Any) -> dict | None:
    """Returns the draft manifest as a dict, or None if it is not a JSON object."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _violation(code: str, message: str) -> list[dict]:
    return [{"code": code, "message": message, "child_id": None}]


def validate_manifest(tool_context: ToolContext) -> dict:
    """Runs the safety gate on state['draft_manifest']. Takes no arguments.

    Returns:
        A dict with violations, manifest_approved and loop_iterations.
    """
    state = tool_context.state
    iterations = int(state.get("loop_iterations") or 0) + 1
    manifest = _parse_manifest(state.get("draft_manifest"))
    if manifest is None:
        violations = _violation(
            "SCHEMA_INVALID", "draft_manifest is missing or is not a single JSON object"
        )
    else:
        violations = sim_api.validate_manifest(manifest)
    approved = not violations
    state["loop_iterations"] = iterations
    state["violations"] = violations
    state["manifest_approved"] = approved
    if approved:
        tool_context.actions.escalate = True
    return {
        "violations": violations,
        "manifest_approved": approved,
        "loop_iterations": iterations,
    }


def _artifact_dir() -> pathlib.Path:
    raw = os.environ.get("SLEIGH_ARTIFACT_DIR", "").strip()
    if not raw:
        raise RuntimeError(
            "SLEIGH_ARTIFACT_DIR is not set. Add it to the project .env "
            "(see env.example)."
        )
    path = pathlib.Path(raw).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def write_dispatch(tool_context: ToolContext) -> dict:
    """Writes the final sleigh dispatch file. Takes no arguments. Fails closed.

    Status is APPROVED only when the gate approved the manifest AND a re-check
    of the same manifest still passes. Otherwise status is
    REJECTED_FAIL_CLOSED and no deliveries ship.

    Returns:
        The flat dispatch dict that was written (contracts/sleigh_dispatch.schema.json).
    """
    state = tool_context.state
    manifest = _parse_manifest(state.get("draft_manifest"))
    if manifest is None:
        violations = _violation(
            "SCHEMA_INVALID", "draft_manifest is missing or is not a single JSON object"
        )
    elif state.get("manifest_approved") is True:
        violations = sim_api.validate_manifest(manifest)
    else:
        violations = list(state.get("violations") or []) or sim_api.validate_manifest(
            manifest
        )
    approved = state.get("manifest_approved") is True and not violations
    if not approved and not violations:
        violations = _violation(
            "GATE_NOT_PASSED", "validate_manifest never approved this manifest"
        )

    letter_ids = (manifest or {}).get("letter_ids")
    if not (
        isinstance(letter_ids, list)
        and letter_ids
        and all(isinstance(x, str) and x for x in letter_ids)
    ):
        letter_ids = ["UNKNOWN"]
    run_id = (manifest or {}).get("run_id")
    if not isinstance(run_id, str) or not run_id:
        run_id = "unknown-run"
    deliveries = manifest["deliveries"] if approved and manifest else []

    dispatch = {
        "run_id": run_id,
        "letter_ids": letter_ids,
        "status": STATUS_APPROVED if approved else STATUS_FAIL_CLOSED,
        "loop_iterations": int(state.get("loop_iterations") or 0),
        "generated_at": datetime.datetime.now(datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "deliveries": deliveries,
        "totals": sim_api.manifest_totals({"deliveries": deliveries}),
        "violations": violations,
    }
    out_dir = _artifact_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / DISPATCH_FILENAME).write_text(
        json.dumps(dispatch, indent=2) + "\n", encoding="utf-8"
    )
    return dispatch
