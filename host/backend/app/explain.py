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


def run_facts(run: dict) -> dict:
    """Normalized execution facts shared by keyless explain and AI tutor."""
    inp = run.get("input") or {}
    if "requested_queue_depth" in inp:
        requested = inp["requested_queue_depth"]
    else:
        requested = inp.get("queue_depth") if run.get("input_published") else None

    app_out = run.get("app_output") if isinstance(run.get("app_output"), dict) else {}
    if "app_queue_depth" in inp:
        app_read = inp["app_queue_depth"]
    elif isinstance(app_out.get("input_queue_depth"), int) and not isinstance(app_out.get("input_queue_depth"), bool):
        app_read = app_out["input_queue_depth"]
    else:
        app_read = None

    if "input_match" in inp:
        input_match = inp["input_match"]
    elif requested is not None and app_read is not None:
        input_match = (requested == app_read)
    else:
        input_match = None

    raw_write_ok = run.get("write_ok")
    write_ok = None if (run.get("reason") == "APP_OUTPUT_INVALID" or raw_write_ok is None) else bool(raw_write_ok)

    observed = run.get("observed") or {}
    q_obs = observed.get("queue_depth") or {}
    s_obs = observed.get("target_speed_pct") or {}
    decision = (run.get("decision") or {}).get("target_speed_pct")

    input_contradiction = (input_match is False) or (
        app_read is not None and bool(q_obs) and not (q_obs.get("state") == "VALID" and q_obs.get("value") == app_read)
    )
    output_contradiction = decision is not None and bool(s_obs) and not (
        s_obs.get("state") == "VALID" and s_obs.get("value") == decision
    )
    attributed = bool(
        run.get("status") == "ok"
        and write_ok is True
        and run.get("value_attributed_to_run")
        and not input_contradiction
        and not output_contradiction
    )

    if attributed:
        verdict = "CONFIRMED"
    elif write_ok is None:
        verdict = "WRITE_UNCONFIRMED"
    elif write_ok is False:
        verdict = "NOT_WRITTEN"
    else:
        verdict = "WRITTEN_BUT_NOT_CONFIRMED"

    return {
        "status": run.get("status"),
        "exit_code": run.get("exit_code"),
        "error_stage": run.get("error_stage"),
        "reason": run.get("reason"),
        "input_published": bool(run.get("input_published")),
        "requested_queue_depth": requested,
        "app_queue_depth": app_read,
        "input_match": input_match,
        "decision_target_speed_pct": decision,
        "write_ok": write_ok,
        "value_attributed_to_run": attributed,
        "verdict": verdict,
        "observed_queue_depth": q_obs,
        "observed_target_speed_pct": s_obs,
    }


def _signal_source(target: str) -> str:
    return "Mock file" if target == observe.MOCK else "QPP"


def _signal_path(target: str, key: str) -> str:
    if target == observe.MOCK:
        return "mock_io/queue_depth.txt" if key == "queue_depth" else "mock_io/target_speed_pct.txt"
    return observe.QUEUE_PATH if key == "queue_depth" else observe.SPEED_PATH


def explain(project_id: str, target: str, run_id: str | None = None) -> dict:
    if target not in observe.TARGETS:
        raise ProjectError(400, "INVALID_TARGET")
    run = projects.get_run(project_id, run_id) if run_id else None
    if run is not None and run["target"] != target:
        raise ProjectError(400, "RUN_TARGET_MISMATCH", run_target=run["target"], target=target)
    current = observe.observe_conv1(project_id, target)
    attr = current["run_attribution"]
    if run is None and attr["status"] == "RUN_CONFIRMED":  # no explicit run: only a confirmed one may speak
        run = projects.get_run(project_id, attr["run_id"])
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
                {"key": "wrote", "title": "What was written",
                 "text": f"The value was observed in {'mock_io files' if target == observe.MOCK else 'QPP'} only; this workbench cannot say which run wrote it."},
                {"key": "next", "title": "Next experiment", "text": "Build, then publish an input and run once to create evidence you can read here."},
            ],
        }

    build = projects.get_build(project_id, run["build_id"])
    func = extract_function(build["source_snapshot"])
    facts = run_facts(run)
    q_obs, s_obs = facts["observed_queue_depth"], facts["observed_target_speed_pct"]
    decision = facts["decision_target_speed_pct"]
    verdict = facts["verdict"]
    now_speed = sig["target_speed_pct"]
    src_name = _signal_source(target)
    live_note = None
    if current["connection"] == "CONNECTED" and now_speed["state"] == "VALID":
        if verdict == "NOT_WRITTEN":
            live_note = (
                f"{src_name} currently shows {now_speed['raw']}; this run wrote nothing, "
                "so that value was not written by this run."
            )
        elif verdict == "WRITE_UNCONFIRMED":
            live_note = (
                f"{src_name} currently shows {now_speed['raw']}; this workbench could not confirm "
                "whether this run wrote that value."
            )
        elif facts["write_ok"] is True and decision is not None and now_speed["value"] != decision:
            live_note = f"{src_name} currently shows {now_speed['raw']}, which differs from this run's result; it changed after this run."
    literals = literals_in(func["text"]) if func else {"all": [], "queue_range": []}
    suggestions = _suggestions(run, literals)
    published_by = (
        "publish failed before app start" if facts["reason"] == "INPUT_PUBLISH_FAILED"
        else (("mock_io/queue_depth.txt" if target == observe.MOCK else "lab_input tool") if facts["input_published"] else "not published by this run")
    )
    return {
        "project_id": project_id, "target": target, "run_id": run["run_id"], "build_id": run["build_id"],
        "status": facts["status"], "exit_code": facts["exit_code"],
        "error_stage": facts["error_stage"], "reason": facts["reason"],
        "mode": "RUN_EVIDENCE", "headline": f"Run {run['run_id']} on {target}: {run['status']}",
        "steps": [
            {"key": "read", "title": "What was read",
             "text": _read_text(q_obs, facts, target), "queue_depth": q_obs, "path": observe.QUEUE_PATH,
             "published_by": published_by,
             "input_published": facts["input_published"],
             "requested_queue_depth": facts["requested_queue_depth"],
             "app_queue_depth": facts["app_queue_depth"],
             "input_match": facts["input_match"]},
            {"key": "ran", "title": "What ran",
             "text": f"Project {project_id}, build {run['build_id']}, run {run['run_id']} on {target}.",
             "binary_sha256": run["binary_sha256"], "source_sha256": run["source_sha256"],
             "function": func,
             "source_changed_since_run": editor_sha != run["source_sha256"]},
            {"key": "wrote", "title": "What was written",
             "text": _wrote_text(s_obs, facts, target), "decision_target_speed_pct": decision,
             "write_ok": facts["write_ok"], "observed_target_speed_pct": s_obs, "verdict": verdict,
             "exit_code": facts["exit_code"], "error_stage": facts["error_stage"], "reason": facts["reason"],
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


def _read_text(q: dict, facts: dict, target: str = observe.LIVE) -> str:
    reason, stage = facts["reason"], facts["error_stage"]
    req_q, app_q, match = facts["requested_queue_depth"], facts["app_queue_depth"], facts["input_match"]
    src_name = _signal_source(target)
    q_path = _signal_path(target, "queue_depth")
    reread = str(q["value"]) if q.get("state") == "VALID" else f"{q.get('state', 'unknown')} ({q.get('raw')!r})"

    if reason == "INPUT_PUBLISH_FAILED" or stage == "publish_input":
        req_txt = f"Requested QueueDepth {req_q}, but " if req_q is not None else ""
        return (f"{req_txt}publishing input failed before the app started (input_published={facts['input_published']}); "
                f"the app did not read an input. {src_name} re-read after failure: {reread}.")
    if reason in ("APP_START_FAILED", "APP_OUTPUT_INVALID"):
        req_txt = f"Requested QueueDepth {req_q} (input_published={facts['input_published']}), but " if req_q is not None else ""
        return (f"{req_txt}the app did not return a valid execution record ({reason}), "
                f"so what the app read could not be confirmed. {src_name} re-read: {reread}.")
    if reason in ("INPUT_READ_FAILED", "INVALID_INPUT"):
        return f"The app could not read a valid QueueDepth ({reason} at {stage}; {src_name} re-read: {reread})."
    if reason == "INPUT_UNPUBLISHED" or (not facts["input_published"] and app_q is None and q.get("state") == "UNPUBLISHED"):
        return "QueueDepth was never published, so the app had nothing valid to read."
    if match is False:
        return (f"Requested QueueDepth {req_q}, but the app reported reading QueueDepth {app_q}; "
                f"{src_name} re-read after the run: {reread}.")
    if app_q is not None:
        pub_note = "published by this run" if facts["input_published"] else "not published by this run"
        return f"QueueDepth {app_q} was read by the app from {q_path} ({pub_note}; {src_name} re-read: {reread})."
    req_part = f"Requested QueueDepth {req_q} (input_published={facts['input_published']}); " if req_q is not None else ""
    return f"{req_part}the app's actual input was not recorded in this run record; {src_name} re-read: {reread}."


def _wrote_text(s: dict, facts: dict, target: str = observe.LIVE) -> str:
    decision = facts["decision_target_speed_pct"]
    exit_code = facts["exit_code"]
    reason = facts["reason"] or "unknown reason"
    stage = facts["error_stage"] or "unknown stage"
    src_name = _signal_source(target)
    s_path = _signal_path(target, "target_speed_pct")
    exit_txt = f", exit {exit_code}" if exit_code is not None else ""
    reread = f"{src_name} re-read after the run: {s.get('raw')!r} ({s.get('state', 'unknown')})."
    if facts["verdict"] == "WRITE_UNCONFIRMED":
        return (f"Could not confirm whether this run wrote to {s_path} "
                f"({reason} at {stage}{exit_txt}): the app output could not be verified. "
                f"{reread} Verdict: WRITE_UNCONFIRMED.")
    if facts["verdict"] == "NOT_WRITTEN":
        calc = f"The rule returned {decision}, but " if decision is not None else ""
        if reason == "OUTPUT_OUT_OF_RANGE":
            return (f"{calc}nothing was written: the app's own 0..100% range check skipped writing "
                    f"({reason} at {stage}{exit_txt}). {reread} "
                    f"Any value in {src_name} is from an earlier or external source, not this run.")
        if reason == "WRITE_FAILED":
            return (f"{calc}nothing was written: writing to {s_path} failed "
                    f"({reason} at {stage}{exit_txt}). {reread} "
                    f"Any value in {src_name} is from an earlier or external source, not this run.")
        if reason == "INPUT_PUBLISH_FAILED":
            return (f"The app did not run because publishing input failed ({reason} at {stage}{exit_txt}). "
                    f"{reread} Any value in {src_name} is from an earlier or external source, not this run.")
        if reason == "APP_START_FAILED":
            return (f"The app did not run because starting the app failed ({reason} at {stage}{exit_txt}). "
                    f"{reread} Any value in {src_name} is from an earlier or external source, not this run.")
        return (f"{calc}nothing was written ({reason} at {stage}{exit_txt}). {reread} "
                f"Any value in {src_name} is from an earlier or external source, not this run.")
    if facts["verdict"] == "WRITTEN_BUT_NOT_CONFIRMED" and (reason == "INPUT_MISMATCH" or facts["input_match"] is False):
        return (f"The rule returned {decision}; write_ok=True ({reread}), but input consistency failed "
                f"({reason or 'INPUT_MISMATCH'}{exit_txt}) because requested input ({facts['requested_queue_depth']}) "
                f"differed from app input ({facts['app_queue_depth']}). Verdict: {facts['verdict']}.")
    return f"The rule returned {decision}; write_ok={facts['write_ok']}{exit_txt}; {reread} Verdict: {facts['verdict']}."


def _suggestions(run: dict, literals: dict) -> dict:
    depth = run["input"].get("app_queue_depth")
    if depth is None:
        depth = run["input"].get("queue_depth")
    probes = set()
    for n in literals["queue_range"]:
        probes.update(x for x in (n - 1, n, n + 1) if 0 <= x <= 20)
    inputs = sorted(probes) or ([depth] if depth is not None else [])
    text = ("Pick one input below, predict the result from the function text, then run it. "
            "Inputs next to the numbers written in this version's source: "
            + ", ".join(str(x) for x in inputs) + ".") if inputs else \
        "Publish an input and run once; then compare the result with the function text."
    return {"text": text, "inputs": inputs}


def _attribution_note(facts: dict) -> str:
    if facts["value_attributed_to_run"]:
        return "Attributed to run"
    reason = facts["reason"]
    exit_txt = f", exit {facts['exit_code']}" if facts["exit_code"] is not None else ""
    if facts["verdict"] == "WRITE_UNCONFIRMED":
        return f"Not attributed (write unconfirmed: {reason or 'APP_OUTPUT_INVALID'}{exit_txt})"
    if reason == "OUTPUT_OUT_OF_RANGE":
        return f"Not attributed (write skipped: OUTPUT_OUT_OF_RANGE{exit_txt})"
    if reason == "WRITE_FAILED":
        return f"Not attributed (WRITE_FAILED{exit_txt})"
    if reason == "INPUT_MISMATCH" or facts["input_match"] is False:
        return f"Not attributed (INPUT_MISMATCH: req {facts['requested_queue_depth']}, app {facts['app_queue_depth']})"
    if reason in ("INPUT_PUBLISH_FAILED", "APP_START_FAILED"):
        return f"Not attributed (app did not run: {reason}{exit_txt})"
    if reason:
        return f"Not attributed ({reason}{exit_txt})"
    return "Not attributed"


def compare(project_id: str, run_a_id: str, run_b_id: str) -> dict:
    a, b = projects.get_run(project_id, run_a_id), projects.get_run(project_id, run_b_id)
    if a["target"] != b["target"]:
        raise ProjectError(400, "CANNOT_MIX_LIVE_AND_MOCK_RUNS", target_a=a["target"], target_b=b["target"])
    snap_a = projects.get_build(project_id, a["build_id"])["source_snapshot"]
    snap_b = projects.get_build(project_id, b["build_id"])["source_snapshot"]
    diff = "".join(difflib.unified_diff(snap_a.splitlines(True), snap_b.splitlines(True),
                                         f"{a['build_id']}/control.c", f"{b['build_id']}/control.c"))

    def side(run: dict) -> dict:
        facts = run_facts(run)
        s = facts["observed_target_speed_pct"]
        q = facts["observed_queue_depth"]
        app_in = facts["app_queue_depth"]
        req_in = facts["requested_queue_depth"]
        return {
            "run_id": run["run_id"],
            "build_id": run["build_id"],
            "binary_sha256": run["binary_sha256"],
            "source_sha256": run.get("source_sha256"),
            "status": facts["status"],
            "exit_code": facts["exit_code"],
            "error_stage": facts["error_stage"],
            "reason": facts["reason"],
            "input": app_in if app_in is not None else req_in,
            "requested_input": req_in,
            "app_input": app_in,
            "input_match": facts["input_match"],
            "input_published": facts["input_published"],
            "decision": facts["decision_target_speed_pct"],
            "write_ok": facts["write_ok"],
            "observed": s.get("raw"),
            "observed_queue_depth": q.get("raw"),
            "attributed": facts["value_attributed_to_run"],
            "attribution_note": _attribution_note(facts),
        }

    sa, sb = side(a), side(b)
    if sa["app_input"] is None or sb["app_input"] is None:
        same_input = False
        note = "Actual app input was not confirmed for at least one run; cannot confirm a like-for-like input comparison."
    elif sa["app_input"] != sb["app_input"]:
        same_input = False
        note = "Inputs differ; the results are not a like-for-like comparison."
    elif sa["input_match"] is False or sb["input_match"] is False:
        same_input = False
        note = "Requested input differed from app-reported input for at least one run; not a clean like-for-like comparison."
    else:
        same_input = True
        note = None
    return {"project_id": project_id, "target": a["target"], "a": sa, "b": sb, "diff": diff,
            "same_input": same_input,
            "decision_changed": sa["decision"] != sb["decision"],
            "note": note}
