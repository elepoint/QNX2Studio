import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import * as utils from "./studioUtils.js";
import {
  TARGETS, accessBadge, canSendTutorQuestion, describeObservation, describeSignalSource,
  diffKinds, formatCompareInput, formatValue, locateFunction, makeGate, parseQueue,
  runsForTarget, saveStateLabel,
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

describe("phase 2 helpers and UI guards", () => {
  it("never claims your QNX app wrote unconfirmed, disconnected, unpublished, or stale signals", () => {
    expect(describeSignalSource(obs({ connection: "DISCONNECTED" }), "target_speed_pct")).toBe("\u2014");
    expect(describeSignalSource(obs({ signals: { queue_depth: sig("UNPUBLISHED"), target_speed_pct: sig("UNPUBLISHED") } }), "queue_depth")).toBe("\u2014");
    expect(describeSignalSource(obs({ signals: { queue_depth: sig("STALE"), target_speed_pct: sig("STALE") } }), "target_speed_pct")).toBe("\u2014");
    expect(describeSignalSource(obs({ run_attribution: { status: "OBSERVED_ONLY", run_id: null } }), "target_speed_pct")).toBe("Prior or external value");
    expect(describeSignalSource(obs({ run_attribution: { status: "OBSERVED_ONLY", run_id: null } }), "queue_depth")).toBe("Source unconfirmed");
    expect(describeSignalSource(obs({ run_attribution: { status: "RECONNECTED_UNVERIFIED", run_id: null } }), "target_speed_pct")).toBe("Source unconfirmed");

    const confirmed = obs({ run_attribution: { status: "RUN_CONFIRMED", run_id: "run-005" } });
    expect(describeSignalSource(confirmed, "target_speed_pct", { run_id: "run-005", input_published: true })).toBe("Matches run-005");
    expect(describeSignalSource(confirmed, "queue_depth", { run_id: "run-005", input_published: true })).toBe("Matches run-005");
    expect(describeSignalSource(confirmed, "queue_depth", { run_id: "run-005", input_published: false })).toBe("Prior or external value");
  });

  it("blocks tutor Enter and Ask identically when no key is configured", () => {
    expect(canSendTutorQuestion({ busy: false, question: "Why?", consent: true, configured: false })).toBe(false);
    expect(canSendTutorQuestion({ busy: false, question: "Why?", consent: false, configured: true })).toBe(false);
    expect(canSendTutorQuestion({ busy: false, question: "   ", consent: true, configured: true })).toBe(false);
    expect(canSendTutorQuestion({ busy: true, question: "Why?", consent: true, configured: true })).toBe(false);
    expect(canSendTutorQuestion({ busy: false, question: "Why?", consent: true, configured: true })).toBe(true);
  });

  it("formats comparison inputs with requested vs app confirmation status", () => {
    expect(formatCompareInput({ requested_input: 11, app_input: 11, input_match: true })).toBe("11 (confirmed)");
    expect(formatCompareInput({ requested_input: 11, app_input: 10, input_match: false })).toBe("req 11 / app 10 (mismatch)");
    expect(formatCompareInput({ requested_input: 11, app_input: null, input_match: null })).toBe("req 11 / app unconfirmed");
    expect(formatCompareInput({ requested_input: null, app_input: 4, input_match: null })).toBe("4 (app read, not published)");
  });

  it("keeps tutor and status chips readable across dark and light surfaces", () => {
    const css = fs.readFileSync(path.resolve(__dirname, "styles.css"), "utf8");
    expect(css).toMatch(/\.chip\s*\{\s*background:\s*#162b44;\s*color:\s*white/);
    expect(css).toMatch(/\.chip\.ok,\s*\.tone-ok\s*\{\s*color:\s*var\(--good\);\s*background:\s*#e1f5ee\s*\}/);
    expect(css).toMatch(/\.chip\.muted,\s*\.tone-muted\s*\{\s*color:\s*var\(--subtle\);\s*background:\s*#edf2f8\s*\}/);
  });
});

describe("candidate A stabilization helpers", () => {
  it("m-03: distinguishes unpublished, unconfirmed, and explicitly published QueueDepth when linkedRun is missing", () => {
    const confirmedUnpub = obs({
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-005", input_published: false },
    });
    expect(describeSignalSource(confirmedUnpub, "queue_depth", null)).toBe("Prior or external value");

    const confirmedMissingFlag = obs({
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-005" },
    });
    expect(describeSignalSource(confirmedMissingFlag, "queue_depth", null)).toBe("Source unconfirmed");

    const confirmedPubZero = obs({
      signals: { queue_depth: sig("VALID", 0), target_speed_pct: sig("VALID", 0) },
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-005", input_published: true },
    });
    expect(describeSignalSource(confirmedPubZero, "queue_depth", null)).toBe("Matches run-005");
  });

  it("M-07: builds disconnected observation preserving last_observed_at and valid 0", () => {
    expect(typeof utils.buildDisconnectedObservation).toBe("function");
    const prev = obs({
      observed_at: "2026-12-13T17:10:00+0900",
      signals: { queue_depth: sig("VALID", 0), target_speed_pct: sig("VALID", 30) },
    });
    const next = utils.buildDisconnectedObservation(prev, "proj-a", "LIVE_QNX");
    expect(next.connection).toBe("HOST_UNREACHABLE");
    expect(next.observed_at).toBeNull();
    expect(next.last_observed_at).toBe("2026-12-13T17:10:00+0900");
    expect(next.run_attribution).toEqual({ status: "DISCONNECTED", run_id: null });
    expect(next.signals.queue_depth.state).toBe("STALE");
    expect(next.signals.queue_depth.value).toBeNull();
    expect(next.signals.queue_depth.last_observed_raw).toBe("0");

    const secondFail = utils.buildDisconnectedObservation(next, "proj-a", "LIVE_QNX");
    expect(secondFail.last_observed_at).toBe("2026-12-13T17:10:00+0900");
    expect(secondFail.signals.queue_depth.last_observed_raw).toBe("0");

    const noPrev = utils.buildDisconnectedObservation(null, "proj-a", "LIVE_QNX");
    expect(noPrev.signals.queue_depth.state).toBe("ERROR");
  });

  it("M-07 & M-02: updates/hides currentValueNoteForStep and observedNowText live", () => {
    expect(typeof utils.currentValueNoteForStep).toBe("function");
    expect(typeof utils.observedNowText).toBe("function");
    expect(typeof utils.formatWriteStatus).toBe("function");
    expect(typeof utils.buildRefreshingObservation).toBe("function");

    const stepNotWritten = { verdict: "NOT_WRITTEN", write_ok: false, decision_target_speed_pct: 110 };
    const conn100Live = obs({ target: "LIVE_QNX", signals: { queue_depth: sig("VALID", 11), target_speed_pct: sig("VALID", 100) } });
    const conn100Mock = obs({ target: "MOCK_QNX", signals: { queue_depth: sig("VALID", 11), target_speed_pct: sig("VALID", 100) } });
    expect(utils.currentValueNoteForStep(stepNotWritten, conn100Live)).toContain("QPP currently shows 100");
    expect(utils.currentValueNoteForStep(stepNotWritten, conn100Mock)).toContain("Mock file currently shows 100");
    expect(utils.currentValueNoteForStep(stepNotWritten, obs({ connection: "HOST_UNREACHABLE" }))).toBeNull();

    const stepWritten = { verdict: "CONFIRMED", write_ok: true, decision_target_speed_pct: 30 };
    expect(utils.currentValueNoteForStep(stepWritten, obs({ target: "LIVE_QNX" }))).toBeNull();
    expect(utils.currentValueNoteForStep(stepWritten, obs({ target: "LIVE_QNX", signals: { queue_depth: sig("VALID", 9), target_speed_pct: sig("VALID", 90) } }))).toContain("QPP currently shows 90, which differs");
    expect(utils.currentValueNoteForStep(stepWritten, obs({ target: "MOCK_QNX", signals: { queue_depth: sig("VALID", 9), target_speed_pct: sig("VALID", 90) } }))).toContain("Mock file currently shows 90, which differs");

    const stepUnconfirmed = { verdict: "WRITE_UNCONFIRMED", write_ok: null, decision_target_speed_pct: null };
    const unconfNote = utils.currentValueNoteForStep(stepUnconfirmed, conn100Live);
    expect(unconfNote).toContain("QPP currently shows 100");
    expect(unconfNote).toContain("could not confirm");
    expect(unconfNote).not.toContain("wrote nothing");

    const refreshing = utils.buildRefreshingObservation(obs({ observed_at: "12:00", target: "MOCK_QNX" }), "proj-a", "MOCK_QNX");
    expect(refreshing.connection).toBe("REFRESHING");
    expect(refreshing.signals.target_speed_pct.state).toBe("STALE");
    expect(refreshing.signals.target_speed_pct.value).toBeNull();
    expect(utils.describeObservation(refreshing).text).toContain("Refreshing");
    expect(utils.observedNowText(refreshing)).toContain("Refreshing - no current values yet");
    expect(utils.describeSignalSource(refreshing, "target_speed_pct")).toBe("\u2014");
    expect(utils.currentValueNoteForStep(stepNotWritten, refreshing)).toBeNull();

    expect(utils.observedNowText(obs({ signals: { queue_depth: sig("VALID", 0), target_speed_pct: sig("VALID", 0) } }))).toContain("QueueDepth 0");
    expect(utils.observedNowText(obs({ connection: "HOST_UNREACHABLE" }))).toContain("Disconnected");

    expect(utils.formatWriteStatus({ write_ok: true })).toBe("true");
    expect(utils.formatWriteStatus({ write_ok: false })).toBe("false");
    expect(utils.formatWriteStatus({ write_ok: null, reason: "APP_OUTPUT_INVALID" })).toBe("unconfirmed");
  });
});
