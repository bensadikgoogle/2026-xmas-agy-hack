#!/usr/bin/env python3
"""Installs the Operation Sleigh-Save kit into a scaffolded agents-cli project.

Usage:
    python3 <kit>/install_kit.py <project_dir> [--force]
    python3 <kit>/install_kit.py <project_dir> --checkpoint N    # N = 1..5

Idempotent. Frozen kit files (app/north_pole_sim/, contracts/, tests/eval/
from kit/eval/, the kit block in GEMINI.md) are refreshed on every run.
ui/flight_deck.py is team-editable (Quest 4), so an edited copy is kept
unless --force is passed.

--checkpoint N restores the end-of-Quest-N state from checkpoints/quest-N-done/:
app/ is replaced (delete + copy, same result on every OS and shell), keeping
the project's own app/fast_api_app.py and app/app_utils/ (they differ between
-d cloud_run and -d agent_runtime scaffolds); for N >= 2
tests/unit/test_gates.py and the grinch-chaos-drill skill are restored if
missing; for N in (4, 5) ui/flight_deck.py is replaced with the wired copy.
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import shutil
import sys
import tempfile

KIT = pathlib.Path(__file__).resolve().parent
BEGIN = "<!-- BEGIN operation-sleigh-save kit (managed by install_kit.py; do not edit inside) -->"
END = "<!-- END operation-sleigh-save kit -->"
UI_HASH_FILE = ".flight_deck.kit.sha256"
CHECKPOINTS = (1, 2, 3, 4, 5)
# Scaffold files that depend on the deploy target (-d cloud_run vs
# -d agent_runtime); --checkpoint keeps the project's own copies.
SCAFFOLD_APP_KEEP = ("fast_api_app.py", "app_utils")
CHECKPOINT_EXTRAS = (
    "tests/unit/test_gates.py",
    ".agents/skills/grinch-chaos-drill/SKILL.md",
)
# Removed from tests/eval/: the scaffold's LLM judge (hard-coded model), the
# scaffold dataset agents-cli picks when --dataset is omitted, and kit notes
# that are not part of the participant suite.
STALE_EVAL_FILES = (
    "tests/eval/response_quality.py",
    "tests/eval/datasets/basic-dataset.json",
    "tests/eval/FORMAT_NOTES.md",
)
_CACHES = ("__pycache__", "*.pyc", ".pytest_cache", ".ruff_cache", ".mypy_cache")
IGNORE = shutil.ignore_patterns(*_CACHES)
EVAL_IGNORE = shutil.ignore_patterns(*_CACHES, "FORMAT_NOTES.md")


def _replace_tree(src: pathlib.Path, dst: pathlib.Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=IGNORE)


def _overlay_tree(src: pathlib.Path, dst: pathlib.Path, ignore=IGNORE) -> int:
    """Copies src over dst (merging); returns the number of files copied."""
    count = 0

    def _copy(s: str, d: str) -> object:
        nonlocal count
        count += 1
        return shutil.copy2(s, d)

    shutil.copytree(src, dst, ignore=ignore, dirs_exist_ok=True, copy_function=_copy)
    return count


def _merge_gemini(project: pathlib.Path) -> str:
    block = (
        f"{BEGIN}\n{(KIT / 'GEMINI.md').read_text(encoding='utf-8').rstrip()}\n{END}\n"
    )
    target = project / "GEMINI.md"
    if not target.exists():
        target.write_text(block, encoding="utf-8")
        return "created"
    text = target.read_text(encoding="utf-8-sig")
    if BEGIN in text and END in text:
        head, rest = text.split(BEGIN, 1)
        tail = rest.split(END, 1)[1].lstrip("\n")
        new = head + block + (("\n" + tail) if tail else "")
        verb = "refreshed kit block in"
    else:
        new = text.rstrip() + "\n\n" + block
        verb = "appended kit block to"
    target.write_text(new, encoding="utf-8")
    return verb


def _env_keys(path: pathlib.Path) -> set[str]:
    if not path.is_file():
        return set()
    keys = set()
    # utf-8-sig: Windows PowerShell 5.1 writes a BOM that would corrupt key 1.
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            keys.add(line.split("=", 1)[0].strip())
    return keys


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _install_ui(project: pathlib.Path, force: bool) -> str:
    """Installs ui/flight_deck.py; keeps it only if the team edited it.

    The sha256 of the last kit copy installed is recorded next to it, so a
    kit update replaces an unedited copy and keeps an edited one.
    """
    src = KIT / "ui" / "flight_deck.py"
    dst = project / "ui" / "flight_deck.py"
    record = project / "ui" / UI_HASH_FILE
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and _sha256(dst) == _sha256(src):
        record.write_text(_sha256(src) + "\n", encoding="utf-8")
        return "ui/flight_deck.py  (up to date)"
    recorded = record.read_text(encoding="utf-8").strip() if record.exists() else ""
    edited = dst.exists() and _sha256(dst) != recorded
    if edited and not force:
        return "ui/flight_deck.py  (KEPT your edited copy; pass --force to overwrite)"
    verb = "updated" if dst.exists() else "installed"
    shutil.copy2(src, dst)
    record.write_text(_sha256(src) + "\n", encoding="utf-8")
    return f"ui/flight_deck.py  ({verb})"


def _copy_any(src: pathlib.Path, dst: pathlib.Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dst, ignore=IGNORE)
    else:
        shutil.copy2(src, dst)


def _remove_any(path: pathlib.Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _restore_checkpoint(project: pathlib.Path, n: int) -> list[str]:
    cp = KIT / "checkpoints" / f"quest-{n}-done"
    if not (cp / "app").is_dir():
        raise SystemExit(f"error: checkpoint {cp / 'app'} not found in the kit.")
    log = []
    app = project / "app"
    with tempfile.TemporaryDirectory() as tmp:
        # Deploy-target files differ between `-d cloud_run` and
        # `-d agent_runtime` scaffolds; keep the project's own copies.
        kept = []
        for rel in SCAFFOLD_APP_KEEP:
            if (app / rel).exists():
                _copy_any(app / rel, pathlib.Path(tmp) / rel)
                kept.append(rel)
        _replace_tree(cp / "app", app)
        for rel in kept:
            _remove_any(app / rel)
            _copy_any(pathlib.Path(tmp) / rel, app / rel)
    log.append(f"app/  (replaced with checkpoints/quest-{n}-done/app)")
    if kept:
        log.append(f"app/{', app/'.join(kept)}  (kept your scaffold copies)")
    if n >= 2:
        for rel in CHECKPOINT_EXTRAS:
            src, dst = cp / rel, project / rel
            if dst.exists():
                log.append(f"{rel}  (kept, already present)")
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                log.append(f"{rel}  (restored from checkpoint)")
            else:
                log.append(f"{rel}  (missing; not in checkpoints/quest-{n}-done)")
    if n >= 4:
        src, dst = cp / "ui" / "flight_deck.py", project / "ui" / "flight_deck.py"
        if not src.is_file():
            raise SystemExit(f"error: checkpoint {src} not found in the kit.")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        # Record the kit skeleton hash, so a later plain install treats the
        # wired checkpoint copy as a team edit and keeps it.
        (dst.parent / UI_HASH_FILE).write_text(
            _sha256(KIT / "ui" / "flight_deck.py") + "\n", encoding="utf-8"
        )
        log.append(f"ui/flight_deck.py  (replaced with checkpoints/quest-{n}-done/ui)")
    return log


def install(
    project: pathlib.Path, force: bool = False, checkpoint: int | None = None
) -> list[str]:
    project = project.resolve()
    if not (project / "app").is_dir():
        raise SystemExit(
            f"error: {project}/app not found. Run `agents-cli scaffold create` first, "
            "then pass the created project directory."
        )
    if checkpoint is not None and checkpoint not in CHECKPOINTS:
        raise SystemExit(f"error: --checkpoint must be one of {CHECKPOINTS}")
    log: list[str] = []
    if checkpoint is not None:
        log.extend(_restore_checkpoint(project, checkpoint))

    _replace_tree(KIT / "north_pole_sim", project / "app" / "north_pole_sim")
    log.append("app/north_pole_sim/  (data + sim_api.py, replaced)")

    n = _overlay_tree(KIT / "contracts", project / "contracts")
    log.append(f"contracts/  ({n} files, refreshed)")

    if checkpoint is None or checkpoint < 4:
        log.append(_install_ui(project, force))

    log.append(f"GEMINI.md  ({_merge_gemini(project)})")

    eval_src = KIT / "eval"
    if eval_src.is_dir() and any(eval_src.iterdir()):
        n = _overlay_tree(eval_src, project / "tests" / "eval", ignore=EVAL_IGNORE)
        log.append(f"tests/eval/  ({n} files from kit/eval, refreshed)")
        for rel in STALE_EVAL_FILES:
            if (project / rel).exists():
                (project / rel).unlink()
                log.append(f"{rel}  (removed)")
    else:
        log.append("tests/eval/  (skipped: kit/eval not present)")

    missing = sorted(_env_keys(KIT / "env.example") - _env_keys(project / ".env"))
    if missing:
        log.append(
            f".env  (MISSING keys, copy from {KIT / 'env.example'}: {', '.join(missing)})"
        )
    else:
        log.append(".env  (all kit keys present; not modified)")
    return log


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Install the Operation Sleigh-Save kit into a project."
    )
    ap.add_argument("project_dir", type=pathlib.Path)
    ap.add_argument(
        "--force", action="store_true", help="overwrite an edited ui/flight_deck.py"
    )
    ap.add_argument(
        "--checkpoint",
        type=int,
        choices=CHECKPOINTS,
        help="restore the end-of-quest state from checkpoints/quest-N-done/",
    )
    args = ap.parse_args(argv)
    project = args.project_dir.resolve()
    log = install(project, force=args.force, checkpoint=args.checkpoint)
    print(f"Installed Operation Sleigh-Save kit into {project}:")
    for line in log:
        print(f"  - {line}")
    if args.checkpoint is not None:
        print(f"\nRestored checkpoint quest-{args.checkpoint}-done.", end=" ")
        if args.checkpoint < 5:
            print(f"Continue with Quest {args.checkpoint + 1}.")
        else:
            print("Continue with the showcase.")
        return 0
    print("\nNext steps:")
    print(f"  1. Open {project} as your ONLY Antigravity workspace root.")
    print(
        "  2. Fill .env with the keys from env.example (model IDs come from .env, never from code)."
    )
    print(
        '  3. Smoke test the sim: uv run python -c "from app.north_pole_sim import sim_api; '
        "print(sim_api.check_airspace(['S7'])['closed_sectors'])\""
    )
    print(
        "  4. Start the Flight Deck: uv run python ui/flight_deck.py  ->  http://127.0.0.1:8080"
    )
    print(
        "  5. Build root_agent in app/agent.py using the tool names and state keys in GEMINI.md."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
