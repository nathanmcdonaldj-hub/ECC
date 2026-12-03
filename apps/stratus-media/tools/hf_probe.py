#!/usr/bin/env python3
"""Ask Higgsfield what each model would cost, without making anything (the free estimate endpoint).

Used to learn which picture and video models Mr. McDonald's API key can use for the Cartoon Studio
and what they cost. Uploads one style picture as a temporary reference (free), then only asks for
prices. Nothing is generated and nothing is charged. The key is never printed.

Usage: hf_probe.py STYLE_PICTURE.jpg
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


def main():
    machine()
    if not key():
        raise SystemExit("NOT DONE: no Higgsfield API key is saved in the dashboard.")
    img = upload(sys.argv[1])
    if not img:
        raise SystemExit("NOT DONE: the style picture could not be stored for the test.")
    p = "The same cartoon character as in the reference picture, standing in a bright office, waving. Vertical 9:16."
    one, many = {"prompt": p, "image_url": img}, {"prompt": p, "image_urls": [img]}
    tall = {"aspect_ratio": "9:16"}
    tries = [
        # pictures from a reference picture
        ("bytedance/seedream/v4/edit", dict(many, **tall)), ("bytedance/seedream/v4/edit", many),
        ("bytedance/seedream/v4.5/edit", dict(many, **tall)), ("bytedance/seedream/v5/edit", dict(many, **tall)),
        ("bytedance/seedream/v5-lite/edit", dict(many, **tall)),
        ("google/nano-banana/edit", dict(many, **tall)), ("google/nano-banana-pro/edit", dict(many, **tall)),
        ("google/nano-banana-2/edit", dict(many, **tall)), ("nano-banana/edit", dict(many, **tall)),
        ("nano-banana-pro/edit", dict(many, **tall)), ("nano-banana-2/edit", dict(many, **tall)),
        ("openai/gpt-image-1.5/edit", dict(many, **tall)), ("openai/gpt-image-2/edit", dict(many, **tall)),
        ("gpt-image-1.5/edit", dict(many, **tall)), ("gpt-image/v1.5/edit", dict(many, **tall)),
        ("flux-2/edit", dict(many, **tall)), ("flux-2/pro/edit", dict(many, **tall)),
        ("flux-pro/kontext", dict(one, **tall)), ("flux-pro/kontext/max", dict(one, **tall)),
        ("reve/edit", dict(one, **tall)), ("reve/remix", dict(many, **tall)),
        ("qwen/image-edit", dict(one, **tall)), ("higgsfield-ai/soul/reference", dict(one, **tall)),
        # pictures from words only
        ("higgsfield-ai/soul/standard", dict({"prompt": p}, **tall)), ("higgsfield-ai/soul/v2/standard", dict({"prompt": p}, **tall)),
        ("reve/text-to-image", dict({"prompt": p}, **tall)), ("bytedance/seedream/v4/text-to-image", dict({"prompt": p}, **tall)),
        # video from a picture
        ("kling-video/v2.6/pro/image-to-video", dict(one, duration=5, cfg_scale=0.5, sound="off")),
        ("kling-video/v2.6/pro/image-to-video", dict(one, duration=10, cfg_scale=0.5, sound="off")),
        ("kling-video/v2.6/pro/image-to-video", dict(one, duration=5, cfg_scale=0.5, sound="on")),
        ("kling-video/v2.6/standard/image-to-video", dict(one, duration=5)),
        ("kling-video/v2.5-turbo/pro/image-to-video", dict(one, duration=5)),
        ("kling-video/v2.5-turbo/standard/image-to-video", dict(one, duration=5)),
        ("kling-video/v3.0/pro/image-to-video", dict(one, duration=5)), ("kling-video/v3.0/standard/image-to-video", dict(one, duration=5)),
        ("kling-video/v3.0-turbo/image-to-video", dict(one, duration=5)), ("kling-video/v2.1/standard/image-to-video", dict(one, duration=5)),
        ("minimax/hailuo-2.3/standard/image-to-video", dict(one, duration=6)),
        ("wan/v2.6/image-to-video", dict(one, duration=5)), ("wan/v2.5/image-to-video", dict(one, duration=5)),
        ("higgsfield-ai/dop/standard", one), ("higgsfield-ai/dop/turbo", one),
        ("bytedance/seedance/v1/pro/image-to-video", dict(one, duration=5)), ("bytedance/seedance/v1/lite/image-to-video", dict(one, duration=5)),
        ("bytedance/seedance-2.5/image-to-video", dict(one, duration=5, resolution="720p", generate_audio=False)),
        ("bytedance/seedance-2.5/reference-to-video", dict(many, duration=5, resolution="720p", generate_audio=True, **tall)),
        ("bytedance/seedance-2.5/reference-to-video", dict(many, duration=15, resolution="720p", generate_audio=True, **tall)),
        ("bytedance/seedance-2.0/reference-to-video", dict(many, duration=5, resolution="720p", **tall)),
        # video from words only (what the Create tab uses today)
        ("kling-video/v2.6/pro/text-to-video", {"prompt": p, "duration": 5, "cfg_scale": 0.5, "sound": "off", "aspect_ratio": "9:16"}),
    ]
    for path, body in tries:
        code, raw = call("POST", "/estimate/" + path, body)
        note = {k: v for k, v in body.items() if k not in ("prompt", "image_url", "image_urls")}
        print("PRICE: {} {} | {} | {}".format(path, json.dumps(note) if note else "", code, clean(raw)[:260].replace("\n", " ")))
        time.sleep(0.4)
    print("RESULT: prices asked only, nothing was made or charged")


if __name__ == "__main__":
    main()
