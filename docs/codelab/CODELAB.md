# Your first QNX control app: write a rule, run it on QNX 8.0, compare two versions

_QNX2Studio codelab. Commands and outputs marked Verified were run on Windows 10, QNX SDP 8.0 and a QNX 8.0 x86_64 QEMU guest._

## Step 0: Overview and architecture (5 min)

A virtual conveyor, Conv1, has items waiting in front of it. You write one C function, choose_speed_pct(), that picks a target belt speed in percent of maximum. The app reads the queue once, publishes one value and exits. The value is a request; it does not mean a physical belt moved.

### Choose your route

LIVE_QNX builds with the QNX SDP 8.0 compiler, deploys to a real QNX 8.0 x86_64 QEMU guest and reads real QPP signals. MOCK_QNX needs only a host C compiler (gcc): it compiles your same control.c for the host and uses two plain files instead of QPP. Every run is labelled with its target, and the two are never compared with each other.

### How a value travels

`control.c` -> app on QNX -> QPP `/dev/twin/Lab/Conv1/{QueueDepth,TargetSpeedPct}` -> `qpp_adaptor` (OBSERVE) -> FastAPI -> React workbench

Your control.c is linked with a fixed main.c. A separate input tool publishes QueueDepth. Your app writes TargetSpeedPct. The host only observes both paths through qpp_adaptor, which runs in OBSERVE mode and rejects every change request.

> **Not a safety system.** This lab shows how a software decision is traced to a signal. It is not safety-certified and does not control real equipment.

Verify this step:

- [ ] I chose LIVE_QNX or MOCK_QNX.
- [ ] I can name the file I will edit (src/control.c) and the function (choose_speed_pct).

## Step 1: Set up the host (10 min)

Install Python 3.10+, Node.js with npm and a host C compiler for the MOCK_QNX route. The LIVE_QNX route additionally needs QNX SDP 8.0, the QNX 8.0 Quick Start Target Image for QEMU, QEMU and PuTTY (plink and pscp).

### Python and the web UI (both routes)

```powershell
git clone <repository-url> QNX2Studio
cd QNX2Studio
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r host/backend/requirements.txt
cd host\frontend
npm.cmd ci
cd ..\..
```

On Windows 10, run `.\start_workbench.bat` to start the API (`127.0.0.1:8000`) and UI (`127.0.0.1:5173`) in one window. Once both are ready, `http://127.0.0.1:5173` opens automatically (pass `--no-browser` to skip auto-open), and pressing `Enter`, pressing `Ctrl+C`, or closing the window stops both servers. The API is read-only unless you set `QNX2STUDIO_ACCESS_MODE=CONTROL`, which this lab never needs.

```powershell
.\start_workbench.bat
```

For `MOCK_QNX` on non-Windows hosts (unverified fallback), run `python3 scripts/workbench.py`. On the MOCK_QNX route you can skip the rest of this step.

### LIVE_QNX: build, boot, deploy

Put the QPP v1.1.0 build at .qpp/qpp/nto/x86_64/o/qpp (follow the QPP README) and the Quick Start image files ifs.bin and disk-qemu under .qemu/qemu/output/. Load the SDP environment in the same cmd call that runs make; do not read %QNX_TARGET% on the same command line, because cmd expands it before the SDP script has set it.

```powershell
$bat = "$HOME\qnx800\qnxsdp-env.bat"
cmd.exe /d /c "call `"$bat`" >nul 2>&1 && cd /d qnx && make all"
powershell -ExecutionPolicy Bypass -File scripts\run_qemu.ps1
```

Keep the QEMU window open (it holds the guest). In another terminal deploy the binaries and start the lab services: qpp with the lab catalog plus qpp_adaptor in OBSERVE mode, and no safety controller.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_qnx.ps1
powershell -ExecutionPolicy Bypass -File scripts\guest_services.ps1 -Profile lab
Invoke-RestMethod http://127.0.0.1:1502/api/health
```

> **Verified output.** The health call returned: {"status":"ok","target":"QNX_8_0","qpp_mount":"/dev/twin","access_mode":"OBSERVE"}. Windows 10, QNX SDP 8.0 (qcc for gcc_ntox86_64), QEMU 11.1.0, guest x86_64.

> **Gotcha.** PuTTY in batch mode refuses an uncached host key. The scripts read the loopback guest's fingerprint and pass it with -hostkey. A guest started from a short-lived automation session can be stopped when that session ends; start it from a terminal you keep open.

Verify this step:

- [ ] The workbench opens and shows OBSERVE - Read only.
- [ ] LIVE only: the health call shows access_mode OBSERVE.

## Step 2: Create your project (5 min)

Choose Create, keep the template Conveyor Conv1, name the project and press Create project. The workbench copies the template into its own folder under .runtime/projects/<project_id>/ and never changes the template.

| File | What it is | Who edits it |
|---|---|---|
| src/control.c | choose_speed_pct(): your rule | you |
| src/main.c | reads QueueDepth, validates, calls your function, writes TargetSpeedPct | template |
| Makefile, lab_catalog.json | reference build and the two QPP signals | template |

Two projects may share a display name; each gets its own folder id, so neither overwrites the other. If you edit control.c in another editor, the workbench detects the change when you save and shows a conflict instead of overwriting.

The starter contains a marker line. If you press Build & Deploy before writing the rule, the build is refused and the message names src/control.c and choose_speed_pct.

Verify this step:

- [ ] I created a project and found its source path.
- [ ] I saw the starter refused before I wrote anything.

## Step 3: Write version A and predict (10 min)

Rule: an empty queue stops the belt (0%), 1 to 4 items run at 30%, 5 or more run at 70%. Before you run it, write down what input 4 will give.

```c
unsigned choose_speed_pct(unsigned queue_depth)
{
    const unsigned boost_at = 5u;
    if (queue_depth == 0u) {
        return 0u;
    }
    return queue_depth >= boost_at ? 70u : 30u;
}
```

Delete the QNX2STUDIO_STARTER_TODO line, press Save, then Build & Deploy. A reference copy is shown read-only on the Learn page; try without it first.

| Input | Your prediction | Why |
|---|---|---|
| 4 | ? | which condition is false? |
| 5 | ? | >= includes the boundary |
| 0 | ? | empty queue |

Verify this step:

- [ ] I saved version A and the build status says ready.
- [ ] I wrote a prediction for input 4 before running.

## Step 4: Run A on QNX and read the evidence (10 min)

Type 4 in Queue depth and press Publish Input & Run. The workbench publishes 4 with the lab input tool, runs your binary once, then re-reads both signals.

Open Command and build evidence. You see the exact compile, copy and run commands, their exit codes, the build and run ids, and the SHA-256 of the source and of the binary. On LIVE_QNX the guest's own shasum must equal the host hash or the build is marked deploy_failed and cannot be run.

| Signal | QPP path | Written by | Expected for A |
|---|---|---|---|
| QueueDepth | /dev/twin/Lab/Conv1/QueueDepth | lab input tool | 4 |
| TargetSpeedPct | /dev/twin/Lab/Conv1/TargetSpeedPct | your app | 30 |

> **Verified output (LIVE_QNX).** build-001 binary sha256 a9f437c3d773f64de682766dc65c1d381931b43410201b81d072f8fbde6d5f43; run-001 with input 4: the rule returned 30, write_ok true, QPP re-read QueueDepth=4 TargetSpeedPct=30.

The Conv1 inspector, the drawing and the explanation read the same observation. The four-step explanation (what was read, what ran, what was written, next experiment) needs no API key.

> **Unpublished is not zero.** Before any input is published QueueDepth is unpublished and the panel says Waiting for QueueDepth. A published 0 shows as Queue 0 - Target 0%. If a run fails, any value still in QPP belongs to an earlier run and is not attributed to the failed one.

Verify this step:

- [ ] The run shows input 4, result 30 and write_ok true.
- [ ] I can say which build id produced it.

## Step 5: Change to version B and compare (10 min)

Change boost_at from 5u to 3u, save, Build & Deploy again, and run the same input 4. Version B is a new build; A's record is kept. Mark one run as A and one as B and press Compare.

| Input | A (5) | B (3) | Why check it |
|---|---|---|---|
| 4 | 30 | 70 | the effect of your change |
| 2 | 30 | 30 | still below both thresholds; catches 'always 70' |
| 3 | 30 | 70 | equals B's threshold; catches > instead of >= |
| 5 | 70 | 70 | equals A's threshold |
| 6 | 70 | 70 | above both |
| 0 | 0 | 0 | empty queue |

> **Verified output (LIVE_QNX).** All 12 runs matched this table (A: runs 1-6, B: runs 7-12; B's binary sha256 bbb734d429dfbdb8f0deb5671b7d33ba11515d3fd14aae8594ed8351e4bd1e03). The comparison shows a diff of exactly one line, boost_at = 5u to 3u.

LIVE_QNX and MOCK_QNX runs are kept in separate lists; the compare request refuses to mix them.

Verify this step:

- [ ] A and B ran with the same input and different build ids.
- [ ] Input 2 stayed at 30 for both.

## Step 6: Reopen, then add your own rule (15 min)

Close the project and use Open to return to it. Your source and both runs are still there. Then try the independent challenge without the reference answer.

Challenge 1: set the threshold to 7 and predict inputs 6, 7 and 8 before running.

Challenge 2: keep 7 and add a second rule: 12 or more returns 90. Predict 11, 12, 13, then retest 0 and 4. Decide which condition must be tested first and why.

```c
unsigned choose_speed_pct(unsigned queue_depth)
{
    const unsigned boost_at = 7u;
    if (queue_depth == 0u) {
        return 0u;
    }
    if (queue_depth >= 12u) {
        return 90u;
    }
    return queue_depth >= boost_at ? 70u : 30u;
}
```

| Rule | Inputs | Expected results |
|---|---|---|
| threshold 7 | 6, 7, 8 | 30, 70, 70 |
| threshold 7 plus 12 or more is 90 | 11, 12, 13, 0, 4 | 70, 90, 90, 0, 30 |

> **Verified output (LIVE_QNX).** Both rules produced exactly these results. The explanation for input 12 quotes the function text of that build, including return 90u, and does not claim a maximum of 70%.

A 90% value is a requested speed. It does not tell you how fast a real belt would move.

Verify this step:

- [ ] My predictions were written before the runs.
- [ ] I can explain why the 12-or-more test has to come before the threshold return.

## Step 7: What OBSERVE guarantees, and troubleshooting (8 min)

The lab runs without any safety controller. Reading is allowed; changing the target through the observation path is not.

Three layers refuse changes: the UI has no control buttons; the host API answers 409 READ_ONLY_OBSERVE_MODE before contacting the target; the target adaptor answers 409 before any handler runs. You can try it yourself (LIVE_QNX):

```powershell
try {
    Invoke-WebRequest -UseBasicParsing -Method Post -ContentType application/json -Body '{"action":"BREACH"}' http://127.0.0.1:1502/api/fault
} catch {
    "HTTP $([int]$_.Exception.Response.StatusCode) $($_.ErrorDetails.Message)"
}
```

> **Verified output.** HTTP 409 {"ok":false,"reason":"READ_ONLY_OBSERVE_MODE","access_mode":"OBSERVE"}. The guest's process list and both signal files were identical before and after all blocked requests. This claim covers the observation interface, not operating-system write permissions on QPP files.

| Symptom | Check first |
|---|---|
| A value shows a dash | the signal may be unpublished, the path may differ, or the target may be disconnected; a real 0 shows as 0 |
| Saved, but 30% did not change | was the new build ready, and which build id does the latest run show? |
| Run says 70, drawing is empty | check the run's write_ok, the raw QPP value and the observation time |
| The app ended but a value remains | the observer shows the last value; the run record shows which run wrote it |
| Save says the file changed on disk | another editor changed control.c; load the disk version or overwrite on purpose |

Optional: the AI tutor panel can explain a selected run through Gemini, OpenAI or Anthropic. It is read-only, needs your own key stored locally, and sends nothing until you allow it for the project. The lab does not need it.

Verify this step:

- [ ] I saw the 409 response.
- [ ] I know what MOCK_QNX does and does not prove.
