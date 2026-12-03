#!/usr/bin/env python3
"""Can the clipper's free Gemini key draw a still in one of his cartoon styles, and speak a line?

For the Cartoon Studio. Sends at most one picture request per picture model (stops after two that work)
and one voice request per voice model (stops after the first that works), with the Gemini key the clipper
already uses. The key is read from the clipper's keys file, sent only in a header and never printed.
Saves what comes back next to this file's OUT folder so it can be looked at.

Usage: cartoon_gemini_test.py STYLE_PICTURE.jpg OUT_FOLDER
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
import wave

HOME = os.path.expanduser("~")
BASE = "https://generativelanguage.googleapis.com/v1beta/models"
PICTURE_MODELS = ["gemini-3.1-flash-lite-image", "gemini-3.1-flash-image", "gemini-2.5-flash-image"]
VOICE_MODELS = ["gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]
PROMPT = ("Draw a NEW picture in exactly the same art style, colors, materials and character design as the reference picture. "
          "Scene: the same kind of character stands at a whiteboard that shows three boxes joined by arrows, pointing at the "
          "middle box with one hand, in a bright office. Vertical 9:16 picture. No words, letters, logos or watermarks.")
LINE = "Say in a friendly, clear explainer voice: Here is how this works, in three simple steps."


def key():
    try:
        with open(os.path.join(HOME, "openshorts", "autopilot-keys.env"), encoding="utf-8") as fh:
            for ln in fh:
                if ln.startswith("GEMINI_API_KEY="):
                    return ln.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def post(model, body, timeout=180):
    req = urllib.request.Request("{}/{}:generateContent".format(BASE, model), data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key()}, method="POST")
    began = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read()), time.time() - began
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            msg = (json.loads(raw).get("error") or {}).get("message", raw)
        except ValueError:
            msg = raw
        return exc.code, str(msg)[:260].replace("\n", " "), time.time() - began
    except (urllib.error.URLError, OSError) as exc:
        return "net", str(exc)[:200], time.time() - began


def inline(data):
    """(mime, bytes) of the first picture or sound in an answer, or (None, text)."""
    text = []
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            blob = part.get("inlineData") or part.get("inline_data")
            if blob and blob.get("data"):
                return blob.get("mimeType") or blob.get("mime_type") or "", base64.b64decode(blob["data"])
            if part.get("text"):
                text.append(part["text"])
    why = (data.get("candidates") or [{}])[0].get("finishReason") or (data.get("promptFeedback") or {}).get("blockReason") or ""
    return None, (" ".join(text)[:160] + " " + str(why)).strip()


def pictures(style, out):
    with open(style, "rb") as fh:
        ref = base64.b64encode(fh.read()).decode()
    parts = [{"text": PROMPT}, {"inline_data": {"mime_type": "image/jpeg", "data": ref}}]
    configs = [{"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "9:16"}},
               {"responseModalities": ["TEXT", "IMAGE"]}, None]
    worked = 0
    for model in PICTURE_MODELS:
        if worked >= 2:
            break
        for n, cfg in enumerate(configs):
            body = {"contents": [{"parts": parts}]}
            if cfg:
                body["generationConfig"] = cfg
            code, data, secs = post(model, body)
            if code == 400 and n < len(configs) - 1:
                print("PICTURE: {} | settings {} not accepted ({}), trying simpler settings".format(model, n + 1, data[:120]))
                continue
            if code != 200:
                print("PICTURE: {} | {} | {:.0f} s | {}".format(model, code, secs, data))
                break
            mime, blob = inline(data)
            if not mime:
                print("PICTURE: {} | 200 but no picture came back | {:.0f} s | {}".format(model, secs, blob))
                break
            path = os.path.join(out, model + (".png" if "png" in mime else ".jpg"))
            with open(path, "wb") as fh:
                fh.write(blob)
            size = ""
            try:
                from PIL import Image
                with Image.open(path) as im:
                    size = "{}x{}".format(*im.size)
            except Exception:
                pass
            use = data.get("usageMetadata") or {}
            print("PICTURE: {} | 200 | {:.0f} s | saved {} | {} | {} bytes | settings {} | tokens {}".format(
                model, secs, path, size, len(blob), n + 1, use.get("totalTokenCount")))
            worked += 1
            break
        time.sleep(1)
    return worked


def voices(out):
    for model in VOICE_MODELS:
        body = {"contents": [{"parts": [{"text": LINE}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}}}
        code, data, secs = post(model, body, timeout=120)
        if code != 200:
            print("VOICE: {} | {} | {:.0f} s | {}".format(model, code, secs, data))
            continue
        mime, blob = inline(data)
        if not mime:
            print("VOICE: {} | 200 but no sound came back | {}".format(model, blob))
            continue
        path = os.path.join(out, model + ".wav")
        rate = 24000
        if "rate=" in mime:
            try:
                rate = int(mime.split("rate=")[1].split(";")[0])
            except ValueError:
                pass
        if "wav" in mime:
            with open(path, "wb") as fh:
                fh.write(blob)
            length = "?"
        else:   # raw 16-bit sound: give it a wav header
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(blob)
            length = "{:.1f} s".format(len(blob) / 2.0 / rate)
        print("VOICE: {} | 200 | {:.0f} s | saved {} | {} | {} | {} bytes".format(model, secs, path, mime, length, len(blob)))
        return 1
    return 0


def main():
    style, out = sys.argv[1], sys.argv[2]
    if not key():
        raise SystemExit("NOT DONE: no Gemini key in the clipper's keys file.")
    os.makedirs(out, exist_ok=True)
    p = pictures(style, out)
    v = voices(out)
    print("RESULT: {} picture model(s) drew a still, {} voice model(s) spoke the line".format(p, v))


if __name__ == "__main__":
    main()
