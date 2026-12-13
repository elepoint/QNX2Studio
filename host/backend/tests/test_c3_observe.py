import json

import httpx
import pytest

from conftest import make_client

Q = "/dev/twin/Lab/Conv1/QueueDepth"
S = "/dev/twin/Lab/Conv1/TargetSpeedPct"


def sig(path, value):
    return {"path": path, "signal": path.rsplit("/", 1)[-1], "value": value}


class FakeTarget:
    """Stand-in for qpp_adaptor: records every call so tests can prove nothing was forwarded."""

    def __init__(self, mode="OBSERVE", signals=None, up=True):
        self.mode, self.up = mode, up
        self.signals = signals if signals is not None else [sig(Q, "4"), sig(S, "30")]
        self.gets, self.posts = [], []

    def get(self, endpoint, timeout=2.0):
        self.gets.append(endpoint)
        if not self.up:
            raise httpx.ConnectError("down")
        if endpoint == "health":
            return {"status": "ok", "access_mode": self.mode}
        if endpoint == "signals":
            return {"mount": "/dev/twin", "access_mode": self.mode, "signals": self.signals}
        request = httpx.Request("GET", "http://x/api/" + endpoint)
        raise httpx.HTTPStatusError("503", request=request, response=httpx.Response(503, request=request))

    def post(self, endpoint, payload, timeout=3.0):
        self.posts.append((endpoint, payload))
        return 200, {"ok": True}


@pytest.fixture()
def env(runtime, monkeypatch):
    monkeypatch.delenv("QNX2STUDIO_ACCESS_MODE", raising=False)
    client = make_client()
    from app import observe
    pid = client.post("/api/projects", json={"display_name": "Obs"}).json()["project_id"]

    def attach(target):
        monkeypatch.setattr(observe, "adaptor_get", target.get)
        monkeypatch.setattr(observe, "adaptor_post", target.post)
        return target

    return client, pid, attach


def test_v07_observe_without_controller(env):
    client, pid, attach = env
    target = attach(FakeTarget())
    r = client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"})
    assert r.status_code == 200
    body = r.json()
    assert body["controller_status"] == "NOT_QUERIED"
    assert body["signals"]["queue_depth"]["value"] == 4 and body["signals"]["target_speed_pct"]["value"] == 30
    assert body["access_mode"] == {"host": "OBSERVE", "target": "OBSERVE"}
    text = json.dumps(body)
    assert "TRIP" not in text and "RESET" not in text
    assert "status" not in target.gets  # /api/status is never queried in OBSERVE
    assert body["run_attribution"]["status"] == "OBSERVED_ONLY"
    assert client.get("/api/demo/status").status_code == 409
    assert "status" not in target.gets


def test_v08_host_blocks_changes_before_target(env):
    client, pid, attach = env
    target = attach(FakeTarget())
    calls = [
        ("/api/control", {"device_path": "/dev/twin/Plant/Workcell01/CB1", "value": "RUN"}),
        ("/api/control", {"device_path": "/dev/twin/Plant/Workcell01/CB1", "value": "RUN", "expect_blocked": True}),
        ("/api/fault", {"action": "BREACH"}), ("/api/fault", {"action": "RESET"}),
        ("/api/stress", {"enabled": True}), ("/api/stress", {"enabled": False}),
        ("/api/control", {"garbage": 1}),  # malformed bodies are refused by the guard first
    ]
    for path, body in calls:
        r = client.post(path, json=body)
        assert r.status_code == 409 and r.json()["reason"] == "READ_ONLY_OBSERVE_MODE", (path, body, r.text)
    assert target.posts == [] and target.gets == []  # not even a health probe


def test_v08_mode_mismatch_and_forwarding(env, monkeypatch):
    client, pid, attach = env
    monkeypatch.setenv("QNX2STUDIO_ACCESS_MODE", "CONTROL")
    observe_target = attach(FakeTarget(mode="OBSERVE"))
    r = client.post("/api/stress", json={"enabled": True})
    assert r.status_code == 409 and r.json()["reason"] == "ACCESS_MODE_MISMATCH"
    assert r.json()["host_mode"] == "CONTROL" and r.json()["target_mode"] == "OBSERVE"
    assert observe_target.posts == []

    down = attach(FakeTarget(up=False))
    r = client.post("/api/fault", json={"action": "BREACH"})
    assert r.status_code == 409 and r.json()["target_mode"] == "UNKNOWN" and down.posts == []

    ok = attach(FakeTarget(mode="CONTROL"))
    r = client.post("/api/control", json={"device_path": "/dev/twin/Plant/Workcell01/CB1", "value": "STOP"})
    assert r.status_code == 200
    assert ok.posts == [("control", {"path": "/dev/twin/Plant/Workcell01/CB1", "value": "STOP"})]
    assert client.post("/api/control", json={"device_path": "../x", "value": "STOP"}).status_code == 422
    assert client.post("/api/control", json={"device_path": "/dev/twin/A", "value": "OFF"}).status_code == 422


def test_status_503_never_changes_mode(env, monkeypatch):
    client, pid, attach = env
    monkeypatch.setenv("QNX2STUDIO_ACCESS_MODE", "CONTROL")
    attach(FakeTarget(mode="CONTROL"))  # /api/status answers 503 in the fake
    assert client.get("/api/demo/status").status_code == 503
    assert client.get("/api/mode").json() == {"host_mode": "CONTROL", "live_target_mode": "CONTROL"}
    monkeypatch.setenv("QNX2STUDIO_ACCESS_MODE", "bogus")
    assert client.get("/api/mode").json()["host_mode"] == "OBSERVE"  # unknown value fails closed


def test_signal_states_and_no_substitution(env):
    client, pid, attach = env
    target = attach(FakeTarget(signals=[sig(Q, ""), sig("/dev/twin/Lab/Conv1/BeltSpeed", "7")]))
    body = client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()
    assert body["signals"]["queue_depth"]["state"] == "UNPUBLISHED"
    assert body["signals"]["target_speed_pct"]["state"] == "MISSING"  # BeltSpeed is never used instead
    assert body["signals"]["target_speed_pct"]["value"] is None
    target.signals = [sig(Q, "0"), sig(S, "0")]
    body = client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()
    assert body["signals"]["queue_depth"] == {"state": "VALID", "raw": "0", "value": 0, "path": Q}
    assert body["signals"]["target_speed_pct"]["value"] == 0
    target.signals = [sig(Q, "x7"), sig(S, "30")]
    assert client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()[
        "signals"]["queue_depth"]["state"] == "ERROR"


def test_disconnect_keeps_past_separate_from_present(env):
    client, pid, attach = env
    target = attach(FakeTarget())
    first = client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()
    target.up = False
    body = client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()
    sp = body["signals"]["target_speed_pct"]
    assert body["connection"] == "DISCONNECTED" and sp["state"] == "STALE" and sp["value"] is None
    assert sp["last_observed_raw"] == "30" and sp["last_observed_at"] == first["observed_at"]
    assert body["run_attribution"]["status"] == "DISCONNECTED"
    target.up = True
    assert client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()["connection"] == "CONNECTED"


def test_mock_observation_and_unknown_target(env):
    client, pid, attach = env
    body = client.get("/api/observe/conv1", params={"project_id": pid, "target": "MOCK_QNX"}).json()
    assert body["signals"]["queue_depth"]["state"] == "UNPUBLISHED" and body["access_mode"]["target"] == "OBSERVE"
    assert client.get("/api/observe/conv1", params={"project_id": pid, "target": "X"}).status_code == 400
    assert client.get("/api/observe/conv1", params={"project_id": "nope-00000000"}).status_code == 404


def test_reconnect_does_not_confirm_old_run(env, monkeypatch):
    client, pid, attach = env
    import time
    from app import projects
    monkeypatch.setattr(time, "strftime", lambda *_a: "2026-12-12T18:00:00+0900")  # one single second for everything
    target = attach(FakeTarget())
    source_sha = projects.read_source(pid)["sha256"]

    def fake_run(run_id):
        projects.save_run(pid, {
            "run_id": run_id, "project_id": pid, "build_id": "build-001", "target": "LIVE_QNX",
            "input": {"queue_depth": 4}, "decision": {"target_speed_pct": 30}, "write_ok": True,
            "value_attributed_to_run": True, "source_sha256": source_sha, "finished_at": time.strftime("%Y"), "status": "ok"})

    def attribution():
        return client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()["run_attribution"]

    fake_run("run-001")
    assert attribution()["status"] == "RUN_CONFIRMED"
    target.up = False
    assert attribution()["status"] == "DISCONNECTED"
    target.up = True
    assert attribution()["status"] == "RECONNECTED_UNVERIFIED"  # leftover value is not a new result
    assert attribution()["status"] == "RECONNECTED_UNVERIFIED"  # and polling again does not change that
    fake_run("run-002")  # same second as the disconnect and the reconnect
    assert attribution() == {"status": "RUN_CONFIRMED", "run_id": "run-002", "build_id": "build-001"}


def test_restart_cross_project_external_revert_and_mock_isolation(env):
    client, pid_a, attach = env
    target = attach(FakeTarget(signals=[sig(Q, "4"), sig(S, "30")]))
    from app import projects
    pid_b = client.post("/api/projects", json={"display_name": "Project B"}).json()["project_id"]

    def save_ok(pid, run_id):
        projects.save_run(pid, {
            "run_id": run_id, "project_id": pid, "build_id": "build-001", "target": "LIVE_QNX",
            "input": {"queue_depth": 4, "requested_queue_depth": 4, "app_queue_depth": 4, "input_match": True},
            "decision": {"target_speed_pct": 30}, "write_ok": True,
            "value_attributed_to_run": True, "source_sha256": projects.read_source(pid)["sha256"],
            "finished_at": "2026-12-13T10:00:00+0900", "status": "ok",
        })

    def attr(pid):
        return client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()["run_attribution"]

    # Project A ran -> B merely observes (OBSERVED_ONLY) -> A returns and still sees RUN_CONFIRMED
    save_ok(pid_a, "run-001")
    assert attr(pid_a)["status"] == "RUN_CONFIRMED"
    assert attr(pid_b)["status"] == "OBSERVED_ONLY"
    assert attr(pid_a)["status"] == "RUN_CONFIRMED"

    # Project B executes with same 4->30 on LIVE_QNX -> A loses attribution
    save_ok(pid_b, "run-001")
    assert attr(pid_b)["status"] == "RUN_CONFIRMED"
    assert attr(pid_a)["status"] == "OBSERVED_ONLY"

    # External signal changes, then reverts to original 4/30 -> must NOT auto-restore
    target.signals = [sig(Q, "9"), sig(S, "90")]
    assert attr(pid_b)["status"] == "OBSERVED_ONLY"
    target.signals = [sig(Q, "4"), sig(S, "30")]
    assert attr(pid_b)["status"] == "OBSERVED_ONLY"

    # Backend restart wipes in-memory attribution -> stored run alone never returns RUN_CONFIRMED
    save_ok(pid_a, "run-002")
    assert attr(pid_a)["status"] == "RUN_CONFIRMED"
    client2 = make_client()
    from app import observe as observe2
    target2 = FakeTarget(signals=[sig(Q, "4"), sig(S, "30")])
    observe2.adaptor_get = target2.get
    assert client2.get("/api/observe/conv1", params={"project_id": pid_a, "target": "LIVE_QNX"}).json()["run_attribution"]["status"] == "OBSERVED_ONLY"

    # MOCK_QNX stays isolated per project in the new session
    from app import projects as projects2
    for pid, q, s in ((pid_a, "4", "30"), (pid_b, "6", "70")):
        io = projects2.project_dir(pid) / "mock_io"
        io.mkdir(exist_ok=True)
        (io / "queue_depth.txt").write_text(f"{q}\n", encoding="ascii")
        (io / "target_speed_pct.txt").write_text(f"{s}\n", encoding="ascii")
        projects2.save_run(pid, {
            "run_id": "run-003", "project_id": pid, "build_id": "build-001", "target": "MOCK_QNX",
            "input": {"queue_depth": int(q), "app_queue_depth": int(q)},
            "decision": {"target_speed_pct": int(s)}, "write_ok": True,
            "value_attributed_to_run": True, "source_sha256": projects2.read_source(pid)["sha256"],
            "finished_at": "2026-12-13T10:00:00+0900", "status": "ok",
        })
    assert client2.get("/api/observe/conv1", params={"project_id": pid_a, "target": "MOCK_QNX"}).json()["run_attribution"]["status"] == "RUN_CONFIRMED"
    assert client2.get("/api/observe/conv1", params={"project_id": pid_b, "target": "MOCK_QNX"}).json()["run_attribution"]["status"] == "RUN_CONFIRMED"


def test_in_flight_observe_does_not_invalidate_newer_run(env, monkeypatch):
    client, pid, _attach = env
    from app import observe, projects

    def save_run(run_id, q, s):
        projects.save_run(pid, {
            "run_id": run_id, "project_id": pid, "build_id": "build-001", "target": "LIVE_QNX",
            "input": {"queue_depth": q, "requested_queue_depth": q, "app_queue_depth": q, "input_match": True},
            "decision": {"target_speed_pct": s}, "write_ok": True,
            "value_attributed_to_run": True, "source_sha256": projects.read_source(pid)["sha256"],
            "finished_at": "2026-12-13T10:00:00+0900", "status": "ok",
        })

    save_run("run-001", 4, 30)

    def racing_read():
        save_run("run-002", 9, 90)
        return {
            "connection": "CONNECTED", "observed_at": "t", "access_mode": "OBSERVE",
            "queue_depth": {"state": "VALID", "raw": "4", "value": 4, "path": observe.QUEUE_PATH},
            "target_speed_pct": {"state": "VALID", "raw": "30", "value": 30, "path": observe.SPEED_PATH},
        }

    monkeypatch.setattr(observe, "read_live_signals", racing_read)
    observe.observe_conv1(pid, "LIVE_QNX")
    monkeypatch.setattr(observe, "read_live_signals", lambda: {
        "connection": "CONNECTED", "observed_at": "t2", "access_mode": "OBSERVE",
        "queue_depth": {"state": "VALID", "raw": "9", "value": 9, "path": observe.QUEUE_PATH},
        "target_speed_pct": {"state": "VALID", "raw": "90", "value": 90, "path": observe.SPEED_PATH},
    })
    assert client.get("/api/observe/conv1", params={"project_id": pid, "target": "LIVE_QNX"}).json()["run_attribution"]["status"] == "RUN_CONFIRMED"
