![QNX2Studio — Find out which run wrote the value. A C workbench for QNX 8.0.](assets/readme/conv1.svg)

<p align="center">
  <strong><a href="https://elepoint.github.io/QNX2Studio/codelab/">Open the interactive Codelab</a></strong>
  &nbsp; · &nbsp; <a href="#quick-start">Quick start</a>
  &nbsp; · &nbsp; <a href="assets/readme/workbench.png">View the workbench</a>
  &nbsp; · &nbsp; <a href="https://github.com/elepoint/QNX2Studio">Repository</a>
</p>

QNX2Studio is a C workbench for a virtual conveyor. Edit one function, build it for a QNX 8.0 guest or your own computer, and compare what the app reported with the signals left behind after it exited.

## Both runs show 100%. Which one wrote it?

Eleven items are waiting. The first version of `choose_speed_pct()` multiplies the queue depth by ten and returns **110%**. The [C harness](templates/conveyor_conv1/main.c) rejects anything above 100%, so the previous request stays on screen.

Cap the result, rebuild and run the same input again.

```diff
- return queue_depth * 10u;
+ return queue_depth >= 10u ? 100u : queue_depth * 10u;
```

![With 11 items waiting, run-002 skipped its write and retained 100% from run-001. After the fix, run-005 wrote 100%.](assets/readme/readback.svg)

**`run-005` wrote 100%.** The earlier run, `run-002`, exited with code 4 before writing anything. Its 100% came from `run-001`. After the fix, the app reported a successful write and exited with code 0.

[Inspect the two run records and source diff](assets/readme/compare.json) · [Reproduce the five runs](#reproduce-the-five-runs)

## Inside the workbench

Edit `src/control.c` on the left and watch **Conv1** on the right. The four squares in the drawing mark the queue area. Read **QueueDepth** for the actual count. The number and bar beside **TargetSpeedPct** show the latest speed request.

The lower row keeps **Runs** beside the selected record. You can investigate an earlier failure while the drawing shows the latest result.

[![QNX2Studio on MOCK_QNX. The editor and Conv1 show the fixed rule and its result. Compare shows run-002 and run-005 with the one-line change below.](assets/readme/workbench.png)](assets/readme/workbench.png)

The [full-size screenshot](assets/readme/workbench.png) and comparison JSON come from the same `MOCK_QNX` session using host `gcc`. To read the comparison, follow the **Input**, **Decision %**, **Write** and **Attribution** rows, then check the changed lines in **Unified diff**.

> [!IMPORTANT]
> `TargetSpeedPct` is a **request** expressed as a percentage of maximum speed. QNX2Studio does not control physical equipment or measure real-time deadlines. It is not a safety-certified system.

[Local Codelab](docs/codelab/index.html) · [Markdown guide](docs/codelab/CODELAB.md) · [First comparison](#first-comparison) · [QNX signal flow](#how-qnx-runs-the-lab) · [Reading the evidence](#reading-the-evidence) · [Tests](#tests)

## Quick start

Choose one target for each comparison. Both targets build the same C sources. The workbench keeps their run histories separate and blocks comparisons across targets.

| Target | [MOCK_QNX](#run-on-the-host) | [LIVE_QNX](#run-on-qnx-80) |
|---|---|---|
| Use it to | Try the rule and inspect saved runs without a VM | Run the app against QPP on QNX 8.0 |
| Compiler | Host `gcc` on `PATH` | QNX SDP 8.0 with `qcc -Vgcc_ntox86_64` |
| Execution | Local process | QNX 8.0 Quick Start Image for QEMU (`x86_64`) |
| Signals | Two files in the project's `mock_io/` directory | QPP files under `/dev/twin/` |
| Deployment | Local build only | PuTTY with both `plink` and `pscp` |

### Set up the host

The following steps use PowerShell on Windows 10. Install Git, Python 3.10+ and Node.js with npm. If you already have a checkout, open its root directory and skip the clone step.

```powershell
git clone https://github.com/elepoint/QNX2Studio.git QNX2Studio
cd QNX2Studio
```

Install the API and frontend dependencies once. Start each new terminal in the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r host/backend/requirements.txt
cd host\frontend
npm.cmd ci
cd ..\..
```

### Run on the host

For **MOCK_QNX**, check that PowerShell can find the host compiler, then start the workbench.

```powershell
gcc --version
.\start_workbench.bat
```

Choose **MOCK_QNX** in **Target**. Start with the [threshold exercise](#first-comparison) or [reproduce the 100% example](#reproduce-the-five-runs). This route needs no SDP, VM or QPP.

<details>
<summary>Starting and stopping the workbench</summary>

On Windows, [start_workbench.bat](start_workbench.bat) starts the API at `127.0.0.1:8000` and opens [the UI](http://127.0.0.1:5173) when both servers are ready. Pass `--no-browser` to open the UI yourself.

Keep the launcher window open. Use a separate terminal for command-line checks. Press **Enter** or **Ctrl+C**, or close the window, to stop both servers.

On other hosts, `python3 scripts/workbench.py` is an unverified fallback for the mock route.

</details>

### Run on QNX 8.0

For **LIVE_QNX**, install QNX SDP 8.0 with `make` and `qcc -Vgcc_ntox86_64`, QEMU (`qemu-system-x86_64`, baseline 11.1.0) and PuTTY. The workbench uses `pscp` to copy the binary and `plink` to run commands on the guest.

**1. Check the image and QPP files.** Unpack the QNX 8.0 Quick Start Target Image for QEMU (`x86_64`) and install [QPP v1.1.0](https://github.com/qnx/qnx-posix-publish-subscribe) at the paths below. To build QPP, check out tag `v1.1.0`, load `qnxsdp-env.bat` and run `make` inside `.qpp/qpp`. All four checks should return `True`.

```powershell
$bat = if ($env:QNX_SDP_ENV) { $env:QNX_SDP_ENV } else { "$HOME\qnx800\qnxsdp-env.bat" }
Test-Path $bat
Test-Path .qemu/qemu/output/ifs.bin
Test-Path .qemu/qemu/output/disk-qemu
Test-Path .qpp/qpp/nto/x86_64/o/qpp
```

**2. Build and boot in Terminal 1.** Keep the PowerShell session that defined `$bat`. The command loads the SDP environment and builds the guest programs in the same shell. Leave QEMU running.

```powershell
cmd.exe /d /c "call `"$bat`" >nul && cd /d qnx && make all"
if ($LASTEXITCODE -ne 0) { throw "Guest build failed" }
powershell -ExecutionPolicy Bypass -File scripts\run_qemu.ps1
```

**3. Deploy in Terminal 2.** Wait for the guest to accept SSH connections. These scripts use the default account and passwordless `sudo` on the local Quick Start VM. Use them only with that VM.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy_qnx.ps1
powershell -ExecutionPolicy Bypass -File scripts\guest_services.ps1 -Profile lab
Invoke-RestMethod http://127.0.0.1:1502/api/health
```

**4. Launch the workbench.** When the health check returns `access_mode: OBSERVE`, start the launcher in Terminal 2.

```powershell
.\start_workbench.bat
```

The UI checks `/api/mode` once when it loads. If you opened it before the guest was ready, select **LIVE_QNX** manually. After **Build & Deploy**, open **Evidence** and look for `qcc -Vgcc_ntox86_64` and the guest path `/tmp/qnx2studio/<project>/<build>/conv1_app`.

## First comparison

Four items are waiting. Will a rule that boosts speed at five items give the same answer as one that boosts at three?

```mermaid
flowchart LR
    accTitle: Two builds at queue depth four
    accDescr: Build A requests 30 percent. Lowering the threshold from five to three makes build B request 70 percent for the same input.
    Q(["Queue depth: 4"]) --> A["Build A · boost_at = 5"]
    Q --> B["Build B · boost_at = 3"]
    A --> S["Request 30%"]
    B --> F["Request 70%"]
```

1. Open **Learn** to see the goal. Under **Create**, name a new Conveyor Conv1 project and click **Create project**. The workbench copies the [starter](templates/conveyor_conv1/control.c) to your project's `src/control.c`.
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

3. Click **Save** and **Build & Deploy**. Enter `4` in **Queue depth (0-20)** and click **Publish Input & Run**. Repeat with `2`. Try any other inputs from the table before changing the code.
4. For **version B**, change `boost_at` from `5u` to `3u`. Save, rebuild and repeat the same inputs. The run button uses the latest build.
5. In **Runs**, mark the earlier input-`4` record **A** and the later one **B**. Click **Compare A and B**. Check the source change, then compare the two input-`2` records.

| Queue depth | A · `5u` | B · `3u` | What the input tests |
|---:|---:|---:|---|
| **4** | **30%** | **70%** | The effect of changing just the threshold |
| 2 | 30% | 30% | Both builds still take the lower branch |
| 0 | 0% | 0% | The empty queue takes priority |
| **3** | **30%** | **70%** | B includes the exact threshold |
| 5 | 70% | 70% | A includes the exact threshold |
| 6 | 70% | 70% | Both builds take the higher branch |

The table gives expected requests. The [Codelab](docs/codelab/CODELAB.md) records an earlier QNX 8.0 guest run covering all twelve cases. Use **Open** to return to your own saved project.

### Reproduce the five runs

Start a **new project** for the [opening example](#inside-the-workbench). The run IDs below assume you start with an empty history.

1. Delete the starter marker. In `choose_speed_pct()`, replace the entire function body with `return queue_depth * 10u;`.
2. Save and build once. Run `10`, `11`, `9` and `11` in order using **Publish Input & Run**.
3. Replace the return statement with `return queue_depth >= 10u ? 100u : queue_depth * 10u;`. Save, rebuild and run `11` again.
4. Compare `run-002` and `run-005`. Both show 100% in the readback row. Check **Write** and **Exit code** to see which app actually published it.

| Run | Input | Decision | Write | Readback |
|---|---:|---:|---|---:|
| `run-001` | 10 | 100% | Written · exit 0 | 100% |
| `run-002` | 11 | 110% | Skipped · exit 4 | 100% |
| `run-003` | 9 | 90% | Written · exit 0 | 90% |
| `run-004` | 11 | 110% | Skipped · exit 4 | 90% |
| `run-005` | 11 | 100% | Written · exit 0 | 100% |

Now compare `run-002` with `run-004`. Both computed 110% and skipped the write with `OUTPUT_OUT_OF_RANGE`. The readbacks differ because the previous successful runs wrote different requests. [Experiment A](docs/codelab/CODELAB.md#additional-experiment-a-checking-whether-a-run-wrote-100) walks through the saved evidence.

## How QNX runs the lab

On **LIVE_QNX**, [QPP](https://github.com/qnx/qnx-posix-publish-subscribe) exposes the two signals as POSIX files under `/dev/twin/Lab/Conv1/`. Three guest programs share them using `open`, `read` and `write`.

| Guest program | Role in a run |
|---|---|
| [lab_input](qnx/src/lab_input.c) | Publishes the requested integer from 0 to 20 to `QueueDepth`. |
| [conv1_app](templates/conveyor_conv1/main.c) | Reads the queue once, calls your C function and writes `TargetSpeedPct` only for results from 0 to 100. It reports the outcome as JSON and exits. |
| [qpp_adaptor](qnx/src/qpp_adaptor.c) | Reads both signals for the host through `GET /api/signals`, independently of the app's report. |

<details>
<summary>Follow version A through one guest run at queue depth 4</summary>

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

</details>

The [runner](host/backend/app/runner.py) saves the source and binary SHA-256 hashes with the build. After execution, it checks the app's JSON and exit code against the [observer's readback](host/backend/app/observe.py). A successful write belongs to the run when the app reports it, the requested and observed inputs agree with what the app read, and the observed target matches its decision.

## Reading the evidence

| Question | Where to look |
|---|---|
| What is visible now? | Select **Conv1**. The drawing and inspector use the same observation. A dash means there is no valid current value. A published zero appears as `0`. |
| What happened on a previous run? | Select **Explain** in **Runs**. **Analysis** shows the input, build, write verdict and a next experiment. [These explanations](host/backend/app/explain.py) work without an API key. |
| Did the two builds see the same input? | In **Compare**, read the app-reported inputs before interpreting the decisions. The source diff uses the saved builds, even if you have edited the file since then. |
| Which program ran? | **Evidence** lists the build or run ID, hashes, commands, exit codes, stdout and stderr. |

### Why an old value can still appear

QPP retains the last published request after the app exits. The host files behave the same way. If the next run skips a write, the previous value can still appear in **Conv1**.

- **Not attributed** means the evidence does not tie that value to the selected run.
- **`WRITE_UNCONFIRMED`** means the report leaves the write status unknown. A known skipped write has `write_ok: false`.
- **`OBSERVED_ONLY`** means the workbench can display an observation without a confirmed run in the current session.

> [!NOTE]
> Restarting the backend via `start_workbench.bat` clears session attribution. **Observed value · Run unconfirmed** is expected if a signal remains when you reopen the project. Use **Runs → Explain** for stored evidence or **Publish Input & Run** to confirm a new write.

A successful write can still implement the wrong rule. In the [second Codelab experiment](https://elepoint.github.io/QNX2Studio/codelab/), both builds exit with code 0. At input `12`, the condition `> 12u` requests 70% while `>= 12u` requests 90%. Run `11`, `12` and `13` to check the boundary.

## Observation and access

The lab runs in **OBSERVE · Read only** without a safety controller. You can edit and save `src/control.c`, publish a queue depth and let your application write its request. The read-only setting governs controller operations through the observation interface. It does not change OS permissions on QPP files.

| Layer | What OBSERVE blocks |
|---|---|
| Workbench | The UI offers no controller RUN, STOP, RESET, fault or load controls. |
| Host API | POST requests to `/api/control`, `/api/fault` and `/api/stress` return `409 READ_ONLY_OBSERVE_MODE` before the host contacts the guest. |
| Guest | `qpp_adaptor --mode observe` rejects non-GET requests with HTTP 409 before dispatch. |

The host validates project IDs and queue depth and uses fixed command arguments. `QNX2STUDIO_ACCESS_MODE` defaults to `OBSERVE` and never changes on a failed status check. A host in `CONTROL` returns `409 ACCESS_MODE_MISMATCH` if the guest cannot confirm `CONTROL`.

<details>
<summary>Optional Assistant and API keys</summary>

The **Assistant** drawer starts closed. Open it to ask about a selected run, then use **Hide Assistant** to return to the full workbench. The tutor needs your own key and per-project consent before sending context to Gemini, OpenAI or Anthropic over HTTPS. It cannot edit files, build, run or control the target.

The [key store](host/backend/app/secrets_store.py) keeps locally saved keys outside projects in `.runtime/secrets/`. It uses Windows DPAPI or POSIX permissions of `0700` for the directory and `0600` for files. Key changes require loopback access. The browser receives only masked status.

</details>

## Repository map

| Path | What to inspect |
|---|---|
| [templates/conveyor_conv1/](templates/conveyor_conv1/) | Starter function, reference rule, fixed C harness and signal catalog |
| [host/frontend/](host/frontend/) | React workbench, DXF display, run comparison and optional tutor drawer |
| [host/backend/](host/backend/) | FastAPI project storage, builds, execution, readback, explanations and tests |
| [qnx/](qnx/) | Guest programs, build rules and QPP catalogs |
| [assets/drawings/](assets/drawings/) | Bundled DXF files from [generate_drawings.py](scripts/generate_drawings.py) |
| [scripts/](scripts/) | Workbench launcher, VM setup, deployment and regression checks |
| [docs/codelab/](docs/codelab/) | Interactive Codelab and Markdown walkthrough |

Projects and run records default to `.runtime/`. Git ignores that directory along with `.qemu/` and `.qpp/`.

## Tests

With the host dependencies installed and `gcc` on `PATH`, run these checks from the repository root.

```powershell
.\.venv\Scripts\pytest.exe host/backend/tests -q
cd host\frontend
npm.cmd test
npm.cmd run build
cd ..\..
```

The backend suite exercises mock builds, runs, observation and explanations. Tutor tests simulate the provider. The suite does not call real providers or conduct a learner study.

For a guest check, leave the **LIVE_QNX** lab and workbench running. In another terminal, run [live_matrix.py](scripts/live_matrix.py). It creates a project through the workbench API and saves its results under `.runtime/evidence/`.

```powershell
.\.venv\Scripts\python.exe scripts/live_matrix.py --target LIVE_QNX --phases ab,extended
```

**V13** is an isolated CB1 target regression from an **earlier hackathon iteration**. It runs separately from the Conv1 lab. [verify_v13_control.py](scripts/verify_v13_control.py) expects `-Profile control` on the guest and `QNX2STUDIO_ACCESS_MODE=CONTROL` on the host API. The script defaults to `http://127.0.0.1:8001`.

## License

MIT · [LICENSE](LICENSE). QNX, QNX SDP and the Quick Start image are separate products under their own terms and are not included.

QNX and BlackBerry are trademarks of BlackBerry Limited. QNX2Studio is an independent hackathon project and is not affiliated with or endorsed by BlackBerry.
