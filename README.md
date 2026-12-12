# QNX2Studio

**Write a C rule, run it on QNX 8.0, and follow its input and output on a drawing. Change the rule and compare both runs with the same input.**

QNX2Studio is a small developer workbench for a first QNX control app. A learner owns a project, edits one function
(`choose_speed_pct` in `src/control.c`), builds it, runs it once on a QNX 8.0 x86_64 guest, and sees which input was read,
which build ran, what was written and what QPP reports afterwards. Everything on screen comes from stored run records and
from reading two signals, so a value is never credited to a run that did not write it.

- **Learn / Create / Open** - read the goal, make your own copy of the Conveyor Conv1 template, reopen it later.
- **Build & Deploy / Publish Input & Run** - real commands, exit codes, build and run ids, and SHA-256 of source and binary are shown.
- **LIVE_QNX or MOCK_QNX** - real QNX SDP 8.0 `qcc` plus a QNX 8.0 QEMU guest, or the same `control.c` compiled by the host `gcc` with plain files instead of QPP. The two are labelled everywhere and never compared with each other.
- **OBSERVE (read only)** - the lab runs with no safety controller. Change requests are refused by the UI, by the host API (HTTP 409) and by the target adaptor (HTTP 409).
- **Keyless explanation** - four steps (what was read, what ran, what was written, next experiment) without any API key.
- **Optional read-only AI tutor** - Gemini, OpenAI or Anthropic over plain HTTP, only with your own key and your permission per project. It cannot edit, build, run or control anything.

The values are requests (target speed in percent of maximum). They do not describe a physical conveyor, and this project is not a safety system.

## Quick start without a VM (MOCK_QNX)

Requirements: Python 3.10+, Node.js with npm, a host C compiler (`gcc`) on `PATH`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r host/backend/requirements.txt
cd host\frontend; npm.cmd ci; cd ..\..
.\start_workbench.bat
```

On Windows 10, `.\start_workbench.bat` starts the API (`127.0.0.1:8000`) and web UI (`127.0.0.1:5173`) in one window, opens `http://127.0.0.1:5173` automatically once both are ready, and stops both servers when you press `Enter`, press `Ctrl+C`, or close the window (pass `--no-browser` to skip opening the browser).
Choose **Create**, create a project, write the rule, press **Build & Deploy**, then **Publish Input & Run**.
For `MOCK_QNX` on non-Windows hosts (unverified fallback), run `python3 scripts/workbench.py`.

## Full run on QNX 8.0 (LIVE_QNX)

Verified on Windows 10, QNX SDP 8.0 (`qcc`, `gcc_ntox86_64`), QEMU 11.1.0 and the QNX 8.0 Quick Start Target Image (x86_64), PuTTY `plink`/`pscp`.

1. Put the Quick Start image files (`ifs.bin`, `disk-qemu`) in `.qemu/qemu/output/` and a QPP v1.1.0 build at `.qpp/qpp/nto/x86_64/o/qpp` (see the [QPP repository](https://github.com/qnx/qnx-posix-publish-subscribe)). Both folders are ignored by Git.
2. Build the guest programs. Load the SDP environment and run `make` in the **same** `cmd` call; do not read `%QNX_TARGET%` on that command line, because `cmd` expands it before the SDP script has run.

   ```powershell
   $bat = "$HOME\qnx800\qnxsdp-env.bat"   # or set QNX_SDP_ENV to your qnxsdp-env.bat / .sh
   cmd.exe /d /c "call `"$bat`" >nul 2>&1 && cd /d qnx && make all"
   ```

3. Start the guest (keep this window open) and, in another terminal, deploy and start the lab services:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\run_qemu.ps1
   powershell -ExecutionPolicy Bypass -File scripts\deploy_qnx.ps1
   powershell -ExecutionPolicy Bypass -File scripts\guest_services.ps1 -Profile lab
   Invoke-RestMethod http://127.0.0.1:1502/api/health      # access_mode: OBSERVE
   ```

4. Start the workbench (`.\start_workbench.bat`) and pick target **LIVE_QNX**.

`guest_services.ps1` uses the passwordless `sudo` of the Quick Start VM and its documented default account; it is meant for that local VM only.
Command-line evidence run (same API the UI uses): `python scripts/live_matrix.py --target LIVE_QNX --phases ab,extended`.

## The lab in one table

| Input | A (`boost_at = 5`) | B (`boost_at = 3`) |
|---:|---:|---:|
| 4 | 30 | 70 |
| 2 | 30 | 30 |
| 0 | 0 | 0 |
| 3 | 30 | 70 |
| 5 | 70 | 70 |
| 6 | 70 | 70 |

All twelve results were reproduced on a real QNX 8.0 guest. The step-by-step lab, including the independent challenge
(threshold 7, then 12 or more returns 90), is in [docs/codelab/](docs/codelab/index.html) ([Markdown](docs/codelab/CODELAB.md)).

## Safety model

| Layer | Behaviour in OBSERVE |
|---|---|
| UI | no RUN / STOP / RESET / fault / load controls |
| Host API | `POST /api/control`, `/api/fault`, `/api/stress` answer `409 READ_ONLY_OBSERVE_MODE` before contacting the target; a host in CONTROL mode facing a target that is not in CONTROL answers `409 ACCESS_MODE_MISMATCH` |
| Target | `qpp_adaptor --mode observe` answers `409` to every non-GET request before any handler runs |

- The host never runs a free-form command: it validates project id and queue depth (integer 0..20) and executes fixed argument arrays.
- Mode is chosen explicitly (`QNX2STUDIO_ACCESS_MODE`, default OBSERVE); a failed status call never changes it.
- API keys live in `.runtime/secrets/` (Windows DPAPI, or `0700`/`0600` files elsewhere), never inside a project folder, are only changed from loopback addresses, and the browser only sees a masked status.
- "Read only" describes this observation interface. It is not an operating-system write restriction on QPP files.

The original CB1 control demo is kept as an isolated regression: start the guest with `-Profile control`, run the host with
`QNX2STUDIO_ACCESS_MODE=CONTROL` and execute `python scripts/verify_v13_control.py`.

## Repository layout

| Path | Contents |
|---|---|
| `templates/conveyor_conv1/` | starter and reference `control.c`, fixed `main.c`, catalog |
| `qnx/` | guest programs (`qpp_adaptor`, `lab_input`, demo controller) and QPP catalogs |
| `host/backend/` | FastAPI app (`projects`, `runner`, `observe`, `explain`, `tutor`, `secrets_store`) and tests |
| `host/frontend/` | React workbench (Vite) |
| `assets/drawings/` | deterministic DXF drawings (`python scripts/generate_drawings.py`) |
| `scripts/` | workbench launcher, QEMU, deploy, guest services, evidence and regression scripts |
| `docs/codelab/` | dependency-free codelab |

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
