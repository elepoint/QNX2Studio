import React, { useCallback, useEffect, useRef, useState } from "react";
import { canSendTutorQuestion, makeGate } from "./studioUtils.js";

const PROVIDERS = { gemini: "Gemini", openai: "OpenAI", anthropic: "Anthropic" };

async function call(path, options = {}, signal) {
  const response = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" }, signal, ...options,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  let body = null;
  try { body = await response.json(); } catch { /* empty */ }
  if (!response.ok) throw Object.assign(new Error(body?.reason ?? response.statusText), { body });
  return body;
}

/**
 * Read-only tutor. One thread per (project, target). When either changes, the scope token
 * changes and any reply still in flight is dropped instead of being shown under the new selection.
 */
export default function TutorPanel({ projectId, target, runId, consent, onConsentChange, onClose }) {
  const [keys, setKeys] = useState({});
  const [provider, setProvider] = useState("openai");
  const [messages, setMessages] = useState([]);
  const [preview, setPreview] = useState(null);
  const [question, setQuestion] = useState("");
  const [keyText, setKeyText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const scope = useRef(0);
  const contextGate = useRef(makeGate());
  const consentGate = useRef(makeGate());
  const abort = useRef(null);

  const load = useCallback(async () => {
    scope.current += 1;
    contextGate.current.next();
    consentGate.current.next();
    const token = scope.current;
    abort.current?.abort();
    abort.current = new AbortController();
    setMessages([]); setQuestion(""); setPreview(null); setError(null); setBusy(false);
    try {
      const [thread, status] = await Promise.all([
        call(`/projects/${projectId}/tutor/thread?target=${target}`, {}, abort.current.signal),
        call("/secrets/tutor", {}, abort.current.signal),
      ]);
      if (token === scope.current) { setMessages(thread.messages); setKeys(status); }
    } catch (e) { if (e.name !== "AbortError" && token === scope.current) setError(e.message); }
  }, [projectId, target]);

  useEffect(() => { load(); return () => abort.current?.abort(); }, [load]);

  useEffect(() => {
    let cancelled = false;
    const token = scope.current;
    const ctxToken = contextGate.current.next();
    setPreview(null);
    call(`/projects/${projectId}/tutor/context?target=${target}${runId ? `&run_id=${runId}` : ""}`)
      .then((p) => {
        if (!cancelled && token === scope.current && contextGate.current.isCurrent(ctxToken)) setPreview(p);
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [projectId, target, runId]);

  const info = keys[provider];
  const canAsk = canSendTutorQuestion({ busy, question, consent, configured: !!info?.configured });

  async function send() {
    if (!canAsk) return;
    const token = scope.current;
    setBusy(true); setError(null);
    try {
      const reply = await call(`/projects/${projectId}/tutor/chat`, {
        method: "POST", body: { provider, target, run_id: runId, question },
      }, abort.current.signal);
      if (token !== scope.current) return; // the selection changed while waiting
      setMessages(reply.messages); setQuestion("");
    } catch (e) {
      if (e.name !== "AbortError" && token === scope.current) setError(`${e.body?.reason ?? e.message}`);
    }
    if (token === scope.current) setBusy(false);
  }

  async function saveKey() {
    try { setKeys(await call("/secrets/tutor", { method: "PUT", body: { provider, key: keyText } })); setKeyText(""); }
    catch (e) { setError(e.body?.reason ?? e.message); }
  }

  async function removeKey() {
    try { setKeys(await call(`/secrets/tutor/${provider}`, { method: "DELETE" })); }
    catch (e) { setError(e.body?.reason ?? e.message); }
  }

  async function toggleConsent(enabled) {
    const targetPid = projectId;
    const token = scope.current;
    const cToken = consentGate.current.next();
    try {
      await call(`/projects/${targetPid}/tutor/consent`, { method: "PUT", body: { enabled } });
      if (token === scope.current && consentGate.current.isCurrent(cToken)) {
        onConsentChange(targetPid, enabled);
      }
    } catch (e) {
      if (token === scope.current && consentGate.current.isCurrent(cToken)) {
        setError(e.body?.reason ?? e.message);
      }
    }
  }

  return (
    <section className="panel tutor">
      <div className="tutor-head">
        <h2>AI tutor <small>optional &middot; read only</small></h2>
        {onClose && <button type="button" aria-label="Close Assistant" onClick={onClose}>Close</button>}
      </div>
      <p className="note">Read-only tutor: it explains verified evidence and cannot edit files, build, or control QNX.</p>
      <div className="row">
        <label>Provider{" "}
          <select value={provider} onChange={(e) => setProvider(e.target.value)}>
            {Object.entries(PROVIDERS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        </label>
        <span className={`chip ${info?.configured ? "ok" : "muted"}`}>{info?.configured ? `key: ${info.masked} (${info.source})` : "no key configured"}</span>
      </div>
      <details>
        <summary>Local key (stored on this computer only)</summary>
        <div className="row">
          <input type="password" autoComplete="off" value={keyText} placeholder="paste API key" onChange={(e) => setKeyText(e.target.value)} />
          <button disabled={!keyText} onClick={saveKey}>Save key</button>
          <button disabled={info?.source !== "local"} onClick={removeKey}>Delete local key</button>
        </div>
      </details>
      <label className="consent">
        <input type="checkbox" checked={!!consent} onChange={(e) => toggleConsent(e.target.checked)} />
        <span>Allow sending the items below to the selected provider for this project</span>
      </label>
      {preview && (
        <details open>
          <summary>What is sent ({preview.characters} characters per question)</summary>
          <p>Sent: {preview.sent.join("; ")}.</p>
          <p>Never sent: {preview.not_sent.join("; ")}.</p>
        </details>
      )}
      <ul className="chat" aria-live="polite">
        {messages.map((m, i) => (
          <li key={i} className={m.role}>
            <strong>{m.role === "user" ? "You" : `${PROVIDERS[m.provider] ?? "Tutor"} (${m.model})`}</strong>
            <span className="badges">{m.run_id ?? "no run"} &middot; {m.build_id ?? "no build"} &middot; {m.target}</span>
            <div className="text">{m.content}</div>
          </li>
        ))}
      </ul>
      {error && <p className="warn-text" role="alert">{error}</p>}
      <div className="tutor-composer">
        <div className="row">
          <input className="grow" value={question} maxLength={2000} placeholder={runId ? `Ask about ${runId}` : "Ask about the observed values"}
            onChange={(e) => setQuestion(e.target.value)} onKeyDown={(e) => e.key === "Enter" && canAsk && send()} />
          <button className="primary" disabled={!canAsk} onClick={send}>Ask</button>
        </div>
        {!consent && <p className="note">Turn on the permission above to enable questions. The lab works fully without this panel.</p>}
      </div>
    </section>
  );
}
