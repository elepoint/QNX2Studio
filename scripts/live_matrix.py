"""Drive the workbench API through the Create -> A -> B (-> extended) lab and print an evidence table.

Usage (backend must be running on :8000):
    python scripts/live_matrix.py --target LIVE_QNX --phases ab,extended --name EvidenceRun
Writes JSON evidence to .runtime/evidence/<name>-<target>.json (not tracked by git).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (ROOT / "templates" / "conveyor_conv1" / "control_example_a.c").read_text(encoding="utf-8")
B_SRC = EXAMPLE.replace("boost_at = 5u", "boost_at = 3u")
APPLIED_SRC = EXAMPLE.replace("boost_at = 5u", "boost_at = 7u")
EXTRA_SRC = APPLIED_SRC.replace(
    "    return queue_depth >= boost_at ? 70u : 30u;",
    "    if (queue_depth >= 12u) {\n        return 90u;\n    }\n    return queue_depth >= boost_at ? 70u : 30u;")
EXPECT = {
    "A": ({4: 30, 2: 30, 0: 0, 3: 30, 5: 70, 6: 70}, EXAMPLE),
    "B": ({4: 70, 2: 30, 0: 0, 3: 70, 5: 70, 6: 70}, B_SRC),
    "APPLIED": ({6: 30, 7: 70, 8: 70}, APPLIED_SRC),
    "EXTRA": ({11: 70, 12: 90, 13: 90, 0: 0, 4: 30}, EXTRA_SRC),
}
PHASES = {"ab": ("A", "B"), "extended": ("APPLIED", "EXTRA")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--target", default="LIVE_QNX", choices=["LIVE_QNX", "MOCK_QNX"])
    parser.add_argument("--phases", default="ab")
    parser.add_argument("--name", default="Evidence run")
    args = parser.parse_args()
    client = httpx.Client(base_url=args.api, timeout=180, trust_env=False)

    def call(method: str, path: str, body=None) -> dict:
        response = client.request(method, path, json=body)
        data = response.json()
        if response.status_code >= 400:
            raise SystemExit(f"{method} {path} -> {response.status_code} {data}")
        return data

    project = call("POST", "/api/projects", {"display_name": args.name})
    pid = project["project_id"]
    print(f"project_id={pid} target={args.target}")
    rows, builds, failures = [], {}, 0
    for phase in args.phases.split(","):
        for version in PHASES[phase]:
            expected, source = EXPECT[version]
            current = call("GET", f"/api/projects/{pid}/source")
            call("PUT", f"/api/projects/{pid}/source",
                 {"content": source, "expected_sha256": current["sha256"]})
            build = call("POST", f"/api/projects/{pid}/build", {"target": args.target})
            builds[version] = build
            print(f"[{version}] {build['build_id']} status={build['status']} binary_sha256={build['binary_sha256']}")
            if build["status"] != "ready":
                failures += 1
                continue
            for depth, want in expected.items():
                run = call("POST", f"/api/projects/{pid}/run",
                           {"target": args.target, "build_id": build["build_id"],
                            "publish_input": True, "queue_depth": depth})
                got = run["observed"]["target_speed_pct"]
                verdict = ("PASS" if run["status"] == "ok" and run["decision"]["target_speed_pct"] == want
                           and got["value"] == want and run["observed"]["queue_depth"]["value"] == depth
                           and run["value_attributed_to_run"] else "FAIL")
                failures += verdict != "PASS"
                rows.append({"version": version, "input": depth, "expected": want, "run_id": run["run_id"],
                             "build_id": build["build_id"], "decision": run["decision"]["target_speed_pct"],
                             "write_ok": run["write_ok"], "qpp_queue": run["observed"]["queue_depth"]["raw"],
                             "qpp_target": got["raw"], "verdict": verdict})
                print(f"  {version} in={depth:>2} want={want:>2} got={got['raw']!s:>3} run={run['run_id']} "
                      f"write_ok={run['write_ok']} {verdict}")
    evidence = ROOT / ".runtime" / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    out = evidence / f"{pid}-{args.target}.json"
    out.write_text(json.dumps({"project_id": pid, "target": args.target, "builds": builds, "rows": rows}, indent=2),
                   encoding="utf-8")
    print(f"evidence: {out}\nfailures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
