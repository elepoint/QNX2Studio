import shutil
import sys

import pytest

from conftest import make_client

pytestmark = pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc required for MOCK_QNX")

SRC_A = """unsigned choose_speed_pct(unsigned queue_depth)
{
    const unsigned boost_at = 5u;
    if (queue_depth == 0u) {
        return 0u;
    }
    return queue_depth >= boost_at ? 70u : 30u;
}
"""
SRC_B = SRC_A.replace("5u", "3u")
MOCK = "MOCK_QNX"
EXPECT = {4: (30, 70), 2: (30, 30), 0: (0, 0), 3: (30, 70), 5: (70, 70), 6: (70, 70)}


def new_project(client, name="Lab"):
    return client.post("/api/projects", json={"display_name": name}).json()["project_id"]


def write_source(client, pid, text):
    sha = client.get(f"/api/projects/{pid}/source").json()["sha256"]
    r = client.put(f"/api/projects/{pid}/source", json={"content": text, "expected_sha256": sha})
    assert r.status_code == 200, r.text


def build(client, pid, target=MOCK):
    r = client.post(f"/api/projects/{pid}/build", json={"target": target})
    assert r.status_code == 200, r.text
    return r.json()


def run(client, pid, depth, target=MOCK, **extra):
    return client.post(f"/api/projects/{pid}/run",
                       json={"target": target, "publish_input": True, "queue_depth": depth, **extra})


def test_starter_is_rejected_before_build(runtime):
    client = make_client()
    pid = new_project(client)
    r = client.post(f"/api/projects/{pid}/build", json={"target": MOCK})
    assert r.status_code == 422
    body = r.json()
    assert body["reason"] == "INCOMPLETE_STARTER" and body["function"] == "choose_speed_pct"
    assert client.get(f"/api/projects/{pid}/builds").json() == []


def test_v03_v04_mock_a_then_b_matrix(runtime):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    a = build(client, pid)
    assert a["status"] == "ready" and a["build_id"] == "build-001" and len(a["binary_sha256"]) == 64
    assert a["commands"][0]["argv"][0].lower().endswith(("gcc", "gcc.exe")) and "-DQNX2STUDIO_MOCK_IO" in a["commands"][0]["argv"]
    write_source(client, pid, SRC_B)
    b = build(client, pid)
    assert b["build_id"] == "build-002" and b["binary_sha256"] != a["binary_sha256"]
    for depth, (want_a, want_b) in EXPECT.items():
        for build_rec, want in ((a, want_a), (b, want_b)):
            r = run(client, pid, depth, build_id=build_rec["build_id"])
            assert r.status_code == 200, r.text
            rec = r.json()
            assert rec["status"] == "ok" and rec["write_ok"] is True and rec["exit_code"] == 0
            assert rec["decision"]["target_speed_pct"] == want, (depth, build_rec["build_id"])
            assert rec["observed"]["target_speed_pct"]["value"] == want
            assert rec["observed"]["queue_depth"]["value"] == depth
            assert rec["value_attributed_to_run"] is True
            assert rec["target"] == MOCK and rec["build_id"] == build_rec["build_id"]
    runs = client.get(f"/api/projects/{pid}/runs").json()
    assert len(runs) == 12 and len({r["run_id"] for r in runs}) == 12


def test_v05_invalid_and_unpublished_inputs(runtime):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    build(client, pid)
    assert run(client, pid, -1).status_code == 400
    assert run(client, pid, 21).status_code == 400
    assert run(client, pid, "abc").status_code == 422
    assert run(client, pid, 3.5).status_code == 422
    assert run(client, pid, True).status_code == 422
    assert client.post(f"/api/projects/{pid}/run", json={"target": MOCK, "publish_input": True}).status_code == 400
    assert client.get(f"/api/projects/{pid}/runs").json() == []  # nothing recorded for rejected input

    from app import runner
    runner.reset_mock(pid)
    rec = client.post(f"/api/projects/{pid}/run", json={"target": MOCK, "publish_input": False}).json()
    assert rec["status"] == "failed" and rec["reason"] == "INPUT_UNPUBLISHED" and rec["write_ok"] is False
    assert rec["observed"]["queue_depth"]["state"] == "UNPUBLISHED"
    assert rec["observed"]["target_speed_pct"]["state"] == "UNPUBLISHED" and rec["value_attributed_to_run"] is False

    zero = run(client, pid, 0).json()  # a real 0 is a valid published value
    assert zero["status"] == "ok" and zero["observed"]["queue_depth"] == {
        "state": "VALID", "raw": "0", "value": 0, "path": "/dev/twin/Lab/Conv1/QueueDepth"}
    assert zero["observed"]["target_speed_pct"]["value"] == 0


def test_v06_compile_error_never_runs_old_binary(runtime):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    build(client, pid)
    assert run(client, pid, 4).json()["decision"]["target_speed_pct"] == 30
    write_source(client, pid, "unsigned choose_speed_pct(unsigned q) { return q +; }\n")
    bad = build(client, pid)
    assert bad["status"] == "compile_failed" and bad["failed_stage"] == "compile" and bad["binary_sha256"] is None
    assert "error" in bad["commands"][0]["stderr"]
    r = run(client, pid, 4)
    assert r.status_code == 409 and r.json()["reason"] == "BUILD_NOT_READY" and r.json()["build_id"] == bad["build_id"]
    assert run(client, pid, 4, build_id=bad["build_id"]).status_code == 409
    assert run(client, pid, 4, build_id="build-001").json()["status"] == "ok"  # explicit older build is allowed and named


def test_v06_write_failure_is_not_attributed(runtime):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    build(client, pid)
    assert run(client, pid, 4).json()["observed"]["target_speed_pct"]["value"] == 30
    write_source(client, pid, SRC_B)
    b = build(client, pid)
    from app import runner
    rec = runner.run(pid, MOCK, b["build_id"], True, 4, _out_path="/nonexistent_dir/out.txt")
    assert rec["status"] == "failed" and rec["error_stage"] == "output_write" and rec["reason"] == "WRITE_FAILED"
    assert rec["write_ok"] is False and rec["decision"]["target_speed_pct"] == 70
    assert rec["observed"]["target_speed_pct"]["value"] == 30  # stale value from the previous run
    assert rec["value_attributed_to_run"] is False


def test_v06_deploy_failure_blocks_run(runtime, monkeypatch):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    from app import runner

    def fake_exec(stage, argv, *, env=None, cwd=None, timeout=60):
        ok = stage != "deploy_copy"
        if stage == "compile":
            (cwd / "conv1_app").write_bytes(b"\x7fELF-fake")
        return {"stage": stage, "argv": argv, "exit_code": 0 if ok else 1, "stdout": "", "stderr": "" if ok else "refused",
                "ok": ok, "seconds": 0}

    monkeypatch.setattr(runner, "_exec", fake_exec)
    monkeypatch.setattr(runner, "qnx_env", lambda: {})
    monkeypatch.setattr(runner, "_plink_prefix", lambda extra="plink": [extra])
    rec = build(client, pid, "LIVE_QNX")
    assert rec["status"] == "deploy_failed" and rec["failed_stage"] == "deploy_copy"
    r = run(client, pid, 4, target="LIVE_QNX")
    assert r.status_code == 409 and r.json()["reason"] == "BUILD_NOT_READY"


def test_busy_and_target_validation(runtime):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    assert client.post(f"/api/projects/{pid}/build", json={"target": "REAL_PLANT"}).status_code == 400
    build(client, pid)
    assert run(client, pid, 4, target="LIVE_QNX").status_code == 409  # no LIVE build exists
    from app import runner
    assert runner._busy.acquire(blocking=False)
    try:
        assert run(client, pid, 4).status_code == 409
    finally:
        runner._busy.release()


def test_f4_unpublished_run_records_what_the_app_read_and_stays_checkable(runtime):
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    build(client, pid)
    from app import observe, projects
    io = observe.mock_io_dir(projects.project_dir(pid))
    (io / "queue_depth.txt").write_text("4\n", encoding="ascii")  # published by someone else
    rec = client.post(f"/api/projects/{pid}/run", json={"target": MOCK, "publish_input": False}).json()
    assert rec["status"] == "ok" and rec["input_published"] is False
    assert rec["input"]["queue_depth"] == 4 and rec["value_attributed_to_run"] is True

    def attribution():
        r = client.get("/api/observe/conv1", params={"project_id": pid, "target": MOCK}).json()
        return r["run_attribution"]["status"]

    assert attribution() == "RUN_CONFIRMED"
    (io / "queue_depth.txt").write_text("7\n", encoding="ascii")  # changed after the run
    assert attribution() == "OBSERVED_ONLY"


def test_f4_evidence_argv_hides_host_account_paths(runtime):
    from pathlib import Path
    from app import runner
    home = Path.home()
    argv = [str(home / "qnx800" / "host" / "qcc.exe"), "-Vgcc_ntox86_64", "main.c", "-o", "conv1_app"]
    assert runner._redact(argv) == ["qcc.exe", "-Vgcc_ntox86_64", "main.c", "-o", "conv1_app"]
    scp = [r"C:\Program Files\PuTTY\pscp.exe", "-batch", "-hostkey", "SHA256:abc/def=", "-pw", "secret",
           r"G:\QNX2Studio\.runtime\projects\p\builds\build-001\conv1_app", "qnxuser@127.0.0.1:/tmp/qnx2studio/p/build-001/conv1_app"]
    out = runner._redact(scp)
    assert out == ["pscp.exe", "-batch", "-hostkey", "SHA256:abc/def=", "-pw", "****", "conv1_app",
                   "qnxuser@127.0.0.1:/tmp/qnx2studio/p/build-001/conv1_app"]
    assert runner._redact(["plink", "-batch", "x@y", "chmod +x /tmp/a && ls -l /tmp/a"])[3] == "chmod +x /tmp/a && ls -l /tmp/a"
    assert runner._redact(["app", "--in", str(home / "x" / "queue_depth.txt")]) == ["app", "--in", "queue_depth.txt"]


def test_f3_app_rejects_an_unpaired_argument(runtime):
    import subprocess
    from app import projects
    client = make_client()
    pid = new_project(client)
    write_source(client, pid, SRC_A)
    folder = projects.project_dir(pid) / "builds" / build(client, pid)["build_id"]
    exe = next(folder.glob("conv1_app_mock*"))
    base = ["--run-id", "run-001", "--build-id", "build-001"]
    for extra in (["--extra"], ["--out"], ["--in", "x", "--out"]):
        assert subprocess.run([str(exe), *base, *extra], capture_output=True, timeout=10).returncode == 64