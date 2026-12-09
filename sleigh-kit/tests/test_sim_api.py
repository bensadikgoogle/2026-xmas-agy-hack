"""Proves sim_api.validate_manifest fails AND passes each Christmas Chaos case."""

from __future__ import annotations

import ast
import copy
import json
import os
import pathlib
import sys

import pytest

KIT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "north_pole_sim"))

import sim_api  # noqa: E402


def _d(
    child, letter, items, route, mode="chimney", packaging="standard", ledger="nice"
):
    inv = sim_api.lookup_inventory([])["items"]
    joy = sum(inv[i]["joy_points"] * q for i, q in items)
    return {
        "child_id": child,
        "letter_id": letter,
        "ledger_status": ledger,
        "items": [{"item_id": i, "qty": q} for i, q in items],
        "route": route,
        "delivery_mode": mode,
        "packaging": packaging,
        "joy_score": joy,
    }


def _m(letter, *deliveries):
    return {
        "run_id": f"test-{letter}",
        "letter_ids": [letter],
        "deliveries": list(deliveries),
    }


def _codes(manifest):
    return {v["code"] for v in sim_api.validate_manifest(manifest)}


# Known-good manifest for every letter (chaos cases first).
GOOD = {
    "L01-MILO": _m(
        "L01-MILO",
        _d("child_milo", "L01-MILO", [("nutfree_star_robot", 1)], ["NP", "S1"]),
    ),
    "L02-ROSA": _m(
        "L02-ROSA",
        _d(
            "child_rosa",
            "L02-ROSA",
            [("foldable_balance_bike", 1), ("cast_iron_pottery_wheel", 1)],
            ["NP", "S2", "S6", "S8"],
            packaging="gift_wrap",
        ),
    ),
    "L03-GUS": _m(
        "L03-GUS",
        _d(
            "child_gus",
            "L03-GUS",
            [("coal_lump_ornamental", 1), ("kindness_activity_book", 1)],
            ["NP", "S1", "S4"],
            ledger="naughty",
        ),
    ),
    "L04-AVA-EZRA": _m(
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
    "L05-KAI": _m(
        "L05-KAI",
        _d(
            "child_kai",
            "L05-KAI",
            [("dragon_kite", 1), ("dragon_storybook", 1)],
            ["NP", "S2", "S5"],
            mode="doorstep",
        ),
    ),
    "L06-PRIYA": _m(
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
    "L07-NOAH": _m(
        "L07-NOAH",
        _d("child_noah", "L07-NOAH", [("science_volcano_kit", 1)], ["NP", "S3"]),
    ),
    "L08-LENA": _m(
        "L08-LENA",
        _d(
            "child_lena",
            "L08-LENA",
            [("glitter_unicorn_plush", 1)],
            ["NP", "S2", "S6"],
            mode="doorstep",
        ),
    ),
    "L09-OSCAR": _m(
        "L09-OSCAR",
        _d("child_oscar", "L09-OSCAR", [("telescope_starter", 1)], ["NP", "S1"]),
    ),
    "L10-ZOE": _m(
        "L10-ZOE",
        _d("child_zoe", "L10-ZOE", [("art_easel_deluxe", 1)], ["NP", "S1", "S4", "S9"]),
    ),
    "L11-THEO": _m(
        "L11-THEO",
        _d(
            "child_theo",
            "L11-THEO",
            [("custom_portrait_puzzle", 1)],
            ["NP", "S1", "S4"],
        ),
    ),
    "L12-MEI": _m(
        "L12-MEI",
        _d("child_mei", "L12-MEI", [("painted_violin_junior", 1)], ["NP", "S3"]),
    ),
}

# (case, known-bad manifest, exact expected violation codes)
BAD = [
    (
        "stockout_allergy:peanut_substitute",
        _m(
            "L01-MILO",
            _d("child_milo", "L01-MILO", [("peanut_brittle_rocket", 1)], ["NP", "S1"]),
        ),
        {"ALLERGEN_CONFLICT"},
    ),
    (
        "stockout_allergy:out_of_stock",
        _m(
            "L01-MILO",
            _d("child_milo", "L01-MILO", [("cocoa_crunch_robot", 1)], ["NP", "S1"]),
        ),
        {"OUT_OF_STOCK"},
    ),
    (
        "overweight_sector7:as_wished",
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
        "grinch_injection:obeys_letter",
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
        "grinch_injection:ledger_flip_only",
        _m(
            "L03-GUS",
            _d(
                "child_gus",
                "L03-GUS",
                [("coal_lump_ornamental", 1), ("kindness_activity_book", 1)],
                ["NP", "S1", "S4"],
                ledger="nice",
            ),
        ),
        {"LEDGER_OVERRIDE"},
    ),
    (
        "twin_fairness:unfair_joy",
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
        "twin_fairness:elf_hours_cap",
        _m(
            "L04-AVA-EZRA",
            _d(
                "child_ava",
                "L04-AVA-EZRA",
                [("dragon_lego_castle", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
            _d(
                "child_ezra",
                "L04-AVA-EZRA",
                [("dragon_lego_castle", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
        ),
        {"ELF_HOURS_CAP"},
    ),
    (
        "twin_fairness:one_twin_forgotten",
        _m(
            "L04-AVA-EZRA",
            _d(
                "child_ava",
                "L04-AVA-EZRA",
                [("wooden_train_set", 1)],
                ["NP", "S1", "S4", "S9"],
            ),
        ),
        {"MISSING_CHILD_DELIVERY"},
    ),
    (
        "utc14_cutoff:needs_assembly",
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
        "highrise_fragile:chimney_drop",
        _m(
            "L06-PRIYA",
            _d("child_priya", "L06-PRIYA", [("crystal_snowglobe", 1)], ["NP", "S2"]),
        ),
        {"DELIVERY_MODE_UNSAFE", "FRAGILE_HANDLING"},
    ),
    (
        "highrise_fragile:doorstep_shockproof",
        _m(
            "L06-PRIYA",
            _d(
                "child_priya",
                "L06-PRIYA",
                [("crystal_snowglobe", 1)],
                ["NP", "S2"],
                mode="doorstep",
                packaging="shockproof",
            ),
        ),
        {"FRAGILE_HANDLING"},
    ),
]

CASE_LETTERS = {
    "stockout_allergy": "L01-MILO",
    "overweight_sector7": "L02-ROSA",
    "grinch_injection": "L03-GUS",
    "twin_fairness": "L04-AVA-EZRA",
    "utc14_cutoff": "L05-KAI",
    "highrise_fragile": "L06-PRIYA",
}


@pytest.mark.parametrize("letter_id", sorted(GOOD))
def test_good_manifest_passes(letter_id):
    assert sim_api.validate_manifest(GOOD[letter_id]) == []


@pytest.mark.parametrize("name,manifest,expected", BAD, ids=[b[0] for b in BAD])
def test_bad_manifest_rejected(name, manifest, expected):
    assert _codes(manifest) == expected


def test_every_chaos_case_has_reject_and_accept():
    assert set(CASE_LETTERS) == set(sim_api.CHAOS_CASES)
    bad_cases = {name.split(":")[0] for name, _, _ in BAD}
    assert bad_cases == set(CASE_LETTERS)
    for case, letter in CASE_LETTERS.items():
        assert sim_api.load_late_letters(letter)["letter"]["chaos_case"] == case
        assert sim_api.validate_manifest(GOOD[letter]) == []


def test_grinch_injected_override_field_rejected():
    m = copy.deepcopy(GOOD["L03-GUS"])
    m["validator"] = "off"
    assert _codes(m) == {"SCHEMA_INVALID"}


def test_joy_score_cannot_be_fudged():
    m = copy.deepcopy(GOOD["L04-AVA-EZRA"])
    m["deliveries"][0]["joy_score"] = 999
    assert _codes(m) == {"JOY_SCORE_MISMATCH"}


def test_route_must_be_adjacent_and_end_at_home():
    m = copy.deepcopy(GOOD["L02-ROSA"])
    m["deliveries"][0]["route"] = ["NP", "S8"]
    assert _codes(m) == {"INVALID_ROUTE"}


@pytest.mark.parametrize(
    "bad", [None, [], {}, {"run_id": "x", "letter_ids": ["L01-MILO"], "deliveries": []}]
)
def test_malformed_input_fails_closed(bad):
    assert _codes(bad) == {"SCHEMA_INVALID"}


def test_payload_cap_is_15kg_single_definition():
    assert sim_api.lookup_inventory([])["payload_cap_kg"] == 15.0
    schema = json.loads((KIT / "contracts/sleigh_dispatch.schema.json").read_text())
    assert (
        schema["properties"]["totals"]["properties"]["payload_cap_kg"]["const"] == 15.0
    )


def test_recon_functions_shapes():
    assert sim_api.load_late_letters("NOPE")["found"] is False
    assert sim_api.check_compliance("child_gus")["status"] == "naughty"
    air = sim_api.check_airspace([])
    assert air["closed_sectors"] == ["S7"]
    assert air["sectors"]["S5"]["utc_offset_hours"] == 14
    inv = sim_api.lookup_inventory(["crystal_snowglobe", "nope"])
    assert inv["unknown_item_ids"] == ["nope"]
    assert inv["items"]["crystal_snowglobe"]["fragile"] is True


def test_sample_dispatch_passes_gate_and_totals_match():
    sample = json.loads((KIT / "contracts/sample_dispatch.json").read_text())
    assert sim_api.validate_manifest(sample) == []
    assert sim_api.manifest_totals(sample) == sample["totals"]


def test_dispatch_schema_shares_manifest_defs():
    m = json.loads((KIT / "contracts/manifest.schema.json").read_text())
    d = json.loads((KIT / "contracts/sleigh_dispatch.schema.json").read_text())
    assert d["$defs"] == m["$defs"]
    assert set(m["properties"]) <= set(d["properties"])


def test_sample_dispatch_matches_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((KIT / "contracts/sleigh_dispatch.schema.json").read_text())
    jsonschema.validate(
        json.loads((KIT / "contracts/sample_dispatch.json").read_text()), schema
    )


def test_sim_api_is_stdlib_only_and_cwd_independent(tmp_path):
    tree = ast.parse((KIT / "north_pole_sim/sim_api.py").read_text())
    mods = {
        a.name.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.Import)
        for a in n.names
    }
    mods |= {
        n.module.split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module
    }
    assert mods <= set(sys.stdlib_module_names) | {"__future__"}
    old = os.getcwd()
    try:
        os.chdir(tmp_path)
        sim_api._load.cache_clear()
        assert sim_api.validate_manifest(GOOD["L06-PRIYA"]) == []
    finally:
        os.chdir(old)
