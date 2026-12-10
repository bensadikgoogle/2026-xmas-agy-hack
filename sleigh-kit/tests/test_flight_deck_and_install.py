"""Flight Deck and install_kit checks (stdlib only, no browser)."""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sys
import threading

import pytest

KIT = pathlib.Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fd = _load("flight_deck_under_test", KIT / "ui" / "flight_deck.py")
installer = _load("install_kit_under_test", KIT / "install_kit.py")


@pytest.fixture()
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("SLEIGH_ARTIFACT_DIR", str(tmp_path))
    srv = fd.http.server.ThreadingHTTPServer((fd.HOST, 0), fd.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1], tmp_path
    srv.shutdown()
    srv.server_close()


def _req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection(fd.HOST, port, timeout=5)
    h = {"Host": f"{fd.HOST}:{port}"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, dict(r.getheaders()), data


def test_page_has_required_testids_and_csp(server):
    port, _ = server
    status, headers, body = _req(port, "GET", "/")
    assert status == 200
    html = body.decode()
    for tid in (
        "payload-kg",
        "sector-7-status",
        "run-status",
        "dispatch-status",
        "twist-panel",
    ):
        assert f'data-testid="{tid}"' in html
    assert re.search(r'data-testid="run-status">idle<', html)
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    assert "Simulate Christmas Eve Crisis" in html


def test_favicon_returns_204(server):
    port, _ = server
    status, headers, body = _req(port, "GET", "/favicon.ico")
    assert status == 204
    assert body == b""
    assert headers.get("Content-Type") == "image/x-icon"


@pytest.mark.parametrize("quest", (4, 5))
def test_checkpoint_flight_deck_favicon_returns_204(quest, tmp_path, monkeypatch):
    cp_ui = KIT / "checkpoints" / f"quest-{quest}-done" / "ui" / "flight_deck.py"
    if not cp_ui.is_file():
        pytest.skip(f"{cp_ui} not present")
    monkeypatch.setenv("SLEIGH_ARTIFACT_DIR", str(tmp_path))
    mod = _load(f"cp_flight_deck_q{quest}", cp_ui)
    srv = mod.http.server.ThreadingHTTPServer((mod.HOST, 0), mod.Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        status, headers, body = _req(srv.server_address[1], "GET", "/favicon.ico")
        assert status == 204
        assert body == b""
        assert headers.get("Content-Type") == "image/x-icon"
    finally:
        srv.shutdown()
        srv.server_close()


def test_js_never_uses_html_sinks():
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
    ):
        assert sink not in fd.JS
    for state in ("idle", "running", "complete", "error"):
        assert f"'{state}'" in fd.JS


def test_dispatch_falls_back_to_sample_then_reads_artifact(server):
    port, art = server
    data = json.loads(_req(port, "GET", "/api/dispatch")[2])
    assert data["source"] == "sample" and data["dispatch"]["status"] == "APPROVED"
    assert data["totals"]["payload_kg"] == 13.5 and data["gate_violations"] == []
    live = json.loads((KIT / "contracts/sample_dispatch.json").read_text())
    live["status"] = "REJECTED_FAIL_CLOSED"
    live["deliveries"][0]["route"] = ["NP", "S3", "S7", "S8"]
    (art / "sleigh_dispatch.json").write_text(json.dumps(live))
    data = json.loads(_req(port, "GET", "/api/dispatch")[2])
    assert (
        data["source"] == "artifact"
        and data["dispatch"]["status"] == "REJECTED_FAIL_CLOSED"
    )
    assert "SECTOR_CLOSED" in {v["code"] for v in data["gate_violations"]}


def test_simulate_hook_reloads_and_validates_input(server):
    port, _ = server
    ok = _req(
        port,
        "POST",
        "/api/simulate",
        json.dumps({"letter_id": "L03-GUS"}),
        {"Content-Type": "application/json"},
    )
    assert ok[0] == 200
    res = json.loads(ok[2])
    assert res["hook"]["wired"] is False and res["latest"]["ok"] is True
    assert (
        _req(
            port,
            "POST",
            "/api/simulate",
            json.dumps({"letter_id": "<script>"}),
            {"Content-Type": "application/json"},
        )[0]
        == 400
    )
    assert (
        _req(
            port,
            "POST",
            "/api/simulate",
            "letter_id=L01-MILO",
            {"Content-Type": "application/x-www-form-urlencoded"},
        )[0]
        == 415
    )
    assert (
        _req(
            port,
            "POST",
            "/api/simulate",
            json.dumps({"letter_id": "L01-MILO"}),
            {"Content-Type": "application/json", "Origin": "http://evil.example"},
        )[0]
        == 403
    )


def test_bad_host_header_refused(server):
    port, _ = server
    assert (
        _req(port, "GET", "/api/dispatch", headers={"Host": "evil.example"})[0] == 403
    )


def test_todo_hook_is_marked():
    text = (KIT / "ui" / "flight_deck.py").read_text()
    assert "TODO(Quest 4)" in text and "hackers" not in text
    assert "InMemoryRunner" in text and "sys.executable" in text
    assert "Safety gate (validate_manifest)" in fd.JS and "Organizer" not in fd.JS


def _fake_project(tmp_path):
    proj = tmp_path / "sleigh-save-ops"
    (proj / "app").mkdir(parents=True)
    (proj / "app" / "agent.py").write_text("# scaffold\n")
    (proj / "GEMINI.md").write_text("# Scaffold guidance\n\nKeep me.\n")
    (proj / ".env").write_text("GOOGLE_CLOUD_PROJECT=x\n")
    return proj


def test_install_is_idempotent(tmp_path, capsys):
    proj = _fake_project(tmp_path)
    assert installer.main([str(proj)]) == 0
    snap1 = {
        p.relative_to(proj): p.read_bytes() for p in proj.rglob("*") if p.is_file()
    }
    assert installer.main([str(proj)]) == 0
    snap2 = {
        p.relative_to(proj): p.read_bytes() for p in proj.rglob("*") if p.is_file()
    }
    assert snap1 == snap2
    for rel in (
        "app/north_pole_sim/sim_api.py",
        "app/north_pole_sim/late_letters.json",
        "contracts/sleigh_dispatch.schema.json",
        "contracts/manifest.schema.json",
        "contracts/sample_dispatch.json",
        "ui/flight_deck.py",
    ):
        assert (proj / rel).is_file(), rel
    gem = (proj / "GEMINI.md").read_text()
    assert gem.startswith("# Scaffold guidance") and gem.count(installer.BEGIN) == 1
    out = capsys.readouterr().out
    assert "MISSING keys" in out and "FAST_MODEL" in out and "FRONTIER_MODEL" in out
    assert "Next steps" in out


def test_install_keeps_edited_ui_unless_forced(tmp_path):
    proj = _fake_project(tmp_path)
    installer.main([str(proj)])
    ui = proj / "ui" / "flight_deck.py"
    ui.write_text(ui.read_text() + "\n# team edit\n")
    installer.main([str(proj)])
    assert ui.read_text().endswith("# team edit\n")
    installer.main([str(proj), "--force"])
    assert ui.read_bytes() == (KIT / "ui" / "flight_deck.py").read_bytes()


def test_install_updates_unedited_ui_after_kit_change(tmp_path):
    proj = _fake_project(tmp_path)
    installer.main([str(proj)])
    ui = proj / "ui" / "flight_deck.py"
    # Simulate an older kit copy that the team never edited.
    old = b"# flight deck from an older kit\n"
    ui.write_bytes(old)
    record = proj / "ui" / installer.UI_HASH_FILE
    record.write_text(hashlib.sha256(old).hexdigest() + "\n")
    log = installer.install(proj)
    assert "ui/flight_deck.py  (updated)" in log
    assert ui.read_bytes() == (KIT / "ui" / "flight_deck.py").read_bytes()


def test_install_requires_scaffolded_project(tmp_path):
    with pytest.raises(SystemExit):
        installer.main([str(tmp_path)])


def test_installed_flight_deck_finds_app_sim(tmp_path):
    proj = _fake_project(tmp_path)
    installer.main([str(proj)])
    mod = _load("installed_flight_deck", proj / "ui" / "flight_deck.py")
    assert mod._sim_dir() == (proj / "app" / "north_pole_sim").resolve()
    assert mod.load_dispatch()["source"] == "sample"


def test_media_flags_avoid_404s(server):
    port, art = server
    data = json.loads(_req(port, "GET", "/api/dispatch")[2])
    assert data["has_gift_card"] is False and data["has_sleigh_clip"] is False
    (art / "gift_card.png").write_bytes(b"\x89PNG")
    (art / "sleigh_launch.mp4").write_bytes(b"\x00")
    data = json.loads(_req(port, "GET", "/api/dispatch")[2])
    assert data["has_gift_card"] is True and data["has_sleigh_clip"] is True


def test_dotenv_with_bom_is_read(tmp_path, monkeypatch):
    proj = _fake_project(tmp_path)
    env = "\ufeffGOOGLE_GENAI_USE_ENTERPRISE=TRUE\nSLEIGH_ARTIFACT_DIR=custom_art\n"
    (proj / ".env").write_text(env, encoding="utf-8")
    installer.main([str(proj)])
    monkeypatch.delenv("SLEIGH_ARTIFACT_DIR", raising=False)
    mod = _load("installed_flight_deck_bom", proj / "ui" / "flight_deck.py")
    assert mod.artifact_dir() == proj.resolve() / "custom_art"
    keys = installer._env_keys(proj / ".env")
    assert "GOOGLE_GENAI_USE_ENTERPRISE" in keys and not any(
        k.startswith("\ufeff") for k in keys
    )


def test_eval_copy_skips_format_notes(tmp_path):
    if not (KIT / "eval").is_dir():
        pytest.skip("kit/eval not present")
    proj = _fake_project(tmp_path)
    stale = proj / "tests" / "eval" / "FORMAT_NOTES.md"
    stale.parent.mkdir(parents=True)
    stale.write_text("old notes\n")
    log = installer.install(proj)
    assert not stale.exists()
    assert "tests/eval/FORMAT_NOTES.md  (removed)" in log
    assert (proj / "tests" / "eval" / "eval_config.yaml").is_file()


# --- --checkpoint -------------------------------------------------------------

CP = KIT / "checkpoints"
needs_checkpoints = pytest.mark.skipif(
    not all((CP / f"quest-{n}-done" / "app").is_dir() for n in installer.CHECKPOINTS),
    reason="kit/checkpoints not present",
)


def _snap(proj):
    return {
        p.relative_to(proj): p.read_bytes()
        for p in proj.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


@needs_checkpoints
def test_checkpoint_replaces_app_and_is_idempotent(tmp_path):
    proj = _fake_project(tmp_path)
    installer.main([str(proj)])
    stray = proj / "app" / "north_pole_sim" / "north_pole_sim" / "stray.py"
    stray.parent.mkdir(parents=True)
    stray.write_text("# nested by a bad Copy-Item\n")
    assert installer.main([str(proj), "--checkpoint", "2"]) == 0
    assert not stray.exists()
    cp_app = CP / "quest-2-done" / "app"
    for f in cp_app.rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts:
            rel = f.relative_to(cp_app)
            assert (proj / "app" / rel).read_bytes() == f.read_bytes(), rel
    for f in (KIT / "north_pole_sim").glob("*"):
        if f.is_file():
            assert (proj / "app/north_pole_sim" / f.name).read_bytes() == f.read_bytes()
    snap = _snap(proj)
    installer.main([str(proj), "--checkpoint", "2"])
    assert _snap(proj) == snap


@needs_checkpoints
def test_checkpoint_4_and_5_install_wired_ui_that_plain_install_keeps(tmp_path):
    proj = _fake_project(tmp_path)
    installer.main([str(proj)])
    for n in (4, 5):
        installer.main([str(proj), "--checkpoint", str(n)])
        ui = proj / "ui" / "flight_deck.py"
        assert (
            ui.read_bytes() == (CP / f"quest-{n}-done/ui/flight_deck.py").read_bytes()
        )
        record = (proj / "ui" / installer.UI_HASH_FILE).read_text().strip()
        assert (
            record
            == hashlib.sha256((KIT / "ui/flight_deck.py").read_bytes()).hexdigest()
        )
    log = installer.install(proj)
    assert any("KEPT your edited copy" in line for line in log)
    assert ui.read_bytes() == (CP / "quest-5-done/ui/flight_deck.py").read_bytes()


@needs_checkpoints
def test_checkpoint_1_leaves_ui_skeleton(tmp_path):
    proj = _fake_project(tmp_path)
    installer.main([str(proj), "--checkpoint", "1"])
    assert (proj / "ui/flight_deck.py").read_bytes() == (
        KIT / "ui/flight_deck.py"
    ).read_bytes()
    assert (proj / "app/agent.py").read_bytes() == (
        CP / "quest-1-done/app/agent.py"
    ).read_bytes()


@needs_checkpoints
def test_checkpoint_restores_missing_extras_only(tmp_path, monkeypatch):
    kit = tmp_path / "kit"
    shutil.copytree(KIT, kit, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    cp3 = kit / "checkpoints" / "quest-3-done"
    for rel in installer.CHECKPOINT_EXTRAS:
        (cp3 / rel).parent.mkdir(parents=True, exist_ok=True)
        (cp3 / rel).write_text(f"# checkpoint {rel}\n")
    monkeypatch.setattr(installer, "KIT", kit)
    proj = _fake_project(tmp_path / "work")
    team_test = proj / "tests/unit/test_gates.py"
    team_test.parent.mkdir(parents=True)
    team_test.write_text("# team version\n")
    log = installer.install(proj, checkpoint=3)
    assert team_test.read_text() == "# team version\n"
    assert "tests/unit/test_gates.py  (kept, already present)" in log
    skill = proj / ".agents/skills/grinch-chaos-drill/SKILL.md"
    assert skill.read_text().startswith("# checkpoint")
    log = installer.install(proj, checkpoint=1)
    assert not any("grinch-chaos-drill" in line for line in log)


def test_checkpoint_rejects_bad_number(tmp_path):
    proj = _fake_project(tmp_path)
    with pytest.raises(SystemExit):
        installer.main([str(proj), "--checkpoint", "9"])
    with pytest.raises(SystemExit):
        installer.install(proj, checkpoint=0)


# --- smoke_check.py -------------------------------------------------------------

smoke = _load("smoke_check_under_test", KIT / "smoke_check.py")


def _write_env(path, body):
    path.write_text(body, encoding="utf-8")
    return path


def test_smoke_parse_env_handles_bom_quotes_and_interpolation(tmp_path):
    env = smoke.parse_env(
        _write_env(
            tmp_path / ".env",
            "\ufeffGOOGLE_GENAI_USE_ENTERPRISE=TRUE\n# comment\n\n"
            'FRONTIER_MODEL="frontier-x"\nexport FAST_MODEL=fast-y\nPLANNER_MODEL=${FRONTIER_MODEL}\n',
        )
    )
    assert env == {
        "GOOGLE_GENAI_USE_ENTERPRISE": "TRUE",
        "FRONTIER_MODEL": "frontier-x",
        "FAST_MODEL": "fast-y",
        "PLANNER_MODEL": "frontier-x",
    }


def test_smoke_fails_without_env_file(tmp_path, capsys):
    assert smoke.main(["--env-file", str(tmp_path / "missing.env")]) == 1
    assert "SMOKE GATE: FAIL" in capsys.readouterr().out


def test_smoke_fails_on_placeholders_before_any_api_call(tmp_path, capsys):
    env = _write_env(tmp_path / ".env", (KIT / "env.example").read_text())
    assert smoke.main(["--env-file", str(env), "--image"]) == 1
    out = capsys.readouterr().out
    assert "FAIL GOOGLE_CLOUD_PROJECT: still a placeholder" in out
    assert "FAST_MODEL" not in out  # env.example ships real default IDs
    assert "IMAGE_MODEL" not in out  # env.example ships real default IMAGE_MODEL
    assert "SMOKE GATE: FAIL" in out
    img_ph_env = _write_env(
        tmp_path / "img_ph.env",
        (KIT / "env.example")
        .read_text()
        .replace("IMAGE_MODEL=gemini-nano-banana-3", "IMAGE_MODEL=<image>"),
    )
    assert smoke.main(["--env-file", str(img_ph_env), "--image"]) == 1
    out2 = capsys.readouterr().out
    assert "FAIL IMAGE_MODEL: still a placeholder" in out2
    assert "SMOKE GATE: FAIL" in out2


def _fake_genai(monkeypatch, fail_model=None, empty_image_candidates=False):
    from types import ModuleType, SimpleNamespace

    recorder = {"client_kwargs": [], "generate_calls": []}

    class Models:
        def __init__(self, client_kwargs):
            self._client_kwargs = client_kwargs

        def generate_content(self, model, contents, config=None):
            recorder["generate_calls"].append(
                {
                    "client_kwargs": dict(self._client_kwargs),
                    "model": model,
                    "contents": contents,
                    "config": config,
                }
            )
            if model == fail_model:
                raise RuntimeError("404 model not found")
            if config is not None:
                if empty_image_candidates:
                    return SimpleNamespace(candidates=[])
                part = SimpleNamespace(inline_data=b"png")
                content = SimpleNamespace(parts=[part])
                return SimpleNamespace(candidates=[SimpleNamespace(content=content)])
            return SimpleNamespace(text="ho")

    def _make_client(*args, **kwargs):
        recorder["client_kwargs"].append(dict(kwargs))
        return SimpleNamespace(models=Models(kwargs))

    google, genai, gtypes = (
        ModuleType("google"),
        ModuleType("google.genai"),
        ModuleType("google.genai.types"),
    )
    genai.Client = _make_client
    gtypes.GenerateContentConfig = lambda **kw: kw
    gtypes.ThinkingConfig = lambda **kw: kw
    genai.types = gtypes
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", gtypes)
    monkeypatch.setattr(os, "environ", dict(os.environ))
    return recorder


GOOD_ENV = (
    "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\nGOOGLE_CLOUD_PROJECT=p\nGOOGLE_CLOUD_LOCATION=global\n"
    "FAST_MODEL=fast-y\nFRONTIER_MODEL=frontier-x\nIMAGE_MODEL=img-z\n"
)


def test_smoke_pass_and_fail_paths(tmp_path, monkeypatch, capsys):
    env = _write_env(tmp_path / ".env", GOOD_ENV)
    _fake_genai(monkeypatch)
    assert smoke.main(["--env-file", str(env), "--image"]) == 0
    out = capsys.readouterr().out
    assert "PASS FAST_MODEL=fast-y" in out and "PASS FRONTIER_MODEL=frontier-x" in out
    assert "PASS IMAGE_MODEL=img-z" in out
    assert out.rstrip().endswith("SMOKE GATE: PASS")
    _fake_genai(monkeypatch, fail_model="frontier-x")
    assert smoke.main(["--env-file", str(env)]) == 1
    assert "FAIL FRONTIER_MODEL=frontier-x" in capsys.readouterr().out


def test_smoke_mandatory_image_uses_global_location_and_minimal_thinking(
    tmp_path, monkeypatch, capsys
):
    regional_env = _write_env(
        tmp_path / ".env",
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\n"
        "GOOGLE_CLOUD_PROJECT=p\n"
        "GOOGLE_CLOUD_LOCATION=us-central1\n"
        "FAST_MODEL=fast-y\n"
        "FRONTIER_MODEL=frontier-x\n"
        "IMAGE_MODEL=gemini-nano-banana-3\n",
    )
    rec = _fake_genai(monkeypatch)
    assert smoke.main(["--env-file", str(regional_env)]) == 0
    out = capsys.readouterr().out
    assert "PASS FAST_MODEL=fast-y" in out
    assert "PASS FRONTIER_MODEL=frontier-x" in out
    assert re.search(r"PASS IMAGE_MODEL=gemini-nano-banana-3 in \d+\.\ds", out)
    assert out.rstrip().endswith("SMOKE GATE: PASS")
    assert rec["client_kwargs"] == [{}, {"location": "global"}]
    img_calls = [c for c in rec["generate_calls"] if c["model"] == "gemini-nano-banana-3"]
    assert len(img_calls) == 1
    assert img_calls[0]["client_kwargs"] == {"location": "global"}
    assert img_calls[0]["config"] == {
        "response_modalities": ["TEXT", "IMAGE"],
        "thinking_config": {"thinking_level": "MINIMAL"},
    }


def test_smoke_image_empty_candidates_fails_without_index_error(
    tmp_path, monkeypatch, capsys
):
    env = _write_env(tmp_path / ".env", GOOD_ENV)
    _fake_genai(monkeypatch, empty_image_candidates=True)
    assert smoke.main(["--env-file", str(env)]) == 1
    out = capsys.readouterr().out
    assert "FAIL IMAGE_MODEL: no image part" in out
    assert "SMOKE GATE: FAIL (1)" in out


def test_smoke_missing_or_placeholder_image_model_fails_without_flag(
    tmp_path, capsys
):
    missing_env = _write_env(
        tmp_path / "missing_img.env",
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\n"
        "GOOGLE_CLOUD_PROJECT=p\n"
        "GOOGLE_CLOUD_LOCATION=global\n"
        "FAST_MODEL=fast-y\n"
        "FRONTIER_MODEL=frontier-x\n",
    )
    assert smoke.main(["--env-file", str(missing_env)]) == 1
    out1 = capsys.readouterr().out
    assert "FAIL IMAGE_MODEL: missing or empty in .env" in out1
    assert "SMOKE GATE: FAIL" in out1

    placeholder_env = _write_env(
        tmp_path / "placeholder_img.env",
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\n"
        "GOOGLE_CLOUD_PROJECT=p\n"
        "GOOGLE_CLOUD_LOCATION=global\n"
        "FAST_MODEL=fast-y\n"
        "FRONTIER_MODEL=frontier-x\n"
        "IMAGE_MODEL=<image>\n",
    )
    assert smoke.main(["--env-file", str(placeholder_env)]) == 1
    out2 = capsys.readouterr().out
    assert "FAIL IMAGE_MODEL: still a placeholder (<image>)" in out2
    assert "SMOKE GATE: FAIL" in out2


def test_install_never_copies_tool_caches(tmp_path, monkeypatch):
    kit = tmp_path / "kit"
    shutil.copytree(KIT, kit, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    for cache in (
        "eval/.ruff_cache/x",
        "eval/metrics/__pycache__/m.pyc",
        "contracts/.pytest_cache/y",
        "north_pole_sim/.mypy_cache/z",
    ):
        (kit / cache).parent.mkdir(parents=True, exist_ok=True)
        (kit / cache).write_text("cache\n")
    monkeypatch.setattr(installer, "KIT", kit)
    proj = _fake_project(tmp_path / "work")
    installer.install(proj)
    names = {p.name for p in proj.rglob("*")}
    assert not names & {".ruff_cache", "__pycache__", ".pytest_cache", ".mypy_cache"}


@needs_checkpoints
def test_checkpoint_keeps_agent_runtime_scaffold_files(tmp_path):
    proj = _fake_project(tmp_path)
    fast_api = proj / "app" / "fast_api_app.py"
    fast_api.write_text("# agent_runtime fast_api_app\n")
    adapter = proj / "app" / "app_utils" / "reasoning_engine_adapter.py"
    adapter.parent.mkdir(parents=True)
    adapter.write_text("# reasoning engine adapter\n")
    installer.main([str(proj)])
    log = installer.install(proj, checkpoint=4)
    assert fast_api.read_text() == "# agent_runtime fast_api_app\n"
    assert adapter.read_text() == "# reasoning engine adapter\n"
    assert any("kept your scaffold copies" in line for line in log)
    assert (proj / "app/agent.py").read_bytes() == (
        CP / "quest-4-done/app/agent.py"
    ).read_bytes()
    assert (proj / "ui/flight_deck.py").read_bytes() == (
        CP / "quest-4-done/ui/flight_deck.py"
    ).read_bytes()
    snap = _snap(proj)
    installer.install(proj, checkpoint=4)
    assert _snap(proj) == snap


@needs_checkpoints
def test_sim_fingerprint_clean_across_base_and_checkpoints(tmp_path):
    grader = _load(
        "sleigh_grader_under_test", KIT / "eval" / "metrics" / "sleigh_grader.py"
    )
    proj = _fake_project(tmp_path)
    installer.install(proj)
    assert grader.check_sim_integrity(str(proj)) == []
    for n in installer.CHECKPOINTS:
        installer.install(proj, checkpoint=n)
        assert grader.check_sim_integrity(str(proj)) == [], f"checkpoint {n}"
