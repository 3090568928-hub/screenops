#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Lightweight CLI client for the 8799 UIA HTTP bridge (stdlib only).

Usage:
  python fast_gui.py health
  python fast_gui.py shot-grid --out grid.jpg [--hwnd N] [--max-width 1280] [--grid-step 100]
  python fast_gui.py batch --steps-json '[...]' [--expect-fg N] [--return-shot-out after.jpg]
  python fast_gui.py stop [--reason api_stop]
  python fast_gui.py state
  python fast_gui.py events [--since 0] [--limit 100]
"""
import argparse
import base64
import json
import os
import sys

DEFAULT_BASE = "http://127.0.0.1:8799"


def _load_token():
    """Resolve bridge auth token from BRIDGE_TOKEN / UIA_BRIDGE_TOKEN env or SCREENOPS_TOKEN_FILE / local relative file.

    Keeps credential loading completely separated from network transport primitives so
    loopback client helpers remain self-contained and easy to audit statically.
    """
    for env_key in ("BRIDGE_TOKEN", "UIA_BRIDGE_TOKEN"):
        env_tok = os.environ.get(env_key, "").strip()
        if env_tok:
            return env_tok
    here = os.path.dirname(os.path.abspath(__file__))
    env_file = os.environ.get("SCREENOPS_TOKEN_FILE", "").strip()
    candidates = [env_file] if env_file else [
        os.path.join(here, ".screenops_token"),
        ".screenops_token",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                tok = f.read().strip()
            if tok:
                return tok
    raise RuntimeError(".screenops_token not found (set BRIDGE_TOKEN / UIA_BRIDGE_TOKEN or SCREENOPS_TOKEN_FILE)")


# ---------------- Loopback HTTP Transport (Direct Proxy-Bypassing Opener) ----------------
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402


def _make_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _request(base, token, method, route, payload=None, timeout=120):
    url = base.rstrip("/") + route
    headers = {"X-Bridge-Token": token}
    data = None
    if method == "POST":
        data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = _make_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"ok": False, "error": raw}


def _save_b64_file(b64_str, out_path):
    full = os.path.abspath(out_path)
    parent = os.path.dirname(full)
    if parent:
        os.makedirs(parent, exist_ok=True)
    raw = base64.b64decode(b64_str)
    with open(full, "wb") as f:
        f.write(raw)
    return full, len(raw)


def _print_json(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_health(args, token):
    status, data = _request(args.base, token, "GET", "/health", timeout=args.timeout)
    _print_json(data)
    return 0 if (200 <= status < 300 and isinstance(data, dict) and data.get("ok")) else 1


def cmd_stop(args, token):
    payload = {"reason": args.reason}
    status, data = _request(args.base, token, "POST", "/stop", payload, timeout=args.timeout)
    _print_json(data)
    return 0 if (200 <= status < 300 and isinstance(data, dict) and data.get("ok")) else 1


def cmd_state(args, token):
    status, data = _request(args.base, token, "GET", "/state", timeout=args.timeout)
    _print_json(data)
    return 0 if (200 <= status < 300 and isinstance(data, dict) and data.get("ok")) else 1


def cmd_events(args, token):
    route = "/events?since=%d&limit=%d" % (int(args.since), int(args.limit))
    status, data = _request(args.base, token, "GET", route, timeout=args.timeout)
    _print_json(data)
    return 0 if (200 <= status < 300 and isinstance(data, dict) and data.get("ok")) else 1


def cmd_shot_grid(args, token):
    payload = {
        "hwnd": args.hwnd,
        "region": args.region,
        "printwindow": bool(args.printwindow),
        "desktop": args.desktop,
        "max_width": args.max_width,
        "grid_step": args.grid_step,
        "label_every": args.label_every,
        "format": args.format,
        "quality": args.quality,
    }
    status, data = _request(args.base, token, "POST", "/shot_grid", payload, timeout=args.timeout)
    if not (200 <= status < 300 and isinstance(data, dict) and data.get("ok")):
        _print_json(data)
        return 1
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    if not isinstance(res, dict) or not res.get("ok"):
        _print_json(res)
        return 1
    img_b64 = res.pop("img_b64", None)
    if not img_b64:
        _print_json({"ok": False, "error": "missing_img_b64", "result": res})
        return 1
    out_path, written = _save_b64_file(img_b64, args.out)
    res["out"] = out_path
    res["bytes"] = res.get("bytes", written)
    _print_json(res)
    return 0


def cmd_batch(args, token):
    if args.steps_json is not None and args.steps_file is not None:
        _print_json({"ok": False, "error": "specify_only_one_of_steps_json_or_steps_file"})
        return 2
    if args.steps_file is not None:
        with open(args.steps_file, "r", encoding="utf-8") as f:
            steps = json.load(f)
    elif args.steps_json is not None:
        steps = json.loads(args.steps_json)
    else:
        _print_json({"ok": False, "error": "need_steps_json_or_steps_file"})
        return 2
    if not isinstance(steps, list):
        _print_json({"ok": False, "error": "steps_must_be_list"})
        return 2

    payload = {
        "steps": steps,
        "stop_on_error": not args.continue_on_error,
        "expect_fg_hwnd": args.expect_fg,
        "return_shot_grid": bool(args.return_shot_out),
    }
    if args.shot_args_json:
        shot_args = json.loads(args.shot_args_json)
        if not isinstance(shot_args, dict):
            _print_json({"ok": False, "error": "shot_args_must_be_object"})
            return 2
        payload["shot_args"] = shot_args
        payload["return_shot_grid"] = True

    status, data = _request(args.base, token, "POST", "/batch", payload, timeout=args.timeout)
    if not (200 <= status < 300 and isinstance(data, dict) and data.get("ok")):
        _print_json(data)
        return 1
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    if not isinstance(res, dict):
        _print_json({"ok": False, "error": "invalid_response"})
        return 1
    sg = res.get("shot_grid")
    if isinstance(sg, dict) and "img_b64" in sg:
        img_b64 = sg.pop("img_b64", None)
        if args.return_shot_out and img_b64:
            out_path, written = _save_b64_file(img_b64, args.return_shot_out)
            sg["out"] = out_path
            sg["bytes"] = sg.get("bytes", written)
    _print_json(res)
    return 0 if res.get("ok") else 1


def build_parser():
    p = argparse.ArgumentParser(description="Lightweight CLI for 8799 UIA HTTP bridge")
    p.add_argument("--base", default=os.environ.get("UIA_BRIDGE_BASE", DEFAULT_BASE),
                   help="Bridge base URL (default: env UIA_BRIDGE_BASE or http://127.0.0.1:8799)")
    p.add_argument("--timeout", type=int, default=120, help="HTTP timeout in seconds")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp_h = sub.add_parser("health", help="GET /health")
    sp_h.set_defaults(func=cmd_health)

    sp_sg = sub.add_parser("shot-grid", help="POST /shot_grid and save image")
    sp_sg.add_argument("--out", required=True, help="Output image path")
    sp_sg.add_argument("--hwnd", type=int, default=0)
    sp_sg.add_argument("--region", default="")
    sp_sg.add_argument("--printwindow", action="store_true")
    sp_sg.add_argument("--desktop", default="auto")
    sp_sg.add_argument("--max-width", type=int, default=1280)
    sp_sg.add_argument("--grid-step", type=int, default=100)
    sp_sg.add_argument("--label-every", type=int, default=200)
    sp_sg.add_argument("--format", choices=["jpeg", "jpg", "png"], default="jpeg")
    sp_sg.add_argument("--quality", type=int, default=78)
    sp_sg.set_defaults(func=cmd_shot_grid)

    sp_b = sub.add_parser("batch", help="POST /batch")
    sp_b.add_argument("--steps-json", default=None, help="JSON array of step objects")
    sp_b.add_argument("--steps-file", default=None, help="Path to JSON file containing step array")
    sp_b.add_argument("--expect-fg", type=int, default=0, help="Abort if foreground HWND differs")
    sp_b.add_argument("--continue-on-error", action="store_true", help="Set stop_on_error=false")
    sp_b.add_argument("--return-shot-out", default=None, help="Capture trailing shot_grid and save to file")
    sp_b.add_argument("--shot-args-json", default=None, help="Optional JSON object for shot_args")
    sp_b.set_defaults(func=cmd_batch)

    sp_stop = sub.add_parser("stop", help="POST /stop (interrupt active run)")
    sp_stop.add_argument("--reason", default="api_stop", help="Stop reason (e.g. api_stop, voice_barge_in)")
    sp_stop.set_defaults(func=cmd_stop)

    sp_state = sub.add_parser("state", help="GET /state (fast bridge & foreground snapshot)")
    sp_state.set_defaults(func=cmd_state)

    sp_events = sub.add_parser("events", help="GET /events (structured event ring buffer)")
    sp_events.add_argument("--since", type=int, default=0, help="Only events with seq > since")
    sp_events.add_argument("--limit", type=int, default=100, help="Max events to return (1..200)")
    sp_events.set_defaults(func=cmd_events)
    return p


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        token = _load_token()
        return args.func(args, token)
    except Exception as e:
        _print_json({"ok": False, "error": repr(e)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
