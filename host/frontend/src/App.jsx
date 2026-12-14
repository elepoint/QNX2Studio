import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DrawingCanvas from "./DrawingCanvas.jsx";
import TutorPanel from "./TutorPanel.jsx";
import {
  TARGETS, accessBadge, buildDisconnectedObservation, buildRefreshingObservation,
  currentValueNoteForStep, describeObservation, describeSignalSource, diffKinds,
  formatCompareInput, formatValue, formatWriteStatus, locateFunction, makeGate,
  observedNowText, parseQueue, runsForTarget, saveStateLabel,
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
  const [modalSaving, setModalSaving] = useState(false);
  const [reloading, setReloading] = useState(false);
  const [pending, setPending] = useState(null);
  const [openSeq, setOpenSeq] = useState(0);
  const [scopeSeq, setScopeSeq] = useState(0);
  const [activeTab, setActiveTab] = useState("analysis");
  const [assistantOpen, setAssistantOpen] = useState(false);
  const gate = useRef(makeGate());
  const saveGate = useRef(makeGate());
  const sourceWriteGate = useRef(makeGate());
  const projGate = useRef(makeGate());
  const drawingGate = useRef(makeGate());
  const explainGate = useRef(makeGate());
  const compareGate = useRef(makeGate());
  const obsGate = useRef(makeGate());
  const loadGate = useRef(makeGate());
  const scope = useRef(0);
  const pendingSeqRef = useRef(0);
  const projectIdRef = useRef(null);
  const textRef = useRef("");
  const targetTouchedRef = useRef(false);

  const updateText = useCallback((next) => {
    textRef.current = next;
    setText(next);
  }, []);

  const bumpScope = useCallback((syncState = true) => {
    scope.current = gate.current.next();
    saveGate.current.next();
    projGate.current.next();
    explainGate.current.next();
    compareGate.current.next();
    obsGate.current.next();
    if (syncState) setScopeSeq(scope.current);
    return scope.current;
  }, []);

  // A selected run only counts for the project and target it was chosen under.
  const selectedRun = selection && selection.target === target && selection.project === project?.project_id ? selection.id : null;
  const setSelectedRun = useCallback(
    (id) => setSelection(id ? { target, project: project?.project_id, id } : null),
    [target, project?.project_id],
  );

  const dirty = source !== null && text !== source.content;
  const projectId = project?.project_id;
  projectIdRef.current = projectId;

  const guarded = useCallback((token, fn) => (...args) => { if (gate.current.isCurrent(token)) fn(...args); }, []);

  // Every project or target switch starts a new scope; answers from older scopes are dropped.
  const refreshProject = useCallback(async (id, tgt, token) => {
    if (!id || !gate.current.isCurrent(token)) return;
    const reqToken = projGate.current.next();
    try {
      const [p, r] = await Promise.all([api(`/projects/${id}`), api(`/projects/${id}/runs`)]);
      if (gate.current.isCurrent(token) && projGate.current.isCurrent(reqToken)) {
        setProject(p); setRuns(r);
      }
    } catch (e) {
      if (gate.current.isCurrent(token) && projGate.current.isCurrent(reqToken)) {
        setMessage(`Could not load project: ${e.message}`);
      }
    }
  }, []);

  const refreshObservation = useCallback(async (pid = projectId, tgt = target, scopeToken = scope.current) => {
    if (!pid || !gate.current.isCurrent(scopeToken)) return;
    const reqToken = obsGate.current.next();
    try {
      const obs = await api(`/observe/conv1?project_id=${pid}&target=${tgt}`);
      if (gate.current.isCurrent(scopeToken) && obsGate.current.isCurrent(reqToken)) {
        setObservation(obs);
        setMessage((m) => (m && m.startsWith("Observation failed:") ? null : m));
      }
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && obsGate.current.isCurrent(reqToken)) {
        setObservation((prev) => buildDisconnectedObservation(prev, pid, tgt));
        setMessage(`Observation failed: ${e.message}`);
      }
    }
  }, [projectId, target]);

  const refreshExplain = useCallback(async (runId, pid = projectId, tgt = target, scopeToken = scope.current) => {
    if (!pid || !gate.current.isCurrent(scopeToken)) return;
    const reqToken = explainGate.current.next();
    try {
      const qs = `target=${tgt}${runId ? `&run_id=${runId}` : ""}`;
      const data = await api(`/projects/${pid}/explain?${qs}`);
      if (gate.current.isCurrent(scopeToken) && explainGate.current.isCurrent(reqToken)) setExplanation(data);
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && explainGate.current.isCurrent(reqToken)) setExplanation(null);
    }
  }, [projectId, target]);

  useEffect(() => {
    api("/templates").then(setTemplates).catch(() => {});
    api("/projects").then(setProjects).catch(() => {});
    api("/mode").then((m) => {
      if (!targetTouchedRef.current) setTarget(m.live_target_mode ? "LIVE_QNX" : "MOCK_QNX");
    }).catch(() => {});
  }, []);

  useEffect(() => {
    const token = bumpScope(false);
    setBusy(false);
    setModalSaving(false);
    setReloading(false);
    setMessage(null);
    setActiveTab("analysis");
    setObservation(null); setExplanation(null); setSelection(null); setComparison(null); setCmpA(null); setCmpB(null); setEvidence(null);
    if (projectId) {
      refreshProject(projectId, target, token);
    }
  }, [projectId, target, openSeq, bumpScope, refreshProject]);

  useEffect(() => {
    if (!projectId) return undefined;
    const token = scope.current;
    refreshObservation(projectId, target, token);
    const timer = setInterval(() => refreshObservation(projectId, target, token), 3000);
    return () => clearInterval(timer);
  }, [projectId, target, openSeq, scopeSeq, refreshObservation]);

  useEffect(() => {
    refreshExplain(selectedRun, projectId, target, scope.current);
  }, [refreshExplain, selectedRun, projectId, target, runs.length, openSeq, scopeSeq]);

  useEffect(() => {
    if (!projectId) {
      drawingGate.current.next();
      setDrawing(null);
      return;
    }
    const drawToken = drawingGate.current.next();
    api(`/projects/${projectId}/drawing`)
      .then((d) => {
        if (drawingGate.current.isCurrent(drawToken)) setDrawing(d);
      })
      .catch(() => {});
  }, [projectId, openSeq]);

  async function loadProject(id) {
    bumpScope(false);
    drawingGate.current.next();
    sourceWriteGate.current.next();
    setBusy(false);
    setModalSaving(false);
    setReloading(false);
    const loadToken = loadGate.current.next();
    try {
      const [p, s] = await Promise.all([api(`/projects/${id}`), api(`/projects/${id}/source`)]);
      if (!loadGate.current.isCurrent(loadToken)) return;
      projectIdRef.current = id;
      bumpScope(false);
      setProject(p); setRuns(p.runs ?? []); setSource({ ...s, project_id: id }); updateText(s.content);
      setConflict(null); setMessage(null); setPending(null); setBusy(false);
      setEvidence(null); setSelection(null); setCmpA(null); setCmpB(null); setComparison(null);
      setExplanation(null); setObservation(null); setDrawing(null);
      setActiveTab("analysis");
      setOpenSeq((n) => n + 1);
      setView("work");
    } catch (e) {
      if (loadGate.current.isCurrent(loadToken)) {
        setScopeSeq(scope.current);
        setMessage(`Could not load project: ${e.message}`);
      }
    }
  }

  function leaveGuard(action) {
    if (modalSaving) return;
    if (dirty) {
      pendingSeqRef.current += 1;
      setPending(() => action);
    } else {
      action();
    }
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

  async function saveSource({ force = false, scopeToken = scope.current, manageBusy = true } = {}) {
    const targetPid = projectId;
    const expectedSha = source?.sha256;
    const draft = textRef.current;
    if (!targetPid || !source || source.project_id !== targetPid || !gate.current.isCurrent(scopeToken)) {
      return { ok: false, stale: true };
    }
    const saveToken = saveGate.current.next();
    const writeToken = sourceWriteGate.current.next();
    if (manageBusy) setBusy(true);
    try {
      const saved = await api(`/projects/${targetPid}/source`, {
        method: "PUT", body: { content: draft, expected_sha256: expectedSha, force },
      });
      if (!gate.current.isCurrent(scopeToken) || !saveGate.current.isCurrent(saveToken)) {
        if (projectIdRef.current === targetPid && sourceWriteGate.current.isCurrent(writeToken)) {
          setSource({ ...saved, project_id: targetPid });
          setConflict(null);
          setMessage(textRef.current !== saved.content ? "Earlier save completed on disk; editor differs from disk." : "Saved.");
        }
        return { ok: false, stale: true };
      }
      setSource({ ...saved, project_id: targetPid });
      setConflict(null);
      const editedDuringSave = textRef.current !== draft;
      setMessage(editedDuringSave ? "Saved earlier edit; unsaved changes remain." : "Saved.");
      return { ok: true, saved, draft, editedDuringSave };
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && saveGate.current.isCurrent(saveToken)) {
        if (e.status === 409) {
          setConflict({ ...e.body, project_id: targetPid });
          setMessage("control.c changed on disk outside the workbench.");
        } else {
          setMessage(`Save failed: ${e.body?.reason ?? e.message}`);
        }
        return { ok: false, stale: false };
      }
      if (e.status === 409 && projectIdRef.current === targetPid && sourceWriteGate.current.isCurrent(writeToken)) {
        setConflict({ ...e.body, project_id: targetPid });
        setMessage("control.c changed on disk outside the workbench.");
      }
      return { ok: false, stale: true };
    } finally {
      if (manageBusy && gate.current.isCurrent(scopeToken) && saveGate.current.isCurrent(saveToken)) {
        setBusy(false);
      }
    }
  }

  async function save(force = false) {
    const res = await saveSource({ force });
    return res.ok;
  }

  async function reloadFromDisk() {
    const targetPid = projectId;
    const scopeToken = scope.current;
    if (!targetPid || !gate.current.isCurrent(scopeToken)) return;
    const startDraft = textRef.current;
    const saveToken = saveGate.current.next();
    const writeToken = sourceWriteGate.current.next();
    setReloading(true);
    setBusy(true);
    try {
      const s = await api(`/projects/${targetPid}/source`);
      if (!gate.current.isCurrent(scopeToken) || !saveGate.current.isCurrent(saveToken) || !sourceWriteGate.current.isCurrent(writeToken)) return;
      if (textRef.current !== startDraft) {
        setMessage("Reload cancelled because control.c changed while reloading.");
        return;
      }
      setSource({ ...s, project_id: targetPid });
      updateText(s.content);
      setConflict(null);
      setMessage("Loaded the file from disk.");
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && saveGate.current.isCurrent(saveToken)) {
        setMessage(`Reload failed: ${e.body?.reason ?? e.message}`);
      }
    } finally {
      if (gate.current.isCurrent(scopeToken) && saveGate.current.isCurrent(saveToken)) {
        setReloading(false);
        setBusy(false);
      }
    }
  }

  async function buildDeploy() {
    const targetPid = projectId;
    const targetTgt = target;
    const scopeToken = scope.current;
    if (!targetPid || !source || source.project_id !== targetPid || !gate.current.isCurrent(scopeToken)) return;
    const isDirtyNow = textRef.current !== source.content;
    setBusy(true);
    try {
      if (isDirtyNow) {
        const res = await saveSource({ force: false, scopeToken, manageBusy: false });
        if (!res.ok || !gate.current.isCurrent(scopeToken)) return;
        if (res.editedDuringSave) {
          setMessage("control.c changed while saving; click Build & Deploy again.");
          return;
        }
      }
      if (!gate.current.isCurrent(scopeToken)) return;
      setMessage(`Building for ${targetTgt} ...`);
      const build = await api(`/projects/${targetPid}/build`, { method: "POST", body: { target: targetTgt } });
      if (!gate.current.isCurrent(scopeToken)) return;
      setEvidence({ kind: "build", record: build });
      if (build.status !== "ready") setActiveTab("evidence");
      setMessage(build.status === "ready" ? `Build ${build.build_id} is ready on ${targetTgt}.`
        : `Build ${build.build_id} failed at ${build.failed_stage}. No older binary will be run.`);
      await refreshProject(targetPid, targetTgt, scopeToken);
    } catch (e) {
      if (gate.current.isCurrent(scopeToken)) {
        const hint = e.body?.hint ? ` — ${e.body.hint}` : "";
        setMessage(e.body?.reason === "INCOMPLETE_STARTER" ? e.body.hint : `Build refused: ${e.body?.reason ?? e.message}${hint}`);
      }
    } finally {
      if (gate.current.isCurrent(scopeToken)) setBusy(false);
    }
  }

  async function publishAndRun() {
    const depth = parseQueue(queueText);
    if (depth === null) { setMessage("Queue depth must be a whole number from 0 to 20."); return; }
    const targetPid = projectId;
    const targetTgt = target;
    const scopeToken = scope.current;
    if (!targetPid || !gate.current.isCurrent(scopeToken)) return;
    setBusy(true); setMessage(`Publishing ${depth} and running on ${targetTgt} ...`);
    try {
      const run = await api(`/projects/${targetPid}/run`, { method: "POST", body: { target: targetTgt, publish_input: true, queue_depth: depth } });
      if (!gate.current.isCurrent(scopeToken)) return;
      setEvidence({ kind: "run", record: run });
      setSelection({ target: targetTgt, project: targetPid, id: run.run_id });
      setActiveTab("analysis");
      setMessage(run.status === "ok" ? `Run ${run.run_id}: target ${run.decision.target_speed_pct}%.`
        : `Run ${run.run_id} failed at ${run.error_stage}: ${run.reason}${run.exit_code !== null && run.exit_code !== undefined ? ` (exit ${run.exit_code})` : ""}.`);
      await refreshProject(targetPid, targetTgt, scopeToken);
      if (!gate.current.isCurrent(scopeToken)) return;
      await refreshObservation(targetPid, targetTgt, scopeToken);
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
    if (run.run_id !== selectedRun) {
      explainGate.current.next();
      setExplanation(null);
    }
    setSelectedRun(run.run_id);
    setEvidence({ kind: "run", record: run });
    setActiveTab("analysis");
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
    const targetPid = projectId;
    const scopeToken = scope.current;
    const reqToken = compareGate.current.next();
    try {
      const data = await api(`/projects/${targetPid}/compare?run_a=${cmpA}&run_b=${cmpB}`);
      if (gate.current.isCurrent(scopeToken) && compareGate.current.isCurrent(reqToken)) {
        setComparison(data);
        setActiveTab("compare");
      }
    } catch (e) {
      if (gate.current.isCurrent(scopeToken) && compareGate.current.isCurrent(reqToken)) {
        setComparison(null);
        setMessage(`Compare refused: ${e.body?.reason ?? e.message}`);
      }
    }
  }

  function switchTarget(next) {
    targetTouchedRef.current = true;
    if (next !== target) {
      bumpScope(false);
      setMessage(null);
      setTarget(next);
    }
  }

  const tRuns = useMemo(() => runsForTarget(runs, target).slice().reverse(), [runs, target]);
  const status = describeObservation(observation);
  const where = useMemo(() => locateFunction(text), [text]);
  const readOnlyExample = templates[0]?.example_source;

  const tabContext = activeTab === "analysis"
    ? (explanation?.run_id ? `${explanation.run_id}${explanation.build_id ? ` \u00b7 ${explanation.build_id}` : ""}` : "Observed only")
    : activeTab === "compare"
      ? (comparison ? `${comparison.a.run_id} vs ${comparison.b.run_id}` : (cmpA || cmpB ? `${cmpA ?? "\u2014"} vs ${cmpB ?? "\u2014"}` : "Select A and B"))
      : (evidence ? (evidence.kind === "build" ? `build ${evidence.record.build_id}` : `${evidence.record.run_id} \u00b7 ${evidence.record.build_id}`) : "No build or run yet");

  return (
    <div className={`app${view === "work" && project && source ? " is-work" : ""}`}>
      <header className="top">
        <strong className="brand">
          <svg aria-hidden="true" viewBox="0 0 36 36" width="36" height="36">
            <rect width="36" height="36" rx="10" fill="currentColor" />
            <path d="M6 22h7V12h10v10h7" fill="none" stroke="white" strokeWidth="3" strokeLinejoin="round" />
          </svg>
          QNX2Studio
        </strong>
        <nav>
          {["learn", "create", "open"].map((v) => (
            <button key={v} className={view === v ? "on" : ""}
              onClick={() => leaveGuard(() => { setView(v); if (v === "open") api("/projects").then(setProjects).catch(() => {}); })}>
              {v[0].toUpperCase() + v.slice(1)}
            </button>
          ))}
          {project && <button className={view === "work" ? "on" : ""} onClick={() => { if (!modalSaving) setView("work"); }}>Workbench</button>}
        </nav>
        <div className="status-bar">
          {project && <span className="chip project-name" title={project.display_name}>{project.display_name}</span>}
          {project && <span className={`chip ${conflict ? "bad" : dirty ? "warn" : "ok"}`}>{saveStateLabel({ dirty, conflict: !!conflict })}</span>}
          <span className="chip">
            <label>Target{" "}
              <select value={target} onChange={(e) => { const next = e.target.value; leaveGuard(() => switchTarget(next)); }}>
                {TARGETS.map((t) => <option key={t}>{t}</option>)}
              </select>
            </label>
          </span>
          <span className="chip ok" title="Changes to the target are blocked in this mode">{accessBadge(observation)}</span>
          {view === "work" && project && source && (
            <button type="button" className={assistantOpen ? "on" : ""} aria-expanded={assistantOpen}
              aria-controls="assistant-drawer" onClick={() => setAssistantOpen((v) => !v)}>
              {assistantOpen ? "Hide Assistant" : "Assistant"}
            </button>
          )}
        </div>
      </header>

      {message && <div className="banner" role="status">{message}</div>}

      {pending && (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modal-box">
            <p>You have unsaved changes in control.c.</p>
            <button className="primary" disabled={busy || modalSaving} onClick={async () => {
              const action = pending;
              const scopeToken = scope.current;
              const myPendingSeq = pendingSeqRef.current;
              setModalSaving(true);
              try {
                const res = await saveSource({ force: false, scopeToken });
                if (gate.current.isCurrent(scopeToken) && pendingSeqRef.current === myPendingSeq) {
                  setPending(null);
                  if (res.ok && !res.editedDuringSave) action();
                }
              } finally {
                setModalSaving(false);
              }
            }}>Save and continue</button>
            <button disabled={modalSaving} onClick={() => {
              const action = pending;
              pendingSeqRef.current += 1;
              setPending(null);
              bumpScope();
              setBusy(false);
              setReloading(false);
              setConflict(null);
              setObservation((prev) => buildRefreshingObservation(prev, projectId, target));
              if (source) updateText(source.content);
              action();
            }}>Discard changes</button>
            <button disabled={modalSaving} onClick={() => {
              pendingSeqRef.current += 1;
              setPending(null);
            }}>Cancel</button>
          </div>
        </div>
      )}

      {view === "learn" && (
        <section className="page learn">
          <div>
            <div className="eyebrow">Conveyor Conv1</div>
            <h1>Build your first control app on QNX</h1>
            <p>Write one C function for a virtual conveyor. Each run reads the queue once and chooses a
              speed request as a percentage of maximum speed. No physical equipment moves.</p>
            <ol>
              <li>Request 0% for an empty queue, 30% for 1–4 items and 70% for 5 or more.</li>
              <li>Predict the result for 4 items. Build, deploy and run.</li>
              <li>Lower the threshold from 5 to 3. Rebuild, run with 4 again and compare A with B.</li>
            </ol>
            <button className="primary" onClick={() => setView("create")}>Make my own copy</button>
          </div>
          <div className="reference">
            <h3>Reference answer (read only)</h3>
            <pre className="code">{readOnlyExample ?? "Loading"}</pre>
          </div>
        </section>
      )}

      {view === "create" && (
        <section className="page create">
          <div className="eyebrow">Conveyor Conv1</div>
          <h1>New QNX app</h1>
          <p>Start with your own copy of the source. Your edits, builds and runs stay with this project.</p>
          <label>Project name <input value={newName} maxLength={80} onChange={(e) => setNewName(e.target.value)} /></label>{" "}
          <button className="primary" disabled={busy || !newName.trim()} onClick={createProject}>Create project</button>
        </section>
      )}

      {view === "open" && (
        <section className="page open-list">
          <div className="eyebrow">Conveyor Conv1</div>
          <h1>Open a project</h1>
          <p>Resume a saved copy with its source edits, builds and run history.</p>
          {projects.length === 0 ? (
            <p className="empty-note">No projects yet. Use Create to start your first one.</p>
          ) : (
            <table>
              <thead><tr><th>Name</th><th>Saved</th><th /></tr></thead>
              <tbody>
                {projects.map((p) => (
                  <tr key={p.project_id}>
                    <td><strong>{p.display_name}</strong><br /><code>{p.project_id}</code></td>
                    <td className="saved-at">{p.updated_at}</td>
                    <td className="run-actions"><button onClick={() => loadProject(p.project_id)}>Open</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}

      {view === "work" && project && source && (
        <div className="work-shell">
          <main className="work-main">
            <div className="work-top">
              <section className="panel editor">
                <div className="editor-head">
                  <h2>src/control.c <small>{where ? `choose_speed_pct lines ${where.start}-${where.end}` : "choose_speed_pct not found"}</small></h2>
                  <div className="row">
                    <button disabled={!dirty || busy} onClick={() => save()}>Save</button>
                    <button disabled={busy} onClick={reloadFromDisk}>Reload from disk</button>
                    <button className="primary" disabled={busy} onClick={buildDeploy}>Build &amp; Deploy</button>
                  </div>
                </div>
                <textarea readOnly={reloading} aria-busy={reloading || undefined} spellCheck={false} value={text} onChange={(e) => updateText(e.target.value)} aria-label="control.c" />
                {conflict && (
                  <div className="conflict" role="alert">
                    <p>The file on disk was changed outside the workbench. Nothing was overwritten.</p>
                    <button disabled={busy} onClick={reloadFromDisk}>Load the disk version</button>
                    <button disabled={busy} onClick={() => save(true)}>Overwrite disk with mine</button>
                    <button onClick={() => setConflict(null)}>Keep editing</button>
                  </div>
                )}
                <div className="row run-input">
                  <label>Queue depth (0-20) <input className="num" value={queueText} inputMode="numeric" onChange={(e) => setQueueText(e.target.value)} /></label>
                  <button className="primary" disabled={busy} onClick={publishAndRun}>Publish Input &amp; Run</button>
                </div>
              </section>

              <section className="panel board">
                <h2>
                  Conv1 <small className={`tone-${status.tone}`}>{status.text}</small>
                  <small className="obs-time">
                    {observation?.observed_at ? `Observed ${observation.observed_at}` : (observation?.last_observed_at ? `Last observed ${observation.last_observed_at}` : "")}
                  </small>
                </h2>
                <DrawingCanvas drawing={drawing} observation={observation} selected={selected} onSelect={() => setSelected(true)} />
                {selected && <Inspector observation={observation} where={where} project={project} runs={tRuns} />}
              </section>
            </div>

            <section className="panel console">
              <div className="console-runs">
                <div className="console-runs-head">
                  <h2>Runs on {target} <small>({tRuns.length})</small></h2>
                  <button disabled={!cmpA || !cmpB} onClick={compare}>Compare A and B</button>
                </div>
                <div className="runs-scroll">
                  {tRuns.length === 0 ? <p className="muted-note">No runs on {target} yet.</p> : (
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
                            <td>{r.decision.target_speed_pct ?? "\u2014"}</td><td>{formatWriteStatus(r)}</td>
                            <td><span className={`result ${r.status}`}>{r.status}</span>{r.reason ? ` (${r.reason})` : ""}</td>
                            <td className="run-actions">
                              <button onClick={() => selectRun(r)}>Explain</button>
                              <button className={cmpA === r.run_id ? "on" : ""} onClick={() => pickCompareA(r.run_id)}>A</button>
                              <button className={cmpB === r.run_id ? "on" : ""} onClick={() => pickCompareB(r.run_id)}>B</button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>

              <div className="console-detail">
                <div className="tabbar" role="tablist" aria-label="Run details">
                  {[
                    ["analysis", "Analysis"],
                    ["compare", "Compare"],
                    ["evidence", "Evidence"],
                  ].map(([id, label]) => (
                    <button key={id} type="button" role="tab" aria-selected={activeTab === id}
                      className={activeTab === id ? "on" : ""} onClick={() => setActiveTab(id)}>
                      {label}
                    </button>
                  ))}
                  <small className="tab-context">{tabContext}</small>
                </div>
                <div className="tab-body" role="tabpanel">
                  {activeTab === "analysis" && (
                    <div className="explain">
                      <p className="tab-sub">
                        {explanation?.run_id ? <>Run <strong>{explanation.run_id}</strong> &middot; </> : null}
                        <small>no API key needed</small>
                      </p>
                      {explanation ? <Explanation data={explanation} observation={observation} /> : <p className="muted-note">Loading</p>}
                    </div>
                  )}
                  {activeTab === "compare" && (
                    comparison
                      ? <Comparison data={comparison} />
                      : <p className="muted-note">Mark runs A and B in Runs, then click Compare A and B.</p>
                  )}
                  {activeTab === "evidence" && (
                    evidence
                      ? <EvidenceView evidence={evidence} />
                      : <p className="muted-note">Build or run to see exact commands, exit codes, and SHA-256 hashes.</p>
                  )}
                </div>
              </div>
            </section>
          </main>

          <aside id="assistant-drawer" className="assistant-drawer" hidden={!assistantOpen}>
            <TutorPanel projectId={projectId} target={target} runId={selectedRun} consent={project.tutor_consent}
              onConsentChange={(pid, enabled) => setProject((p) => (p && p.project_id === pid ? { ...p, tutor_consent: enabled } : p))}
              onClose={() => setAssistantOpen(false)} />
          </aside>
        </div>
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

function Explanation({ data, observation }) {
  const exitText = data.exit_code !== null && data.exit_code !== undefined ? ` · exit ${data.exit_code}` : "";
  const reasonText = data.reason ? ` · ${data.reason}${data.error_stage ? ` (${data.error_stage})` : ""}` : "";
  return (
    <div>
      <p><strong>{data.headline}</strong>{data.mode === "RUN_EVIDENCE" ? <small>{exitText}{reasonText}</small> : null}</p>
      <ol className="steps">
        {data.steps.map((s) => {
          const stepText = data.mode === "OBSERVED_ONLY" && s.key === "read" && observation
            ? observedNowText(observation)
            : s.text;
          const liveNote = currentValueNoteForStep(s, observation);
          return (
            <li key={s.key}>
              <h4>{s.title}</h4>
              <p>{stepText}</p>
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
                  {liveNote ? ` - ${liveNote}` : ""}
                </p>
              )}
              {s.inputs?.length > 0 && <p>Try inputs: {s.inputs.join(", ")}</p>}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function EvidenceView({ evidence }) {
  const r = evidence.record;
  return (
    <div className="evidence">
      <p>
        {evidence.kind === "build" ? `build ${r.build_id}` : `run ${r.run_id} (build ${r.build_id})`} on {r.target}
        {" \u00b7 "}{r.status}
        {evidence.kind === "build" && r.failed_stage ? ` \u00b7 stage ${r.failed_stage}` : ""}
        {evidence.kind === "run" && r.exit_code !== null && r.exit_code !== undefined ? ` \u00b7 exit ${r.exit_code}` : ""}
        {evidence.kind === "run" && r.reason ? ` \u00b7 ${r.reason}${r.error_stage ? ` (${r.error_stage})` : ""}` : ""}
      </p>
      <p><small>source sha256 {r.source_sha256}<br />binary sha256 {r.binary_sha256 ?? "\u2014"}
        {r.remote_path ? <><br />guest path {r.remote_path}</> : null}</small></p>
      {(r.commands ?? []).map((c, i) => (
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
  const shortSha = (sha) => (sha ? sha.slice(0, 12) : "\u2014");
  const rows = [
    ["Input", formatCompareInput(data.a), formatCompareInput(data.b)],
    ["Decision %", data.a.decision, data.b.decision],
    ["Write", formatWriteStatus(data.a), formatWriteStatus(data.b)],
    ["Exit code", data.a.exit_code, data.b.exit_code],
    [data.target === "MOCK_QNX" ? "Mock file re-read" : "QPP re-read", fmtObs(data.a), fmtObs(data.b)],
    ["Attribution", data.a.attribution_note ?? String(data.a.attributed), data.b.attribution_note ?? String(data.b.attributed)],
    ["Status", data.a.status, data.b.status],
    ["Failure", fmtFail(data.a), fmtFail(data.b)],
    ["Source SHA", <span title={data.a.source_sha256 ?? ""}>{shortSha(data.a.source_sha256)}</span>, <span title={data.b.source_sha256 ?? ""}>{shortSha(data.b.source_sha256)}</span>],
    ["Binary SHA", <span title={data.a.binary_sha256 ?? ""}>{shortSha(data.a.binary_sha256)}</span>, <span title={data.b.binary_sha256 ?? ""}>{shortSha(data.b.binary_sha256)}</span>],
  ];
  return (
    <div className="comparison">
      {data.note && <p className="warn-text">{data.note}</p>}
      <table>
        <thead>
          <tr>
            <th scope="col">Run details</th>
            <th>A: {data.a.run_id} ({data.a.build_id})</th>
            <th>B: {data.b.run_id} ({data.b.build_id})</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([k, a, b]) => (
            <tr key={k}>
              <td>{k}</td>
              <td data-write={k === "Write" ? a : undefined}>{a ?? "\u2014"}</td>
              <td data-write={k === "Write" ? b : undefined}>{b ?? "\u2014"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <pre className="diff" aria-label="Unified diff">
        <span className="diff-title">Unified diff</span>
        {data.diff ? diffKinds(data.diff).map((l, i) => <span key={i} className={`d-${l.kind}`}>{l.text}</span>)
          : <span className="d-ctx">No source changes between these builds.</span>}
      </pre>
    </div>
  );
}
