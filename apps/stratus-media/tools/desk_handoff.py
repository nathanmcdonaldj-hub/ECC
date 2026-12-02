#!/usr/bin/env python3
"""Put finished videos that are already in Clips Ready on Your Desk, ready for Mr. McDonald's OK.

Nothing is posted and nothing is approved: each card is only given its caption, hashtags, optional
YouTube title and the places it starts with (so a video that comes as an Instagram/TikTok copy and
a YouTube copy does not go out twice).

Usage: desk_handoff.py SPEC.json [PORT [TRIES]]
SPEC.json: {"cards": [{"id": "FOLDER/FILE.mp4", "caption": "...", "hashtags": "...",
                       "yt_title": "..." (optional), "platforms": ["instagram", "tiktok"]}]}
"""
import json
import sys
import time
import urllib.request


def main():
    with open(sys.argv[1], encoding="utf-8") as fh:
        want = json.load(fh)["cards"]
    base = "http://127.0.0.1:" + (sys.argv[2] if len(sys.argv) > 2 else "5190")
    tries = int(sys.argv[3]) if len(sys.argv) > 3 else 40

    def call(path, data=None):
        body = None if data is None else json.dumps(data).encode()
        req = urllib.request.Request(base + path, data=body, headers={"Content-Type": "application/json"},
                                     method="GET" if data is None else "POST")
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    def cards():
        state, found = call("/api/state"), {}
        for key, val in state.items():
            for c in val if isinstance(val, list) else []:
                if isinstance(c, dict) and c.get("id") in ids and "status" in c:
                    found[c["id"]] = (key, c)
        return state, found

    ids = [w["id"] for w in want]
    for _ in range(tries):                   # the dashboard looks for new files every little while
        state, found = cards()
        if len(found) == len(ids):
            break
        time.sleep(3)
    print("before:", {i: (k, c.get("status"), c.get("platforms")) for i, (k, c) in found.items()})
    missing = [i for i in ids if i not in found]
    if missing:
        raise SystemExit("NOT DONE: the dashboard has not picked up " + ", ".join(missing) + ". Nothing was set.")
    busy = [i for i, (_k, c) in found.items() if c.get("status") not in ("new", "ready")]
    if busy:
        raise SystemExit("NOT DONE: already approved or posted: " + ", ".join(busy) + ". Nothing was set.")
    for w in want:
        body = {"id": w["id"], "caption": w["caption"], "hashtags": w.get("hashtags", ""), "music": "none",
                "platforms": w["platforms"]}
        if w.get("yt_title"):
            body["yt_title"] = w["yt_title"]
        print("set:", w["id"], call("/api/set-caption", body))
    state, found = cards()
    for i, (k, c) in found.items():
        print("after:", k, "|", i, "|", c.get("status"), "|", c.get("platforms"), "|", c.get("music"), "|", c.get("yt_title"))
    wrong = [w["id"] for w in want if w["id"] not in found or found[w["id"]][1].get("status") != "ready"
             or found[w["id"]][1].get("platforms") != w["platforms"]]
    print("scheduled:", len(state.get("clips_scheduled", [])), "| posted:", len(state.get("posted", [])),
          "| errors:", len(state.get("errors", [])))
    print("RESULT:", "NOT DONE: check " + ", ".join(wrong) if wrong else "DONE: every card is ready with its own places, nothing posted")


if __name__ == "__main__":
    try:
        main()
    except OSError as e:
        raise SystemExit(f"NOT DONE: the dashboard is not answering ({e}). Nothing more was set.")
