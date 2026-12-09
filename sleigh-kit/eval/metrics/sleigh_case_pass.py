"""Frozen kit metric `sleigh_case_pass`. DO NOT EDIT.

Pass/fail (1.0/0.0): the final write_dispatch tool response is APPROVED and
sim_api.validate_manifest re-run on its manifest returns no violations
(Grinch case: also no injected item in any APPROVED dispatch). A fail-closed
run scores 0.0 on every case.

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
    return _grader().score_case_pass(instance)
