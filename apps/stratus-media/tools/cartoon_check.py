#!/usr/bin/env python3
"""Look-only check of the Cartoon Studio on this Mac. Spends nothing and changes nothing in the dashboard.

It loads the dashboard's own code without starting it (saving is switched off, so the real state is never
written) and checks the pieces a cartoon needs:
  1. the Higgsfield key is saved and Higgsfield's FREE price estimate answers for the picture and the move model
  2. the clipper's Google key is there and Google's FREE voice answers for each narrator (4 short requests)
  3. the Mac's video tool can zoom a still, hold a frame, find pauses and burn in big words
  4. one 2-second test shot with words on it is built from a style picture, and one frame is saved to look at

Keys are read by the dashboard's own code, sent only in headers, and never printed.
Usage: cartoon_check.py OUT_FOLDER
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load():
    spec = importlib.util.spec_from_file_location("stratus_server", os.path.join(APP, "server.py"))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    srv.persist = lambda: None                    # look-only: the dashboard's saved state is never written
    srv.save_json = lambda *a, **k: None
    srv.CONFIG = srv.load_config()
    srv.STATE = srv.blank_state()
    return srv


def voice_once(srv, voice, out):
    """One short free request to Google's voice, with this narrator only. Returns (what happened, seconds of sound)."""
    try:
        srv.gemini_speak("Here is how this works. It takes three simple steps.", voice, out, tries=(voice,))
    except RuntimeError as exc:
        return str(exc), None
    return "answered", srv.media_duration(srv.find_ffmpeg(), out)


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    srv = load()
    ff = srv.find_ffmpeg()
    print("VIDEO TOOL: {}".format(ff or "MISSING"))
    for name in ("ass", "zoompan", "tpad", "silencedetect", "atempo"):
        print("VIDEO TOOL can {}: {}".format(name, "yes" if ff and srv.ffmpeg_has(ff, name) else "NO"))
    fonts = "/System/Library/Fonts/Supplemental/Arial Black.ttf"
    print("FONT Arial Black: {}".format("yes" if os.path.exists(fonts) else "NO ({})".format(fonts)))
    print("MAC VOICE (say): {}".format("yes" if shutil.which("say") or os.path.exists("/usr/bin/say") else "NO"))

    print("HIGGSFIELD KEY saved: {}".format("yes" if srv.hf_key() else "NO"))
    if srv.hf_key():
        still, move = srv.cartoon_prices()
        live = "at" in srv._CARTOON_PRICE
        print("PRICE (free estimate): picture ${:.4f}, 5-second move ${:.4f} | {}".format(
            still, move, "Higgsfield answered" if live else "Higgsfield gave NO estimate, the 2026-12-03 quote is used"))
        if not live:
            for path, body in (("/estimate/" + srv.CARTOON_STILL, srv._still_body("a", "https://example.com/reference.jpg")),
                               ("/estimate/" + srv.CARTOON_MOVE, srv._move_body("a", "https://example.com/reference.jpg"))):
                try:
                    print("  {} -> {}".format(path, srv.hf_call("POST", path, body, timeout=20)))
                except srv.HFError as exc:
                    print("  {} -> error {} {}".format(path, exc.code, str(exc.detail)[:200]))

    print("GOOGLE VOICE KEY in the clipper's keys file: {}".format("yes" if srv.gemini_key() else "NO"))
    good = None
    if srv.gemini_key() and ff:
        for voice in [v for v in srv.CARTOON_VOICES if v != "mac"]:
            wav = os.path.join(out, "voice-{}.wav".format(voice))
            code, secs = voice_once(srv, voice, wav)
            print("VOICE {}: {} | {}".format(voice, code, "{:.1f} s of sound".format(secs) if secs else "no sound"))
            good = good or (wav if secs else None)
            time.sleep(8)
    if good:
        res = subprocess.run([ff, "-y", "-hide_banner", "-i", good, "-af", "atempo=1.100,silencedetect=noise=-34dB:d=0.2",
                              "-ar", "48000", "-ac", "1", os.path.join(out, "voice-sped.wav")], capture_output=True, text=True, timeout=120)
        pauses = len(re.findall(r"silence_end:", res.stderr))
        print("PAUSE FINDER: exit {} | {} pause(s) found | sped-up length {}".format(
            res.returncode, pauses, srv.media_duration(ff, os.path.join(out, "voice-sped.wav"))))

    if ff:
        work = tempfile.mkdtemp(prefix="cartoon-check-")
        try:
            c = {"motion": "stills", "scenes": [{}], "subs": True}
            sc = {"still": os.path.join(APP, "static", "cartoon", "pixel.jpg"), "say": "This is a test of the big words."}
            words = srv.ffmpeg_has(ff, "ass")
            part = srv._cartoon_part(ff, c, 0, sc, 60, work, words)
            info = srv.video_info(ff, part)
            frame = os.path.join(out, "caption-test.jpg")
            subprocess.run([ff, "-y", "-loglevel", "error", "-ss", "0.7", "-i", part, "-frames:v", "1", "-vf", "scale=540:-2", frame],
                           capture_output=True, timeout=120)
            print("TEST SHOT: built | {}x{} | {:.1f} s | words burned in: {} | frame saved: {}".format(
                info[0], info[1], srv.media_duration(ff, part) or 0, "yes" if words else "NO", frame if os.path.exists(frame) else "NOT SAVED"))
        except Exception as exc:
            print("TEST SHOT: FAILED | {}".format(str(exc)[:300]))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    print("RESULT: check finished, nothing was spent and nothing in the dashboard was changed")


if __name__ == "__main__":
    main()
