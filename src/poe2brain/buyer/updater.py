# SPDX-License-Identifier: GPL-3.0-only
"""Keep the dashboard on the latest version of its git branch.

Every few minutes the dashboard runs ``git fetch``. When the branch has new commits
it pulls them and restarts itself: a small detached shell waits for this process to
exit, runs ``uv sync --extra buyer`` only if the dependencies changed, and starts the
dashboard again with the same arguments (without opening a new browser tab; the open
page reconnects and reloads on its own). Local edits are never overwritten: a pull
that isn't a fast-forward is skipped and reported.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

_LOG = logging.getLogger(__name__)
DEP_FILES = ("pyproject.toml", "uv.lock")


def repo_root() -> Path | None:
    p = Path(__file__).resolve()
    for d in p.parents:
        if (d / ".git").exists() and (d / "pyproject.toml").exists():
            return d
    return None


def _git(root: Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=flags,
    )


def _dep_hash(root: Path) -> str:
    h = hashlib.sha256()
    for name in DEP_FILES:
        f = root / name
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()


def check(root: Path | None = None) -> dict[str, object]:
    """Fetch and report how many commits the branch is behind its upstream."""
    root = root or repo_root()
    if root is None or shutil.which("git") is None:
        return {"available": False, "reason": "不是 git 安裝，無法自動更新"}
    f = _git(root, "fetch", "--quiet")
    if f.returncode != 0:
        return {"available": False, "reason": f"git fetch 失敗：{f.stderr.strip()[:200]}"}
    r = _git(root, "rev-list", "--count", "HEAD..@{u}")
    if r.returncode != 0:
        return {"available": False, "reason": "這個分支沒有設定上游"}
    behind = int(r.stdout.strip() or 0)
    log = ""
    if behind:
        log = _git(root, "log", "--format=%s", "HEAD..@{u}").stdout.strip()
    return {"available": True, "behind": behind, "changes": log.splitlines()[:10]}


def _drop_identical_untracked(root: Path) -> None:
    """Remove untracked files that the update adds with exactly the same content.

    Otherwise git refuses the fast-forward ("untracked working tree files would be
    overwritten"), e.g. for a data file generated on this PC and then committed.
    """
    added = _git(root, "diff", "--name-only", "--diff-filter=A", "HEAD", "@{u}")
    if added.returncode != 0:
        return
    for rel in added.stdout.splitlines():
        f = root / rel
        if not f.is_file() or _git(root, "ls-files", "--error-unmatch", rel).returncode == 0:
            continue
        show = subprocess.run(
            ["git", "show", f"@{{u}}:{rel}"],
            cwd=root,
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if show.returncode == 0 and show.stdout == f.read_bytes():
            f.unlink()


def pull(root: Path | None = None) -> dict[str, object]:
    """Fast-forward to upstream. Returns {"ok", "deps_changed"} or {"ok": False, "error"}."""
    root = root or repo_root()
    if root is None:
        return {"ok": False, "error": "找不到程式資料夾"}
    before = _dep_hash(root)
    _drop_identical_untracked(root)
    r = _git(root, "pull", "--ff-only", "--quiet")
    if r.returncode != 0:
        return {"ok": False, "error": f"git pull 失敗：{(r.stderr or r.stdout).strip()[:300]}"}
    return {"ok": True, "deps_changed": _dep_hash(root) != before}


def _ps_encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def restart_script_windows(
    root: Path, args: list[str], deps_changed: bool, pid: int, log: Path
) -> str:
    """PowerShell that waits for `pid` to exit, syncs if needed and starts us again."""
    uv = (shutil.which("uv") or "uv").replace("'", "''")
    lp = str(log).replace("'", "''")
    rp = str(root).replace("'", "''")
    arg_list = ",".join("'" + a.replace("'", "''") + "'" for a in ["run", "poe2-buyer", *args])
    steps = [
        f"Start-Transcript -Path '{lp}' -Force | Out-Null",
        f"Set-Location -LiteralPath '{rp}'",
        f"Wait-Process -Id {pid} -Timeout 30 -ErrorAction SilentlyContinue",
        "Start-Sleep -Seconds 1",
    ]
    if deps_changed:
        steps.append(f"& '{uv}' sync --extra buyer")
    steps += [
        f"Start-Process -WindowStyle Minimized -WorkingDirectory '{rp}' -FilePath '{uv}' "
        f"-ArgumentList {arg_list}",
        "Stop-Transcript | Out-Null",
    ]
    return "\n".join(steps)


def restart_command(
    root: Path, args: list[str], deps_changed: bool, pid: int, log: Path | None = None
) -> list[str]:
    """Command that, once run, leaves a process behind that restarts the dashboard.

    On Windows the dashboard runs inside uv's job object, which kills every child when
    the dashboard exits, so the waiter is created through WMI (Win32_Process.Create),
    which starts it outside that job.
    """
    uv = shutil.which("uv") or "uv"
    if os.name == "nt":
        log = log or root / "update-restart.log"
        inner = "powershell -NoProfile -WindowStyle Hidden -EncodedCommand " + _ps_encoded(
            restart_script_windows(root, args, deps_changed, pid, log)
        )
        launcher = (
            "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
            f"-Arguments @{{CommandLine='{inner}'}}; exit $r.ReturnValue"
        )
        return [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            _ps_encoded(launcher),
        ]
    steps = [f"while kill -0 {pid} 2>/dev/null; do sleep 0.3; done"]
    if deps_changed:
        steps.append(f"{shlex.quote(uv)} sync --extra buyer")
    steps.append(
        " ".join(shlex.quote(x) for x in [uv, "run", "poe2-buyer", *args]) + " >/dev/null 2>&1 &"
    )
    return ["sh", "-c", "; ".join(steps)]


def relaunch_args(argv: list[str]) -> list[str]:
    """Same arguments as this run, but never open another browser tab."""
    out = [a for a in argv if a != "--no-browser"]
    return [*out, "--no-browser"]


def spawn_restart(root: Path, deps_changed: bool, argv: list[str] | None = None) -> None:
    """Leave a process behind that restarts the dashboard once this one exits.

    Raises if the restarter could not be started, so the caller keeps running.
    """
    from poe2brain.buyer.settings import app_dir

    args = relaunch_args(sys.argv[1:] if argv is None else argv)
    cmd = restart_command(root, args, deps_changed, os.getpid(), app_dir() / "update-restart.log")
    _LOG.info("restarting for update")
    if os.name == "nt":
        r = subprocess.run(
            cmd,
            cwd=root,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode != 0:
            raise RuntimeError(
                f"無法啟動重開程序（{r.returncode}）：{(r.stderr or r.stdout)[:200]}"
            )
        return
    subprocess.Popen(  # noqa: S603
        cmd,
        cwd=root,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
