#!/usr/bin/env python3
"""Look-only check of the Cartoon Studio on this Mac. Spends nothing and changes nothing in the dashboard.

It loads the dashboard's own code without starting it (saving is switched off, so the real state is never
written) and checks the pieces a cartoon needs:
  1. the Higgsfield key is saved and Higgsfield's FREE price estimate answers for the picture and the move model
  2. the clipper's Google key is there, Google's FREE voice reads a 3-sentence script, and Google's free text
     model writes down what was said, so it is known that only the script is spoken; then the Top 5 countdown's
     host and sidekick lines in two voices, joined (4 voice + 3 or 4 text requests, all free)
  3. the Mac's video tool can zoom a still, hold a frame, find pauses and burn in big words
  4. one 2-second test shot with words on it is built from a style picture, and one frame is saved to look at

Keys are read by the dashboard's own code, sent only in headers, and never printed.
Usage: cartoon_check.py OUT_FOLDER [AN_EARLIER_VOICE_FILE.wav to write down too]
"""
import base64
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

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


SCRIPT = ("This free tool turns one long video into short clips. First it listens and writes down every single word. "
          "Then it picks the moments people will stop for.")


ASK_WORDS = "Write down exactly the words spoken in this recording, word for word, and nothing else."
ASK_VOICES = ("Write down exactly the words spoken in this recording, word for word, one line per turn. Start each line "
              "with 'Voice 1:' or 'Voice 2:', and use a new number only when a clearly different-sounding voice speaks.")


def heard(srv, wav, ask=ASK_WORDS):
    """What is said in a sound file, written down by Google's free text model (so nobody has to listen to it)."""
    with open(wav, "rb") as fh:
        blob = base64.b64encode(fh.read()).decode()
    body = {"contents": [{"parts": [{"inline_data": {"mime_type": "audio/wav", "data": blob}}, {"text": ask}]}]}
    req = urllib.request.Request("{}/gemini-3.5-flash-lite:generateContent".format(srv.GEMINI_API), data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": srv.gemini_key()}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return " ".join(p.get("text", "") for c in data.get("candidates") or [] for p in (c.get("content") or {}).get("parts") or []).strip()
    except urllib.error.HTTPError as exc:
        return "(could not be written down: http {})".format(exc.code)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return "(could not be written down: {})".format(str(exc)[:80])


def main():
    out = sys.argv[1]
    old = sys.argv[2] if len(sys.argv) > 2 else None
    os.makedirs(out, exist_ok=True)
    srv = load()
    ff = srv.find_ffmpeg()
    print("VIDEO TOOL: {}".format(ff or "MISSING"))
    for name in ("ass", "zoompan", "tpad", "silencedetect", "silenceremove", "areverse", "atempo"):
        print("VIDEO TOOL can {}: {}".format(name, "yes" if ff and srv.ffmpeg_has(ff, name) else "NO"))
    fonts = "/System/Library/Fonts/Supplemental/Arial Black.ttf"
    print("FONT Arial Black: {}".format("yes" if os.path.exists(fonts) else "NO ({})".format(fonts)))
    print("MAC VOICE (say): {}".format("yes" if shutil.which("say") or os.path.exists("/usr/bin/say") else "NO"))

    print("HIGGSFIELD KEY saved: {}".format("yes" if srv.hf_key() else "NO"))
    if srv.hf_key():
        still, move = srv.cartoon_prices()
        for key, name, usd in (("still", "one picture", still), ("move", "one 5-second move", move)):
            print("PRICE {}: ${:.4f} | {}".format(name, usd, "Higgsfield's free estimate" if key in srv._CARTOON_PRICE
                                                  else "NO estimate from Higgsfield, the 2026-12-03 quote is used"))
        print("PRICE 15 seconds animated (3 pictures + 3 moves): ${:.2f}".format(3 * (still + move)))

    print("GOOGLE VOICE KEY in the clipper's keys file: {}".format("yes" if srv.gemini_key() else "NO"))
    if srv.gemini_key() and ff:
        words = len(SCRIPT.split())
        if old and os.path.exists(old):
            print("EARLIER FILE {} ({:.1f} s) | HEARD: {}".format(os.path.basename(old), srv.media_duration(ff, old) or 0, heard(srv, old)))
            time.sleep(6)
        for n, (label, text) in enumerate((("the script only (what the dashboard sends)", SCRIPT),
                                           ("an instruction in front of the script", "Say in an upbeat, clear voice at a brisk pace: " + SCRIPT))):
            wav = os.path.join(out, "voice-test-{}.wav".format(n + 1))
            try:
                srv.gemini_speak(text, "Charon", wav, tries=("Charon",))
            except RuntimeError as exc:
                print("VOICE TEST {} | {}: no sound ({})".format(n + 1, label, exc))
                continue
            secs = srv.media_duration(ff, wav) or 0
            print("VOICE TEST {} | {}: {:.1f} s for the {} script words = {:.1f} words a second".format(
                n + 1, label, secs, words, words / secs if secs else 0))
            time.sleep(6)
            print("  HEARD: {}".format(heard(srv, wav)))
            if n == 0:
                trim, cut = os.path.join(out, "voice-trim.wav"), "silenceremove=start_periods=1:start_threshold=-45dB"
                subprocess.run([ff, "-y", "-loglevel", "error", "-i", wav, "-af", "{0},areverse,{0},areverse".format(cut), trim],
                               capture_output=True, timeout=120)
                res = subprocess.run([ff, "-y", "-hide_banner", "-i", trim, "-af", "atempo=1.000,silencedetect=noise=-34dB:d=0.2",
                                      "-f", "null", "-"], capture_output=True, text=True, timeout=120)
                ends = re.findall(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", res.stderr)
                print("  QUIET CUT OFF THE ENDS: {:.1f} s left | pauses inside (end time, length): {}".format(
                    srv.media_duration(ff, trim) or 0, ", ".join("{} s, {} s".format(a, b) for a, b in ends) or "none found"))
            time.sleep(6)
        # the Top 5 countdown: the host and the robot sidekick in two voices, each read in his own request and joined
        # by the dashboard's own narrator step (2 free voice requests), then written down with who said what
        duo, work = os.path.join(out, "voice-two-speakers.wav"), tempfile.mkdtemp(prefix="cartoon-duo-")
        c = {"id": "check", "voice": "Charon", "scenes": [
            {"say": "Here are the top five free tools for Claude.", "who": "host"},
            {"say": "Free? Okay, show me.", "who": "sidekick"},
            {"say": "Number one is a free model switcher.", "who": "host"}]}
        try:
            srv._cartoon_voice(c, ff, work)
            shutil.copy(os.path.join(work, "voice-raw.wav"), duo)
            marks = c.get("voice_cuts") or []
            print("VOICE TEST 3 | host (Charon) and sidekick ({}): {} | {:.2f} s | each line ends at: {}".format(
                srv.sidekick_voice("Charon"), "TWO VOICES" if marks else "ONE VOICE (the second voice failed)",
                srv.media_duration(ff, duo) or 0, ", ".join("{:.2f} s".format(x) for x in marks) or "-"))
            time.sleep(6)
            print("  HEARD: {}".format(" / ".join(heard(srv, duo, ASK_VOICES).splitlines())))
        except srv.CartoonStop as exc:
            print("VOICE TEST 3 | host and sidekick: no sound ({})".format(exc))
        finally:
            shutil.rmtree(work, ignore_errors=True)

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
