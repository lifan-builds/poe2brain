# SPDX-License-Identifier: GPL-3.0-only
"""One-click start for the dashboard, with no console window.

The desktop shortcut runs ``pythonw -m poe2brain.buyer.launcher``: if the dashboard is
already up it just opens the page, otherwise it starts the server in the background (no
window) and opens the page once it answers. The server closes itself a few minutes after
the last page is closed (setting ``close_after_page_minutes``), or from the page's
「關閉儀表板」 button.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

SHORTCUT_NAME = "POE2 儀表板"


def repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def is_up(port: int, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as r:
            return r.status == 200 and json.loads(r.read() or b"{}").get("app") == "poe2-buyer"
    except Exception:  # noqa: BLE001
        return False


def _pythonw() -> str:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def start_hidden(port: int) -> None:
    """Start the server with no window, detached from whoever started us."""
    cmd = [_pythonw(), "-m", "poe2brain.buyer", "--no-browser", "--port", str(port)]
    flags = 0
    if os.name == "nt":
        flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    subprocess.Popen(  # noqa: S603 - our own interpreter and module
        cmd,
        cwd=repo_root(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="poe2-buyer-launch")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args(argv)
    port = args.port
    if not port:
        from poe2brain.buyer.settings import load_settings

        port = load_settings().port
    if not is_up(port):
        start_hidden(port)
        deadline = time.time() + 90
        while time.time() < deadline and not is_up(port):
            time.sleep(0.5)
    if not args.no_open:
        webbrowser.open(f"http://127.0.0.1:{port}/")
    return 0


def create_desktop_shortcut(port: int) -> Path:
    """A 「POE2 儀表板」 shortcut on the desktop (Windows) that runs this launcher."""
    if os.name != "nt":
        raise RuntimeError("桌面捷徑只支援 Windows")
    target = _pythonw()
    root = str(repo_root())
    ps = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$desk = [Environment]::GetFolderPath('Desktop')
$path = Join-Path $desk ($env:SC_NAME + '.lnk')
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($path)
$lnk.TargetPath = $env:SC_TARGET
$lnk.Arguments = $env:SC_ARGS
$lnk.WorkingDirectory = $env:SC_ROOT
$lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
$lnk.Description = 'POE2 dashboard: start in the background and open the page'
$lnk.Save()
Write-Output $path
"""
    env = {
        **os.environ,
        "SC_NAME": SHORTCUT_NAME,
        "SC_TARGET": target,
        "SC_ARGS": f"-m poe2brain.buyer.launcher --port {port}",
        "SC_ROOT": root,
    }
    r = subprocess.run(  # noqa: S603
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:300])
    return Path(r.stdout.strip().splitlines()[-1])


if __name__ == "__main__":
    sys.exit(main())
