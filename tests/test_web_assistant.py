# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Exercise the studio dispatcher, real MCP registry and mocked provider transports."""

import json
import logging
import os
import secrets
from pathlib import Path

import httpx
import pytest

from poe2brain import web_assistant
from poe2brain.config import get_pob2_dir
from poe2brain.http import create_sync_client
from poe2brain.mcp import common
from poe2brain.pob import BuildService, Pob2Bridge
from poe2brain.setup.mcp_clients import CORE_MCP_TOOL_NAMES
from poe2brain.web_app import AuditWebEngine, create_audit_http_server

HEADERS = {"Content-Type": "application/json"}
ROUTE = "/api/assistant"


@pytest.fixture
def engine(monkeypatch, tmp_path):
    for provider in ("OPENAI", "ANTHROPIC"):
        for field in ("API_KEY", "BASE_URL", "MODEL", "FAST_MODEL"):
            monkeypatch.delenv(f"{provider}_{field}", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("POE2BRAIN_POB2_DIR", str(get_pob2_dir()))
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_MCP_PROFILE", "full")
    monkeypatch.setenv("POE2BRAIN_LANG", "en")

    def offline(*args, **kwargs):
        pytest.fail("Unexpected HTTP request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline)
    return AuditWebEngine()


def post(engine, **payload):
    return engine.handle_request("POST", ROUTE, HEADERS, json.dumps(payload).encode())


def mock_provider(monkeypatch, *responses):
    requests = []
    replies = iter(responses)

    def handler(request):
        requests.append(request)
        return next(replies)

    monkeypatch.setattr(
        web_assistant,
        "create_sync_client",
        lambda **kw: create_sync_client(transport=httpx.MockTransport(handler), **kw),
    )
    return requests


def completion(**message):
    return httpx.Response(200, json={"choices": [{"message": message}]})


def call(tool_name, **args):
    return {
        "id": tool_name,
        "type": "function",
        "function": {"name": tool_name, "arguments": json.dumps(args)},
    }


def test_disabled_config_permissions_and_local_boundary(engine, tmp_path, monkeypatch):
    page = engine.handle_request("GET", "/", {}).text()
    assert all(x in page for x in ("wb-chat", "wb-search", "wb-ask", "构筑助手"))
    with pytest.raises(ValueError, match="localhost"):
        create_audit_http_server("0.0.0.0", 0)
    disabled = engine.handle_request("GET", ROUTE, {}).json()
    assert not disabled["enabled"] and "OPENAI_API_KEY" in disabled["message"]
    assert post(engine, question="Ice Shot?", tools=[]).status == 503
    config = tmp_path / "poe2brain" / "assistant.json"
    config.parent.mkdir()
    key = secrets.token_hex()
    config.write_text(json.dumps({"OPENAI_API_KEY": key, "OPENAI_FAST_MODEL": "local-fast"}))
    config.chmod(0o644)
    denied = engine.handle_request("GET", ROUTE, {})
    assert denied.status == 503 and key not in denied.text()
    if os.name == "nt":
        # Windows chmod only toggles read-only. Keep the file rejected and use env settings.
        monkeypatch.setenv("OPENAI_API_KEY", key)
        monkeypatch.setenv("OPENAI_FAST_MODEL", "local-fast")
    else:
        config.chmod(0o600)
    info = engine.handle_request("GET", ROUTE, {})
    assert "local-fast" in info.json()["models"]
    assert info.json()["enabled"] and key not in info.text()
    requests = mock_provider(monkeypatch, completion(content="Done"))
    assert post(engine, question="Ice Shot?", tools=[]).json()["model"] == "local-fast"
    assert "tools" not in json.loads(requests[0].content)
    assert engine.handle_request("POST", ROUTE, {}, b"{}").status == 415
    invalid = post(engine, question="test", tools=[], api_key=key)
    assert invalid.status == 422 and key not in invalid.text()


@pytest.mark.parametrize(
    "question,tier",
    [
        ("What does Ice Shot do?", "fast"),
        ("Price of a Divine Orb?", "fast"),
        ("Make a stash regex for boots", "fast"),
        ("Make a regex for my build", "fast"),
        ("火球术是什么？", "fast"),
        ("Analyze my build and plan upgrades", "strong"),
        ("Compare these two prices for my budget", "strong"),
        ("How do I build around Ice Shot?", "strong"),
        ("如何优化我的构筑？", "strong"),
    ],
)
def test_routing(question, tier):
    assert web_assistant.classify_query(question) == tier


def test_openai_real_gem_trace_history_and_redaction(engine, monkeypatch, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)
    key = secrets.token_hex()
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://provider.invalid/v1/")
    monkeypatch.setenv("OPENAI_FAST_MODEL", "lookup")
    requests = mock_provider(
        monkeypatch,
        completion(
            tool_calls=[
                call("poe2_inspect_gem", name_arg="wrong"),
                call("poe2_inspect_gem", name="Ice Shot"),
                call("poe2_search_knowledge", query=key),
                call("poe2_currency_price", query="unselected"),
            ]
        ),
        completion(content="poe2_inspect_gem returned Ice Shot. " + key),
    )
    history = [{"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}]
    result = post(
        engine,
        question="Ice Shot? " + key,
        history=history,
        tools=["poe2_inspect_gem", "poe2_search_knowledge"],
    )
    assert result.status == 200
    assert key not in result.text() and key not in caplog.text
    assert all(key.encode() not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    first, second = requests
    assert str(first.url) == "https://provider.invalid/v1/chat/completions"
    assert first.headers["authorization"] == "Bearer " + key
    assert all(key.encode() not in r.content for r in requests)
    body = json.loads(first.content)
    assert body["messages"][1:3] == history
    assert body["model"] == "lookup"
    assert "Never guess numbers" in body["messages"][0]["content"]
    assert [t["function"]["name"] for t in body["tools"]] == [
        "poe2_inspect_gem",
        "poe2_search_knowledge",
    ]
    messages = json.loads(second.content)["messages"]
    assert messages[-3]["tool_call_id"] == "poe2_inspect_gem"
    gem = json.loads(messages[-3]["content"])
    assert gem["name"] == "Ice Shot" and gem["gem_kind"] == "active"
    data = result.json()
    assert data["model"] == "lookup" and "[redacted]" in data["answer"]
    rejected, inspected, searched, disabled = data["calls"]
    assert "unavailable" in rejected["result"] and "unavailable" in disabled["result"]
    assert inspected["arguments"] == {"name": "Ice Shot"}
    assert inspected["latency_ms"] >= 0 and inspected["result"].endswith("…")
    assert searched["arguments"]["query"] == "[redacted]"


def test_anthropic_profile_and_tool_use(engine, monkeypatch):
    key = secrets.token_hex()
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    monkeypatch.setenv("ANTHROPIC_MODEL", "planner")
    monkeypatch.setenv("POE2BRAIN_MCP_PROFILE", "core")
    info = engine.handle_request("GET", ROUTE, {}).json()
    names = {t["name"] for t in info["tools"]}
    assert info["profile"] == "core" and names <= CORE_MCP_TOOL_NAMES
    assert {"poe2_pob_load", "poe2_module"}.isdisjoint(names)
    requests = mock_provider(
        monkeypatch,
        httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "tool_use",
                        "id": "one",
                        "name": "poe2_search_knowledge",
                        "input": {"query": "Ice Shot"},
                    },
                    {
                        "type": "tool_use",
                        "id": "two",
                        "name": "poe2_inspect_gem",
                        "input": {"name": "Ice Shot"},
                    },
                ]
            },
        ),
        httpx.Response(
            200, json={"content": [{"type": "text", "text": "冰霜射击"}], "model": "planner-v2"}
        ),
    )
    result = post(
        engine,
        question="分析构筑",
        lang="zh",
        tools=["poe2_search_knowledge", "poe2_inspect_gem", "poe2_init"],
    )
    assert result.status == 200 and key not in result.text()
    first, second = requests
    assert str(first.url) == "https://api.anthropic.com/v1/messages"
    assert first.headers["x-api-key"] == key
    body = json.loads(first.content)
    assert body["model"] == "planner" and "zh-CN" in body["system"]
    assert "Call poe2_notes" not in body["system"]
    assert [t["name"] for t in body["tools"]] == ["poe2_search_knowledge"]
    assert "query" in body["tools"][0]["input_schema"]["properties"]
    outputs = json.loads(second.content)["messages"][-1]["content"]
    assert outputs[0]["tool_use_id"] == "one" and "Ice Shot" in outputs[0]["content"]
    assert "unavailable" in outputs[1]["content"]
    assert result.json()["model"] == "planner-v2"


@pytest.mark.parametrize("status", [307, 401, 402, 429, 500])
def test_provider_errors_never_echo_key(engine, monkeypatch, caplog, status):
    key = secrets.token_hex()
    monkeypatch.setenv("OPENAI_API_KEY", key)
    requests = mock_provider(
        monkeypatch,
        httpx.Response(status, headers={"location": "https://redirect.invalid"}, text=key),
    )
    result = post(engine, question="Ice Shot?", tools=[])
    assert result.json()["provider_issue"] == {401: "auth", 402: "quota", 429: "quota"}.get(
        status, "provider"
    )
    assert result.status == 502 and len(requests) == 1
    assert key not in result.text() and key not in caplog.text


def test_provider_failure_preserves_completed_trace(engine, monkeypatch):
    key = secrets.token_hex()
    monkeypatch.setenv("OPENAI_API_KEY", key)
    mock_provider(
        monkeypatch,
        completion(tool_calls=[call("poe2_inspect_gem", name="Ice Shot")]),
        httpx.Response(500, text=key),
    )
    result = post(engine, question="Ice Shot?", tools=["poe2_inspect_gem"])
    assert result.status == 502 and key not in result.text()
    assert "Ice Shot" in result.json()["calls"][0]["result"]


def test_tools_follow_edited_workbench_without_snapshot(engine, monkeypatch, tmp_path: Path):
    monkeypatch.setenv("OPENAI_API_KEY", secrets.token_hex())
    requests = mock_provider(
        monkeypatch,
        completion(tool_calls=[call("poe2_pob_stats"), call("poe2_pob_audit", source="main")]),
        completion(content="poe2_pob_stats"),
    )
    with BuildService(
        bridge=Pob2Bridge(use_daemon=False, auto_bootstrap=False), owns_bridge=True
    ) as svc:
        engine = AuditWebEngine(service=svc)
        edit = {"op": "set", "gem": "Ice Shot", "level": 19, "quality": 0}
        edited = engine.handle_request(
            "POST",
            "/api/workbench/edit",
            HEADERS,
            json.dumps({"pob_code": "example:amazon", "edit": edit}).encode(),
        ).json()
        original = svc.list_slots()
        caller = svc.get_stats(original["activeSlot"])
        result = post(
            engine,
            question="Analyze my build",
            tools=["poe2_pob_stats", "poe2_pob_audit"],
            slot="candidate",
            main_skill=edited["main_skill"],
            summary=edited["summary"],
            pob_code=edited["pob_code"],
        )
        assert result.status == 200
        after = svc.list_slots()
        assert after["activeSlot"] == original["activeSlot"]
        assert [s["slot"] for s in after["slots"]] == [s["slot"] for s in original["slots"]]
        assert svc.get_stats(after["activeSlot"]) == caller
        assert common.workbench_slot.get() is None
    assert not list(tmp_path.rglob("*.xml"))
    assert all(edited["pob_code"].encode() not in r.content for r in requests)
    body = json.loads(requests[0].content)
    assert "candidate" in body["messages"][-1]["content"]
    assert "source" not in body["tools"][1]["function"]["parameters"]["properties"]
    messages = json.loads(requests[1].content)["messages"]
    assert "unavailable" in messages[-1]["content"]
    stats = json.loads(messages[-2]["content"])
    assert stats["player_skill_dps"] == pytest.approx(edited["summary"]["main_skill_dps"])
    assert stats["player_skill_dps"] != edited["before"]["main_skill_dps"]


def test_chat_connection_failure_is_separate_from_health(engine, monkeypatch):
    key = secrets.token_hex()
    monkeypatch.setenv("OPENAI_API_KEY", key)

    def offline(request):
        raise httpx.ConnectError(key, request=request)

    monkeypatch.setattr(
        web_assistant,
        "create_sync_client",
        lambda **kw: create_sync_client(transport=httpx.MockTransport(offline), **kw),
    )
    result = post(engine, question="Ice Shot?", tools=[])
    assert result.json()["provider_issue"] == "connection" and key not in result.text()
    assert engine.handle_request("GET", "/api/health", {}).json()["ok"]
