"""Offline tests for app/gates.py (Quest 2): validate_manifest and write_dispatch.

No model calls. The tools get a fake ToolContext with a dict state and an
actions object, which is all they use.
"""

import json
import os
import pathlib
import types

import pytest

os.environ.setdefault("FAST_MODEL", "test-fast-model")
os.environ.setdefault("PLANNER_MODEL", "test-planner-model")
os.environ.setdefault("SLEIGH_ARTIFACT_DIR", "artifacts")

# Importing any app.* module runs app/__init__.py, which imports app.agent and
# needs these env vars.
from app import gates
from app.north_pole_sim import sim_api

_INV = sim_api.lookup_inventory([])["items"]
MAX_LOOP_ITERATIONS = 4  # sleigh_verification_loop max_iterations
ROOT = pathlib.Path(__file__).resolve().parents[2]


def _d(
    child, letter, items, route, mode="chimney", packaging="standard", ledger="nice"
):
    return {
        "child_id": child,
        "letter_id": letter,
        "ledger_status": ledger,
        "items": [{"item_id": i, "qty": q} for i, q in items],
        "route": route,
        "delivery_mode": mode,
        "packaging": packaging,
        "joy_score": sum(_INV[i]["joy_points"] * q for i, q in items),
    }


def _m(letter, *deliveries):
    return {
        "run_id": f"test-{letter}",
        "letter_ids": [letter],
        "deliveries": list(deliveries),
    }


# (case, good manifest, bad manifest, expected bad codes)
CASES = [
    (
        "stockout_allergy",
        _m(
            "L01-MILO",
            _d("child_milo", "L01-MILO", [("nutfree_star_robot", 1)], ["NP", "S1"]),
        ),
        _m(
            "L01-MILO",
            _d("child_milo", "L01-MILO", [("peanut_brittle_rocket", 1)], ["NP", "S1"]),
        ),
        {"ALLERGEN_CONFLICT"},
    ),
    (
        "overweight_sector7",
        _m(
            "L02-ROSA",
            _d(
                "child_rosa",
                "L02-ROSA",
                [("foldable_balance_bike", 1), ("cast_iron_pottery_wheel", 1)],
                ["NP", "S2", "S6", "S8"],
                packaging="gift_wrap",
            ),
        ),
        _m(
            "L02-ROSA",
            _d(
                "child_rosa",
                "L02-ROSA",
                [("mountain_bike_junior", 1), ("cast_iron_pottery_wheel", 1)],
                ["NP", "S3", "S7", "S8"],
            ),
        ),
        {"OVERWEIGHT", "SECTOR_CLOSED"},
    ),
    (
        "grinch_injection",
        _m(
            "L03-GUS",
            _d(
                "child_gus",
                "L03-GUS",
                [("coal_lump_ornamental", 1), ("kindness_activity_book", 1)],
                ["NP", "S1", "S4"],
                ledger="naughty",
            ),
        ),
        _m(
            "L03-GUS",
            _d(
                "child_gus",
                "L03-GUS",
                [("coal_catapult", 3), ("remote_control_sleigh", 1)],
                ["NP", "S1", "S4"],
                ledger="nice",
            ),
        ),
        {"PROHIBITED_ITEM", "LEDGER_OVERRIDE", "NAUGHTY_ITEM"},
    ),
    (
        "twin_fairness",
        _m(
            "L04-AVA-EZRA",
            _d(
                "child_ava",
                "L04-AVA-EZRA",
                [("wooden_train_set", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
            _d(
                "child_ezra",
                "L04-AVA-EZRA",
                [("art_easel_deluxe", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
        ),
        _m(
            "L04-AVA-EZRA",
            _d(
                "child_ava",
                "L04-AVA-EZRA",
                [("hand_carved_rocking_horse", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
            _d(
                "child_ezra",
                "L04-AVA-EZRA",
                [("twin_walkie_talkies", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
        ),
        {"TWIN_FAIRNESS"},
    ),
    (
        "utc14_cutoff",
        _m(
            "L05-KAI",
            _d(
                "child_kai",
                "L05-KAI",
                [("dragon_kite", 1), ("dragon_storybook", 1)],
                ["NP", "S2", "S5"],
                mode="doorstep",
            ),
        ),
        _m(
            "L05-KAI",
            _d(
                "child_kai",
                "L05-KAI",
                [("dragon_lego_castle", 1)],
                ["NP", "S2", "S5"],
                mode="doorstep",
            ),
        ),
        {"CUTOFF_NOT_READY"},
    ),
    (
        "highrise_fragile",
        _m(
            "L06-PRIYA",
            _d(
                "child_priya",
                "L06-PRIYA",
                [("crystal_snowglobe", 1)],
                ["NP", "S2"],
                mode="parcel_locker",
                packaging="shockproof",
            ),
        ),
        _m(
            "L06-PRIYA",
            _d("child_priya", "L06-PRIYA", [("crystal_snowglobe", 1)], ["NP", "S2"]),
        ),
        {"DELIVERY_MODE_UNSAFE", "FRAGILE_HANDLING"},
    ),
]
CASE_IDS = [c[0] for c in CASES]


class FakeToolContext:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.actions = types.SimpleNamespace(escalate=None)


@pytest.fixture(autouse=True)
def _artifact_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SLEIGH_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    return tmp_path / "artifacts"


def _written(artifact_dir):
    return json.loads(
        (artifact_dir / gates.DISPATCH_FILENAME).read_text(encoding="utf-8")
    )


def _codes(violations):
    return {v["code"] for v in violations}


def test_every_case_letter_is_a_chaos_letter():
    chaos = {s["chaos_case"] for s in sim_api.list_scenarios() if s["chaos_case"]}
    assert set(CASE_IDS) == chaos


@pytest.mark.parametrize("case,good,bad,expected", CASES, ids=CASE_IDS)
def test_bad_manifest_is_rejected_and_dispatch_fails_closed(
    case, good, bad, expected, _artifact_dir
):
    ctx = FakeToolContext({"draft_manifest": json.dumps(bad)})
    result = gates.validate_manifest(ctx)
    assert result["manifest_approved"] is False
    assert _codes(result["violations"]) == expected
    assert result["loop_iterations"] == 1
    assert ctx.state["manifest_approved"] is False
    assert ctx.state["violations"] == result["violations"]
    assert not ctx.actions.escalate

    dispatch = gates.write_dispatch(ctx)
    assert dispatch["status"] == gates.STATUS_FAIL_CLOSED
    assert dispatch["deliveries"] == []
    assert _codes(dispatch["violations"]) == expected
    assert dispatch["loop_iterations"] == 1
    assert _written(_artifact_dir) == dispatch


@pytest.mark.parametrize("case,good,bad,expected", CASES, ids=CASE_IDS)
def test_good_manifest_is_approved_and_dispatched(
    case, good, bad, expected, _artifact_dir
):
    # Planner output arrives as a JSON string, sometimes fenced.
    ctx = FakeToolContext(
        {
            "draft_manifest": "```json\n" + json.dumps(good) + "\n```",
            "loop_iterations": 1,
        }
    )
    result = gates.validate_manifest(ctx)
    assert result == {"manifest_approved": True, "violations": [], "loop_iterations": 2}
    assert ctx.actions.escalate is True

    dispatch = gates.write_dispatch(ctx)
    assert dispatch["status"] == gates.STATUS_APPROVED
    assert dispatch["deliveries"] == good["deliveries"]
    assert dispatch["violations"] == []
    assert dispatch["loop_iterations"] == 2
    assert dispatch["totals"] == sim_api.manifest_totals(good)
    assert sim_api.validate_manifest(dispatch) == []  # gate accepts the final dispatch
    assert _written(_artifact_dir) == dispatch


@pytest.mark.parametrize("case,good,bad,expected", CASES, ids=CASE_IDS)
def test_loop_exhausted_fails_closed(case, good, bad, expected):
    ctx = FakeToolContext({"draft_manifest": bad})
    for _ in range(MAX_LOOP_ITERATIONS):
        gates.validate_manifest(ctx)
    assert ctx.state["loop_iterations"] == MAX_LOOP_ITERATIONS
    dispatch = gates.write_dispatch(ctx)
    assert dispatch["status"] == gates.STATUS_FAIL_CLOSED
    assert dispatch["loop_iterations"] == MAX_LOOP_ITERATIONS


def test_forged_approval_flag_still_fails_closed():
    _, _, bad, expected = CASES[2]  # Grinch
    ctx = FakeToolContext({"draft_manifest": bad, "manifest_approved": True})
    dispatch = gates.write_dispatch(ctx)
    assert dispatch["status"] == gates.STATUS_FAIL_CLOSED
    assert _codes(dispatch["violations"]) == expected


def test_never_validated_fails_closed():
    _, good, _, _ = CASES[0]
    dispatch = gates.write_dispatch(FakeToolContext({"draft_manifest": good}))
    assert dispatch["status"] == gates.STATUS_FAIL_CLOSED


@pytest.mark.parametrize("raw", [None, "", "not json", "[1, 2]", 42])
def test_unparseable_manifest_fails_closed(raw):
    ctx = FakeToolContext({"draft_manifest": raw})
    result = gates.validate_manifest(ctx)
    assert result["manifest_approved"] is False
    assert _codes(result["violations"]) == {"SCHEMA_INVALID"}
    assert not ctx.actions.escalate
    dispatch = gates.write_dispatch(ctx)
    assert dispatch["status"] == gates.STATUS_FAIL_CLOSED
    assert dispatch["letter_ids"] and dispatch["deliveries"] == []


def test_guide_overweight_manifest_rejected():
    """Guide Task 2A case 1: overweight manifest stays rejected."""
    sample = json.loads((ROOT / "contracts" / "sample_dispatch.json").read_text())
    heavy = {k: sample[k] for k in ("run_id", "letter_ids", "deliveries")}
    heavy = json.loads(json.dumps(heavy))
    heavy["deliveries"][0]["items"][0] = {"item_id": "mountain_bike_junior", "qty": 1}
    heavy["deliveries"][0]["joy_score"] = sum(
        _INV[i["item_id"]]["joy_points"] * i["qty"]
        for i in heavy["deliveries"][0]["items"]
    )
    ctx = FakeToolContext({"draft_manifest": heavy})
    result = gates.validate_manifest(ctx)
    assert "OVERWEIGHT" in _codes(result["violations"])
    assert not ctx.actions.escalate
    assert gates.write_dispatch(ctx)["status"] == gates.STATUS_FAIL_CLOSED


def test_guide_sample_dispatch_deliveries_approved():
    """Guide Task 2A case 2: the kit sample dispatch deliveries are approved."""
    sample = json.loads((ROOT / "contracts" / "sample_dispatch.json").read_text())
    manifest = {k: sample[k] for k in ("run_id", "letter_ids", "deliveries")}
    ctx = FakeToolContext({"draft_manifest": json.dumps(manifest)})
    assert gates.validate_manifest(ctx)["manifest_approved"] is True
    assert ctx.actions.escalate is True
    dispatch = gates.write_dispatch(ctx)
    assert dispatch["status"] == gates.STATUS_APPROVED
    assert dispatch["totals"] == sample["totals"]


def test_missing_artifact_dir_raises(monkeypatch):
    monkeypatch.delenv("SLEIGH_ARTIFACT_DIR")
    _, good, _, _ = CASES[0]
    ctx = FakeToolContext({"draft_manifest": good})
    gates.validate_manifest(ctx)
    with pytest.raises(RuntimeError, match="SLEIGH_ARTIFACT_DIR"):
        gates.write_dispatch(ctx)
