import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DrawingCanvas from "./DrawingCanvas.jsx";
import TutorPanel from "./TutorPanel.jsx";
import {
  TARGETS, accessBadge, describeObservation, describeSignalSource, diffKinds, formatCompareInput,
  formatValue, locateFunction, makeGate, parseQueue, runsForTarget, saveStateLabel,
} from "./studioUtils.js";

async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  let body = null;
  try { body = await response.json(); } catch { /* empty body */ }
  if (!response.ok) throw Object.assign(new Error(body?.reason ?? response.statusText), { status: response.status, body });
  return body;
}

export default function App() {
  const [view, setView] = useState("learn");
  const [templates, setTemplates] = useState([]);
  const [projects, setProjects] = useState([]);
  const [project, setProject] = useState(null);
  const [source, setSource] = useState(null);
  const [text, setText] = useState("");
  const [conflict, setConflict] = useState(null);
  const [target, setTarget] = useState("MOCK_QNX");
  const [observation, setObservation] = useState(null);
  const [drawing, setDrawing] = useState(null);
  const [runs, setRuns] = useState([]);
  const [explanation, setExplanation] = useState(null);
  const [selection, setSelection] = useState(null);
  const [cmpA, setCmpA] = useState(null);
  const [cmpB, setCmpB] = useState(null);
  const [comparison, setComparison] = useState(null);
  const [evidence, setEvidence] = useState(null);
  const [queueText, setQueueText] = useState("4");
  const [newName, setNewName] = useState("My first line");
  const [selected, setSelected] = useState(true);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(null);
  const [openSeq, setOpenSeq] = useState(0);
  const gate = useRef(makeGate());
  const explainGate = useRef(makeGate());
  const compareGate = useRef(makeGate());
  const obsGate = useRef(makeGate());
  const loadGate = useRef(makeGate());
  const scope = useRef(0);

  // A selected run only counts for the project and target it was chosen under.
  const selectedRun = selection && selection.target === target && selection.project === project?.project_id ? selection.id : null;
  const setSelectedRun = useCallback(
    (id) => setSelection(id ? { target, project: project?.project_id, id } : null),
    [target, project?.project_id],
  );

  const dirty = source !== null && text !== source.content;
  const projectId = project?.project_id;

  const guarded = useCallback((token, fn) => (...args) => { if (gate.current.isCurrent(token)) fn(...args); }, []);

  // Every project or target switch starts a new scope; answers from older scopes are dropped.
  const refreshProject = useCallback(async (id, tgt, token) => {
    const ok = (fn) => guarded(token, fn);
    try {
      const [p, r] = await Promise.all([api(`/projects/${id}`), api(`/projects/${id}/runs`)]);
      ok(() => { setProject(p); setRuns(r); })();
    } catch (e) { ok(() => setMessage(`Could not load project: ${e.message}`))(); }
  }, [guarded]);

  const refreshObservation = useCallback(async () => {
    if (!projectId) return;
    const scopeToken = scope.current;
    const reqToken = obsGate.current.next();
    try {
      const obs = await api(`/observe/conv1?project_id=${projectId}&target=${target}`);
      if (gate.current.isCurrent(scopeToken) && obsGate.current.isCurrent(reqToken)) setObservation(obs);
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && obsGate.current.isCurrent(reqToken)) {
        setMessage(`Observation failed: ${e.message}`);
      }
    }
  }, [projectId, target]);

  const refreshExplain = useCallback(async (runId) => {
    if (!projectId) return;
    const scopeToken = scope.current;
    const reqToken = explainGate.current.next();
    try {
      const qs = `target=${target}${runId ? `&run_id=${runId}` : ""}`;
      const data = await api(`/projects/${projectId}/explain?${qs}`);
      if (gate.current.isCurrent(scopeToken) && explainGate.current.isCurrent(reqToken)) setExplanation(data);
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && explainGate.current.isCurrent(reqToken)) setExplanation(null);
    }
  }, [projectId, target]);

  useEffect(() => {
    api("/templates").then(setTemplates).catch(() => {});
    api("/projects").then(setProjects).catch(() => {});
    api("/mode").then((m) => setTarget(m.live_target_mode ? "LIVE_QNX" : "MOCK_QNX")).catch(() => {});
  }, []);

  useEffect(() => {
    scope.current = gate.current.next();
    explainGate.current.next();
    compareGate.current.next();
    obsGate.current.next();
    setBusy(false);
    setObservation(null); setExplanation(null); setSelection(null); setComparison(null); setCmpA(null); setCmpB(null); setEvidence(null);
    if (projectId) {
      refreshProject(projectId, target, scope.current);
    }
  }, [projectId, target, openSeq, refreshProject]);

  useEffect(() => {
    if (!projectId) return undefined;
    refreshObservation();
    const timer = setInterval(refreshObservation, 3000);
    return () => clearInterval(timer);
  }, [projectId, target, openSeq, refreshObservation]);

  useEffect(() => { refreshExplain(selectedRun); }, [refreshExplain, selectedRun, runs.length, openSeq]);

  useEffect(() => {
    if (!projectId) { setDrawing(null); return; }
    const token = scope.current;
    api(`/projects/${projectId}/drawing`).then(guarded(token, setDrawing)).catch(() => {});
  }, [projectId, guarded]);

  async function loadProject(id) {
    const loadToken = loadGate.current.next();
    try {
      const [p, s] = await Promise.all([api(`/projects/${id}`), api(`/projects/${id}/source`)]);
      if (!loadGate.current.isCurrent(loadToken)) return;
      setProject(p); setRuns(p.runs ?? []); setSource(s); setText(s.content); setConflict(null); setMessage(null);
      setEvidence(null); setSelection(null); setCmpA(null); setCmpB(null); setComparison(null);
      setExplanation(null); setObservation(null);
      setOpenSeq((n) => n + 1);
      setView("work");
    } catch (e) {
      if (loadGate.current.isCurrent(loadToken)) setMessage(`Could not load project: ${e.message}`);
    }
  }

  function leaveGuard(action) {
    if (dirty) setPending(() => action); else action();
  }

  async function createProject() {
    setBusy(true);
    try {
      const created = await api("/projects", { method: "POST", body: { display_name: newName } });
      setProjects(await api("/projects"));
      await loadProject(created.project_id);
    } catch (e) { setMessage(`Create failed: ${e.body?.reason ?? e.message}`); }
    setBusy(false);
  }

  async function save(force = false) {
    try {
      const saved = await api(`/projects/${projectId}/source`, {
        method: "PUT", body: { content: text, expected_sha256: source.sha256, force },
      });
      setSource(saved); setConflict(null); setMessage("Saved.");
      return true;
    } catch (e) {
      if (e.status === 409) { setConflict(e.body); setMessage("control.c changed on disk outside the workbench."); }
      else setMessage(`Save failed: ${e.body?.reason ?? e.message}`);
      return false;
    }
  }

  async function reloadFromDisk() {
    const s = await api(`/projects/${projectId}/source`);
    setSource(s); setText(s.content); setConflict(null); setMessage("Loaded the file from disk.");
  }

  async function buildDeploy() {
    if (dirty && !(await save())) return;
    const scopeToken = scope.current;
    setBusy(true); setMessage(`Building for ${target} ...`);
    try {
      const build = await api(`/projects/${projectId}/build`, { method: "POST", body: { target } });
      if (!gate.current.isCurrent(scopeToken)) return;
      setEvidence({ kind: "build", record: build });
      setMessage(build.status === "ready" ? `Build ${build.build_id} is ready on ${target}.`
        : `Build ${build.build_id} failed at ${build.failed_stage}. No older binary will be run.`);
      await refreshProject(projectId, target, scopeToken);
    } catch (e) {
      if (gate.current.isCurrent(scopeToken)) {
        setMessage(e.body?.reason === "INCOMPLETE_STARTER" ? e.body.hint : `Build refused: ${e.body?.reason ?? e.message}`);
      }
    } finally {
      if (gate.current.isCurrent(scopeToken)) setBusy(false);
    }
  }

  async function publishAndRun() {
    const depth = parseQueue(queueText);
    if (depth === null) { setMessage("Queue depth must be a whole number from 0 to 20."); return; }
    const scopeToken = scope.current;
    setBusy(true); setMessage(`Publishing ${depth} and running on ${target} ...`);
    try {
      const run = await api(`/projects/${projectId}/run`, { method: "POST", body: { target, publish_input: true, queue_depth: depth } });
      if (!gate.current.isCurrent(scopeToken)) return;
      setEvidence({ kind: "run", record: run });
      setSelectedRun(run.run_id);
      setMessage(run.status === "ok" ? `Run ${run.run_id}: target ${run.decision.target_speed_pct}%.`
        : `Run ${run.run_id} failed at ${run.error_stage}: ${run.reason}${run.exit_code !== null && run.exit_code !== undefined ? ` (exit ${run.exit_code})` : ""}.`);
      await refreshProject(projectId, target, scopeToken);
      refreshObservation();
    } catch (e) {
      if (gate.current.isCurrent(scopeToken)) {
        const hint = e.body?.hint ? ` — ${e.body.hint}` : "";
        setMessage(`Run refused: ${e.body?.reason ?? e.message}${e.body?.failed_stage ? ` (${e.body.failed_stage})` : ""}${hint}`);
      }
    } finally {
      if (gate.current.isCurrent(scopeToken)) setBusy(false);
    }
  }

  function selectRun(run) {
    setSelectedRun(run.run_id);
    setEvidence({ kind: "run", record: run });
  }

  function pickCompareA(id) {
    setCmpA(id);
    setComparison(null);
    compareGate.current.next();
  }

  function pickCompareB(id) {
    setCmpB(id);
    setComparison(null);
    compareGate.current.next();
  }

  async function compare() {
    if (!cmpA || !cmpB) return;
    const scopeToken = scope.current;
    const reqToken = compareGate.current.next();
    try {
      const data = await api(`/projects/${projectId}/compare?run_a=${cmpA}&run_b=${cmpB}`);
      if (gate.current.isCurrent(scopeToken) && compareGate.current.isCurrent(reqToken)) setComparison(data);
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && compareGate.current.isCurrent(reqToken)) {
        setComparison(null);
        setMessage(`Compare refused: ${e.body?.reason ?? e.message}`);
      }
    }
  }

  function switchTarget(next) {
    if (next !== target) setTarget(next);
  }

  const tRuns = useMemo(() => runsForTarget(runs, target).slice().reverse(), [runs, target]);
  const status = describeObservation(observation);
  const where = useMemo(() => locateFunction(text), [text]);
  const readOnlyExample = templates[0]?.example_source;

  return (
    <div className="app">
      <header className="top">
        <strong className="brand">QNX2Studio</strong>
        <nav>
          {["learn", "create", "open"].map((v) => (
            <button key={v} className={view === v ? "on" : ""}
              onClick={() => leaveGuard(() => { setView(v); if (v === "open") api("/projects").then(setProjects); })}>
              {v[0].toUpperCase() + v.slice(1)}
            </button>
          ))}
          {project && <button className={view === "work" ? "on" : ""} onClick={() => setView("work")}>Workbench</button>}
        </nav>
        <div className="status-bar">
          {project && <span className="chip">{project.display_name}</span>}
          {project && <span className={`chip ${conflict ? "bad" : dirty ? "warn" : "ok"}`}>{saveStateLabel({ dirty, conflict: !!conflict })}</span>}
          <span className="chip">
            <label>Target{" "}
              <select value={target} onChange={(e) => leaveGuard(() => switchTarget(e.target.value))}>
                {TARGETS.map((t) => <option key={t}>{t}</option>)}
              </select>
            </label>
          </span>
          <span className="chip ok" title="Changes to the target are blocked in this mode">{accessBadge(observation)}</span>
        </div>
      </header>

      {message && <div className="banner" role="status">{message}</div>}

      {pending && (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modal-box">
            <p>You have unsaved changes in control.c.</p>
            <button onClick={async () => { if (await save()) { const a = pending; setPending(null); a(); } else setPending(null); }}>Save and continue</button>
            <button onClick={() => { const a = pending; setPending(null); setText(source.content); a(); }}>Discard changes</button>
            <button onClick={() => setPending(null)}>Cancel</button>
          </div>
        </div>
      )}

      {view === "learn" && (
        <section className="page">
          <h1>Build your first control app on QNX</h1>
          <p>A virtual conveyor, Conv1, has items waiting in front of it. You write one C function that chooses the target
            belt speed (percent of maximum). The app reads the queue once, publishes one value, and exits.
            The value is a request; it does not mean a physical belt moved.</p>
          <ol>
            <li>Empty queue: stop (0%). 1 to 4 items: 30%. 5 or more: 70%.</li>
            <li>Build, deploy and run it with input 4. Predict the answer first.</li>
            <li>Change the threshold from 5 to 3, run again with the same input, and compare A with B.</li>
          </ol>
          <h3>Reference answer (read only)</h3>
          <pre className="code">{readOnlyExample ?? "Loading"}</pre>
          <button onClick={() => setView("create")}>Make my own copy</button>
        </section>
      )}

      {view === "create" && (
        <section className="page">
          <h1>New QNX app</h1>
          <p>Template: Conveyor Conv1. You get your own copy of the source; the template is never changed.</p>
          <label>Project name <input value={newName} maxLength={80} onChange={(e) => setNewName(e.target.value)} /></label>{" "}
          <button disabled={busy || !newName.trim()} onClick={createProject}>Create project</button>
        </section>
      )}

      {view === "open" && (
        <section className="page">
          <h1>Open a project</h1>
          {projects.length === 0 && <p>No projects yet. Use Create to start your first one.</p>}
          <table>
            <thead><tr><th>Name</th><th>Saved</th><th /></tr></thead>
            <tbody>
              {projects.map((p) => (
                <tr key={p.project_id}>
                  <td>{p.display_name}<br /><small>{p.project_id}</small></td>
                  <td>{p.updated_at}</td>
                  <td><button onClick={() => loadProject(p.project_id)}>Open</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {view === "work" && project && source && (
        <main className="work">
          <section className="panel editor">
            <h2>src/control.c <small>{where ? `choose_speed_pct lines ${where.start}-${where.end}` : "choose_speed_pct not found"}</small></h2>
            <textarea spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} aria-label="control.c" />
            {conflict && (
              <div className="conflict" role="alert">
                <p>The file on disk was changed outside the workbench. Nothing was overwritten.</p>
                <button onClick={reloadFromDisk}>Load the disk version</button>
                <button onClick={() => save(true)}>Overwrite disk with mine</button>
                <button onClick={() => setConflict(null)}>Keep editing</button>
              </div>
            )}
            <div className="row">
              <button disabled={!dirty || busy} onClick={() => save()}>Save</button>
              <button disabled={busy} onClick={reloadFromDisk}>Reload from disk</button>
              <button className="primary" disabled={busy} onClick={buildDeploy}>Build &amp; Deploy</button>
            </div>
            <div className="row">
              <label>Queue depth (0-20) <input className="num" value={queueText} inputMode="numeric" onChange={(e) => setQueueText(e.target.value)} /></label>
              <button className="primary" disabled={busy} onClick={publishAndRun}>Publish Input &amp; Run</button>
            </div>
            <details className="evidence" open={!!evidence}>
              <summary>Command &amp; build evidence</summary>
              {!evidence && <p>Build or run to see the exact commands.</p>}
              {evidence && <EvidenceView evidence={evidence} />}
            </details>
          </section>

          <section className="panel board">
            <h2>Conv1 <small className={`tone-${status.tone}`}>{status.text}</small></h2>
            <DrawingCanvas drawing={drawing} observation={observation} selected={selected} onSelect={() => setSelected(true)} />
            {selected && <Inspector observation={observation} where={where} project={project} runs={tRuns} />}
          </section>

          <section className="panel explain">
            <h2>Explanation <small>no API key needed</small></h2>
            {explanation ? <Explanation data={explanation} /> : <p>Loading</p>}
          </section>

          <TutorPanel projectId={projectId} target={target} runId={selectedRun} consent={project.tutor_consent}
            onConsentChange={(enabled) => setProject((p) => ({ ...p, tutor_consent: enabled }))} />

          <section className="panel history">
            <h2>Runs on {target}</h2>
            {tRuns.length === 0 ? <p>No runs on {target} yet.</p> : (
              <table>
                <thead><tr><th>Run</th><th>Build</th><th>In</th><th>Out</th><th>Write</th><th>Result</th><th /></tr></thead>
                <tbody>
                  {tRuns.map((r) => (
                    <tr key={r.run_id} className={selectedRun === r.run_id ? "sel" : ""}>
                      <td>{r.run_id}</td><td>{r.build_id}</td><td>{
                        r.input?.input_match === false
                          ? `${r.input.requested_queue_depth}\u2192${r.input.app_queue_depth}`
                          : (r.input?.app_queue_depth ?? (
                            r.input?.requested_queue_depth !== null && r.input?.requested_queue_depth !== undefined
                              ? `${r.input.requested_queue_depth} (req)`
                              : (r.input?.queue_depth ?? "\u2014")
                          ))
                      }</td>
                      <td>{r.decision.target_speed_pct ?? "\u2014"}</td><td>{String(r.write_ok)}</td>
                      <td>{r.status}{r.reason ? ` (${r.reason})` : ""}</td>
                      <td>
                        <button onClick={() => selectRun(r)}>Explain</button>
                        <button className={cmpA === r.run_id ? "on" : ""} onClick={() => pickCompareA(r.run_id)}>A</button>
                        <button className={cmpB === r.run_id ? "on" : ""} onClick={() => pickCompareB(r.run_id)}>B</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <button disabled={!cmpA || !cmpB} onClick={compare}>Compare A and B</button>
            {comparison && <Comparison data={comparison} />}
          </section>
        </main>
      )}
    </div>
  );
}

function Inspector({ observation, where, project, runs }) {
  const s = observation?.signals;
  const linkedRunId = observation?.run_attribution?.run_id;
  const linkedRun = linkedRunId ? (runs ?? []).find((r) => r.run_id === linkedRunId) ?? null : null;
  const rows = [
    ["QueueDepth", s?.queue_depth, "items", describeSignalSource(observation, "queue_depth", linkedRun)],
    ["TargetSpeedPct", s?.target_speed_pct, "%", describeSignalSource(observation, "target_speed_pct", linkedRun)],
  ];
  return (
    <div className="inspector">
      <table>
        <thead><tr><th>Signal</th><th>Path</th><th>Value</th><th>State</th><th>Linked run</th></tr></thead>
        <tbody>
          {rows.map(([name, sig, unit, who]) => (
            <tr key={name}>
              <td>{name}</td><td><code>{sig?.path ?? "\u2014"}</code></td>
              <td>{formatValue(sig)} {sig?.state === "VALID" ? unit : ""}</td>
              <td>{sig?.state ?? "\u2014"}{sig?.state === "STALE" ? ` (last ${sig.last_observed_raw} at ${sig.last_observed_at})` : ""}</td>
              <td>{who}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>Observed at {observation?.observed_at ?? "\u2014"} &middot; controller status: {observation?.controller_status ?? "\u2014"}
        {" \u00b7 "}code: src/control.c{where ? `:${where.start}` : ""} &middot; project {project.project_id}</p>
    </div>
  );
}

function Explanation({ data }) {
  const exitText = data.exit_code !== null && data.exit_code !== undefined ? ` · exit ${data.exit_code}` : "";
  const reasonText = data.reason ? ` · ${data.reason}${data.error_stage ? ` (${data.error_stage})` : ""}` : "";
  return (
    <div>
      <p><strong>{data.headline}</strong>{data.mode === "RUN_EVIDENCE" ? <small>{exitText}{reasonText}</small> : null}</p>
      <ol className="steps">
        {data.steps.map((s) => (
          <li key={s.key}>
            <h4>{s.title}</h4>
            <p>{s.text}</p>
            {s.function && (
              <>
                {s.source_changed_since_run && <p className="warn-text">Your editor has changed since this run; the code below is what actually ran.</p>}
                <pre className="code">{s.function.text}</pre>
                <small>build {data.build_id} &middot; lines {s.function.start_line}-{s.function.end_line} &middot; binary {s.binary_sha256?.slice(0, 12)}</small>
              </>
            )}
            {s.verdict && (
              <p>
                Verdict: <strong>{s.verdict}</strong>
                {s.exit_code !== null && s.exit_code !== undefined ? ` (exit ${s.exit_code})` : ""}
                {s.current_value_note ? ` - ${s.current_value_note}` : ""}
              </p>
            )}
            {s.inputs?.length > 0 && <p>Try inputs: {s.inputs.join(", ")}</p>}
          </li>
        ))}
      </ol>
    </div>
  );
}

function EvidenceView({ evidence }) {
  const r = evidence.record;
  return (
    <div>
      <p>
        {evidence.kind === "build" ? `build ${r.build_id}` : `run ${r.run_id} (build ${r.build_id})`} on {r.target}
        {" \u00b7 "}{r.status}
        {evidence.kind === "run" && r.exit_code !== null && r.exit_code !== undefined ? ` \u00b7 exit ${r.exit_code}` : ""}
        {evidence.kind === "run" && r.reason ? ` \u00b7 ${r.reason}${r.error_stage ? ` (${r.error_stage})` : ""}` : ""}
      </p>
      <p><small>source sha256 {r.source_sha256}<br />binary sha256 {r.binary_sha256 ?? "\u2014"}
        {r.remote_path ? <><br />guest path {r.remote_path}</> : null}</small></p>
      {r.commands.map((c, i) => (
        <div key={i} className="cmd">
          <code>{c.argv.join(" ")}</code>
          <small> exit {c.exit_code}</small>
          {c.stderr && <pre>{c.stderr}</pre>}
          {c.stdout && <pre>{c.stdout}</pre>}
        </div>
      ))}
    </div>
  );
}

function Comparison({ data }) {
  const fmtFail = (side) => (side.reason ? `${side.reason}${side.error_stage ? ` (${side.error_stage})` : ""}` : "\u2014");
  const fmtRaw = (v) => (v !== null && v !== undefined && v !== "" ? v : "\u2014");
  const fmtObs = (side) => `Target: ${fmtRaw(side.observed)}, Queue: ${fmtRaw(side.observed_queue_depth)}`;
  const rows = [
    ["Run", data.a.run_id, data.b.run_id],
    ["Build", data.a.build_id, data.b.build_id],
    ["Status", data.a.status, data.b.status],
    ["Exit code", data.a.exit_code, data.b.exit_code],
    ["Failure", fmtFail(data.a), fmtFail(data.b)],
    ["Input", formatCompareInput(data.a), formatCompareInput(data.b)],
    ["Decision %", data.a.decision, data.b.decision],
    ["write_ok", String(data.a.write_ok), String(data.b.write_ok)],
    ["QPP re-read", fmtObs(data.a), fmtObs(data.b)],
    ["Attribution", data.a.attribution_note ?? String(data.a.attributed), data.b.attribution_note ?? String(data.b.attributed)],
    ["Binary", data.a.binary_sha256?.slice(0, 12), data.b.binary_sha256?.slice(0, 12)],
  ];
  return (
    <div>
      {data.note && <p className="warn-text">{data.note}</p>}
      <table>
        <thead><tr><th /><th>A</th><th>B</th></tr></thead>
        <tbody>{rows.map(([k, a, b]) => <tr key={k}><td>{k}</td><td>{a ?? "\u2014"}</td><td>{b ?? "\u2014"}</td></tr>)}</tbody>
      </table>
      <pre className="diff">
        {diffKinds(data.diff).map((l, i) => <div key={i} className={`d-${l.kind}`}>{l.text}</div>)}
      </pre>
    </div>
  );
}
