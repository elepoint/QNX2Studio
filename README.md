![QNX2Studio — Find out which run wrote the value. A C workbench for QNX 8.0.](assets/readme/conv1.svg)

<p align="center">
  <strong><a href="https://elepoint.github.io/QNX2Studio/codelab/">Open the interactive Codelab</a></strong>
  &nbsp; · &nbsp; <a href="#quick-start">Quick start</a>
  &nbsp; · &nbsp; <a href="assets/readme/workbench.png">View the workbench</a>
  &nbsp; · &nbsp; <a href="https://github.com/elepoint/QNX2Studio">Repository</a>
</p>

## Both runs show 100%. Which one wrote it?

With **11 items** waiting at a virtual conveyor, the first C rule returns 110%. The [C harness](templates/conveyor_conv1/main.c) skips the write, so Conv1 still shows the 100% left by `run-001`. Cap the request in `choose_speed_pct()`, rebuild and run the same input again.

```diff
- return queue_depth * 10u;
+ return queue_depth >= 10u ? 100u : queue_depth * 10u;
```

![At queue depth 11, run-002 skipped the write and retained 100% from run-001. After the fix, run-005 wrote 100%.](assets/readme/readback.svg)

**`run-005` wrote 100%.** QNX2Studio checks the app's write report and exit code against a separate read of both signals. [Inspect the comparison JSON](assets/readme/compare.json) from this `MOCK_QNX` session with host `gcc`.

## Inside the workbench

The **Conv1** panel shows the current signals. In **Runs**, mark two records **A** and **B**, then click **Compare A and B**. The table keeps each run's input, decision, exit code and readback together with its build ID and binary hash.

[![QNX2Studio comparing run-002 and run-005 on MOCK_QNX, with the C editor, Conv1 drawing, saved runs and comparison table visible.](assets/readme/workbench.png)](assets/readme/workbench.png)

### Reproduce the five runs

1. [Set up the host](#set-up-the-host) and choose one target. Start a new **Conveyor Conv1** project. Remove `#define QNX2STUDIO_STARTER_TODO 1` from `src/control.c` and use the first rule from [Experiment A](docs/codelab/CODELAB.md#additional-experiment-a-checking-whether-a-run-wrote-100).
2. **Save** and **Build & Deploy**. Use **Publish Input & Run** for `10`, `11`, `9`, then `11`, in that order.
3. Apply the one-line change above, save, rebuild and run `11` once more. Mark `run-002` as **A** and `run-005` as **B**, then click **Compare A and B**.

<details>
<summary>Why run 9 before trying 11 again?</summary>

Input `9` writes 90%. Both attempts at `11` before the fix report `OUTPUT_OUT_OF_RANGE` and `write_ok: false`, but the second readback is now 90%. Comparing `run-002` with `run-004` isolates the effect of the previous write.

| Run | Input | Decision | Write | Readback |
|---|---:|---:|---|---:|
| `run-001` | 10 | 100% | Written · exit 0 | 100% |
| `run-002` | 11 | 110% | Skipped · exit 4 | 100% |
| `run-003` | 9 | 90% | Written · exit 0 | 90% |
| `run-004` | 11 | 110% | Skipped · exit 4 | 90% |
| `run-005` | 11 | 100% | Written · exit 0 | 100% |

</details>

> [!IMPORTANT]
> `TargetSpeedPct` is a **request** expressed as a percentage of maximum speed. QNX2Studio does not control physical equipment or measure real-time deadlines. It is not a safety-certified system.

[Local Codelab](docs/codelab/index.html) · [Markdown guide](docs/codelab/CODELAB.md) · [First comparison](#first-comparison) · [How QNX runs the lab](#how-qnx-runs-the-lab) · [Reading the evidence](#reading-the-evidence) · [Tests](#tests)

## Quick start

Choose one target for both builds. The workbench keeps live and mock runs separate and blocks comparisons across targets.

| Target | [MOCK_QNX](#run-on-the-host) | [LIVE_QNX](#run-on-qnx-80) |
|---|---|---|
| Execution | Local process on the host | QNX 8.0 guest in QEMU |
| Compiler | Host `gcc` on `PATH` | QNX SDP 8.0 with `qcc -Vgcc_ntox86_64` |
| Signals | Two plain files in the project's `mock_io/` | QPP resource-manager files under `/dev/twin/` |
| Extra tools | No VM, SDP or QPP required | QNX 8.0 Quick Start Image for QEMU (`x86_64`), QPP and PuTTY (`plink` and `pscp`) |

### Set up the host

The Windows 10 baseline uses Git, Python 3.10+, Node.js and npm. Use PowerShell and skip the clone step if you already have a checkout.

```powershell
git clone https://github.com/elepoint/QNX2Studio.git QNX2Studio
cd QNX2Studio
```

Run the remaining commands from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r host/backend/requirements.txt
cd host\frontend
npm.cmd ci
cd ..\..
```

### Run on the host

For **MOCK_QNX**, check that `gcc` is available and launch the workbench.

```powershell
gcc --version
.\start_workbench.bat
```

Select **MOCK_QNX** in the **Target** menu and go to [First comparison](#first-comparison). The host compiles the same C sources and reads and writes local files. This route does not exercise QNX or QPP.

<details>
<summary>Launcher controls and non-Windows fallback</summary>

On Windows, [start_workbench.bat](start_workbench.bat) starts the API on `127.0.0.1:8000` and opens [the workbench](http://127.0.0.1:5173) once both servers are ready. Use `--no-browser` to skip opening the browser. Keep the launcher window open and use another terminal for checks. Press **Enter** or **Ctrl+C**, or close the window, to stop both servers.

For a non-Windows mock setup, the unverified fallback is `python3 scripts/workbench.py` with the dependencies installed.

</details>

### Run on QNX 8.0

For **LIVE_QNX**, install **QNX SDP 8.0** with `make` and `qcc -Vgcc_ntox86_64`, **QEMU** (`qemu-system-x86_64`, baseline 11.1.0) and **PuTTY**. The workbench requires both `plink` for remote commands and `pscp` for file transfers.

**1. Prepare the guest files.** Unpack the QNX 8.0 Quick Start Target Image for QEMU (`x86_64`) and place the [QPP v1.1.0](https://github.com/qnx/qnx-posix-publish-subscribe) binary at the paths below. To build QPP from source, check out tag `v1.1.0`, load `qnxsdp-env.bat` and run `make` in `.qpp/qpp`. Each check should return `True`.

```powershell
$bat = if ($env:QNX_SDP_ENV) { $env:QNX_SDP_ENV } else { "$HOME\qnx800\qnxsdp-env.bat" }
Test-Path $bat
Test-Path .qemu/qemu/output/ifs.bin
Test-Path .qemu/qemu/output/disk-qemu
Test-Path .qpp/qpp/nto/x86_64/o/qpp
```

**2. Build and boot in Terminal 1.** In the same PowerShell session, load the SDP and build the guest programs in one `cmd.exe` call. Start QEMU after the build succeeds and keep its window open.

```powershell
cmd.exe /d /c "call `"$bat`" >nul && cd /d qnx && make all"
if ($LASTEXITCODE -ne 0) { throw "Guest build failed" }
powershell -ExecutionPolicy Bypass -File scripts\run_qemu.ps1
```

**3. Deploy in Terminal 2.** Once the guest accepts SSH connections, start the lab services. The scripts use the Quick Start VM's default account and passwordless `sudo`. Use them only with that local VM.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_qnx.ps1
powershell -ExecutionPolicy Bypass -File scripts\guest_services.ps1 -Profile lab
Invoke-RestMethod http://127.0.0.1:1502/api/health
```

**4. Launch after the health check shows `access_mode: OBSERVE`.** Keep Terminal 2 open while working.

```powershell
.\start_workbench.bat
```

Check **Target** in the top bar. The UI queries `/api/mode` once on load. If you opened it before the guest was ready, select **LIVE_QNX** manually. After the first build, check **Evidence** for `qcc -Vgcc_ntox86_64` and the guest path `/tmp/qnx2studio/<project>/<build>/conv1_app`.

## First comparison

For the baseline lab, start a separate project. Lower the threshold in `choose_speed_pct()` from five items to three and compare the two builds at the same queue depth.

```mermaid
flowchart LR
    accTitle: Two builds at queue depth four
    accDescr: Build A requests 30 percent. Lowering the threshold from five to three makes build B request 70 percent for the same input.
    Q(["Queue depth: 4"]) --> A["Build A · boost_at = 5"]
    Q --> B["Build B · boost_at = 3"]
    A --> S["Request 30%"]
    B --> F["Request 70%"]
```

1. Open **Learn** for the goal. In **Create**, name your Conveyor Conv1 project and click **Create project**. This copies the [starter](templates/conveyor_conv1/control.c) into your own `src/control.c`.
2. Remove `#define QNX2STUDIO_STARTER_TODO 1` and replace the function with [version A](templates/conveyor_conv1/control_example_a.c).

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

3. Click **Save**, then **Build & Deploy**. Enter `4` in **Queue depth (0-20)** and click **Publish Input & Run**. Repeat with `2`. Run any other inputs you want to compare before editing the rule.
4. For **version B**, change only `5u` to `3u`. Save, rebuild and repeat the same inputs. The run button uses the latest build.
5. In **Runs**, mark the two input-`4` records **A** and **B**. Click **Compare A and B** to see the source diff and both write reports. Repeat with input `2` to check that the rule still requests 30% below both thresholds.

| Queue depth | A · `5u` | B · `3u` | Why try it? |
|---:|---:|---:|---|
| **4** | **30%** | **70%** | The same input takes a different branch. |
| 2 | 30% | 30% | Both builds stay below the threshold. |
| 0 | 0% | 0% | The empty queue takes precedence. |
| **3** | **30%** | **70%** | B includes its lower boundary. |
| 5 | 70% | 70% | A includes its lower boundary. |
| 6 | 70% | 70% | Both builds take the higher branch. |

These are expected requests. The [Codelab](docs/codelab/CODELAB.md) records an earlier QNX 8.0 guest run covering all twelve cases. Use **Open** to revisit your own project and its saved runs.

## How QNX runs the lab

On **LIVE_QNX**, [QPP](https://github.com/qnx/qnx-posix-publish-subscribe) exposes two signals as POSIX files. Three guest programs share them through `open`, `read` and `write`. The host receives the app's report and then asks a separate reader for both signals.

```mermaid
sequenceDiagram
    accTitle: One LIVE_QNX run of build A
    accDescr: The workbench publishes four via lab_input. The app requests 30 percent and exits. The workbench checks the report against both values read by qpp_adaptor.
    participant H as Workbench
    participant Q as QPP
    participant C as conv1_app
    participant R as qpp_adaptor
    H->>Q: Publish 4 via lab_input
    H->>C: Run build A once
    C->>Q: Read QueueDepth
    Q-->>C: 4
    C->>Q: Write target 30
    C->>Q: Read back target
    Q-->>C: 30
    C-->>H: JSON report and exit code
    H->>R: GET /api/signals
    R->>Q: Read both signals
    Q-->>R: 4 and 30
    R-->>H: Queue 4, target 30
```

| Signal | QPP path | Writer |
|---|---|---|
| Input | `/dev/twin/Lab/Conv1/QueueDepth` | [lab_input](qnx/src/lab_input.c) publishes an integer from 0 to 20. |
| Request | `/dev/twin/Lab/Conv1/TargetSpeedPct` | [main.c](templates/conveyor_conv1/main.c) calls your rule once and writes only values from 0 to 100. |

The [runner](host/backend/app/runner.py) records the source and binary SHA-256 hashes. It checks the app's JSON and exit code against a separate readback from the [observer](host/backend/app/observe.py) via [qpp_adaptor](qnx/src/qpp_adaptor.c).

The workbench credits the request to this run only if all three checks pass.

1. The app exits successfully and reports a write.
2. The requested queue depth, the app's input and the queue readback agree.
3. The target readback matches the app's decision.

## Reading the evidence

| Where to look | What it tells you |
|---|---|
| **Top row** · Editor and Conv1 | Edit or **Reload from disk** on the left. Select Conv1 in the drawing to see the latest observation in **Inspector**. |
| **Runs → Explain → Analysis** | Read what the app saw, which build ran, what it wrote and what to try next. [Explain](host/backend/app/explain.py) works without an API key. |
| **Compare** | Check the two recorded inputs, decisions, writes, exit codes, readbacks and source diff side by side. |
| **Evidence** | Inspect the build or run commands, hashes, stdout, stderr and exit codes. |

> [!NOTE]
> **Observed value · Run unconfirmed** is expected when you reopen a project with a retained signal after restarting the backend via `start_workbench.bat`. The restart clears session attribution. Saved runs remain available under **Runs → Explain**. Use **Publish Input & Run** again to confirm a new write.

### Why an old value can still appear

QPP keeps the last published target after the app exits. In the [five-run example](#reproduce-the-five-runs), **Not attributed** means the visible value cannot be credited to the selected run. A missing or invalid write report yields `WRITE_UNCONFIRMED` when the write status is unknown. A current signal without a confirmed session run can appear as `OBSERVED_ONLY`.

For a different failure, try the [Codelab's second experiment](https://elepoint.github.io/QNX2Studio/codelab/) in another project. At input `12`, changing `> 12u` to `>= 12u` changes the request from 70% to 90%. Both runs exit successfully. Testing `11`, `12` and `13` reveals the boundary error.

## Observation and access

The lab starts in **OBSERVE · Read only** with no safety controller. You can save `src/control.c`, publish `QueueDepth` and let the compiled app write `TargetSpeedPct`. Read-only access applies to the observation interface. It does not impose OS-level write restrictions on QPP files.

| Layer | Behavior in OBSERVE |
|---|---|
| Workbench | No controller RUN, STOP, RESET, fault or load controls. |
| Host API | POST requests to `/api/control`, `/api/fault` and `/api/stress` return `409 READ_ONLY_OBSERVE_MODE` before contacting the guest. |
| Guest | `qpp_adaptor --mode observe` rejects non-GET requests with HTTP 409 before dispatch. |

The host validates project IDs and queue depth and uses fixed command arguments. `QNX2STUDIO_ACCESS_MODE` defaults to `OBSERVE`. A failed status check never switches modes. A host in `CONTROL` returns `409 ACCESS_MODE_MISMATCH` if the target cannot confirm `CONTROL`.

<details>
<summary>Optional Assistant and API keys</summary>

The **Assistant** drawer starts closed. The read-only tutor requires your own key and per-project consent to send context to Gemini, OpenAI or Anthropic over HTTPS. It cannot edit code, build, run or control the target.

The [key store](host/backend/app/secrets_store.py) saves keys outside projects in `.runtime/secrets/` using Windows DPAPI or POSIX directory and file modes `0700` and `0600`. Key changes require loopback access. The browser receives masked status.

</details>

## Repository map

| Path | Contents |
|---|---|
| [templates/conveyor_conv1/](templates/conveyor_conv1/) | Starter, reference rule, fixed harness and signal catalog |
| [qnx/](qnx/) | Guest programs and QPP catalogs |
| [host/backend/](host/backend/) | FastAPI project storage, build and run logic, explanations and tests |
| [host/frontend/](host/frontend/) | React and Vite workbench |
| [assets/drawings/](assets/drawings/) | Bundled DXF drawings from [generate_drawings.py](scripts/generate_drawings.py) |
| [scripts/](scripts/) | Launcher, VM setup, deployment and regression checks |
| [docs/codelab/](docs/codelab/) | Interactive lab and Markdown guide |

By default, projects and run records live under `.runtime/`. Git ignores `.runtime/`, `.qemu/` and `.qpp/`.

## Tests

From the repository root, run the backend tests with host `gcc`, then test and build the frontend.

```powershell
.\.venv\Scripts\pytest.exe host/backend/tests -q
cd host\frontend
npm.cmd test
npm.cmd run build
cd ..\..
```

The backend tests include mock builds and runs, observation, explanations and a simulated tutor provider. They do not call real providers or conduct a learner study.

For a guest check, keep the **LIVE_QNX** lab and workbench running. In another terminal, [live_matrix.py](scripts/live_matrix.py) creates a project through the workbench API and saves results under `.runtime/evidence/`.

```powershell
.\.venv\Scripts\python.exe scripts/live_matrix.py --target LIVE_QNX --phases ab,extended
```

**V13** is an isolated CB1 target regression from an **earlier hackathon iteration**. It is outside the Conv1 workbench workflow. [verify_v13_control.py](scripts/verify_v13_control.py) requires a separate guest setup with `-Profile control` and a host API running with `QNX2STUDIO_ACCESS_MODE=CONTROL` (default test URL `http://127.0.0.1:8001`).

## License

MIT · [LICENSE](LICENSE). QNX, QNX SDP and the Quick Start image are separate products under their own terms and are not included.

QNX and BlackBerry are trademarks of BlackBerry Limited. QNX2Studio is an independent hackathon project and is not affiliated with or endorsed by BlackBerry.
