"""V13: isolated regression of the original CB1 CONTROL path (request versus report, blocked RUN, RESET).

Prerequisites: guest started with `scripts/guest_services.ps1 -Profile control` and the host API started
with QNX2STUDIO_ACCESS_MODE=CONTROL. Usage: python scripts/verify_v13_control.py [--api http://127.0.0.1:8001]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "host" / "backend"))
from app.cad_dxf import parse_dxf  # noqa: E402

CB1 = "/dev/twin/Plant/Workcell01/CB1"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8001")
    api = parser.parse_args().api
    client = httpx.Client(base_url=api, timeout=15, trust_env=False)
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        results.append((name, ok, detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")

    def cb1() -> dict:
        for _ in range(40):  # the guest applies writes asynchronously; poll briefly
            response = client.get("/api/demo/status")
            if response.status_code == 200:
                rows = {d["device_path"]: d for d in response.json()["devices"]}
                if CB1 in rows:
                    return {**rows[CB1], "safety_state": response.json()["safety_state"]}
            time.sleep(0.1)
        return {}

    def settle(**want) -> dict:
        row = {}
        for _ in range(40):
            row = cb1()
            if all(row.get(k) == v for k, v in want.items()):
                break
            time.sleep(0.1)
        return row

    labels = [row["cad_label"] for row in parse_dxf(ROOT / "assets" / "drawings" / "robotic_workcell.dxf")["labels"]]
    check("drawing has CB1", "CB1" in labels, f"labels={labels}")
    mode = client.get("/api/mode").json()
    check("host and target in CONTROL", mode == {"host_mode": "CONTROL", "live_target_mode": "CONTROL"}, str(mode))

    client.post("/api/fault", json={"action": "RESET"})
    row = settle(safety_state="RUN")
    check("baseline RUN", row.get("safety_state") == "RUN", f"state={row.get('state')} req={row.get('control_req')}")

    r = client.post("/api/control", json={"device_path": CB1, "value": "STOP"})
    row = settle(state="STOP", control_req="STOP")
    check("STOP request / STOP report", r.status_code == 200 and (row.get("control_req"), row.get("state")) == ("STOP", "STOP"),
          f"http={r.status_code} request={row.get('control_req')} report={row.get('state')}")

    r = client.post("/api/fault", json={"action": "BREACH"})
    row = settle(state="TRIP")
    check("STOP request / TRIP report after BREACH", r.status_code == 200 and (row.get("control_req"), row.get("state")) == ("STOP", "TRIP"),
          f"http={r.status_code} safety={row.get('safety_state')} request={row.get('control_req')} report={row.get('state')}")

    r = client.post("/api/control", json={"device_path": CB1, "value": "RUN", "expect_blocked": True})
    body = r.json()
    row = settle(control_req="RUN", state="TRIP")
    check("Test Blocked RUN -> 409 TRIP_LATCHED, RUN / TRIP",
          r.status_code == 409 and body.get("reason") == "TRIP_LATCHED" and (row.get("control_req"), row.get("state")) == ("RUN", "TRIP"),
          f"http={r.status_code} reason={body.get('reason')} request={row.get('control_req')} report={row.get('state')}")

    r = client.post("/api/fault", json={"action": "RESET"})
    row = settle(safety_state="RUN", state="RUN")
    check("RESET restores RUN", r.status_code == 200 and row.get("state") == "RUN" and row.get("safety_state") == "RUN",
          f"http={r.status_code} safety={row.get('safety_state')} report={row.get('state')}")

    on = client.post("/api/stress", json={"enabled": True})
    time.sleep(0.5)
    stat_on = client.get("/api/demo/status").json().get("cpu_stress")
    off = client.post("/api/stress", json={"enabled": False})
    time.sleep(0.5)
    stat_off = client.get("/api/demo/status").json().get("cpu_stress")
    check("CPU stress on/off preserved", on.status_code == 200 and off.status_code == 200 and stat_on is True and stat_off is False,
          f"on={on.status_code}/{stat_on} off={off.status_code}/{stat_off}")

    failed = [name for name, ok, _ in results if not ok]
    print(f"\nV13 result: {'PASS' if not failed else 'FAIL ' + ', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
