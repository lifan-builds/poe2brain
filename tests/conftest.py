# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import base64
import gzip
import json
import os
import shutil
import tempfile
import zlib
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import MappingProxyType

import pytest

# Keep the suite hermetic: tests must not fire real impersonated network calls.
# Individual impersonation tests opt back in via monkeypatch.setenv(..., "1").
os.environ.setdefault("POE2BRAIN_BROWSER_IMPERSONATION", "0")
# Keep real HTTP offline in the parent and spawned CLI / stdio processes. MockTransport
# and local fixture servers still work. Port 1 on loopback refuses connections immediately.
if not any(os.getenv(key) == "1" for key in ("POE2BRAIN_RUN_LIVE_TESTS", "POE2_LIVE_TESTS")):
    for scheme in ("http", "https", "all"):
        proxy = f"{scheme}_proxy"
        os.environ[proxy] = os.environ[proxy.upper()] = "http://127.0.0.1:1"
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "localhost,127.0.0.1,::1"
# Deterministic crafting prices: pin a frozen market snapshot instead of live/cached quotes.
os.environ.setdefault(
    "POE2BRAIN_PRICE_SNAPSHOT", str(Path(__file__).parent / "fixtures" / "price_snapshot.json")
)

import poe2brain.filters as filters_pkg
import poe2brain.filters.preview as filter_preview_mod
import poe2brain.mcp.filter_tools as filter_tools_mod
from poe2brain.config import (
    CN_FILTER_DIR_HELP,
    GameRealm,
    get_game_realm,
    get_pob2_dir,
    get_pob2_paths,
)
from poe2brain.mcp import common
from poe2brain.pob import BuildService, Pob2Bridge, Pob2SocketDaemon
from poe2brain.pob.bridge import _close_live_bridges, close_default_pob2_bridge
from poe2brain.pob.daemon import _close_live_daemons
from poe2brain.pob.service import _close_default_build_service

# Isolate mutable per-worker cache state under pytest-xdist while sharing the
# bootstrapped PoB2 runtime (read-only during tests).
_XDIST_CACHE_DIR: Path | None = None
if os.environ.get("PYTEST_XDIST_WORKER") and not os.environ.get("POE2BRAIN_CACHE_DIR"):
    if not os.environ.get("POE2BRAIN_POB2_DIR"):
        os.environ["POE2BRAIN_POB2_DIR"] = str(get_pob2_dir())
    _XDIST_CACHE_DIR = Path(
        tempfile.mkdtemp(prefix=f"poe2brain-{os.environ['PYTEST_XDIST_WORKER']}-")
    )
    os.environ["POE2BRAIN_CACHE_DIR"] = str(_XDIST_CACHE_DIR)

_REAL_DETECT_POE2_FILTER_DIR = filter_preview_mod.detect_poe2_filter_dir
_REAL_RESOLVE_FILTER_INSTALL_DIR = filter_preview_mod.resolve_filter_install_dir
_REAL_POE2_FILTER_DIR = _REAL_DETECT_POE2_FILTER_DIR().expanduser().resolve()


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "live: marks tests requiring live external network access",
    )
    config.addinivalue_line(
        "markers",
        "discovery_held_out: hindsight regression pins excluded from the blind discovery "
        "benchmark (benchmarks/discovery flags the matching ground-truth tuple as contaminated)",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if os.environ.get("POE2BRAIN_RUN_LIVE_TESTS") == "1":
        return
    skip_live = pytest.mark.skip(reason="Set POE2BRAIN_RUN_LIVE_TESTS=1 for external requests")
    for item in items:
        if item.get_closest_marker("live"):
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def _guard_real_poe2_filter_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """Redirect and guard PoE2 filter dirs into a temp dir so tests never touch user filters."""
    guarded_dir = (tmp_path / "_poe2_filter_dir_guard").resolve()

    def _guarded_detect(
        *,
        platform_override: str | None = None,
        home_dir: Path | None = None,
    ) -> Path:
        if home_dir is not None:
            return _REAL_DETECT_POE2_FILTER_DIR(
                platform_override=platform_override,
                home_dir=home_dir,
            )
        return guarded_dir

    def _guarded_resolve(target_dir: str | Path | None) -> Path:
        if target_dir is None and get_game_realm() == GameRealm.CN:
            raise ValueError(CN_FILTER_DIR_HELP)
        effective_target = guarded_dir if target_dir is None else target_dir
        dest_dir = _REAL_RESOLVE_FILTER_INSTALL_DIR(effective_target)
        if dest_dir == _REAL_POE2_FILTER_DIR or _REAL_POE2_FILTER_DIR in dest_dir.parents:
            raise RuntimeError(
                f"Blocked test write to real PoE2 filter directory ({dest_dir}); "
                "use a temporary directory in tests."
            )
        return dest_dir

    monkeypatch.setattr(filter_preview_mod, "detect_poe2_filter_dir", _guarded_detect)
    monkeypatch.setattr(filters_pkg, "detect_poe2_filter_dir", _guarded_detect)
    monkeypatch.setattr(filter_tools_mod, "detect_poe2_filter_dir", _guarded_detect)
    monkeypatch.setattr(filter_preview_mod, "resolve_filter_install_dir", _guarded_resolve)
    monkeypatch.setattr(filter_tools_mod, "resolve_filter_install_dir", _guarded_resolve)
    yield guarded_dir


@pytest.fixture(autouse=True)
def _isolate_telemetry_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect local telemetry logs into tmp_path so pytest never pollutes ~/.poe2brain/logs."""
    log_dir = tmp_path / "_poe2_telemetry_logs"
    monkeypatch.setenv("POE2BRAIN_LOG_DIR", str(log_dir))
    return log_dir


@pytest.fixture(scope="session")
def sample_build_codes() -> Mapping[str, str]:
    path = Path(__file__).parent / "fixtures" / "sample_builds.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        rows = json.load(fh)["builds"]
    return MappingProxyType({row["fixture_id"]: row["pob_code"] for row in rows})


@pytest.fixture(scope="session")
def unclaimed_campaign_code() -> str:
    """PoB2 enables missing fixed inputs by default. Ninja exports explicitly disable them."""
    from poe2brain.i18n.catalog import get_locale_catalog

    inputs = "".join(
        f'<Input name="{q["var"]}" boolean="false"/>'
        for q in get_locale_catalog().quests
        if q["kind"] == "permanent_stat"
    )
    xml = f"""<PathOfBuilding2>
        <Build level="90" characterLevelAutoMode="false" targetVersion="0_1" mainSocketGroup="1"/>
        <Skills><SkillSet id="1"><Skill enabled="true">
            <Gem nameSpec="Spark" level="1" quality="0" enabled="true"/>
        </Skill></SkillSet></Skills>
        <Config activeConfigSet="1"><ConfigSet id="1">{inputs}</ConfigSet></Config>
    </PathOfBuilding2>"""
    return base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode()


@pytest.fixture
def private_pob_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[BuildService]:
    """Run against an already prepared local engine, independent of any shared daemon."""
    paths = get_pob2_paths()
    if not paths.is_ready or not (paths.src_dir / "Data" / "Gems.lua").is_file():
        pytest.skip("Prepared local PoB2 runtime not present")
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(paths.root_dir))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    with BuildService(
        bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False), owns_bridge=True
    ) as svc:
        yield svc


@pytest.fixture(scope="session")
def pob_daemon_socket() -> Iterator[Path]:
    """Share one warm local Unix-socket PoB2 LuaJIT daemon across cross-process tests."""
    with Pob2SocketDaemon(lazy=True) as daemon:
        yield daemon.socket_path


@pytest.fixture(scope="session")
def shared_pob_service(pob_daemon_socket: Path) -> Iterator[BuildService]:
    """Session-wide BuildService connected to the shared warm PoB2 daemon."""
    with BuildService(
        bridge=Pob2Bridge(socket_path=pob_daemon_socket), owns_bridge=True
    ) as svc:
        yield svc


@pytest.fixture(scope="session")
def build_service(shared_pob_service: BuildService) -> BuildService:
    return shared_pob_service


@pytest.fixture(scope="session", autouse=True)
def _reap_all_pob2_processes_at_session_end() -> Iterator[None]:
    """Ensure zero LuaJIT processes remain running when pytest finishes."""
    try:
        yield
    finally:
        common.close_services()
        _close_default_build_service()
        close_default_pob2_bridge()
        _close_live_daemons()
        _close_live_bridges()
        if _XDIST_CACHE_DIR is not None:
            shutil.rmtree(_XDIST_CACHE_DIR, ignore_errors=True)
