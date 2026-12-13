// Pure helpers for the workbench: labels, stale-response gate and small parsers.

export const TARGETS = ["LIVE_QNX", "MOCK_QNX"];

/** "Waiting for QueueDepth", "Queue 0 - Target 0%", ... decided from one observation payload. */
export function describeObservation(obs) {
  if (!obs) return { text: "Loading", tone: "muted" };
  if (obs.connection !== "CONNECTED") {
    return { text: `Disconnected \u00b7 Last observed at ${obs.last_observed_at ?? "never"}`, tone: "warn" };
  }
  const q = obs.signals.queue_depth;
  const s = obs.signals.target_speed_pct;
  if (q.state === "UNPUBLISHED") return { text: "Waiting for QueueDepth", tone: "muted" };
  if (obs.source_dirty) return { text: `Source changed \u00b7 Last run ${obs.last_run_id}`, tone: "warn" };
  if (obs.run_attribution.status === "RECONNECTED_UNVERIFIED") return { text: "Reconnected \u00b7 Run again to confirm", tone: "warn" };
  if (obs.run_attribution.status !== "RUN_CONFIRMED") return { text: "Observed value \u00b7 Run unconfirmed", tone: "warn" };
  return { text: `Queue ${q.value} \u00b7 Target ${s.value}%`, tone: "ok" };
}

export function accessBadge(obs, hostMode = "OBSERVE") {
  const mode = obs?.access_mode?.host ?? hostMode;
  return mode === "OBSERVE" ? "OBSERVE \u00b7 Read only" : `${mode} \u00b7 Demo control enabled`;
}

/** A published 0 is a number; every other state has no current value. */
export function formatValue(signal) {
  return signal && signal.state === "VALID" ? String(signal.value) : "\u2014";
}

/** Monotonic gate: a response is applied only if no newer scope (project/target switch) started. */
export function makeGate() {
  let current = 0;
  return {
    next: () => ++current,
    isCurrent: (token) => token === current,
  };
}

export function runsForTarget(runs, target) {
  return (runs ?? []).filter((run) => run.target === target);
}

/** "0".."20" as a number, otherwise null. */
export function parseQueue(text) {
  const clean = String(text).trim();
  if (!/^\d{1,2}$/.test(clean)) return null;
  const value = Number(clean);
  return value <= 20 ? value : null;
}

export function diffKinds(diffText) {
  return String(diffText || "")
    .split("\n")
    .filter((line, index, all) => line !== "" || index < all.length - 1)
    .map((text) => {
      let kind = "ctx";
      if (text.startsWith("+++") || text.startsWith("---") || text.startsWith("@@")) kind = "hdr";
      else if (text.startsWith("+")) kind = "add";
      else if (text.startsWith("-")) kind = "del";
      return { kind, text };
    });
}

/** Where choose_speed_pct lives in the editor text (1-based lines), or null. */
export function locateFunction(source) {
  const match = /unsigned\s+choose_speed_pct\s*\([^)]*\)\s*\{/.exec(source);
  if (!match) return null;
  const start = source.slice(0, match.index).split("\n").length;
  let depth = 0;
  for (let i = match.index + match[0].length - 1; i < source.length; i++) {
    if (source[i] === "{") depth++;
    else if (source[i] === "}" && --depth === 0) {
      return { start, end: source.slice(0, i).split("\n").length };
    }
  }
  return { start, end: start };
}

export function saveStateLabel({ dirty, conflict }) {
  if (conflict) return "External conflict";
  return dirty ? "Unsaved" : "Saved";
}

export function describeSignalSource(observation, signalKey, linkedRun = null) {
  if (!observation || observation.connection !== "CONNECTED") return "\u2014";
  const sig = observation.signals?.[signalKey];
  if (!sig || sig.state !== "VALID") return "\u2014";
  const attr = observation.run_attribution ?? {};
  if (attr.status === "RECONNECTED_UNVERIFIED") return "Source unconfirmed";
  if (attr.status === "RUN_CONFIRMED" && attr.run_id) {
    if (signalKey === "target_speed_pct") return `Matches ${attr.run_id}`;
    if (signalKey === "queue_depth") {
      return linkedRun?.input_published === false ? "Prior or external value" : `Matches ${attr.run_id}`;
    }
  }
  return signalKey === "target_speed_pct" ? "Prior or external value" : "Source unconfirmed";
}

export function canSendTutorQuestion({ busy, question, consent, configured }) {
  return Boolean(!busy && String(question || "").trim() && consent && configured);
}

export function formatCompareInput(side) {
  if (!side) return "\u2014";
  const app = side.app_input;
  const req = side.requested_input;
  if (app !== null && app !== undefined) {
    if (side.input_match === false) return `req ${req ?? "\u2014"} / app ${app} (mismatch)`;
    if (req === null || req === undefined) return `${app} (app read, not published)`;
    return `${app} (confirmed)`;
  }
  if (req !== null && req !== undefined) return `req ${req} / app unconfirmed`;
  return "\u2014";
}
