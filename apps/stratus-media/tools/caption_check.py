#!/usr/bin/env python3
"""Look at the Caption Writer on the Mac without changing anything.

Prints what the dashboard shows for the Caption Writer, its open and past alerts, the cards on
Your Desk and the caption lines of the dashboard log. No key and no config content is printed.

With --try it also sends ONE caption request the way the dashboard does (same prompt, model and
headers) for the cards on the desk and prints only what came back. It writes nothing to the
dashboard, so no card changes.

Usage: caption_check.py [--try] [PORT]
"""
import ast
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

HOME = os.path.expanduser("~")
APP = os.path.join(HOME, "stratus-media", "server.py")
DATA = os.environ.get("STRATUS_DATA_DIR", os.path.join(HOME, "Library", "Application Support", "StratusMedia"))
LOG = os.path.join(HOME, "Library", "Logs", "StratusMedia.log")
URL = os.environ.get("STRATUS_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")
HIDE = re.compile(r"sk-[A-Za-z0-9_\-]{6,}")


def clean(text):
    return HIDE.sub("sk-(hidden)", str(text))


def get_state(port):
    with urllib.request.urlopen("http://127.0.0.1:{}/api/state".format(port), timeout=60) as r:
        return json.loads(r.read())


def show_state(state):
    w = next((x for x in state.get("workers", []) if x.get("id") == "captions"), {})
    print("CAPTION WRITER NOW:", w.get("status"), "|", w.get("doing"))
    print("model:", state.get("chat_model"), "| choices:", state.get("models"),
          "| Claude key saved:", "yes" if (state.get("settings") or {}).get("has_anthropic_key") else "NO")
    for name, key in (("OPEN ALERTS", "errors"), ("PAST ALERTS", "past_errors")):
        rows = state.get(key) or []
        if key == "past_errors":
            rows = [e for e in rows if e.get("worker") == "Caption Writer"
                    or str(e.get("key", "")).startswith(("captions:", "claude:"))]
        print("{}: {}".format(name, len(rows)))
        for e in rows:
            print("  -", e.get("worker"), "|", e.get("title"), "|", clean(e.get("what"))[:220], "| key", e.get("key"),
                  "| first", e.get("time"), "| last", e.get("last"), "| times", e.get("count"))
    cards = state.get("clips_waiting") or []
    print("CARDS ON YOUR DESK:", len(cards), "| need captions:", sum(1 for c in cards if c.get("status") == "new"))
    for c in cards:
        print("  -", c.get("status"), "|", c.get("id"), "| caption", len(c.get("caption") or ""), "chars | tags",
              len(c.get("hashtags") or ""), "chars |", c.get("platforms"), "|", c.get("time"),
              "| notes", len(c.get("notes") or ""), "chars")
    return cards


def show_log():
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()[-4000:]
    except OSError as exc:
        print("LOG: could not read ({})".format(exc))
        return
    keep, until = [], -1
    for i, line in enumerate(lines):
        if re.search(r"caption|claude|anthropic", line, re.I):
            keep.append(line)
        elif "Traceback" in line:
            until = i + 14
            keep.append(line)
        elif i <= until:
            keep.append(line)
    print("LOG ({} lines read, {} about captions, Claude or a crash; last 50 shown):".format(len(lines), len(keep)))
    for line in keep[-50:]:
        print("  |", clean(line)[:260])


def caption_prompt():
    with open(APP, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "CAPTION_PROMPT" for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit("TRY: could not find the caption prompt in the dashboard code.")


def try_once(state, cards):
    try:
        with open(os.path.join(DATA, "secrets.json"), "r", encoding="utf-8") as fh:
            key = json.load(fh).get("anthropic_key") or ""
    except (OSError, ValueError):
        key = ""
    if not key:
        print("TRY: no Claude key is saved, so nothing was sent.")
        return
    print("TRY: key has spaces or line breaks around it:", "YES" if key != key.strip() else "no")
    todo = [c for c in cards if c.get("status") == "new"][:6]
    stand_in = not todo
    if stand_in:
        todo = cards[:2]
    if not todo:
        print("TRY: no cards on the desk to write for, so nothing was sent.")
        return
    listing = "\n\n".join("id: {}\nsource video: {}\nnotes: {}".format(
        c["id"], c.get("source"), (c.get("notes") or "(no notes)")[:1200]) for c in todo)
    earliest = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    body = {"max_tokens": 4000, "model": state.get("chat_model"),
            "messages": [{"role": "user", "content": caption_prompt().format(earliest=earliest, clips=listing)}]}
    print("TRY: asking for {} card(s){} with model {}".format(
        len(todo), " (already captioned ones, only as a stand-in)" if stand_in else "", body["model"]))
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    resp = None
    for attempt, payload, beta in ((1, dict(body, fallbacks="default"), "server-side-fallback-2026-07-01"), (2, body, None)):
        h = dict(headers)
        if beta:
            h["anthropic-beta"] = beta
        req = urllib.request.Request(URL, data=json.dumps(payload).encode("utf-8"), headers=h, method="POST")
        began = time.time()
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                resp = json.loads(r.read().decode("utf-8"))
            print("TRY: attempt {} answered in {:.0f} s".format(attempt, time.time() - began))
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            print("TRY: attempt {} refused with error {} after {:.0f} s: {}".format(
                attempt, exc.code, time.time() - began, clean(detail)[:400]))
            if exc.code == 400 and attempt == 1 and ("fallback" in detail or "beta" in detail):
                continue
            return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print("TRY: attempt {} could not reach Claude after {:.0f} s: {}".format(attempt, time.time() - began, exc))
            return
    if resp is None:
        return
    blocks = resp.get("content") or []
    raw = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
    use = resp.get("usage") or {}
    print("TRY: served by", resp.get("model"), "| stopped because:", resp.get("stop_reason"), "| tokens in",
          use.get("input_tokens"), "out", use.get("output_tokens"), "of 4000 | parts:", [b.get("type") for b in blocks],
          "| text", len(raw), "chars")
    m = re.search(r"\[.*\]", raw, re.S)
    try:
        items = json.loads(m.group(0)) if m else []
    except ValueError as exc:
        items = []
        print("TRY: the answer is not readable as a list:", exc)
    good = [it for it in items if isinstance(it, dict)] if isinstance(items, list) else []
    ids = {c["id"] for c in todo}
    print("TRY: list found:", bool(m), "| entries:", len(items) if isinstance(items, list) else "not a list",
          "| entries that are cards:", len(good), "| ids that match the desk:", sum(1 for it in good if it.get("id") in ids),
          "of", len(todo))
    print("TRY: answer starts:", clean(raw)[:160].replace("\n", " "))
    print("TRY: answer ends:", clean(raw)[-160:].replace("\n", " "))
    for it in good[:6]:
        print("  -", it.get("id"), "| caption", len(str(it.get("caption") or "")), "chars | tags",
              it.get("hashtags"), "|", it.get("platforms"), "|", it.get("time"))


def main():
    args = [a for a in sys.argv[1:] if a != "--try"]
    port = args[0] if args else "5190"
    try:
        state = get_state(port)
    except OSError as exc:
        raise SystemExit("NOT DONE: the dashboard is not answering ({}).".format(exc))
    cards = show_state(state)
    show_log()
    if "--try" in sys.argv[1:]:
        try_once(state, cards)
    print("RESULT: looked only, nothing was changed")


if __name__ == "__main__":
    main()
