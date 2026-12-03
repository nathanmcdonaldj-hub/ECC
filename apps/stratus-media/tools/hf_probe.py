#!/usr/bin/env python3
"""Ask Higgsfield what each model would cost, without making anything (the free estimate endpoint).

Used to learn which picture and video models Mr. McDonald's API key can use for the Cartoon Studio
and what they cost. Uploads one style picture as a temporary reference (free), then only asks for
prices. Nothing is generated and nothing is charged. The key is never printed.

Usage: hf_probe.py STYLE_PICTURE.jpg TRIES.json   (TRIES.json: [[model path, body], ...]; IMG and PROMPT are filled in)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")
DATA = os.environ.get("STRATUS_DATA_DIR", os.path.join(HOME, "Library", "Application Support", "StratusMedia"))
API = os.environ.get("STRATUS_HF_API", "https://api.higgsfield.ai")
HIDE = re.compile(r"(sk-[A-Za-z0-9_\-]{6,}|[A-Fa-f0-9]{32,}|[A-Za-z0-9_\-]{40,})")


def clean(text):
    return HIDE.sub("(hidden)", str(text))


def key():
    try:
        with open(os.path.join(DATA, "secrets.json"), encoding="utf-8") as fh:
            return (json.load(fh).get("higgsfield_key") or "").strip()
    except (OSError, ValueError):
        return ""


def call(method, path, body=None, timeout=40):
    url = path if path.startswith("http") else API + path
    headers = {"Authorization": "Key " + key(), "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return "net", str(exc)


def upload(path):
    code, raw = call("POST", "/files/generate-upload-url", {"content_type": "image/jpeg"})
    if code != 200:
        print("UPLOAD: no upload address ({}): {}".format(code, clean(raw)[:200]))
        return None
    up = json.loads(raw)
    hdrs = dict(up.get("upload_headers") or {})
    hdrs.setdefault("Content-Type", "image/jpeg")
    with open(path, "rb") as fh:
        req = urllib.request.Request(up["upload_url"], data=fh.read(), headers=hdrs, method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            print("UPLOAD: style picture stored for the test (status {})".format(r.status))
    except (urllib.error.URLError, OSError) as exc:
        print("UPLOAD: failed:", exc)
        return None
    return up.get("public_url")


def machine():
    ff = next((c for c in (os.path.join(HOME, "stratus-media", "bin", "ffmpeg"), shutil.which("ffmpeg"),
                           "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if c and os.path.exists(c)), None)
    print("MAC: ffmpeg:", ff)
    if ff:
        res = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=60)
        have = [n for n in ("drawtext", "subtitles", "ass", "overlay", "zoompan", "atempo", "amix", "loudnorm")
                if re.search(r"\s" + n + r"\s", res.stdout)]
        print("MAC: ffmpeg filters present:", have)
        res = subprocess.run([ff, "-hide_banner", "-version"], capture_output=True, text=True, timeout=60)
        print("MAC: ffmpeg version line:", res.stdout.splitlines()[0][:90] if res.stdout else "?")
    for py in ("/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"):
        if os.path.exists(py):
            res = subprocess.run([py, "-c", "import PIL, sys; print(PIL.__version__, sys.version.split()[0])"],
                                 capture_output=True, text=True, timeout=60)
            print("MAC: {} Pillow: {}".format(py, res.stdout.strip() or "no"))
    yt = next((c for c in (os.path.join(HOME, "stratus-media", "bin", "yt-dlp"), shutil.which("yt-dlp"),
                           "/opt/homebrew/bin/yt-dlp", "/usr/local/bin/yt-dlp") if c and os.path.exists(c)), None)
    ver = subprocess.run([yt, "--version"], capture_output=True, text=True, timeout=60).stdout.strip() if yt else ""
    print("MAC: yt-dlp:", yt, ver)
    out = subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True, text=True, timeout=30).stdout if os.path.exists("/usr/bin/say") else ""
    en = [m.group(1).strip() for m in (re.match(r"^(.+?)\s{2,}(en_[A-Za-z]+)\s", ln) for ln in out.splitlines()) if m]
    print("MAC: English voices ({}):".format(len(en)), ", ".join(en)[:700])
    fonts = [f for f in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/System/Library/Fonts/Supplemental/Impact.ttf",
                         "/System/Library/Fonts/Supplemental/Arial Black.ttf", "/System/Library/Fonts/Helvetica.ttc",
                         "/System/Library/Fonts/Supplemental/Futura.ttc", "/System/Library/Fonts/Avenir Next.ttc",
                         "/System/Library/Fonts/Apple Color Emoji.ttc") if os.path.exists(f)]
    print("MAC: fonts found:", [os.path.basename(f) for f in fonts])
    env = os.path.join(HOME, "openshorts", "autopilot-keys.env")
    try:
        with open(env, encoding="utf-8") as fh:
            names = [ln.split("=", 1)[0] for ln in fh if "=" in ln and ln.split("=", 1)[1].strip()]
    except OSError:
        names = []
    print("MAC: Gemini key saved for the clipper:", "yes" if "GEMINI_API_KEY" in names else "no")
    print("MAC: free disk:", shutil.disk_usage(HOME).free // (1024 ** 3), "GB")


def gemini_models():
    """Names of the picture, video and voice models the clipper's Gemini key can see (a free list call)."""
    gkey = ""
    try:
        with open(os.path.join(HOME, "openshorts", "autopilot-keys.env"), encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("GEMINI_API_KEY="):
                    gkey = ln.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    if not gkey:
        print("GEMINI: no key")
        return
    names, token = [], ""
    for _ in range(5):
        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200" + ("&pageToken=" + token if token else "")
        req = urllib.request.Request(url, headers={"x-goog-api-key": gkey})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as exc:
            print("GEMINI: list refused ({})".format(exc.code))
            return
        except (urllib.error.URLError, OSError) as exc:
            print("GEMINI: could not reach Google:", exc)
            return
        names += [(m.get("name", ""), ",".join(m.get("supportedGenerationMethods") or [])) for m in data.get("models", [])]
        token = data.get("nextPageToken") or ""
        if not token:
            break
    keep = [n for n in names if re.search(r"image|imagen|veo|tts|audio|lyria", n[0])]
    print("GEMINI: {} models listed; picture, video and voice ones:".format(len(names)))
    for n, how in keep:
        print("  -", n, "|", how)


def main():
    machine()
    gemini_models()
    if not key():
        raise SystemExit("NOT DONE: no Higgsfield API key is saved in the dashboard.")
    img = upload(sys.argv[1])
    if not img:
        raise SystemExit("NOT DONE: the style picture could not be stored for the test.")
    p = "The same cartoon character as in the reference picture, standing in a bright office, waving. Vertical 9:16."
    with open(sys.argv[2], encoding="utf-8") as fh:
        raw_tries = json.load(fh)
    tries = [(path, json.loads(json.dumps(body).replace("IMG", img).replace("PROMPT", p))) for path, body in raw_tries]
    for path, body in tries:
        code, raw = call("POST", "/estimate/" + path, body)
        note = {k: v for k, v in body.items() if k != "prompt" and "image" not in k}
        refs = [k for k in body if "image" in k]
        print("PRICE: {} {} {} | {} | {}".format(path, json.dumps(note) if note else "", refs or "", code, clean(raw)[:700].replace("\n", " ")))
        time.sleep(0.4)
    print("RESULT: prices asked only, nothing was made or charged")


if __name__ == "__main__":
    main()
