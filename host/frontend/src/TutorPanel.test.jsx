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
    currentProps: null,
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
    state.currentProps = null;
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

import TutorPanel from "./TutorPanel.jsx";

function expand(node) {
  if (node === null || node === undefined || typeof node === "boolean") return null;
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) {
    return node.flatMap((c) => {
      const res = expand(c);
      return Array.isArray(res) ? res : res === null ? [] : [res];
    });
  }
  if (typeof node === "object" && node.type) {
    if (typeof node.type === "function") return expand(node.type(node.props ?? {}));
    if (typeof node.type === "symbol") return expand(node.props?.children);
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

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function jsonResponse(body, status = 200) {
  return { ok: status >= 200 && status < 300, status, statusText: "OK", async json() { return body; } };
}

function mountTutor(initialProps) {
  harness.state.currentProps = initialProps;
  const render = () => {
    harness.state.cursor = 0;
    harness.state.pendingEffects = [];
    harness.state.rootElement = expand(TutorPanel(harness.state.currentProps));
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
    rerender: (nextProps) => {
      harness.state.currentProps = nextProps;
      render();
    },
  };
}

async function flush(turns = 8) {
  for (let i = 0; i < turns; i++) await Promise.resolve();
}

describe("TutorPanel.jsx Candidate B guards", () => {
  beforeEach(() => harness.reset());
  afterEach(() => vi.restoreAllMocks());

  it("blocks Ask and Enter with 0 chat calls when no key is configured", async () => {
    const calls = [];
    globalThis.fetch = vi.fn(async (url, opts = {}) => {
      calls.push({ url, method: opts.method || "GET" });
      if (url.includes("/tutor/thread")) return jsonResponse({ messages: [] });
      if (url === "/api/secrets/tutor") {
        return jsonResponse({
          gemini: { configured: false },
          openai: { configured: false },
          anthropic: { configured: false },
        });
      }
      if (url.includes("/tutor/context")) {
        return jsonResponse({ characters: 120, sent: ["project_id"], not_sent: ["API keys"] });
      }
      return jsonResponse({});
    });

    const panel = mountTutor({
      projectId: "proj-p",
      target: "MOCK_QNX",
      runId: "run-001",
      consent: true,
      onConsentChange: vi.fn(),
      onClose: vi.fn(),
    });
    await flush();

    const input = findOne(panel.tree(), (n) => n.type === "input" && n.props.className === "grow", "question input");
    input.props.onChange({ target: { value: "Why 30?" } });
    await flush();

    const askBtn = findOne(panel.tree(), (n) => n.type === "button" && collectText(n).trim() === "Ask", "Ask button");
    expect(askBtn.props.disabled).toBe(true);
    askBtn.props.onClick?.();
    findOne(panel.tree(), (n) => n.type === "input" && n.props.className === "grow").props.onKeyDown({ key: "Enter" });
    await flush();

    expect(calls.filter((c) => c.url.includes("/tutor/chat"))).toHaveLength(0);
  });

  it("clears draft/preview on project switch and drops delayed P preview & consent responses", async () => {
    const dCtxP = deferred();
    const dConsentP = deferred();
    const onConsentChange = vi.fn();

    globalThis.fetch = vi.fn(async (url, opts = {}) => {
      if (url === "/api/projects/proj-p/tutor/context?target=MOCK_QNX") return dCtxP.promise;
      if (url === "/api/projects/proj-q/tutor/context?target=MOCK_QNX") {
        return jsonResponse({ characters: 77, sent: ["Q only"], not_sent: ["API keys"] });
      }
      if (url === "/api/projects/proj-p/tutor/consent" && opts.method === "PUT") return dConsentP.promise;
      if (url.includes("/tutor/thread")) {
        return jsonResponse({ messages: [{ role: "user", content: "Old P msg", target: "MOCK_QNX" }] });
      }
      if (url === "/api/secrets/tutor") {
        return jsonResponse({ gemini: { configured: false }, openai: { configured: false }, anthropic: { configured: false } });
      }
      return jsonResponse({});
    });

    const panel = mountTutor({
      projectId: "proj-p",
      target: "MOCK_QNX",
      runId: null,
      consent: false,
      onConsentChange,
      onClose: vi.fn(),
    });
    await flush();

    // Type draft question and select Gemini and toggle consent on P (held in flight)
    findOne(panel.tree(), (n) => n.type === "select", "provider select").props.onChange({ target: { value: "gemini" } });
    findOne(panel.tree(), (n) => n.type === "input" && n.props.className === "grow").props.onChange({ target: { value: "Draft for P" } });
    findOne(panel.tree(), (n) => n.type === "input" && n.props.type === "checkbox").props.onChange({ target: { checked: true } });
    await flush();

    // Switch to Project Q while P's context & consent are still pending
    panel.rerender({
      projectId: "proj-q",
      target: "MOCK_QNX",
      runId: null,
      consent: false,
      onConsentChange,
      onClose: vi.fn(),
    });
    await flush();

    // Draft cleared immediately, Q's preview shown
    expect(findOne(panel.tree(), (n) => n.type === "input" && n.props.className === "grow").props.value).toBe("");
    expect(panel.text()).toContain("Q only");

    // Now delayed P context and P consent resolve -> must NOT overwrite Q's preview or consent!
    dCtxP.resolve(jsonResponse({ characters: 999, sent: ["LEAKED P"], not_sent: ["API keys"] }));
    dConsentP.resolve(jsonResponse({ project_id: "proj-p", tutor_consent: true }));
    await flush();

    expect(panel.text()).not.toContain("LEAKED P");
    expect(panel.text()).toContain("Q only");
    expect(onConsentChange).not.toHaveBeenCalled();

    // Toggling visibility (hidden container pattern) preserves state with 0 extra network calls
    const callCountBefore = globalThis.fetch.mock.calls.length;
    findOne(panel.tree(), (n) => n.type === "input" && n.props.className === "grow").props.onChange({ target: { value: "Keep draft" } });
    await flush();
    expect(findOne(panel.tree(), (n) => n.type === "input" && n.props.className === "grow").props.value).toBe("Keep draft");
    expect(findOne(panel.tree(), (n) => n.type === "select").props.value).toBe("gemini");
    expect(globalThis.fetch.mock.calls.length).toBe(callCountBefore);
  });
});
