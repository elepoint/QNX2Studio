import json
import shutil

import ezdxf
import pytest

from conftest import make_client

pytestmark = pytest.mark.skipif(shutil.which("gcc") is None, reason="host gcc required for MOCK_QNX")

MOCK, LIVE = "MOCK_QNX", "LIVE_QNX"
BASE = """unsigned choose_speed_pct(unsigned queue_depth)
{
    const unsigned boost_at = BOOST;
    if (queue_depth == 0u) {
        return 0u;
    }
    return queue_depth >= boost_at ? 70u : 30u;
}
"""
NINETY = BASE.replace("    return queue_depth >= boost_at", "    if (queue_depth >= 12u) {\n        return 90u;\n    }\n    return queue_depth >= boost_at")


def src(boost, ninety=False):
    return (NINETY if ninety else BASE).replace("BOOST", f"{boost}u")


class Lab:
    def __init__(self, client, name="Lab"):
        self.c = client
        self.pid = client.post("/api/projects", json={"display_name": name}).json()["project_id"]

    def source(self, text):
        sha = self.c.get(f"/api/projects/{self.pid}/source").json()["sha256"]
        assert self.c.put(f"/api/projects/{self.pid}/source", json={"content": text, "expected_sha256": sha}).status_code == 200

    def build(self, text):
        self.source(text)
        b = self.c.post(f"/api/projects/{self.pid}/build", json={"target": MOCK}).json()
        assert b["status"] == "ready", b
        return b["build_id"]

    def run(self, depth, build_id):
        r = self.c.post(f"/api/projects/{self.pid}/run", json={"target": MOCK, "build_id": build_id, "queue_depth": depth})
        assert r.status_code == 200, r.text
        return r.json()

    def explain(self, run_id=None, target=MOCK):
        params = {"target": target, **({"run_id": run_id} if run_id else {})}
        r = self.c.get(f"/api/projects/{self.pid}/explain", params=params)
        assert r.status_code == 200, r.text
        return r.json()


def step(body, key):
    return next(s for s in body["steps"] if s["key"] == key)


def test_v09_drawing_binds_exact_labels_and_reports_missing(runtime):
    client = make_client()
    lab = Lab(client)
    body = client.get(f"/api/projects/{lab.pid}/drawing").json()
    found = {b["label"]: b for b in body["binding"]}
    assert all(b["found"] for b in found.values())
    assert found["QueueDepth"]["path"] == "/dev/twin/Lab/Conv1/QueueDepth"
    assert found["TargetSpeedPct"]["path"] == "/dev/twin/Lab/Conv1/TargetSpeedPct"
    assert len(body["entities"]) > 10 and body["bounds"]["max_x"] == 800.0

    from app import projects
    doc = ezdxf.new("R2010")  # a drawing that lacks the output label
    doc.modelspace().add_text("Conv1", dxfattribs={"insert": (10, 10), "height": 5})
    doc.modelspace().add_text("QueueDepth", dxfattribs={"insert": (10, 30), "height": 5})
    (projects.project_dir(lab.pid) / "assets").mkdir(exist_ok=True)
    doc.saveas(projects.project_dir(lab.pid) / "assets" / "workcell.dxf")
    again = {b["label"]: b for b in client.get(f"/api/projects/{lab.pid}/drawing").json()["binding"]}
    assert again["TargetSpeedPct"]["found"] is False and again["TargetSpeedPct"]["x"] is None


def test_v11_keyless_four_steps_and_runs_survive_restart(runtime, monkeypatch):
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    client = make_client()
    lab = Lab(client)
    a = lab.build(src(5))
    ra = lab.run(4, a)
    body = lab.explain(ra["run_id"])
    assert [s["key"] for s in body["steps"]] == ["read", "ran", "wrote", "next"]
    assert "QueueDepth 4" in step(body, "read")["text"]
    ran = step(body, "ran")
    assert ran["function"]["text"].startswith("unsigned choose_speed_pct") and "boost_at = 5u" in ran["function"]["text"]
    assert ran["binary_sha256"] == ra["binary_sha256"] and ran["source_changed_since_run"] is False
    wrote = step(body, "wrote")
    assert wrote["decision_target_speed_pct"] == 30 and wrote["write_ok"] is True and wrote["verdict"] == "CONFIRMED"
    assert 4 in step(body, "next")["inputs"] and 5 in step(body, "next")["inputs"]

    b = lab.build(src(3))
    rb = lab.run(4, b)
    client2 = make_client()  # restart
    cmp_ = client2.get(f"/api/projects/{lab.pid}/compare", params={"run_a": ra["run_id"], "run_b": rb["run_id"]}).json()
    assert cmp_["same_input"] is True and cmp_["decision_changed"] is True
    assert (cmp_["a"]["decision"], cmp_["b"]["decision"]) == (30, 70)
    assert "-    const unsigned boost_at = 5u;" in cmp_["diff"] and "+    const unsigned boost_at = 3u;" in cmp_["diff"]
    assert cmp_["a"]["binary_sha256"] != cmp_["b"]["binary_sha256"]
    # editor now holds B while run A is explained: the banner flag must be set and A's text must stay A's
    lab.source(src(3))
    explained_a = lab.explain(ra["run_id"])
    assert step(explained_a, "ran")["source_changed_since_run"] is True
    assert "boost_at = 5u" in step(explained_a, "ran")["function"]["text"]


def test_v12_new_rules_are_explained_from_their_own_source(runtime):
    client = make_client()
    lab = Lab(client)
    seven = lab.build(src(7))
    for depth, want in ((6, 30), (7, 70), (8, 70)):
        assert lab.run(depth, seven)["decision"]["target_speed_pct"] == want
    extra = lab.build(src(7, ninety=True))
    wants = {11: 70, 12: 90, 13: 90, 0: 0, 4: 30}
    runs = {d: lab.run(d, extra) for d in wants}
    assert {d: r["decision"]["target_speed_pct"] for d, r in runs.items()} == wants
    body = lab.explain(runs[12]["run_id"])
    text = json.dumps(body)
    wrote = step(body, "wrote")
    assert wrote["decision_target_speed_pct"] == 90 and wrote["verdict"] == "CONFIRMED"
    assert "return 90u" in step(body, "ran")["function"]["text"]
    assert "maximum" not in text.lower() and "max is" not in text.lower() and "at most 70" not in text.lower()
    nxt = step(body, "next")
    assert {6, 7, 8, 11, 12, 13} <= set(nxt["inputs"]) and 90 in nxt["values_in_source"]


def test_explain_without_run_and_with_failed_write(runtime, monkeypatch):
    client = make_client()
    lab = Lab(client)
    none = lab.explain()
    assert none["mode"] == "OBSERVED_ONLY" and none["headline"] == "Observed value - run unconfirmed"
    assert "unconfirmed" in step(none, "ran")["text"]

    b = lab.build(src(5))
    from app import runner
    failed = runner.run(lab.pid, MOCK, b, True, 4, _out_path="/nonexistent_dir/out.txt")
    body = lab.explain(failed["run_id"])
    wrote = step(body, "wrote")
    assert wrote["verdict"] == "NOT_WRITTEN" and "nothing was written" in wrote["text"]

    import httpx
    from app import observe

    def down(*_a, **_k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(observe, "adaptor_get", down)
    unpub = lab.explain(target=LIVE)  # no LIVE runs and the target is unreachable
    assert unpub["mode"] == "OBSERVED_ONLY" and "Disconnected" in step(unpub, "read")["text"]


def test_compare_refuses_live_with_mock_and_validates(runtime):
    client = make_client()
    lab = Lab(client)
    b = lab.build(src(5))
    mock_run = lab.run(4, b)
    from app import projects
    live_run = {**mock_run, "run_id": "run-099", "target": LIVE}
    projects.save_run(lab.pid, live_run)
    r = client.get(f"/api/projects/{lab.pid}/compare", params={"run_a": mock_run["run_id"], "run_b": "run-099"})
    assert r.status_code == 400 and r.json()["reason"] == "CANNOT_MIX_LIVE_AND_MOCK_RUNS"
    assert client.get(f"/api/projects/{lab.pid}/compare", params={"run_a": "run-001", "run_b": "../x"}).status_code == 400
    assert client.get(f"/api/projects/{lab.pid}/explain", params={"target": LIVE, "run_id": mock_run["run_id"]}).status_code == 400


class FakeLive:
    """Mutable stand-in for the LIVE_QNX adaptor signals."""

    def __init__(self):
        self.up, self.q, self.s = True, "4", "30"

    def get(self, endpoint, timeout=2.0):
        import httpx
        from app import observe
        if not self.up:
            raise httpx.ConnectError("down")
        return {"access_mode": "OBSERVE", "signals": [{"path": observe.QUEUE_PATH, "value": self.q},
                                                      {"path": observe.SPEED_PATH, "value": self.s}]}


def live_lab(client, monkeypatch):
    """A project that already has a past LIVE_QNX run; returns (lab, fake target, add_live_run)."""
    from app import observe, projects
    fake = FakeLive()
    monkeypatch.setattr(observe, "adaptor_get", fake.get)
    lab = Lab(client)
    template = lab.run(4, lab.build(src(5)))

    def add_live_run():
        run_id = f"run-{len(projects.list_runs(lab.pid)) + 1:03d}"
        projects.save_run(lab.pid, {**template, "run_id": run_id, "target": LIVE, "input": {"queue_depth": 4},
                                    "decision": {"target_speed_pct": 30}, "value_attributed_to_run": True})
        return run_id

    return lab, fake, add_live_run


def attribution(client, pid):
    return client.get("/api/observe/conv1", params={"project_id": pid, "target": LIVE}).json()["run_attribution"]["status"]


def test_f1_default_run_needs_confirmed_attribution(runtime, monkeypatch):
    client = make_client()
    lab, live, add = live_lab(client, monkeypatch)
    first = add()

    def unconfirmed(status):
        assert attribution(client, lab.pid) == status
        body = lab.explain(target=LIVE)
        assert body["mode"] == "OBSERVED_ONLY" and body["run_id"] is None

    assert attribution(client, lab.pid) == "RUN_CONFIRMED"
    assert lab.explain(target=LIVE)["run_id"] == first
    live.up = False
    unconfirmed("DISCONNECTED")
    live.up = True
    unconfirmed("RECONNECTED_UNVERIFIED")
    assert lab.explain(first, target=LIVE)["mode"] == "RUN_EVIDENCE"  # an explicit choice is still honoured
    second = add()
    assert lab.explain(target=LIVE)["run_id"] == second
    live.s = "99"
    unconfirmed("OBSERVED_ONLY")
    live.s, live.q = "30", "7"
    unconfirmed("OBSERVED_ONLY")
    live.q, live.s = "4", ""
    unconfirmed("WAITING")
    assert lab.explain(second, target=LIVE)["run_id"] == second


def test_failure_explain_mismatch_legacy_and_compare_fields(runtime, monkeypatch):
    client = make_client()
    lab = Lab(client)
    b1 = lab.build("unsigned choose_speed_pct(unsigned q) { return q * 10u; }\n")
    ok_10 = lab.run(10, b1)
    fail_11 = lab.run(11, b1)  # exit 4 OUTPUT_OUT_OF_RANGE, QPP keeps 100
    body4 = lab.explain(fail_11["run_id"])
    wrote4 = step(body4, "wrote")
    assert body4["exit_code"] == 4 and body4["reason"] == "OUTPUT_OUT_OF_RANGE"
    assert wrote4["verdict"] == "NOT_WRITTEN"
    assert "it changed after this run" not in json.dumps(body4).lower()
    assert "range check" in wrote4["text"].lower() and "exit 4" in wrote4["text"]

    # After writing 90, re-explaining exit-4 run must still never claim "it changed after this run"
    lab.run(9, b1)
    body4_later = lab.explain(fail_11["run_id"])
    assert "it changed after this run" not in json.dumps(body4_later).lower()
    assert "wrote nothing" in (step(body4_later, "wrote")["current_value_note"] or "")

    # exit 5 WRITE_FAILED explanation differs from exit 4
    from app import projects, runner
    fail_5 = runner.run(lab.pid, MOCK, b1, True, 9, _out_path="/nonexistent_dir/out.txt")
    body5 = lab.explain(fail_5["run_id"])
    assert body5["exit_code"] == 5 and "failed" in step(body5, "wrote")["text"].lower()
    assert "range check" not in step(body5, "wrote")["text"].lower()

    # INPUT_PUBLISH_FAILED must not say the app read the input
    projects.save_run(lab.pid, {
        **ok_10, "run_id": "run-090", "status": "failed", "error_stage": "publish_input",
        "reason": "INPUT_PUBLISH_FAILED", "exit_code": 3, "input_published": False, "write_ok": False,
        "value_attributed_to_run": False, "decision": {"target_speed_pct": None},
        "input": {"queue_depth": 5, "requested_queue_depth": 5, "app_queue_depth": None, "input_match": None},
    })
    pub_body = lab.explain("run-090")
    assert "did not read an input" in step(pub_body, "read")["text"]

    # Astra #1-A mismatch + legacy unconfirmed app input in compare
    b2 = lab.build("unsigned choose_speed_pct(unsigned q) { return q >= 10u ? 100u : q * 10u; }\n")
    ok_11 = lab.run(11, b2)
    projects.save_run(lab.pid, {
        **ok_11, "run_id": "run-091", "status": "failed", "error_stage": "input_read",
        "reason": "INPUT_MISMATCH", "write_ok": True, "value_attributed_to_run": False,
        "input": {"queue_depth": 10, "requested_queue_depth": 11, "app_queue_depth": 10, "input_match": False},
    })
    mis_body = lab.explain("run-091")
    assert "Requested QueueDepth 11" in step(mis_body, "read")["text"]
    assert "QueueDepth 10" in step(mis_body, "read")["text"]
    cmp_mis = client.get(f"/api/projects/{lab.pid}/compare", params={"run_a": "run-091", "run_b": ok_11["run_id"]}).json()
    assert cmp_mis["same_input"] is False and cmp_mis["a"]["input_match"] is False

    # Compare includes exit_code, reason, error_stage, attribution_note
    cmp_ab = client.get(f"/api/projects/{lab.pid}/compare", params={"run_a": fail_11["run_id"], "run_b": ok_11["run_id"]}).json()
    assert cmp_ab["same_input"] is True
    assert cmp_ab["a"]["exit_code"] == 4 and cmp_ab["a"]["reason"] == "OUTPUT_OUT_OF_RANGE"
    assert "write skipped" in cmp_ab["a"]["attribution_note"]
    assert cmp_ab["b"]["exit_code"] == 0 and cmp_ab["b"]["attribution_note"] == "Attributed to run"

    # Legacy run without app_queue_depth is never guessed in compare
    projects.save_run(lab.pid, {
        **ok_11, "run_id": "run-092", "input_published": True, "input": {"queue_depth": 11}, "app_output": {"ok": True},
    })
    cmp_leg = client.get(f"/api/projects/{lab.pid}/compare", params={"run_a": "run-092", "run_b": ok_11["run_id"]}).json()
    assert cmp_leg["a"]["app_input"] is None and cmp_leg["same_input"] is False


def test_explain_labels_mock_files_vs_qpp_by_target(runtime, monkeypatch):
    client = make_client()
    lab = Lab(client)
    b = lab.build("unsigned choose_speed_pct(unsigned q) { return q * 10u; }\n")
    ok_mock = lab.run(10, b)
    fail_mock = lab.run(11, b)

    mock_ex = lab.explain(fail_mock["run_id"], target=MOCK)
    mock_dump = json.dumps(mock_ex)
    assert "Mock file" in mock_dump
    assert "mock_io/queue_depth.txt" in mock_dump
    assert "QPP" not in mock_dump
    assert step(mock_ex, "read")["published_by"] == "mock_io/queue_depth.txt"

    mock_obs = lab.explain(target=MOCK)
    if mock_obs["mode"] == "OBSERVED_ONLY":
        assert "QPP" not in json.dumps(mock_obs)

    from app import observe, projects
    fake = FakeLive()
    fake.q, fake.s = "11", "100"
    monkeypatch.setattr(observe, "adaptor_get", fake.get)
    projects.save_run(lab.pid, {**ok_mock, "run_id": "run-098", "target": LIVE})
    projects.save_run(lab.pid, {**fail_mock, "run_id": "run-099", "target": LIVE})
    live_ex = lab.explain("run-099", target=LIVE)
    assert "QPP currently shows 100" in (step(live_ex, "wrote")["current_value_note"] or "")
    assert "QPP re-read" in step(live_ex, "read")["text"]
    assert step(live_ex, "read")["published_by"] == "lab_input tool"