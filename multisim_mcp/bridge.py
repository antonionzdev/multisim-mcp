"""Bridge to the 32-bit PowerShell worker that talks to Multisim's COM automation API."""

from __future__ import annotations

import itertools
import json
import os
import queue
import subprocess
import threading
from pathlib import Path
from typing import Any

WORKER_SCRIPT = Path(__file__).resolve().parent / "worker" / "com_worker.ps1"
POWERSHELL_32 = Path(os.environ.get("WINDIR", r"C:\Windows")) / "SysWOW64" / "WindowsPowerShell" / "v1.0" / "powershell.exe"

DEFAULT_TIMEOUT = 60.0


class MultisimError(RuntimeError):
    """Raised when Multisim (or the worker) reports a failure."""


class ComBridge:
    """Owns one 32-bit worker process and serialises requests to it."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._lock = threading.Lock()
        self._ids = itertools.count(1)

    def _start(self) -> None:
        if not POWERSHELL_32.exists():
            raise MultisimError(f"32-bit PowerShell not found at {POWERSHELL_32}. This server only runs on Windows.")
        self._lines = queue.Queue()
        self._proc = subprocess.Popen(
            [str(POWERSHELL_32), "-STA", "-NoProfile", "-NonInteractive", "-File", str(WORKER_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        threading.Thread(target=self._pump, args=(self._proc, self._lines), daemon=True).start()

    @staticmethod
    def _pump(proc: subprocess.Popen[str], out: queue.Queue[str | None]) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            out.put(line)
        out.put(None)

    def _kill(self) -> None:
        """Kill the worker and everything it spawned (Multisim's own helper processes would otherwise be orphaned)."""
        if self._proc is not None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self._proc.pid)],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            self._proc.kill()
            self._proc = None

    def request(self, op: str, timeout: float = DEFAULT_TIMEOUT, **fields: Any) -> dict[str, Any]:
        """Send one request and return the full response dict (raises MultisimError on failure)."""
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            assert self._proc is not None and self._proc.stdin is not None
            req_id = next(self._ids)
            self._proc.stdin.write(json.dumps({"id": req_id, "op": op, **fields}) + "\n")
            self._proc.stdin.flush()
            while True:
                try:
                    line = self._lines.get(timeout=timeout)
                except queue.Empty:
                    self._kill()
                    raise MultisimError(
                        f"Multisim did not answer '{op}' within {timeout:.0f}s. The COM worker was restarted; "
                        "reconnect and reopen the circuit. Check Multisim for a modal dialog waiting for input."
                    ) from None
                if line is None:
                    self._proc = None
                    raise MultisimError("The COM worker exited unexpectedly.")
                try:
                    resp = json.loads(line)
                except json.JSONDecodeError:
                    continue  # stray output; ignore
                if resp.get("id") != req_id:
                    continue
                if not resp.get("ok"):
                    raise MultisimError(resp.get("error", "unknown error"))
                return resp

    def close(self) -> None:
        """Disconnect from Multisim cleanly, then stop the worker."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._proc.stdin is not None:
                try:
                    self._proc.stdin.write(json.dumps({"id": 0, "op": "disconnect"}) + "\n")
                    self._proc.stdin.flush()
                    self._lines.get(timeout=10)
                except (OSError, queue.Empty):
                    pass
            self._kill()
