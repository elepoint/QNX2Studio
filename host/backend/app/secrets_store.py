"""Local API key vault: <runtime>/secrets/, physically apart from <runtime>/projects/.

Windows keys are encrypted with the current user's DPAPI (no password prompt, no extra package).
POSIX keys are stored like an SSH key: directory 0700, file 0600.
The browser only ever receives a masked status, never a key.
"""
from __future__ import annotations

import ctypes
import os
import re
import sys
from pathlib import Path

from . import projects
from .projects import ProjectError

PROVIDERS = {
    "gemini": {"env": "GEMINI_API_KEY", "default_model": "gemini-2.5-flash"},
    "openai": {"env": "OPENAI_API_KEY", "default_model": "gpt-4o-mini"},
    "anthropic": {"env": "ANTHROPIC_API_KEY", "default_model": "claude-3-5-haiku-latest"},
}
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}  # "testclient" is Starlette's in-process client
KEY_RE = re.compile(r"^[\x21-\x7e]{8,512}$")


def vault_dir() -> Path:
    return projects.runtime_dir() / "secrets"


def require_loopback(request) -> None:
    host = request.client.host if request.client else None
    if host not in LOOPBACK_HOSTS:
        raise ProjectError(403, "LOOPBACK_ONLY")


# ---- Windows DPAPI -----------------------------------------------------------------

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    buffer = ctypes.create_string_buffer(data, len(data))
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    call = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not call(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _path(provider: str) -> Path:
    return vault_dir() / (f"{provider}.dpapi" if sys.platform == "win32" else f"{provider}.key")


def _check(provider: str) -> None:
    if provider not in PROVIDERS:
        raise ProjectError(400, "UNKNOWN_PROVIDER")


def save_key(provider: str, key: str) -> None:
    _check(provider)
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise ProjectError(400, "INVALID_KEY_FORMAT")
    folder = vault_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        _path(provider).write_bytes(_dpapi(key.encode("ascii"), True))
        return
    os.chmod(folder, 0o700)
    target = _path(provider)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(key.encode("ascii"))
    os.chmod(target, 0o600)


def delete_key(provider: str) -> None:
    _check(provider)
    _path(provider).unlink(missing_ok=True)


def _env_file_key(name: str) -> str | None:
    try:
        lines = (projects.ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return None
    for line in lines:
        left, _, right = line.strip().removeprefix("export ").partition("=")
        if left.strip() == name and right.strip().strip("\"'"):
            return right.strip().strip("\"'")
    return None


def get_key(provider: str) -> tuple[str | None, str | None]:
    """(key, source) for server-side use only. Order: local vault, process environment, .env."""
    _check(provider)
    file = _path(provider)
    if file.is_file():
        try:
            raw = file.read_bytes()
            return (_dpapi(raw, False) if sys.platform == "win32" else raw).decode("ascii"), "local"
        except (OSError, UnicodeError):
            pass
    name = PROVIDERS[provider]["env"]
    if os.environ.get(name, "").strip():
        return os.environ[name].strip(), "env"
    from_file = _env_file_key(name)
    return (from_file, ".env") if from_file else (None, None)


def status() -> dict:
    out = {}
    for provider, info in PROVIDERS.items():
        key, source = get_key(provider)
        out[provider] = {
            "configured": key is not None, "source": source,
            "masked": None if key is None else ("*" * 8 + key[-4:] if len(key) >= 16 else "*" * 8),
            "default_model": info["default_model"],
        }
    return out


def scrub(text: str, *keys: str | None) -> str:
    for key in keys:
        if key:
            text = text.replace(key, "[redacted]")
    return text
