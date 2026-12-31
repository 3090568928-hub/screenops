#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Isolated UIA helper subprocess with Windows Job Object timeout enforcement.

Supports three commands via stdin JSON (for Job Object parent runner)
or CLI arguments:
  - dump          : compatible with server.py ui_dump output, plus IsPassword redaction
  - focused_entry : returns foreground window metadata + focused element protected flag
  - bg_uia_action : STA-isolated UIA Pattern execution without stealing focus

Also provides run_in_job() and run_dump_isolated() using pure ctypes kernel32
Job Objects (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE) so timed-out UIA calls and
any child/grandchild processes they spawned are terminated cleanly.
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TIMEOUT_MS = 3500
MIN_TIMEOUT_MS = 500
MAX_TIMEOUT_MS = 15000

JobObjectExtendedLimitInformation = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
CREATE_NO_WINDOW = 0x08000000

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _configure_kernel32():
    try:
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
        ]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
    except Exception:
        pass


_configure_kernel32()


def clamp_timeout_ms(timeout_ms, default=DEFAULT_TIMEOUT_MS):
    try:
        val = int(timeout_ms) if timeout_ms is not None else int(default)
    except Exception:
        val = int(default)
    return max(MIN_TIMEOUT_MS, min(MAX_TIMEOUT_MS, val))


def _create_kill_on_close_job():
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("CreateJobObjectW failed: %d" % ctypes.GetLastError())
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        job,
        JobObjectExtendedLimitInformation,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        err = ctypes.GetLastError()
        kernel32.CloseHandle(job)
        raise OSError("SetInformationJobObject failed: %d" % err)
    return job


def _close_handle(h):
    if h:
        try:
            kernel32.CloseHandle(h)
        except Exception:
            pass


def _terminate_job(job, exit_code=1):
    if job:
        try:
            kernel32.TerminateJobObject(job, int(exit_code))
        except Exception:
            pass


def run_in_job(cmd, payload, timeout_ms=DEFAULT_TIMEOUT_MS, cwd=None, env=None):
    """Run subprocess inside a Windows Job Object with strict timeout cleanup.

    The parent assigns the child to the Job Object BEFORE writing the JSON
    payload line to stdin, so children waiting on stdin never spawn untracked
    grandchildren before entering the Job Object.
    """
    t_ms = clamp_timeout_ms(timeout_ms)
    job = None
    proc = None
    stdout_chunks = []
    stderr_chunks = []
    t_out = None
    t_err = None

    def _drain(stream, buf):
        try:
            data = stream.read()
            if data:
                buf.append(data)
        except Exception:
            pass

    try:
        job = _create_kill_on_close_job()
        child_env = os.environ.copy() if env is None else dict(env)
        child_env.setdefault("PYTHONIOENCODING", "utf-8")
        proc = subprocess.Popen(
            list(cmd),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=child_env,
            creationflags=CREATE_NO_WINDOW,
        )
        h_proc = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, proc.pid)
        if not h_proc:
            err = ctypes.GetLastError()
            proc.kill()
            proc.wait(timeout=2.0)
            return {"ok": False, "error": "open_process_failed", "winerr": err}
        try:
            assigned = kernel32.AssignProcessToJobObject(job, h_proc)
            assign_err = 0 if assigned else ctypes.GetLastError()
        finally:
            _close_handle(h_proc)

        if not assigned:
            proc.kill()
            proc.wait(timeout=2.0)
            return {"ok": False, "error": "assign_job_failed", "winerr": assign_err}

        t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
        t_out.start()
        t_err.start()

        req_bytes = (json.dumps(payload or {}, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            proc.stdin.write(req_bytes)
            proc.stdin.flush()
        except Exception:
            pass
        finally:
            try:
                proc.stdin.close()
            except Exception:
                pass

        try:
            rc = proc.wait(timeout=t_ms / 1000.0)
        except subprocess.TimeoutExpired:
            _terminate_job(job, 1)
            _close_handle(job)
            job = None
            try:
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            return {
                "ok": False,
                "error": "uia_timeout",
                "timeout_ms": t_ms,
                "pid": proc.pid,
            }

        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        raw_out = b"".join(stdout_chunks).decode("utf-8", errors="replace").strip()
        raw_err = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
        if not raw_out:
            return {
                "ok": False,
                "error": "uia_helper_empty_output",
                "returncode": rc,
                "stderr": raw_err[-500:],
            }
        # Parse last non-empty JSON line in case a library printed noise before output
        lines = [ln.strip() for ln in raw_out.splitlines() if ln.strip()]
        try:
            return json.loads(lines[-1])
        except Exception as e:
            return {
                "ok": False,
                "error": "uia_helper_bad_json",
                "detail": repr(e),
                "returncode": rc,
                "stdout": raw_out[-500:],
                "stderr": raw_err[-500:],
            }
    finally:
        if job is not None:
            _terminate_job(job, 1)
            _close_handle(job)
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except Exception:
                        pass
            if t_out is not None and t_out.is_alive():
                t_out.join(timeout=0.3)
            if t_err is not None and t_err.is_alive():
                t_err.join(timeout=0.3)


def run_dump_isolated(args, timeout_ms=DEFAULT_TIMEOUT_MS, python_exe=None):
    """Execute read-only UIA dump in an isolated Job Object subprocess."""
    t_ms = clamp_timeout_ms(timeout_ms)
    py = python_exe or sys.executable
    helper_path = os.path.abspath(__file__)
    payload = {"cmd": "dump", "args": dict(args or {})}
    res = run_in_job([py, helper_path, "--stdin"], payload, timeout_ms=t_ms, cwd=HERE)
    if isinstance(res, dict) and res.get("error") == "uia_timeout":
        res["hwnd"] = int((args or {}).get("hwnd") or 0)
    return res


def run_focused_entry_isolated(timeout_ms=DEFAULT_TIMEOUT_MS, python_exe=None):
    t_ms = clamp_timeout_ms(timeout_ms)
    py = python_exe or sys.executable
    helper_path = os.path.abspath(__file__)
    return run_in_job([py, helper_path, "--stdin"], {"cmd": "focused_entry", "args": {}}, timeout_ms=t_ms, cwd=HERE)


def run_bg_uia_action_isolated(args, timeout_ms=DEFAULT_TIMEOUT_MS, python_exe=None):
    """Execute background UIA Pattern action inside an isolated Job Object subprocess."""
    t_ms = clamp_timeout_ms(timeout_ms)
    py = python_exe or sys.executable
    helper_path = os.path.abspath(__file__)
    payload = {"cmd": "bg_uia_action", "args": dict(args or {})}
    res = run_in_job([py, helper_path, "--stdin"], payload, timeout_ms=t_ms, cwd=HERE)
    if isinstance(res, dict) and res.get("error") == "uia_timeout":
        res["hwnd"] = int((args or {}).get("hwnd") or 0)
    return res


# ---------------- Password redaction & read-only commands ----------------

def redact_item_if_password(item, is_password):
    """Pure helper: redact UIA item name/value when IsPassword is True."""
    out = dict(item)
    if is_password:
        out["protected"] = True
        out["n"] = "[PROTECTED]"
        out.pop("value", None)
    return out


def _is_password_element(elem):
    try:
        ei = getattr(elem, "element_info", None)
        if ei is None:
            return False
        raw = getattr(ei, "element", None)
        if raw is not None:
            try:
                if bool(raw.CurrentIsPassword):
                    return True
            except Exception:
                pass
        for attr in ("is_password", "IsPassword"):
            try:
                val = getattr(ei, attr, None)
                if callable(val):
                    val = val()
                if val is not None and bool(val):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _ensure_server_import():
    candidates = [
        os.environ.get("UIA_SERVER_DIR", "").strip(),
        HERE,
    ]
    for p in candidates:
        if p and os.path.isfile(os.path.join(p, "server.py")) and p not in sys.path:
            sys.path.insert(0, p)
    import server as srv
    return srv


def _clip(s, n):
    if not s:
        return ""
    s = str(s).replace("\u200b", "").replace("\ufeff", "").replace("\u200e", "")
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n] + "…"


def _cmd_dump(args):
    srv = _ensure_server_import()
    window = str(args.get("window") or "")
    hwnd = int(args.get("hwnd") or 0)
    max_per_type = int(args.get("max_per_type") or 12)
    max_nodes = int(args.get("max_nodes") or 120)
    find = str(args.get("find") or "")
    all_nodes = bool(args.get("all_nodes", False))
    json_out = bool(args.get("json_out", True))

    h = hwnd
    if not h and window:
        from pywinauto import Desktop
        for w in Desktop(backend="uia").windows():
            try:
                if window.lower() in (w.window_text() or "").lower():
                    h = int(w.handle)
                    break
            except Exception:
                continue
    if not h:
        return {"ok": False, "error": "window_not_found", "window": window, "hwnd": hwnd}

    t0 = time.perf_counter()
    root = srv._root(h)
    try:
        descendants = root.descendants()
    except Exception as e:
        return {"ok": False, "error": "descendants_failed", "detail": repr(e), "hwnd": h}
    total = len(descendants)
    items = []
    per = {}
    L1 = getattr(srv, "_L1", set())
    L2 = getattr(srv, "_L2", set())
    L3 = getattr(srv, "_L3", set())

    for c in descendants:
        try:
            ei = c.element_info
        except Exception:
            continue
        try:
            r = c.rectangle()
            x, y, w, h_px = r.left, r.top, r.width(), r.height()
        except Exception:
            continue
        try:
            ct = (ei.control_type or "").strip()
            name = ei.name or ""
            aid = ei.automation_id or ""
        except Exception:
            continue
        if not all_nodes:
            if ct not in L1 and ct not in L2 and ct not in L3:
                continue
            if w <= 0 or h_px <= 0:
                continue
            if not name and not aid:
                continue
            if ct == "Text" and len(name) > 120:
                continue
            cap = max_per_type if (ct in L1 or ct in L2) else max(6, max_per_type // 2)
            if per.get(ct, 0) >= cap:
                continue
            per[ct] = per.get(ct, 0) + 1
            name = _clip(name, 40 if ct in L1 else 34)
        try:
            enabled = bool(c.is_enabled())
        except Exception:
            enabled = True
        is_pwd = _is_password_element(c)
        it = {
            "t": ct, "n": name, "aid": aid,
            "enabled": enabled,
            "x": x, "y": y, "w": w, "h": h_px,
        }
        it = redact_item_if_password(it, is_pwd)
        items.append(it)
        if len(items) >= max_nodes:
            break

    items.sort(key=lambda it: (it["y"] // 12, it["x"]))
    for i, it in enumerate(items):
        it["i"] = i + 1

    ms = round((time.perf_counter() - t0) * 1000)
    truncated = len(items) >= max_nodes
    pool = len(items)
    if find:
        nf = find.lower()
        items = [it for it in items
                 if nf in (it.get("n") or "").lower() or nf in (it.get("aid") or "").lower()]

    keys = ("i", "t", "n", "aid", "enabled", "x", "y", "w", "h", "protected")
    slim = [{k: v for k, v in it.items() if k in keys} for it in items]
    out = {"ok": True, "hwnd": h, "total": total, "shown": len(slim), "ms": ms, "items": slim}
    if truncated:
        out["truncated"] = True
        out["maxNodes"] = max_nodes
    if find:
        out["find"] = find
        out["matched"] = len(slim)
        out["pool"] = pool
    if not json_out:
        lines = [f"[hwnd={h} total={total} shown={len(slim)} ms={ms}]"]
        for it in slim:
            flag = "" if it.get("enabled", True) else "  (禁用)"
            lines.append(f"[{it['i']}] {it['t']}  {it['n']}{flag}")
        out["text"] = "\n".join(lines)
    return out


def _cmd_focused_entry(_args):
    try:
        import privacy_guard
        fg = int(user32.GetForegroundWindow())
        info = privacy_guard.get_window_info(fg)
    except Exception:
        fg = int(user32.GetForegroundWindow())
        info = {"hwnd": fg, "title": "", "pid": 0, "process": "", "rect": [0, 0, 0, 0]}

    protected = False
    try:
        from pywinauto import Desktop
        focused = Desktop(backend="uia").get_focus() if hasattr(Desktop(backend="uia"), "get_focus") else None
        if focused is not None:
            protected = _is_password_element(focused)
    except Exception:
        protected = False

    return {
        "ok": True,
        "hwnd": int(info.get("hwnd") or 0),
        "title": info.get("title", ""),
        "pid": int(info.get("pid") or 0),
        "process": info.get("process", ""),
        "rect": info.get("rect", [0, 0, 0, 0]),
        "protected": bool(protected),
    }


COINIT_APARTMENTTHREADED = 0x2
GA_ROOT = 2

_UIA_PATTERN_IDS = {
    "invoke": 10000,
    "value": 10002,
    "expand": 10005,
    "collapse": 10005,
    "select": 10010,
    "toggle": 10015,
}

_UIA_CONTROL_TYPE_BY_NAME = {
    "button": 50000,
    "calendar": 50001,
    "checkbox": 50002,
    "combobox": 50003,
    "edit": 50004,
    "hyperlink": 50005,
    "image": 50006,
    "listitem": 50007,
    "list": 50008,
    "menu": 50009,
    "menubar": 50010,
    "menuitem": 50011,
    "progressbar": 50012,
    "radiobutton": 50013,
    "scrollbar": 50014,
    "slider": 50015,
    "spinner": 50016,
    "statusbar": 50017,
    "tab": 50018,
    "tabitem": 50019,
    "text": 50020,
    "toolbar": 50021,
    "tooltip": 50022,
    "tree": 50023,
    "treeitem": 50024,
    "custom": 50025,
    "group": 50026,
    "thumb": 50027,
    "datagrid": 50028,
    "dataitem": 50029,
    "document": 50030,
    "splitbutton": 50031,
    "window": 50032,
    "pane": 50033,
    "header": 50034,
    "headeritem": 50035,
    "table": 50036,
    "titlebar": 50037,
    "separator": 50038,
    "semanticzoom": 50039,
    "appbar": 50040,
}


def _run_in_sta(fn):
    """Execute fn on a dedicated STA thread using CoInitializeEx(COINIT_APARTMENTTHREADED)."""
    box = {}
    ole32 = ctypes.windll.ole32

    def _runner():
        hr = int(ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED))
        need_uninit = hr in (0, 1)
        try:
            box["result"] = fn()
        except Exception as exc:
            box["error"] = exc
        finally:
            if need_uninit:
                try:
                    ole32.CoUninitialize()
                except Exception:
                    pass

    th = threading.Thread(target=_runner, name="uia-helper-sta", daemon=True)
    th.start()
    th.join()
    if "error" in box:
        raise box["error"]
    return box.get("result")


def _get_typed_pattern(element, pattern_id, iface_attr, uia_cli=None):
    raw_pat = element.GetCurrentPattern(int(pattern_id))
    if not raw_pat:
        return None
    if uia_cli is not None and iface_attr and hasattr(raw_pat, "QueryInterface"):
        iface = getattr(uia_cli, iface_attr, None)
        if iface is not None:
            return raw_pat.QueryInterface(iface)
    return raw_pat


def _execute_uia_pattern(element, action="click", text=None, pattern=None, uia_cli=None):
    """Execute UIA Pattern on element without ever requesting keyboard focus."""
    if element is None:
        return {"ok": False, "error": "element_not_found"}

    act_low = str(action or "click").strip().lower()
    pat_low = str(pattern or "").strip().lower()
    if pat_low == "selectionitem":
        pat_low = "select"
    elif pat_low == "expandcollapse":
        pat_low = "expand"

    def _try_value():
        try:
            vp = _get_typed_pattern(
                element,
                getattr(uia_cli, "UIA_ValuePatternId", _UIA_PATTERN_IDS["value"]),
                "IUIAutomationValuePattern",
                uia_cli=uia_cli,
            )
            if vp is None:
                return None
            try:
                if bool(vp.CurrentIsReadOnly):
                    return {"ok": False, "error": "value_readonly"}
            except Exception:
                pass
            vp.SetValue("" if text is None else str(text))
            return {"ok": True, "pattern": "ValuePattern"}
        except Exception:
            return None

    def _try_invoke():
        try:
            ip = _get_typed_pattern(
                element,
                getattr(uia_cli, "UIA_InvokePatternId", _UIA_PATTERN_IDS["invoke"]),
                "IUIAutomationInvokePattern",
                uia_cli=uia_cli,
            )
            if ip is None:
                return None
            ip.Invoke()
            return {"ok": True, "pattern": "InvokePattern"}
        except Exception:
            return None

    def _try_toggle():
        try:
            tp = _get_typed_pattern(
                element,
                getattr(uia_cli, "UIA_TogglePatternId", _UIA_PATTERN_IDS["toggle"]),
                "IUIAutomationTogglePattern",
                uia_cli=uia_cli,
            )
            if tp is None:
                return None
            tp.Toggle()
            return {"ok": True, "pattern": "TogglePattern"}
        except Exception:
            return None

    def _try_select():
        try:
            sp = _get_typed_pattern(
                element,
                getattr(uia_cli, "UIA_SelectionItemPatternId", _UIA_PATTERN_IDS["select"]),
                "IUIAutomationSelectionItemPattern",
                uia_cli=uia_cli,
            )
            if sp is None:
                return None
            sp.Select()
            return {"ok": True, "pattern": "SelectionItemPattern"}
        except Exception:
            return None

    def _try_expand(mode="auto"):
        try:
            ep = _get_typed_pattern(
                element,
                getattr(uia_cli, "UIA_ExpandCollapsePatternId", _UIA_PATTERN_IDS["expand"]),
                "IUIAutomationExpandCollapsePattern",
                uia_cli=uia_cli,
            )
            if ep is None:
                return None
            expanded_val = getattr(uia_cli, "ExpandCollapseState_Expanded", 1)
            if mode == "collapse":
                ep.Collapse()
            elif mode == "expand":
                ep.Expand()
            else:
                try:
                    cur_state = int(ep.CurrentExpandCollapseState)
                except Exception:
                    cur_state = 0
                if cur_state == expanded_val:
                    ep.Collapse()
                else:
                    ep.Expand()
            return {"ok": True, "pattern": "ExpandCollapsePattern"}
        except Exception:
            return None

    if pat_low == "value" or (not pat_low and (act_low in ("set_value", "value", "text") or text is not None)):
        res = _try_value()
        return res if res is not None else {"ok": False, "error": "no_value_pattern"}

    if pat_low:
        dispatch_map = {
            "invoke": _try_invoke,
            "toggle": _try_toggle,
            "select": _try_select,
            "expand": lambda: _try_expand("collapse" if act_low == "collapse" else "expand"),
            "collapse": lambda: _try_expand("collapse"),
        }
        fn = dispatch_map.get(pat_low)
        if fn is None:
            return {"ok": False, "error": "unknown_pattern", "pattern": pat_low}
        res = fn()
        return res if res is not None else {"ok": False, "error": "no_actionable_pattern", "pattern": pat_low}

    if act_low == "collapse":
        res = _try_expand("collapse")
        return res if res is not None else {"ok": False, "error": "no_actionable_pattern"}
    if act_low == "expand":
        res = _try_expand("expand")
        return res if res is not None else {"ok": False, "error": "no_actionable_pattern"}
    if act_low == "toggle":
        res = _try_toggle()
        return res if res is not None else {"ok": False, "error": "no_actionable_pattern"}
    if act_low == "select":
        res = _try_select()
        return res if res is not None else {"ok": False, "error": "no_actionable_pattern"}

    for fn in (_try_invoke, _try_toggle, _try_select, lambda: _try_expand("auto")):
        res = fn()
        if res is not None:
            return res
    return {"ok": False, "error": "no_actionable_pattern"}


def _element_belongs_to_hwnd(el, root_pid, target_hwnd):
    try:
        el_pid = int(el.CurrentProcessId or 0)
    except Exception:
        el_pid = 0
    if root_pid and el_pid and el_pid != root_pid:
        return False
    try:
        el_hwnd = int(el.CurrentNativeWindowHandle or 0)
    except Exception:
        el_hwnd = 0
    if el_hwnd:
        if el_hwnd == target_hwnd:
            return True
        try:
            anc = int(user32.GetAncestor(wintypes.HWND(el_hwnd), GA_ROOT) or 0)
            if anc:
                return anc == target_hwnd
        except Exception:
            pass
    return bool(root_pid and el_pid == root_pid)


def _find_uia_target_element(auto, uia_cli, root_el, hwnd, args):
    name = args.get("name")
    automation_id = args.get("automation_id")
    control_type = args.get("control_type")
    conds = []
    if name is not None and str(name) != "":
        conds.append(auto.CreatePropertyCondition(uia_cli.UIA_NamePropertyId, str(name)))
    if automation_id is not None and str(automation_id) != "":
        conds.append(auto.CreatePropertyCondition(uia_cli.UIA_AutomationIdPropertyId, str(automation_id)))
    if control_type is not None and str(control_type).strip() != "":
        ct_id = _UIA_CONTROL_TYPE_BY_NAME.get(str(control_type).strip().lower())
        if ct_id is not None:
            conds.append(auto.CreatePropertyCondition(uia_cli.UIA_ControlTypePropertyId, int(ct_id)))

    if conds:
        cond = conds[0]
        for extra in conds[1:]:
            cond = auto.CreateAndCondition(cond, extra)
        found = root_el.FindFirst(uia_cli.TreeScope_Subtree, cond)
        return found if found else None

    raw_x = args.get("x")
    raw_y = args.get("y")
    if raw_x is not None and raw_y is not None:
        ix, iy = int(raw_x), int(raw_y)
        try:
            root_pid = int(root_el.CurrentProcessId or 0)
        except Exception:
            root_pid = 0
        try:
            el = auto.ElementFromPoint(wintypes.POINT(ix, iy))
            if el and _element_belongs_to_hwnd(el, root_pid, int(hwnd)):
                return el
        except Exception:
            pass

        # Fallback for occluded background windows: pick smallest bounding rect containing (x, y)
        try:
            arr = root_el.FindAll(uia_cli.TreeScope_Subtree, auto.CreateTrueCondition())
        except Exception:
            return None
        if not arr:
            return None
        best = None
        best_area = None
        count = int(getattr(arr, "Length", 0) or 0)
        for i in range(count):
            try:
                cand = arr.GetElement(i)
                try:
                    if bool(cand.CurrentIsOffscreen):
                        continue
                except Exception:
                    pass
                rect = cand.CurrentBoundingRectangle
                l, t, r, b = int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
                w, h = r - l, b - t
                if w <= 0 or h <= 0:
                    continue
                if l <= ix < r and t <= iy < b:
                    area = w * h
                    if best_area is None or area < best_area:
                        best_area = area
                        best = cand
            except Exception:
                continue
        return best

    return root_el


def _cmd_bg_uia_action(args):
    hwnd = int((args or {}).get("hwnd") or 0)
    fg_before = int(user32.GetForegroundWindow() or 0)
    res = None
    try:
        if not hwnd:
            res = {"ok": False, "error": "need_hwnd"}
        else:
            def _work():
                import comtypes.client
                from comtypes.gen import UIAutomationClient as uia_cli

                auto = comtypes.client.CreateObject(
                    uia_cli.CUIAutomation, interface=uia_cli.IUIAutomation
                )
                root_el = auto.ElementFromHandle(wintypes.HWND(hwnd))
                if not root_el:
                    return {"ok": False, "error": "window_not_found"}
                target_el = _find_uia_target_element(auto, uia_cli, root_el, hwnd, args or {})
                if target_el is None:
                    return {"ok": False, "error": "element_not_found"}
                return _execute_uia_pattern(
                    target_el,
                    action=(args or {}).get("action", "click"),
                    text=(args or {}).get("text"),
                    pattern=(args or {}).get("pattern"),
                    uia_cli=uia_cli,
                )

            res = _run_in_sta(_work)
            if not isinstance(res, dict):
                res = {"ok": False, "error": "uia_action_failed"}
    except Exception as exc:
        res = {"ok": False, "error": "uia_action_failed", "detail": repr(exc)}
    finally:
        fg_after = int(user32.GetForegroundWindow() or 0)

    out = dict(res)
    out["hwnd"] = hwnd
    out["fg_before"] = fg_before
    out["fg_after"] = fg_after
    out["fg_unchanged"] = (fg_before == fg_after)
    return out


def _handle_request(req):
    cmd = str((req or {}).get("cmd") or "").strip().lower()
    args = (req or {}).get("args") or {}
    if cmd == "dump":
        return _cmd_dump(args)
    if cmd == "focused_entry":
        return _cmd_focused_entry(args)
    if cmd == "bg_uia_action":
        return _cmd_bg_uia_action(args)
    return {"ok": False, "error": "unknown_cmd", "cmd": cmd}


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "--stdin":
        line = sys.stdin.readline()
        if not line:
            print(json.dumps({"ok": False, "error": "empty_stdin"}, ensure_ascii=False))
            return 1
        req = json.loads(line)
        res = _handle_request(req)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args_list and args_list[0] == "focused_entry":
        res = _cmd_focused_entry({})
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args_list and args_list[0] == "dump":
        hwnd = 0
        for i, tok in enumerate(args_list[1:], 1):
            if tok == "--hwnd" and i + 1 < len(args_list):
                hwnd = int(args_list[i + 1])
        res = _cmd_dump({"hwnd": hwnd, "json_out": True})
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    print(json.dumps({"ok": False, "error": "usage: uia_helper.py [--stdin | dump --hwnd N | focused_entry]"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
