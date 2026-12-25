"""MCP sync channel for Koma.

Implements the same six-method transport interface as ``GitHubRepoClient`` but talks to
the always-on i MCP (``koma_sync_*`` tools) over MCP streamable HTTP + OAuth 2.1. Because
``GitHubSyncService`` already accepts ``client_factory`` / ``config_getter`` injection, the
sync loop, merge, fingerprint and device identity are reused unchanged — only the transport
swaps. GitHub remains available as a fallback channel (see ``settings.sync_channel``).

OAuth pairing mirrors the here_i_am_app loopback flow: dynamic client registration, PKCE
S256, a browser passphrase page, and a 127.0.0.1 callback that captures the authorization
code. Access tokens live one hour and are refreshed transparently with the rotating refresh
token; credentials persist in ``data_dir/mcp_sync_token.json`` (never in ``.env``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlencode, urlsplit

import httpx

from app.config import settings
from app.study.github_sync import (
    GitHubConflictError,
    GitHubNotFound,
    GitHubSyncError,
    mask_token,
)

KOMA_CALLBACK_URI = "http://127.0.0.1:47861/koma/sync/callback"
KOMA_CALLBACK_PORT = 47861
KOMA_CALLBACK_PATH = "/koma/sync/callback"
MCP_VIRTUAL_REPO = "here-i-am/koma-sync"
DEFAULT_MCP_URL = "https://i.ilynx.date/mcp"
MCP_PROTOCOL_VERSION = "2025-06-18"
_TOKEN_FILENAME = "mcp_sync_token.json"


def token_path_for(data_dir: Path) -> Path:
    return Path(data_dir) / _TOKEN_FILENAME


def issuer_of(mcp_url: str) -> str:
    parts = urlsplit(mcp_url.strip())
    if not parts.scheme or not parts.netloc:
        raise GitHubSyncError("MCP 地址格式不正确，应形如 https://i.ilynx.date/mcp")
    return f"{parts.scheme}://{parts.netloc}"


def normalize_resource(mcp_url: str) -> str:
    return mcp_url.strip().rstrip("/")


# ---------------------------------------------------------------------- token store


class McpTokenStore:
    """Loads / saves / refreshes the OAuth credentials for the MCP channel."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> dict[str, Any]:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def save(self, creds: dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(creds, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self.path)

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.unlink()
            except OSError:
                pass

    @property
    def is_paired(self) -> bool:
        return bool(self.load().get("access_token"))

    def masked(self) -> str:
        return mask_token(str(self.load().get("access_token") or ""))

    def refresh(self, http: httpx.Client, mcp_url: str) -> str:
        """Exchange the rotating refresh token for a fresh access token; persist it."""
        creds = self.load()
        refresh_token = str(creds.get("refresh_token") or "")
        client_id = str(creds.get("client_id") or "")
        if not refresh_token or not client_id:
            raise GitHubSyncError("MCP 尚未配对或凭证缺失，请在设置里重新配对")
        issuer = issuer_of(mcp_url)
        try:
            res = http.post(
                f"{issuer}/token",
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": client_id,
                },
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            raise GitHubSyncError(f"无法连接 MCP 刷新令牌（请检查网络）：{exc}") from exc
        if res.status_code >= 400:
            raise GitHubSyncError("MCP 令牌无效或已过期，请在设置里重新配对")
        body = res.json()
        access_token = str(body.get("access_token") or "")
        if not access_token:
            raise GitHubSyncError("MCP 刷新令牌失败：未返回 access_token")
        creds.update(
            {
                "access_token": access_token,
                "refresh_token": str(body.get("refresh_token") or refresh_token),
                "expires_at": time.time() + float(body.get("expires_in") or 3600),
                "scope": str(body.get("scope") or creds.get("scope") or ""),
                "mcp_url": normalize_resource(mcp_url),
            }
        )
        self.save(creds)
        return access_token


# ---------------------------------------------------------------------- MCP client


class McpSyncClient:
    """Six-method transport against the i MCP ``koma_sync_*`` tools.

    Drop-in replacement for ``GitHubRepoClient``: ``get_authenticated_user`` / ``get_repo``
    / ``list_dir`` / ``get_file_text`` / ``put_file`` / ``close``. Errors are raised as the
    same ``GitHubSyncError`` hierarchy so ``GitHubSyncService`` handles them unchanged.
    """

    def __init__(
        self,
        mcp_url: str,
        *,
        token_path: Optional[Path] = None,
        token_store: Optional[McpTokenStore] = None,
        transport: Optional[httpx.BaseTransport] = None,
        timeout: float = 30.0,
    ) -> None:
        self.mcp_url = normalize_resource(mcp_url or DEFAULT_MCP_URL)
        self.issuer = issuer_of(self.mcp_url)
        self._tokens = token_store or McpTokenStore(
            token_path or token_path_for(settings.data_dir)
        )
        self._http = httpx.Client(
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json, text/event-stream"},
        )
        self._session_id: Optional[str] = None
        self._rpc_id = 0

    def close(self) -> None:
        self._http.close()

    # -- low-level RPC -------------------------------------------------

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _headers(self) -> dict[str, str]:
        creds = self._tokens.load()
        headers = {
            "Authorization": f"Bearer {creds.get('access_token') or ''}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
            headers["MCP-Protocol-Version"] = MCP_PROTOCOL_VERSION
        return headers

    def _initialize(self) -> None:
        message = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "koma-sync", "version": "1.0"},
            },
        }
        res = self._http.post(self.mcp_url, json=message, headers=self._headers())
        if res.status_code == 401:
            self._tokens.refresh(self._http, self.mcp_url)
            res = self._http.post(self.mcp_url, json=message, headers=self._headers())
        if res.status_code >= 400:
            raise GitHubSyncError(f"MCP 初始化失败（{res.status_code}）")
        self._session_id = res.headers.get("mcp-session-id") or res.headers.get(
            "Mcp-Session-Id"
        )
        if not self._session_id:
            raise GitHubSyncError("MCP 未返回会话 ID，无法同步")
        # Acknowledge initialization (notification, no response body expected).
        self._http.post(
            self.mcp_url,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=self._headers(),
        )

    def _post_rpc(self, message: dict[str, Any]) -> dict[str, Any]:
        if not self._session_id:
            self._initialize()
        res = self._http.post(self.mcp_url, json=message, headers=self._headers())
        if res.status_code == 401:
            self._tokens.refresh(self._http, self.mcp_url)
            res = self._http.post(self.mcp_url, json=message, headers=self._headers())
        if res.status_code == 404:
            # Session expired server-side: re-initialize once and retry.
            self._session_id = None
            self._initialize()
            res = self._http.post(self.mcp_url, json=message, headers=self._headers())
        if res.status_code >= 400:
            raise GitHubSyncError(f"MCP 请求失败（{res.status_code}）")
        try:
            return res.json()
        except json.JSONDecodeError as exc:
            raise GitHubSyncError(f"MCP 返回了无法解析的响应：{exc}") from exc

    def _call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        message = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        response = self._post_rpc(message)
        if isinstance(response.get("error"), dict):
            raise GitHubSyncError(
                f"MCP 错误：{response['error'].get('message') or '未知错误'}"
            )
        result = response.get("result") or {}
        payload = result.get("structuredContent")
        if payload is None:
            content = result.get("content") or []
            text = content[0].get("text") if content and isinstance(content[0], dict) else ""
            try:
                payload = json.loads(text) if text else {}
            except json.JSONDecodeError:
                payload = {}
        if not isinstance(payload, dict):
            payload = {}
        if result.get("isError"):
            code = str((payload.get("error") or {}).get("code") or "")
            if code == "koma_sync_conflict":
                raise GitHubConflictError("MCP 写入冲突：快照已被其他设备更新")
            if code == "koma_sync_not_found":
                raise GitHubNotFound("MCP 上不存在该设备快照")
            if code == "koma_sync_too_large":
                raise GitHubSyncError("同步快照超过 1MB 限制，无法写入 MCP")
            detail = code or "未知错误"
            raise GitHubSyncError(f"MCP 同步失败（{detail}）")
        return payload

    # -- six-method transport interface --------------------------------

    def get_authenticated_user(self) -> str:
        return str(self._call_tool("koma_sync_status", {}).get("login") or "")

    def get_repo(self) -> dict[str, Any]:
        return self._call_tool("koma_sync_status", {})

    def list_dir(self, path: str, ref: str) -> list[dict[str, Any]]:
        try:
            payload = self._call_tool("koma_sync_list", {"path": path, "ref": ref})
        except GitHubNotFound:
            return []
        entries = payload.get("entries")
        return entries if isinstance(entries, list) else []

    def get_file_text(self, path: str, ref: str) -> Optional[tuple[str, str]]:
        name = path.rsplit("/", 1)[-1]
        try:
            payload = self._call_tool("koma_sync_read", {"name": name, "ref": ref})
        except GitHubNotFound:
            return None
        content = payload.get("content")
        sha = str(payload.get("sha") or "")
        if not isinstance(content, str):
            return None
        return content, sha

    def put_file(
        self,
        path: str,
        text: str,
        message: str,
        *,
        sha: Optional[str],
        branch: str,
    ) -> None:
        name = path.rsplit("/", 1)[-1]
        self._call_tool(
            "koma_sync_write",
            {"name": name, "content": text, "sha": sha, "message": message, "ref": branch},
        )


# ---------------------------------------------------------------------- channel wiring


def mcp_sync_config() -> dict[str, Any]:
    """Channel-resolved config consumed by GitHubSyncService (repo/token gate passes)."""
    store = McpTokenStore(token_path_for(settings.data_dir))
    creds = store.load()
    return {
        "enabled": bool(settings.mcp_sync_enabled),
        "repo": MCP_VIRTUAL_REPO,
        "token": str(creds.get("access_token") or ""),
        "device_name": settings.mcp_sync_device_name or settings.gh_sync_device_name,
    }


def make_sync_client(token: str, repo: str) -> Any:
    """Default client factory: pick the transport by the active sync channel."""
    channel = (getattr(settings, "sync_channel", "github") or "github").strip().lower()
    if channel == "mcp":
        return McpSyncClient(
            settings.mcp_sync_url or DEFAULT_MCP_URL,
            token_path=token_path_for(settings.data_dir),
        )
    from app.study.github_sync import GitHubRepoClient

    return GitHubRepoClient(token, repo)


# ---------------------------------------------------------------------- OAuth pairing


def generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)[:64]
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    return verifier, challenge


def register_client(http: httpx.Client, issuer: str) -> str:
    res = http.post(
        f"{issuer}/register",
        json={
            "client_name": "Koma",
            "redirect_uris": [KOMA_CALLBACK_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        headers={"Accept": "application/json"},
    )
    if res.status_code >= 400:
        raise GitHubSyncError(f"MCP 客户端注册失败（{res.status_code}）")
    client_id = str(res.json().get("client_id") or "")
    if not client_id:
        raise GitHubSyncError("MCP 注册未返回 client_id")
    return client_id


def build_authorize_url(
    issuer: str, client_id: str, challenge: str, state: str, mcp_url: str
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": KOMA_CALLBACK_URI,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": "i.read i.write offline_access",
        "resource": normalize_resource(mcp_url),
    }
    return f"{issuer}/authorize?{urlencode(params)}"


def exchange_code(
    http: httpx.Client,
    issuer: str,
    *,
    client_id: str,
    code: str,
    verifier: str,
    mcp_url: str,
) -> dict[str, Any]:
    res = http.post(
        f"{issuer}/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": KOMA_CALLBACK_URI,
            "client_id": client_id,
            "code_verifier": verifier,
            "resource": normalize_resource(mcp_url),
        },
        headers={"Accept": "application/json"},
    )
    if res.status_code >= 400:
        raise GitHubSyncError(f"MCP 授权码换取令牌失败（{res.status_code}）")
    body = res.json()
    if not body.get("access_token"):
        raise GitHubSyncError("MCP 未返回 access_token")
    return {
        "access_token": str(body["access_token"]),
        "refresh_token": str(body.get("refresh_token") or ""),
        "client_id": client_id,
        "expires_at": time.time() + float(body.get("expires_in") or 3600),
        "scope": str(body.get("scope") or ""),
        "mcp_url": normalize_resource(mcp_url),
        "paired_at": time.time(),
    }


class PairingSession:
    """Tracks one loopback pairing attempt; the callback thread fills in the result."""

    def __init__(self, state: str, authorize_url: str) -> None:
        self.state = state
        self.authorize_url = authorize_url
        self.status = "pending"
        self.message = "已打开浏览器，请在授权页输入口令完成配对"
        self._done = threading.Event()

    def finish(self, status: str, message: str) -> None:
        self.status = status
        self.message = message
        self._done.set()

    def wait(self, timeout: float) -> bool:
        return self._done.wait(timeout)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "authorize_url": self.authorize_url,
        }


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        parts = urlsplit(self.path)
        if parts.path != KOMA_CALLBACK_PATH:
            self.send_response(404)
            self.end_headers()
            return
        query = dict(
            pair.split("=", 1) for pair in parts.query.split("&") if "=" in pair
        )
        self.server.callback_query = query  # type: ignore[attr-defined]
        ok = "code" in query and "error" not in query
        body = (
            "<html><body style='font-family:sans-serif'>"
            + ("<h2>配对成功，可以关闭此页面回到 Koma。</h2>" if ok
               else "<h2>配对未完成，请回到 Koma 重试。</h2>")
            + "</body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:  # silence stderr logging
        pass


def start_pairing(
    mcp_url: str,
    *,
    token_path: Optional[Path] = None,
    browser_opener: Optional[Callable[[str], Any]] = None,
    transport: Optional[httpx.BaseTransport] = None,
    timeout: float = 180.0,
) -> PairingSession:
    """Register a client, open the browser authorize page, and wait for the loopback code.

    The token exchange runs on a background thread; poll ``PairingSession.as_dict()``.
    """
    mcp_url = normalize_resource(mcp_url or DEFAULT_MCP_URL)
    issuer = issuer_of(mcp_url)
    store = McpTokenStore(token_path or token_path_for(settings.data_dir))
    http = httpx.Client(timeout=30.0, transport=transport)
    verifier, challenge = generate_pkce()
    state = secrets.token_urlsafe(16)
    try:
        client_id = register_client(http, issuer)
    except GitHubSyncError:
        http.close()
        raise
    authorize_url = build_authorize_url(issuer, client_id, challenge, state, mcp_url)
    session = PairingSession(state, authorize_url)

    server = HTTPServer(("127.0.0.1", KOMA_CALLBACK_PORT), _CallbackHandler)
    server.timeout = timeout
    server.callback_query = None  # type: ignore[attr-defined]

    def _run() -> None:
        try:
            server.handle_request()  # blocks until one callback or timeout
            query = getattr(server, "callback_query", None)
            if not query:
                session.finish("timeout", "配对超时：未收到浏览器回调，请重试")
                return
            if query.get("state") != state:
                session.finish("error", "配对失败：state 不匹配")
                return
            if "error" in query:
                session.finish("error", f"配对被拒绝：{query.get('error')}")
                return
            code = query.get("code")
            if not code:
                session.finish("error", "配对失败：回调缺少授权码")
                return
            creds = exchange_code(
                http, issuer, client_id=client_id, code=code,
                verifier=verifier, mcp_url=mcp_url,
            )
            store.save(creds)
            session.finish("success", "配对成功：已连接林埃 MCP，可开始同步")
        except GitHubSyncError as exc:
            session.finish("error", str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            session.finish("error", f"配对出现异常：{exc}")
        finally:
            server.server_close()
            http.close()

    threading.Thread(target=_run, name="koma-mcp-pairing", daemon=True).start()
    opener = browser_opener or webbrowser.open
    try:
        opener(authorize_url)
    except Exception:
        session.message = "请手动在浏览器打开授权链接完成配对"
    return session