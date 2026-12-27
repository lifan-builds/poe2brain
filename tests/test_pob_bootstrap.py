# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from poe2brain import config
from poe2brain.cli._fast_common import _read_pob2_manifest_commit_fast
from poe2brain.config import POB2_PINNED_COMMIT, get_pob2_paths
from poe2brain.pob import bootstrap
from poe2brain.setup.doctor import run_doctor

OLD_COMMIT = "732031fad4a21147c6f15c3d18cb553a32c1d537"


def _windows_tree(root: Path) -> None:
    (root / "src" / "TreeData" / "1_0").mkdir(parents=True)
    (root / "src" / "HeadlessWrapper.lua").touch()
    (root / "runtime" / "lua").mkdir(parents=True)
    (root / "runtime" / "lua" / "dkjson.lua").touch()
    (root / "runtime" / "lua51.dll").touch()
    (root / "runtime" / "lua-utf8.dll").touch()


@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # Use Windows runtime discovery and readiness without changing pathlib's host OS.
    windows = SimpleNamespace(**vars(os))
    windows.name = "nt"
    monkeypatch.setattr(bootstrap, "os", windows)
    monkeypatch.setattr(config, "os", windows)
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("POE2BRAIN_POB2_DIR", raising=False)
    monkeypatch.delenv("POE2BRAIN_POB2_REF", raising=False)
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    app = tmp_path / "desktop"
    _windows_tree(app)
    monkeypatch.setattr(bootstrap, "_windows_existing_pob2_candidates", lambda **kw: [app])
    monkeypatch.setattr(bootstrap, "_smoke_test_windows_runtime", lambda paths: paths.is_ready)
    monkeypatch.setattr("poe2brain.pob.daemon.stop_background_daemon", lambda: None)
    return app


@pytest.fixture
def downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    refs: list[str] = []

    def download(dest: Path, ref: str, **kwargs: object) -> str:
        refs.append(ref)
        staged = tmp_path / "archive"
        _windows_tree(staged)
        bootstrap._swap_dir_atomically(staged, dest)
        return f"https://example.org/{ref}.zip"

    monkeypatch.setattr(bootstrap, "_download_pob2_archive", download)
    return refs


def _assert_revision(commit: str | None, matches: bool | None) -> None:
    paths = get_pob2_paths()
    manifest = json.loads((paths.root_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["pob2_commit"] == commit
    assert bootstrap.read_pob2_manifest_commit(paths) == commit
    assert _read_pob2_manifest_commit_fast(paths.root_dir) == commit
    assert bootstrap.is_pob2_commit_current(paths) is matches
    doctor = run_doctor(home=paths.root_dir.parent)
    assert doctor["pob2_runtime_ready"] is True
    assert doctor["pob2_commit"] == commit
    assert doctor["pob2_commit_matches_pinned"] is matches
    issues = {issue["code"] for issue in doctor["issues"]}
    assert ("pob2_outdated" in issues) == (matches is False)


@pytest.mark.parametrize(
    "commit", [OLD_COMMIT, None, POB2_PINNED_COMMIT], ids=["stale", "unknown", "current"]
)
def test_windows_drift_reuses_only_matching_desktop(
    desktop: Path, downloads: list[str], commit: str | None
) -> None:
    paths = get_pob2_paths()
    _windows_tree(paths.repo_dir)
    (paths.root_dir / "manifest.json").write_text(
        json.dumps({"pob2_commit": OLD_COMMIT}), encoding="utf-8"
    )
    if commit:
        (desktop / ".pob2_commit").write_text(commit, encoding="utf-8")
    _assert_revision(OLD_COMMIT, False)

    bootstrap.bootstrap_pob2_runtime()
    expected_downloads = [] if commit == POB2_PINNED_COMMIT else [POB2_PINNED_COMMIT]
    assert downloads == expected_downloads
    _assert_revision(POB2_PINNED_COMMIT, True)
    sentinel = paths.repo_dir / "keep"
    sentinel.touch()
    bootstrap.bootstrap_pob2_runtime()
    assert sentinel.exists()
    assert downloads == expected_downloads
    _assert_revision(POB2_PINNED_COMMIT, True)


@pytest.mark.parametrize("slim", [False, True])
@pytest.mark.parametrize("commit", [None, POB2_PINNED_COMMIT, OLD_COMMIT])
def test_windows_fresh_copy_records_desktop_revision(
    desktop: Path, downloads: list[str], commit: str | None, slim: bool
) -> None:
    if commit:
        (desktop / ".git").mkdir()
        (desktop / ".git" / "HEAD").write_text(commit, encoding="utf-8")
    paths = bootstrap.bootstrap_pob2_runtime(slim=slim)
    assert downloads == []
    _assert_revision(commit, None if commit is None else commit == POB2_PINNED_COMMIT)
    if commit is None:
        assert not (paths.repo_dir / ".pob2_commit").exists()
    if commit == OLD_COMMIT:
        bootstrap.bootstrap_pob2_runtime()
        assert downloads == [POB2_PINNED_COMMIT]
        _assert_revision(POB2_PINNED_COMMIT, True)


@pytest.mark.parametrize("ready", [False, True])
def test_windows_override_rejects_unknown_revision(
    desktop: Path, downloads: list[str], monkeypatch: pytest.MonkeyPatch, ready: bool
) -> None:
    if ready:
        bootstrap.bootstrap_pob2_runtime()
    monkeypatch.setenv("POE2BRAIN_POB2_REF", OLD_COMMIT)
    bootstrap.bootstrap_pob2_runtime()
    assert downloads == [OLD_COMMIT]
    _assert_revision(OLD_COMMIT, True)


def test_windows_override_reuses_matching_engine(
    desktop: Path, downloads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("POE2BRAIN_POB2_REF", OLD_COMMIT[:10].upper())
    (desktop / "poe2brain_engine_manifest.json").write_text(
        json.dumps({"pob2_commit": OLD_COMMIT}), encoding="utf-8"
    )
    bootstrap.bootstrap_pob2_runtime()
    assert downloads == []
    _assert_revision(OLD_COMMIT, True)


def test_windows_current_outer_manifest_cannot_hide_an_old_engine(
    desktop: Path, downloads: list[str]
) -> None:
    paths = get_pob2_paths()
    _windows_tree(paths.repo_dir)
    (paths.root_dir / "manifest.json").write_text(
        json.dumps({"pob2_commit": POB2_PINNED_COMMIT}), encoding="utf-8"
    )
    (paths.repo_dir / "poe2brain_engine_manifest.json").write_text(
        json.dumps({"pob2_commit": OLD_COMMIT}), encoding="utf-8"
    )
    assert bootstrap.is_pob2_commit_current(paths) is False
    assert _read_pob2_manifest_commit_fast(paths.root_dir) == OLD_COMMIT
    bootstrap.bootstrap_pob2_runtime()
    assert downloads == [POB2_PINNED_COMMIT]
    _assert_revision(POB2_PINNED_COMMIT, True)


def test_windows_interrupted_source_fallback_repairs_manifest_without_redownload(
    desktop: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = get_pob2_paths()
    _windows_tree(paths.repo_dir)
    manifest = paths.root_dir / "manifest.json"
    manifest.write_text(json.dumps({"pob2_commit": OLD_COMMIT}), encoding="utf-8")
    requests = []

    def download(url: str, dest: Path, **kwargs: object) -> str:
        requests.append(dest.name)
        with zipfile.ZipFile(dest, "w") as zf:
            for file in desktop.rglob("*"):
                zf.write(file, Path("pob") / file.relative_to(desktop))
            if dest.name == "pob2-engine.zip":
                zf.writestr(
                    "pob/poe2brain_engine_manifest.json", json.dumps({"pob2_commit": OLD_COMMIT})
                )
            else:
                assert url.endswith(f"/{POB2_PINNED_COMMIT}.zip")
        return url

    monkeypatch.setattr(bootstrap, "_download_with_mirror_fallback", download)
    attempts = iter([False, True])
    monkeypatch.setattr(bootstrap, "_smoke_test_windows_runtime", lambda paths: next(attempts))
    with pytest.raises(RuntimeError, match="smoke test failed"):
        bootstrap.bootstrap_pob2_runtime()
    assert json.loads(manifest.read_text())["pob2_commit"] == OLD_COMMIT
    assert bootstrap.read_pob2_manifest_commit(paths) == POB2_PINNED_COMMIT
    assert _read_pob2_manifest_commit_fast(paths.root_dir) == POB2_PINNED_COMMIT
    assert not bootstrap.is_pob2_slim(paths)
    bootstrap.bootstrap_pob2_runtime()
    assert requests == ["pob2-engine.zip", "pob2.zip"]
    _assert_revision(POB2_PINNED_COMMIT, True)
