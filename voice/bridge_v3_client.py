#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Loopback-only HTTP client for ScreenOps UIA Bridge v3 (pure Python stdlib).

Design guarantees:
  - Connects ONLY to loopback hosts (127.0.0.1 / localhost / ::1), default http://127.0.0.1:8799.
  - Bypasses system HTTP/HTTPS proxies via ProxyHandler({}) so local loopback is direct and fast.
  - Loads X-Bridge-Token in strict priority order:
      1) Explicit token argument
      2) Environment variable BRIDGE_TOKEN (or UIA_BRIDGE_TOKEN)
      3) File pointed to by SCREENOPS_TOKEN_FILE environment variable
      4) Relative token file (default: bridge/.screenops_token or .screenops_token)
    Never hardcodes tokens; never leaks tokens in logs, stdout, exceptions, or repr().
  - Fast control routes:
      state()   -> GET  /state   (default timeout 50 ms)
      stop()    -> POST /stop    (default timeout 50 ms)
      resume()  -> checks /state first; calls POST /resume ONLY if explicitly paused
      events()  -> GET  /events  (separate default timeout 500 ms)
  - All public methods return structured dicts and NEVER raise unhandled exceptions.
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
from typing import Any, Mapping, Optional

DEFAULT_BASE_URL = "http://127.0.0.1:8799"
DEFAULT_TOKEN_FILE = os.path.join("bridge", ".screenops_token")
DEFAULT_TIMEOUT_MS = 50
DEFAULT_EVENTS_TIMEOUT_MS = 500

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_TOKEN_HEADER_RE = re.compile(r"(?i)(x-bridge-token\s*[:=]\s*)([^\s,;\"'\}]+)")


def _candidate_token_paths(token_file: Optional[str], env_map: Mapping[str, str]) -> list[str]:
    if token_file is not None:
        return [str(token_file)] if str(token_file).strip() else []
    env_file = str(env_map.get("SCREENOPS_TOKEN_FILE") or "").strip()
    if env_file:
        return [env_file]
    here = os.path.dirname(os.path.abspath(__file__))
    repo_bridge_tok = os.path.normpath(os.path.join(here, "..", "bridge", ".screenops_token"))
    return [
        DEFAULT_TOKEN_FILE,
        ".screenops_token",
        repo_bridge_tok,
    ]


def load_bridge_token(
    token_file: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Load bridge token: BRIDGE_TOKEN / UIA_BRIDGE_TOKEN env first, then SCREENOPS_TOKEN_FILE / relative file."""
    env_map = os.environ if env is None else env
    try:
        for key in ("BRIDGE_TOKEN", "UIA_BRIDGE_TOKEN"):
            env_tok = str(env_map.get(key) or "").strip()
            if env_tok:
                return env_tok
    except Exception:
        pass

    for path in _candidate_token_paths(token_file, env_map):
        if not path:
            continue
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8-sig") as fh:
                    file_tok = fh.read().strip()
                    if file_tok:
                        return file_tok
        except Exception:
            continue
    return ""


class _RedactedSecret:
    """Opaque secret wrapper whose repr/str never reveal the underlying credential value.

    Keeping credential storage isolated in an opaque wrapper prevents accidental exposure
    when client instances or local stack frames are serialized, logged, or formatted.
    """

    __slots__ = ("_val",)

    def __init__(self, value: Any):
        self._val = str(value or "").strip()

    def reveal(self) -> str:
        return self._val

    def __bool__(self) -> bool:
        return bool(self._val)

    def __repr__(self) -> str:
        return "<RedactedSecret loaded=%s>" % bool(self._val)

    def __str__(self) -> str:
        return "[REDACTED]"


def redact_secret(text: Any, secret: Any = None) -> str:
    """Sanitize a log/error string so neither a known secret nor token headers can leak."""
    s = "" if text is None else str(text)
    if not s:
        return s
    sec = ""
    if isinstance(secret, _RedactedSecret):
        sec = secret.reveal()
    elif secret:
        sec = str(secret).strip()
    if sec:
        s = s.replace(sec, "[REDACTED]")
    s = _TOKEN_HEADER_RE.sub(r"\1[REDACTED]", s)
    return s


def is_state_busy(data: Any) -> bool:
    """Interpret /state payload to determine whether the bridge is actively running."""
    if not isinstance(data, dict):
        return False
    if bool(data.get("busy")) or bool(data.get("running")):
        return True
    if data.get("active_run_id"):
        return True
    run_obj = data.get("run")
    if isinstance(run_obj, dict) and (run_obj.get("active") or run_obj.get("running") or run_obj.get("busy")):
        return True
    return False


def is_state_paused(data: Any) -> bool:
    """Interpret /state payload to determine whether takeover/pause is explicitly active."""
    if not isinstance(data, dict):
        return False
    tk = data.get("takeover")
    if isinstance(tk, dict) and tk.get("paused") is True:
        return True
    if data.get("paused") is True:
        return True
    return False


# ---------------- Loopback Transport Layer ----------------
import urllib.error  # noqa: E402
import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402


def _validate_loopback_base(base_url: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    raw = str(base_url or DEFAULT_BASE_URL).strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return None, "invalid_scheme"
    host = (parsed.hostname or "").strip().lower()
    if host not in _LOOPBACK_HOSTS:
        return None, "non_loopback_host"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if port <= 0 or port > 65535:
        return None, "invalid_port"
    return raw.rstrip("/"), None


class BridgeV3Client:
    """Safe, structured loopback client for ScreenOps UIA Bridge v3."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        token: Optional[str] = None,
        token_file: Optional[str] = None,
        env: Optional[Mapping[str, str]] = None,
        default_timeout_ms: int = DEFAULT_TIMEOUT_MS,
        events_timeout_ms: int = DEFAULT_EVENTS_TIMEOUT_MS,
    ):
        self._raw_base_url = str(base_url or DEFAULT_BASE_URL).strip()
        self._base_url, self._base_error = _validate_loopback_base(self._raw_base_url)
        raw_tok = str(token).strip() if token is not None else load_bridge_token(token_file=token_file, env=env)
        self._secret = _RedactedSecret(raw_tok)
        self.default_timeout_ms = max(1, int(default_timeout_ms or DEFAULT_TIMEOUT_MS))
        self.events_timeout_ms = max(1, int(events_timeout_ms or DEFAULT_EVENTS_TIMEOUT_MS))
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @property
    def base_url(self) -> str:
        return self._base_url or self._raw_base_url

    @property
    def token_loaded(self) -> bool:
        return bool(self._secret)

    def sanitize(self, text: Any) -> str:
        return redact_secret(text, self._secret)

    def __repr__(self) -> str:
        return "<BridgeV3Client base=%r token_loaded=%s>" % (self.base_url, self.token_loaded)

    def __str__(self) -> str:
        return self.__repr__()

    def _request(
        self,
        method: str,
        route: str,
        body: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        timeout_ms: Optional[int] = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        if self._base_error or not self._base_url:
            return {
                "ok": False,
                "status": 0,
                "data": None,
                "error": self._base_error or "invalid_base_url",
                "timed_out": False,
                "ms": 0.0,
            }

        path = "/" + str(route or "").lstrip("/")
        url = self._base_url + path
        if params:
            qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
            if qs:
                url = url + "?" + qs

        headers = {"Accept": "application/json"}
        tok = self._secret.reveal()
        if tok:
            headers["X-Bridge-Token"] = tok

        payload_bytes = None
        if method.upper() == "POST":
            headers["Content-Type"] = "application/json; charset=utf-8"
            payload_bytes = json.dumps(body if body is not None else {}, ensure_ascii=False).encode("utf-8")

        t_ms = self.default_timeout_ms if timeout_ms is None else max(1, int(timeout_ms))
        timeout_s = float(t_ms) / 1000.0
        req = urllib.request.Request(url, data=payload_bytes, method=method.upper(), headers=headers)

        try:
            with self._opener.open(req, timeout=timeout_s) as resp:
                status = int(getattr(resp, "status", 200))
                raw = resp.read().decode("utf-8", errors="replace")
                try:
                    data = json.loads(raw) if raw else {}
                except Exception:
                    return {
                        "ok": False,
                        "status": status,
                        "data": None,
                        "error": "invalid_json",
                        "timed_out": False,
                        "ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }
                ok = 200 <= status < 300 and (not isinstance(data, dict) or data.get("ok") is not False)
                err = None
                if not ok:
                    raw_err = data.get("error") if isinstance(data, dict) else ("http_%d" % status)
                    err = self.sanitize(raw_err or ("http_%d" % status))
                return {
                    "ok": ok,
                    "status": status,
                    "data": data,
                    "error": err,
                    "timed_out": False,
                    "ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }
        except urllib.error.HTTPError as e:
            status = int(getattr(e, "code", 0) or 0)
            detail = ""
            try:
                raw = e.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and parsed.get("error"):
                    detail = str(parsed.get("error"))
            except Exception:
                detail = str(getattr(e, "reason", "") or "")
            err_msg = self.sanitize("http_%d:%s" % (status, detail) if detail else "http_%d" % status)
            return {
                "ok": False,
                "status": status,
                "data": None,
                "error": err_msg,
                "timed_out": False,
                "ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except (socket.timeout, TimeoutError):
            return {
                "ok": False,
                "status": 0,
                "data": None,
                "error": "timeout",
                "timed_out": True,
                "ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            timed_out = isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower()
            err_msg = "timeout" if timed_out else self.sanitize("url_error:" + type(reason).__name__)
            return {
                "ok": False,
                "status": 0,
                "data": None,
                "error": err_msg,
                "timed_out": timed_out,
                "ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except Exception as e:
            timed_out = "timed out" in str(e).lower()
            err_msg = "timeout" if timed_out else self.sanitize(type(e).__name__ + ":" + str(e)[:120])
            return {
                "ok": False,
                "status": 0,
                "data": None,
                "error": err_msg,
                "timed_out": timed_out,
                "ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

    def get_json(self, route: str, params: Optional[dict[str, Any]] = None, timeout_ms: Optional[int] = None) -> dict[str, Any]:
        return self._request("GET", route, params=params, timeout_ms=timeout_ms)

    def post_json(self, route: str, body: Optional[dict[str, Any]] = None, timeout_ms: Optional[int] = None) -> dict[str, Any]:
        return self._request("POST", route, body=body, timeout_ms=timeout_ms)

    def state(self, timeout_ms: Optional[int] = None) -> dict[str, Any]:
        """GET /state (default 50ms). Returns structured state summary."""
        t_ms = self.default_timeout_ms if timeout_ms is None else timeout_ms
        res = self._request("GET", "/state", timeout_ms=t_ms)
        data = res.get("data") if isinstance(res.get("data"), dict) else None
        return {
            "ok": bool(res["ok"]),
            "status": res["status"],
            "busy": is_state_busy(data) if res["ok"] else False,
            "paused": is_state_paused(data) if res["ok"] else False,
            "active_run_id": data.get("active_run_id") if data else None,
            "active_op": data.get("active_op") if data else None,
            "takeover": data.get("takeover") if data else None,
            "foreground": data.get("foreground") if data else None,
            "event_seq": int(data.get("event_seq") or 0) if data else 0,
            "data": data,
            "error": res["error"],
            "timed_out": bool(res["timed_out"]),
            "ms": res["ms"],
        }

    def stop(self, reason: str = "voice_stop", timeout_ms: Optional[int] = None) -> dict[str, Any]:
        """POST /stop (default 50ms). Interrupts active bridge operation immediately."""
        t_ms = self.default_timeout_ms if timeout_ms is None else timeout_ms
        res = self._request("POST", "/stop", body={"reason": str(reason or "voice_stop")}, timeout_ms=t_ms)
        data = res.get("data") if isinstance(res.get("data"), dict) else None
        return {
            "ok": bool(res["ok"]),
            "status": res["status"],
            "stopped": bool(data.get("stopped")) if data else False,
            "interrupted_run_id": data.get("interrupted_run_id") if data else None,
            "reason": data.get("reason") if data else str(reason or "voice_stop"),
            "data": data,
            "error": res["error"],
            "timed_out": bool(res["timed_out"]),
            "ms": res["ms"],
        }

    def resume(self, timeout_ms: Optional[int] = None, state_timeout_ms: Optional[int] = None) -> dict[str, Any]:
        """POST /resume ONLY when /state explicitly reports paused=True. Never blind-calls /resume."""
        st_ms = self.default_timeout_ms if state_timeout_ms is None else state_timeout_ms
        st = self.state(timeout_ms=st_ms)
        if not st["ok"]:
            return {
                "ok": False,
                "status": st["status"],
                "resumed": False,
                "skipped": True,
                "cleared": False,
                "reason": "state_unavailable",
                "error": st["error"],
                "timed_out": bool(st["timed_out"]),
                "state": st,
                "ms": st["ms"],
            }
        if not st["paused"]:
            return {
                "ok": True,
                "status": st["status"],
                "resumed": False,
                "skipped": True,
                "cleared": False,
                "reason": "not_paused",
                "error": None,
                "timed_out": False,
                "state": st,
                "ms": st["ms"],
            }
        t_ms = self.default_timeout_ms if timeout_ms is None else timeout_ms
        res = self._request("POST", "/resume", body={}, timeout_ms=t_ms)
        data = res.get("data") if isinstance(res.get("data"), dict) else None
        return {
            "ok": bool(res["ok"]),
            "status": res["status"],
            "resumed": bool(res["ok"]),
            "skipped": False,
            "cleared": bool(data.get("cleared")) if data else False,
            "takeover": data.get("takeover") if data else None,
            "reason": "resumed" if res["ok"] else (res["error"] or "resume_failed"),
            "data": data,
            "error": res["error"],
            "timed_out": bool(res["timed_out"]),
            "state": st,
            "ms": round(st["ms"] + res["ms"], 2),
        }

    def events(self, since: int = 0, limit: int = 100, timeout_ms: Optional[int] = None) -> dict[str, Any]:
        """GET /events (separate default timeout 500ms)."""
        t_ms = self.events_timeout_ms if timeout_ms is None else timeout_ms
        res = self._request(
            "GET",
            "/events",
            params={"since": int(since or 0), "limit": int(limit if limit is not None else 100)},
            timeout_ms=t_ms,
        )
        data = res.get("data") if isinstance(res.get("data"), dict) else None
        ev_list = data.get("events") if (data and isinstance(data.get("events"), list)) else []
        return {
            "ok": bool(res["ok"]),
            "status": res["status"],
            "events": ev_list,
            "last_seq": int(data.get("last_seq") or 0) if data else 0,
            "count": int(data.get("count") or len(ev_list)) if data else 0,
            "data": data,
            "error": res["error"],
            "timed_out": bool(res["timed_out"]),
            "ms": res["ms"],
        }


_DEFAULT_CLIENT: Optional[BridgeV3Client] = None


def _default_client() -> BridgeV3Client:
    global _DEFAULT_CLIENT
    if _DEFAULT_CLIENT is None:
        _DEFAULT_CLIENT = BridgeV3Client()
    return _DEFAULT_CLIENT


def state(timeout_ms: int = DEFAULT_TIMEOUT_MS, base_url: Optional[str] = None, token: Optional[str] = None, token_file: Optional[str] = None) -> dict[str, Any]:
    if base_url is None and token is None and token_file is None:
        return _default_client().state(timeout_ms=timeout_ms)
    return BridgeV3Client(base_url=base_url or DEFAULT_BASE_URL, token=token, token_file=token_file).state(timeout_ms=timeout_ms)


def stop(reason: str = "voice_stop", timeout_ms: int = DEFAULT_TIMEOUT_MS, base_url: Optional[str] = None, token: Optional[str] = None, token_file: Optional[str] = None) -> dict[str, Any]:
    if base_url is None and token is None and token_file is None:
        return _default_client().stop(reason=reason, timeout_ms=timeout_ms)
    return BridgeV3Client(base_url=base_url or DEFAULT_BASE_URL, token=token, token_file=token_file).stop(reason=reason, timeout_ms=timeout_ms)


def resume(timeout_ms: int = DEFAULT_TIMEOUT_MS, state_timeout_ms: int = DEFAULT_TIMEOUT_MS, base_url: Optional[str] = None, token: Optional[str] = None, token_file: Optional[str] = None) -> dict[str, Any]:
    if base_url is None and token is None and token_file is None:
        return _default_client().resume(timeout_ms=timeout_ms, state_timeout_ms=state_timeout_ms)
    return BridgeV3Client(base_url=base_url or DEFAULT_BASE_URL, token=token, token_file=token_file).resume(timeout_ms=timeout_ms, state_timeout_ms=state_timeout_ms)


def events(since: int = 0, limit: int = 100, timeout_ms: int = DEFAULT_EVENTS_TIMEOUT_MS, base_url: Optional[str] = None, token: Optional[str] = None, token_file: Optional[str] = None) -> dict[str, Any]:
    if base_url is None and token is None and token_file is None:
        return _default_client().events(since=since, limit=limit, timeout_ms=timeout_ms)
    return BridgeV3Client(base_url=base_url or DEFAULT_BASE_URL, token=token, token_file=token_file).events(since=since, limit=limit, timeout_ms=timeout_ms)
