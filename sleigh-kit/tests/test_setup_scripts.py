"""Unit tests for cross-platform setup scripts (setup.sh and setup.ps1)."""

from __future__ import annotations

import importlib.util
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest

KIT = pathlib.Path(__file__).resolve().parents[1]
SETUP_SH = KIT / "setup.sh"
SETUP_PS1 = KIT / "setup.ps1"
ENV_EXAMPLE = KIT / "env.example"
README_MD = KIT / "README.md"

SLEIGH_FORGE_EXPECTED_KEYS = [
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "DEPLOY_REGION",
    "DEFAULT_MODEL",
    "LARGE_MODEL",
    "ACTIVE_MODEL",
    "GOOGLE_API_USE_MTLS_ENDPOINT",
    "GOOGLE_API_USE_CLIENT_CERTIFICATE",
]


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


installer = _load("install_kit_for_setup_tests", KIT / "install_kit.py")
smoke = _load("smoke_check_for_setup_tests", KIT / "smoke_check.py")


def _parse_ordered_keys(path: pathlib.Path) -> list[str]:
    keys: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        keys.append(line.split("=", 1)[0].strip())
    return keys


def _write_exec(path: pathlib.Path, body: str) -> pathlib.Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _make_stub_env(
    tmp_path: pathlib.Path,
    *,
    include_gcloud: bool = True,
    include_uv: bool = True,
    update_shell_rc: int = 0,
    include_curl_installer: bool = False,
    iam_binding_rc: int = 0,
    project_number: str = "123456789012",
) -> tuple[dict[str, str], pathlib.Path]:
    """Creates isolated PATH + HOME with mocked gcloud/uv/agents-cli stubs."""
    stub_bin = tmp_path / "stub_bin"
    stub_bin.mkdir()
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    log_file = tmp_path / "cmd.log"
    log_file.write_text("", encoding="utf-8")

    # Symlink essential POSIX utilities so a minimal PATH works reliably.
    for util in ("bash", "sh", "cat", "chmod", "dirname", "mkdir", "mktemp", "mv", "rm"):
        resolved = shutil.which(util)
        assert resolved, f"required system utility missing: {util}"
        (stub_bin / util).symlink_to(resolved)

    if include_gcloud:
        _write_exec(
            stub_bin / "gcloud",
            "#!/usr/bin/env bash\n"
            f'printf "gcloud %s\\n" "$*" >> "{log_file}"\n'
            f'printf "gcloud|%s|%s\\n" "${{GOOGLE_API_USE_MTLS_ENDPOINT:-}}" "${{GOOGLE_API_USE_CLIENT_CERTIFICATE:-}}" >> "{tmp_path / "env.log"}"\n'
            'if [ "${1:-}" = "projects" ] && [ "${2:-}" = "describe" ]; then\n'
            f'  echo "{project_number}"\n'
            "fi\n"
            'if [ "${1:-}" = "projects" ] && [ "${2:-}" = "add-iam-policy-binding" ]; then\n'
            f'  if [ "{iam_binding_rc}" -ne 0 ]; then\n'
            '    echo "ERROR: (gcloud.projects.add-iam-policy-binding) User does not have permission to access projects instance" >&2\n'
            f"    exit {iam_binding_rc}\n"
            "  fi\n"
            "fi\n",
        )

    uv_stub_body = (
        "#!/usr/bin/env bash\n"
        f'printf "uv %s\\n" "$*" >> "{log_file}"\n'
        'if [ "${1:-}" = "run" ]; then\n'
        f'  printf "uv-run|%s|%s\\n" "${{GOOGLE_API_USE_MTLS_ENDPOINT:-}}" "${{GOOGLE_API_USE_CLIENT_CERTIFICATE:-}}" >> "{tmp_path / "env.log"}"\n'
        "fi\n"
        'if [ "${1:-}" = "tool" ] && [ "${2:-}" = "update-shell" ]; then\n'
        f"  exit {update_shell_rc}\n"
        "fi\n"
    )
    if include_uv:
        _write_exec(stub_bin / "uv", uv_stub_body)

    if include_curl_installer:
        # Mock curl outputs a tiny POSIX installer that drops our uv stub into $HOME/.local/bin/uv.
        _write_exec(
            stub_bin / "curl",
            "#!/usr/bin/env bash\n"
            f'printf "curl %s\\n" "$*" >> "{log_file}"\n'
            "cat <<'INSTALLER'\n"
            'mkdir -p "$HOME/.local/bin"\n'
            'cat > "$HOME/.local/bin/uv" <<\'UVEOF\'\n'
            f"{uv_stub_body}"
            "UVEOF\n"
            'chmod +x "$HOME/.local/bin/uv"\n'
            "INSTALLER\n",
        )

    _write_exec(
        stub_bin / "agents-cli",
        "#!/usr/bin/env bash\n"
        f'printf "agents-cli %s\\n" "$*" >> "{log_file}"\n'
        'if [ "${1:-}" = "--version" ]; then echo "google-agents-cli 0.0.0-test"; fi\n',
    )

    env = {
        "HOME": str(fake_home),
        "PATH": str(stub_bin),
    }
    return env, log_file


def _run_setup(args: list[str], env: dict[str, str], cwd: pathlib.Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SETUP_SH), *args],
        env=env,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def test_setup_sh_syntax_executable_and_bash32_compatible():
    assert SETUP_SH.is_file()
    assert os.access(SETUP_SH, os.X_OK), "setup.sh must be chmod +x"
    res = subprocess.run(["bash", "-n", str(SETUP_SH)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    text = SETUP_SH.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == "#!/usr/bin/env bash"
    assert "set -euo pipefail" in text

    # Forbidden Bash 4+ constructs (must run on macOS /bin/bash 3.2).
    for pattern in (
        r"\bdeclare\s+-A\b",
        r"\$\{[A-Za-z_][A-Za-z0-9_]*,,\}",
        r"\$\{[A-Za-z_][A-Za-z0-9_]*\^\^\}",
        r"\bmapfile\b",
        r"\breadarray\b",
        r"\|&",
    ):
        assert not re.search(pattern, text), f"Bash 4+ syntax found: {pattern}"


def test_setup_sh_help_exits_zero(tmp_path):
    env, log_file = _make_stub_env(tmp_path)
    for flag in ("--help", "-h"):
        res = _run_setup([flag], env, tmp_path)
        assert res.returncode == 0
        assert "--project" in res.stdout
        assert "--mode" in res.stdout
        assert "--skip-auth" in res.stdout
        assert "--skip-iam" in res.stdout
        assert "--skip-smoke" in res.stdout
    assert log_file.read_text(encoding="utf-8") == ""


@pytest.mark.parametrize(
    "bad_args",
    [
        [],
        ["--project", ""],
        ["--project", "<project>"],
        ["--project", "[PROJECT_ID]"],
        ["--project", "my-<bad>-proj"],
        ["--project", "my-[bad]-proj"],
        ["--project", "ok-proj", "--region", "[REGION]"],
        ["--project", "ok-proj", "--mode", "invalid-mode"],
        ["--project", "ok-proj", "--unknown-flag"],
    ],
)
def test_setup_sh_rejects_missing_or_placeholder_args(tmp_path, bad_args):
    env, log_file = _make_stub_env(tmp_path)
    res = _run_setup(bad_args, env, tmp_path)
    assert res.returncode != 0
    assert "Usage:" in res.stderr
    assert log_file.read_text(encoding="utf-8") == ""


def test_setup_sh_fails_fast_when_gcloud_missing(tmp_path):
    env, _ = _make_stub_env(tmp_path, include_gcloud=False)
    res = _run_setup(["--project", "my-proj"], env, tmp_path)
    assert res.returncode != 0
    assert "gcloud" in res.stderr
    assert "https://cloud.google.com/sdk/docs/install" in res.stderr


def test_setup_sh_sleigh_save_full_mocked_run(tmp_path):
    env, log_file = _make_stub_env(tmp_path)
    env_file = tmp_path / "out" / ".env"
    res = _run_setup(
        [
            "--project",
            "north-pole-2026",
            "--region",
            "europe-west1",
            "--model-location",
            "global",
            "--fast-model",
            "gemini-4-hydrogen",
            "--frontier-model",
            "gemini-4-carbon",
            "--image-model",
            "gemini-nano-banana-3",
            "--env-file",
            str(env_file),
        ],
        env,
        tmp_path,
    )
    assert res.returncode == 0, res.stderr

    for step in ("[1/5]", "[2/5]", "[3/5]", "[4/5]", "[5/5]"):
        assert step in res.stdout
    assert "[4/5] Running Quest 0 smoke gate..." in res.stdout
    assert "$HOME/.local/bin" in res.stdout

    commands = log_file.read_text(encoding="utf-8").splitlines()
    assert commands == [
        "gcloud auth login",
        "gcloud config set project north-pole-2026",
        "gcloud services enable aiplatform.googleapis.com run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com compute.googleapis.com --project north-pole-2026",
        "gcloud projects describe north-pole-2026 --format=value(projectNumber)",
        "gcloud projects add-iam-policy-binding north-pole-2026 --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/cloudbuild.builds.builder --condition=None --quiet",
        "gcloud projects add-iam-policy-binding north-pole-2026 --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/storage.objectViewer --condition=None --quiet",
        "gcloud projects add-iam-policy-binding north-pole-2026 --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/artifactregistry.writer --condition=None --quiet",
        "gcloud projects add-iam-policy-binding north-pole-2026 --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/logging.logWriter --condition=None --quiet",
        "gcloud projects add-iam-policy-binding north-pole-2026 --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/aiplatform.user --condition=None --quiet",
        "gcloud auth application-default login",
        "gcloud auth application-default set-quota-project north-pole-2026",
        "uv tool install --upgrade google-agents-cli",
        "uv tool update-shell",
        "agents-cli setup --skip-auth",
        "agents-cli --version",
        f"uv run --with google-genai python {KIT / 'smoke_check.py'} --env-file {env_file}",
    ]

    # Exact UTF-8 (no BOM) and 100% key parity with sleigh-kit/env.example.
    raw_bytes = env_file.read_bytes()
    assert not raw_bytes.startswith(b"\xef\xbb\xbf")
    assert _parse_ordered_keys(env_file) == _parse_ordered_keys(ENV_EXAMPLE)
    parsed = smoke.parse_env(env_file)
    assert parsed == {
        "GOOGLE_GENAI_USE_ENTERPRISE": "TRUE",
        "GOOGLE_CLOUD_PROJECT": "north-pole-2026",
        "GOOGLE_CLOUD_LOCATION": "global",
        "DEPLOY_REGION": "europe-west1",
        "FAST_MODEL": "gemini-4-hydrogen",
        "FRONTIER_MODEL": "gemini-4-carbon",
        "PLANNER_MODEL": "gemini-4-carbon",
        "IMAGE_MODEL": "gemini-nano-banana-3",
        "SLEIGH_ARTIFACT_DIR": "artifacts",
        "ENABLE_GENMEDIA": "false",
        "GOOGLE_API_USE_MTLS_ENDPOINT": "never",
        "GOOGLE_API_USE_CLIENT_CERTIFICATE": "false",
    }
    assert smoke.env_problems(parsed, smoke.REQUIRED + ("IMAGE_MODEL",)) == []

    # mTLS defaults are exported right before smoke_check.py, without altering gcloud calls.
    env_events = (tmp_path / "env.log").read_text(encoding="utf-8").splitlines()
    gcloud_events = [e for e in env_events if e.startswith("gcloud|")]
    uv_run_events = [e for e in env_events if e.startswith("uv-run|")]
    assert gcloud_events and all(e == "gcloud||" for e in gcloud_events)
    assert uv_run_events == ["uv-run|never|false"]


def test_setup_sh_sleigh_forge_mode_keys_and_no_smoke(tmp_path):
    env, log_file = _make_stub_env(tmp_path)
    env_file = tmp_path / ".env"
    res = _run_setup(
        [
            "--mode=sleigh-forge",
            "--project=forge-proj-42",
            "--region=us-east1",
            "--fast-model=gemini-4-hydrogen",
            "--frontier-model=gemini-4-carbon",
            "--env-file",
            str(env_file),
        ],
        env,
        tmp_path,
    )
    assert res.returncode == 0, res.stderr
    assert "[4/5] Skipping Sleigh-Save smoke gate (--mode sleigh-forge; run Block 0B model ping next)..." in res.stdout
    assert "[4/5] Running Quest 0 smoke gate..." not in res.stdout

    commands = log_file.read_text(encoding="utf-8").splitlines()
    assert not any("smoke_check.py" in c for c in commands)
    assert commands[-2:] == ["agents-cli setup --skip-auth", "agents-cli --version"]

    assert _parse_ordered_keys(env_file) == SLEIGH_FORGE_EXPECTED_KEYS
    parsed = smoke.parse_env(env_file)
    assert parsed == {
        "GOOGLE_GENAI_USE_ENTERPRISE": "TRUE",
        "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
        "GOOGLE_CLOUD_PROJECT": "forge-proj-42",
        "GOOGLE_CLOUD_LOCATION": "global",
        "DEPLOY_REGION": "us-east1",
        "DEFAULT_MODEL": "gemini-4-hydrogen",
        "LARGE_MODEL": "gemini-4-carbon",
        "ACTIVE_MODEL": "gemini-4-hydrogen",
        "GOOGLE_API_USE_MTLS_ENDPOINT": "never",
        "GOOGLE_API_USE_CLIENT_CERTIFICATE": "false",
    }
    assert "# JUDGE_MODEL=gemini-4-neon" in env_file.read_text(encoding="utf-8")


def test_setup_sh_skip_auth_and_skip_smoke_and_update_shell_warning(tmp_path):
    env, log_file = _make_stub_env(tmp_path, update_shell_rc=1)
    env_file = tmp_path / ".env"
    res = _run_setup(
        [
            "--project",
            "rerun-proj",
            "--env-file",
            str(env_file),
            "--skip-auth",
            "--skip-smoke",
        ],
        env,
        tmp_path,
    )
    assert res.returncode == 0, res.stderr
    assert "Warning:" in res.stderr

    commands = log_file.read_text(encoding="utf-8").splitlines()
    assert "gcloud auth login" not in commands
    assert "gcloud auth application-default login" not in commands
    assert not any("smoke_check.py" in c for c in commands)
    assert commands == [
        "gcloud auth application-default set-quota-project rerun-proj",
        "gcloud config set project rerun-proj",
        "gcloud services enable aiplatform.googleapis.com run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com compute.googleapis.com --project rerun-proj",
        "gcloud projects describe rerun-proj --format=value(projectNumber)",
        "gcloud projects add-iam-policy-binding rerun-proj --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/cloudbuild.builds.builder --condition=None --quiet",
        "gcloud projects add-iam-policy-binding rerun-proj --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/storage.objectViewer --condition=None --quiet",
        "gcloud projects add-iam-policy-binding rerun-proj --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/artifactregistry.writer --condition=None --quiet",
        "gcloud projects add-iam-policy-binding rerun-proj --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/logging.logWriter --condition=None --quiet",
        "gcloud projects add-iam-policy-binding rerun-proj --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/aiplatform.user --condition=None --quiet",
        "uv tool install --upgrade google-agents-cli",
        "uv tool update-shell",
        "agents-cli setup --skip-auth",
        "agents-cli --version",
    ]


def test_setup_sh_iam_binding_failure_warns_and_continues(tmp_path):
    env, log_file = _make_stub_env(tmp_path, iam_binding_rc=1)
    env_file = tmp_path / ".env"
    res = _run_setup(
        [
            "--project",
            "editor-only-proj",
            "--env-file",
            str(env_file),
            "--skip-auth",
            "--skip-smoke",
        ],
        env,
        tmp_path,
    )
    assert res.returncode == 0, res.stderr
    assert "Warning:" in res.stderr
    assert "storage.objects.get" in res.stderr
    assert "123456789012-compute@developer.gserviceaccount.com" in res.stderr
    assert env_file.is_file()

    commands = log_file.read_text(encoding="utf-8").splitlines()
    iam_calls = [c for c in commands if c.startswith("gcloud projects add-iam-policy-binding")]
    assert iam_calls == [
        "gcloud projects add-iam-policy-binding editor-only-proj --member=serviceAccount:123456789012-compute@developer.gserviceaccount.com --role=roles/cloudbuild.builds.builder --condition=None --quiet",
    ]
    assert "agents-cli --version" in commands


def test_setup_sh_skip_iam_skips_bindings(tmp_path):
    env, log_file = _make_stub_env(tmp_path)
    env_file = tmp_path / ".env"
    res = _run_setup(
        [
            "--project",
            "fast-rerun-proj",
            "--env-file",
            str(env_file),
            "--skip-auth",
            "--skip-iam",
            "--skip-smoke",
        ],
        env,
        tmp_path,
    )
    assert res.returncode == 0, res.stderr
    commands = log_file.read_text(encoding="utf-8").splitlines()
    assert "gcloud services enable aiplatform.googleapis.com run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com compute.googleapis.com --project fast-rerun-proj" in commands
    assert not any("add-iam-policy-binding" in c for c in commands)
    assert not any("projects describe" in c for c in commands)


def test_setup_sh_auto_installs_uv_when_missing(tmp_path):
    env, log_file = _make_stub_env(
        tmp_path, include_uv=False, include_curl_installer=True
    )
    env_file = tmp_path / ".env"
    res = _run_setup(
        [
            "--project",
            "fresh-laptop-proj",
            "--env-file",
            str(env_file),
            "--skip-auth",
            "--skip-smoke",
        ],
        env,
        tmp_path,
    )
    assert res.returncode == 0, res.stderr
    commands = log_file.read_text(encoding="utf-8").splitlines()
    assert any(
        c == "curl -LsSf https://astral.sh/uv/install.sh" for c in commands
    ), commands
    assert "uv tool install --upgrade google-agents-cli" in commands
    assert (pathlib.Path(env["HOME"]) / ".local" / "bin" / "uv").is_file()


def test_setup_ps1_parameter_parity_syntax_and_keys():
    assert SETUP_PS1.is_file()
    text = SETUP_PS1.read_text(encoding="utf-8")

    # Verify matching PowerShell parameters and defaults.
    expected_params = (
        '[ValidateSet("sleigh-save", "sleigh-forge")]',
        '[string]$Mode = "sleigh-save"',
        '[string]$Project = ""',
        '[string]$Region = "us-central1"',
        '[string]$ModelLocation = "global"',
        '[string]$FastModel = "gemini-4-hydrogen"',
        '[string]$FrontierModel = "gemini-4-carbon"',
        '[string]$ImageModel = "gemini-nano-banana-3"',
        '[string]$EnvFile = ".env"',
        "[switch]$SkipAuth",
        "[switch]$SkipIam",
        "[switch]$SkipSmoke",
    )
    for snippet in expected_params:
        assert snippet in text, f"missing expected PowerShell param: {snippet}"

    # Error handling, PATH handling, UTF-8 no BOM, numbered steps, IAM roles, and commands.
    for required in (
        '$ErrorActionPreference = "Stop"',
        "$LASTEXITCODE",
        "[Text.UTF8Encoding]::new($false)",
        "https://astral.sh/uv/install.ps1",
        "https://cloud.google.com/sdk/docs/install",
        "google-agents-cli",
        "smoke_check.py",
        "[1/5]",
        "[2/5]",
        "[3/5]",
        "[4/5] Running Quest 0 smoke gate...",
        "[4/5] Skipping Sleigh-Save smoke gate (-Mode $Mode; run Block 0B model ping next)...",
        "[5/5]",
        '$HOME\\.local\\bin',
        "compute.googleapis.com",
        "-SkipIam",
        "projectNumber",
        "-compute@developer.gserviceaccount.com",
        "--condition=None",
        "roles/cloudbuild.builds.builder",
        "roles/storage.objectViewer",
        "roles/artifactregistry.writer",
        "roles/logging.logWriter",
        "roles/aiplatform.user",
    ):
        assert required in text, f"missing in setup.ps1: {required}"

    # Verify every sleigh-save and sleigh-forge .env key appears in setup.ps1.
    for key in _parse_ordered_keys(ENV_EXAMPLE):
        assert f'"{key}=' in text, f"missing sleigh-save key in setup.ps1: {key}"
    for key in SLEIGH_FORGE_EXPECTED_KEYS:
        assert f'"{key}=' in text, f"missing sleigh-forge key in setup.ps1: {key}"

    # Verify mTLS defaults appear in both mode blocks and before smoke_check.py.
    assert text.count('"GOOGLE_API_USE_MTLS_ENDPOINT=never"') == 2
    assert text.count('"GOOGLE_API_USE_CLIENT_CERTIFICATE=false"') == 2
    assert '$env:GOOGLE_API_USE_MTLS_ENDPOINT = "never"' in text
    assert '$env:GOOGLE_API_USE_CLIENT_CERTIFICATE = "false"' in text

    # Verify -SkipAuth sets ADC quota project before gcloud config set project.
    skip_auth_quota_idx = text.index(
        'if ($SkipAuth) {\n'
        '    Invoke-Checked -Command "gcloud" -Arguments @("auth", "application-default", "set-quota-project", $Project)\n'
        '}'
    )
    set_project_idx = text.index(
        'Invoke-Checked -Command "gcloud" -Arguments @("config", "set", "project", $Project)'
    )
    assert skip_auth_quota_idx < set_project_idx

    # Basic delimiter balance sanity check.
    assert text.count("{") == text.count("}")
    assert text.count("(") == text.count(")")

    # If pwsh is installed, verify PowerShell parser accepts setup.ps1 with zero parse errors.
    pwsh = shutil.which("pwsh")
    if pwsh:
        parse_cmd = (
            "$errors = $null; "
            f"[System.Management.Automation.Language.Parser]::ParseFile('{SETUP_PS1}', [ref]$null, [ref]$errors) | Out-Null; "
            "if ($errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.Message }; exit 1 }"
        )
        res = subprocess.run([pwsh, "-NoProfile", "-Command", parse_cmd], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr


def test_setup_files_use_only_expected_public_hosts_and_clean_gcloud_commands():
    allowed_hosts = {
        "astral.sh",
        "cloud.google.com",
        "docs.astral.sh",
        "github.com",
    }
    url_re = re.compile(r"https?://([^/\s'\"`>)]+)")
    for path in (SETUP_SH, SETUP_PS1, README_MD):
        text = path.read_text(encoding="utf-8")
        hosts = {m.group(1).lower() for m in url_re.finditer(text)}
        # Allow local Flight Deck example URL in README.md.
        hosts.discard("127.0.0.1:8080")
        assert hosts <= allowed_hosts, f"unexpected host(s) in {path.name}: {hosts - allowed_hosts}"
        assert "/Users/" not in text, f"hardcoded macOS user path in {path.name}"
        assert "/home/" not in text, f"hardcoded Linux user path in {path.name}"
        assert "set run/region" not in text, f"deprecated gcloud region flag in {path.name}"


def test_install_kit_does_not_copy_setup_scripts(tmp_path):
    proj = tmp_path / "sleigh-save-ops"
    (proj / "app").mkdir(parents=True)
    (proj / "app" / "agent.py").write_text("# scaffold\n", encoding="utf-8")
    (proj / "GEMINI.md").write_text("# Scaffold\n", encoding="utf-8")
    (proj / ".env").write_text("GOOGLE_CLOUD_PROJECT=p\n", encoding="utf-8")

    installer.install(proj)
    copied_names = {p.name for p in proj.rglob("*")}
    assert "setup.sh" not in copied_names
    assert "setup.ps1" not in copied_names


def test_env_example_includes_mtls_defaults():
    parsed = smoke.parse_env(ENV_EXAMPLE)
    assert parsed["GOOGLE_API_USE_MTLS_ENDPOINT"] == "never"
    assert parsed["GOOGLE_API_USE_CLIENT_CERTIFICATE"] == "false"
    raw = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "aiplatform.mtls.googleapis.com" in raw


def test_smoke_check_propagates_mtls_env_before_genai_client(tmp_path, monkeypatch):
    seen_at_client_init: list[tuple[str | None, str | None, dict[str, object]]] = []

    class Models:
        def generate_content(self, model, contents, config=None):
            if config is not None:
                part = SimpleNamespace(inline_data=b"png")
                content = SimpleNamespace(parts=[part])
                return SimpleNamespace(candidates=[SimpleNamespace(content=content)])
            return SimpleNamespace(text="ho")

    def fake_client(*args, **kwargs):
        seen_at_client_init.append(
            (
                os.environ.get("GOOGLE_API_USE_MTLS_ENDPOINT"),
                os.environ.get("GOOGLE_API_USE_CLIENT_CERTIFICATE"),
                dict(kwargs),
            )
        )
        return SimpleNamespace(models=Models())

    google = ModuleType("google")
    genai = ModuleType("google.genai")
    gtypes = ModuleType("google.genai.types")
    genai.Client = fake_client
    gtypes.GenerateContentConfig = lambda **kw: kw
    gtypes.ThinkingConfig = lambda **kw: kw
    genai.types = gtypes
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", gtypes)

    # Pre-seed conflicting mTLS values so we prove .env values override os.environ before Client().
    fake_environ = dict(os.environ)
    fake_environ["GOOGLE_API_USE_MTLS_ENDPOINT"] = "always"
    fake_environ["GOOGLE_API_USE_CLIENT_CERTIFICATE"] = "true"
    monkeypatch.setattr(os, "environ", fake_environ)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\n"
        "GOOGLE_CLOUD_PROJECT=mtls-test-proj\n"
        "GOOGLE_CLOUD_LOCATION=global\n"
        "FAST_MODEL=gemini-4-hydrogen\n"
        "FRONTIER_MODEL=gemini-4-carbon\n"
        "IMAGE_MODEL=gemini-nano-banana-3\n"
        "GOOGLE_API_USE_MTLS_ENDPOINT=never\n"
        "GOOGLE_API_USE_CLIENT_CERTIFICATE=false\n",
        encoding="utf-8",
    )

    assert smoke.main(["--env-file", str(env_file)]) == 0
    assert seen_at_client_init == [
        ("never", "false", {}),
        ("never", "false", {"location": "global"}),
    ]

    # When CBA orgs omit mTLS keys from .env, smoke_check.py preserves existing env values.
    seen_at_client_init.clear()
    fake_environ["GOOGLE_API_USE_MTLS_ENDPOINT"] = "auto"
    fake_environ["GOOGLE_API_USE_CLIENT_CERTIFICATE"] = "true"
    cba_env = tmp_path / "cba.env"
    cba_env.write_text(
        "GOOGLE_GENAI_USE_ENTERPRISE=TRUE\n"
        "GOOGLE_CLOUD_PROJECT=cba-proj\n"
        "GOOGLE_CLOUD_LOCATION=global\n"
        "FAST_MODEL=gemini-4-hydrogen\n"
        "FRONTIER_MODEL=gemini-4-carbon\n"
        "IMAGE_MODEL=gemini-nano-banana-3\n",
        encoding="utf-8",
    )
    assert smoke.main(["--env-file", str(cba_env)]) == 0
    assert seen_at_client_init == [
        ("auto", "true", {}),
        ("auto", "true", {"location": "global"}),
    ]
