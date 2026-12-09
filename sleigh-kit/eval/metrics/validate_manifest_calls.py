"""Frozen kit metric `validate_manifest_calls`. DO NOT EDIT.

Telemetry, not a pass condition: validate_manifest tool calls in the trace.

agents-cli exec()s this file and calls evaluate(instance) once per eval
case. Scoring logic lives in sleigh_grader.py next to this file.
"""

import os
import sys


def _grader():
    d = os.path.abspath(os.getcwd())
    while not os.path.isfile(os.path.join(d, "agents-cli-manifest.yaml")):
        parent = os.path.dirname(d)
        if parent == d:
            raise RuntimeError("Run agents-cli eval from inside the project.")
        d = parent
    metrics_dir = os.path.join(d, "tests", "eval", "metrics")
    if metrics_dir not in sys.path:
        sys.path.insert(0, metrics_dir)
    import sleigh_grader

    return sleigh_grader


def evaluate(instance):
    return _grader().score_validate_manifest_calls(instance)
