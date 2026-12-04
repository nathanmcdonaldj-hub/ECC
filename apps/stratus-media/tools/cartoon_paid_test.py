#!/usr/bin/env python3
"""The real-money test of the Cartoon Studio that Mr. McDonald approved on 2026-12-03 ("Yes, test it with about $1").

It makes, with the dashboard's own code and his Higgsfield API key:
  - ONE picture in each of his 5 styles (5 paid jobs, about $0.094 each), the same scene every time
  - ONE 5-second moving clip from the Pixel Studio picture (1 paid job, about $0.26)
and then, for free, a 5-second sample video on the Mac (the clip + Google's narrator voice + big words) and a
side-by-side sheet (his 5 style pictures on top, the 5 new pictures below).

Hard limits: at most 6 paid jobs are ever sent (5 pictures + 1 clip), a job that fails is NOT sent again, and
a picture that is already in OUT_FOLDER is not made again, so running this twice does not pay twice.
Saving is switched off, so the dashboard's own state is never written. Keys are never printed.

Round 2 (--pictures-only --round 2): only the 5 pictures again, after the prompt fix, so at most 5 paid jobs
(about $0.47). It needs a NEW OUT_FOLDER, and its jobs carry new names so Higgsfield makes them fresh.

Usage: cartoon_paid_test.py OUT_FOLDER [--pictures-only] [--round N]
"""
import importlib.util
import json
import os
import subprocess
import sys
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STYLES = ("pixel", "clay", "vinyl", "plush", "8bit")
PICTURE = ("The host stands beside a whiteboard that shows three plain boxes joined by arrows, pointing at the "
           "middle box with one hand and smiling at the viewer.")
MOVE = "The host taps the middle box, nods, and the three boxes light up one after another."
SAY = "Here is how your Cartoon Studio turns one idea into a short video."
PAID = {"sent": 0}
ONLY = "--pictures-only" in sys.argv
ROUND = sys.argv[sys.argv.index("--round") + 1] if "--round" in sys.argv else "1"
LIMIT = 5 if ONLY else 6


def load():
    spec = importlib.util.spec_from_file_location("stratus_server", os.path.join(APP, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    srv.persist = lambda: None                    # the dashboard's saved state is never written
    srv.save_json = lambda *a, **k: None
    srv.notify_mac = lambda *a, **k: None
    srv.CONFIG = srv.load_config()
    srv.STATE = srv.blank_state()
    return srv


def paid(srv, endpoint, body, idem):
    """Send one paid job. Never more than 6 in one run, and never the same job twice."""
    if PAID["sent"] >= LIMIT:
        raise RuntimeError("limit of {} paid jobs reached".format(LIMIT))
    PAID["sent"] += 1
    return srv._hf_submit(endpoint, body, idem)


def wait(srv, jobs, what, secs=900):
    """jobs: {name: status_url}. Returns {name: result url or None}."""
    done, started = {}, time.time()
    while len(done) < len(jobs) and time.time() - started < secs:
        time.sleep(6)
        for name, url in jobs.items():
            if name in done:
                continue
            try:
                r = srv.hf_call("GET", url, timeout=30)
            except srv.HFError as exc:
                if exc.code in ("net", 429) or (isinstance(exc.code, int) and exc.code >= 500):
                    continue
                print("{} {}: status check failed (error {})".format(what, name, exc.code))
                done[name] = None
                continue
            st = r.get("status")
            if st == "completed":
                done[name] = ((r.get("images") or [{}])[0].get("url") if what == "PICTURE" else (r.get("video") or {}).get("url"))
                print("{} {}: made after {:.0f} s".format(what, name, time.time() - started))
            elif st in ("failed", "nsfw", "canceled"):
                print("{} {}: Higgsfield answered {} (not charged, not sent again)".format(what, name, st))
                done[name] = None
    for name in jobs:
        if name not in done:
            print("{} {}: still not finished after {} s".format(what, name, secs))
            done[name] = None
    return done


def main():
    out = os.path.abspath(sys.argv[1])
    tag = "" if ROUND == "1" else "-r" + ROUND
    os.makedirs(out, exist_ok=True)
    srv = load()
    ff = srv.find_ffmpeg()
    if not srv.hf_key() or not ff:
        raise SystemExit("NOT DONE: the Higgsfield key or the video tool is missing. Nothing was spent.")
    still, move = srv.cartoon_prices()
    print("PRICES (Higgsfield's free estimate): picture ${:.4f}, 5-second move ${:.4f} | this test: {} = ${:.2f}".format(
        still, move, "5 pictures" if ONLY else "5 pictures + 1 clip", 5 * still + (0 if ONLY else move)))
    if 5 * still + (0 if ONLY else move) > 1.00:
        raise SystemExit("NOT DONE: the test would cost more than the $1 he approved. Nothing was spent.")

    # ---- 5 pictures, one per style, the same prompt the dashboard builds in _cartoon_run
    jobs, urls = {}, {}
    try:
        with open(os.path.join(out, "urls.json"), encoding="utf-8") as fh:
            urls = json.load(fh)
    except (OSError, ValueError):
        pass
    for style in STYLES:
        dest = os.path.join(out, style + ".jpg")
        if os.path.exists(dest) and os.path.getsize(dest) > 10000:
            print("PICTURE {}: already here, not made again".format(style))
            continue
        ref = srv.hf_upload_cover(os.path.join(APP, "static", "cartoon", style + ".jpg"))
        if not ref:
            print("PICTURE {}: the style picture could not be sent to Higgsfield, skipped (nothing charged)".format(style))
            continue
        prompt = srv.cartoon_still_prompt(style, PICTURE)    # exactly what the dashboard sends
        try:
            r = paid(srv, srv.CARTOON_STILL, srv._still_body(prompt, ref), "cartoon-paidtest-20261203{}-still-{}".format(tag, style))
        except srv.HFError as exc:
            print("PICTURE {}: Higgsfield refused the job (error {}): {}".format(style, exc.code, srv.hf_plain(exc)))
            continue
        jobs[style] = r.get("status_url") or "{}/requests/{}/status".format(srv.HF_API, r.get("request_id"))
        time.sleep(1)
    for style, url in wait(srv, jobs, "PICTURE").items():
        dest = os.path.join(out, style + ".jpg")
        if url and srv._download(url, dest):
            urls[style] = url
            w, h, _ = srv.video_info(ff, dest)
            print("PICTURE {}: saved {} | {}x{} | {} bytes | {}".format(style, dest, w, h, os.path.getsize(dest), url))
        elif url:
            print("PICTURE {}: made but the download failed | {}".format(style, url))
    with open(os.path.join(out, "urls.json"), "w", encoding="utf-8") as fh:
        json.dump(urls, fh)

    # ---- 1 moving clip from the Pixel Studio picture
    clip = os.path.join(out, "pixel-clip.mp4")
    if ONLY:
        print("CLIP: not made in this round (pictures only)")
    elif os.path.exists(clip) and os.path.getsize(clip) > 100000:
        print("CLIP: already here, not made again")
    elif os.path.exists(os.path.join(out, "pixel.jpg")):
        src = urls.get("pixel") or srv.hf_upload_cover(os.path.join(out, "pixel.jpg"))
        try:
            r = paid(srv, srv.CARTOON_MOVE, srv._move_body(MOVE + " Keep exactly the same art style and character. No words or letters.", src),
                     "cartoon-paidtest-20261203-clip-pixel")
            got = wait(srv, {"pixel": r.get("status_url") or "{}/requests/{}/status".format(srv.HF_API, r.get("request_id"))}, "CLIP", 1500)
            if got.get("pixel") and srv._download(got["pixel"], clip):
                urls["pixel-clip"] = got["pixel"]
                w, h, sound = srv.video_info(ff, clip)
                print("CLIP: saved {} | {}x{} | {:.1f} s | own sound: {} | {} bytes | {}".format(
                    clip, w, h, srv.media_duration(ff, clip) or 0, "yes" if sound else "no", os.path.getsize(clip), got["pixel"]))
        except srv.HFError as exc:
            print("CLIP: Higgsfield refused the job (error {}): {}".format(exc.code, srv.hf_plain(exc)))
    else:
        print("CLIP: skipped, there is no Pixel Studio picture to move")
    with open(os.path.join(out, "urls.json"), "w", encoding="utf-8") as fh:
        json.dump(urls, fh)
    print("PAID JOBS SENT IN THIS RUN: {}".format(PAID["sent"]))

    # ---- free: the sample video, built by the dashboard's own steps (narrator, words, join)
    if os.path.exists(clip):
        c = {"id": "paidtest", "style": "pixel", "motion": "animated", "voice": "Charon", "subs": True, "attempt": 1,
             "plan": {"title": "Cartoon Studio test"}, "scenes": [{"say": SAY, "clip": clip, "still": os.path.join(out, "pixel.jpg")}]}
        try:
            voice, frames = srv._cartoon_voice(c, ff, srv._cartoon_parts(c))
            srv._cartoon_build(c, ff, voice, frames)
            w, h, sound = srv.video_info(ff, c["file"])
            print("SAMPLE VIDEO: {} | {}x{} | {:.1f} s | narrator: {} | words on screen: {}".format(
                c["file"], w, h, srv.media_duration(ff, c["file"]) or 0, "yes" if sound else "NO", "yes" if not c.get("note") else "NO"))
            for n, at in enumerate((0.8, 2.5, 4.2)):
                subprocess.run([ff, "-y", "-loglevel", "error", "-ss", str(at), "-i", c["file"], "-frames:v", "1", "-vf", "scale=540:-2",
                                os.path.join(out, "sample-frame-{}.jpg".format(n + 1))], capture_output=True, timeout=120)
        except Exception as exc:
            print("SAMPLE VIDEO: FAILED | {}".format(str(exc)[:300]))

    # ---- free: the sheet, his 5 style pictures on top and the 5 new pictures below, in the order pixel, clay, vinyl, plush, 8bit
    have = [s for s in STYLES if os.path.exists(os.path.join(out, s + ".jpg"))]
    if have:
        ins, graph = [], []
        for n, s in enumerate(have):
            ins += ["-i", os.path.join(APP, "static", "cartoon", s + ".jpg"), "-i", os.path.join(out, s + ".jpg")]
            graph.append("[{}:v]scale=360:360,setsar=1[a{}]".format(2 * n, n))
            graph.append("[{}:v]scale=360:640:force_original_aspect_ratio=increase,crop=360:640,setsar=1[b{}]".format(2 * n + 1, n))
        k = len(have)
        row = ("hstack=inputs={}".format(k) if k > 1 else "null")
        graph.append("".join("[a{}]".format(n) for n in range(k)) + row + "[top]")
        graph.append("".join("[b{}]".format(n) for n in range(k)) + row + "[bottom]")
        graph.append("[top][bottom]vstack=inputs=2[v]")
        sheet = os.path.join(out, "styles-vs-new.jpg")
        res = subprocess.run([ff, "-y", "-loglevel", "error"] + ins + ["-filter_complex", ";".join(graph), "-map", "[v]",
                              "-frames:v", "1", "-q:v", "3", sheet], capture_output=True, text=True, timeout=180)
        if res.returncode == 0 and os.path.exists(sheet):
            link = srv.hf_upload_cover(sheet)
            print("SHEET: {} | order left to right: {} | top row = his style pictures, bottom row = the new pictures | link: {}".format(
                sheet, ", ".join(have), link or "upload failed"))
        else:
            print("SHEET: could not be built | {}".format((res.stderr or "").strip()[-200:]))
    print("RESULT: test finished | paid jobs sent: {} of at most {}".format(PAID["sent"], LIMIT))


if __name__ == "__main__":
    main()
