# Your first QNX control app: write a rule, run it on QNX 8.0, compare two versions

_QNX2Studio codelab. Step durations cover the hands-on steps only and exclude external tool installation, QNX image download, and VM setup. Commands and outputs marked Verified were captured on an earlier baseline verification run on Windows 10, QNX SDP 8.0 (`qcc` / `gcc_ntox86_64`), QEMU 11.1.0, a QNX 8.0 x86_64 Quick Start guest, and QPP v1.1.0._

## Step 0: Overview and architecture (5 min)

A virtual conveyor, Conv1, has items waiting in front of it. You write one C function, `choose_speed_pct()`, that picks a target belt speed in percent of maximum. The app reads the queue once, publishes one value, and exits. The value is a request; it does not mean a physical belt moved or measure real-time deadlines.

### Why QNX

> In this lab, three programs share signals on QNX 8.0. An input tool publishes the queue depth. Your C application reads it, chooses a target speed, and exits. A separate observer can still read the last published target through QPP. What happens if your next run skips the write?

QPP ([qnx/qnx-posix-publish-subscribe](https://github.com/qnx/qnx-posix-publish-subscribe)) mounts `/dev/twin/Lab/Conv1/QueueDepth` and `/dev/twin/Lab/Conv1/TargetSpeedPct` as POSIX resource-manager signal files on QNX 8.0. Separate programs (`qnx/src/lab_input.c`, your app linking `templates/conveyor_conv1/main.c` with `src/control.c`, and `qnx/src/qpp_adaptor.c`) interact through standard POSIX `open`, `read`, and `write` calls, and QPP keeps the last published target readable after the app exits. QNX2Studio adds the build, run, post-run readback comparison, and attribution layer (`host/backend/app/runner.py`, `observe.py`, `explain.py`) so a leftover value in QPP is not credited to a run whose write failed, was skipped, or could not be confirmed.

### Choose your route

`LIVE_QNX` builds with the QNX SDP 8.0 compiler (`qcc` / `gcc_ntox86_64`), deploys to a real QNX 8.0 x86_64 QEMU guest, and reads real QPP signals. `MOCK_QNX` needs only a host C compiler (`gcc`): it compiles your same `src/control.c` for the host and uses two plain files (`mock_io/queue_depth.txt` and `mock_io/target_speed_pct.txt`) instead of QPP. Every run is labelled with its target, and the two are never compared with each other.

### How a value travels

`control.c` -> app on QNX -> QPP `/dev/twin/Lab/Conv1/{QueueDepth,TargetSpeedPct}` -> `qpp_adaptor` (OBSERVE) -> FastAPI -> React workbench

Your `src/control.c` is linked with a fixed `src/main.c`. A separate input tool publishes `QueueDepth`. Your app writes `TargetSpeedPct`. The workbench UI, host API, and `qpp_adaptor --mode observe` refuse control, fault, and stress mutations (`HTTP 409 READ_ONLY_OBSERVE_MODE`), while saving your project's `src/control.c`, publishing `QueueDepth`, and letting your compiled app write `TargetSpeedPct` are permitted by the lab.

> **Not a safety system.** This lab shows how a software decision is traced to a signal. It is not safety-certified, does not control real equipment, and does not measure real-time deadlines.

Verify this step:

- [ ] I chose LIVE_QNX or MOCK_QNX.
- [ ] I can name the file I will edit (src/control.c) and the function (choose_speed_pct).

## Step 1: Set up the host (10 min)

_External tool installation, QPP build, and VM download time are excluded from the 10-minute step estimate._

- **Both routes (Windows 10 baseline):** Python 3.10+, Node.js with npm, and a host C compiler (`gcc`) on `PATH`.
- **LIVE_QNX additional requirements:** QNX SDP 8.0 (`qcc` / `gcc_ntox86_64`), QNX 8.0 Quick Start Target Image for QEMU (`x86_64`), QEMU 11.1.0 (`qemu-system-x86_64`), PuTTY (`plink` and `pscp`), and QPP v1.1.0 ([qnx/qnx-posix-publish-subscribe](https://github.com/qnx/qnx-posix-publish-subscribe)).

### Python and the web UI (both routes)

Clone the public repository from [github.com/elepoint/QNX2Studio](https://github.com/elepoint/QNX2Studio) (if you already have the repository checked out locally, skip the clone block and start from the setup block inside the repository root):

```powershell
git clone https://github.com/elepoint/QNX2Studio.git QNX2Studio
cd QNX2Studio
```

From the `QNX2Studio` repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r host/backend/requirements.txt
cd host\frontend
npm.cmd ci
cd ..\..
```

Verify the baseline tools in PowerShell (`LIVE_QNX` also needs `make` from QNX SDP or MSYS/Git tools):

```powershell
git --version; python --version; node --version; npm.cmd --version; gcc --version
```

- **If you are taking the `MOCK_QNX` route:** you can launch the workbench right now (skip the `LIVE_QNX` section below).
- **If you are taking the `LIVE_QNX` route:** complete the **LIVE_QNX: expected files, build, boot, deploy** section **before** running `.\start_workbench.bat`, so `/api/mode` detects the running guest on startup. If you start the workbench before the guest is ready, the UI queries `/api/mode` only once on load and defaults to `MOCK_QNX`; pick **`LIVE_QNX`** manually in the top **Target** selector after `/api/health` succeeds.

### LIVE_QNX: expected files, build, boot, deploy

Put the QPP v1.1.0 build ([qnx/qnx-posix-publish-subscribe](https://github.com/qnx/qnx-posix-publish-subscribe), tag `v1.1.0`) at `.qpp/qpp/nto/x86_64/o/qpp` and the Quick Start image files `ifs.bin` and `disk-qemu` under `.qemu/qemu/output/`. If you build QPP from source, check out tag `v1.1.0`, load `qnxsdp-env.bat`, and run `make` inside `.qpp/qpp` (or copy the resulting `nto/x86_64/o/qpp` binary there). Always `cd` to the `QNX2Studio` repository root in each new PowerShell terminal before running commands. Verify expected files and tools in PowerShell:

```powershell
Test-Path .qemu/qemu/output/ifs.bin
Test-Path .qemu/qemu/output/disk-qemu
Test-Path .qpp/qpp/nto/x86_64/o/qpp
Test-Path "$HOME\qnx800\qnxsdp-env.bat"
qemu-system-x86_64 --version; plink -V
```

Load the SDP environment in the same `cmd` call that runs `make`; do not read `%QNX_TARGET%` on the same command line, because `cmd` expands it before the SDP script has set it (set `QNX_SDP_ENV` if your script is in another folder). Then start QEMU in **Terminal 1 (QEMU terminal — keep this window open)**:

```powershell
$bat = if ($env:QNX_SDP_ENV) { $env:QNX_SDP_ENV } else { "$HOME\qnx800\qnxsdp-env.bat" }
cmd.exe /d /c "call `"$bat`" >nul 2>&1 && cd /d qnx && make all"
powershell -ExecutionPolicy Bypass -File scripts\run_qemu.ps1
```

Keep the QEMU terminal open (it holds the running QNX guest). In a **separate PowerShell terminal** (at the `QNX2Studio` root), deploy the binaries, start the lab services (`qpp` with `lab_conv1.json` plus `qpp_adaptor --mode observe`, and no safety controller), and verify the health endpoint:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_qnx.ps1
powershell -ExecutionPolicy Bypass -File scripts\guest_services.ps1 -Profile lab
Invoke-RestMethod http://127.0.0.1:1502/api/health
```

> **Verified output (earlier baseline run).** The health call returned: `{"status":"ok","target":"QNX_8_0","qpp_mount":"/dev/twin","access_mode":"OBSERVE"}`. Windows 10, QNX SDP 8.0 (`qcc` for `gcc_ntox86_64`), QEMU 11.1.0, guest `x86_64`, QPP v1.1.0.

> **Gotcha.** PuTTY in batch mode refuses an uncached host key. The scripts read the loopback guest's fingerprint and pass it with `-hostkey`. A guest started from a short-lived automation session can be stopped when that session ends; start QEMU from a terminal you keep open.

### Launch the workbench (both routes)

On Windows 10, run `.\start_workbench.bat` from the `QNX2Studio` root to start the API (`127.0.0.1:8000`) and UI (`127.0.0.1:5173`) in **one single-window launcher terminal**. Once both are ready, `http://127.0.0.1:5173` opens automatically (pass `--no-browser` to skip auto-open), and pressing `Enter`, pressing `Ctrl+C`, or closing the window stops both servers. Keep this launcher terminal open while working, and run any extra CLI commands (such as Step 7 `409` checks) in a **separate PowerShell terminal**. The API runs in `OBSERVE` mode unless you explicitly set `QNX2STUDIO_ACCESS_MODE=CONTROL`, which this lab never needs.

```powershell
.\start_workbench.bat
```

For `MOCK_QNX` on non-Windows hosts (unverified fallback), run `python3 scripts/workbench.py`. After the UI opens, verify that **Target** in the top bar matches your chosen route (**`LIVE_QNX`** or **`MOCK_QNX`**) — if `LIVE_QNX` is not selected automatically, select **`LIVE_QNX`** before your first build.

Verify this step:

- [ ] Both routes: the workbench opens and shows OBSERVE · Read only (with .\start_workbench.bat kept open in its own terminal).
- [ ] Target ready: Target in the top bar shows MOCK_QNX (for MOCK_QNX) or LIVE_QNX after http://127.0.0.1:1502/api/health returns access_mode OBSERVE (for LIVE_QNX).

## Step 2: Create your project (5 min)

Click **Create** in the top bar, keep the template Conveyor Conv1, name the project, and click **Create project** (or click **Make my own copy** on **Learn** to jump to **Create**). The workbench copies the template into its own folder under `.runtime/projects/<project_id>/`, opens **Workbench**, and never changes the template.

| File | What it is | Who edits it |
|---|---|---|
| src/control.c | choose_speed_pct(): your rule | you |
| src/main.c | reads QueueDepth, validates, calls your function, writes TargetSpeedPct | template |
| Makefile, lab_catalog.json | reference build and the two QPP signals | template |

Two projects may share a display name; each gets its own folder id, so neither overwrites the other. If you edit `control.c` in another editor, the workbench detects the change when you click **Save** and offers **Load the disk version** (or **Reload from disk**) rather than silently overwriting.

The starter contains `#define QNX2STUDIO_STARTER_TODO 1`. If you click **Build & Deploy** before removing that marker and writing your rule, the build is refused and the message names `src/control.c` and `choose_speed_pct`.

Verify this step:

- [ ] I created a project and found its source path.
- [ ] I saw the starter refused before I wrote anything.

## Step 3: Write version A and predict (10 min)

Rule: an empty queue stops the belt (0%), 1 to 4 items run at 30%, 5 or more run at 70%. Before you run it, write down what input `4` will give.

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

Delete the `#define QNX2STUDIO_STARTER_TODO 1` line, replace `choose_speed_pct()` in `src/control.c`, click **Save**, then click **Build & Deploy**. Immediately after the build finishes, open the **Evidence** tab in the bottom console to confirm the build record (`build-001`): on **`LIVE_QNX`**, verify the `qcc` (`-Vgcc_ntox86_64`) compile command, `pscp` copy, `shasum` verification, guest path (`/tmp/qnx2studio/.../conv1_app`), and binary SHA-256; on **`MOCK_QNX`**, verify the host `gcc` (`-DQNX2STUDIO_MOCK_IO`) compile command and local binary SHA-256. A read-only reference copy is shown on the **Learn** page; try without it first.

| Input | Your prediction | Why |
|---|---|---|
| 4 | ? | which condition is false? |
| 5 | ? | >= includes the boundary |
| 0 | ? | empty queue |

Verify this step:

- [ ] I saved version A, the build status says ready, and I checked the build Evidence tab (`qcc` + guest path for `LIVE_QNX`, or `gcc` for `MOCK_QNX`).
- [ ] I wrote a prediction for input 4 before running.

## Step 4: Run A on QNX and read the evidence (10 min)

Type `4` in **Queue depth (0-20)** and click **Publish Input & Run**. The workbench publishes `4` (`lab_input` on `LIVE_QNX`, or `mock_io/queue_depth.txt` on `MOCK_QNX`), runs your binary once, then re-reads both signals. Then type `2` and click **Publish Input & Run** again so version A also has a baseline run for input `2` before you edit `src/control.c` to version B (UI **Publish Input & Run** always uses the latest build; optionally run `0`, `3`, `5`, `6` as well to record all six inputs for A).

Open the **Evidence** tab after a run to inspect that run record (`run-001` / `run-002`): you see the exact `publish_input` and `run_app` commands, their exit codes, the build and run ids, and the SHA-256 of the source and of the binary (compile and deploy commands are shown in the build Evidence right after **Build & Deploy**). On `LIVE_QNX` the guest's own `shasum` must equal the host hash during **Build & Deploy** or the build is marked `deploy_failed` and cannot be run.

| Signal | Path (`LIVE_QNX` QPP / `MOCK_QNX` file) | Written by | Expected for A (input 4) |
|---|---|---|---|
| QueueDepth | `/dev/twin/Lab/Conv1/QueueDepth` / `mock_io/queue_depth.txt` | `lab_input` (`LIVE_QNX`) / host file (`MOCK_QNX`) | 4 |
| TargetSpeedPct | `/dev/twin/Lab/Conv1/TargetSpeedPct` / `mock_io/target_speed_pct.txt` | your app | 30 |

> **Verified output (earlier baseline LIVE_QNX run).** `build-001` binary sha256 `a9f437c3d773f64de682766dc65c1d381931b43410201b81d072f8fbde6d5f43`; `run-001` with input `4`: the rule returned `30`, `write_ok true`, QPP re-read `QueueDepth=4 TargetSpeedPct=30`.

Know what each panel shows:

- **Conv1 drawing + Inspector** show the **live/latest signal observation** (polled from QPP or `mock_io`) and whether the current signal matches the latest confirmed run.
- **Analysis** tab explains the **selected run's saved evidence** in four steps (what was read, what ran, what was written, next experiment — no API key needed). When current live signal values differ from that run (or the run wrote nothing while QPP still holds an earlier value), **Analysis** adds a separate live-value note instead of altering past evidence.
- **Compare** tab diffs **two saved run records** (columns **A** and **B**, their saved decisions, write results, exit codes, post-run readbacks, attribution, SHA-256 hashes, and `control.c` diff).

> **Unpublished is not zero, and failures have distinct causes.** Before any input is published `QueueDepth` is unpublished and the panel says `Waiting for QueueDepth`. A published `0` shows as `Queue 0 · Target 0%`. When a run fails with `exit 4` (`OUTPUT_OUT_OF_RANGE`), `exit 5` (`WRITE_FAILED`), or fails before app start (`INPUT_PUBLISH_FAILED` / `APP_START_FAILED`), nothing was written by that run (`NOT_WRITTEN`) and any value in QPP is not attributed to it; when app output cannot be parsed or verified (`APP_OUTPUT_INVALID`), the workbench reports `WRITE_UNCONFIRMED` rather than claiming nothing was written.

Verify this step:

- [ ] The run shows input 4, result 30 and write_ok true.
- [ ] I can say which build id produced it and distinguish live Inspector from saved Analysis.

## Step 5: Change to version B and compare (10 min)

This completes the **baseline lab** (`boost_at = 5u` vs `3u`); Step 6 covers reopening and two separate diagnostic experiments.

Change `boost_at` from `5u` to `3u`, click **Save**, click **Build & Deploy** again, and run both `4` (expect `70`) and `2` (expect `30`) with **Publish Input & Run** (to reproduce the full table below, run all six inputs `4, 2, 0, 3, 5, 6` for both A and B). Version B is a new build; A's records are kept. In **Runs**, click **A** on version A's input-`4` run and **B** on version B's input-`4` run, then click **Compare A and B** (repeat for input `2` to confirm both builds stay at `30`).

| Input | A (5) | B (3) | Why check it |
|---|---|---|---|
| 4 | 30 | 70 | the effect of your change |
| 2 | 30 | 30 | still below both thresholds; catches 'always 70' |
| 3 | 30 | 70 | equals B's threshold; catches > instead of >= |
| 5 | 70 | 70 | equals A's threshold |
| 6 | 70 | 70 | above both |
| 0 | 0 | 0 | empty queue |

> **Verified output (earlier baseline LIVE_QNX run).** All 12 runs matched this table (A: runs 1–6, B: runs 7–12; B's binary sha256 `bbb734d429dfbdb8f0deb5671b7d33ba11515d3fd14aae8594ed8351e4bd1e03`). The comparison shows a diff of exactly one line, `boost_at = 5u` to `3u`.

`LIVE_QNX` and `MOCK_QNX` runs are kept in separate lists; the compare request refuses to mix them.

Verify this step:

- [ ] A and B ran with the same input and different build ids.
- [ ] Input 2 stayed at 30 for both.

## Step 6: Reopen, then try two additional experiments (15 min)

Switch to **Open** (or close and reopen the browser tab) and reopen your baseline project. Your `src/control.c` and both sets of runs are still there. Keep the baseline lab (`boost_at = 5u` vs `3u`) separate from the two additional experiments below — start each experiment in a **new project**.

### Additional Experiment A: Checking whether a run wrote 100%

1. Click **Create** -> **Create project** to start a **new project**. Delete `#define QNX2STUDIO_STARTER_TODO 1` and replace `choose_speed_pct()` with this uncapped first version:

```c
unsigned choose_speed_pct(unsigned queue_depth)
{
    return queue_depth * 10u;
}
```

2. Click **Save**, then **Build & Deploy**.
3. Before running input `11`, answer this question:

> The previous target was 90% (for example, right before Run (4); before Run (2) the previous target from Run (1) is 100%). Your function now returns 110%. What will the observer read after the application exits? What evidence would tell you whether this run wrote anything?

4. On this same build, execute four runs in order using **Queue depth (0-20)** and **Publish Input & Run**:
   - Run (1): input `10`
   - Run (2): input `11`
   - Run (3): input `9`
   - Run (4): input `11`
   Then mark run (2) as **A** and run (4) as **B**, and click **Compare A and B**.

#### Solution and explanation (read after completing runs 1–4)

- Run (1) with input `10` computes `100`, writes `100` (`exit 0`, `write_ok: true`, attributed), and QPP reads `100`.
- Run (2) with input `11` computes `110`. Because `src/main.c` enforces `0..100`, it skips writing (`exit 4`, `OUTPUT_OUT_OF_RANGE`, `write_ok: false`, not attributed). QPP still holds `100` from run (1).
- Run (3) with input `9` writes `90` (`exit 0`, `write_ok: true`, attributed), and QPP reads `90`.
- Run (4) with input `11` again computes `110` and skips writing (`exit 4`, `OUTPUT_OUT_OF_RANGE`, `write_ok: false`, not attributed), so QPP still holds `90`. Comparing run (2) in **A** vs run (4) in **B** shows identical code, input (`11`), decision (`110`), and failure (`exit 4`), with different stale QPP readbacks (`100` vs `90`).

Now fix `src/control.c` to cap the speed at `100`:

```c
unsigned choose_speed_pct(unsigned queue_depth)
{
    return queue_depth >= 10u ? 100u : queue_depth * 10u;
}
```

5. Click **Save**, then **Build & Deploy**, and execute Run (5) with input `11` (**Publish Input & Run**):
   - Run (5) computes `100`, writes `100` (`exit 0`, `write_ok: true`, attributed), and QPP reads `100`.
   - Mark run **(2) in column A** and run **(5) in column B**, then click **Compare A and B**: both rows show QPP re-read `100`, yet **A** shows decision `110`, `write_ok: false`, `exit 4`, unattributed, while **B** shows decision `100`, `write_ok: true`, `exit 0`, attributed.
   - Click **Explain** on run (2) after run (5): **Analysis** still explains past run (2) (`NOT_WRITTEN`, noting separately that QPP currently shows `100`), while **Conv1 drawing + Inspector** show the live signal (`100`, matching run (5)).
   - Switch to **Open**, reopen this project, re-select run (2) as **A** and run (5) as **B**, and click **Compare A and B** to confirm stored runs and the source diff persist across reopening.

### Additional Experiment B: Checking a "12 or more -> 90%" rule

1. Click **Create** -> **Create project** to start a **separate new project**. The requirement is: `0 -> 0%`, `1..6 -> 30%`, `7..11 -> 70%`, and **12 or more items -> 90%**. Delete `#define QNX2STUDIO_STARTER_TODO 1` and deploy this first version:

```c
unsigned choose_speed_pct(unsigned queue_depth)
{
    const unsigned boost_at = 7u;
    if (queue_depth == 0u) {
        return 0u;
    }
    if (queue_depth > 12u) {
        return 90u;
    }
    return queue_depth >= boost_at ? 70u : 30u;
}
```

2. Click **Save**, then **Build & Deploy**.
3. Before testing, answer this question:

> Both versions pass at 11 and 13 items. Which input would you try next to check the rule “12 or more”? Predict the result before you run it.

4. Run inputs `11`, `12`, and `13` using **Queue depth (0-20)** and **Publish Input & Run**.

#### Solution and explanation (read after running 11, 12, 13)

- With `queue_depth > 12u`, input `12` falls through to `queue_depth >= boost_at ? 70u : 30u` and returns `70` instead of `90`, even though the run finishes with `exit 0` and `write_ok: true`.
- Fix `> 12u` to `>= 12u`:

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

| Experiment B comparison | Input 11 | Input 12 | Input 13 |
|---|---|---|---|
| First build `> 12u` (`exit 0`, `write_ok true`) | 70 | 70 (misses requirement) | 90 |
| Fixed build `>= 12u` (`exit 0`, `write_ok true`) | 70 | 90 (meets requirement) | 90 |

5. Click **Save**, then **Build & Deploy**, and run inputs `11`, `12`, `13`, `0`, `4` (`70, 90, 90, 0, 30`).
6. Mark the input `12` run from the first build as **A** and the input `12` run from the fixed build as **B**, and click **Compare A and B**. Both show `exit 0` and `write_ok: true`, with `70` vs `90` and a one-line diff (`> 12u` to `>= 12u`). You judge which build matches `"12 or more -> 90%"`; QNX2Studio does not auto-grade pass or fail.

> **Verified output (earlier LIVE_QNX diagnostic check).** For `>= 12u`, inputs `11, 12, 13, 0, 4` returned `70, 90, 90, 0, 30`, and **Analysis** for input `12` quoted the function text of that build including `return 90u`, without claiming a maximum of `70%`.

> Compare the application’s decision, write result, exit code, and signal readback. The displayed percentage is a requested speed. This lab does not measure physical belt motion or real-time deadlines.

Verify this step:

- [ ] My predictions were written before the runs in both Experiment A and Experiment B.
- [ ] I compared run (2) vs run (5) in Experiment A and input 12 across both builds in Experiment B.

## Step 7: What OBSERVE guarantees, and troubleshooting (8 min)

The lab runs without any safety controller. Control, fault, and stress requests through the observation path are refused, while saving your project's `src/control.c`, publishing `QueueDepth`, and letting your compiled app write `TargetSpeedPct` are permitted.

Three layers refuse control changes: the UI has no control buttons; the host API answers `409 READ_ONLY_OBSERVE_MODE` before contacting the target; and `qpp_adaptor --mode observe` answers `409` before any handler runs. Run these checks in a **separate PowerShell terminal** (while `.\start_workbench.bat` is running).

Both routes (host API on `:8000`):

```powershell
try {
    Invoke-WebRequest -UseBasicParsing -Method Post -ContentType application/json -Body '{"action":"BREACH"}' http://127.0.0.1:8000/api/fault
} catch {
    "HTTP $([int]$_.Exception.Response.StatusCode) $($_.ErrorDetails.Message)"
}
```

`LIVE_QNX` only (target adaptor on `:1502` — skip on `MOCK_QNX`):

```powershell
try {
    Invoke-WebRequest -UseBasicParsing -Method Post -ContentType application/json -Body '{"action":"BREACH"}' http://127.0.0.1:1502/api/fault
} catch {
    "HTTP $([int]$_.Exception.Response.StatusCode) $($_.ErrorDetails.Message)"
}
```

> **Verified output (earlier baseline run).** On `LIVE_QNX` (`:1502/api/fault`): `HTTP 409 {"ok":false,"reason":"READ_ONLY_OBSERVE_MODE","access_mode":"OBSERVE"}` (host `:8000/api/fault` returns `HTTP 409 {"ok":false,"reason":"READ_ONLY_OBSERVE_MODE","host_mode":"OBSERVE","target_mode":null}`). The guest's process list and both signal files were identical before and after all blocked requests. This claim covers the observation interface, not operating-system write permissions on QPP files.

| Symptom | Check first |
|---|---|
| A value shows a dash | the signal may be unpublished, the path may differ, or the target may be disconnected; a real 0 shows as 0 |
| Saved, but 30% did not change | was the new build ready, and which build id does the latest run show? |
| Run says 70, drawing is empty | check the run's write_ok, the raw signal value (QPP on LIVE_QNX, mock_io on MOCK_QNX), and the observation time |
| The app ended but a value remains | the observer shows the last value (QPP on LIVE_QNX, plain file on MOCK_QNX); the run record shows whether this run wrote it |
| Reopened after restarting the launcher and banner says Observed value · Run unconfirmed | live attribution resets when the backend restarts so pre-restart values are not assumed current; click Explain in Runs for saved evidence, or Publish Input & Run once to confirm live attribution |
| Save says the file changed on disk | another editor changed control.c; click Load the disk version (or Reload from disk) or Overwrite disk with mine |

Optional: click **Assistant** in the top bar (collapsed by default; changes to **Hide Assistant** when open) to open the read-only AI tutor drawer, which can explain a selected run through Gemini, OpenAI, or Anthropic. It needs your own key stored locally under `.runtime/secrets/`, and sends nothing until you allow it for the project. All steps and experiments in this lab work without an API key.

Verify this step:

- [ ] Both routes: I saw the 409 response from http://127.0.0.1:8000/api/fault (LIVE_QNX also checks :1502).
- [ ] I know the difference between MOCK_QNX plain-file readback and LIVE_QNX QPP readback, and I completed the lab without an AI API key.
