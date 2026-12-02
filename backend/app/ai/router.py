from __future__ import annotations

import asyncio
import codecs
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import AsyncIterator, Literal, Optional

import httpx

from app.config import settings

Dimension = Literal["batch", "ask", "fast"]

_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub("", text)


def strip_think_blocks(text: str) -> str:
    """Remove <think>...</think> reasoning blocks emitted by MiniMax-M / DeepSeek / reasoning models."""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    # Also handle unclosed <think> if max_tokens truncated mid-thought
    if "<think>" in cleaned.lower():
        idx = cleaned.lower().find("<think>")
        cleaned = cleaned[:idx]
    return cleaned.strip()


def _run_subprocess_sync(
    argv: list[str], stdin_text: str, timeout: float
) -> tuple[int, bytes, bytes]:
    """
    Run CLI subprocess synchronously in a worker thread via subprocess.run so it works
    reliably on Windows regardless of whether Uvicorn uses SelectorEventLoop (--reload)
    or ProactorEventLoop, without flashing console windows.
    """
    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    )
    try:
        completed = subprocess.run(
            argv,
            input=stdin_text.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=creationflags,
        )
        return completed.returncode, completed.stdout, completed.stderr
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"CLI command timed out after {timeout}s") from exc


def _prepare_windows_safe_argv(exe_path: str, args: list[str]) -> list[str]:
    """
    Safely wrap .ps1 / .cmd / .bat wrappers on Windows so asyncio.create_subprocess_exec
    never fails with WinError 193 (%1 is not a valid Win32 application).
    """
    if os.name != "nt":
        return [exe_path, *args]

    p = Path(exe_path)
    ext = p.suffix.lower()
    if ext == ".ps1":
        cmd_sibling = p.with_suffix(".cmd")
        if cmd_sibling.exists():
            return ["cmd.exe", "/d", "/c", str(cmd_sibling), *args]
        return [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(p),
            *args,
        ]
    if ext in (".cmd", ".bat"):
        return ["cmd.exe", "/d", "/c", str(p), *args]
    return [exe_path, *args]


class MultiChannelRouter:
    """
    Subscription-first multi-channel LLM router supporting local CLI subscriptions
    (codex, agy, claude, opencode, custom) and OpenAI-compatible HTTP endpoints (e.g. MiniMax),
    with automatic per-dimension routing, fallback_chain degradation, and local heuristic fallback.
    """

    SUPPORTED_PROVIDERS = (
        "codex",
        "agy",
        "claude",
        "opencode",
        "custom",
        "openai_compat",
    )

    def probe_channels(self) -> dict[str, bool]:
        bins = settings.binaries()
        custom_ok = False
        if settings.custom_cli_cmd.strip():
            parts = shlex.split(settings.custom_cli_cmd, posix=(os.name != "nt"))
            if parts:
                exe = parts[0]
                custom_ok = Path(exe).exists() or bool(shutil.which(exe))

        return {
            "codex": bool(bins.get("codex")),
            "agy": bool(bins.get("agy")),
            "claude": bool(bins.get("claude")),
            "opencode": bool(bins.get("opencode")),
            "custom": custom_ok,
            "openai_compat": bool(
                settings.openai_api_key.strip() and settings.openai_base_url.strip()
            ),
        }

    def _preferred_for(self, dimension: Dimension) -> str:
        if dimension == "batch":
            return settings.batch_provider
        if dimension == "ask":
            return settings.ask_provider
        return settings.fast_provider

    def candidate_chain(self, dimension: Dimension) -> list[str]:
        preferred = self._preferred_for(dimension).strip()
        if preferred in ("offline", "heuristic", "none"):
            return []
        channels = self.probe_channels()
        ordered: list[str] = []
        for candidate in [preferred, *settings.fallback_chain]:
            name = candidate.strip()
            if name and name not in ordered and channels.get(name, False):
                ordered.append(name)
        return ordered

    def active_routes(self) -> dict[str, str]:
        routes: dict[str, str] = {}
        for dim in ("batch", "ask", "fast"):
            chain = self.candidate_chain(dim)  # type: ignore[arg-type]
            routes[dim] = chain[0] if chain else "heuristic"
        return routes

    def _openai_model_for(self, dimension: Dimension) -> str:
        if dimension == "batch":
            return settings.openai_batch_model
        if dimension == "ask":
            return settings.openai_ask_model
        return settings.openai_fast_model

    def _cli_command_variants(
        self, provider: str, dimension: Dimension
    ) -> list[list[str]]:
        """
        Return one or more argv variants to try for a CLI provider.
        All variants accept the prompt via stdin to avoid shell-quoting issues on Windows.
        """
        bins = settings.binaries()
        if provider == "codex":
            exe = bins.get("codex")
            if not exe:
                raise RuntimeError("codex binary not found")
            return [_prepare_windows_safe_argv(exe, ["exec", "--skip-git-repo-check", "-"])]

        if provider == "agy":
            exe = bins.get("agy")
            if not exe:
                raise RuntimeError("agy binary not found")
            variants: list[list[str]] = []
            if dimension == "ask":
                variants.append(_prepare_windows_safe_argv(exe, ["-p", "--effort", "low"]))
            variants.append(_prepare_windows_safe_argv(exe, ["-p"]))
            return variants

        if provider == "claude":
            exe = bins.get("claude")
            if not exe:
                raise RuntimeError("claude binary not found")
            return [_prepare_windows_safe_argv(exe, ["-p"])]

        if provider == "opencode":
            exe = bins.get("opencode")
            if not exe:
                raise RuntimeError("opencode binary not found")
            return [_prepare_windows_safe_argv(exe, ["run"])]

        if provider == "custom":
            raw = settings.custom_cli_cmd.strip()
            if not raw:
                raise RuntimeError("ECHO_CUSTOM_CLI_CMD not configured")
            parts = shlex.split(raw, posix=(os.name != "nt"))
            if not parts:
                raise RuntimeError("Invalid ECHO_CUSTOM_CLI_CMD")
            exe = shutil.which(parts[0]) or parts[0]
            return [_prepare_windows_safe_argv(exe, parts[1:])]

        raise RuntimeError(f"Unsupported CLI provider: {provider}")

    async def _run_cli_once(
        self, argv: list[str], stdin_text: str, timeout: float
    ) -> str:
        returncode, stdout_bytes, stderr_bytes = await asyncio.to_thread(
            _run_subprocess_sync, argv, stdin_text, timeout
        )
        out_text = _strip_ansi(stdout_bytes.decode("utf-8", errors="replace")).strip()
        err_text = _strip_ansi(stderr_bytes.decode("utf-8", errors="replace")).strip()
        if returncode != 0:
            detail = err_text or out_text
            raise RuntimeError(
                f"CLI exited with code {returncode}: {detail[:300]}"
            )
        if not out_text:
            raise RuntimeError("CLI returned empty output")
        return out_text

    async def _complete_openai_compat(
        self,
        dimension: Dimension,
        prompt: str,
        system_prompt: str,
        timeout: float,
    ) -> str:
        if not settings.openai_api_key.strip():
            raise RuntimeError("OPENAI_API_KEY is empty")
        url = f"{settings.openai_base_url.rstrip('/')}/chat/completions"
        messages: list[dict[str, str]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self._openai_model_for(dimension),
            "messages": messages,
            "temperature": 0.2 if dimension == "batch" else 0.4,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {settings.openai_api_key.strip()}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                err_snippet = resp.text[:240]
                try:
                    err_json = resp.json()
                    msg_detail = (
                        (err_json.get("error") or {}).get("message")
                        or (err_json.get("base_resp") or {}).get("status_msg")
                        or err_snippet
                    )
                except Exception:
                    msg_detail = err_snippet
                raise RuntimeError(f"HTTP {resp.status_code}: {msg_detail}")
            body = resp.json()

        base_resp = body.get("base_resp") or {}
        if isinstance(base_resp, dict) and base_resp.get("status_code") not in (None, 0):
            raise RuntimeError(
                f"API error {base_resp.get('status_code')}: {base_resp.get('status_msg', '')}"
            )

        choices = body.get("choices") or []
        if not choices:
            raise RuntimeError("接口未返回 choices（请检查 Base URL 与模型名称是否匹配）")
        msg = choices[0].get("message") or {}
        raw_content = str(msg.get("content") or "").strip()
        content = strip_think_blocks(raw_content) or raw_content
        if not content:
            raise RuntimeError("接口返回内容为空")
        return content

    async def _run_codex_once(
        self, exe: str, stdin_text: str, timeout: float
    ) -> str:
        """
        Invoke `codex exec` with `-o <temp_file>` so only the clean final assistant
        message is returned, stripping Codex CLI banners and echoed system/user prompts.
        """
        fd, raw_tmp = tempfile.mkstemp(prefix="echo_codex_", suffix=".txt")
        os.close(fd)
        tmp_path = Path(raw_tmp)
        argv = _prepare_windows_safe_argv(
            exe,
            [
                "exec",
                "--ephemeral",
                "-s",
                "read-only",
                "--skip-git-repo-check",
                "-o",
                str(tmp_path),
                "-",
            ],
        )
        try:
            returncode, stdout_bytes, stderr_bytes = await asyncio.to_thread(
                _run_subprocess_sync, argv, stdin_text, timeout
            )

            file_text = ""
            if tmp_path.exists():
                file_text = tmp_path.read_text(encoding="utf-8", errors="replace").strip()

            out_text = _strip_ansi(stdout_bytes.decode("utf-8", errors="replace")).strip()
            err_text = _strip_ansi(stderr_bytes.decode("utf-8", errors="replace")).strip()

            if returncode != 0 and not file_text:
                detail = err_text or out_text
                raise RuntimeError(
                    f"codex exited with code {returncode}: {detail[:300]}"
                )

            clean = file_text or out_text
            if not clean:
                raise RuntimeError("codex returned empty output")
            return clean
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    async def _invoke_provider(
        self,
        provider: str,
        dimension: Dimension,
        prompt: str,
        system_prompt: str,
        timeout: float,
    ) -> str:
        if provider == "openai_compat":
            return await self._complete_openai_compat(
                dimension=dimension,
                prompt=prompt,
                system_prompt=system_prompt,
                timeout=timeout,
            )

        full_prompt = (
            f"{system_prompt.strip()}\n\n{prompt}"
            if system_prompt.strip()
            else prompt
        )

        if provider == "codex":
            exe = settings.binaries().get("codex")
            if not exe:
                raise RuntimeError("codex binary not found")
            return await self._run_codex_once(exe, full_prompt, timeout=timeout)

        last_err: Optional[Exception] = None
        for argv in self._cli_command_variants(provider, dimension):
            try:
                return await self._run_cli_once(argv, full_prompt, timeout=timeout)
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Provider {provider} failed: {last_err}")

    async def test_provider(self, provider: str) -> tuple[bool, str, str]:
        """
        Run a lightweight connectivity check against a single provider.
        Returns (ok, provider_name, status_message).
        """
        target = provider.strip() or "heuristic"
        if target == "heuristic":
            return True, "heuristic", "本地词典与语法规则引擎就绪"
        if target not in self.SUPPORTED_PROVIDERS:
            return False, target, f"不支持的通道名称：{target}"

        channels = self.probe_channels()
        if not channels.get(target, False):
            if target == "openai_compat":
                return False, target, "尚未填写 API Key 或 Base URL"
            return False, target, f"本机未检测到 {target} 命令行工具"

        try:
            reply = await self._invoke_provider(
                provider=target,
                dimension="fast",
                prompt="请仅回复 OK 两个字母，不要输出其他内容。",
                system_prompt="You are a connectivity check endpoint.",
                timeout=45.0,
            )
            preview = " ".join(reply.strip().splitlines())[:48]
            return True, target, f"连通正常（响应：{preview}）"
        except Exception as exc:
            err_detail = str(exc).strip() or exc.__class__.__name__
            return False, target, f"调用失败：{err_detail[:180]}"

    async def complete(
        self,
        dimension: Dimension,
        prompt: str,
        system_prompt: str = "",
        timeout: float = 90.0,
    ) -> tuple[str, str]:
        """
        Execute non-streaming completion on the dimension's preferred channel,
        automatically degrading along settings.fallback_chain on failure.
        Returns (response_text, used_provider). If no external provider is available,
        returns ("", "heuristic").
        """
        for provider in self.candidate_chain(dimension):
            try:
                text = await self._invoke_provider(
                    provider=provider,
                    dimension=dimension,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    timeout=timeout,
                )
                if text.strip():
                    return text.strip(), provider
            except Exception:
                continue
        return "", "heuristic"

    async def _stream_openai_compat(
        self,
        prompt: str,
        system_prompt: str,
        timeout: float,
    ) -> AsyncIterator[str]:
        if not settings.openai_api_key.strip():
            raise RuntimeError("OPENAI_API_KEY is empty")
        url = f"{settings.openai_base_url.rstrip('/')}/chat/completions"
        messages: list[dict[str, str]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self._openai_model_for("ask"),
            "messages": messages,
            "temperature": 0.4,
            "stream": True,
        }
        headers = {
            "Authorization": f"Bearer {settings.openai_api_key.strip()}",
            "Content-Type": "application/json",
        }
        for attempt in range(2):
            async with httpx.AsyncClient(timeout=timeout) as client:
                try:
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code == 429 and attempt == 0:
                            await asyncio.sleep(1.5)
                            continue
                        if resp.status_code >= 400:
                            raw_err = (await resp.aread()).decode("utf-8", errors="replace")[:240]
                            raise RuntimeError(f"HTTP {resp.status_code}: {raw_err}")
                        in_think = False
                        buf = ""
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk_obj = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            base_resp = chunk_obj.get("base_resp") or {}
                            if isinstance(base_resp, dict) and base_resp.get("status_code") not in (None, 0):
                                sc = base_resp.get("status_code")
                                if sc == 1002 and attempt == 0 and not buf:
                                    # MiniMax transient RPM rate limit -> quick retry
                                    raise ValueError("RATE_LIMIT_RETRY")
                                raise RuntimeError(
                                    f"API 错误 ({sc}): {base_resp.get('status_msg', '')}"
                                )
                            choices = chunk_obj.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or {}
                            piece = delta.get("content")
                            if not piece:
                                continue
                            buf += str(piece)
                            while buf:
                                if not in_think:
                                    t_idx = buf.find("<think>")
                                    if t_idx < 0:
                                        partial = 0
                                        for k in range(1, min(7, len(buf) + 1)):
                                            if "<think>".startswith(buf[-k:]):
                                                partial = k
                                        emit = buf[:-partial] if partial else buf
                                        buf = buf[-partial:] if partial else ""
                                        if emit:
                                            yield emit
                                        break
                                    else:
                                        if t_idx > 0:
                                            yield buf[:t_idx]
                                        buf = buf[t_idx + 7 :]
                                        in_think = True
                                else:
                                    end_idx = buf.find("</think>")
                                    if end_idx < 0:
                                        if len(buf) > 8:
                                            buf = buf[-8:]
                                        break
                                    else:
                                        buf = buf[end_idx + 8 :].lstrip("\r\n")
                                        in_think = False
                        if buf and not in_think:
                            yield buf
                        return
                except ValueError as ve:
                    if str(ve) == "RATE_LIMIT_RETRY" and attempt == 0:
                        await asyncio.sleep(1.5)
                        continue
                    raise

    async def _stream_cli_once(
        self, argv: list[str], stdin_text: str, timeout: float
    ) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, bytes | int | str]] = asyncio.Queue()
        creationflags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        )

        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )

        def _pump() -> None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(stdin_text.encode("utf-8"))
                    proc.stdin.flush()
                    proc.stdin.close()
                if proc.stdout is not None:
                    while True:
                        chunk = proc.stdout.read(160)
                        if not chunk:
                            break
                        loop.call_soon_threadsafe(queue.put_nowait, ("chunk", chunk))
                err_text = ""
                if proc.stderr is not None:
                    err_text = proc.stderr.read().decode("utf-8", errors="replace").strip()
                rc = proc.wait(timeout=5.0)
                loop.call_soon_threadsafe(queue.put_nowait, ("done", f"{rc}:{err_text}"))
            except Exception as exc:
                loop.call_soon_threadsafe(
                    queue.put_nowait, ("error", str(exc) or exc.__class__.__name__)
                )

        threading.Thread(target=_pump, daemon=True).start()

        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        yielded_any = False
        rc = 0
        err_msg = ""

        try:
            while True:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=timeout)
                if kind == "chunk":
                    assert isinstance(payload, bytes)
                    decoded = _strip_ansi(decoder.decode(payload, final=False))
                    if decoded:
                        yielded_any = True
                        yield decoded
                elif kind == "done":
                    tail = _strip_ansi(decoder.decode(b"", final=True))
                    if tail:
                        yielded_any = True
                        yield tail
                    raw_done = str(payload)
                    rc_str, _, err_msg = raw_done.partition(":")
                    rc = int(rc_str or "0")
                    break
                elif kind == "error":
                    raise RuntimeError(str(payload))
        except asyncio.TimeoutError as exc:
            try:
                proc.kill()
            except OSError:
                pass
            if not yielded_any:
                raise RuntimeError(f"CLI stream timed out after {timeout}s") from exc
            return

        if rc != 0 and not yielded_any:
            raise RuntimeError(f"CLI stream exited with code {rc}: {err_msg[:300]}")
        if not yielded_any:
            raise RuntimeError("CLI stream produced no output")

    def _build_local_fallback_answer(
        self, prompt: str, failure_reasons: Optional[list[str]] = None
    ) -> str:
        """
        Construct an intelligent offline grammatical & lexical breakdown when no
        external CLI or API key is configured, or report the real channel error if configured!
        """
        from app.nlp.dictionary import lookup_offline
        from app.nlp.phrase_heuristics import extract_heuristic_phrases
        from app.nlp.tokenizer import analyze_word_in_context, tokenize_text

        target_line = ""
        selected = ""
        for line in prompt.splitlines():
            stripped = line.strip()
            if stripped.startswith("【当前台词】") or stripped.startswith("当前句："):
                target_line = stripped.split("】", 1)[-1].split("：", 1)[-1].strip()
            elif ">>>" in stripped and not target_line:
                after_marker = stripped.split(">>>", 1)[-1].strip()
                target_line = re.sub(r"^\[\d+\]\s*", "", after_marker).split(" | 译:", 1)[0].strip()
            elif stripped.startswith("【当前选中词组】") or stripped.startswith("选中词组："):
                selected = stripped.split("】", 1)[-1].split("：", 1)[-1].strip()

        is_en = bool(target_line) and all(ord(c) < 0x3000 for c in target_line)
        lang: Literal["ja", "en"] = "en" if is_en else "ja"

        has_configured_channel = any(self.probe_channels().values())
        if has_configured_channel and failure_reasons:
            reason_summary = "；".join(failure_reasons[:2])
            header_note = (
                f"*(模型通道暂时调用受限：{reason_summary}。可能触发了接口并发限流或额度上限，以下先展示本地词典与语法解析)*\n"
            )
        else:
            header_note = (
                "*(当前未检测到外部 CLI 订阅或 API Key，以下由 Echo 本地语法与词典引擎即时生成)*\n"
            )

        sections: list[str] = [header_note]

        if selected:
            meta = analyze_word_in_context(target_line or selected, selected, language=lang)
            meanings = lookup_offline(
                selected,
                lemma=meta["lemma"],
                reading=meta["reading"],
                language=lang,
            )
            read_info = f"（{meta['reading']} / {meta['romaji_or_ipa']}）" if meta["reading"] else ""
            sections.append(f"### 选中焦点：「{selected}」{read_info}")
            sections.append(f"- **词原形 / 词性**：`{meta['lemma']}` · {meta['pos']}")
            if meanings:
                for m in meanings[:4]:
                    sections.append(f"- {m}")
            sections.append("")

        if target_line:
            phrases = extract_heuristic_phrases(target_line, language=lang)
            if phrases:
                sections.append("### 句中核心短语与句型")
                for p in phrases:
                    r_part = f"（{p.reading}）" if p.reading else ""
                    sections.append(f"- **{p.surface}**{r_part}：{p.meaning_zh}")
                    if p.note:
                        sections.append(f"  - *{p.note}*")
                sections.append("")

            tokens = tokenize_text(target_line, language=lang)
            kanji_notes: list[str] = []
            seen: set[str] = set()
            for t in tokens:
                if t.reading and t.surface not in seen:
                    seen.add(t.surface)
                    kanji_notes.append(f"`{t.surface}`({t.reading})")
            if kanji_notes:
                sections.append("### 汉字读音核对")
                sections.append("- " + " · ".join(kanji_notes))
                sections.append("")

        if len(sections) == 1:
            sections.append(
                "如需针对剧情潜台词、近义语法微妙差异进行深度追问，请在系统环境中登录 `agy` / `codex` / `claude` CLI 或在 `.env` 配置 `OPENAI_API_KEY`。"
            )
        return "\n".join(sections).strip()

    async def stream_ask(
        self,
        prompt: str,
        system_prompt: str = "",
        timeout: float = 60.0,
    ) -> AsyncIterator[tuple[str, str]]:
        """
        Stream response chunks as (delta_text, provider_name).
        Tries preferred 'ask' provider + fallback_chain; if all external channels fail
        or are unconfigured, yields structured local grammatical analysis as 'heuristic'.
        """
        full_prompt = (
            f"{system_prompt.strip()}\n\n{prompt}"
            if system_prompt.strip()
            else prompt
        )

        failure_reasons: list[str] = []
        for provider in self.candidate_chain("ask"):
            yielded = False
            try:
                if provider == "openai_compat":
                    if not settings.openai_api_key.strip():
                        continue
                    async for delta in self._stream_openai_compat(
                        prompt=prompt,
                        system_prompt=system_prompt,
                        timeout=timeout,
                    ):
                        if delta:
                            yielded = True
                            yield delta, provider
                    if yielded:
                        return
                elif provider == "codex":
                    exe = settings.binaries().get("codex")
                    if not exe:
                        continue
                    clean_reply = await self._run_codex_once(
                        exe, full_prompt, timeout=timeout
                    )
                    if clean_reply:
                        chunk_size = 32
                        for idx in range(0, len(clean_reply), chunk_size):
                            yielded = True
                            yield clean_reply[idx : idx + chunk_size], provider
                            await asyncio.sleep(0)
                        if yielded:
                            return
                else:
                    for argv in self._cli_command_variants(provider, "ask"):
                        try:
                            async for delta in self._stream_cli_once(
                                argv, full_prompt, timeout=timeout
                            ):
                                if delta:
                                    yielded = True
                                    yield delta, provider
                            if yielded:
                                return
                        except Exception as inner_exc:
                            if yielded:
                                return
                            failure_reasons.append(f"{provider}: {str(inner_exc)[:120]}")
                            continue
            except Exception as exc:
                if yielded:
                    return
                failure_reasons.append(f"{provider}: {str(exc)[:120]}")
                continue

        # Local intelligent fallback: stream smoothly in readable chunks
        fallback_text = self._build_local_fallback_answer(prompt, failure_reasons=failure_reasons)
        chunk_size = 36
        for idx in range(0, len(fallback_text), chunk_size):
            yield fallback_text[idx : idx + chunk_size], "heuristic"
            await asyncio.sleep(0)


ai_router = MultiChannelRouter()
