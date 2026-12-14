import json
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import make_client

SRC_30 = """unsigned choose_speed_pct(unsigned queue_depth)
{
    return 30u;
}
"""

SRC_70 = """unsigned choose_speed_pct(unsigned queue_depth)
{
    return 70u;
}
"""

MOCK = "MOCK_QNX"
LIVE = "LIVE_QNX"


def _new_project(client, name="Lab"):
    return client.post("/api/projects", json={"display_name": name}).json()["project_id"]


def _save_source(client, pid, text, force=False):
    sha = client.get(f"/api/projects/{pid}/source").json()["sha256"]
    return client.put(
        f"/api/projects/{pid}/source",
        json={"content": text, "expected_sha256": sha, "force": force},
    )


def _build(client, pid, target=MOCK):
    r = client.post(f"/api/projects/{pid}/build", json={"target": target})
    assert r.status_code == 200, r.text
    return r.json()


def _run(client, pid, depth, target=MOCK, **extra):
    return client.post(
        f"/api/projects/{pid}/run",
        json={"target": target, "publish_input": True, "queue_depth": depth, **extra},
    )


def _step(explain_body, key):
    return next(s for s in explain_body["steps"] if s["key"] == key)


@pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc required for MOCK_QNX")
def test_m02_unterminated_printf_parses_with_new_and_legacy_main_c(runtime):
    client = make_client()
    from app import projects

    # 1. Updated template main.c + user printf without trailing newline (40 -> 90)
    pid_new = _new_project(client, "NewMain")
    src_40 = (
        "#include <stdio.h>\n"
        "unsigned choose_speed_pct(unsigned queue_depth) {\n"
        '    printf("q=%u ", queue_depth);\n'
        "    return 40u;\n"
        "}\n"
    )
    src_90 = src_40.replace("40u", "90u")
    assert _save_source(client, pid_new, src_40).status_code == 200
    b1 = _build(client, pid_new)
    r1 = _run(client, pid_new, 4, build_id=b1["build_id"]).json()
    assert r1["status"] == "ok" and r1["write_ok"] is True
    assert r1["observed"]["target_speed_pct"]["value"] == 40

    assert _save_source(client, pid_new, src_90).status_code == 200
    b2 = _build(client, pid_new)
    r2 = _run(client, pid_new, 9, build_id=b2["build_id"]).json()
    assert r2["status"] == "ok" and r2["write_ok"] is True and r2["decision"]["target_speed_pct"] == 90
    assert r2["observed"]["target_speed_pct"]["value"] == 90
    assert r2["value_attributed_to_run"] is True
    ex2 = client.get(f"/api/projects/{pid_new}/explain", params={"target": MOCK, "run_id": r2["run_id"]}).json()
    assert _step(ex2, "wrote")["verdict"] == "CONFIRMED"
    assert "wrote nothing" not in json.dumps(ex2).lower()

    # 2. Legacy main.c WITHOUT leading '\n' before harness JSON + user printf without newline
    pid_old = _new_project(client, "LegacyMain")
    main_path = projects.project_dir(pid_old) / "src" / "main.c"
    main_text = main_path.read_text(encoding="utf-8")
    legacy_main = main_text.replace('printf("\\n{\\"ok\\":false,', 'printf("{\\"ok\\":false,').replace(
        'printf("\\n{\\"ok\\":true,', 'printf("{\\"ok\\":true,'
    )
    main_path.write_text(legacy_main, encoding="utf-8", newline="\n")

    assert _save_source(client, pid_old, src_40).status_code == 200
    b_old1 = _build(client, pid_old)
    r_old1 = _run(client, pid_old, 4, build_id=b_old1["build_id"]).json()
    assert r_old1["status"] == "ok" and r_old1["write_ok"] is True
    assert r_old1["observed"]["target_speed_pct"]["value"] == 40

    assert _save_source(client, pid_old, src_90).status_code == 200
    b_old2 = _build(client, pid_old)
    r_old2 = _run(client, pid_old, 9, build_id=b_old2["build_id"]).json()
    assert r_old2["status"] == "ok" and r_old2["write_ok"] is True and r_old2["decision"]["target_speed_pct"] == 90
    assert r_old2["observed"]["target_speed_pct"]["value"] == 90
    assert r_old2["value_attributed_to_run"] is True
    ex_old2 = client.get(f"/api/projects/{pid_old}/explain", params={"target": MOCK, "run_id": r_old2["run_id"]}).json()
    assert _step(ex_old2, "wrote")["verdict"] == "CONFIRMED"
    assert "wrote nothing" not in json.dumps(ex_old2).lower()


@pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc required for MOCK_QNX")
def test_m02_unparseable_spoofed_and_contradictory_outputs_are_write_unconfirmed(runtime, monkeypatch):
    client = make_client()
    pid = _new_project(client, "Unconfirmed")
    assert _save_source(client, pid, SRC_30).status_code == 200
    b1 = _build(client, pid)
    r_ok = _run(client, pid, 4, build_id=b1["build_id"]).json()
    assert r_ok["status"] == "ok" and r_ok["observed"]["target_speed_pct"]["value"] == 30

    from app import observe, projects, runner, tutor

    # Case A: debug JSON without matching run_id/build_id + garbled tail
    def debug_json_exec(stage, argv, *, env=None, cwd=None, timeout=60):
        io = observe.mock_io_dir(projects.project_dir(pid))
        (io / "target_speed_pct.txt").write_text("90\n", encoding="ascii")
        return {
            "stage": stage, "argv": argv, "exit_code": 0,
            "stdout": '{"ok":true,"write_ok":true}\nnot-json-at-all\n',
            "stderr": "", "ok": True, "seconds": 0,
        }

    with monkeypatch.context() as mp:
        mp.setattr(runner, "_exec", debug_json_exec)
        r_dbg = _run(client, pid, 9, build_id=b1["build_id"]).json()
    assert r_dbg["status"] == "failed" and r_dbg["reason"] == "APP_OUTPUT_INVALID"
    assert r_dbg["write_ok"] is None and r_dbg["value_attributed_to_run"] is False

    ex_dbg = client.get(f"/api/projects/{pid}/explain", params={"target": MOCK, "run_id": r_dbg["run_id"]}).json()
    wrote_dbg = _step(ex_dbg, "wrote")
    assert wrote_dbg["verdict"] == "WRITE_UNCONFIRMED"
    assert "wrote nothing" not in json.dumps(ex_dbg).lower()
    assert "nothing was written" not in json.dumps(ex_dbg).lower()

    cmp_dbg = client.get(
        f"/api/projects/{pid}/compare", params={"run_a": r_ok["run_id"], "run_b": r_dbg["run_id"]}
    ).json()
    assert cmp_dbg["b"]["write_ok"] is None
    assert "write unconfirmed" in cmp_dbg["b"]["attribution_note"].lower()

    ctx_dbg, _ = tutor.build_context(pid, MOCK, r_dbg["run_id"])
    assert ctx_dbg["run"]["verdict"] == "WRITE_UNCONFIRMED" and ctx_dbg["run"]["write_ok"] is None

    # Case B: contradictory ok=True with non-zero exit code -> also rejected as APP_OUTPUT_INVALID
    def contradictory_exec(stage, argv, *, env=None, cwd=None, timeout=60):
        run_id = argv[argv.index("--run-id") + 1]
        build_id = argv[argv.index("--build-id") + 1]
        line = json.dumps({
            "ok": True, "run_id": run_id, "build_id": build_id,
            "input_queue_depth": 9, "decision_target_speed_pct": 90,
            "write_ok": True, "observed_target_speed_pct": "90",
        })
        return {"stage": stage, "argv": argv, "exit_code": 1, "stdout": line + "\n", "stderr": "", "ok": False, "seconds": 0}

    with monkeypatch.context() as mp:
        mp.setattr(runner, "_exec", contradictory_exec)
        r_contra = _run(client, pid, 9, build_id=b1["build_id"]).json()
    assert r_contra["status"] == "failed" and r_contra["reason"] == "APP_OUTPUT_INVALID"
    assert r_contra["write_ok"] is None and r_contra["value_attributed_to_run"] is False

    # Case C: wrong run_id in JSON -> rejected
    def wrong_id_exec(stage, argv, *, env=None, cwd=None, timeout=60):
        build_id = argv[argv.index("--build-id") + 1]
        line = json.dumps({
            "ok": True, "run_id": "run-999", "build_id": build_id,
            "input_queue_depth": 9, "decision_target_speed_pct": 90,
            "write_ok": True, "observed_target_speed_pct": "90",
        })
        return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": line + "\n", "stderr": "", "ok": True, "seconds": 0}

    with monkeypatch.context() as mp:
        mp.setattr(runner, "_exec", wrong_id_exec)
        r_wrong = _run(client, pid, 9, build_id=b1["build_id"]).json()
    assert r_wrong["status"] == "failed" and r_wrong["reason"] == "APP_OUTPUT_INVALID"
    assert r_wrong["write_ok"] is None

    # Case D: distinct failure explanations for exit 4, exit 5, APP_START_FAILED, APP_OUTPUT_INVALID
    assert _save_source(client, pid, "unsigned choose_speed_pct(unsigned q) { return q * 10u; }\n").status_code == 200
    b2 = _build(client, pid)
    r4 = _run(client, pid, 11, build_id=b2["build_id"]).json()
    r5 = runner.run(pid, MOCK, b2["build_id"], True, 9, _out_path="/nonexistent_dir/out.txt")

    def fail_start(stage, argv, *, env=None, cwd=None, timeout=60):
        return {"stage": stage, "argv": argv, "exit_code": 127, "stdout": "", "stderr": "missing", "ok": False, "seconds": 0}

    with monkeypatch.context() as mp:
        mp.setattr(runner, "_exec", fail_start)
        r_start = _run(client, pid, 4, build_id=b2["build_id"]).json()

    # Case E: timed-out app (exit_code=-2) may have written before hanging -> WRITE_UNCONFIRMED, NOT NOT_WRITTEN
    def fail_timeout(stage, argv, *, env=None, cwd=None, timeout=60):
        return {"stage": stage, "argv": argv, "exit_code": -2, "stdout": "", "stderr": "timeout after 30s", "ok": False, "seconds": 30.0}

    with monkeypatch.context() as mp:
        mp.setattr(runner, "_exec", fail_timeout)
        r_timeout = _run(client, pid, 4, build_id=b2["build_id"]).json()
    assert r_timeout["status"] == "failed" and r_timeout["reason"] == "APP_OUTPUT_INVALID"
    assert r_timeout["write_ok"] is None and r_timeout["value_attributed_to_run"] is False
    ex_timeout = client.get(f"/api/projects/{pid}/explain", params={"target": MOCK, "run_id": r_timeout["run_id"]}).json()
    assert _step(ex_timeout, "wrote")["verdict"] == "WRITE_UNCONFIRMED"

    ex4 = client.get(f"/api/projects/{pid}/explain", params={"target": MOCK, "run_id": r4["run_id"]}).json()
    ex5 = client.get(f"/api/projects/{pid}/explain", params={"target": MOCK, "run_id": r5["run_id"]}).json()
    ex_start = client.get(f"/api/projects/{pid}/explain", params={"target": MOCK, "run_id": r_start["run_id"]}).json()

    assert _step(ex4, "wrote")["verdict"] == "NOT_WRITTEN" and "range check" in _step(ex4, "wrote")["text"].lower()
    assert _step(ex5, "wrote")["verdict"] == "NOT_WRITTEN" and "writing to" in _step(ex5, "wrote")["text"].lower()
    assert _step(ex_start, "wrote")["verdict"] == "NOT_WRITTEN" and "did not run" in _step(ex_start, "wrote")["text"].lower()


@pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc required for MOCK_QNX")
def test_m03_legacy_input_mismatch_with_ok_and_true_attribution_is_caught_everywhere(runtime):
    client = make_client()
    pid = _new_project(client, "LegacyMismatch")
    assert _save_source(client, pid, "unsigned choose_speed_pct(unsigned q) { return 100u; }\n").status_code == 200
    b1 = _build(client, pid)
    base_ok = _run(client, pid, 10, build_id=b1["build_id"]).json()

    from app import projects, tutor

    legacy_rec = {
        **base_ok,
        "run_id": "run-099",
        "status": "ok",
        "error_stage": None,
        "reason": None,
        "exit_code": 0,
        "input_published": True,
        "input": {"queue_depth": 11},
        "app_output": {
            "ok": True,
            "run_id": "run-099",
            "build_id": b1["build_id"],
            "input_queue_depth": 10,
            "decision_target_speed_pct": 100,
            "write_ok": True,
            "observed_target_speed_pct": "100",
        },
        "decision": {"target_speed_pct": 100},
        "write_ok": True,
        "value_attributed_to_run": True,
        "observed": {
            "connection": "CONNECTED",
            "observed_at": "2026-12-13T10:00:00+0900",
            "queue_depth": {"state": "VALID", "raw": "11", "value": 11, "path": "/dev/twin/Lab/Conv1/QueueDepth"},
            "target_speed_pct": {"state": "VALID", "raw": "100", "value": 100, "path": "/dev/twin/Lab/Conv1/TargetSpeedPct"},
        },
    }
    projects.save_run(pid, legacy_rec)

    # Original stored record on disk must remain preserved
    on_disk = projects.get_run(pid, "run-099")
    assert on_disk["status"] == "ok" and on_disk["value_attributed_to_run"] is True

    ex = client.get(f"/api/projects/{pid}/explain", params={"target": MOCK, "run_id": "run-099"}).json()
    assert _step(ex, "read")["input_match"] is False
    assert _step(ex, "wrote")["verdict"] == "WRITTEN_BUT_NOT_CONFIRMED"
    assert "confirmed" not in _step(ex, "wrote")["verdict"].lower().replace("written_but_not_confirmed", "")

    cmp_ = client.get(
        f"/api/projects/{pid}/compare", params={"run_a": "run-099", "run_b": base_ok["run_id"]}
    ).json()
    assert cmp_["same_input"] is False
    assert cmp_["a"]["input_match"] is False
    assert cmp_["a"]["attributed"] is False
    assert cmp_["a"]["attribution_note"] != "Attributed to run"
    assert "mismatch" in cmp_["a"]["attribution_note"].lower()

    ctx, _ = tutor.build_context(pid, MOCK, "run-099")
    assert ctx["run"]["input_match"] is False
    assert ctx["run"]["value_attributed_to_run"] is False
    assert ctx["run"]["verdict"] == "WRITTEN_BUT_NOT_CONFIRMED"


def test_m04_m05_plink_prefix_probe_failures_and_preflight_invalidation_and_isolation(runtime, monkeypatch):
    client = make_client()
    pid_a = _new_project(client, "LiveA")
    pid_b = _new_project(client, "LiveB")
    assert _save_source(client, pid_a, SRC_70).status_code == 200
    assert _save_source(client, pid_b, SRC_70).status_code == 200

    from app import observe, projects, runner

    live_b_a = {
        "build_id": "build-001", "project_id": pid_a, "target": LIVE, "status": "ready",
        "failed_stage": None, "source_sha256": projects.read_source(pid_a)["sha256"],
        "binary_sha256": "b" * 64, "binary_size": 10,
        "remote_path": f"/tmp/qnx2studio/{pid_a}/build-001/conv1_app", "commands": [], "created_at": "t",
    }
    projects.save_build(pid_a, live_b_a, SRC_70)

    # 1. M-04: initial _plink_prefix probe FileNotFoundError and TimeoutExpired -> 503 with hint, no run/input created
    runner._hostkeys.clear()
    with monkeypatch.context() as mp:
        mp.setattr(
            runner.subprocess, "run",
            lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("plink not found")),
        )
        r_not_found = _run(client, pid_a, 5, target=LIVE)
    assert r_not_found.status_code == 503
    assert r_not_found.json()["reason"] == "PUTTY_NOT_FOUND"
    assert r_not_found.json()["hint"]
    assert client.get(f"/api/projects/{pid_a}/runs").json() == []
    assert runner._hostkeys == {}

    with monkeypatch.context() as mp:
        mp.setattr(
            runner.subprocess, "run",
            lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd="plink", timeout=20)),
        )
        r_timeout = _run(client, pid_a, 5, target=LIVE)
        assert r_timeout.status_code == 503
        assert r_timeout.json()["reason"] == "GUEST_UNREACHABLE"
        assert "qpp" not in r_timeout.json()["hint"].lower()  # SSH failure must not claim QPP stopped
        assert client.get(f"/api/projects/{pid_a}/runs").json() == []
        assert runner._hostkeys == {}

        # Deploy path also returns 503 with hint on _plink_prefix probe failure (instead of 500)
        mp.setattr(runner, "qnx_env", lambda: {})

        def fake_compile(stage, argv, *, env=None, cwd=None, timeout=60):
            if stage == "compile":
                (cwd / "conv1_app").write_bytes(b"\x7fELF-fake")
                return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}
            raise AssertionError(f"unexpected stage {stage}")

        mp.setattr(runner, "_exec", fake_compile)
        r_deploy_err = client.post(f"/api/projects/{pid_a}/build", json={"target": LIVE})
        assert r_deploy_err.status_code == 503 and r_deploy_err.json()["reason"] == "GUEST_UNREACHABLE"
        assert r_deploy_err.json()["hint"]
        failed_b2 = projects.get_build(pid_a, "build-002")
        assert failed_b2["status"] == "deploy_failed" and failed_b2["failed_stage"] == "deploy_mkdir"

    # D1: default run after failed deploy (build-002) is refused with BUILD_NOT_READY instead of falling back to build-001
    r_refused = _run(client, pid_a, 5, target=LIVE)
    assert r_refused.status_code == 409
    assert r_refused.json()["reason"] == "BUILD_NOT_READY"
    assert r_refused.json()["build_id"] == "build-002"

    # 2. M-05: Confirm run-001 (5->70), then preflight fails with GUEST_SERVICES_STOPPED / GUEST_UNREACHABLE -> invalidates attribution
    live_sigs = {"q": "5", "s": "70"}
    monkeypatch.setattr(observe, "read_live_signals", lambda: {
        "connection": "CONNECTED", "observed_at": "t", "access_mode": "OBSERVE",
        "queue_depth": {"state": "VALID", "raw": live_sigs["q"], "value": int(live_sigs["q"]), "path": observe.QUEUE_PATH},
        "target_speed_pct": {"state": "VALID", "raw": live_sigs["s"], "value": int(live_sigs["s"]), "path": observe.SPEED_PATH},
    })

    def confirm_run_on_live():
        projects.save_run(pid_a, {
            "run_id": "run-001", "project_id": pid_a, "build_id": "build-001", "target": LIVE,
            "input_published": True,
            "input": {"queue_depth": 5, "requested_queue_depth": 5, "app_queue_depth": 5, "input_match": True},
            "decision": {"target_speed_pct": 70}, "write_ok": True, "value_attributed_to_run": True,
            "source_sha256": projects.read_source(pid_a)["sha256"], "finished_at": "t", "status": "ok",
        })

    confirm_run_on_live()
    assert client.get("/api/observe/conv1", params={"project_id": pid_a, "target": LIVE}).json()["run_attribution"]["status"] == "RUN_CONFIRMED"
    assert client.get("/api/observe/conv1", params={"project_id": pid_b, "target": LIVE}).json()["run_attribution"]["status"] == "OBSERVED_ONLY"

    # Trigger GUEST_SERVICES_STOPPED in _preflight_live (explicit build-001)
    with monkeypatch.context() as mp:
        mp.setattr(runner, "_plink", lambda stage, remote, timeout=30: {
            "stage": stage, "argv": ["plink"], "exit_code": 0,
            "stdout": "PROBE_OK\nTOOL_LAB_INPUT=1\nTOOL_QPP=1\nTOOL_ADAPTOR=1\nAPP_BIN=1\nSVC_QPP=0\nSVC_ADAPTOR=1\n",
            "stderr": "", "ok": True, "seconds": 0,
        })
        r_svc = _run(client, pid_a, 5, target=LIVE, build_id="build-001")
    assert r_svc.status_code == 503 and r_svc.json()["reason"] == "GUEST_SERVICES_STOPPED"
    obs_after_svc = client.get("/api/observe/conv1", params={"project_id": pid_a, "target": LIVE}).json()
    assert obs_after_svc["run_attribution"]["status"] == "RECONNECTED_UNVERIFIED"

    # Re-confirm, then trigger GUEST_UNREACHABLE in _preflight_live (via _plink_prefix timeout)
    confirm_run_on_live()
    assert client.get("/api/observe/conv1", params={"project_id": pid_a, "target": LIVE}).json()["run_attribution"]["status"] == "RUN_CONFIRMED"
    runner._hostkeys.clear()
    monkeypatch.setattr(
        runner.subprocess, "run",
        lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd="plink", timeout=20)),
    )
    r_ssh_down = _run(client, pid_a, 5, target=LIVE, build_id="build-001")
    assert r_ssh_down.status_code == 503 and r_ssh_down.json()["reason"] == "GUEST_UNREACHABLE"
    obs_after_ssh = client.get("/api/observe/conv1", params={"project_id": pid_a, "target": LIVE}).json()
    assert obs_after_ssh["run_attribution"]["status"] == "RECONNECTED_UNVERIFIED"


def test_m06_concurrent_run_during_observe_does_not_backdate_attribution(runtime, monkeypatch):
    client = make_client()
    pid = _new_project(client, "RaceObs")
    assert _save_source(client, pid, SRC_70).status_code == 200
    from app import observe, projects

    sha = projects.read_source(pid)["sha256"]

    def save_ok(run_id, q, s, published=True):
        projects.save_run(pid, {
            "run_id": run_id, "project_id": pid, "build_id": "build-001", "target": LIVE,
            "input_published": published,
            "input": {"queue_depth": q, "requested_queue_depth": q if published else None, "app_queue_depth": q, "input_match": True if published else None},
            "decision": {"target_speed_pct": s}, "write_ok": True,
            "value_attributed_to_run": True, "source_sha256": sha,
            "finished_at": "2026-12-13T17:00:00+0900", "status": "ok",
        })

    # Case 1: Before first run (expected_run=None), run-001 completes mid-read -> racing response must stay OBSERVED_ONLY
    def read_then_create_first():
        save_ok("run-001", 5, 70)
        return {
            "connection": "CONNECTED", "observed_at": "t1", "access_mode": "OBSERVE",
            "queue_depth": {"state": "VALID", "raw": "5", "value": 5, "path": observe.QUEUE_PATH},
            "target_speed_pct": {"state": "VALID", "raw": "70", "value": 70, "path": observe.SPEED_PATH},
        }

    monkeypatch.setattr(observe, "read_live_signals", read_then_create_first)
    first_race = observe.observe_conv1(pid, LIVE)
    assert first_race["run_attribution"] == {"status": "OBSERVED_ONLY", "run_id": None}

    monkeypatch.setattr(observe, "read_live_signals", lambda: {
        "connection": "CONNECTED", "observed_at": "t2", "access_mode": "OBSERVE",
        "queue_depth": {"state": "VALID", "raw": "5", "value": 5, "path": observe.QUEUE_PATH},
        "target_speed_pct": {"state": "VALID", "raw": "70", "value": 70, "path": observe.SPEED_PATH},
    })
    after_first = observe.observe_conv1(pid, LIVE)
    assert after_first["run_attribution"]["status"] == "RUN_CONFIRMED"
    assert after_first["run_attribution"]["run_id"] == "run-001"
    assert after_first["run_attribution"]["input_published"] is True  # m-03

    # Case 2: Same I/O (5->70) run-002 finishes during read of run-001 -> racing response must NOT point to run-002
    def read_then_same_io_run():
        save_ok("run-002", 5, 70, published=False)
        return {
            "connection": "CONNECTED", "observed_at": "t3", "access_mode": "OBSERVE",
            "queue_depth": {"state": "VALID", "raw": "5", "value": 5, "path": observe.QUEUE_PATH},
            "target_speed_pct": {"state": "VALID", "raw": "70", "value": 70, "path": observe.SPEED_PATH},
        }

    monkeypatch.setattr(observe, "read_live_signals", read_then_same_io_run)
    same_io_race = observe.observe_conv1(pid, LIVE)
    assert same_io_race["run_attribution"] == {"status": "OBSERVED_ONLY", "run_id": None}

    monkeypatch.setattr(observe, "read_live_signals", lambda: {
        "connection": "CONNECTED", "observed_at": "t4", "access_mode": "OBSERVE",
        "queue_depth": {"state": "VALID", "raw": "5", "value": 5, "path": observe.QUEUE_PATH},
        "target_speed_pct": {"state": "VALID", "raw": "70", "value": 70, "path": observe.SPEED_PATH},
    })
    after_same = observe.observe_conv1(pid, LIVE)
    assert after_same["run_attribution"]["status"] == "RUN_CONFIRMED"
    assert after_same["run_attribution"]["run_id"] == "run-002"
    assert after_same["run_attribution"]["input_published"] is False  # m-03


def test_b01_api_and_disk_isolation_with_409_and_force_overwrite(runtime):
    client = make_client()
    pid_p = _new_project(client, "ProjP")
    pid_q = _new_project(client, "ProjQ")
    assert _save_source(client, pid_p, SRC_30).status_code == 200
    assert _save_source(client, pid_q, SRC_70).status_code == 200

    from app import projects

    # Stale expected_sha256 on P triggers 409 and preserves P on disk
    p_src_v1 = client.get(f"/api/projects/{pid_p}/source").json()
    ext_edit = "unsigned choose_speed_pct(unsigned q) { return 55u; }\n"
    r_ext = client.put(
        f"/api/projects/{pid_p}/source",
        json={"content": ext_edit, "expected_sha256": p_src_v1["sha256"]},
    )
    assert r_ext.status_code == 200

    r_conflict = client.put(
        f"/api/projects/{pid_p}/source",
        json={"content": "unsigned choose_speed_pct(unsigned q) { return 99u; }\n", "expected_sha256": p_src_v1["sha256"]},
    )
    assert r_conflict.status_code == 409
    assert (projects.project_dir(pid_p) / "src" / "control.c").read_text(encoding="utf-8") == ext_edit
    assert (projects.project_dir(pid_q) / "src" / "control.c").read_text(encoding="utf-8") == SRC_70

    # Explicit force=True overwrites only P, Q remains untouched
    forced = "unsigned choose_speed_pct(unsigned q) { return 33u; }\n"
    r_force = client.put(
        f"/api/projects/{pid_p}/source",
        json={"content": forced, "expected_sha256": p_src_v1["sha256"], "force": True},
    )
    assert r_force.status_code == 200
    assert (projects.project_dir(pid_p) / "src" / "control.c").read_text(encoding="utf-8") == forced
    assert (projects.project_dir(pid_q) / "src" / "control.c").read_text(encoding="utf-8") == SRC_70


def test_d1_failed_live_deploy_exception_persists_and_blocks_default_run(runtime, monkeypatch):
    client = make_client()
    pid = _new_project(client, "D1Proj")
    assert _save_source(client, pid, SRC_30).status_code == 200

    from app import observe, projects, runner

    live_b1 = {
        "build_id": "build-001", "project_id": pid, "target": LIVE, "status": "ready",
        "failed_stage": None, "source_sha256": projects.read_source(pid)["sha256"],
        "binary_sha256": "a" * 64, "binary_size": 10,
        "remote_path": f"/tmp/qnx2studio/{pid}/build-001/conv1_app", "commands": [], "created_at": "t",
    }
    projects.save_build(pid, live_b1, SRC_30)

    # Modify source before build-002; first SSH probe times out during build-002 deploy
    assert _save_source(client, pid, SRC_70).status_code == 200
    runner._hostkeys.clear()
    with monkeypatch.context() as mp:
        mp.setattr(runner, "qnx_env", lambda: {})

        def fake_compile(stage, argv, *, env=None, cwd=None, timeout=60):
            if stage == "compile":
                (cwd / "conv1_app").write_bytes(b"\x7fELF-v2")
                return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}
            raise AssertionError(f"unexpected stage {stage}")

        mp.setattr(runner, "_exec", fake_compile)
        mp.setattr(
            runner.subprocess, "run",
            lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd="plink", timeout=20)),
        )
        r_b2 = client.post(f"/api/projects/{pid}/build", json={"target": LIVE})
    assert r_b2.status_code == 503
    assert r_b2.json()["reason"] == "GUEST_UNREACHABLE"
    assert r_b2.json()["hint"]

    b2_saved = projects.get_build(pid, "build-002")
    assert b2_saved["status"] == "deploy_failed"
    assert b2_saved["failed_stage"] == "deploy_mkdir"
    assert b2_saved["error_reason"] == "GUEST_UNREACHABLE"
    assert projects.list_builds(pid)[-1]["build_id"] == "build-002"

    # Connection recovers: default run (build_id=None) must refuse with BUILD_NOT_READY on build-002, 0 publish/run calls
    calls = []
    with monkeypatch.context() as mp:
        def record_plink(stage, remote, timeout=30):
            calls.append(stage)
            if stage == "preflight":
                return {
                    "stage": stage, "argv": ["plink"], "exit_code": 0,
                    "stdout": "PROBE_OK\nTOOL_LAB_INPUT=1\nTOOL_QPP=1\nTOOL_ADAPTOR=1\nAPP_BIN=1\nSVC_QPP=1\nSVC_ADAPTOR=1\n",
                    "stderr": "", "ok": True, "seconds": 0,
                }
            if stage == "publish_input":
                return {"stage": stage, "argv": ["plink"], "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}
            return {
                "stage": stage, "argv": ["plink"], "exit_code": 0,
                "stdout": json.dumps({
                    "ok": True, "run_id": "run-001", "build_id": "build-001",
                    "input_queue_depth": 5, "decision_target_speed_pct": 30,
                    "write_ok": True, "observed_target_speed_pct": "30",
                }) + "\n",
                "stderr": "", "ok": True, "seconds": 0,
            }

        mp.setattr(runner, "_plink", record_plink)
        mp.setattr(observe, "read_live_signals", lambda: {
            "connection": "CONNECTED", "observed_at": "t", "access_mode": "OBSERVE",
            "queue_depth": {"state": "VALID", "raw": "5", "value": 5, "path": observe.QUEUE_PATH},
            "target_speed_pct": {"state": "VALID", "raw": "30", "value": 30, "path": observe.SPEED_PATH},
        })
        r_default = _run(client, pid, 5, target=LIVE)
        assert r_default.status_code == 409
        assert r_default.json()["reason"] == "BUILD_NOT_READY"
        assert r_default.json()["build_id"] == "build-002"
        assert r_default.json()["build_status"] == "deploy_failed"
        assert r_default.json()["failed_stage"] == "deploy_mkdir"
        assert calls == []
        assert client.get(f"/api/projects/{pid}/runs").json() == []

        # Explicit older build_id="build-001" API remains distinct and reaches preflight/run
        r_explicit = _run(client, pid, 5, target=LIVE, build_id="build-001")
        assert r_explicit.status_code == 200
        assert r_explicit.json()["build_id"] == "build-001"
        assert calls == ["preflight", "publish_input", "run_app"]

    # Missing PuTTY binary (FileNotFoundError) also persists deploy_failed on build-003 and blocks default run
    runner._hostkeys.clear()
    with monkeypatch.context() as mp:
        mp.setattr(runner, "qnx_env", lambda: {})

        def fake_compile_3(stage, argv, *, env=None, cwd=None, timeout=60):
            (cwd / "conv1_app").write_bytes(b"\x7fELF-v3")
            return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}

        mp.setattr(runner, "_exec", fake_compile_3)
        mp.setattr(
            runner.subprocess, "run",
            lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("plink not found")),
        )
        r_b3 = client.post(f"/api/projects/{pid}/build", json={"target": LIVE})
    assert r_b3.status_code == 503 and r_b3.json()["reason"] == "PUTTY_NOT_FOUND"
    b3_saved = projects.get_build(pid, "build-003")
    assert b3_saved["status"] == "deploy_failed" and b3_saved["error_reason"] == "PUTTY_NOT_FOUND"

    r_default_3 = _run(client, pid, 5, target=LIVE)
    assert r_default_3.status_code == 409
    assert r_default_3.json()["reason"] == "BUILD_NOT_READY"
    assert r_default_3.json()["build_id"] == "build-003"

    # After recovery and successful rebuild (build-004), default run selects build-004
    with monkeypatch.context() as mp:
        mp.setattr(runner, "qnx_env", lambda: {})
        mp.setattr(runner, "_plink_prefix", lambda extra="plink": [extra])

        def fake_exec_ok(stage, argv, *, env=None, cwd=None, timeout=60):
            if stage == "compile":
                (cwd / "conv1_app").write_bytes(b"\x7fELF-v4")
                return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}
            if stage == "deploy_verify":
                bin_sha = projects.get_build(pid, "build-004").get("binary_sha256")
                # compute sha directly from built file
                import hashlib
                h = hashlib.sha256((projects.project_dir(pid) / "builds" / "build-004" / "conv1_app").read_bytes()).hexdigest()
                return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": f"{h}  /tmp/x\n", "stderr": "", "ok": True, "seconds": 0}
            return {"stage": stage, "argv": argv, "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}

        mp.setattr(runner, "_exec", fake_exec_ok)
        r_b4 = client.post(f"/api/projects/{pid}/build", json={"target": LIVE})
        assert r_b4.status_code == 200 and r_b4.json()["status"] == "ready"
        assert r_b4.json()["build_id"] == "build-004"

        def ok_plink_b4(stage, remote, timeout=30):
            if stage == "preflight":
                return {
                    "stage": stage, "argv": ["plink"], "exit_code": 0,
                    "stdout": "PROBE_OK\nTOOL_LAB_INPUT=1\nTOOL_QPP=1\nTOOL_ADAPTOR=1\nAPP_BIN=1\nSVC_QPP=1\nSVC_ADAPTOR=1\n",
                    "stderr": "", "ok": True, "seconds": 0,
                }
            if stage == "publish_input":
                return {"stage": stage, "argv": ["plink"], "exit_code": 0, "stdout": "", "stderr": "", "ok": True, "seconds": 0}
            return {
                "stage": stage, "argv": ["plink"], "exit_code": 0,
                "stdout": json.dumps({
                    "ok": True, "run_id": "run-002", "build_id": "build-004",
                    "input_queue_depth": 5, "decision_target_speed_pct": 70,
                    "write_ok": True, "observed_target_speed_pct": "70",
                }) + "\n",
                "stderr": "", "ok": True, "seconds": 0,
            }

        mp.setattr(runner, "_plink", ok_plink_b4)
        mp.setattr(observe, "read_live_signals", lambda: {
            "connection": "CONNECTED", "observed_at": "t", "access_mode": "OBSERVE",
            "queue_depth": {"state": "VALID", "raw": "5", "value": 5, "path": observe.QUEUE_PATH},
            "target_speed_pct": {"state": "VALID", "raw": "70", "value": 70, "path": observe.SPEED_PATH},
        })
        r_after = _run(client, pid, 5, target=LIVE)
        assert r_after.status_code == 200
        assert r_after.json()["build_id"] == "build-004"
        assert r_after.json()["decision"]["target_speed_pct"] == 70


def test_windows_mixed_case_path_from_qnx_sdp_env_resolves_qcc(tmp_path, monkeypatch):
    """cmd.exe `set` prints mixed-case `Path=...` while os.environ holds uppercase `PATH`; qnx_env must overwrite PATH."""
    from app import runner
    import subprocess as sp

    sdp_script = tmp_path / "qnxsdp-env.bat"
    sdp_script.write_text("@echo off\n", encoding="utf-8")
    bin_dir = tmp_path / "qnxbin"
    bin_dir.mkdir()
    fake_qcc = bin_dir / ("qcc.exe" if runner.os.name == "nt" else "qcc")
    fake_qcc.write_text("binary", encoding="utf-8")
    if runner.os.name != "nt":
        fake_qcc.chmod(0o755)

    monkeypatch.setattr(runner, "_qnx_env", None)
    monkeypatch.setenv("QNX_SDP_ENV", str(sdp_script))
    monkeypatch.setenv("PATH", str(tmp_path / "empty_sys_path"))

    class FakeCompleted:
        stdout = f"Path={bin_dir}{runner.os.pathsep}{tmp_path / 'empty_sys_path'}\nQNX_HOST={tmp_path}\n"

    monkeypatch.setattr(runner.os, "name", "nt")
    monkeypatch.setattr(sp, "run", lambda *a, **kw: FakeCompleted())

    env = runner.qnx_env()
    path_keys = [k for k in env if k.lower() == "path"]
    assert path_keys == ["PATH"]
    assert str(bin_dir) in env["PATH"]
    resolved = runner._which("qcc", env)
    assert resolved.lower().endswith(("qcc.exe", "qcc")) and str(bin_dir).lower() in resolved.lower()

