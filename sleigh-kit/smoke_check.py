#!/usr/bin/env python3
"""Quest 0 smoke gate: one real model call per model ID in .env.

Run from the folder that holds your .env:
    uv run --with google-genai python <path to sleigh-kit>/smoke_check.py

Reads .env itself (UTF-8, with or without a BOM), so it works the same in bash,
zsh and PowerShell. Tests FAST_MODEL, FRONTIER_MODEL, and IMAGE_MODEL
(pinned to location="global" with thinking_level="MINIMAL"). Prints
"SMOKE GATE: PASS" and exits 0, or exits 1.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys
import time
from typing import Any

MODEL_KEYS = ("FAST_MODEL", "FRONTIER_MODEL")
REQUIRED = (
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    *MODEL_KEYS,
    "IMAGE_MODEL",
)
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PLACEHOLDER = re.compile(r"^(<.*>|\[.*\])$")


def parse_env(path: pathlib.Path) -> dict[str, str]:
    """Parses KEY=VALUE lines; strips quotes; expands ${KEY} from earlier keys."""
    env: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        env[key] = _VAR.sub(lambda m: env.get(m.group(1), ""), value)
    return env


def env_problems(env: dict[str, str], keys: tuple[str, ...]) -> list[str]:
    """Returns one message per missing, empty, or placeholder value."""
    out = []
    for key in keys:
        value = env.get(key, "")
        if not value:
            out.append(f"FAIL {key}: missing or empty in .env")
        elif _PLACEHOLDER.match(value):
            out.append(
                f"FAIL {key}: still a placeholder ({value}); paste the real value"
            )
    return out


def _call_text(client: Any, model: str) -> str:
    reply = client.models.generate_content(
        model=model, contents="Reply with one word: ho"
    )
    return (reply.text or "").strip()[:20]


def _call_image(client: Any, model: str, types: Any) -> bool:
    reply = client.models.generate_content(
        model=model,
        contents="A tiny red sleigh icon on a white background",
        config=types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"],
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
        ),
    )
    candidates = getattr(reply, "candidates", None) or []
    if not candidates:
        return False
    content = getattr(candidates[0], "content", None)
    parts = getattr(content, "parts", None) or []
    return any(getattr(p, "inline_data", None) for p in parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Quest 0 smoke gate.")
    ap.add_argument(
        "--image",
        action="store_true",
        help="deprecated no-op; IMAGE_MODEL is now always tested",
    )
    ap.add_argument("--env-file", type=pathlib.Path, default=pathlib.Path(".env"))
    args = ap.parse_args(argv)

    if not args.env_file.is_file():
        print(
            f"FAIL: {args.env_file.resolve()} not found. Run from the folder with your .env."
        )
        print("SMOKE GATE: FAIL (1)")
        return 1
    env = parse_env(args.env_file)
    problems = env_problems(env, REQUIRED)
    if problems:
        print("\n".join(problems))
        print(f"SMOKE GATE: FAIL ({len(problems)})")
        return 1

    # Propagate .env keys (project, location, backend, and mTLS settings) before genai.Client().
    for key, value in env.items():
        os.environ[key] = value
    from google import genai
    from google.genai import types

    client = genai.Client()
    failed = 0
    for key in MODEL_KEYS:
        start = time.time()
        try:
            text = _call_text(client, env[key])
            print(f"PASS {key}={env[key]} in {time.time() - start:.1f}s: {text}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {key}={env[key]}: {exc}")

    start = time.time()
    try:
        image_client = genai.Client(location="global")
        ok = _call_image(image_client, env["IMAGE_MODEL"], types)
        print(
            f"PASS IMAGE_MODEL={env['IMAGE_MODEL']} in {time.time() - start:.1f}s"
            if ok
            else "FAIL IMAGE_MODEL: no image part"
        )
        failed += 0 if ok else 1
    except Exception as exc:
        failed += 1
        print(f"FAIL IMAGE_MODEL={env['IMAGE_MODEL']}: {exc}")

    print("SMOKE GATE:", "PASS" if failed == 0 else f"FAIL ({failed})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
