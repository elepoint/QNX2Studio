import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const harness = vi.hoisted(() => {
  const state = {
    slots: [],
    cursor: 0,
    effects: [],
    pendingEffects: [],
    rootElement: null,
    renderFn: null,
  };
  const reset = () => {
    for (const eff of state.effects) {
      if (eff && typeof eff.cleanup === "function") eff.cleanup();
    }
    state.slots = [];
    state.cursor = 0;
    state.effects = [];
    state.pendingEffects = [];
    state.rootElement = null;
    state.renderFn = null;
  };
  return { state, reset };
});

vi.mock("react", () => {
  const depsChanged = (prev, next) => {
    if (!prev || !next || prev.length !== next.length) return true;
    return next.some((v, i) => !Object.is(v, prev[i]));
  };
  const ReactMock = {
    Fragment: Symbol.for("react.fragment"),
    useState(init) {
      const idx = harness.state.cursor++;
      if (!(idx in harness.state.slots)) {
        harness.state.slots[idx] = typeof init === "function" ? init() : init;
      }
      const setState = (val) => {
        const next = typeof val === "function" ? val(harness.state.slots[idx]) : val;
        if (!Object.is(harness.state.slots[idx], next)) {
          harness.state.slots[idx] = next;
          harness.state.renderFn?.();
        }
      };
      return [harness.state.slots[idx], setState];
    },
    useRef(init) {
      const idx = harness.state.cursor++;
      if (!(idx in harness.state.slots)) {
        harness.state.slots[idx] = { current: init };
      }
      return harness.state.slots[idx];
    },
    useCallback(fn, deps) {
      const idx = harness.state.cursor++;
      const prev = harness.state.slots[idx];
      if (!prev || depsChanged(prev.deps, deps)) {
        harness.state.slots[idx] = { fn, deps };
      }
      return harness.state.slots[idx].fn;
    },
    useMemo(factory, deps) {
      const idx = harness.state.cursor++;
      const prev = harness.state.slots[idx];
      if (!prev || depsChanged(prev.deps, deps)) {
        harness.state.slots[idx] = { val: factory(), deps };
      }
      return harness.state.slots[idx].val;
    },
    useEffect(effect, deps) {
      const idx = harness.state.cursor++;
      const prev = harness.state.effects[idx];
      if (!prev || depsChanged(prev.deps, deps)) {
        harness.state.pendingEffects.push({ idx, effect, deps });
      }
    },
  };
  return { default: ReactMock, ...ReactMock };
});

vi.mock("./TutorPanel.jsx", () => ({
  default: function TutorPanelStub(props) {
    return { $$typeof: Symbol.for("react.transitional.element"), type: "tutor-stub", props };
  },
}));

import App from "./App.jsx";

function expand(node) {
  if (node === null || node === undefined || typeof node === "boolean") return null;
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.flatMap((c) => {
    const res = expand(c);
    return Array.isArray(res) ? res : res === null ? [] : [res];
  });
  if (typeof node === "object" && node.type) {
    if (typeof node.type === "function") {
      return expand(node.type(node.props ?? {}));
    }
    if (typeof node.type === "symbol") {
      return expand(node.props?.children);
    }
    const children = expand(node.props?.children);
    return {
      type: node.type,
      props: node.props ?? {},
      children: Array.isArray(children) ? children : children === null ? [] : [children],
    };
  }
  return null;
}

function collectText(node) {
  if (node === null || node === undefined) return "";
  if (typeof node === "string") return node;
  if (Array.isArray(node)) return node.map(collectText).join("");
  return (node.children ?? []).map(collectText).join("");
}

function findAll(node, pred, out = []) {
  if (!node || typeof node === "string") return out;
  if (Array.isArray(node)) {
    for (const item of node) findAll(item, pred, out);
    return out;
  }
  if (pred(node)) out.push(node);
  for (const c of node.children ?? []) findAll(c, pred, out);
  return out;
}

function findOne(node, pred, label = "element") {
  const all = findAll(node, pred);
  if (all.length === 0) throw new Error(`Missing ${label}`);
  return all[0];
}

function findButton(tree, text) {
  return findOne(tree, (n) => n.type === "button" && collectText(n).trim() === text, `button "${text}"`);
}

function click(btn) {
  if (btn.props?.disabled) {
    throw new Error(`Button "${collectText(btn).trim()}" is disabled`);
  }
  btn.props?.onClick?.();
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function jsonResponse(body, status = 200, statusText = "OK") {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    async json() { return body; },
  };
}

function mountApp() {
  const render = () => {
    harness.state.cursor = 0;
    harness.state.pendingEffects = [];
    harness.state.rootElement = expand(App());
    const pending = harness.state.pendingEffects.splice(0);
    for (const item of pending) {
      const prev = harness.state.effects[item.idx];
      if (prev && typeof prev.cleanup === "function") prev.cleanup();
      harness.state.effects[item.idx] = { deps: item.deps, cleanup: undefined };
      const cleanup = item.effect();
      harness.state.effects[item.idx].cleanup = cleanup;
    }
  };
  harness.state.renderFn = render;
  render();
  return {
    tree: () => harness.state.rootElement,
    text: () => collectText(harness.state.rootElement),
  };
}

async function flush(turns = 8) {
  for (let i = 0; i < turns; i++) {
    await Promise.resolve();
  }
}

const DRAWING_OK = {
  bounds: { min_x: 0, min_y: 0, max_x: 800, max_y: 460 },
  entities: [],
  labels: [{ cad_label: "Conv1", x: 370, y: 316 }, { cad_label: "QueueDepth", x: 100, y: 100 }, { cad_label: "TargetSpeedPct", x: 600, y: 100 }],
  binding: [
    { role: "device", label: "Conv1", path: null, found: true, x: 370, y: 316 },
    { role: "input", label: "QueueDepth", path: "/dev/twin/Lab/Conv1/QueueDepth", found: true, x: 100, y: 100 },
    { role: "output", label: "TargetSpeedPct", path: "/dev/twin/Lab/Conv1/TargetSpeedPct", found: true, x: 600, y: 100 },
  ],
};

function makeFakeBackend() {
  const src30 = "unsigned choose_speed_pct(unsigned queue_depth) { return 30u; }\n";
  const src70 = "unsigned choose_speed_pct(unsigned queue_depth) { return 70u; }\n";
  const disk = {
    "proj-p": { project_id: "proj-p", display_name: "Project P", updated_at: "2026-12-13T17:00:00+0900", tutor_consent: false, content: src30, sha: "sha-p-1", builds: [], runs: [] },
    "proj-q": { project_id: "proj-q", display_name: "Project Q", updated_at: "2026-12-13T17:01:00+0900", tutor_consent: false, content: src70, sha: "sha-q-1", builds: [], runs: [] },
  };
  let seq = 1;
  const requests = [];
  const heldPuts = [];
  const heldGetSources = [];
  const heldExplains = [];
  const heldObserves = [];
  const obsOverrides = {};

  const applyPut = (pid, body) => {
    const rec = disk[pid];
    if (!body.force && body.expected_sha256 !== rec.sha) {
      return jsonResponse({ ok: false, reason: "EXTERNAL_EDIT_CONFLICT", disk_sha256: rec.sha, disk_content: rec.content }, 409, "Conflict");
    }
    rec.content = body.content;
    rec.sha = `sha-${pid}-${++seq}`;
    return jsonResponse({ rel_path: "src/control.c", content: rec.content, sha256: rec.sha, is_starter_todo: false, writable: true });
  };

  let holdNextPut = false;
  let holdNextGetSource = false;
  let holdNextExplain = false;
  let holdNextObserve = false;
  let failNextObserve = false;
  let buildErrorOverride = null;

  const fetchMock = vi.fn(async (url, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    const body = opts.body ? JSON.parse(opts.body) : undefined;
    requests.push({ url, method, body });

    if (url === "/api/templates") return jsonResponse([{ template_id: "conveyor_conv1", example_source: src30 }]);
    if (url === "/api/projects") return jsonResponse(Object.values(disk).map(({ project_id, display_name, updated_at }) => ({ project_id, display_name, updated_at })));
    if (url === "/api/mode") return jsonResponse({ host_mode: "OBSERVE", live_target_mode: null });

    const mProj = url.match(/^\/api\/projects\/([^/]+)$/);
    if (mProj) {
      const p = disk[mProj[1]];
      return jsonResponse({ ...p });
    }
    const mSrc = url.match(/^\/api\/projects\/([^/]+)\/source$/);
    if (mSrc) {
      const pid = mSrc[1];
      if (method === "GET") {
        const sendSource = () => {
          const p = disk[pid];
          return jsonResponse({ rel_path: "src/control.c", content: p.content, sha256: p.sha, is_starter_todo: false, writable: true });
        };
        if (holdNextGetSource) {
          holdNextGetSource = false;
          const d = deferred();
          heldGetSources.push({ pid, resolve: () => d.resolve(sendSource()), reject: d.reject });
          return d.promise;
        }
        return sendSource();
      }
      if (method === "PUT") {
        if (holdNextPut) {
          holdNextPut = false;
          const d = deferred();
          heldPuts.push({ pid, body, resolve: () => d.resolve(applyPut(pid, body)), reject: d.reject });
          return d.promise;
        }
        return applyPut(pid, body);
      }
    }
    const mRuns = url.match(/^\/api\/projects\/([^/]+)\/runs$/);
    if (mRuns) return jsonResponse(disk[mRuns[1]].runs);
    const mCmp = url.match(/^\/api\/projects\/([^/]+)\/compare\?run_a=([^&]+)&run_b=([^&]+)$/);
    if (mCmp) {
      const [, pid, ra, rb] = mCmp;
      const runA = disk[pid].runs.find((r) => r.run_id === ra);
      const runB = disk[pid].runs.find((r) => r.run_id === rb);
      return jsonResponse({
        project_id: pid,
        target: runA?.target ?? "MOCK_QNX",
        same_input: false,
        decision_changed: true,
        note: null,
        diff: "--- build-001/control.c\n+++ build-001/control.c\n",
        a: { run_id: ra, build_id: "build-001", status: runA?.status ?? "ok", exit_code: 0, reason: runA?.reason ?? null, error_stage: null, requested_input: 4, app_input: 4, input_match: true, decision: 30, write_ok: runA?.write_ok ?? true, observed: "30", observed_queue_depth: "4", attributed: true, attribution_note: "Attributed to run", binary_sha256: "abc123def456" },
        b: { run_id: rb, build_id: "build-001", status: runB?.status ?? "failed", exit_code: 0, reason: runB?.reason ?? "APP_OUTPUT_INVALID", error_stage: "run_app", requested_input: 9, app_input: null, input_match: null, decision: null, write_ok: runB?.write_ok ?? null, observed: "100", observed_queue_depth: "4", attributed: false, attribution_note: "Not attributed (write unconfirmed: APP_OUTPUT_INVALID, exit 0)", binary_sha256: "abc123def456" },
      });
    }
    const mDraw = url.match(/^\/api\/projects\/([^/]+)\/drawing$/);
    if (mDraw) return jsonResponse(DRAWING_OK);
    const mBuild = url.match(/^\/api\/projects\/([^/]+)\/build$/);
    if (mBuild && method === "POST") {
      if (buildErrorOverride) {
        const err = buildErrorOverride;
        buildErrorOverride = null;
        return jsonResponse(err.body, err.status, err.statusText);
      }
      const pid = mBuild[1];
      const rec = {
        build_id: `build-00${disk[pid].builds.length + 1}`,
        project_id: pid,
        target: body.target,
        status: "ready",
        source_sha256: disk[pid].sha,
        binary_sha256: `bin-${pid}-${disk[pid].builds.length + 1}`,
        commands: [{ stage: "compile", argv: ["gcc"], exit_code: 0, stdout: "", stderr: "" }],
      };
      disk[pid].builds.push(rec);
      return jsonResponse(rec);
    }
    const mObs = url.match(/^\/api\/observe\/conv1\?project_id=([^&]+)&target=([^&]+)$/);
    if (mObs) {
      const [, pid, tgt] = mObs;
      const makeObsResp = () => {
        if (failNextObserve) {
          failNextObserve = false;
          throw new Error("Network unreachable");
        }
        const custom = obsOverrides[`${pid}:${tgt}`];
        if (custom) return typeof custom === "function" ? custom() : jsonResponse(custom);
        return jsonResponse({
          project_id: pid,
          target: tgt,
          access_mode: { host: "OBSERVE", target: "OBSERVE" },
          connection: "CONNECTED",
          observed_at: "2026-12-13T17:15:00+0900",
          last_observed_at: null,
          controller_status: "NOT_QUERIED",
          signals: {
            queue_depth: { state: "VALID", raw: "4", value: 4, path: "/dev/twin/Lab/Conv1/QueueDepth" },
            target_speed_pct: { state: "VALID", raw: pid === "proj-p" ? "30" : "70", value: pid === "proj-p" ? 30 : 70, path: "/dev/twin/Lab/Conv1/TargetSpeedPct" },
          },
          run_attribution: { status: "OBSERVED_ONLY", run_id: null },
          last_run_id: null,
          source_dirty: false,
        });
      };
      if (holdNextObserve) {
        holdNextObserve = false;
        const d = deferred();
        heldObserves.push({
          pid,
          tgt,
          resolve: () => {
            try { d.resolve(makeObsResp()); } catch (e) { d.reject(e); }
          },
          reject: (e = new Error("Network unreachable")) => d.reject(e),
        });
        return d.promise;
      }
      return makeObsResp();
    }
    const mExp = url.match(/^\/api\/projects\/([^/]+)\/explain\?(.+)$/);
    if (mExp) {
      const payload = {
        project_id: mExp[1],
        mode: "RUN_EVIDENCE",
        build_id: "build-001",
        headline: `Explain ${mExp[1]} ${mExp[2]}`,
        steps: [
          { key: "read", title: "What was read", text: "Read 4" },
          { key: "wrote", title: "What was written", text: "Wrote", verdict: "NOT_WRITTEN", write_ok: false, decision_target_speed_pct: 110, current_value_note: "Mock file currently shows 100; this run wrote nothing" },
        ],
      };
      if (holdNextExplain) {
        holdNextExplain = false;
        const d = deferred();
        heldExplains.push({ resolve: () => d.resolve(jsonResponse(payload)) });
        return d.promise;
      }
      return jsonResponse(payload);
    }
    return jsonResponse({ ok: false, reason: "NOT_FOUND" }, 404, "Not Found");
  });

  return {
    disk, requests, heldPuts, heldGetSources, heldExplains, heldObserves, obsOverrides, fetchMock,
    setHoldNextPut: (v = true) => { holdNextPut = v; },
    setHoldNextGetSource: (v = true) => { holdNextGetSource = v; },
    setHoldNextExplain: (v = true) => { holdNextExplain = v; },
    setHoldNextObserve: (v = true) => { holdNextObserve = v; },
    setFailNextObserve: (v = true) => { failNextObserve = v; },
    setBuildError: (err) => { buildErrorOverride = err; },
  };
}

describe("App.jsx Candidate A regression guards", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    harness.reset();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("B-01: delayed PUT from P during Build & Deploy -> Open Q -> resolve P does NOT corrupt Q or build P", async () => {
    const backend = makeFakeBackend();
    globalThis.fetch = backend.fetchMock;
    const app = mountApp();
    await flush();

    // Open Project P
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();
    expect(app.text()).toContain("Project P");

    // Edit P and trigger Build & Deploy while PUT is held
    const editedP = "unsigned choose_speed_pct(unsigned queue_depth) { return 35u; }\n";
    const textarea = findOne(app.tree(), (n) => n.type === "textarea", "control.c textarea");
    textarea.props.onChange({ target: { value: editedP } });
    await flush();

    backend.setHoldNextPut(true);
    click(findButton(app.tree(), "Build & Deploy"));
    await flush();
    expect(backend.heldPuts).toHaveLength(1);
    expect(backend.heldPuts[0].pid).toBe("proj-p");

    // Navigate to Open -> Discard changes -> open Project Q
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(app.tree(), "Discard changes"));
    await flush();
    const openRows = findAll(app.tree(), (n) => n.type === "tr");
    const qRow = openRows.find((r) => collectText(r).includes("Project Q"));
    click(findButton(qRow, "Open"));
    await flush();
    expect(app.text()).toContain("Project Q");
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toContain("70u");

    // Delayed PUT from P finally returns!
    backend.heldPuts[0].resolve();
    await flush();

    // Q's UI, editor, and disk remain completely intact; P was never built
    expect(app.text()).toContain("Project Q");
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toContain("70u");
    expect(backend.requests.filter((r) => r.url === "/api/projects/proj-p/build")).toHaveLength(0);
    expect(backend.disk["proj-p"].content).toBe(editedP);
    expect(backend.disk["proj-q"].content).toContain("70u");

    // Edit Q and Build & Deploy -> must save and build ONLY Q
    const editedQ = "unsigned choose_speed_pct(unsigned queue_depth) { return 75u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: editedQ } });
    await flush();
    click(findButton(app.tree(), "Build & Deploy"));
    await flush();

    const qBuilds = backend.requests.filter((r) => r.url === "/api/projects/proj-q/build");
    const pBuilds = backend.requests.filter((r) => r.url === "/api/projects/proj-p/build");
    expect(qBuilds).toHaveLength(1);
    expect(pBuilds).toHaveLength(0);
    expect(backend.disk["proj-q"].content).toBe(editedQ);
    expect(backend.disk["proj-p"].content).toBe(editedP);
  });

  it("B-01: handles P->Q->P reopen, edit-while-saving, and 409 conflict actions cleanly", async () => {
    const backend = makeFakeBackend();
    globalThis.fetch = backend.fetchMock;
    const app = mountApp();
    await flush();

    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();

    // Save v1 while editing v2 in flight -> v2 stays in editor and stays dirty
    const v1 = "unsigned choose_speed_pct(unsigned queue_depth) { return 31u; }\n";
    const v2 = "unsigned choose_speed_pct(unsigned queue_depth) { return 32u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: v1 } });
    await flush();
    backend.setHoldNextPut(true);
    click(findButton(app.tree(), "Save"));
    await flush();
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: v2 } });
    await flush();
    backend.heldPuts[0].resolve();
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toBe(v2);
    expect(app.text()).toContain("Unsaved");

    // External change on disk triggers 409 -> Keep editing -> Overwrite disk with mine (force: true)
    backend.disk["proj-p"].content = "unsigned choose_speed_pct(unsigned q) { return 44u; }\n";
    backend.disk["proj-p"].sha = "sha-external";
    click(findButton(app.tree(), "Save"));
    await flush();
    expect(app.text()).toContain("The file on disk was changed outside the workbench");
    click(findButton(app.tree(), "Keep editing"));
    await flush();
    click(findButton(app.tree(), "Save"));
    await flush();
    click(findButton(app.tree(), "Overwrite disk with mine"));
    await flush();
    // P -> Q -> P reopen loads fresh disk state cleanly
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project Q")), "Open"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toContain("70u");
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toBe(v2);

    // 409 conflict on P does not leak into Q when switching away, and Load the disk version syncs P
    backend.disk["proj-p"].content = "unsigned choose_speed_pct(unsigned q) { return 55u; }\n";
    backend.disk["proj-p"].sha = "sha-disk-55";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: "unsigned choose_speed_pct(unsigned q) { return 66u; }\n" } });
    await flush();
    click(findButton(app.tree(), "Save"));
    await flush();
    expect(app.text()).toContain("The file on disk was changed outside the workbench");
    click(findButton(app.tree(), "Load the disk version"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toContain("55u");
    expect(app.text()).not.toContain("The file on disk was changed outside the workbench");
  });

  it("M-01: out-of-order publishAndRun -> refreshProject -> refreshObservation never leaks P/LIVE into Q/MOCK", async () => {
    const backend = makeFakeBackend();
    const dRun = deferred();
    const dRunsP = deferred();
    const dObsQ = deferred();

    const baseFetch = backend.fetchMock;
    globalThis.fetch = vi.fn((url, opts = {}) => {
      if (url === "/api/projects/proj-p/run") {
        backend.requests.push({ url, method: "POST" });
        return dRun.promise;
      }
      if (url === "/api/projects/proj-p/runs" && backend.requests.some((r) => r.url === "/api/projects/proj-p/run")) {
        backend.requests.push({ url, method: "GET" });
        return dRunsP.promise;
      }
      if (url === "/api/observe/conv1?project_id=proj-q&target=MOCK_QNX") {
        backend.requests.push({ url, method: "GET" });
        return dObsQ.promise;
      }
      return baseFetch(url, opts);
    });

    const app = mountApp();
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();

    // Start Publish & Run on P (4 -> 30)
    click(findButton(app.tree(), "Publish Input & Run"));
    await flush();
    dRun.resolve(jsonResponse({
      run_id: "run-001", project_id: "proj-p", build_id: "build-001", target: "MOCK_QNX",
      status: "ok", exit_code: 0, decision: { target_speed_pct: 30 }, write_ok: true, commands: [],
    }));
    await flush();

    // While refreshProject(proj-p) is pending, switch to Project Q
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project Q")), "Open"));
    await flush();

    // Now resolve delayed runs response for P, then Q's observation (7 -> 70)
    dRunsP.resolve(jsonResponse([{ run_id: "run-001", build_id: "build-001", target: "MOCK_QNX", status: "ok", decision: { target_speed_pct: 30 }, write_ok: true, input: { app_queue_depth: 4 } }]));
    await flush();
    // P must NOT have called observe/conv1 again after refreshProject finished
    const pObsAfterQ = backend.requests.filter((r) => r.url.includes("project_id=proj-p") && r.url.includes("/observe/conv1"));
    const lastIdxQ = backend.requests.findIndex((r) => r.url === "/api/projects/proj-q");
    const leakedObs = backend.requests.slice(lastIdxQ).filter((r) => r.url.includes("project_id=proj-p"));
    expect(leakedObs).toHaveLength(0);

    dObsQ.resolve(jsonResponse({
      project_id: "proj-q", target: "MOCK_QNX", access_mode: { host: "OBSERVE", target: "OBSERVE" },
      connection: "CONNECTED", observed_at: "2026-12-13T17:16:00+0900", last_observed_at: null,
      controller_status: "NOT_QUERIED",
      signals: {
        queue_depth: { state: "VALID", raw: "7", value: 7, path: "/dev/twin/Lab/Conv1/QueueDepth" },
        target_speed_pct: { state: "VALID", raw: "70", value: 70, path: "/dev/twin/Lab/Conv1/TargetSpeedPct" },
      },
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-001", build_id: "build-001", input_published: true },
      last_run_id: "run-001", source_dirty: false,
    }));
    await flush();
    expect(app.text()).toContain("Queue 7");
    expect(app.text()).toContain("Target 70%");
    expect(pObsAfterQ.length).toBeGreaterThanOrEqual(1);
  });

  it("M-07, M-04, m-01, m-02: HTTP observe failure clears VALID/Linked run/live note; target switch clears banner; run select clears stale explain; build 503 shows hint", async () => {
    const backend = makeFakeBackend();
    backend.disk["proj-p"].runs = [
      { run_id: "run-001", build_id: "build-001", target: "MOCK_QNX", status: "ok", decision: { target_speed_pct: 30 }, write_ok: true, input: { app_queue_depth: 4 }, commands: [], source_sha256: "sha-p-1", binary_sha256: "bin-1" },
      { run_id: "run-002", build_id: "build-001", target: "MOCK_QNX", status: "failed", reason: "APP_OUTPUT_INVALID", decision: { target_speed_pct: null }, write_ok: null, input: { requested_queue_depth: 9, app_queue_depth: null }, commands: [], source_sha256: "sha-p-1", binary_sha256: "bin-1" },
    ];
    backend.obsOverrides["proj-p:MOCK_QNX"] = {
      project_id: "proj-p", target: "MOCK_QNX", access_mode: { host: "OBSERVE", target: "OBSERVE" },
      connection: "CONNECTED", observed_at: "2026-12-13T17:12:00+0900", last_observed_at: null,
      controller_status: "NOT_QUERIED",
      signals: {
        queue_depth: { state: "VALID", raw: "4", value: 4, path: "/dev/twin/Lab/Conv1/QueueDepth" },
        target_speed_pct: { state: "VALID", raw: "100", value: 100, path: "/dev/twin/Lab/Conv1/TargetSpeedPct" },
      },
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-001", build_id: "build-001", input_published: true },
      last_run_id: "run-001", source_dirty: false,
    };
    globalThis.fetch = backend.fetchMock;
    const app = mountApp();
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();

    // Verify M-02 UI: write_ok: null renders as "unconfirmed" in Runs table and Compare table
    expect(app.text()).toContain("unconfirmed");
    expect(app.text()).toContain("Matches run-001");
    expect(app.text()).toContain("Mock file currently shows 100");
    expect(app.text()).toContain("Observed 2026-12-13T17:12:00+0900");
    expect(app.text()).toContain("NOT_QUERIED");
    expect(app.text()).toContain("OBSERVE · Read only");

    const aBtns = findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "A");
    const bBtns = findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "B");
    click(aBtns[1]);
    click(bBtns[0]);
    await flush();
    click(findButton(app.tree(), "Compare A and B"));
    await flush();
    expect(app.text()).toContain("Not attributed (write unconfirmed");

    // Switch back to Analysis tab so live note updates are visible
    click(findButton(app.tree(), "Analysis"));
    await flush();

    // Normal poll value change updates live note without stale 100 text, then recovery clears error banner
    backend.obsOverrides["proj-p:MOCK_QNX"] = {
      ...backend.obsOverrides["proj-p:MOCK_QNX"],
      observed_at: "2026-12-13T17:12:03+0900",
      signals: {
        queue_depth: { state: "VALID", raw: "4", value: 4, path: "/dev/twin/Lab/Conv1/QueueDepth" },
        target_speed_pct: { state: "VALID", raw: "30", value: 30, path: "/dev/twin/Lab/Conv1/TargetSpeedPct" },
      },
    };
    vi.advanceTimersByTime(3000);
    await flush();
    expect(app.text()).not.toContain("Mock file currently shows 100");

    // M-07: HTTP failure on next observation poll immediately clears VALID values, Linked run, and present-tense note
    backend.setFailNextObserve(true);
    vi.advanceTimersByTime(3000);
    await flush();
    expect(app.text()).toContain("Observation failed:");
    expect(app.text()).toContain("Disconnected");
    expect(app.text()).toContain("2026-12-13T17:12:03+0900");
    expect(app.text()).not.toContain("Matches run-001");
    expect(app.text()).not.toContain("Mock file currently shows 30");

    // Recovery poll clears Observation failed banner
    vi.advanceTimersByTime(3000);
    await flush();
    expect(app.text()).not.toContain("Observation failed:");

    // m-01: clicking Explain on run-002 immediately clears previous explanation while slow /explain is pending
    backend.setHoldNextExplain(true);
    const explainBtns = findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "Explain");
    // reversed order in table: run-002 is row 0
    click(explainBtns[0]);
    await flush();
    expect(app.text()).not.toContain("Explain proj-p target=MOCK_QNX");
    backend.heldExplains[0].resolve();
    await flush();
    expect(app.text()).toContain("run_id=run-002");

    // M-04: Build & Deploy 503 shows hint in banner; m-02: switching target immediately clears banner
    backend.setBuildError({ status: 503, statusText: "Service Unavailable", body: { ok: false, reason: "PUTTY_NOT_FOUND", hint: "Install PuTTY (plink.exe/pscp.exe) or set PUTTY_DIR." } });
    click(findButton(app.tree(), "Build & Deploy"));
    await flush();
    expect(app.text()).toContain("Install PuTTY");

    const targetSelect = findOne(app.tree(), (n) => n.type === "select", "target select");
    targetSelect.props.onChange({ target: { value: "LIVE_QNX" } });
    await flush();
    expect(app.text()).not.toContain("Install PuTTY");

    // Switching target while /drawing is in flight must still apply the loaded drawing
    const dDraw = deferred();
    const prevFetch = globalThis.fetch;
    globalThis.fetch = vi.fn((url, opts) => {
      if (url === "/api/projects/proj-q/drawing") return dDraw.promise;
      return prevFetch(url, opts);
    });
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project Q")), "Open"));
    await flush();
    expect(app.text()).toContain("Loading drawing");
    findOne(app.tree(), (n) => n.type === "select", "target select").props.onChange({ target: { value: "MOCK_QNX" } });
    await flush();
    dDraw.resolve(jsonResponse(DRAWING_OK));
    await flush();
    expect(app.text()).not.toContain("Loading drawing");
    expect(app.text()).toContain("QueueDepth");
  });

  it("Candidate B: two-tier tabs, default-collapsed Assistant toggle, failed-build Evidence auto-tab, Compare ordering, and 11+ runs", async () => {
    const backend = makeFakeBackend();
    backend.disk["proj-p"].runs = Array.from({ length: 12 }, (_, idx) => ({
      run_id: `run-${String(idx + 1).padStart(3, "0")}`,
      build_id: idx < 5 ? "build-001" : "build-002",
      target: "MOCK_QNX",
      status: idx === 1 ? "failed" : "ok",
      reason: idx === 1 ? "OUTPUT_OUT_OF_RANGE" : null,
      decision: { target_speed_pct: idx === 1 ? 110 : 100 },
      write_ok: idx !== 1,
      input: { app_queue_depth: 11 },
      commands: [],
      source_sha256: "sha-p-1",
      binary_sha256: "bin-1",
    }));
    const baseFetch = backend.fetchMock;
    globalThis.fetch = vi.fn((url, opts = {}) => {
      if (url === "/api/projects/proj-p/build" && opts.method === "POST") {
        return Promise.resolve(jsonResponse({
          build_id: "build-003",
          project_id: "proj-p",
          target: "MOCK_QNX",
          status: "compile_failed",
          failed_stage: "compile",
          source_sha256: "sha-p-1",
          binary_sha256: null,
          commands: [{ stage: "compile", argv: ["gcc", "main.c", "control.c"], exit_code: 1, stdout: "", stderr: "syntax error" }],
        }));
      }
      return baseFetch(url, opts);
    });

    const app = mountApp();
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();

    // 1. Assistant collapsed by default, 1-click toggle opens and closes it
    const assistantBtn = findButton(app.tree(), "Assistant");
    expect(assistantBtn.props["aria-expanded"]).toBe(false);
    const drawer = findOne(app.tree(), (n) => n.type === "aside" && n.props.id === "assistant-drawer", "assistant drawer");
    expect(drawer.props.hidden).toBe(true);
    click(assistantBtn);
    await flush();
    expect(findButton(app.tree(), "Hide Assistant").props["aria-expanded"]).toBe(true);
    expect(findOne(app.tree(), (n) => n.type === "aside" && n.props.id === "assistant-drawer").props.hidden).toBe(false);
    click(findButton(app.tree(), "Hide Assistant"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "aside" && n.props.id === "assistant-drawer").props.hidden).toBe(true);

    // 2. 12 runs present and Compare A and B stays accessible, opening Compare tab with both IDs & priority order
    expect(app.text()).toContain("(12)");
    expect(app.text()).toContain("run-012");
    const aBtns = findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "A");
    const bBtns = findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "B");
    click(aBtns[10]); // run-002 (reversed)
    click(bBtns[0]);  // run-012
    await flush();
    click(findButton(app.tree(), "Compare A and B"));
    await flush();
    expect(findButton(app.tree(), "Compare").props["aria-selected"]).toBe(true);
    const cmpText = collectText(findOne(app.tree(), (n) => n.props?.role === "tabpanel", "tabpanel"));
    expect(cmpText).toContain("A: run-002");
    expect(cmpText).toContain("B: run-012");
    expect(cmpText.indexOf("Input")).toBeLessThan(cmpText.indexOf("Binary SHA"));
    expect(cmpText.indexOf("Attribution")).toBeLessThan(cmpText.indexOf("Binary SHA"));

    // 3. Selecting a run switches back to Analysis tab
    const explainBtns = findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "Explain");
    click(explainBtns[0]);
    await flush();
    expect(findButton(app.tree(), "Analysis").props["aria-selected"]).toBe(true);

    // 4. Failed build automatically opens Evidence tab with failed_stage and command output
    click(findButton(app.tree(), "Build & Deploy"));
    await flush();
    expect(findButton(app.tree(), "Evidence").props["aria-selected"]).toBe(true);
    const evText = collectText(findOne(app.tree(), (n) => n.props?.role === "tabpanel", "tabpanel"));
    expect(evText).toContain("build-003");
    expect(evText).toContain("stage compile");
    expect(evText).toContain("syntax error");
  });

  it("D2: returning to the same Workbench after Discard changes restarts observation polling and shows STALE on 503", async () => {
    const backend = makeFakeBackend();
    backend.obsOverrides["proj-p:MOCK_QNX"] = {
      project_id: "proj-p", target: "MOCK_QNX", access_mode: { host: "OBSERVE", target: "OBSERVE" },
      connection: "CONNECTED", observed_at: "2026-12-13T17:15:00+0900", last_observed_at: null,
      controller_status: "NOT_QUERIED",
      signals: {
        queue_depth: { state: "VALID", raw: "4", value: 4, path: "/dev/twin/Lab/Conv1/QueueDepth" },
        target_speed_pct: { state: "VALID", raw: "30", value: 30, path: "/dev/twin/Lab/Conv1/TargetSpeedPct" },
      },
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-001", build_id: "build-001", input_published: true },
      last_run_id: "run-001", source_dirty: false,
    };
    globalThis.fetch = backend.fetchMock;
    const app = mountApp();
    await flush();

    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();
    expect(app.text()).toContain("Target 30%");

    const obsCount = () => backend.requests.filter((r) => r.url.includes("/api/observe/conv1?project_id=proj-p")).length;
    const baseCount = obsCount();
    expect(baseCount).toBeGreaterThanOrEqual(1);

    // Edit 1 char -> Open -> Discard changes -> immediately marks previous VALID as STALE/Refreshing and restarts polling
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({
      target: { value: "unsigned choose_speed_pct(unsigned queue_depth) { return 31u; }\n" },
    });
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();

    // Also hold the immediate post-discard observe so we can check transient REFRESHING state on Workbench
    backend.setHoldNextObserve(true);
    click(findButton(app.tree(), "Discard changes"));
    await flush();
    expect(backend.heldObserves).toHaveLength(1);

    // Return to Workbench on the same project P without opening another project
    click(findButton(app.tree(), "Workbench"));
    await flush();
    expect(app.text()).toContain("Refreshing");
    expect(app.text()).toContain("STALE");
    expect(app.text()).not.toContain("Target 30%");

    backend.heldObserves[0].resolve();
    await flush();
    expect(obsCount()).toBe(baseCount + 1);
    expect(app.text()).toContain("Target 30%");

    // Advance 2x 3s timer ticks; first tick ok (+1), second tick 503 (+2)
    vi.advanceTimersByTime(3000);
    await flush();
    expect(obsCount()).toBe(baseCount + 2);

    backend.setFailNextObserve(true);
    vi.advanceTimersByTime(3000);
    await flush();
    expect(obsCount()).toBe(baseCount + 3);
    expect(app.text()).toContain("Observation failed:");
    expect(app.text()).toContain("Disconnected");
    expect(app.text()).toContain("STALE");

    // Recovery poll restores VALID and clears error banner
    vi.advanceTimersByTime(3000);
    await flush();
    expect(obsCount()).toBe(baseCount + 4);
    expect(app.text()).not.toContain("Observation failed:");
    expect(app.text()).toContain("Target 30%");

    // Late observation from before Discard is dropped when Discard bumps scope
    backend.setHoldNextObserve(true);
    vi.advanceTimersByTime(3000);
    await flush();
    expect(backend.heldObserves).toHaveLength(2);
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({
      target: { value: "unsigned choose_speed_pct(unsigned queue_depth) { return 32u; }\n" },
    });
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();
    backend.obsOverrides["proj-p:MOCK_QNX"] = {
      project_id: "proj-p", target: "MOCK_QNX", access_mode: { host: "OBSERVE", target: "OBSERVE" },
      connection: "CONNECTED", observed_at: "2026-12-13T17:20:00+0900", last_observed_at: null,
      controller_status: "NOT_QUERIED",
      signals: {
        queue_depth: { state: "VALID", raw: "5", value: 5, path: "/dev/twin/Lab/Conv1/QueueDepth" },
        target_speed_pct: { state: "VALID", raw: "77", value: 77, path: "/dev/twin/Lab/Conv1/TargetSpeedPct" },
      },
      run_attribution: { status: "RUN_CONFIRMED", run_id: "run-002", build_id: "build-001", input_published: true },
      last_run_id: "run-002", source_dirty: false,
    };
    click(findButton(app.tree(), "Discard changes"));
    await flush();
    backend.heldObserves[1].resolve(); // old 30% response arrives late
    await flush();
    click(findButton(app.tree(), "Workbench"));
    await flush();
    expect(app.text()).toContain("Target 77%");
    expect(app.text()).not.toContain("Target 30%");
  });

  it("D3 & target select: locks modal during Save and continue, handles Cancel/409/Discard race, and captures target value on change", async () => {
    const backend = makeFakeBackend();
    globalThis.fetch = backend.fetchMock;
    const app = mountApp();
    await flush();

    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();

    // 1. Edit -> Open -> Save and continue while PUT is pending: all 3 modal buttons are disabled
    const edited1 = "unsigned choose_speed_pct(unsigned queue_depth) { return 31u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: edited1 } });
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();

    backend.setHoldNextPut(true);
    click(findButton(app.tree(), "Save and continue"));
    await flush();
    expect(findButton(app.tree(), "Save and continue").props.disabled).toBe(true);
    expect(findButton(app.tree(), "Discard changes").props.disabled).toBe(true);
    expect(findButton(app.tree(), "Cancel").props.disabled).toBe(true);

    // Resolve PUT -> closes modal, navigates to Open, disk & source match
    backend.heldPuts[0].resolve();
    await flush();
    expect(findAll(app.tree(), (n) => n.type === "div" && n.props?.role === "dialog")).toHaveLength(0);
    expect(app.text()).toContain("Open a project");
    expect(app.text()).toContain("Saved");
    expect(backend.disk["proj-p"].content).toBe(edited1);

    // 2. Return to Workbench, edit, trigger Save and continue with 409 conflict -> stays in Workbench with conflict banner
    click(findButton(app.tree(), "Workbench"));
    await flush();
    backend.disk["proj-p"].content = "unsigned choose_speed_pct(unsigned q) { return 44u; }\n";
    backend.disk["proj-p"].sha = "sha-ext-409";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({
      target: { value: "unsigned choose_speed_pct(unsigned queue_depth) { return 32u; }\n" },
    });
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();
    backend.setHoldNextPut(true);
    click(findButton(app.tree(), "Save and continue"));
    await flush();
    backend.heldPuts[1].resolve();
    await flush();
    expect(findAll(app.tree(), (n) => n.type === "div" && n.props?.role === "dialog")).toHaveLength(0);
    expect(app.text()).toContain("External conflict");
    expect(app.text()).not.toContain("Open a project");
    click(findButton(app.tree(), "Load the disk version"));
    await flush();

    // 3. External Save PUT pending -> Open -> Discard changes -> return to Workbench -> PUT resolves: editor (44u) != disk (35u) must show Unsaved, NOT Saved
    const draft35 = "unsigned choose_speed_pct(unsigned queue_depth) { return 35u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: draft35 } });
    await flush();
    backend.setHoldNextPut(true);
    click(findButton(app.tree(), "Save"));
    await flush();
    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(app.tree(), "Discard changes"));
    await flush();
    click(findButton(app.tree(), "Workbench"));
    await flush();
    backend.heldPuts[2].resolve();
    await flush();
    expect(backend.disk["proj-p"].content).toBe(draft35);
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toContain("44u");
    expect(app.text()).toContain("Unsaved");

    // 4. Target <select> change with dirty editor: simulated controlled-select reset before modal resolves
    click(findButton(app.tree(), "Save")); // sync editor to disk (44u) first
    await flush();
    const edited45 = "unsigned choose_speed_pct(unsigned queue_depth) { return 45u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: edited45 } });
    await flush();

    const syntheticTarget = { value: "LIVE_QNX" };
    findOne(app.tree(), (n) => n.type === "select", "target select").props.onChange({ target: syntheticTarget });
    await flush();
    // Simulate React restoring controlled select.value back to MOCK_QNX while modal is open
    syntheticTarget.value = "MOCK_QNX";
    click(findButton(app.tree(), "Save and continue"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "select", "target select").props.value).toBe("LIVE_QNX");
    expect(backend.disk["proj-p"].content).toBe(edited45);

    // Same target <select> check on Discard changes (LIVE_QNX -> MOCK_QNX)
    const edited46 = "unsigned choose_speed_pct(unsigned queue_depth) { return 46u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: edited46 } });
    await flush();
    const syntheticBack = { value: "MOCK_QNX" };
    findOne(app.tree(), (n) => n.type === "select", "target select").props.onChange({ target: syntheticBack });
    await flush();
    syntheticBack.value = "LIVE_QNX";
    click(findButton(app.tree(), "Discard changes"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "select", "target select").props.value).toBe("MOCK_QNX");
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toBe(edited45);
  });

  it("D4 & Compare label: locks editor during Reload from disk and Load the disk version, and distinguishes Mock vs QPP in Compare", async () => {
    const backend = makeFakeBackend();
    backend.disk["proj-p"].runs = [
      { run_id: "run-001", build_id: "build-001", target: "MOCK_QNX", status: "ok", decision: { target_speed_pct: 30 }, write_ok: true, input: { app_queue_depth: 4 }, commands: [], source_sha256: "sha-p-1", binary_sha256: "bin-1" },
      { run_id: "run-002", build_id: "build-001", target: "MOCK_QNX", status: "ok", decision: { target_speed_pct: 70 }, write_ok: true, input: { app_queue_depth: 4 }, commands: [], source_sha256: "sha-p-1", binary_sha256: "bin-1" },
      { run_id: "run-003", build_id: "build-002", target: "LIVE_QNX", status: "ok", decision: { target_speed_pct: 30 }, write_ok: true, input: { app_queue_depth: 4 }, commands: [], source_sha256: "sha-p-1", binary_sha256: "bin-2" },
      { run_id: "run-004", build_id: "build-002", target: "LIVE_QNX", status: "ok", decision: { target_speed_pct: 70 }, write_ok: true, input: { app_queue_depth: 4 }, commands: [], source_sha256: "sha-p-1", binary_sha256: "bin-2" },
    ];
    globalThis.fetch = backend.fetchMock;
    const app = mountApp();
    await flush();

    click(findButton(app.tree(), "Open"));
    await flush();
    click(findButton(findAll(app.tree(), (n) => n.type === "tr").find((r) => collectText(r).includes("Project P")), "Open"));
    await flush();

    // 1. Normal Reload from disk: textarea is readOnly while GET is pending; if edited anyway, reload aborts and keeps edit
    backend.disk["proj-p"].content = "unsigned choose_speed_pct(unsigned queue_depth) { return 88u; }\n";
    backend.disk["proj-p"].sha = "sha-disk-88";
    backend.setHoldNextGetSource(true);
    click(findButton(app.tree(), "Reload from disk"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.readOnly).toBe(true);
    const typedDuringReload = "unsigned choose_speed_pct(unsigned queue_depth) { return 99u; }\n";
    findOne(app.tree(), (n) => n.type === "textarea").props.onChange({ target: { value: typedDuringReload } });
    await flush();
    backend.heldGetSources[0].resolve();
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.readOnly).toBe(false);
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toBe(typedDuringReload);
    expect(app.text()).toContain("Unsaved");

    // 2. 409 Load the disk version: textarea is readOnly while GET is pending, then loads disk when untouched
    click(findButton(app.tree(), "Save"));
    await flush();
    expect(app.text()).toContain("The file on disk was changed outside the workbench");
    backend.setHoldNextGetSource(true);
    click(findButton(app.tree(), "Load the disk version"));
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.readOnly).toBe(true);
    backend.heldGetSources[1].resolve();
    await flush();
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.readOnly).toBe(false);
    expect(findOne(app.tree(), (n) => n.type === "textarea").props.value).toContain("88u");
    expect(app.text()).toContain("Saved");

    // 3. Compare label shows "Mock file re-read" on MOCK_QNX and "QPP re-read" on LIVE_QNX
    click(findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "A")[1]);
    click(findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "B")[0]);
    await flush();
    click(findButton(app.tree(), "Compare A and B"));
    await flush();
    expect(app.text()).toContain("Mock file re-read");
    expect(app.text()).not.toContain("QPP re-read");

    findOne(app.tree(), (n) => n.type === "select", "target select").props.onChange({ target: { value: "LIVE_QNX" } });
    await flush();
    click(findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "A")[1]);
    click(findAll(app.tree(), (n) => n.type === "button" && collectText(n).trim() === "B")[0]);
    await flush();
    click(findButton(app.tree(), "Compare A and B"));
    await flush();
    expect(app.text()).toContain("QPP re-read");
  });
});
