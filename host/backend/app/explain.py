"""Keyless explanation of one run and A/B comparison. Facts come from stored records only."""
from __future__ import annotations

import difflib
import re

from . import observe, projects
from .projects import ProjectError

FUNCTION_RE = re.compile(r"unsigned\s+choose_speed_pct\s*\([^)]*\)\s*\{")


def extract_function(source: str) -> dict | None:
    """Return the exact text and line range of choose_speed_pct (brace matched)."""
    match = FUNCTION_RE.search(source)
    if not match:
        return None
    depth, end = 0, None
    for index in range(match.end() - 1, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                end = index + 1
                break
    if end is None:
        return None
    start_line = source.count("\n", 0, match.start()) + 1
    text = source[match.start():end]
    return {"text": text, "start_line": start_line, "end_line": start_line + text.count("\n")}


def literals_in(function_text: str) -> dict:
    """Numbers that literally appear in the function body: facts about the text, not claims about behavior."""
    body = function_text[function_text.index("{"):]
    numbers = sorted({int(n) for n in re.findall(r"\b(\d+)u?\b", body)})
    return {"all": numbers, "queue_range": [n for n in numbers if 1 <= n <= 20]}


def _latest_run(project_id: str, target: str) -> dict | None:
    runs = [r for r in projects.list_runs(project_id) if r["target"] == target]
    return runs[-1] if runs else None


def explain(project_id: str, target: str, run_id: str | None = None) -> dict:
    if target not in observe.TARGETS:
        raise ProjectError(400, "INVALID_TARGET")
    run = projects.get_run(project_id, run_id) if run_id else _latest_run(project_id, target)
    if run is not None and run["target"] != target:
        raise ProjectError(400, "RUN_TARGET_MISMATCH", run_target=run["target"], target=target)
    current = observe.observe_conv1(project_id, target)
    editor_sha = projects.read_source(project_id)["sha256"]
    sig = current["signals"]

    if run is None:
        return {
            "project_id": project_id, "target": target, "run_id": None, "mode": "OBSERVED_ONLY",
            "headline": "Observed value - run unconfirmed",
            "steps": [
                {"key": "read", "title": "What was read",
                 "text": _observed_text(sig, current["connection"]),
                 "queue_depth": sig["queue_depth"], "target_speed_pct": sig["target_speed_pct"]},
                {"key": "ran", "title": "What ran", "text": "No run record is linked to these values, so the program that wrote them is unconfirmed."},
                {"key": "wrote", "title": "What was written", "text": "The value was observed in QPP only; this workbench cannot say which run wrote it."},
                {"key": "next", "title": "Next experiment", "text": "Build, then publish an input and run once to create evidence you can read here."},
            ],
        }

    build = projects.get_build(project_id, run["build_id"])
    func = extract_function(build["source_snapshot"])
    observed = run.get("observed", {})
    q_obs, s_obs = observed.get("queue_depth", {}), observed.get("target_speed_pct", {})
    decision = run["decision"]["target_speed_pct"]
    if run["status"] == "ok" and run.get("value_attributed_to_run"):
        verdict = "CONFIRMED"
    elif not run["write_ok"]:
        verdict = "NOT_WRITTEN"
    else:
        verdict = "WRITTEN_BUT_NOT_CONFIRMED"
    now_speed = sig["target_speed_pct"]
    live_note = None
    if current["connection"] == "CONNECTED" and now_speed["state"] == "VALID" and decision is not None \
            and now_speed["value"] != decision:
        live_note = f"QPP currently shows {now_speed['raw']}, which differs from this run's result; it changed after this run."
    literals = literals_in(func["text"]) if func else {"all": [], "queue_range": []}
    suggestions = _suggestions(run, literals)
    return {
        "project_id": project_id, "target": target, "run_id": run["run_id"], "build_id": run["build_id"],
        "mode": "RUN_EVIDENCE", "headline": f"Run {run['run_id']} on {target}: {run['status']}",
        "steps": [
            {"key": "read", "title": "What was read",
             "text": _read_text(run, q_obs), "queue_depth": q_obs, "path": observe.QUEUE_PATH,
             "published_by": "lab_input tool" if run["input_published"] else "not published by this run"},
            {"key": "ran", "title": "What ran",
             "text": f"Project {project_id}, build {run['build_id']}, run {run['run_id']} on {target}.",
             "binary_sha256": run["binary_sha256"], "source_sha256": run["source_sha256"],
             "function": func,
             "source_changed_since_run": editor_sha != run["source_sha256"]},
            {"key": "wrote", "title": "What was written",
             "text": _wrote_text(run, s_obs, verdict), "decision_target_speed_pct": decision,
             "write_ok": run["write_ok"], "observed_target_speed_pct": s_obs, "verdict": verdict,
             "current_value_note": live_note, "path": observe.SPEED_PATH},
            {"key": "next", "title": "Next experiment", "text": suggestions["text"], "inputs": suggestions["inputs"],
             "values_in_source": literals["all"]},
        ],
    }


def _observed_text(sig: dict, connection: str) -> str:
    if connection != "CONNECTED":
        return "Disconnected - no current values. Past observations are shown separately and are not current."
    q, s = sig["queue_depth"], sig["target_speed_pct"]
    if q["state"] == "UNPUBLISHED":
        return "Waiting for QueueDepth - publish an input once."
    return f"QueueDepth {q['raw'] or '-'} and TargetSpeedPct {s['raw'] or '-'} observed now; no run evidence yet."


def _read_text(run: dict, q: dict) -> str:
    if not run["input_published"] and q.get("state") == "UNPUBLISHED":
        return "QueueDepth was never published, so the app had nothing valid to read."
    if q.get("state") == "VALID":
        return f"QueueDepth {q['value']} was read from {observe.QUEUE_PATH}."
    return f"QueueDepth was {q.get('state', 'unknown')} (raw {q.get('raw')!r})."


def _wrote_text(run: dict, s: dict, verdict: str) -> str:
    decision = run["decision"]["target_speed_pct"]
    if verdict == "NOT_WRITTEN":
        why = run.get("reason") or "unknown reason"
        calc = f"The rule returned {decision}, but " if decision is not None else ""
        return f"{calc}nothing was written ({why} at {run.get('error_stage')}). Any value now in QPP is from an earlier run."
    return (f"The rule returned {decision}; write_ok={run['write_ok']}; QPP re-read after the run: "
            f"{s.get('raw')!r}. Verdict: {verdict}.")


def _suggestions(run: dict, literals: dict) -> dict:
    depth = run["input"]["queue_depth"]
    probes = set()
    for n in literals["queue_range"]:
        probes.update(x for x in (n - 1, n, n + 1) if 0 <= x <= 20)
    inputs = sorted(probes) or ([depth] if depth is not None else [])
    text = ("Pick one input below, predict the result from the function text, then run it. "
            "Inputs next to the numbers written in this version's source: "
            + ", ".join(str(x) for x in inputs) + ".") if inputs else \
        "Publish an input and run once; then compare the result with the function text."
    return {"text": text, "inputs": inputs}


def compare(project_id: str, run_a_id: str, run_b_id: str) -> dict:
    a, b = projects.get_run(project_id, run_a_id), projects.get_run(project_id, run_b_id)
    if a["target"] != b["target"]:
        raise ProjectError(400, "CANNOT_MIX_LIVE_AND_MOCK_RUNS", target_a=a["target"], target_b=b["target"])
    snap_a = projects.get_build(project_id, a["build_id"])["source_snapshot"]
    snap_b = projects.get_build(project_id, b["build_id"])["source_snapshot"]
    diff = "".join(difflib.unified_diff(snap_a.splitlines(True), snap_b.splitlines(True),
                                         f"{a['build_id']}/control.c", f"{b['build_id']}/control.c"))

    def side(run: dict) -> dict:
        s = run.get("observed", {}).get("target_speed_pct", {})
        return {"run_id": run["run_id"], "build_id": run["build_id"], "binary_sha256": run["binary_sha256"],
                "status": run["status"], "input": run["input"]["queue_depth"],
                "decision": run["decision"]["target_speed_pct"], "write_ok": run["write_ok"],
                "observed": s.get("raw"), "attributed": run.get("value_attributed_to_run", False)}

    sa, sb = side(a), side(b)
    return {"project_id": project_id, "target": a["target"], "a": sa, "b": sb, "diff": diff,
            "same_input": sa["input"] == sb["input"],
            "decision_changed": sa["decision"] != sb["decision"],
            "note": None if sa["input"] == sb["input"] else "Inputs differ; the results are not a like-for-like comparison."}
