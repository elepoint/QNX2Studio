"""Automated tests for scripts/workbench.py single-window launcher."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[3]
WORKBENCH_SCRIPT = ROOT / "scripts" / "workbench.py"
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _load_workbench():
    spec = importlib.util.spec_from_file_location("workbench_under_test", WORKBENCH_SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _port_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _http_200(url: str) -> bool:
    try:
        with _NO_PROXY_OPENER.open(url, timeout=1.0) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        handle = k32.OpenProcess(0x00100000 | 0x1000, False, pid)
        if not handle:
            return False
        try:
            return k32.WaitForSingleObject(handle, 0) == 0x102
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@pytest.mark.parametrize("occupied_port", [8000, 5173])
def test_refuses_launch_when_port_occupied(occupied_port: int):
    if _port_listening(occupied_port):
        pytest.skip(f"Port {occupied_port} is already occupied before test.")

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", occupied_port))
    srv.listen(8)
    try:
        res = subprocess.run(
            [sys.executable, str(WORKBENCH_SCRIPT), "--no-browser"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res.returncode != 0
        assert str(occupied_port) in (res.stderr + res.stdout)

        # Verify the pre-existing listener socket is untouched and still accepts connections.
        srv.settimeout(2.0)
        with socket.create_connection(("127.0.0.1", occupied_port), timeout=2.0):
            conn, _ = srv.accept()
            conn.close()
    finally:
        srv.close()


def test_starts_both_servers_and_stops_cleanly_on_enter(tmp_path: Path):
    assert not _port_listening(8000), "Port 8000 must be free before test."
    assert not _port_listening(5173), "Port 5173 must be free before test."

    log_path = tmp_path / "workbench.log"
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [sys.executable, str(WORKBENCH_SCRIPT), "--no-browser"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    log_file.flush()
                    pytest.fail(
                        f"workbench exited prematurely ({proc.returncode}):\n{log_path.read_text(encoding='utf-8', errors='replace')}"
                    )
                if _http_200("http://127.0.0.1:8000/api/health") and _http_200("http://127.0.0.1:5173/"):
                    break
                time.sleep(0.25)
            else:
                log_file.flush()
                pytest.fail(
                    f"Timed out waiting for :8000 and :5173 HTTP 200:\n{log_path.read_text(encoding='utf-8', errors='replace')}"
                )

            assert proc.stdin is not None
            proc.stdin.write("\n")
            proc.stdin.flush()
            rc = proc.wait(timeout=15)
            assert rc == 0

            release_deadline = time.monotonic() + 5.0
            while time.monotonic() < release_deadline:
                if not _port_listening(8000) and not _port_listening(5173):
                    break
                time.sleep(0.1)
            assert not _port_listening(8000)
            assert not _port_listening(5173)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


@pytest.mark.parametrize("failing_role", ["api", "ui"])
def test_early_child_exit_stops_peer_process(tmp_path: Path, failing_role: str):
    wb = _load_workbench()
    pid_file = tmp_path / f"peer_{failing_role}.pid"

    peer_code = (
        "import os, pathlib, time; "
        f"pathlib.Path(r'{pid_file}').write_text(str(os.getpid()), encoding='utf-8'); "
        "time.sleep(60)"
    )
    failing_code = (
        "import pathlib, sys, time; "
        f"p = pathlib.Path(r'{pid_file}'); "
        "end = time.monotonic() + 5.0\n"
        "while time.monotonic() < end:\n"
        "    if p.exists() and p.read_text(encoding='utf-8').strip(): break\n"
        "    time.sleep(0.05)\n"
        "sys.exit(2)"
    )

    peer_cmd = [sys.executable, "-c", peer_code]
    failing_cmd = [sys.executable, "-c", failing_code]

    if failing_role == "api":
        rc = wb.run_workbench(no_browser=True, api_cmd=failing_cmd, ui_cmd=peer_cmd, ready_timeout=10.0)
    else:
        rc = wb.run_workbench(no_browser=True, api_cmd=peer_cmd, ui_cmd=failing_cmd, ready_timeout=10.0)

    assert rc != 0
    peer_pid = int(pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and _pid_alive(peer_pid):
        time.sleep(0.05)
    assert not _pid_alive(peer_pid)
