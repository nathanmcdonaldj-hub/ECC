#!/usr/bin/env python3
"""Stratus House real reactor template (v3): reacts to what is said.

Layout (Mr. McDonald's spec, 2026-11-27):
  * Gold-framed box in the lower-left corner the whole time.
  * Opening: clip's first frame blurred + "CHECK THIS OUT" while the reactor says it in
    Mr. McDonald's own voice (lip-synced, baked into <id>-intro.mp4). Clean cut to the clip.
  * During the clip he watches calmly and REACTS to the big moments (laugh, shock,
    side-eye, wince, nod), timed to when they happen. Idle order is different every clip.

Usage:
  python3 reactor3.py --character studio-host --clip in.mp4 --out out.mp4 [--cues cues.json] [--no-ai]
  cues.json = [{"t": 12.4, "type": "laugh"}, ...]  (seconds from clip start)
  Without --cues, and with GEMINI_API_KEY set, Gemini listens to the clip and picks the cues.
  No key / any error -> calm idle only (never fails the render).
Needs Pillow + ffmpeg (no ffprobe, no numpy). FFMPEG=/path/to/ffmpeg if not on PATH.
"""
import argparse, base64, hashlib, json, os, random, re, shutil, subprocess, sys, tempfile, urllib.request
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")
FF = os.environ.get("FFMPEG") or shutil.which("ffmpeg") or os.path.expanduser("~/stratus-media/bin/ffmpeg")
W, H, FPS = 1080, 1920, 30
GOLD = (232, 190, 92)
BOX, BORDER = 340, 8
BX, BY = 20, 1520                  # his circled spot: bottom-left, below the clip's caption words
MX, MY = (1080 - 340) // 2, 1000   # opening spot (middle); slides to BX,BY as the clip starts
NO_RING = True                     # his ask 2026-11-28: no gold border
MOVE = 0.6                         # seconds for the slide
TITLE_Y = 640
TYPES = ["laugh", "shock", "side_eye", "wince", "nod"]
GEMINI_MODEL = os.environ.get("STRATUS_GEMINI_MODEL") or "gemini-3.1-flash-lite"


def log(*a):
    print("[reactor]", *a, file=sys.stderr)


def run(args):
    subprocess.run([FF, "-hide_banner", "-v", "error", "-y"] + args, check=True)


def duration(path):
    p = subprocess.run([FF, "-hide_banner", "-i", path], stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


# ---------------------------------------------------------------- cues (what to react to, and when)
CUE_PROMPT = """You are timing reactions for a picture-in-picture reaction host who watches this podcast/debate clip.
Listen to the clip. Find the few moments a real viewer would visibly react to:
- laugh: a genuinely funny line or a big laugh in the room
- shock: a gotcha, mic-drop, bold claim, or surprising reveal
- side_eye: a contradiction, dodge, obvious lie, or questionable claim
- wince: a brutal burn, harsh insult, or painful admission
- nod: a strong point that lands, a "facts" moment
Rules: only real moments (plain talk gets nothing). Be choosy: at most one reaction per 10 seconds and at most {maxn} in total.
"t" is the second (from the start of the clip) when the line LANDS (the punchline/last word), not when it starts.
Return JSON only: [{{"t": 12.4, "type": "laugh", "why": "short reason"}}]. Return [] if nothing deserves a reaction."""


def ai_cues(clip, dur, tmp):
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        return []
    try:
        mp3 = os.path.join(tmp, "a.mp3")
        run(["-i", clip, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", mp3])
        body = {"contents": [{"parts": [
                    {"inline_data": {"mime_type": "audio/mp3", "data": base64.b64encode(open(mp3, "rb").read()).decode()}},
                    {"text": CUE_PROMPT.format(maxn=max(1, min(3, int(dur // 12))))}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}}
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
        req = urllib.request.Request(url, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "x-goog-api-key": key})
        out = json.load(urllib.request.urlopen(req, timeout=90))
        txt = out["candidates"][0]["content"]["parts"][0]["text"]
        cues = json.loads(txt[txt.find("["): txt.rfind("]") + 1])
        log("gemini cues:", cues)
        return cues
    except Exception as e:  # never block a render on the AI step
        log("cue step skipped:", type(e).__name__)
        return []


def clean_cues(cues, dur, lib):
    ok, last = [], -99.0
    for c in sorted(cues, key=lambda c: float(c.get("t", 0))):
        t, ty = float(c.get("t", 0)), str(c.get("type", "")).strip().lower().replace("-", "_").replace(" ", "_")
        if ty not in lib["reactions"] or t < 0.8 or t > dur - 1.0 or t - last < 10.0:
            continue
        ok.append((t, ty))
        last = t
    return ok


# ---------------------------------------------------------------- frame scheduling (video-texture walk)
def plan_frames(lib, cues, n_out, seed):
    """Source-frame index for every 24fps box frame. Idle = calm frames only, random but smooth;
    each cue plays its whole reaction segment starting just after the moment lands."""
    rnd = random.Random(seed)
    N = lib["frames"]
    calm = set(lib["calm"])
    nbr = {i: [] for i in range(N)}           # i -> [(j, cost)]
    for i, j, c in lib["edges"]:
        nbr[i].append((j, c))
    def wander(src, steps):
        """Play calm footage forward or backward, now and then hopping to a similar-looking calm frame."""
        out, cur, d = [], src, rnd.choice([1, -1])
        hops = {i: [j for j, c in nbr[i] if j in calm and c >= 2 and 2 * (c - 2) < 8] for i in calm}
        if cur not in calm:                      # just finished a reaction: settle into the closest calm frame
            back = sorted((c, j) for j, c in nbr[cur] if j in calm)
            cur = back[0][1] if back else lib["start"]
            out.append(cur)
        while len(out) < steps:
            nxt = cur + d
            if nxt not in calm or rnd.random() < 1 / 200:
                h = hops.get(cur) or []
                if h and rnd.random() < 0.6:
                    cur, d = rnd.choice(h), rnd.choice([1, 1, -1])
                    out.append(cur)
                    continue
                d = -d
                nxt = cur + d
                if nxt not in calm:
                    out.append(cur)
                    continue
            cur = nxt
            out.append(cur)
        return out

    seq, cur, used = [lib["start"]], lib["start"], {}
    for t, ty in cues:
        segs = lib["reactions"][ty]
        k = used.get(ty, rnd.randrange(len(segs)))
        used[ty] = k + 1
        a, b = segs[k % len(segs)]
        start = int(round((t + 0.15) * 24))     # react a beat after the line lands
        gap = start - len(seq)
        if gap < 2 or start + (b - a) >= n_out:
            continue
        walk = wander(cur, gap - 1) + [a]       # calm watching, then cut (or quick dissolve) into the reaction
        seq += walk + list(range(a + 1, b + 1))
        cur = b
    if len(seq) < n_out:
        seq += wander(cur, n_out - len(seq))
    return seq[:n_out]


def build_box(lib, plan, crop, tmp):
    """Decode the library once to a raw file, then write the planned frame order."""
    inner = BOX - 2 * BORDER
    x, y, s = crop
    raw = os.path.join(tmp, "lib.rgb")
    with open(raw, "wb") as fh:
        for f in lib["sources"]:
            p = subprocess.run([FF, "-hide_banner", "-v", "error", "-i", os.path.join(ASSETS, f), "-vf",
                                f"crop={s}:{s}:{x}:{y},scale={inner}:{inner},fps=24", "-f", "rawvideo",
                                "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, check=True)
            fh.write(p.stdout)
    fs = inner * inner * 3
    box = os.path.join(tmp, "box.mp4")
    enc = subprocess.Popen([FF, "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{inner}x{inner}", "-r", "24", "-i", "-", "-vf", f"fps={FPS}",
                            "-c:v", "libx264", "-crf", "15", "-preset", "veryfast", "-pix_fmt", "yuv420p", box],
                           stdin=subprocess.PIPE)
    src_of = []
    for k, n in enumerate(lib["source_frames"]):
        src_of += [k] * n
    N = len(src_of)

    def natural(i, j):
        return abs(j - i) <= 1 and src_of[i] == src_of[j]

    near = {(i, j): 2 * (c - 2) for i, j, c in lib["edges"] if c >= 2}   # jump -> picture distance

    def soft(i, j):              # small jump: 4-frame dissolve; big jump: clean cut (a dissolve would ghost)
        return near.get((i, j), 99) < lib.get("dissolve_max", 10)

    with open(raw, "rb") as fh:
        def img(i):
            fh.seek(i * fs)
            return Image.frombytes("RGB", (inner, inner), fh.read(fs))
        fade = 0
        for n, i in enumerate(plan):
            if n and not natural(plan[n - 1], i):
                old, fade = plan[n - 1], (4 if soft(plan[n - 1], i) else 0)
            if fade:
                o = old + (5 - fade)
                o = o if o < N and src_of[o] == src_of[old] else old
                enc.stdin.write(Image.blend(img(o), img(i), (5 - fade) / 5).tobytes())
                fade -= 1
            else:
                fh.seek(i * fs)
                enc.stdin.write(fh.read(fs))
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError("box encode failed")
    return box


def build_blink_box(c, n_out, seed, tmp):
    """Watching = one still frame (the frame the opening ends on); only the eyelids move,
    exactly 3 natural blinks, evenly spaced. Asset frame 0 = still, frames 1.. = one blink."""
    rnd = random.Random(seed)
    inner = BOX - 2 * BORDER
    x, y, s = c["loop_crop"]
    p = subprocess.run([FF, "-hide_banner", "-v", "error", "-i", os.path.join(ASSETS, c["blink"]), "-vf",
                        f"crop={s}:{s}:{x}:{y},scale={inner}:{inner}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       stdout=subprocess.PIPE, check=True)
    fs = inner * inner * 3
    fr = [p.stdout[k:k + fs] for k in range(0, len(p.stdout), fs)]
    blink = list(range(1, len(fr)))
    watch = n_out - 24                    # frames actually shown while he watches
    starts = [int(watch * k / 4) for k in (1, 2, 3)]   # exactly 3 blinks, evenly spaced (his ask)
    plan = []
    while len(plan) < n_out:
        if starts and len(plan) >= starts[0]:
            starts.pop(0)
            plan += blink
        else:
            plan.append(0)
    box = os.path.join(tmp, "box.mp4")
    enc = subprocess.Popen([FF, "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{inner}x{inner}", "-r", "24", "-i", "-", "-vf", f"fps={FPS}",
                            "-c:v", "libx264", "-crf", "15", "-preset", "veryfast", "-pix_fmt", "yuv420p", box],
                           stdin=subprocess.PIPE)
    for i in plan[:n_out]:
        enc.stdin.write(fr[i])
    enc.stdin.close()
    if enc.wait():
        raise RuntimeError("box encode failed")
    return box


# ---------------------------------------------------------------- picture pieces
def frame_assets(tmp):
    r = BOX // 9
    s = BOX - 2 * BORDER
    m = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, s - 1, s - 1], r - BORDER, fill=255)
    m.save(os.path.join(tmp, "mask.png"))
    fr = Image.new("RGBA", (BOX + 40, BOX + 40), (0, 0, 0, 0))
    sh = Image.new("L", fr.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle([20, 26, BOX + 20, BOX + 32], r, fill=170)
    fr.putalpha(sh.filter(ImageFilter.GaussianBlur(12)))
    ring = Image.new("RGBA", (BOX, BOX), (0, 0, 0, 0))
    if not NO_RING:
        ImageDraw.Draw(ring).rounded_rectangle([0, 0, BOX - 1, BOX - 1], r, fill=GOLD + (255,))
        fr.alpha_composite(ring, (20, 20))
    hole = Image.new("L", fr.size, 255)
    ImageDraw.Draw(hole).rounded_rectangle([20 + BORDER, 20 + BORDER, 20 + BOX - 1 - BORDER, 20 + BOX - 1 - BORDER],
                                           r - BORDER, fill=0)
    fr.putalpha(Image.composite(fr.getchannel("A"), Image.new("L", fr.size, 0), hole))
    fr.save(os.path.join(tmp, "frame.png"))


def box_chain(src, crop, out):
    x, y, s = crop
    inner = BOX - 2 * BORDER
    return (f"[{src}]crop={s}:{s}:{x}:{y},scale={inner}:{inner},fps={FPS},setsar=1,format=rgba[{out}v];"
            f"[{out}v][{out}m]alphamerge[{out}]")


def slide(a, b, off, t0=0.0):
    """ffmpeg expression: ease from a to b (+off) over MOVE seconds starting at t0."""
    p = f"clip((t-{t0:.3f})/{MOVE},0,1)"
    return f"{a + off}+({b - a})*{p}*{p}*(3-2*{p})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--character", default="studio-host")
    ap.add_argument("--clip", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cues", help="JSON file [{t, type}]; skips the AI step")
    ap.add_argument("--no-ai", action="store_true", help="calm idle only")
    ap.add_argument("--seed", help="idle variation seed (default: from the clip file)")
    ap.add_argument("--voice", help="ignored: his voice is baked into the intro video")
    a = ap.parse_args()

    cfg = {c["id"]: c for c in json.load(open(os.path.join(HERE, "reactors.json")))}
    if a.character not in cfg:
        sys.exit(f"unknown reactor {a.character}")
    c = cfg[a.character]
    lib = json.load(open(os.path.join(ASSETS, c["library"])))
    intro, title = os.path.join(ASSETS, c["intro"]), os.path.join(ASSETS, "check-this-out.png")
    outro = os.path.join(ASSETS, c["outro"]) if c.get("outro") else None
    otitle = os.path.join(ASSETS, c.get("outro_title", "follow-for-more.png"))
    tmp = tempfile.mkdtemp(prefix="reactor-")
    try:
        frame_assets(tmp)
        mask, frame = os.path.join(tmp, "mask.png"), os.path.join(tmp, "frame.png")
        dclip = duration(a.clip)

        if a.cues:
            raw_cues = json.load(open(a.cues))
        elif a.no_ai or not c.get("reactions", True):
            raw_cues = []
        else:
            raw_cues = ai_cues(a.clip, dclip, tmp)
        cues = clean_cues(raw_cues, dclip, lib)
        seed = a.seed or hashlib.md5((os.path.basename(a.clip) + str(os.path.getsize(a.clip))).encode()).hexdigest()
        if c.get("watch") == "blink":
            box = build_blink_box(c, int(dclip * 24) + 24, seed, tmp)
        else:
            plan = plan_frames(lib, cues, int(dclip * 24) + 24, seed)
            box = build_box(lib, plan, c["loop_crop"], tmp)
        json.dump({"cues": cues, "seed": seed}, open(a.out + ".cues.json", "w"))
        log("reactions:", cues or "none (calm idle)")

        # first box frame -> end of the opening, so the cut into the clip is seamless
        l0 = os.path.join(tmp, "box0.png")
        run(["-i", box, "-frames:v", "1", l0])

        f0 = os.path.join(tmp, "f0.png")
        run(["-i", a.clip, "-frames:v", "1",
             "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", f0])
        bg = Image.open(f0).convert("RGB").filter(ImageFilter.GaussianBlur(24))
        ImageEnhance.Brightness(bg).enhance(0.6).save(os.path.join(tmp, "bg.png"))

        dint = duration(intro)
        di = dint + 0.45          # his line is done before the slide; he reaches the corner before the clip starts
        t0 = di - MOVE
        ox, oy, ix, iy = MX - 20, MY - 20, MX + BORDER, MY + BORDER

        # 1) opening: blurred first frame + CHECK THIS OUT + talking reactor (his voice), clean cut at the end
        op = os.path.join(tmp, "open.mp4")
        fc = (f"[0:v]fps={FPS},setsar=1,format=rgba[bg];" + box_chain("1:v", c["intro_crop"], "I") + ";"
              "[2:v]format=gray,split[Im][Jm];"
              f"[5:v]fps={FPS},scale={BOX - 2 * BORDER}:{BOX - 2 * BORDER},setsar=1,format=rgba" + (f",tpad=start_duration={dint:.3f}:start_mode=clone:stop_duration=3:stop_mode=clone" if c.get("pull") else "") + "[Jv];"
              f"[Jv][Jm]alphamerge,fade=in:st={dint:.3f}:d=0.04:alpha=1[Jf];"
              f"[bg][I]overlay=x='{slide(MX, BX, BORDER, t0)}':y='{slide(MY, BY, BORDER, t0)}':eval=frame:eof_action=repeat[b0];"
              f"[b0][Jf]overlay=x='{slide(MX, BX, BORDER, t0)}':y='{slide(MY, BY, BORDER, t0)}':eval=frame[b1];"
              f"[b1][3:v]overlay=x='{slide(MX, BX, -20, t0)}':y='{slide(MY, BY, -20, t0)}':eval=frame[b2];"
              f"[4:v]format=rgba,fade=in:st=0:d=0.2:alpha=1[t];[b2][t]overlay=(W-w)/2:{TITLE_Y},format=yuv420p[v];"
              f"[1:a]atrim=start={c.get('audio_shift', 0):.3f},asetpts=PTS-STARTPTS,aresample=48000,"
              f"aformat=channel_layouts=stereo,apad[a]")
        run(["-loop", "1", "-t", f"{di:.3f}", "-i", os.path.join(tmp, "bg.png"), "-i", intro,
             "-loop", "1", "-i", mask, "-loop", "1", "-i", frame, "-loop", "1", "-i", title,
             ] + (["-i", os.path.join(ASSETS, c["pull"])] if c.get("pull") else ["-loop", "1", "-i", l0]) + [
             "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{di:.3f}", "-r", str(FPS),
             "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k", op])

        ox, oy, ix, iy = BX - 20, BY - 20, BX + BORDER, BY + BORDER
        # 2) ending: blurred last frame + FOLLOW FOR MORE + reactor says it (his voice)
        parts = 2
        if outro:
            fl = os.path.join(tmp, "fl.png")
            run(["-sseof", "-0.5", "-i", a.clip, "-vf",
                 f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}", "-update", "1", fl])
            eb = Image.open(fl).convert("RGB").filter(ImageFilter.GaussianBlur(24))
            ImageEnhance.Brightness(eb).enhance(0.6).save(os.path.join(tmp, "ebg.png"))
            de = duration(outro) + 0.35
            en = os.path.join(tmp, "end.mp4")
            fc = (f"[0:v]fps={FPS},setsar=1,format=rgba[bg];[2:v]format=gray[Om];" + box_chain("1:v", c["intro_crop"], "O") + ";"
                  f"[bg][O]overlay={ix}:{iy}:eof_action=repeat[b1];[b1][3:v]overlay={ox}:{oy}[b2];"
                  f"[4:v]format=rgba,fade=in:st=0:d=0.2:alpha=1[t];[b2][t]overlay=(W-w)/2:{TITLE_Y},format=yuv420p[v];"
                  f"[1:a]atrim=start={c.get('audio_shift', 0):.3f},asetpts=PTS-STARTPTS,aresample=48000,"
                  f"aformat=channel_layouts=stereo,apad[a]")
            run(["-loop", "1", "-t", f"{de:.3f}", "-i", os.path.join(tmp, "ebg.png"), "-i", outro,
                 "-loop", "1", "-i", mask, "-loop", "1", "-i", frame, "-loop", "1", "-i", otitle,
                 "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{de:.3f}", "-r", str(FPS),
                 "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k", en])
            parts = 3

        # 3) clip with the planned reactor box, between the opening and the ending
        fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1[c];"
              f"[2:v]format=gray[Lm];[1:v]fps={FPS},setsar=1,format=rgba[Lv];[Lv][Lm]alphamerge[L];"
              f"[c][L]overlay={ix}:{iy}:shortest=1[m1];"
              f"[m1][3:v]overlay={ox}:{oy}:shortest=1,format=yuv420p[m];"
              f"[0:a]aresample=48000,aformat=channel_layouts=stereo[ma];"
              f"[4:v]fps={FPS},setsar=1,format=yuv420p[iv];[4:a]aresample=48000,aformat=channel_layouts=stereo[ia];"
              + (f"[5:v]fps={FPS},setsar=1,format=yuv420p[ev];[5:a]aresample=48000,aformat=channel_layouts=stereo[ea];"
                 if parts == 3 else "")
              + f"[iv][ia][m][ma]" + ("[ev][ea]" if parts == 3 else "") + f"concat=n={parts}:v=1:a=1[v][a]")
        run(["-i", a.clip, "-i", box, "-loop", "1", "-i", mask, "-loop", "1", "-i", frame,
             "-i", op] + (["-i", en] if parts == 3 else []) + ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-r", str(FPS),
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "19", "-preset", "veryfast",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", a.out])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(a.out)


if __name__ == "__main__":
    main()
