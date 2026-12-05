"""Re-cut the clips waiting on Your Desk so each one runs 61 s or more (his ask 2026-12-05:
"can you re run my current clips so they can be over the 61 seconds").

Each clip keeps its moment: the stretch of the full video it came from is widened evenly around it to about
64 s (whole transcript lines when the old job still has them) and sent through OpenShorts again as one
clip, exactly like the clipper's own widening (process_video.py widen_times + recut). With the reactor, he
is put back on. The new clip replaces the old file under the SAME name, so the card keeps its caption,
hashtags, time and places. Nothing is approved or posted. The old clip is kept in
~/stratus-media/backups/rerun61/.

Skipped, and said plainly: clips already 61 s or more, "Hide the streamer" clips (a re-cut would use the
video before the streamer was hidden), clips whose source video is gone, and sources shorter than 61 s.

Usage on the Mac:
  /usr/bin/python3 -I ~/stratus-media/tools/rewiden_desk.py --look     # plan only: no engine, nothing changed
  /usr/bin/python3 -I ~/stratus-media/tools/rewiden_desk.py            # re-cut, one clip at a time
  add --only "FOLDER/clip1.mp4" (repeatable) to do just those cards.
Ends with a RESULT line. Never prints keys.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

HOME = os.path.expanduser("~")
PV_PATH = os.path.join(HOME, "openshorts", "autopilot", "process_video.py")
DASH = "http://127.0.0.1:5190"
CLIPS_READY = os.path.join(HOME, "Movies", "Clips Ready")
BACKUP = os.path.join(HOME, "stratus-media", "backups", "rerun61")
LOG = os.path.join(HOME, "openshorts", "autopilot.log")
MORNING_STOP = os.path.join(HOME, "openshorts", "autopilot", "morning_stop.sh")
NIGHT_RUN = "night_run.sh"


def load_pv(path=PV_PATH):
    spec = importlib.util.spec_from_file_location("pv", path)
    pv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pv)
    if not hasattr(pv, "widen_times"):
        raise SystemExit("RESULT: not started, the clipper on this Mac is older than the 61-second update")
    pv.progress = lambda *a, **k: None      # the dashboard's clipping bar is for real clip runs, not this
    return pv


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def get_state(url=DASH):
    with urllib.request.urlopen(url + "/api/state", timeout=30) as r:
        return json.loads(r.read())


def night_run_busy():
    r = subprocess.run(["/usr/bin/pgrep", "-f", NIGHT_RUN], capture_output=True, text=True)
    return r.returncode == 0 and bool(r.stdout.strip())


def md_times(folder, n):
    """(start, end) of clip n in the full video, from the clips.md table, or None."""
    try:
        text = open(os.path.join(folder, "clips.md"), encoding="utf-8").read()
    except OSError:
        return None
    m = re.search(r"^\|\s*%d\b[^|]*\|\s*(\d+):([\d.]+)\s*[–-]\s*(\d+):([\d.]+)\s*\|" % n, text, re.M)
    if not m:
        return None
    return int(m.group(1)) * 60 + float(m.group(2)), int(m.group(3)) * 60 + float(m.group(4))


def reactor_of(pv, folder, n, clip):
    """The reactor character on clip n, from clips.json (newer runs) or the clipper's log, or None."""
    if clip.get("reactor"):
        return str(clip["reactor"])
    name = os.path.basename(folder)
    base = re.sub(r" \d{4}-\d\d-\d\d \d{4}$", "", name)
    found = None
    try:
        with open(LOG, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.search(r"REACTOR: (\S+) added to clip %d: (.+)$" % n, line)
                if m and pv.safe_name(m.group(2).strip()) in (name, base):
                    found = m.group(1)
    except OSError:
        pass
    return found


def plan_card(pv, card):
    """What would be done for one desk card. Returns a dict; "skip" holds the plain reason when it can't be done."""
    cid = card["id"]
    folder = os.path.join(CLIPS_READY, os.path.dirname(cid))
    path = os.path.join(CLIPS_READY, cid)
    p = {"id": cid, "folder": folder, "path": path, "skip": None}
    m = re.fullmatch(r"clip(\d+)\.mp4", os.path.basename(cid))
    if not m or not os.path.isfile(path):
        p["skip"] = "not a clipper clip in Clips Ready"
        return p
    n = p["n"] = int(m.group(1))
    p["now"] = pv.media_seconds(path) or 0.0
    if p["now"] >= pv.CLIP_MIN:
        p["skip"] = "already %.0f s" % p["now"]
        return p
    if os.path.exists(os.path.join(folder, "hidden.txt")):
        p["skip"] = "\"Hide the streamer\" clip: a re-cut would use the video before the streamer was hidden"
        return p
    try:
        d = json.load(open(os.path.join(folder, "clips.json"), encoding="utf-8"))
        clip = d["clips"][n - 1]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        p["skip"] = "its clips.json is missing, so where the moment is isn't known"
        return p
    p["job"], p["source"], p["clip"] = d.get("job_id"), str(d.get("source") or ""), clip
    t = md_times(folder, n) or (float(clip.get("start") or 0), float(clip.get("end") or 0))
    p["s0"], p["e0"] = t
    p["reactor"] = reactor_of(pv, folder, n, clip)
    is_url = p["source"].startswith(("http://", "https://"))
    src = pv.job_source(p["job"], p["source"]) if p["job"] else None
    total = pv.media_seconds(src) if src else None
    if src and total and total + 1 < p["e0"]:
        src, total = None, None          # the job's own copy is only a part of the video: get the whole one
    p["src"], p["total"], p["download"] = src, total, False
    if not src:
        if is_url:
            p["download"] = True
        else:
            p["skip"] = "its source video is gone from this Mac"
            return p
    p["segs"] = pv.job_transcript(p["job"]) if p["job"] else []
    if total:
        s, e = pv.widen_times(p["segs"], p["s0"], p["e0"], pv.WIDEN_TO, total)
        if e - s < pv.CLIP_MIN:
            p["skip"] = "its source video is only %.0f s long" % total
            return p
        p["s"], p["e"] = s, e
    return p


def engine_up(pv):
    try:
        pv.Api("").call("GET", "/health/ready")
        return True
    except Exception:       # noqa: BLE001 - not up yet
        return False


def start_engine(pv):
    """Start Docker hidden and OpenShorts the way the night run does. Returns True when it is ready."""
    subprocess.run(["open", "-g", "-j", "-a", "Docker"])
    for _ in range(60):
        if subprocess.run([pv.DOCKER, "info"], capture_output=True).returncode == 0:
            break
        time.sleep(5)
    subprocess.run(["/bin/sh", "-c", "find '%s/output' -maxdepth 2 -name .resume.json -delete" % pv.REPO])
    subprocess.run([pv.DOCKER, "compose", "up", "-d"], cwd=pv.REPO, capture_output=True)
    for _ in range(60):
        if engine_up(pv):
            return True
        time.sleep(5)
    return False


def finish(pv, p, new, work):
    """The finished new clip (reactor back on, when he had one) as a file in work/. Returns its path."""
    cjob = new["_job"]
    clip_file = os.path.basename((new.get("video_url") or "").split("?")[0])
    src = os.path.join(pv.REPO, "output", cjob, clip_file)
    if not os.path.isfile(src):
        raise RuntimeError("the re-cut clip file is missing")
    out = os.path.join(work, "new.mp4")
    if p.get("reactor"):
        bottom = pv.caption_bottom(p["reactor"])
        scale = pv.caption_scale(p["reactor"]) if bottom else None
        base = src
        try:
            if bottom:
                base = pv.raise_captions(cjob, clip_file, bottom, p["n"], scale)
            if not pv.reactor_render(p["reactor"], base, out, os.path.basename(p["folder"]), pv.speech_end(cjob, clip_file)):
                raise RuntimeError("the reactor couldn't be put back on")
        finally:
            pv.drop_raised(cjob, p["n"])
    else:
        shutil.copy2(src, out)
    try:
        pv.thumbnail(src, cjob, clip_file, os.path.join(work, "new.jpg"))
    except Exception as e:      # noqa: BLE001 - the old picture stays
        say("thumbnail failed:", str(e)[:120])
    return out


def replace(pv, p, new, work, made):
    """Old clip (and picture) to the backup folder, the new one in its place under the same name."""
    keep = os.path.join(BACKUP, os.path.basename(p["folder"]))
    os.makedirs(keep, exist_ok=True)
    jpg = os.path.splitext(p["path"])[0] + ".jpg"
    shutil.copy2(p["path"], os.path.join(keep, os.path.basename(p["path"])))
    if os.path.exists(jpg):
        shutil.copy2(jpg, os.path.join(keep, os.path.basename(jpg)))
    tmp = p["path"] + ".part"
    shutil.copy2(made, tmp)
    os.replace(tmp, p["path"])
    if os.path.exists(os.path.join(work, "new.jpg")):
        shutil.copy2(os.path.join(work, "new.jpg"), jpg)
    # clips.json: the new times, the moment it came from, the reactor
    path = os.path.join(p["folder"], "clips.json")
    try:
        d = json.load(open(path, encoding="utf-8"))
        old = d["clips"][p["n"] - 1]
        for k in ("big_moment", "predicted_score", "whole_point"):
            if old.get(k) is not None:
                new[k] = old[k]
        new["rerun61"] = {"was": [p["s0"], p["e0"]], "at": time.strftime("%Y-%m-%dT%H:%M")}
        if p.get("reactor"):
            new["reactor"] = p["reactor"]
        d["clips"][p["n"] - 1] = new
        with open(path + ".part", "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1, ensure_ascii=False)
        os.replace(path + ".part", path)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        say("clips.json not updated:", e)


def main():
    look = "--look" in sys.argv
    only = [sys.argv[i + 1] for i, a in enumerate(sys.argv[:-1]) if a == "--only"]
    pv = load_pv(PV_PATH)
    st = get_state(DASH)
    gate = st.get("gate") or {}
    cards = [c for c in st.get("clips_waiting") or [] if c.get("status") in ("new", "ready") and (not only or c["id"] in only)]
    say("%d card(s) waiting on Your Desk%s" % (len(cards), " (look only)" if look else ""))
    plans = [plan_card(pv, c) for c in cards]
    for p in plans:
        if p["skip"]:
            say("PLAN %s: skip, %s" % (p["id"], p["skip"]))
        else:
            where = "download the video again" if p["download"] else "full video on this Mac (%.0f s)" % (p["total"] or 0)
            win = (" -> %s-%s (%.0f s)" % (pv.fmt_t(p["s"]), pv.fmt_t(p["e"]), p["e"] - p["s"])) if p.get("s") is not None else " -> worked out after the download"
            say("PLAN %s: now %.1f s, moment %s-%s%s, %s%s" % (p["id"], p["now"], pv.fmt_t(p["s0"]), pv.fmt_t(p["e0"]), win, where,
                                                          (", reactor " + p["reactor"]) if p.get("reactor") else ""))
    todo = [p for p in plans if not p["skip"]]
    if look:
        print("RESULT: look only, %d to re-cut, %d skipped" % (len(todo), len(plans) - len(todo)), flush=True)
        return
    if not todo:
        print("RESULT: nothing to re-cut", flush=True)
        return
    if gate.get("open") is False:
        print("RESULT: not started, clipping is CLOSED on the dashboard (he is trading)", flush=True)
        return
    for _ in range(30):
        if not night_run_busy():
            break
        say("a clipping run is going, waiting for it to finish")
        time.sleep(60)
    if night_run_busy():
        print("RESULT: not started, a clipping run is still going after 30 minutes", flush=True)
        return
    started = False
    if not engine_up(pv):
        say("starting OpenShorts (hidden)")
        if not start_engine(pv):
            print("RESULT: not started, OpenShorts did not start", flush=True)
            return
        started = True
    api = pv.Api(pv.read_key())
    done, kept = [], []
    try:
        for p in todo:
            work = os.path.join(pv.HIDE_WORK, "rerun61" + time.strftime("_%H%M%S"))
            os.makedirs(work, exist_ok=True)
            try:
                if p["download"]:
                    say("%s: downloading the video again" % p["id"])
                    p["src"], _title = pv.fetch_link_for_hiding(p["source"], work)
                    p["total"] = pv.media_seconds(p["src"])
                    s, e = pv.widen_times(p["segs"], p["s0"], p["e0"], pv.WIDEN_TO, p["total"])
                    if e - s < pv.CLIP_MIN:
                        kept.append((p["id"], "its source video is only %.0f s long" % (p["total"] or 0)))
                        continue
                    p["s"], p["e"] = s, e
                say("%s: re-cutting %s-%s (%.0f s)" % (p["id"], pv.fmt_t(p["s"]), pv.fmt_t(p["e"]), p["e"] - p["s"]))
                new, _lost = pv.recut(api, p["src"], p["s"], p["e"], pv.CLIP_MAX)
                got = float(new["end"]) - float(new["start"])
                covers = min(new["end"], p["e0"]) - max(new["start"], p["s0"]) >= 0.8 * (p["e0"] - p["s0"])
                if got < pv.CLIP_MIN or not covers:
                    kept.append((p["id"], "the re-cut came back %.0f s%s, old clip kept" % (got, "" if covers else " and missed the moment")))
                    continue
                made = finish(pv, p, new, work)
                secs = pv.media_seconds(made) or 0.0
                if secs < pv.CLIP_MIN:
                    kept.append((p["id"], "the finished clip is %.0f s, old clip kept" % secs))
                    continue
                replace(pv, p, new, work, made)
                done.append((p["id"], p["now"], secs))
                say("%s: done, %.1f s -> %.1f s" % (p["id"], p["now"], secs))
            except Exception as ex:     # noqa: BLE001 - one clip's trouble never stops the others
                kept.append((p["id"], "couldn't re-cut (%s), old clip kept" % str(ex)[:160]))
                say("%s: failed: %s" % (p["id"], str(ex)[:300]))
            finally:
                shutil.rmtree(work, ignore_errors=True)
    finally:
        if started and not night_run_busy() and os.path.exists(MORNING_STOP):
            say("stopping OpenShorts again")
            subprocess.run(["/bin/bash", MORNING_STOP], capture_output=True, timeout=300)
    for cid, a, b in done:
        say("DONE %s: %.1f s -> %.1f s" % (cid, a, b))
    for cid, why in kept + [(p["id"], p["skip"]) for p in plans if p["skip"]]:
        say("NOT DONE %s: %s" % (cid, why))
    print("RESULT: %d re-cut to 61 s or more, %d not" % (len(done), len(plans) - len(done)), flush=True)


if __name__ == "__main__":
    main()
