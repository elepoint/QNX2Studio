# QNX2Studio

**QNX2Studio helps developers trace a C code change through a QNX 8.0 build, a guest run, and a signal readback to check what the program actually wrote.**

QNX2Studio is a small developer workbench for a first QNX control app. A learner owns a project, edits one function
(`choose_speed_pct` in [`templates/conveyor_conv1/control.c`](templates/conveyor_conv1/control.c), copied to `src/control.c`),
builds it, runs it once on a QNX 8.0 x86_64 guest (or host `MOCK_QNX`), and sees which input was read, which build ran, what was written,
and what QPP reports afterwards. QNX2Studio compares the application's write report and recorded inputs against post-run signal readback,
and marks write status or attribution as unconfirmed (`WRITE_UNCONFIRMED`) or unattributed (`OBSERVED_ONLY` / `Not attributed`) when evidence is insufficient.

- **Learn / Create / Open** - read the goal, make your own copy of the Conveyor Conv1 template (`Create project`), and reopen it later.
- **Two-tier Workbench** - top tier pairs the `src/control.c` editor (`Save`, `Reload from disk`, `Build & Deploy`, `Queue depth (0-20)`, `Publish Input & Run`) with the `Conv1` CAD drawing and `Inspector` (live/latest observation); bottom tier keeps `Runs` (`Explain`, `A`, `B`, `Compare A and B`) visible alongside `Analysis` (selected run evidence), `Compare` (two saved run records), and `Evidence` tabs.
- **LIVE_QNX or MOCK_QNX** - real QNX SDP 8.0 `qcc` plus a QNX 8.0 QEMU guest, or the same `control.c` compiled by the host `gcc` with plain files instead of QPP. The two are labelled everywhere and never compared with each other.
- **OBSERVE · Read only** - the lab runs with no safety controller. Control, fault, and stress mutations are refused by the UI, by the host API (`HTTP 409 READ_ONLY_OBSERVE_MODE`), and by the target adaptor (`HTTP 409 READ_ONLY_OBSERVE_MODE`), while saving your project's `src/control.c`, publishing `QueueDepth`, and letting your compiled app write `TargetSpeedPct` are permitted.
- **Keyless explanation** - four steps (what was read, what ran, what was written, next experiment) in the `Analysis` tab without any API key.
- **Optional read-only AI tutor** - collapsible right drawer (collapsed by default via the top-bar `Assistant` / `Hide Assistant` toggle) supporting Gemini, OpenAI or Anthropic over plain HTTP, only with your own key and your permission per project. It cannot edit, build, run or control anything.

The values are requests (target speed in percent of maximum). They do not describe a physical conveyor, do not measure real-time deadlines, and this project is not a safety system.

## Why QNX

QNX2Studio separates QPP's POSIX shared-signal mechanism on QNX 8.0 from the workbench's build, run, and comparison evidence layer:

- **QPP POSIX signal sharing ([qnx/qnx-posix-publish-subscribe](https://github.com/qnx/qnx-posix-publish-subscribe)):** On QNX 8.0, `qpp` mounts `/dev/twin/Lab/Conv1/QueueDepth` and `/dev/twin/Lab/Conv1/TargetSpeedPct` as POSIX resource-manager files. Three separate programs communicate over those paths with standard `open`, `read`, and `write` calls: [`qnx/src/lab_input.c`](qnx/src/lab_input.c) publishes `QueueDepth`, the compiled app linking [`templates/conveyor_conv1/main.c`](templates/conveyor_conv1/main.c) and `src/control.c` reads `QueueDepth` once, evaluates `choose_speed_pct()`, writes `TargetSpeedPct` once (when in `0..100`), and exits, and [`qnx/src/qpp_adaptor.c`](qnx/src/qpp_adaptor.c) reads `/dev/twin` to expose signals read-only over HTTP (`--mode observe`). Because QPP keeps the last published `TargetSpeedPct` value after the app exits, an observer still sees that prior value if a subsequent run skips writing.
- **QNX2Studio evidence & comparison layer:** [`host/backend/app/runner.py`](host/backend/app/runner.py), [`host/backend/app/observe.py`](host/backend/app/observe.py), and [`host/backend/app/explain.py`](host/backend/app/explain.py) tie every build and run to source/binary SHA-256 hashes, stdout JSON reports, exit codes, and post-run signal readback, preventing leftover signal values from being silently credited to a failed or unconfirmed run and enabling keyless explanation and A/B diffs.

## Quick start without a VM (MOCK_QNX)

Requirements (Windows 10 baseline): Git, Python 3.10+, Node.js with npm, and a host C compiler (`gcc`) on `PATH`.

Clone the public repository from [github.com/elepoint/QNX2Studio](https://github.com/elepoint/QNX2Studio) (if you already have a local checkout, start from `python -m venv .venv` in the repository root):

```powershell
git clone https://github.com/elepoint/QNX2Studio.git QNX2Studio
cd QNX2Studio
```

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r host/backend/requirements.txt
cd host\frontend; npm.cmd ci; cd ..\..
.\start_workbench.bat
```

On Windows 10, [`start_workbench.bat`](start_workbench.bat) starts the API (`127.0.0.1:8000`) and web UI (`127.0.0.1:5173`) in one window, opens `http://127.0.0.1:5173` automatically once both are ready, and stops both servers when you press `Enter`, press `Ctrl+C`, or close the window (pass `--no-browser` to skip opening the browser). Keep that launcher window open while using the workbench, and run any extra CLI checks in a separate PowerShell terminal.
Choose **Create** -> **Create project**, remove `#define QNX2STUDIO_STARTER_TODO 1` in `src/control.c`, write `choose_speed_pct()`, click **Save**, **Build & Deploy**, then **Publish Input & Run**.
For `MOCK_QNX` on non-Windows hosts (unverified fallback), run [`scripts/workbench.py`](scripts/workbench.py) with `python3 scripts/workbench.py`.

## Full run on QNX 8.0 (LIVE_QNX)

Baseline flow verified on Windows 10, QNX SDP 8.0 (`qcc`, `gcc_ntox86_64`), QEMU 11.1.0, the QNX 8.0 Quick Start Target Image (`x86_64`), and PuTTY (`plink`/`pscp`), with QPP v1.1.0 ([qnx/qnx-posix-publish-subscribe](https://github.com/qnx/qnx-posix-publish-subscribe)).

1. Put the Quick Start image files (`ifs.bin`, `disk-qemu`) in `.qemu/qemu/output/` and a QPP v1.1.0 build at `.qpp/qpp/nto/x86_64/o/qpp` (check out tag `v1.1.0` from the [QPP repository](https://github.com/qnx/qnx-posix-publish-subscribe), load `qnxsdp-env.bat`, and run `make` in `.qpp/qpp` if building from source). Both folders are ignored by Git. Verify expected files before building:

   ```powershell
   Test-Path .qemu/qemu/output/ifs.bin
   Test-Path .qemu/qemu/output/disk-qemu
   Test-Path .qpp/qpp/nto/x86_64/o/qpp
   Test-Path "$HOME\qnx800\qnxsdp-env.bat"
   ```

2. Build the guest programs. Load the SDP environment and run `make` in the **same** `cmd` call; do not read `%QNX_TARGET%` on that command line, because `cmd` expands it before the SDP script has run.

   ```powershell
   $bat = if ($env:QNX_SDP_ENV) { $env:QNX_SDP_ENV } else { "$HOME\qnx800\qnxsdp-env.bat" }
   cmd.exe /d /c "call `"$bat`" >nul 2>&1 && cd /d qnx && make all"
   ```

3. Start the guest in Terminal 1 (keep this QEMU window open) via [`scripts/run_qemu.ps1`](scripts/run_qemu.ps1), and in a separate PowerShell terminal (at the `QNX2Studio` root) deploy via [`scripts/deploy_qnx.ps1`](scripts/deploy_qnx.ps1) and start the lab services via [`scripts/guest_services.ps1`](scripts/guest_services.ps1):

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\run_qemu.ps1
   ```

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\deploy_qnx.ps1
   powershell -ExecutionPolicy Bypass -File scripts\guest_services.ps1 -Profile lab
   Invoke-RestMethod http://127.0.0.1:1502/api/health      # access_mode: OBSERVE
   ```

4. Start the workbench in Terminal 2 (`.\start_workbench.bat`) **after** `/api/health` succeeds, keep it open, and confirm **Target** in the UI top bar shows **LIVE_QNX** (if the workbench opened before the guest was ready, `/api/mode` only runs once on initial load, so pick **LIVE_QNX** manually before clicking **Build & Deploy**). In the first build's **Evidence** tab, verify `qcc` (`-Vgcc_ntox86_64`) and the `/tmp/qnx2studio/.../conv1_app` guest path. Run any additional CLI checks (such as `live_matrix.py` or `409` checks) in a separate PowerShell terminal.

`guest_services.ps1` uses the passwordless `sudo` of the Quick Start VM and its documented default account; it is meant for that local VM only.
Command-line evidence run (same API the UI uses): [`scripts/live_matrix.py`](scripts/live_matrix.py) (`python scripts/live_matrix.py --target LIVE_QNX --phases ab,extended`).

## The lab in one table

Baseline lab (`boost_at = 5` vs `boost_at = 3`):

| Input | A (`boost_at = 5`) | B (`boost_at = 3`) |
|---:|---:|---:|
| 4 | 30 | 70 |
| 2 | 30 | 30 |
| 0 | 0 | 0 |
| 3 | 30 | 70 |
| 5 | 70 | 70 |
| 6 | 70 | 70 |

Earlier baseline verification reproduced all twelve baseline results on a real QNX 8.0 guest. Two separate diagnostic experiments in [docs/codelab/index.html](docs/codelab/index.html) ([Markdown](docs/codelab/CODELAB.md)) go further:

- **Experiment A (separate new project, input `11`):** `return queue_depth * 10u;` computes `110` and skips writing (`exit 4`, `OUTPUT_OUT_OF_RANGE`, leaving the prior QPP value unattributed), whereas `return queue_depth >= 10u ? 100u : queue_depth * 10u;` writes `100` (`exit 0`, `write_ok: true`, attributed).
- **Experiment B (separate new project, boundary at input `12` for rule `>= 12 -> 90%`):** comparing `queue_depth > 12u` (`70%`) against `queue_depth >= 12u` (`90%`), both returning `exit 0` and `write_ok: true`, alongside `11` and `13`.

## Safety model

| Layer | Behaviour in OBSERVE |
|---|---|
| UI | no RUN / STOP / RESET / fault / load controls |
| Host API | `POST /api/control`, `/api/fault`, `/api/stress` answer `409 READ_ONLY_OBSERVE_MODE` before contacting the target; a host in CONTROL mode facing a target that is not in CONTROL answers `409 ACCESS_MODE_MISMATCH` |
| Target | `qpp_adaptor --mode observe` answers `409` to every non-GET request before any handler runs |

- The host never runs a free-form command: it validates project id and queue depth (integer 0..20) and executes fixed argument arrays.
- Mode is chosen explicitly (`QNX2STUDIO_ACCESS_MODE`, default OBSERVE); a failed status call never changes it.
- Because active run attribution is tracked per backend session, reopening a project right after restarting `start_workbench.bat` shows `Observed value · Run unconfirmed` on the live banner rather than crediting a pre-restart signal; click **Explain** in **Runs** to inspect saved run evidence, or run **Publish Input & Run** once to confirm live attribution.
- API keys live in `.runtime/secrets/` (Windows DPAPI, or `0700`/`0600` files elsewhere), never inside a project folder, are only changed from loopback addresses, and the browser only sees a masked status.
- "Read only" describes this observation interface. It is not an operating-system write restriction on QPP files; within the lab workflow, saving `src/control.c`, publishing `QueueDepth`, and writing `TargetSpeedPct` from your compiled app remain permitted.

An earlier hackathon iteration's control target regression (`CB1`) is kept isolated from the learner workbench: start the guest with `-Profile control`, run the host with
`QNX2STUDIO_ACCESS_MODE=CONTROL` and execute [`scripts/verify_v13_control.py`](scripts/verify_v13_control.py) (`python scripts/verify_v13_control.py`).

## Repository layout

| Path | Contents |
|---|---|
| [`templates/conveyor_conv1/`](templates/conveyor_conv1/) | starter and reference `control.c`, fixed `main.c`, catalog |
| [`qnx/`](qnx/) | guest programs (`qpp_adaptor`, `lab_input`, demo controller) and QPP catalogs |
| [`host/backend/`](host/backend/) | FastAPI app (`projects`, `runner`, `observe`, `explain`, `tutor`, `secrets_store`) and tests |
| [`host/frontend/`](host/frontend/) | React workbench (Vite) |
| [`assets/drawings/`](assets/drawings/) | deterministic DXF drawings (`python ` [`scripts/generate_drawings.py`](scripts/generate_drawings.py)) |
| [`scripts/`](scripts/) | workbench launcher, QEMU, deploy, guest services, evidence and regression scripts |
| [`docs/codelab/`](docs/codelab/) | dependency-free codelab ([HTML](docs/codelab/index.html) / [Markdown](docs/codelab/CODELAB.md)) |

User data is stored under `.runtime/` (ignored by Git).

## Tests

```powershell
.\.venv\Scripts\pytest.exe host/backend/tests -q
cd host\frontend; npm.cmd test; npm.cmd run build
```

The backend tests cover projects, MOCK_QNX builds and runs, observation, explanations and the tutor with a simulated provider.
Real provider calls and a human learner study are not part of the automated tests.

## License

MIT, see [LICENSE](LICENSE). QNX, QNX SDP and the Quick Start image are separate products under their own terms and are not included.
QNX and BlackBerry are trademarks of BlackBerry Limited. QNX2Studio is an independent hackathon project and is not affiliated with or endorsed by BlackBerry.
