from __future__ import annotations

import base64
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest

from app.study.github_sync import (
    GitHubConflictError,
    GitHubNotFound,
    GitHubSyncError,
    GitHubSyncService,
)
from app.study.logger import StudyLogger
from app.study.mcp_sync import (
    KOMA_CALLBACK_URI,
    MCP_VIRTUAL_REPO,
    McpSyncClient,
    McpTokenStore,
    build_authorize_url,
    exchange_code,
    generate_pkce,
    issuer_of,
    make_sync_client,
    mcp_sync_config,
    register_client,
)
from app.schemas import UpsertBookmarkRequest

MCP_URL = "https://i.example.test/mcp"
ISSUER = "https://i.example.test"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
        "structuredContent": payload,
        "isError": is_error,
    }


class FakeMcpHub:
    """In-memory stand-in for the i MCP koma_sync_* tools + OAuth token endpoint."""

    def __init__(self) -> None:
        self.devices: dict[str, str] = {}
        self.puts = 0
        self.refresh_calls = 0
        self.access_token = "mcp-token"
        self.fail_first_call = False
        self._failed_once = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.path == "/token":
            self.refresh_calls += 1
            self.access_token = "mcp-token-refreshed"
            return httpx.Response(
                200,
                json={
                    "access_token": self.access_token,
                    "refresh_token": "irt-new",
                    "expires_in": 3600,
                    "scope": "i.read i.write",
                },
            )
        if url.path == "/register":
            return httpx.Response(201, json={"client_id": "client_test"})
        if url.path != "/mcp":
            return httpx.Response(404, json={"error": "not_found"})
        message = json.loads(request.content)
        method = message.get("method")
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"Mcp-Session-Id": "sess-1"},
                json={
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {"protocolVersion": "2025-06-18", "capabilities": {}},
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/call":
            if self.fail_first_call and not self._failed_once:
                self._failed_once = True
                return httpx.Response(401, json={"error": "invalid_token"})
            auth = request.headers.get("authorization", "")
            if auth != f"Bearer {self.access_token}":
                return httpx.Response(401, json={"error": "invalid_token"})
            name = message["params"]["name"]
            args = message["params"].get("arguments", {})
            payload, is_error = self._call(name, args)
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": _tool_result(payload, is_error=is_error),
                },
            )
        return httpx.Response(400, json={"error": "bad_method"})

    def _call(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        if name == "koma_sync_status":
            return (
                {
                    "private": True,
                    "default_branch": "main",
                    "full_name": MCP_VIRTUAL_REPO,
                    "login": "here-i-am-mcp",
                    "permissions": {"push": True},
                },
                False,
            )
        if name == "koma_sync_list":
            entries = [
                {"type": "file", "name": n, "size": len(t.encode("utf-8"))}
                for n, t in sorted(self.devices.items())
            ]
            return {"path": "devices", "ref": "main", "entries": entries}, False
        if name == "koma_sync_read":
            text = self.devices.get(args["name"])
            if text is None:
                return {"error": {"code": "koma_sync_not_found", "retryable": False}}, True
            return {"name": args["name"], "content": text, "sha": _sha256(text)}, False
        if name == "koma_sync_write":
            name_ = args["name"]
            content = args["content"]
            sha = args.get("sha")
            current = self.devices.get(name_)
            if sha and (current is None or _sha256(current) != sha):
                return {"error": {"code": "koma_sync_conflict", "retryable": False}}, True
            self.devices[name_] = content
            self.puts += 1
            return {"name": name_, "sha": _sha256(content), "bytes": len(content), "merged": True}, False
        return {"error": {"code": "unknown_tool", "retryable": False}}, True


def _paired_store(tmp_path: Path, hub: FakeMcpHub) -> McpTokenStore:
    store = McpTokenStore(tmp_path / "mcp_sync_token.json")
    store.save(
        {
            "access_token": hub.access_token,
            "refresh_token": "irt-old",
            "client_id": "client_test",
            "expires_at": time.time() + 3600,
            "mcp_url": MCP_URL,
        }
    )
    return store


def _client(hub: FakeMcpHub, store: McpTokenStore) -> McpSyncClient:
    return McpSyncClient(
        MCP_URL, token_store=store, transport=httpx.MockTransport(hub.handler)
    )


def test_six_method_transport_mapping(tmp_path: Path) -> None:
    hub = FakeMcpHub()
    store = _paired_store(tmp_path, hub)
    client = _client(hub, store)
    try:
        assert client.get_authenticated_user() == "here-i-am-mcp"
        repo = client.get_repo()
        assert repo["private"] is True and repo["permissions"]["push"] is True
        assert client.list_dir("devices", "main") == []
        assert client.get_file_text("devices/koma-aabbccdd.json", "main") is None

        snap = json.dumps({"schema": 1, "device_id": "koma-aabbccdd", "bookmarks": []})
        client.put_file("devices/koma-aabbccdd.json", snap, "msg", sha=None, branch="main")
        assert hub.puts == 1
        got = client.get_file_text("devices/koma-aabbccdd.json", "main")
        assert got is not None and got[0] == snap and got[1] == _sha256(snap)
        entries = client.list_dir("devices", "main")
        assert [e["name"] for e in entries] == ["koma-aabbccdd.json"]

        # Stale sha raises the same conflict type GitHubSyncService already retries on.
        with pytest.raises(GitHubConflictError):
            client.put_file(
                "devices/koma-aabbccdd.json", snap, "msg", sha="stale", branch="main"
            )
    finally:
        client.close()


def test_not_found_maps_to_github_not_found(tmp_path: Path) -> None:
    hub = FakeMcpHub()
    client = _client(hub, _paired_store(tmp_path, hub))
    try:
        # get_file_text swallows not-found into None (GitHub contract).
        assert client.get_file_text("devices/koma-ffff0000.json", "main") is None
        # Raw read surfaces GitHubNotFound.
        with pytest.raises(GitHubNotFound):
            client._call_tool("koma_sync_read", {"name": "koma-ffff0000.json"})
    finally:
        client.close()


def test_access_token_refresh_on_401(tmp_path: Path) -> None:
    hub = FakeMcpHub()
    hub.fail_first_call = True
    store = _paired_store(tmp_path, hub)
    client = _client(hub, store)
    try:
        # First tools/call gets 401 -> refresh -> retry succeeds with the new token.
        assert client.get_authenticated_user() == "here-i-am-mcp"
        assert hub.refresh_calls == 1
        assert store.load()["access_token"] == "mcp-token-refreshed"
        assert store.load()["refresh_token"] == "irt-new"
    finally:
        client.close()


def test_service_reuses_sync_logic_over_mcp_two_devices(tmp_path: Path) -> None:
    """The strongest proof: GitHubSyncService runs unchanged with McpSyncClient transport."""
    hub = FakeMcpHub()
    store = _paired_store(tmp_path, hub)

    def factory(token: str, repo: str) -> McpSyncClient:
        return McpSyncClient(
            MCP_URL, token_store=store, transport=httpx.MockTransport(hub.handler)
        )

    def make(logger: StudyLogger, state: Path, name: str) -> GitHubSyncService:
        cfg = {"enabled": True, "repo": MCP_VIRTUAL_REPO, "token": "mcp-token", "device_name": name}
        return GitHubSyncService(
            logger=logger,
            state_path=state,
            interval_sec=3600,
            debounce_sec=0.01,
            client_factory=factory,
            config_getter=lambda: dict(cfg),
        )

    logger_a = StudyLogger(db_path=tmp_path / "a.sqlite")
    logger_b = StudyLogger(db_path=tmp_path / "b.sqlite")
    svc_a = make(logger_a, tmp_path / "a.state.json", "PC-A")
    svc_b = make(logger_b, tmp_path / "b.state.json", "Laptop-B")

    logger_a.upsert_bookmark(
        UpsertBookmarkRequest(language="ja", surface="進路", meaning="出路", usage_note="原型卡")
    )
    res_a = svc_a.sync_now()
    assert res_a["ok"] is True and res_a["pushed"] is True
    assert len(hub.devices) == 1

    # No change -> fingerprint suppresses a second push.
    puts = hub.puts
    assert svc_a.sync_now()["pushed"] is False
    assert hub.puts == puts

    # Device B pulls A's bookmark through the MCP hub.
    res_b = svc_b.sync_now()
    assert res_b["ok"] is True and res_b["bookmarks_added"] == 1
    assert logger_b.list_bookmarks()[0].usage_note == "原型卡"
    assert len(hub.devices) == 2

    # B deletes; A receives the tombstone on next sync.
    logger_b.toggle_bookmark(language="ja", surface="進路", bookmarked=False)
    assert svc_b.sync_now()["pushed"] is True
    res_a2 = svc_a.sync_now()
    assert res_a2["bookmarks_deleted"] == 1
    assert logger_a.list_bookmarks() == []


def test_channel_config_and_factory_selection(tmp_path: Path, monkeypatch) -> None:
    from app.config import settings

    store = McpTokenStore(tmp_path / "mcp_sync_token.json")
    store.save({"access_token": "tok", "refresh_token": "r", "client_id": "c"})
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "sync_channel", "mcp")
    monkeypatch.setattr(settings, "mcp_sync_enabled", True)
    monkeypatch.setattr(settings, "mcp_sync_url", MCP_URL)
    monkeypatch.setattr(settings, "mcp_sync_device_name", "PC-MCP")

    cfg = mcp_sync_config()
    assert cfg["repo"] == MCP_VIRTUAL_REPO and cfg["token"] == "tok"
    assert cfg["enabled"] is True and cfg["device_name"] == "PC-MCP"
    client = make_sync_client("tok", MCP_VIRTUAL_REPO)
    assert isinstance(client, McpSyncClient)
    client.close()

    monkeypatch.setattr(settings, "sync_channel", "github")
    gh = make_sync_client("gh-token", "me/repo")
    assert type(gh).__name__ == "GitHubRepoClient"
    gh.close()


def test_pkce_and_authorize_url() -> None:
    verifier, challenge = generate_pkce()
    assert 43 <= len(verifier) <= 128
    expected = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    assert challenge == expected
    url = build_authorize_url(ISSUER, "client_test", challenge, "st-1", MCP_URL)
    assert url.startswith(f"{ISSUER}/authorize?")
    assert "code_challenge_method=S256" in url
    assert "redirect_uri=" in url and KOMA_CALLBACK_URI.split(":")[0] in url
    assert issuer_of(MCP_URL) == ISSUER


def test_register_and_exchange_code(tmp_path: Path) -> None:
    hub = FakeMcpHub()
    http = httpx.Client(transport=httpx.MockTransport(hub.handler))
    try:
        client_id = register_client(http, ISSUER)
        assert client_id == "client_test"
        verifier, _ = generate_pkce()
        # The fake /token returns refresh-shaped creds; exchange_code accepts access_token.
        creds = exchange_code(
            http, ISSUER, client_id=client_id, code="code-1",
            verifier=verifier, mcp_url=MCP_URL,
        )
        assert creds["access_token"] and creds["client_id"] == client_id
        assert creds["mcp_url"] == MCP_URL
        store = McpTokenStore(tmp_path / "t.json")
        store.save(creds)
        assert store.is_paired and store.masked()
    finally:
        http.close()


def test_unpaired_config_blocks_sync(tmp_path: Path, monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "sync_channel", "mcp")
    monkeypatch.setattr(settings, "mcp_sync_enabled", True)
    cfg = mcp_sync_config()
    assert cfg["token"] == ""  # not paired -> service gate reports missing config
    assert cfg["repo"] == MCP_VIRTUAL_REPO