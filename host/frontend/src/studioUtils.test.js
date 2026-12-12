import { describe, expect, it } from "vitest";
import {
  accessBadge,
  describeObservation,
  diffKinds,
  formatValue,
  locateFunction,
  makeGate,
  parseQueue,
  runsForTarget,
  saveStateLabel,
} from "./studioUtils.js";

const sig = (state, value = null) => ({ state, value, raw: value === null ? "" : String(value) });
const obs = (over = {}) => ({
  connection: "CONNECTED",
  last_observed_at: null,
  source_dirty: false,
  last_run_id: "run-002",
  run_attribution: { status: "RUN_CONFIRMED" },
  access_mode: { host: "OBSERVE", target: "OBSERVE" },
  signals: { queue_depth: sig("VALID", 4), target_speed_pct: sig("VALID", 30) },
  ...over,
});

describe("describeObservation", () => {
  it("shows a confirmed run", () => {
    expect(describeObservation(obs()).text).toBe("Queue 4 \u00b7 Target 30%");
  });
  it("keeps a real zero visible", () => {
    const o = obs({ signals: { queue_depth: sig("VALID", 0), target_speed_pct: sig("VALID", 0) } });
    expect(describeObservation(o).text).toBe("Queue 0 \u00b7 Target 0%");
  });
  it("waits for an unpublished input", () => {
    const o = obs({ signals: { queue_depth: sig("UNPUBLISHED"), target_speed_pct: sig("UNPUBLISHED") } });
    expect(describeObservation(o).text).toBe("Waiting for QueueDepth");
  });
  it("flags a changed source and an unconfirmed run", () => {
    expect(describeObservation(obs({ source_dirty: true })).text).toBe("Source changed \u00b7 Last run run-002");
    expect(describeObservation(obs({ run_attribution: { status: "OBSERVED_ONLY" } })).text).toBe(
      "Observed value \u00b7 Run unconfirmed",
    );
  });
  it("does not confirm an old run after reconnecting", () => {
    const o = obs({ run_attribution: { status: "RECONNECTED_UNVERIFIED" } });
    expect(describeObservation(o).text).toBe("Reconnected \u00b7 Run again to confirm");
  });
  it("separates the past from the present on disconnect", () => {
    const text = describeObservation(obs({ connection: "DISCONNECTED", last_observed_at: "12:00" })).text;
    expect(text).toBe("Disconnected \u00b7 Last observed at 12:00");
  });
});

describe("helpers", () => {
  it("formats values without turning missing into 0", () => {
    expect(formatValue(sig("VALID", 0))).toBe("0");
    expect(formatValue(sig("UNPUBLISHED"))).toBe("\u2014");
    expect(formatValue(sig("STALE"))).toBe("\u2014");
    expect(formatValue(undefined)).toBe("\u2014");
  });
  it("labels the read-only mode", () => {
    expect(accessBadge(obs())).toBe("OBSERVE \u00b7 Read only");
  });
  it("drops responses that belong to an older scope", () => {
    const gate = makeGate();
    const first = gate.next();
    const second = gate.next();
    expect(gate.isCurrent(first)).toBe(false);
    expect(gate.isCurrent(second)).toBe(true);
  });
  it("keeps LIVE and MOCK runs apart", () => {
    const runs = [{ run_id: "a", target: "LIVE_QNX" }, { run_id: "b", target: "MOCK_QNX" }];
    expect(runsForTarget(runs, "MOCK_QNX").map((r) => r.run_id)).toEqual(["b"]);
  });
  it("accepts only whole numbers 0..20", () => {
    expect(parseQueue("0")).toBe(0);
    expect(parseQueue(" 20 ")).toBe(20);
    for (const bad of ["21", "-1", "3.5", "abc", "", "007"]) expect(parseQueue(bad)).toBeNull();
  });
  it("classifies diff lines", () => {
    const kinds = diffKinds("--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n z\n").map((l) => l.kind);
    expect(kinds).toEqual(["hdr", "hdr", "hdr", "del", "add", "ctx"]);
  });
  it("finds the function lines", () => {
    const src = "int x;\nunsigned choose_speed_pct(unsigned q)\n{\n  return q;\n}\n";
    expect(locateFunction(src)).toEqual({ start: 2, end: 5 });
    expect(locateFunction("int main(){}")).toBeNull();
  });
  it("names the save state", () => {
    expect(saveStateLabel({ dirty: false, conflict: false })).toBe("Saved");
    expect(saveStateLabel({ dirty: true, conflict: false })).toBe("Unsaved");
    expect(saveStateLabel({ dirty: true, conflict: true })).toBe("External conflict");
  });
});
