"""Single-window launcher for the QNX2Studio host API and web UI."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = ROOT / "host" / "frontend"
VITE_BIN = FRONTEND_DIR / "node_modules" / "vite" / "bin" / "vite.js"
HOST = "127.0.0.1"
API_PORT = 8000
UI_PORT = 5173
API_HEALTH_URL = f"http://{HOST}:{API_PORT}/api/health"
UI_URL = f"http://{HOST}:{UI_PORT}/"
UI_OPEN_URL = f"http://{HOST}:{UI_PORT}"
READY_TIMEOUT_SEC = 30.0
STOP_WAIT_SEC = 5.0

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    class Win32JobObject:
        """Own a Win32 Job Object configured with KILL_ON_JOB_CLOSE."""

        def __init__(self) -> None:
            handle = _kernel32.CreateJobObjectW(None, None)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = _kernel32.SetInformationJobObject(
                handle,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                err = ctypes.get_last_error()
                _kernel32.CloseHandle(handle)
                raise ctypes.WinError(err)
            self._handle: wintypes.HANDLE | None = handle

        def assign(self, proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
            if not self._handle:
                raise RuntimeError("Job Object handle is closed.")
            ok = _kernel32.AssignProcessToJobObject(
                self._handle,
                wintypes.HANDLE(int(proc._handle)),
            )
            if not ok:
                raise ctypes.WinError(ctypes.get_last_error())

        def close(self) -> None:
            if self._handle:
                _kernel32.CloseHandle(self._handle)
                self._handle = None


def find_python() -> Path:
    """Return the project virtual environment Python interpreter when present."""
    if os.name == "nt":
        candidate = ROOT / ".venv" / "Scripts" / "python.exe"
    else:
        candidate = ROOT / ".venv" / "bin" / "python"
    return candidate if candidate.is_file() else Path(sys.executable)


def check_uvicorn(python_exe: Path) -> None:
    """Verify uvicorn can be imported by the selected Python interpreter."""
    res = subprocess.run(
        [str(python_exe), "-c", "import uvicorn"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=15,
    )
    if res.returncode != 0:
        raise RuntimeError(
            f"uvicorn is not importable from {python_exe}. Install host/backend/requirements.txt first."
        )


def ensure_frontend_deps() -> str:
    """Return the Node.js executable and install frontend packages once if missing."""
    node_exe = shutil.which("node")
    if not node_exe:
        raise RuntimeError("node was not found on PATH. Install Node.js first.")
    if not VITE_BIN.is_file():
        if os.name == "nt":
            npm_exe = shutil.which("npm.cmd") or shutil.which("npm")
        else:
            npm_exe = shutil.which("npm")
        if not npm_exe:
            raise RuntimeError("npm was not found on PATH and frontend dependencies are missing.")
        print("Installing frontend dependencies (npm ci)...", flush=True)
        res = subprocess.run([npm_exe, "ci"], cwd=FRONTEND_DIR)
        if res.returncode != 0 or not VITE_BIN.is_file():
            raise RuntimeError("npm ci failed to install Vite in host/frontend.")
    return node_exe


def port_in_use(host: str, port: int) -> bool:
    """Return True if a TCP listener accepts connections on host:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def _http_200(url: str) -> bool:
    try:
        with _NO_PROXY_OPENER.open(url, timeout=1.0) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def terminate_procs(procs: list[subprocess.Popen]) -> None:
    """Stop spawned child processes cleanly with terminate -> wait -> kill."""
    for proc in procs:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
    deadline = time.monotonic() + STOP_WAIT_SEC
    for proc in procs:
        if proc.poll() is None:
            remaining = max(0.05, deadline - time.monotonic())
            try:
                proc.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                pass
    for proc in procs:
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=STOP_WAIT_SEC)
            except (subprocess.TimeoutExpired, OSError):
                pass


def _watch_stdin(stop_event: threading.Event) -> None:
    try:
        line = sys.stdin.readline()
    except Exception:
        return
    if line:
        stop_event.set()


def run_workbench(
    no_browser: bool = False,
    api_cmd: list[str] | None = None,
    ui_cmd: list[str] | None = None,
    ready_timeout: float = READY_TIMEOUT_SEC,
) -> int:
    """Launch API and UI in the current console, wait for readiness, and clean up on exit."""
    occupied = [port for port in (API_PORT, UI_PORT) if port_in_use(HOST, port)]
    if occupied:
        addrs = ", ".join(f"{HOST}:{port}" for port in occupied)
        print(
            f"Error: {addrs} already in use. Existing servers were left untouched; stop them before launching.",
            file=sys.stderr,
            flush=True,
        )
        return 1

    ui_cmd_is_default = ui_cmd is None
    try:
        if api_cmd is None:
            python_exe = find_python()
            check_uvicorn(python_exe)
            api_cmd = [
                str(python_exe),
                "-m",
                "uvicorn",
                "app.main:app",
                "--app-dir",
                "host/backend",
                "--host",
                HOST,
                "--port",
                str(API_PORT),
            ]
        if ui_cmd is None:
            node_exe = ensure_frontend_deps()
            ui_cmd = [
                node_exe,
                os.path.join("node_modules", "vite", "bin", "vite.js"),
                "--host",
                HOST,
                "--port",
                str(UI_PORT),
                "--strictPort",
            ]
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr, flush=True)
        return 1

    job = None
    if os.name == "nt":
        try:
            job = Win32JobObject()
        except OSError as exc:
            print(f"Error: failed to initialize Windows Job Object: {exc}", file=sys.stderr, flush=True)
            return 1

    procs: list[subprocess.Popen] = []
    stop_event = threading.Event()
    prev_sigterm = None
    has_sigterm = hasattr(signal, "SIGTERM")

    def _on_sigterm(_signum, _frame) -> None:
        stop_event.set()

    try:
        if has_sigterm:
            prev_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, _on_sigterm)

        print("Starting QNX2Studio API and UI...", flush=True)
        api_proc = subprocess.Popen(api_cmd, cwd=ROOT, stdin=subprocess.DEVNULL)
        procs.append(api_proc)
        if job is not None:
            try:
                job.assign(api_proc)
            except OSError as exc:
                print(f"Error: failed to assign API process to Job Object: {exc}", file=sys.stderr, flush=True)
                return 1

        ui_cwd = FRONTEND_DIR if ui_cmd_is_default else ROOT
        ui_proc = subprocess.Popen(ui_cmd, cwd=ui_cwd, stdin=subprocess.DEVNULL)
        procs.append(ui_proc)
        if job is not None:
            try:
                job.assign(ui_proc)
            except OSError as exc:
                print(f"Error: failed to assign UI process to Job Object: {exc}", file=sys.stderr, flush=True)
                return 1

        deadline = time.monotonic() + ready_timeout
        api_ready = False
        ui_ready = False
        while time.monotonic() < deadline:
            if stop_event.is_set():
                return 0
            api_rc = api_proc.poll()
            if api_rc is not None:
                print(f"Error: API process exited early with code {api_rc}.", file=sys.stderr, flush=True)
                return 1
            ui_rc = ui_proc.poll()
            if ui_rc is not None:
                print(f"Error: UI process exited early with code {ui_rc}.", file=sys.stderr, flush=True)
                return 1
            api_ready = _http_200(API_HEALTH_URL)
            ui_ready = _http_200(UI_URL)
            if api_ready and ui_ready:
                break
            time.sleep(0.25)
        else:
            missing = []
            if not api_ready:
                missing.append(API_HEALTH_URL)
            if not ui_ready:
                missing.append(UI_URL)
            print(
                f"Error: timed out waiting for HTTP 200 from {', '.join(missing)}.",
                file=sys.stderr,
                flush=True,
            )
            return 1

        if not no_browser:
            try:
                webbrowser.open(UI_OPEN_URL)
            except Exception as exc:
                print(f"Could not open browser automatically: {exc}", file=sys.stderr, flush=True)

        print(
            "QNX2Studio is ready:\n"
            f"  UI:  {UI_OPEN_URL}\n"
            f"  API: http://{HOST}:{API_PORT}\n"
            "Press Enter, Ctrl+C, or close this window to stop both servers.",
            flush=True,
        )

        threading.Thread(target=_watch_stdin, args=(stop_event,), daemon=True).start()
        while not stop_event.is_set():
            api_rc = api_proc.poll()
            if api_rc is not None:
                print(f"Error: API process exited unexpectedly with code {api_rc}.", file=sys.stderr, flush=True)
                return 1
            ui_rc = ui_proc.poll()
            if ui_rc is not None:
                print(f"Error: UI process exited unexpectedly with code {ui_rc}.", file=sys.stderr, flush=True)
                return 1
            stop_event.wait(0.2)

        print("Stopping QNX2Studio...", flush=True)
        return 0
    except KeyboardInterrupt:
        print("\nStopping QNX2Studio...", flush=True)
        return 0
    finally:
        if has_sigterm and prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
        terminate_procs(list(reversed(procs)))
        if job is not None:
            job.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Start QNX2Studio API and UI in one window.")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not open the browser automatically when ready.",
    )
    args = parser.parse_args(argv)
    return run_workbench(no_browser=args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
