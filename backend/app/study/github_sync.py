from __future__ import annotations

import base64
import json
import re
import socket
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from app.config import settings
from app.study.logger import StudyLogger, study_logger

GITHUB_API_BASE = "https://api.github.com"
SYNC_INTERVAL_SEC = 300.0
SYNC_DEBOUNCE_SEC = 8.0
SNAPSHOT_SCHEMA = 1
DEVICES_DIR = "devices"

_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_FINGERPRINT_KEYS = (
    "bookmarks",
    "bookmark_tombstones",
    "knowledge_notes",
    "knowledge_note_tombstones",
    "grammar_progress",
)


class GitHubSyncError(Exception):
    """User-facing sync failure with a readable Chinese message."""


class GitHubNotFound(GitHubSyncError):
    """Raised when a repository or path does not exist (or the token cannot see it)."""


class GitHubConflictError(GitHubSyncError):
    """Raised when a file update races with another writer (missing/stale sha)."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def mask_token(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    if len(t) <= 10:
        return "*" * len(t)
    return f"{t[:4]}…{t[-4:]}"


def snapshot_fingerprint(snap: dict[str, Any]) -> str:
    """Canonical content hash input, ignoring generated_at / device_name."""
    payload: dict[str, Any] = {}
    for key in _FINGERPRINT_KEYS:
        default: Any = {} if key.endswith("tombstones") else []
        value = snap.get(key)
        payload[key] = value if value is not None else default
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def build_snapshot(
    logger: StudyLogger, device_id: str, device_name: str
) -> dict[str, Any]:
    data = logger.export_sync_data()
    return {
        "schema": SNAPSHOT_SCHEMA,
        "device_id": device_id,
        "device_name": device_name,
        "generated_at": _utc_now_iso(),
        **data,
    }


class GitHubRepoClient:
    """Minimal GitHub Contents API client (one private repo, fine-grained PAT)."""

    def __init__(
        self,
        token: str,
        repo: str,
        *,
        api_base: str = GITHUB_API_BASE,
        timeout: float = 20.0,
    ) -> None:
        self.token = token.strip()
        self.repo = repo.strip()
        self.api_base = api_base.rstrip("/")
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "Koma-Sync/1.0",
            },
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = path if path.startswith("http") else f"{self.api_base}{path}"
        try:
            res = self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubSyncError(
                f"无法连接 GitHub（请检查网络或代理）：{exc}"
            ) from exc
        if res.status_code < 400:
            return res

        detail = ""
        try:
            body = res.json()
            detail = str(body.get("message") or "")
        except Exception:
            detail = (res.text or "")[:200]

        if res.status_code == 401:
            raise GitHubSyncError("GitHub 令牌无效或已过期，请重新生成并填写")
        if res.status_code == 403:
            if res.headers.get("x-ratelimit-remaining") == "0":
                raise GitHubSyncError("GitHub API 触发限流，请稍后再试")
            raise GitHubSyncError(f"GitHub 拒绝访问（403）：{detail}")
        if res.status_code == 404:
            raise GitHubNotFound(
                f"仓库 {self.repo} 不存在，或令牌无权访问（请确认已对该仓库授予 Contents 读写）"
            )
        if res.status_code == 409 or (
            res.status_code == 422 and "sha" in detail.lower()
        ):
            raise GitHubConflictError(
                f"GitHub 写入冲突（{res.status_code}）：{detail}"
            )
        if res.status_code == 422:
            raise GitHubSyncError(
                f"GitHub 拒绝写入（422，快照可能超出大小限制）：{detail}"
            )
        raise GitHubSyncError(f"GitHub API 错误（{res.status_code}）：{detail}")

    def get_authenticated_user(self) -> str:
        res = self._request("GET", "/user")
        return str(res.json().get("login") or "")

    def get_repo(self) -> dict[str, Any]:
        res = self._request("GET", f"/repos/{self.repo}")
        data = res.json()
        return data if isinstance(data, dict) else {}

    def list_dir(self, path: str, ref: str) -> list[dict[str, Any]]:
        try:
            res = self._request(
                "GET", f"/repos/{self.repo}/contents/{path}", params={"ref": ref}
            )
        except GitHubNotFound:
            return []
        data = res.json()
        return data if isinstance(data, list) else []

    def get_file_text(self, path: str, ref: str) -> Optional[tuple[str, str]]:
        """Return (text, sha) for a file, or None when the file does not exist yet."""
        try:
            res = self._request(
                "GET", f"/repos/{self.repo}/contents/{path}", params={"ref": ref}
            )
        except GitHubNotFound:
            return None
        data = res.json()
        if not isinstance(data, dict) or data.get("type") != "file":
            return None
        content = data.get("content") or ""
        encoding = data.get("encoding") or ""
        sha = str(data.get("sha") or "")
        if encoding != "base64" or not content:
            raise GitHubSyncError(
                "同步快照文件超过 1MB 或格式异常，无法通过 GitHub Contents API 读取"
            )
        try:
            text = base64.b64decode(content).decode("utf-8")
        except Exception as exc:
            raise GitHubSyncError(f"同步快照文件损坏：{exc}") from exc
        return text, sha

    def put_file(
        self,
        path: str,
        text: str,
        message: str,
        *,
        sha: Optional[str],
        branch: str,
    ) -> None:
        payload: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        self._request("PUT", f"/repos/{self.repo}/contents/{path}", json=payload)


def _default_client_factory(token: str, repo: str) -> Any:
    """Pick the transport by the active sync channel (MCP hub or GitHub fallback)."""
    from app.study.mcp_sync import make_sync_client

    return make_sync_client(token, repo)


class GitHubSyncService:
    """
    Keeps learning data (bookmarks, knowledge notes, grammar progress) in sync across
    Windows machines through per-device JSON snapshots in a private GitHub repository.
    """

    def __init__(
        self,
        *,
        logger: Optional[StudyLogger] = None,
        state_path: Optional[Path] = None,
        interval_sec: float = SYNC_INTERVAL_SEC,
        debounce_sec: float = SYNC_DEBOUNCE_SEC,
        client_factory: Optional[Callable[[str, str], GitHubRepoClient]] = None,
        config_getter: Optional[Callable[[], dict[str, Any]]] = None,
    ) -> None:
        self._logger = logger or study_logger
        self._state_path = state_path or (settings.data_dir / "sync_state.json")
        self._interval_sec = interval_sec
        self._debounce_sec = debounce_sec
        self._client_factory = client_factory or _default_client_factory
        self._config_getter = config_getter or self._default_config
        self._state_lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._syncing = False
        self._state = self._load_state()

    @staticmethod
    def _default_config() -> dict[str, Any]:
        channel = (getattr(settings, "sync_channel", "github") or "github").strip().lower()
        if channel == "mcp":
            from app.study.mcp_sync import mcp_sync_config

            return mcp_sync_config()
        return {
            "enabled": bool(settings.gh_sync_enabled),
            "repo": settings.gh_sync_repo,
            "token": settings.gh_sync_token,
            "device_name": settings.gh_sync_device_name,
        }

    def _load_state(self) -> dict[str, Any]:
        state: dict[str, Any] = {}
        try:
            if self._state_path.exists():
                raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    state = raw
        except Exception:
            state = {}
        state.setdefault("last_sync_at", "")
        state.setdefault("last_error", "")
        state.setdefault("last_result", None)
        had_device_id = bool(state.get("device_id"))
        if not had_device_id:
            state["device_id"] = f"koma-{uuid.uuid4().hex[:10]}"
        self._state = state
        if not had_device_id:
            self._save_state()
        return state

    def _save_state(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self._state_path)
        except OSError:
            pass

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._loop, name="koma-github-sync", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._wake_evt.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        self._thread = None

    def notify_change(self) -> None:
        """Hint that local study data changed; schedules a debounced background sync."""
        cfg = self._config_getter()
        if cfg.get("enabled") and cfg.get("repo") and cfg.get("token"):
            self._wake_evt.set()

    def _loop(self) -> None:
        first = True
        while not self._stop_evt.is_set():
            if not first:
                woken = self._wake_evt.wait(timeout=self._interval_sec)
                if self._stop_evt.is_set():
                    break
                if woken:
                    self._wake_evt.clear()
                    self._stop_evt.wait(self._debounce_sec)
                    if self._stop_evt.is_set():
                        break
            first = False
            cfg = self._config_getter()
            if not (cfg.get("enabled") and cfg.get("repo") and cfg.get("token")):
                continue
            self.sync_now()

    # ------------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        cfg = self._config_getter()
        repo = str(cfg.get("repo") or "").strip()
        token = str(cfg.get("token") or "").strip()
        with self._state_lock:
            device_name = str(cfg.get("device_name") or "").strip()
            if not device_name:
                try:
                    device_name = socket.gethostname() or "Windows PC"
                except OSError:
                    device_name = "Windows PC"
            return {
                "enabled": bool(cfg.get("enabled")),
                "configured": bool(repo and token),
                "repo": repo,
                "device_id": str(self._state.get("device_id") or ""),
                "device_name": device_name,
                "syncing": self._syncing,
                "last_sync_at": str(self._state.get("last_sync_at") or ""),
                "last_error": str(self._state.get("last_error") or ""),
                "last_result": self._state.get("last_result"),
                "interval_sec": int(self._interval_sec),
            }

    def test_connection(self) -> dict[str, Any]:
        cfg = self._config_getter()
        repo = str(cfg.get("repo") or "").strip()
        token = str(cfg.get("token") or "").strip()
        if not repo or not token:
            return {"ok": False, "message": "请先填写仓库（owner/repo）和访问令牌"}
        if not _REPO_RE.match(repo):
            return {"ok": False, "message": "仓库格式应为 owner/repo，例如 yourname/koma-study-data"}

        client = self._client_factory(token, repo)
        try:
            login = client.get_authenticated_user()
            info = client.get_repo()
            full_name = str(info.get("full_name") or repo)
            if not info.get("private"):
                return {
                    "ok": False,
                    "login": login,
                    "repo": full_name,
                    "message": "连接成功，但该仓库是公开仓库；为避免笔记公开，请改用 Private 私有仓库",
                }
            perms = info.get("permissions") or {}
            if isinstance(perms, dict) and perms and not perms.get("push"):
                return {
                    "ok": False,
                    "login": login,
                    "repo": full_name,
                    "message": "令牌能读取该仓库但没有写入权限，请授予 Contents: Read and write",
                }
            return {
                "ok": True,
                "login": login,
                "repo": full_name,
                "message": f"连接成功：{login} → {full_name}（私有仓库，可读写）",
            }
        except GitHubSyncError as exc:
            return {"ok": False, "message": str(exc)}
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()

    # ------------------------------------------------------------------ sync

    def sync_now(self) -> dict[str, Any]:
        cfg = self._config_getter()
        repo = str(cfg.get("repo") or "").strip()
        token = str(cfg.get("token") or "").strip()
        if not repo or not token:
            return self._record_failure("请先填写私有仓库（owner/repo）和访问令牌")
        if not _REPO_RE.match(repo):
            return self._record_failure(
                "仓库格式应为 owner/repo，例如 yourname/koma-study-data"
            )
        with self._sync_lock:
            self._syncing = True
            try:
                result = self._sync_locked(cfg, repo, token)
                return {"ok": True, **result}
            except GitHubSyncError as exc:
                return self._record_failure(str(exc))
            except Exception as exc:  # pragma: no cover - defensive
                return self._record_failure(f"同步出现异常：{exc}")
            finally:
                self._syncing = False

    def _record_failure(self, message: str) -> dict[str, Any]:
        with self._state_lock:
            self._state["last_sync_at"] = _utc_now_iso()
            self._state["last_error"] = message
            self._state["last_result"] = {"error": message}
            self._save_state()
        return {"ok": False, "message": message, "error": message, **self.status()}

    def _sync_locked(
        self, cfg: dict[str, Any], repo: str, token: str
    ) -> dict[str, Any]:
        with self._state_lock:
            device_id = str(self._state["device_id"])
        device_name = (
            str(cfg.get("device_name") or "").strip()
            or socket.gethostname()
            or "Windows PC"
        ).strip()
        totals = {
            "bookmarks_added": 0,
            "bookmarks_updated": 0,
            "bookmarks_deleted": 0,
            "notes_added": 0,
            "notes_updated": 0,
            "notes_deleted": 0,
            "grammar_updated": 0,
        }
        own_name = f"{device_id}.json"
        remote_devices = 0

        client = self._client_factory(token, repo)
        try:
            repo_info = client.get_repo()
            if not repo_info.get("private"):
                raise GitHubSyncError(
                    "目标仓库不是私有仓库：为避免学习笔记公开，请使用 Private 仓库"
                )
            branch = str(repo_info.get("default_branch") or "main")
            entries = client.list_dir(DEVICES_DIR, branch)

            own_sha: Optional[str] = None
            own_text: Optional[str] = None
            for ent in entries:
                if not isinstance(ent, dict) or ent.get("type") != "file":
                    continue
                name = str(ent.get("name") or "")
                if not name.endswith(".json"):
                    continue
                path = f"{DEVICES_DIR}/{name}"
                got = client.get_file_text(path, branch)
                if got is None:
                    continue
                text, sha = got
                if name == own_name:
                    own_sha, own_text = sha, text
                    continue
                try:
                    snap = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(snap, dict) or snap.get("device_id") == device_id:
                    continue
                remote_devices += 1
                stats = self._logger.merge_sync_data(snap)
                for key, value in stats.items():
                    if key in totals:
                        totals[key] += int(value)

            snapshot = build_snapshot(self._logger, device_id, device_name)
            own_json = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=1)

            need_push = True
            if own_text is not None:
                try:
                    prev = json.loads(own_text)
                    need_push = not isinstance(prev, dict) or (
                        snapshot_fingerprint(prev) != snapshot_fingerprint(snapshot)
                    )
                except json.JSONDecodeError:
                    need_push = True

            pushed = False
            if need_push:
                path = f"{DEVICES_DIR}/{own_name}"
                message = f"sync: {device_name} {snapshot['generated_at'][:19]}Z"
                try:
                    client.put_file(
                        path, own_json, message, sha=own_sha, branch=branch
                    )
                except GitHubConflictError:
                    got = client.get_file_text(path, branch)
                    client.put_file(
                        path,
                        own_json,
                        message,
                        sha=(got[1] if got else None),
                        branch=branch,
                    )
                pushed = True

            result = {
                "pushed": pushed,
                "remote_devices": remote_devices,
                **totals,
            }
            with self._state_lock:
                self._state["last_sync_at"] = _utc_now_iso()
                self._state["last_error"] = ""
                self._state["last_result"] = result
                self._save_state()
            return result
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()


github_sync = GitHubSyncService()
