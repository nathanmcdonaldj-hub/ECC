"""OpenShorts Clip Inbox autopilot: clip ONE local video via the local API.

Usage: python3 -I process_video.py <video_path_or_url> [--dry-run] [--quiet]

- Settings: 9:16, burned captions, auto hook, clips 61 to 90 s (TikTok pays only for videos over 1 minute).
- Saves the top 3 clips (by predicted_score) + a 1 s thumbnail each into
  ~/Movies/Clips Ready/<video name>/ with a clips.md summary.
- NEVER posts or schedules anything: it only calls upload, process and status.
- Reads the Gemini key from ~/openshorts/autopilot-keys.env and never prints it.
"""
import json, math, os, re, shutil, signal, struct, subprocess, sys, time, urllib.error, urllib.request

API = "http://localhost:8000"
HOME = os.path.expanduser("~")
REPO = os.path.join(HOME, "openshorts")
OUT_ROOT = os.path.join(HOME, "Movies", "Clips Ready")
DOCKER = "/Applications/Docker.app/Contents/Resources/bin/docker"
BACKEND = "openshorts-backend"
TOP_N = 3
# --- clips over one minute (his ask 2026-12-05) -------------------------------
# TikTok's Creator Rewards pay only for videos over 1 minute, so every clip is at least CLIP_MIN seconds.
# This replaced "under 60 s" and the 54 s limit of reactor clips. OpenShorts only follows lengths through
# its AI prompt, so it is asked for CLIP_ASK_MIN to CLIP_MAX seconds, and a kept clip that still comes back
# shorter than CLIP_MIN is widened to WIDEN_TO seconds around its moment and cut again (see widen_short).
# Big moments and the whole point work as before; a point that is too short is widened the same way.
CLIP_MIN = 61
CLIP_ASK_MIN = 63
CLIP_MAX = 90
WIDEN_TO = 64
# Only these endpoints are ever called. Nothing social/publish/schedule.
ALLOWED = ("/api/uploads", "/api/process", "/api/status/", "/health/ready")

# --- Stratus House "Hide the streamer" (added 2026-11-20) -------------------
# The dashboard flags sources in ~/Movies/Clip Inbox/hide.json
# ({"links": [url], "files": [name]}). For a flagged source:
#   pre-step : cover the facecam (stratus-hide image) BEFORE OpenShorts sees it,
#              and ask OpenShorts for the plain crop (layouts=["none"], no camera band)
#   post-step: strip the voice from each finished clip, delete media that still
#              has the voice, write hidden.txt
# Fail-safe: a flagged video is never clipped unhidden.
HIDE_FILE = os.path.join(HOME, "Movies", "Clip Inbox", "hide.json")
HIDE_IMAGE = "stratus-hide"
HIDE_TOOL = "/opt/stratus/hide_streamer.py"
HIDE_WORK = os.path.join(REPO, "output", "_hide")
HOST_FFMPEG = os.path.join(HOME, "stratus-media", "bin", "ffmpeg")
EXIT_RETRY = 75   # night_run.sh: hide failed, leave it in the queue for the next run

# --- Google's AI too busy (added 2026-12-03) ---------------------------------
# OpenShorts picks the moments with Gemini and fails the whole job when Gemini answers
# "503 UNAVAILABLE ... high demand" (seen 2026-12-03 on two Clip Hunter videos, which were then marked
# done with no clips). That passes by itself, so a link is handed in again a few minutes later in the
# same run, and if Gemini stays busy the video is LEFT IN LINE (exit 75) for the next run instead of
# being marked done. After BUSY_RUNS runs in a row it is given up, so the line can never loop for ever.
BUSY_WAITS = tuple(int(x) for x in os.environ.get("STRATUS_BUSY_WAITS", "120,300").split(",") if x.strip())
BUSY_RUNS = 4
BUSY_RECENT = 20 * 60    # a video right behind one that was just left busy gets one try, not the waits again
BUSY_FILE = os.environ.get("STRATUS_BUSY_FILE", os.path.join(REPO, "autopilot", "busy.json"))
BUSY_WORDS = re.compile(r"\b503\b|unavailable|high demand|overloaded", re.I)

# --- Stratus House "Game play only" (added 2026-11-20) ----------------------
# Flagged in ~/Movies/Clip Inbox/gameplay.json (same format as hide.json). OpenShorts is asked
# for more candidates; each candidate's frames are checked by Gemini (same key) and only clips
# that show the game itself are kept (no tweets, web pages, desktop, just-chatting).
GAME_FILE = os.path.join(HOME, "Movies", "Clip Inbox", "gameplay.json")
GAME_CANDIDATES = 8
GEMINI_MODEL = os.environ.get("STRATUS_GEMINI_MODEL", "gemini-3.1-flash-lite")
# Asked instead when the usual model answers 503 "high demand" (2026-12-03: the usual one stayed busy for over
# half an hour while this one answered at once). The same backup is patched into OpenShorts by
# tools/openshorts_backup_model.py. Empty = no backup.
GEMINI_BACKUP = os.environ.get("STRATUS_GEMINI_BACKUP", "gemini-3.5-flash-lite")
GEMINI_URL = os.environ.get("STRATUS_GEMINI_URL", "https://generativelanguage.googleapis.com/v1beta/models")
_GEM = {"busy_until": 0.0}     # while the usual model is busy the backup is asked first
GAME_PROMPT = ("These are {n} frames from one short clip of a livestream. For EACH frame decide if it mainly shows "
               "video game play (the game world, game HUD, cutscene or game menu). NOT game play: a desktop or file "
               "window, a web page, social media posts or tweets, a chat window, a video player showing something "
               "else, or the streamer's camera filling most of the frame. Reply with JSON only: "
               "{{\"gameplay\": [true/false for each frame in order]}}")


# --- Stratus House "Big moments only" (added 2026-11-26) --------------------
# For podcasts, debates, interviews and other conversation videos, only the BIG moments are kept:
# gotcha / mic-drop points, someone caught contradicting themselves, heated back-and-forths,
# big laughs, shocking reveals. Gemini (same key) listens to each candidate's audio and looks at
# 4 frames. If the video is a conversation and no candidate is a big moment, NO clips are made and
# the log says "BIGMOMENT: no big moment found" (the dashboard tells Mr. McDonald).
# Videos that aren't conversations (sports, vlogs, gameplay) keep the normal top 3.
TALK_CANDIDATES = 6
BIG_MIN_SCORE = 7
BIG_HINT = ("Pick only the BIG moments: a gotcha or mic-drop point where one person makes the other look foolish, "
            "someone caught contradicting themselves, a heated back-and-forth, a big laugh, or a shocking reveal. "
            "Skip small talk, intros, ads and calm explaining.")
BIG_PROMPT = ("You get the audio of one short clip (one to one and a half minutes) and {n} frames from it. Reply with JSON only: "
              "{{\"conversation\": true if it is mainly people talking (podcast, debate, interview, panel, "
              "conversation, call-in show), \"big\": true only if it is a BIG moment: a gotcha or mic-drop point that "
              "makes the other person look foolish, someone caught contradicting themselves, a heated back-and-forth, "
              "a big laugh, or a shocking reveal. Plain chit-chat, intros, ads, slow explaining, calm agreement "
              "and one person just telling a story are NOT big. \"score\": 1-10 how strong the moment is, \"kind\": short label like 'gotcha', "
              "'heated', 'big laugh', 'contradiction', 'reveal' or 'none', \"why\": one short sentence}}")
# If OpenShorts' /api/process takes a free-text focus for picking moments, set its field name here.
OPENSHORTS_HINT_FIELD = None

# --- the whole point (2026-11-30) ---------------------------------------------
# Mr. McDonald: debate clips stopped before the point was finished, so the completed subject or the
# mic-drop line was missing. Two causes inside OpenShorts: a moment that runs past the length limit
# has its ENDING chopped off, and nothing makes a clip end on the finished point. So for every big
# moment kept from a conversation, Gemini reads the transcript around it (OpenShorts saves it, with
# timings, in the job's _metadata.json) and marks where that point begins and the line that settles
# it. When that differs from the clip OpenShorts cut, the point is cut out of the full video on the
# Mac and sent through OpenShorts again as one clip that fills it (the same path as his own start
# and end times). When the length limit is too short for the whole point, the ENDING is kept and
# the start moves later. If any of this fails, the clip OpenShorts made is kept, so a run never
# ends with fewer clips than before.
POINT_BEFORE, POINT_AFTER = 75, 90    # seconds of transcript read before and after a clip
POINT_SHIFT = 1.2                     # a start or end that would move less than this is left alone
POINT_SLACK = 1.0                     # the re-cut clip may be this much shorter than the point, no more
POINT_PROMPT = (
    "Below are numbered lines from the transcript of a debate, podcast or interview. Each line is: "
    "number | start time in seconds | the words spoken. A short video clip was already cut from line {a} "
    "to line {b}. It may start too late, stop before the point is finished, or run on past it.\n"
    "Find the ONE complete point (one subject of the conversation) that clip is about, however long it is, "
    "so that someone who hears only your lines understands it and gets the payoff:\n"
    "- FIRST line: where that question, claim or challenge is first raised. Start at the beginning of a sentence.\n"
    "- LAST line: the line that settles the point: the end of the answer, the punchline, the gotcha or "
    "mic-drop, or the other person's reaction right after it. Stop there. A question or a challenge is never "
    "the end: the point runs on through the reply to it, until that reply has landed. Never stop in the "
    "middle of a sentence or in the middle of the back-and-forth, and never run on into the next subject.\n"
    "- If lines {a} to {b} already are the complete point, answer with {a} and {b}.\n"
    "- LATE line: one clip can be at most {cap} seconds long (use the start times). If FIRST to LAST is "
    "longer than that, do NOT move LAST. Give LATE: the line to start from instead, so that LATE to LAST "
    "fits in {cap} seconds, begins at the start of a sentence, and still makes sense to someone who did "
    "not hear the earlier lines. If FIRST to LAST already fits, LATE is the same as FIRST.\n"
    "Reply with JSON only: {{\"first\": line number, \"last\": line number, \"late\": line number, "
    "\"ending\": the last five words of your LAST line, \"why\": one short sentence}}")

# --- Stratus House "Reactor" (added 2026-11-27) ------------------------------
# The dashboard notes the reactor picked for a source in ~/Movies/Clip Inbox/reactor.json
# ({"links": {url: character}, "files": {name: character}}). Each finished clip (captions already
# burned in) then opens with the reactor saying "Check this out" in Mr. McDonald's own voice and
# keeps him in a lower-left corner box while the clip plays. Music and the end tag are added later by the
# dashboard. Fail-open: if the step can't run, the plain clip is kept and the log says why.
REACTOR_FILE = os.path.join(HOME, "Movies", "Clip Inbox", "reactor.json")
REACTOR_DIR = os.path.join(HOME, "stratus-media", "tools", "reactor")
# Newest installed template wins. reactor3 = reacts to what is said (asks Gemini for the moments from
# the clip's audio, falls back to a calm idle); reactor2 = calm idle only. His voice is baked into the intro.
REACTOR_TOOLS = ("reactor3.py", "reactor2.py")
REACTOR_MANIFEST = os.path.join(REACTOR_DIR, "reactors.json")  # [{"id", "name", ...}]: the characters he approved
REACTOR_ROOM = 2   # seconds the ~1.5 s intro takes (since 2026-12-05 it no longer shortens the clip: clips are 61 s or more)

# --- Stratus House "Words above the reactor" (added 2026-11-27) --------------
# A template whose box sits at the bottom of the frame says so per character in reactors.json:
#   "caption_bottom": the row (pixels of a 1920-tall frame) the burned-in words must end at
#   "room":           seconds the template adds to a clip in total (intro + outro)
#   "caption_scale":  optional, 0.6-1.0: the words are drawn this much smaller (outline too), still
#                     ending at "caption_bottom". Missing: same size as OpenShorts made them.
#   "end_trim":       optional, true: the tool may cut a leftover title card off the end of a clip. The
#                     clipper then tells it where the clip's last burned-in words end
#                     (--keep-until <seconds>), so it never cuts into speech. When that isn't known
#                     the flag is left out and the tool must not trim.
# OpenShorts has no caption-height option, but every job keeps the clean clip, the exact .ass it
# burned and the hook picture + position. So for those characters the clip is burned again from
# these with the words higher, inside the backend container (the same ffmpeg, libass and fonts
# OpenShorts used), and the reactor is added to that. OpenShorts itself is not changed.
# No reactor picked, or a character without "caption_bottom": clips are exactly as before.
# Fail-open: if the words can't be moved, the plain clip is kept (no reactor on top of the words).
CAPTION_GAP = 0.116      # the lowest ink (commas, pop effect) ends this fraction of the font size above the style's bottom margin
CAPTION_BAND = 200       # rows the words can fill above "caption_bottom" (one line, pop effect included)
CONTAINER_FONTS = "/app/fonts"
ASS_STYLE_FIELDS = ["name", "fontname", "fontsize", "primarycolour", "secondarycolour", "outlinecolour",
                    "backcolour", "bold", "italic", "underline", "strikeout", "scalex", "scaley", "spacing",
                    "angle", "borderstyle", "outline", "shadow", "alignment", "marginl", "marginr", "marginv",
                    "encoding"]


# --- Stratus House status bar + Stop button (added 2026-11-28) ---------------
# The dashboard shows what the clipper is doing and lets Mr. McDonald stop it. night_run.sh only
# prints this script's output once it has finished, so the live state goes into a small file:
#   {"pid", "video", "is_url", "step", "job", "target", "folder", "n", "total", "started", ...}
# steps: start -> hide -> upload -> job -> check -> finish -> voice -> done
# Stop sends this process a TERM: it then exits through its "finally" clean-ups (hide work folder,
# moved-word leftovers, media that still has the streamer's voice).
# --- only one part of a video (his optional start and end times, 2026-11-29) ---
# The dashboard notes them in ~/Movies/Clip Inbox/trim.json: {"links": {url: [start, end]},
# "files": {name: [start, end]}}, whole seconds, end null = to the end of the video. The part is cut
# out on the Mac before OpenShorts sees the video, so every clip comes from inside it.
#   - A part that fits in one clip: exactly ONE clip that fills it.
#   - A part up to PART_ONE_MAX seconds: ONE clip, the best stretch inside it.
#     In both, the big-moment and game-play checks are skipped: he already chose the moment.
#   - A longer part: clipped the usual way (up to 3 clips, the usual checks), only inside the part.
# OpenShorts cannot be handed exact clip times and only obeys its length rule through the AI prompt,
# so the one clip is asked to be at most PART_SLACK seconds shorter than the part.
TRIM_FILE = os.path.join(HOME, "Movies", "Clip Inbox", "trim.json")
PART_SLACK = 2
PART_ONE_MAX = 120

PROGRESS_FILE = os.path.join(REPO, "autopilot", "progress.json")
_PROG = {}


def progress(step=None, **more):
    """Tell the dashboard what is happening right now. Best effort: never fails a run."""
    try:
        now = time.time()
        if step and step != _PROG.get("step"):
            _PROG["step"], _PROG["step_started"] = step, now
        _PROG.update(more)
        _PROG.update(pid=os.getpid(), updated=now)
        tmp = PROGRESS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_PROG, fh)
        os.replace(tmp, PROGRESS_FILE)
    except Exception:
        pass


def gemini_busy(err):
    """True when an OpenShorts job failed only because Gemini was overloaded (a passing 503)."""
    lines = [str(err)] + [str(x) for x in (getattr(err, "logs", None) or [])[-40:]]
    # "transient error ..., retrying in 5s" lines are left out: that hiccup may have passed before the job failed elsewhere
    return any("gemini" in ln.lower() and "retrying in" not in ln.lower() and BUSY_WORDS.search(ln) for ln in lines)


def _busy_counts():
    try:
        with open(BUSY_FILE, encoding="utf-8") as fh:
            v = json.load(fh)
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _busy_save(counts):
    try:
        tmp = BUSY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(counts, fh)
        os.replace(tmp, BUSY_FILE)
    except OSError:
        pass


def busy_recent():
    """Was another video left in line minutes ago because Gemini was busy?"""
    try:
        return 0 <= time.time() - float(_busy_counts().get("_last") or 0) < BUSY_RECENT
    except (TypeError, ValueError):
        return False


def busy_clear(video):
    """This video went through, so Gemini is answering again."""
    counts = _busy_counts()
    if video in counts or "_last" in counts:
        counts.pop(video, None)
        counts.pop("_last", None)
        _busy_save(counts)


def busy_left(video, label):
    """Gemini stayed too busy for this run: leave the video in line, or give it up after BUSY_RUNS runs in a row."""
    counts = _busy_counts()
    try:
        n = int(counts.get(video) or 0) + 1
    except (TypeError, ValueError):
        n = 1
    counts["_last"] = time.time()
    if n >= BUSY_RUNS:
        counts.pop(video, None)
        _busy_save(counts)
        log(f"GEMINI BUSY: gave up after {n} runs, taken out of the line: {label}")
        sys.exit(1)
    counts[video] = n
    _busy_save(counts)
    log(f"GEMINI BUSY: Google's AI stayed too busy to pick the moments, left in line for the next run ({n} of {BUSY_RUNS}): {label}")
    sys.exit(EXIT_RETRY)


def _stopped(signum, _frame):
    raise SystemExit(128 + signum)


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def read_key():
    with open(os.path.join(REPO, "autopilot-keys.env"), encoding="utf-8") as f:
        for line in f:
            if line.startswith("GEMINI_API_KEY="):
                return line.split("=", 1)[1].strip()
    return ""


class Api:
    def __init__(self, key):
        self.key = key

    def call(self, method, path, data=None, headers=None, timeout=60):
        if not path.startswith(ALLOWED):
            raise RuntimeError(f"refusing to call {path}")
        h = {"X-Gemini-Key": self.key} if self.key else {}
        h.update(headers or {})
        req = urllib.request.Request(API + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path} -> HTTP {e.code}: "
                               f"{e.read().decode(errors='replace')[:600]}")


def hide_flagged(video, is_url, path=HIDE_FILE):
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return False
    if is_url:
        return video.strip() in [str(u).strip() for u in (d.get("links") or [])]
    return os.path.basename(video) in [os.path.basename(str(f)) for f in (d.get("files") or [])]


def trim_pick(video, is_url, path=None):
    """(start, end or None) in seconds: the part of this source he asked for on the dashboard, or None."""
    try:
        with open(path or TRIM_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        if is_url:
            t = (d.get("links") or {}).get(video.strip())
        else:
            t = (d.get("files") or {}).get(os.path.basename(video))
        if not t:
            return None
        start = float(t[0] or 0)
        end = None if t[1] is None else float(t[1])
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
        return None
    if start < 0 or (end is not None and end <= start) or (not start and end is None):
        return None
    return start, end


def media_seconds(path):
    """Length of a video in seconds (host ffmpeg), or None when it can't be read."""
    probe = subprocess.run([HOST_FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def widen_part(src, trim, label=""):
    """His own part times, widened evenly around the part when it is shorter than WIDEN_TO seconds,
    so its clip is at least CLIP_MIN seconds. Returns (start, end)."""
    start, end = trim
    total = media_seconds(src)
    stop = end if end is not None else total
    if stop is None or stop - start >= WIDEN_TO:
        return trim
    if total is not None and total < WIDEN_TO:
        log(f"PART: the whole video is only {total:.0f} s, so its clip can't reach {CLIP_MIN} s: {label}")
        return (0, None)
    pad = (WIDEN_TO - (stop - start)) / 2
    s, e = start - pad, stop + pad
    if s < 0:
        s, e = 0.0, e - s
    if total is not None and e > total:
        s, e = max(0.0, s - (e - total)), total
    log(f"PART: his part {fmt_t(start)} to {fmt_t(stop)} is {stop - start:.0f} s, widened around it to "
        f"{fmt_t(s)} to {fmt_t(e)} so the clip is at least {CLIP_MIN} s: {label}")
    return (round(s, 2), round(e, 2))


def cut_part(src, work, start, end):
    """Cut the part from start to end out of a video, on the Mac. Frame exact, so it is encoded again
    (near lossless). Returns (path, seconds)."""
    total = media_seconds(src)
    if total is not None:
        if start >= total - 1:
            raise RuntimeError(f"PART: the start time {fmt_t(start)} is past the end of the video ({fmt_t(total)})")
        if end is None or end > total:
            end = total
    out = os.path.join(work, "part.mp4")
    head = [HOST_FFMPEG, "-y", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", src]
    if end is not None:
        head += ["-t", f"{end - start:.3f}"]
    head += ["-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn"]
    tail = ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]
    err = ""
    for video_codec in (["-c:v", "libx264", "-preset", "veryfast", "-crf", "17"],
                        ["-c:v", "h264_videotoolbox", "-b:v", "12M"]):     # the Mac's own encoder, if x264 is missing
        p = subprocess.run(head + video_codec + tail, capture_output=True, text=True, timeout=2 * 3600)
        got = media_seconds(out) if p.returncode == 0 and os.path.exists(out) else None
        if got and got >= 1:
            return out, got
        err = (p.stderr or "")[-300:]
    raise RuntimeError("PART: could not cut the part out of the video: " + err)


def reactor_ids(path=None):
    """Character ids the installed reactor template offers."""
    try:
        with open(path or REACTOR_MANIFEST, encoding="utf-8") as fh:
            return {str(r.get("id")) for r in json.load(fh)
                    if isinstance(r, dict) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", str(r.get("id") or ""))}
    except (OSError, ValueError, TypeError, AttributeError):
        return set()


def reactor_pick(video, is_url, path=None):
    """The reactor character picked for this source on the dashboard, or None."""
    try:
        with open(path or REACTOR_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    if is_url:
        c = (d.get("links") or {}).get(video.strip())
    else:
        c = {os.path.basename(str(k)): v for k, v in (d.get("files") or {}).items()}.get(os.path.basename(video))
    return c if c in reactor_ids() else None


def reactor_info(character, path=None):
    """The installed template's entry for one character ({} when there is none)."""
    try:
        with open(path or REACTOR_MANIFEST, encoding="utf-8") as fh:
            for r in json.load(fh):
                if isinstance(r, dict) and r.get("id") == character:
                    return r
    except (OSError, ValueError, TypeError):
        pass
    return {}


def _number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def reactor_room(character, path=None):
    """Whole seconds a clip must leave free for this character's intro + outro."""
    room = _number(reactor_info(character, path).get("room"))
    return REACTOR_ROOM if room is None else int(min(20, max(REACTOR_ROOM, math.ceil(room))))


def caption_bottom(character, path=None):
    """Row (of 1920) the words must end at for this character, or None to leave them where they are."""
    v = _number(reactor_info(character, path).get("caption_bottom"))
    return int(v) if v is not None and 400 <= v <= 1800 else None


def caption_scale(character, path=None):
    """How much smaller this character wants the words (0.6-1.0), or None to keep OpenShorts' size."""
    v = _number(reactor_info(character, path).get("caption_scale"))
    return float(v) if v is not None and 0.6 <= v <= 1.0 else None


def _fmt(v):
    return f"{v:.2f}".rstrip("0").rstrip(".")


def scale_fs_tags(line, scale):
    """Scale inline font-size tags (\\fs34, \\fs+2) in one Dialogue line. \\fscx/\\fscy are percentages
    and \\fsp is letter spacing, so those are left alone."""
    return re.sub(r"\\fs([+-]?)(\d+(?:\.\d+)?)",
                  lambda m: "\\fs" + m.group(1) + _fmt(float(m.group(2)) * scale), line)


def lift_ass(text, bottom, frame_h=1920, scale=None):
    """The .ass text with its bottom-aligned styles' margin set so the words end at about row `bottom`.
    With `scale` (0.6-1.0) those styles' font size and outline, and inline \\fs tags, are made that much
    smaller first, so the smaller words still end at `bottom`. None when no style could be changed.
    Mid-frame lines (split layout, {\\an5}) keep their place."""
    scale = scale if isinstance(scale, (int, float)) and 0.6 <= scale < 1.0 else None
    m = re.search(r"^PlayResY:\s*(\d+)", text, re.M)
    res_y = int(m.group(1)) if m and int(m.group(1)) > 0 else 288
    fields, out, changed, smaller = ASS_STYLE_FIELDS, [], 0, set()
    for line in text.splitlines():
        low = line.lower()
        if low.startswith("format:") and "marginv" in low and "fontsize" in low:
            fields = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
        elif low.startswith("style:"):
            vals = line.split(":", 1)[1].split(",")
            try:
                if len(vals) != len(fields):
                    raise ValueError
                size = float(vals[fields.index("fontsize")])
                if int(vals[fields.index("alignment")]) in (1, 2, 3):
                    if scale:
                        smaller.add(vals[fields.index("name")].strip().lstrip("*"))
                        size *= scale
                        vals[fields.index("fontsize")] = _fmt(size)
                        for k in ("outline", "shadow"):
                            if k in fields:
                                vals[fields.index(k)] = _fmt(float(vals[fields.index(k)]) * scale)
                    margin = (frame_h - bottom) * res_y / frame_h - CAPTION_GAP * size
                    vals[fields.index("marginv")] = str(int(max(0, round(margin))))
                    line = line.split(":", 1)[0] + ":" + ",".join(vals)
                    changed += 1
            except ValueError:
                pass
        elif smaller and low.startswith("dialogue:"):
            parts = line.split(":", 1)[1].split(",", 9)   # Layer, Start, End, Style, ...
            if len(parts) == 10 and parts[3].strip().lstrip("*") in smaller:
                line = scale_fs_tags(line, scale)
        out.append(line)
    return "\n".join(out) + "\n" if changed else None


def ass_end(text):
    """Clip time (seconds) at which the last caption in an .ass text ends, or None when it has none."""
    last = None
    for line in text.splitlines():
        if line.lower().startswith("dialogue:"):
            parts = line.split(":", 1)[1].split(",", 9)
            m = re.fullmatch(r"\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)\s*", parts[2]) if len(parts) == 10 else None
            if m and parts[9].strip():
                t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                last = t if last is None else max(last, t)
    return last


def speech_end(job_id, clip_file):
    """Where a finished clip's last burned-in words end (clip seconds), or None when that can't be told."""
    try:
        job_dir = os.path.join(REPO, "output", job_id)
        _base, sub, _hook = job_parts(job_dir, clip_file)
        with open(os.path.join(job_dir, sub), encoding="utf-8", errors="replace") as fh:
            return ass_end(fh.read())
    except (OSError, ValueError):
        return None


def png_size(path):
    with open(path, "rb") as fh:
        head = fh.read(24)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("hook picture is not a PNG")
    return struct.unpack(">II", head[16:24])


def job_parts(job_dir, clip_file):
    """What OpenShorts burned a finished clip from: (video to burn onto, .ass file, hook or None).
    Names are relative to the job folder. Raises ValueError when they can't be told for sure."""
    m = re.fullmatch(r"subtitled_(\d+)_(?:hooked_(\d+)_)?(.+)", clip_file)
    if not m:
        raise ValueError("this clip has no burned-in words")
    sub_ts, hook_ts, clean = m.groups()
    subs = [f for f in os.listdir(job_dir) if re.fullmatch(r"autosubs_" + sub_ts + r"_[^_/]+\.ass", f)]
    if len(subs) != 1:
        raise ValueError(f"found {len(subs)} caption files for this clip")
    base, hook = clean, None
    if hook_ts:
        stem = f".hookrecipe_hooked_{hook_ts}_{clean}"
        try:
            with open(os.path.join(job_dir, stem + ".json"), encoding="utf-8") as fh:
                r = json.load(fh)
            w, h = png_size(os.path.join(job_dir, stem + ".png"))
            hook = {"png": stem + ".png", "x": int(r["x"]), "y": int(r["y"]), "w": w, "h": h,
                    "seconds": min(60.0, max(0.5, float(r.get("duration") or 5)))}
        except OSError:
            base = f"hooked_{hook_ts}_{clean}"   # older OpenShorts: the hook is already in this video
        except (ValueError, KeyError, TypeError):
            raise ValueError("the hook title's position couldn't be read")
    if not os.path.isfile(os.path.join(job_dir, base)):
        raise ValueError("the clip without words is no longer on disk")
    return base, subs[0], hook


def hook_row(hook, bottom):
    """Row for the hook title: where OpenShorts put it, or just above the moved words if it would
    reach into them (below the words is the reactor's box, so it never goes there)."""
    top = bottom - CAPTION_BAND - 20
    return max(0, top - hook["h"]) if hook["y"] + hook["h"] > top else hook["y"]


def run_in_job(job_id, cmd, timeout=900):
    """Run a command inside the backend container, in the job's own folder."""
    p = subprocess.run([DOCKER, "exec", "-w", f"/app/output/{job_id}", BACKEND] + cmd,
                       capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(((p.stderr or "").strip().splitlines() or [f"code {p.returncode}"])[-1][:200])


def raise_captions(job_id, clip_file, bottom, n, scale=None):
    """Burn a finished clip again with its words ending at row `bottom` (and `scale` times smaller when
    given). Returns the new file's path (inside the job folder; the caller deletes it with drop_raised).
    Raises when it can't be done."""
    job_dir = os.path.join(REPO, "output", job_id)
    base, sub, hook = job_parts(job_dir, clip_file)
    with open(os.path.join(job_dir, sub), encoding="utf-8", errors="replace") as fh:
        lifted = lift_ass(fh.read(), bottom, scale=scale)
    if not lifted:
        raise ValueError("the caption file has no bottom style to move")
    ass_name, out_name = f"_raised_{n}.ass", f"_raised_{n}.mp4"
    with open(os.path.join(job_dir, ass_name), "w", encoding="utf-8") as fh:
        fh.write(lifted)
    graph = f"[0:v]ass=filename={ass_name}:fontsdir={CONTAINER_FONTS}[v]"
    inputs = ["-i", "./" + base]
    if hook:   # same order as OpenShorts: hook title first, the words burned over it
        graph = (f"[0:v][1:v]overlay={hook['x']}:{hook_row(hook, bottom)}:"
                 f"enable='between(t,0,{hook['seconds']:.2f})',"
                 f"ass=filename={ass_name}:fontsdir={CONTAINER_FONTS}[v]")
        inputs += ["-i", "./" + hook["png"]]
    run_in_job(job_id, ["ffmpeg", "-y", "-loglevel", "error"] + inputs +
               ["-filter_complex", graph, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", out_name])
    out = os.path.join(job_dir, out_name)
    if not os.path.isfile(out) or os.path.getsize(out) < 100000:
        raise RuntimeError("the re-burned clip came out empty")
    return out


def drop_raised(job_id, n):
    for name in (f"_raised_{n}.ass", f"_raised_{n}.mp4"):
        try:
            os.remove(os.path.join(REPO, "output", job_id, name))
        except OSError:
            pass


def reactor_tool():
    for n in REACTOR_TOOLS:
        if os.path.exists(os.path.join(REACTOR_DIR, n)):
            return os.path.join(REACTOR_DIR, n)
    return None


_REACTOR_PY = []


def reactor_python():
    """A Python that has Pillow (this script runs with -I, so user packages aren't visible here)."""
    if not _REACTOR_PY:
        found = None
        for py in (sys.executable, "/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"):
            try:
                if py and subprocess.run([py, "-c", "import PIL"], capture_output=True, timeout=30).returncode == 0:
                    found = py
                    break
            except (OSError, subprocess.TimeoutExpired):
                continue
        _REACTOR_PY.append(found)
    return _REACTOR_PY[0]


def reactor_render(character, src, dest, label, keep_until=None):
    """Write `dest` = `src` with the reactor intro + corner box. Returns True when it worked.
    `keep_until`: clip seconds up to which nothing may be trimmed (where the last words end); passed
    on only to templates that say "end_trim": true."""
    tool = reactor_tool()
    py = reactor_python() if tool else None
    if not py:
        log(f"REACTOR: failed, the reactor tool isn't set up on this Mac: {label}")
        return False
    tmp = os.path.join(os.path.dirname(dest), "." + os.path.basename(dest)[:-4] + ".reactor.mp4")
    cues = tmp + ".cues.json"   # reactor3 notes the moments it reacted to next to its output
    env = dict(os.environ, FFMPEG=HOST_FFMPEG, STRATUS_GEMINI_MODEL=GEMINI_MODEL,
               PATH=os.path.dirname(HOST_FFMPEG) + os.pathsep + os.environ.get("PATH", ""))
    try:
        key = read_key()   # same Gemini key the clipper uses; handed to the tool in its environment only
    except OSError:
        key = ""
    if key:
        env["GEMINI_API_KEY"] = key
    err = ""
    try:
        cmd = [py, tool, "--character", character, "--clip", src, "--out", tmp]
        if _number(keep_until) is not None and keep_until >= 0 and reactor_info(character).get("end_trim") is True:
            cmd += ["--keep-until", f"{keep_until:.2f}"]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=1200, env=env)
        ok = p.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 100000
        err = (p.stderr or "").strip().splitlines()[-1][:200] if (p.stderr or "").strip() else f"code {p.returncode}"
    except (OSError, subprocess.TimeoutExpired) as e:
        ok, err = False, str(e)[:200]
    if not ok:
        for f in (tmp, cues):
            try:
                os.remove(f)
            except OSError:
                pass
        log(f"REACTOR: failed on {os.path.basename(dest)}, kept the plain clip: {label} ({err})")
        return False
    os.replace(tmp, dest)
    if os.path.exists(cues):
        os.replace(cues, dest[:-4] + ".cues.json")
    return True


def mark_reactor(folder, n, character):
    """Note in clips.json that clip n has the reactor, so the dashboard marks it AI-made for TikTok's label."""
    path = os.path.join(folder, "clips.json")
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        d["clips"][n - 1]["reactor"] = character
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(d, fh, indent=1, ensure_ascii=False)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        log(f"REACTOR: could not note the reactor on clip {n} in clips.json ({e})")


def add_reactor(folder, character, label):
    """Put the reactor on every finished clip in a Clips Ready folder (used after the hide steps)."""
    done = 0
    for f in sorted(os.listdir(folder)):
        if re.fullmatch(r"clip\d+\.mp4", f):
            path = os.path.join(folder, f)
            if reactor_render(character, path, path, label):
                done += 1
                mark_reactor(folder, int(f[4:-4]), character)
    log(f"REACTOR: {character} added to {done} clip(s): {label}")
    return done


def docker_run(args, timeout=4 * 3600):
    """Run the stratus-hide image (no network, capped memory). Returns the exit code."""
    cmd = [DOCKER, "run", "--rm", "--network", "none", "--memory=3g", "--cpus=3"] + args
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        log("HIDE: step timed out")
        return 124
    for line in (p.stderr or "").splitlines()[-6:]:
        log("  " + line[:300])
    return p.returncode


def fetch_link_for_hiding(url, work):
    """Download a link with OpenShorts' own downloader inside the running backend,
    so the facecam can be covered before the clip job sees it."""
    rel = os.path.relpath(work, os.path.join(REPO, "output"))
    code = ("import os, sys; sys.path.insert(0, '/app'); import main; "
            "p, t = main.download_youtube_video(os.environ['HIDE_URL'], os.environ['HIDE_DIR'], use_cache=True); "
            "print('HIDE_PATH=' + p); print('HIDE_TITLE=' + (t or ''))")
    p = subprocess.run([DOCKER, "exec", "-e", "HIDE_URL=" + url, "-e", "HIDE_DIR=/app/output/" + rel,
                        BACKEND, "python", "-c", code], capture_output=True, text=True, timeout=3 * 3600)
    path = title = ""
    for line in (p.stdout or "").splitlines():
        if line.startswith("HIDE_PATH="):
            path = line[len("HIDE_PATH="):].strip()
        elif line.startswith("HIDE_TITLE="):
            title = line[len("HIDE_TITLE="):].strip()
    if p.returncode != 0 or not path:
        raise RuntimeError("download failed: " + (p.stderr or "")[-300:])
    host = os.path.join(work, os.path.relpath(path, "/app/output/" + rel))
    if not os.path.exists(host):
        raise RuntimeError("downloaded file not found on the Mac: " + host)
    return host, title


def hide_face(src, work):
    """Returns (exit_code, hidden_path). 0 = ok, 3 = streamer fills the screen."""
    name = os.path.basename(src)
    out = name + ".hidden.mp4"
    rc = docker_run(["-v", os.path.dirname(os.path.abspath(src)) + ":/in:ro", "-v", work + ":/out",
                     HIDE_IMAGE, "python", HIDE_TOOL, "face", "/in/" + name, "/out/" + out,
                     "--report", "/out/" + name + ".hide.json"])
    hidden = os.path.join(work, out)
    if rc == 0 and not os.path.exists(hidden):
        rc = 1
    return rc, hidden


def mute_on_host(path):
    tmp = path[:-4] + ".muted.mp4"
    subprocess.run([HOST_FFMPEG, "-y", "-loglevel", "error", "-i", path, "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=stereo", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                    "-shortest", "-movflags", "+faststart", tmp], check=True, timeout=600)
    os.replace(tmp, path)


def hide_voice(folder, label):
    """Strip the voice from every clipN.mp4 in a Clips Ready folder, one at a time."""
    clips = sorted(f for f in os.listdir(folder) if re.fullmatch(r"clip\d+\.mp4", f))
    for f in clips:
        nv = f[:-4] + ".nv.mp4"
        rc = docker_run(["-v", folder + ":/w", HIDE_IMAGE, "python", HIDE_TOOL, "voice", "/w/" + f, "/w/" + nv],
                        timeout=3600)
        if rc in (0, 4) and os.path.exists(os.path.join(folder, nv)):
            os.replace(os.path.join(folder, nv), os.path.join(folder, f))
            if rc == 4:
                log(f"HIDE: muted {f[:-4]} (voice split failed): {label}")
        else:
            # never leave his voice in a clip: mute it on the Mac instead
            try:
                os.remove(os.path.join(folder, nv))
            except OSError:
                pass
            try:
                mute_on_host(os.path.join(folder, f))
                log(f"HIDE: muted {f[:-4]} (voice step failed, code {rc}): {label}")
            except Exception as e:
                os.remove(os.path.join(folder, f))
                log(f"HIDE: removed {f[:-4]} (couldn't hide the voice: {e}): {label}")
    with open(os.path.join(folder, "hidden.txt"), "w", encoding="utf-8") as fh:
        fh.write("Streamer hidden: facecam covered before clipping, voice removed from each clip "
                 "(Stratus House, %s).\n" % time.strftime("%Y-%m-%d %H:%M"))


def clip_frames(path, n=4):
    """n small JPEG frames spread across a clip (host ffmpeg), as bytes."""
    import tempfile
    out = []
    probe = subprocess.run([HOST_FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", probe)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 30.0
    with tempfile.TemporaryDirectory() as td:
        for i in range(n):
            t = dur * (i + 0.5) / n
            f = os.path.join(td, f"f{i}.jpg")
            subprocess.run([HOST_FFMPEG, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", path, "-frames:v", "1",
                            "-vf", "scale=512:-2", "-q:v", "5", f], timeout=60)
            if os.path.exists(f):
                with open(f, "rb") as fh:
                    out.append(fh.read())
    return out


def gemini_call(body, key, timeout):
    """One generateContent request; returns Gemini's answer as a dict.
    When the usual model is too busy (503, or no answer in time) the backup model is asked instead, and for
    the next 10 minutes it is asked first, so a busy spell doesn't cost a lost call for every clip."""
    models = [GEMINI_MODEL]
    if GEMINI_BACKUP and GEMINI_BACKUP != GEMINI_MODEL:
        models.append(GEMINI_BACKUP)
        if time.time() < _GEM["busy_until"]:
            models.reverse()
    for n, model in enumerate(models):
        req = urllib.request.Request(f"{GEMINI_URL}/{model}:generateContent", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 503 or n == len(models) - 1:
                raise
        except OSError as e:           # a time-out or a dropped line (URLError is an OSError too)
            if "timed out" not in str(e).lower() or n == len(models) - 1:
                raise
        if model == GEMINI_MODEL:
            if time.time() >= _GEM["busy_until"]:
                log(f"GEMINI: {GEMINI_MODEL} is too busy, asking the backup model {GEMINI_BACKUP}")
            _GEM["busy_until"] = time.time() + 600


def is_gameplay(path, key):
    """True when at least 3 of 4 frames show the game. None if the check itself failed."""
    import base64
    frames = clip_frames(path)
    if not frames:
        return None
    parts = [{"text": GAME_PROMPT.format(n=len(frames))}] + [
        {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(b).decode()}} for b in frames]
    body = json.dumps({"contents": [{"parts": parts}],
                       "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}).encode()
    for attempt in range(3):
        try:
            data = gemini_call(body, key, 90)
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            votes = [bool(v) for v in json.loads(re.search(r"\{.*\}", text, re.S).group(0))["gameplay"]]
            return sum(votes) >= max(1, len(votes) - 1)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 2:
                time.sleep(20)
                continue
            log(f"GAMEPLAY: check failed (HTTP {e.code})")
            return None
        except Exception as e:
            log(f"GAMEPLAY: check failed ({str(e)[:120]})")
            return None
    return None


def clip_audio(path):
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        f = os.path.join(td, "a.mp3")
        subprocess.run([HOST_FFMPEG, "-y", "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", "22050",
                        "-b:a", "48k", f], timeout=120)
        if os.path.exists(f):
            with open(f, "rb") as fh:
                return fh.read()
    return None


def big_moment(path, key):
    """Gemini's verdict for one candidate: dict(conversation, big, score, kind, why), or None if the check failed."""
    import base64
    audio = clip_audio(path)
    frames = clip_frames(path)
    if not audio:
        return None
    parts = [{"text": BIG_PROMPT.format(n=len(frames))},
             {"inline_data": {"mime_type": "audio/mp3", "data": base64.b64encode(audio).decode()}}] + [
        {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(b).decode()}} for b in frames]
    body = json.dumps({"contents": [{"parts": parts}],
                       "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}).encode()
    for attempt in range(3):
        try:
            data = gemini_call(body, key, 120)
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            v = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
            return {"conversation": bool(v.get("conversation")), "big": bool(v.get("big")),
                    "score": int(v.get("score") or 0), "kind": str(v.get("kind") or "")[:30],
                    "why": str(v.get("why") or "")[:160]}
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 2:
                time.sleep(20)
                continue
            log(f"BIGMOMENT: check failed (HTTP {e.code})")
            return None
        except Exception as e:
            log(f"BIGMOMENT: check failed ({str(e)[:120]})")
            return None
    return None


def pick_big_moments(order, clips, job_id, key, name):
    """Order of candidates to keep. Conversation videos keep only big moments (best first)."""
    verdicts = {}
    for i in order:
        f = os.path.basename((clips[i].get("video_url") or "").split("?")[0])
        v = big_moment(os.path.join(REPO, "output", job_id, f), key)
        verdicts[i] = v
        if v is None:
            log(f"BIGMOMENT: candidate {i} -> check failed")
        else:
            log(f"BIGMOMENT: candidate {i} -> {'conversation' if v['conversation'] else 'not conversation'}, "
                f"{'BIG' if v['big'] else 'small'} {v['score']}/10 {v['kind']}: {v['why']}")
    checked = [v for v in verdicts.values() if v]
    if not checked:
        raise RuntimeError(f"BIGMOMENT: check failed for every clip: {name}")
    if sum(1 for v in checked if v["conversation"]) * 2 < len(checked):
        return order   # not a conversation video: normal picks
    big = [i for i in order if verdicts[i] and verdicts[i]["big"] and verdicts[i]["score"] >= BIG_MIN_SCORE]
    if not big:
        raise RuntimeError(f"BIGMOMENT: no big moment found: {name}")
    big.sort(key=lambda i: (-verdicts[i]["score"], order.index(i)))
    for i in big:
        clips[i]["big_moment"] = verdicts[i]
    return big


def job_transcript(job_id):
    """The lines OpenShorts heard in a job's video: [{"start", "end", "text"}], or [] when it kept none."""
    import glob
    for meta in sorted(glob.glob(os.path.join(REPO, "output", job_id, "*_metadata.json"))):
        try:
            with open(meta, encoding="utf-8") as fh:
                segs = (json.load(fh).get("transcript") or {}).get("segments") or []
            out = [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s.get("text") or "").strip()}
                   for s in segs if str(s.get("text") or "").strip()]
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if out:
            return out
    return []


def job_source(job_id, source):
    """The full video a job was made from, as a file on the Mac, or None."""
    if not source.startswith(("http://", "https://")):
        return source if os.path.isfile(source) else None
    import glob
    for meta in sorted(glob.glob(os.path.join(REPO, "output", job_id, "*_metadata.json"))):
        for ext in (".mp4", ".mkv", ".webm", ".mov"):
            if os.path.isfile(meta[:-len("_metadata.json")] + ext):
                return meta[:-len("_metadata.json")] + ext
    return None


def ask_gemini(parts, key, tag, timeout=45, tries=4):
    """Gemini's JSON answer as a dict, or None when the call failed (logged under tag).
    A busy Gemini (time-out, 429, 500, 503) is asked again, a little later each time."""
    body = json.dumps({"contents": [{"parts": parts}],
                       "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}).encode()
    why = ""
    for attempt in range(tries):
        if attempt:
            time.sleep(10 * attempt)
        try:
            data = gemini_call(body, key, timeout)
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            v = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
            if isinstance(v, dict):
                return v
            why = "the answer was not in the form asked for"
        except urllib.error.HTTPError as e:
            why = f"HTTP {e.code}"
            if e.code not in (429, 500, 503):
                break
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            why = str(e)[:120] or type(e).__name__       # a time-out or a dropped line is an OSError
    log(f"{tag}: check failed ({why})")
    return None


def point_bounds(segs, start, end, cap, key):
    """Where the whole point around a clip begins and ends, from the transcript.
    Returns (start, end, ending words, why) in seconds of the full video, or None to leave the clip as it is."""
    idx = [k for k, s in enumerate(segs) if s["end"] > start - POINT_BEFORE and s["start"] < end + POINT_AFTER]
    if len(idx) < 3:
        return None
    a = next((k for k in idx if segs[k]["end"] > start + 0.2), idx[0])
    b = next((k for k in reversed(idx) if segs[k]["start"] < end - 0.2), idx[-1])
    num = {k: n for n, k in enumerate(idx, 1)}
    lines = "\n".join(f"{num[k]} | {segs[k]['start']:.1f} | {segs[k]['text']}" for k in idx)
    v = ask_gemini([{"text": POINT_PROMPT.format(a=num[a], b=num[max(a, b)], cap=int(cap)) + "\n\n" + lines}], key, "POINT")
    if v is None:
        return None                       # Gemini could not be reached; already logged
    try:
        nf, nl = int(v["first"]), int(v["last"])
    except (KeyError, ValueError, TypeError):
        log(f"POINT: answer not usable ({json.dumps(v, ensure_ascii=False)[:160]})")
        return None
    if not (1 <= nf <= nl <= len(idx)):
        log(f"POINT: answer not usable (lines {nf} to {nl} of {len(idx)})")
        return None
    first, last = idx[nf - 1], idx[nl - 1]
    s, e = segs[first]["start"], segs[last]["end"]
    if min(e, end) - max(s, start) < min(end - start, e - s) / 3:
        log(f"POINT: answer not usable ({fmt_t(s)} to {fmt_t(e)} is a different moment)")
        return None                       # it wandered off to a different moment
    room = cap - 0.8                      # leaves space for a little air around the words
    if e - s > room:
        # The whole point is too long for one clip: keep the ENDING and start at the earliest line
        # that fits, so as much of the lead-in as possible stays. (Starting later at a tidy sentence
        # start was tried on his debate and dropped the question the reply was about. The prompt asks
        # for LATE only so that Gemini does not shorten the point from its end; it is not used.)
        whole = e - s
        while first < last and e - segs[first]["start"] > room:
            first += 1
        log(f"POINT: the whole point is {whole:.0f} s ({fmt_t(s)} to {fmt_t(e)}), too long for one clip: "
            f"kept the ending, starts at {fmt_t(segs[first]['start'])}")
    if e - segs[first]["start"] < WIDEN_TO:
        # too short for a clip of 61 s or more: take in whole lines before and after it, in turn
        short = e - segs[first]["start"]
        first, last = widen_lines(segs, first, last, WIDEN_TO, idx[0], idx[-1])
        e = segs[last]["end"]
        log(f"POINT: the point is {short:.0f} s, widened around it to {fmt_t(segs[first]['start'])}-{fmt_t(e)} "
            f"({e - segs[first]['start']:.0f} s) so the clip is at least {CLIP_MIN} s")
    s = segs[first]["start"]
    if e - s > room or e - s < 5:
        log(f"POINT: answer not usable ({fmt_t(s)} to {fmt_t(e)} is {e - s:.1f} s)")
        return None
    before = segs[first - 1]["end"] if first > 0 else 0.0
    after = segs[last + 1]["start"] if last + 1 < len(segs) else e + 9
    s2 = max(0.0, min(s, max(s - 0.25, before + 0.02)))      # a little air, without the neighbour's words
    e2 = max(e, min(e + 0.4, after - 0.02))
    return s2, e2, str(v.get("ending") or "")[:80], str(v.get("why") or "")[:160]


def recut(api, source_file, start, end, cap):
    """Send one stretch of the full video through OpenShorts again as ONE clip that fills it.
    Returns the new clip (its times are in the full video, "_job" is its job) and the seconds missing at its end."""
    work = os.path.join(HIDE_WORK, "point" + time.strftime("_%H%M%S"))
    os.makedirs(work, exist_ok=True)
    try:
        part_file, seconds = cut_part(source_file, work, start, end)
        low = round(max(5.0, seconds - POINT_SLACK), 1)
        body = {"acknowledged": True, "output_format": "vertical", "captions": True, "auto_hook": True,
                "target_clips": 1, "clip_min_seconds": low,
                "clip_max_seconds": max(int(cap), int(math.ceil(low + 5))),     # OpenShorts wants max 5 s above min
                "upload_id": upload(api, part_file)}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    jid = api.call("POST", "/api/process", json.dumps(body).encode(), {"Content-Type": "application/json"})["job_id"]
    log(f"POINT: job {jid} started")
    got = (wait_job(api, jid, 45 * 60).get("result") or {}).get("clips") or []
    if not got:
        raise RuntimeError("the re-cut came back with no clip")
    c = dict(max(got, key=lambda x: float(x.get("end") or 0) - float(x.get("start") or 0)))
    rel_s, rel_e = float(c.get("start") or 0), float(c.get("end") or 0)
    c["_job"], c["start"], c["end"] = jid, start + rel_s, start + rel_e
    return c, seconds - rel_e


def widen_lines(segs, first, last, want, lo, hi):
    """Transcript lines first..last, with whole lines added before and after in turn (the side that has
    grown less goes next) until they span `want` seconds or lines lo..hi run out. Returns (first, last)."""
    s0, e0 = segs[first]["start"], segs[last]["end"]
    while segs[last]["end"] - segs[first]["start"] < want:
        can_b, can_a = first > lo, last < hi
        if not (can_b or can_a):
            break
        if can_b and (not can_a or s0 - segs[first]["start"] <= segs[last]["end"] - e0):
            first -= 1
        else:
            last += 1
    return first, last


def widen_times(segs, start, end, want, total):
    """A stretch of at least `want` seconds around start..end of the full video, as even as the video allows.
    Snapped to whole transcript lines when there are any. Returns (start, end)."""
    total = total or end
    inside = [k for k, x in enumerate(segs) if x["end"] > start + 0.2 and x["start"] < end - 0.2]
    if inside:
        first, last = widen_lines(segs, inside[0], inside[-1], want, 0, len(segs) - 1)
        start, end = min(start, segs[first]["start"]), max(end, segs[last]["end"])
    if end - start < want:      # no more lines (music, game sound): widen by plain seconds
        pad = (want - (end - start)) / 2
        start, end = start - pad, end + pad
        if start < 0:
            start, end = 0.0, end - start
        if end > total:
            start, end = max(0.0, start - (end - total)), total
    return max(0.0, start - 0.25), min(total, end + 0.4)    # a little air, like a whole point


def widen_short(api, order, clips, job_id, source):
    """Every kept clip shorter than CLIP_MIN is widened to WIDEN_TO seconds around its moment and cut again
    (the same path as the whole point). Changes clips in place; returns the order without clips that would
    now repeat another one. If a re-cut fails, the clip OpenShorts made is kept and the log says so."""
    def secs(c):
        return float(c.get("end") or 0) - float(c.get("start") or 0)
    if not any(secs(clips[i]) < CLIP_MIN for i in order):
        return order
    src = job_source(job_id, source)
    if not src:
        log(f"LENGTH: no full video for this job, clips under {CLIP_MIN} s left as OpenShorts cut them")
        return order
    segs, total = job_transcript(job_id), media_seconds(src)
    keep = []
    for i in order:
        c = clips[i]
        s0, e0 = float(c.get("start") or 0), float(c.get("end") or 0)
        if e0 - s0 >= CLIP_MIN:
            keep.append(i)
            continue
        try:
            s, e = widen_times(segs, s0, e0, WIDEN_TO, total)
            if e - s < CLIP_MIN:
                log(f"LENGTH: candidate {i} -> left at {e0 - s0:.1f} s (the whole video is only {total or 0:.0f} s)")
                keep.append(i)
                continue
            twin = next((j for j in keep if min(e, float(clips[j].get("end") or 0))
                         - max(s, float(clips[j].get("start") or 0)) > (e - s) / 2), None)
            if twin is not None:
                log(f"LENGTH: candidate {i} -> dropped: widened to {fmt_t(s)}-{fmt_t(e)} it would repeat candidate {twin}")
                continue
            log(f"LENGTH: candidate {i} -> {fmt_t(s0)}-{fmt_t(e0)} is {e0 - s0:.1f} s, widened around it to "
                f"{fmt_t(s)}-{fmt_t(e)} ({e - s:.1f} s)")
            progress("point")
            new, _lost = recut(api, src, s, e, CLIP_MAX)
            got = secs(new)
            covers = min(new["end"], e0) - max(new["start"], s0) >= 0.8 * (e0 - s0)
            if not covers or got <= e0 - s0:
                log(f"LENGTH: candidate {i} -> the re-cut came back {got:.1f} s and misses the moment, kept the clip OpenShorts made")
                keep.append(i)
                continue
            for k in ("big_moment", "predicted_score", "whole_point"):
                if c.get(k) is not None:
                    new[k] = c[k]
            new["widened"] = {"was": [s0, e0]}
            clips[i] = new
            keep.append(i)
            log(f"LENGTH: candidate {i} -> re-cut done, {fmt_t(new['start'])} to {fmt_t(new['end'])} ({got:.1f} s)"
                + ("" if got >= CLIP_MIN else f", still under {CLIP_MIN} s"))
        except Exception as ex:
            log(f"LENGTH: candidate {i} -> could not re-cut, kept the clip OpenShorts made ({str(ex)[:200]})")
            keep.append(i)
    return keep


def whole_points(api, order, clips, job_id, source, key, cap):
    """Give every kept big moment its whole point (see "the whole point" at the top). Changes clips in place."""
    segs, src = job_transcript(job_id), job_source(job_id, source)
    if not segs or not src:
        log("POINT: no transcript or no full video for this job, clips left as OpenShorts cut them")
        return
    for i in order:
        c = clips[i]
        if not c.get("big_moment"):
            continue
        s0, e0 = float(c.get("start") or 0), float(c.get("end") or 0)
        try:
            found = point_bounds(segs, s0, e0, cap, key)
            if not found:
                log(f"POINT: candidate {i} -> left as it is (no clear answer)")
                continue
            s, e, ending, why = found
            if abs(s - s0) <= POINT_SHIFT and abs(e - e0) <= POINT_SHIFT:
                log(f"POINT: candidate {i} -> already the whole point ({fmt_t(s0)} to {fmt_t(e0)})")
                continue
            twin = next((j for j in order if j != i and min(e, float(clips[j].get("end") or 0))
                         - max(s, float(clips[j].get("start") or 0)) > (e - s) / 2), None)
            if twin is not None:
                log(f"POINT: candidate {i} -> left as it is ({fmt_t(s)} to {fmt_t(e)} would repeat candidate {twin})")
                continue
            log(f"POINT: candidate {i} -> {fmt_t(s0)}-{fmt_t(e0)} becomes {fmt_t(s)}-{fmt_t(e)} "
                f"({e - s:.1f} s), ends on \"{ending}\": {why}")
            progress("point")
            new, lost = recut(api, src, s, e, cap)
            if lost > 2.0:
                log(f"POINT: candidate {i} -> the re-cut lost {lost:.1f} s of the ending, kept the clip OpenShorts made")
                continue
            new["big_moment"], new["predicted_score"] = c["big_moment"], c.get("predicted_score")
            new["whole_point"] = {"was": [s0, e0], "ending": ending, "why": why}
            clips[i] = new
            log(f"POINT: candidate {i} -> re-cut done, {fmt_t(new['start'])} to {fmt_t(new['end'])} "
                f"(starts {new['start'] - s:.1f} s into the point, ends {max(0.0, lost):.1f} s before its end)")
        except Exception as ex:
            log(f"POINT: candidate {i} -> could not re-cut, kept the clip OpenShorts made ({str(ex)[:200]})")


def show_points(folder, key):
    """--points: say where the whole point of each big moment in a Clips Ready folder is. Cuts and changes nothing."""
    with open(os.path.join(folder, "clips.json"), encoding="utf-8") as fh:
        d = json.load(fh)
    segs = job_transcript(d["job_id"])
    print(f"job {d['job_id']}: {len(segs)} transcript lines, full video: {job_source(d['job_id'], d.get('source') or '')}")
    for n, c in enumerate(d.get("clips") or [], 1):
        s0, e0 = float(c.get("start") or 0), float(c.get("end") or 0)
        for cap in (CLIP_MAX,):
            found = point_bounds(segs, s0, e0, cap, key) if segs else None
            print(f"\nclip {n}, limit {cap} s: was {fmt_t(s0)}-{fmt_t(e0)} ({e0 - s0:.1f} s)")
            if not found:
                print("   no clear answer: it would be left as it is")
                continue
            s, e, ending, why = found
            same = abs(s - s0) <= POINT_SHIFT and abs(e - e0) <= POINT_SHIFT
            print(f"   whole point {fmt_t(s)}-{fmt_t(e)} ({e - s:.1f} s){' = same, no re-cut' if same else ' = RE-CUT'}: {why}")
            inside = [x for x in segs if x["end"] > s and x["start"] < e]
            for x in inside[:3] + ([{"start": 0, "text": "..."}] if len(inside) > 9 else []) + inside[3:][-6:]:
                print(f"   {fmt_t(x['start']) if x['text'] != '...' else '':>8} {x['text']}")
            was_end = [x for x in segs if x["start"] < e0 and x["end"] > e0 - 6]
            print("   the old clip ended on:", " ".join(x["text"] for x in was_end)[-140:])


MEDIA_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".m4a", ".mp3", ".wav", ".aac", ".opus", ".ogg")


def scrub_job_media(job_id):
    """Delete the job's own clip/source copies: they still carry his voice."""
    root = os.path.join(REPO, "output", job_id)
    n = 0
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if f.lower().endswith(MEDIA_EXT):
                try:
                    os.remove(os.path.join(dirpath, f))
                    n += 1
                except OSError:
                    pass
    return n


def fmt_t(s):
    s = float(s or 0)
    return f"{int(s // 60)}:{s % 60:04.1f}"


def safe_name(name):
    base = os.path.splitext(os.path.basename(name))[0]
    return re.sub(r'[/:\\]+', "-", base).strip() or "video"


def hashtags(clip):
    text = " ".join(str(clip.get(k) or "") for k in
                    ("video_description_for_tiktok", "video_description_for_instagram"))
    tags = []
    for t in re.findall(r"#\w+", text):
        if t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    for t in ("#shorts", "#reels", "#fyp", "#viral"):
        if len(tags) >= 3:
            break
        if t not in tags:
            tags.append(t)
    return " ".join(tags[:5])


def draft_caption(clip):
    hook = (clip.get("viral_hook_text") or "").strip()
    desc = (clip.get("video_description_for_instagram")
            or clip.get("video_description_for_tiktok") or "").strip()
    desc = re.sub(r"\s*#\w+", "", desc).strip()
    cta = "Follow for more and drop a comment with your take 👇"
    parts = [p for p in (hook, desc) if p]
    return " — ".join(parts) + f"\n{cta}\n{hashtags(clip)}"


def write_md(folder, source, rows):
    lines = [f"# Clips from {source}", "",
             "Nothing has been posted. Review, then tell Claude which to post.", "",
             "| # | Source start–end | Length (s) | Hook line | Score | File |",
             "|---|---|---|---|---|---|"]
    for r in rows:
        star = " ⭐ top pick" if r["n"] == 1 else ""
        lines.append(f"| {r['n']}{star} | {fmt_t(r['start'])}–{fmt_t(r['end'])} | "
                     f"{r['len']:.1f} | {r['hook'] or '—'} | {r['score']} | {r['file']} |")
    lines += ["", "## Draft captions", ""]
    for r in rows:
        lines += [f"### Clip {r['n']}", "", r["caption"], ""]
    with open(os.path.join(folder, "clips.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def thumbnail(clip_host_path, job_id, clip_file, dest):
    """ffmpeg frame at 1 s, run inside the backend container (host has no ffmpeg)."""
    inside = f"/app/output/{job_id}/{clip_file}"
    tmp = f"/app/output/{job_id}/_thumb_{os.path.splitext(clip_file)[0]}.jpg"
    subprocess.run([DOCKER, "exec", BACKEND, "ffmpeg", "-y", "-loglevel", "error",
                    "-ss", "1", "-i", inside, "-frames:v", "1", "-q:v", "2", tmp],
                   check=True, timeout=120)
    shutil.move(os.path.join(REPO, "output", job_id, os.path.basename(tmp)), dest)


def collect(api, status, source, display=None, game_key=None, big_key=None, reactor=None, part=None, cap=CLIP_MAX,
            widen=True):
    """part: (start in the full video, seconds of the cut part, True when it must be one clip that fills it).
    cap: the longest a clip may be in this run, in seconds. widen: clips under CLIP_MIN are widened and cut
    again (off for "Hide the streamer": a re-cut would use the video before the streamer was hidden)."""
    job_id = status["job_id"]
    clips = (status.get("result") or {}).get("clips") or []
    if not clips:
        raise RuntimeError("job finished with no clips")
    order = sorted(range(len(clips)),
                   key=lambda i: (-(float(clips[i].get("predicted_score") or -1)), i))
    name = display or source
    if game_key or big_key:
        progress("check")
    if not display and source.startswith(("http://", "https://")):
        import glob
        meta = glob.glob(os.path.join(REPO, "output", job_id, "*_metadata.json"))
        name = os.path.basename(meta[0])[:-len("_metadata.json")] if meta else "link " + job_id[:8]
    if game_key:
        keep = []
        for i in order:
            f = os.path.basename((clips[i].get("video_url") or "").split("?")[0])
            ok = is_gameplay(os.path.join(REPO, "output", job_id, f), game_key)
            log(f"GAMEPLAY: candidate {i} -> {'game play' if ok else ('not game play' if ok is False else 'check failed')}")
            if ok:
                keep.append(i)
            if len(keep) >= TOP_N:
                break
        if not keep:
            raise RuntimeError("GAMEPLAY: no game play moments found in this video")
        order = keep
    elif big_key:
        order = pick_big_moments(order, clips, job_id, big_key, os.path.basename(name).replace("_", " "))
    order = order[:TOP_N]
    if big_key and not part and any(clips[i].get("big_moment") for i in order):
        whole_points(api, order, clips, job_id, source, big_key, cap)   # conversations: each clip holds the whole point
    if widen and not part:
        order = widen_short(api, order, clips, job_id, source)        # every clip at least CLIP_MIN seconds
    if not order:
        raise RuntimeError("no clip left after widening the short ones")
    offset = part[0] if part else 0.0
    if part and part[2]:
        # his own part: keep the one clip that covers the most of it, and note how much that is
        order = sorted(order, key=lambda i: -(float(clips[i].get("end") or 0) - float(clips[i].get("start") or 0)))[:1]
        s, e = float(clips[order[0]].get("start") or 0), float(clips[order[0]].get("end") or 0)
        log(f"PART: the clip covers {fmt_t(s)} to {fmt_t(e)} of his {part[1]:.1f} s part ({e - s:.1f} s): {os.path.basename(name)}")
    bottom = caption_bottom(reactor) if reactor else None
    scale = caption_scale(reactor) if bottom else None
    folder = os.path.join(OUT_ROOT, safe_name(name))
    if os.path.exists(folder):
        folder += time.strftime(" %Y-%m-%d %H%M")
    os.makedirs(folder)
    progress("finish", folder=folder, n=0, total=len(order))
    rows = []
    for n, i in enumerate(order, 1):
        progress("finish", n=n)
        c = clips[i]
        rel = c.get("video_url") or ""
        clip_file = os.path.basename(rel.split("?")[0])
        cjob = c.get("_job") or job_id       # a clip re-cut to its whole point lives in its own job folder
        src = os.path.join(REPO, "output", cjob, clip_file)
        if not os.path.exists(src):
            raise RuntimeError(f"clip file missing on disk: {src}")
        dest = os.path.join(folder, f"clip{n}.mp4")
        # with a reactor the clip lands in Clips Ready already finished, never as a plain clip first
        added = False
        if reactor:
            label, base = os.path.basename(name), src
            try:
                if bottom:   # his box sits at the bottom: the words go just above it first
                    base = raise_captions(cjob, clip_file, bottom, n, scale)
                added = reactor_render(reactor, base, dest, label, speech_end(cjob, clip_file))
            except Exception as e:
                log(f"REACTOR: failed to move the words above him on clip {n}, kept the plain clip: "
                    f"{label} ({str(e)[:200]})")
            finally:
                drop_raised(cjob, n)
        if added:
            c["reactor"] = reactor      # the dashboard marks this clip AI-made for TikTok's label
            log(f"REACTOR: {reactor} added to clip {n}: {os.path.basename(name)}")
        else:
            shutil.copy2(src, dest)
        try:
            thumbnail(src, cjob, clip_file, os.path.join(folder, f"clip{n}.jpg"))
        except Exception as e:
            log(f"thumbnail {n} failed: {e}")
        s, e = float(c.get("start") or 0) + offset, float(c.get("end") or 0) + offset   # times in the full video
        rows.append({"n": n, "start": s, "end": e, "len": e - s,
                     "hook": (c.get("viral_hook_text") or "").replace("|", "/"),
                     "score": c.get("predicted_score", "—"),
                     "file": f"clip{n}.mp4", "caption": draft_caption(c)})
        if c.get("big_moment"):
            rows[-1]["hook"] = (rows[-1]["hook"] + " [" + c["big_moment"]["kind"] + "]").strip()
    write_md(folder, display or os.path.basename(source), rows)
    json.dump({"job_id": job_id, "source": source, "clips": [clips[i] for i in order]},
              open(os.path.join(folder, "clips.json"), "w"), indent=1, ensure_ascii=False)
    return folder


def notify(msg):
    msg = msg.replace("\\", "/").replace('"', "'")
    subprocess.run(["osascript", "-e",
                    f'display notification "{msg}" with title "OpenShorts" sound name "Glass"'])


def main():
    video = sys.argv[1]
    dry = "--dry-run" in sys.argv
    quiet = "--quiet" in sys.argv
    is_url = video.startswith(("http://", "https://"))
    key = read_key()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is empty in autopilot-keys.env")
    if "--points" in sys.argv:      # look only: where is the whole point of each big moment in a Clips Ready folder
        show_points(video, key)
        return
    api = Api(key)
    api.call("GET", "/health/ready")
    if dry:
        log(f"DRY RUN ok: would process {video} (API healthy, key present). Nothing uploaded.")
        notify("Dry run OK: Clip Inbox autopilot is working. Message Claude.")
        return
    progress("start", video=video, is_url=is_url, started=time.time())
    body = {"acknowledged": True, "output_format": "vertical", "captions": True, "auto_hook": True,
            "clip_min_seconds": CLIP_ASK_MIN, "clip_max_seconds": CLIP_MAX, "target_clips": TOP_N}
    hide = hide_flagged(video, is_url)
    game = hide_flagged(video, is_url, GAME_FILE)
    reactor = reactor_pick(video, is_url)
    trim = trim_pick(video, is_url)
    cap = body["clip_max_seconds"]     # the longest a clip may be in this run (a reactor's intro comes on top)
    if game:
        body["target_clips"] = GAME_CANDIDATES   # more candidates, keep the best 3 that show the game
    elif not hide:
        body["target_clips"] = TALK_CANDIDATES   # more candidates, keep only the big moments of conversations
        if OPENSHORTS_HINT_FIELD:
            body[OPENSHORTS_HINT_FIELD] = BIG_HINT
    display = None
    part = None     # (start in the full video, seconds of the cut part, one clip that fills it?)
    if hide or trim:
        label = video if is_url else os.path.basename(video)
        work = os.path.join(HIDE_WORK, re.sub(r"[^A-Za-z0-9_-]+", "_", safe_name(label))[:60] + time.strftime("_%H%M%S"))
        os.makedirs(work, exist_ok=True)
        progress("hide" if hide else "fetch")
        try:
            try:
                if is_url:
                    src, title = fetch_link_for_hiding(video, work)
                    display = title or None
                else:
                    src = video
                    display = os.path.basename(video)
            except Exception as e:
                if not hide:
                    raise                    # a plain failure: reported and marked done, like any other link
                log(f"HIDE: failed: {label} ({str(e)[:200]})")
                sys.exit(EXIT_RETRY)         # never clip it unhidden: left in the queue
            if trim:
                progress("trim")
                trim = widen_part(src, trim, label)
                src, seconds = cut_part(src, work, trim[0], trim[1])
                part = (trim[0], seconds, seconds <= body["clip_max_seconds"] + 0.5)
                how = "one clip that fills it" if part[2] else \
                    ("the best clip inside it" if seconds <= PART_ONE_MAX else "the best moments inside it")
                log(f"PART: cut {fmt_t(trim[0])} to {fmt_t(trim[0] + seconds)} ({seconds:.1f} s), {how}: {label}")
            if hide:
                progress("hide")
                try:
                    rc, src = hide_face(src, work)
                except Exception as e:
                    log(f"HIDE: failed: {label} ({str(e)[:200]})")
                    sys.exit(EXIT_RETRY)
                if rc == 3:
                    log(f"HIDE: can't hide streamer (he fills the screen): {label}")
                    sys.exit(1)   # marked processed: skipped on purpose
                if rc != 0:
                    log(f"HIDE: failed: {label} (code {rc})")
                    sys.exit(EXIT_RETRY)
                log(f"HIDE: facecam step done: {label}")
            progress("upload")
            body["upload_id"] = upload(api, src)
        finally:
            shutil.rmtree(work, ignore_errors=True)   # source copies still have his voice
        if hide:
            body["layouts"] = ["none"]   # plain crop: no camera band / split layout
            body["captions"] = False     # no burned-in subtitles of his speech: he writes his own caption
            body["auto_hook"] = False    # no hook title card either
    elif is_url:
        body["url"] = video
    else:
        progress("upload")
        body["upload_id"] = upload(api, video)
    own = bool(part and part[1] <= PART_ONE_MAX)    # a short part is one moment he picked himself
    if own:
        body["target_clips"] = 1
        game = False    # no game-play or big-moment check on top of his own pick
        if part[2]:
            # OpenShorts wants clip_max at least 5 s above clip_min; the cut part itself is the real upper limit
            body["clip_min_seconds"] = max(5, int(part[1]) - PART_SLACK)
            body["clip_max_seconds"] = max(body["clip_max_seconds"], body["clip_min_seconds"] + 5)
    name = video if is_url else os.path.basename(video)
    # Only a link can simply be handed in again. A video right behind one that was just left busy gets one try.
    tries = len(BUSY_WAITS) + 1 if "url" in body and not busy_recent() else 1
    for attempt in range(1, tries + 1):
        try:
            run_job(api, body, video, quiet, display, key, hide, game, own, reactor, part, cap, name)
            busy_clear(video)
            return
        except RuntimeError as e:
            if not gemini_busy(e):
                busy_clear(video)    # it ended for another reason and leaves the line: its busy count starts over
                raise
            if attempt == tries:
                busy_left(video, name)
            wait = BUSY_WAITS[attempt - 1]
            log(f"GEMINI BUSY: Google's AI is too busy to pick the moments, trying again in {max(1, round(wait / 60))} min "
                f"(try {attempt + 1} of {tries}): {name}")
            progress("busy")
            time.sleep(wait)


def run_job(api, body, video, quiet, display, key, hide, game, own, reactor, part, cap, label):
    """Hand one video to OpenShorts, wait for it and collect its clips."""
    jid = api.call("POST", "/api/process", json.dumps(body).encode(),
                   {"Content-Type": "application/json"})["job_id"]
    print(f"JOB_ID {jid}", flush=True)
    log(f"job {jid} started")
    progress("job", job=jid, target=body["target_clips"], from_link="url" in body)
    gk = key if game else None
    if not hide:
        wait_and_collect(api, jid, video, quiet, display, game_key=gk,
                         big_key=None if (game or own) else key, reactor=reactor, part=part, cap=cap)
        progress("done")
        return
    try:
        folder = wait_and_collect(api, jid, video, quiet, display, game_key=gk, part=part, widen=False)
        progress("voice")
        hide_voice(folder, label)
        if reactor:   # after the voice step, or his "Check this out" would be stripped too
            add_reactor(folder, reactor, label)
    finally:
        removed = scrub_job_media(jid)   # also when the job failed: partial clips have his voice
        log(f"HIDE: {removed} leftover file(s) with his voice deleted: {label}")
    log(f"HIDE: voice step done: {label}")
    progress("done")


def upload(api, video):
    slot = api.call("POST", "/api/uploads",
                    json.dumps({"filename": os.path.basename(video)}).encode(),
                    {"Content-Type": "application/json"})
    with open(video, "rb") as fh:
        up = api.call("PUT", f"/api/uploads/{slot['upload_id']}", fh,
                      {"Content-Length": str(os.path.getsize(video)),
                       "Content-Type": "application/octet-stream"}, timeout=3600)
    log(f"uploaded {up.get('bytes')} bytes, {up.get('duration_seconds')} s")
    return slot["upload_id"]


SLEEP_GAP = 180   # seconds between two 20 s status checks that can only mean the Mac slept


def wait_job(api, jid, limit=4 * 3600):
    """Wait for an OpenShorts job to finish. Returns its last status; raises when it failed or took too long."""
    # Only AWAKE time counts toward the limit. With the lid closed the Mac sleeps (the dashboard's
    # caffeinate can't stop that) and wakes for ~2 s every 15 min; the old wall-clock timer ran out
    # during those blips and failed jobs that had barely run (2026-12-13: a 3 min 44 s trailer).
    last = None
    awake, tick, slept = 0.0, time.time(), 0.0
    while True:
        st = api.call("GET", f"/api/status/{jid}")
        now = time.time()
        gap = now - tick
        tick = now
        if gap > SLEEP_GAP:
            slept += gap
            log(f"MAC ASLEEP: about {int(gap // 60)} min with no progress (lid closed?), not counted")
        else:
            awake += gap
        s = st.get("status")
        if s != last:
            log(f"status={s} after {int(awake)} s")
            last = s
        progress(status=str(s))   # also keeps "updated" fresh for the status bar
        if s in ("completed", "done"):
            break
        if s in ("failed", "error", "cancelled"):
            err = RuntimeError(f"job {s}: " + " | ".join((st.get("logs") or [])[-6:]))
            err.logs = st.get("logs") or []     # gemini_busy() reads more of them than the message shows
            raise err
        if awake > limit:
            raise RuntimeError("job still running after " + (f"{limit // 3600} h" if limit >= 3600 else f"{limit // 60} min")
                               + (f" of awake time ({int(slept // 3600)} h asleep not counted)" if slept >= 3600 else ""))
        time.sleep(20)
    st["job_id"] = jid
    return st


def wait_and_collect(api, jid, video, quiet, display=None, game_key=None, big_key=None, reactor=None, part=None,
                     cap=CLIP_MAX, widen=True):
    st = wait_job(api, jid)
    folder = collect(api, st, video, display, game_key, big_key, reactor, part, cap, widen)
    log(f"saved clips to {folder}")
    print(f"SAVED {folder}", flush=True)
    if not quiet:
        notify(f"Clips ready for {os.path.basename(video)}. Message Claude to review.")
    return folder


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stopped)
    try:
        main()
    except Exception as e:
        log(f"ERROR: {e}")
        if "--quiet" not in sys.argv:
            notify(f"Clip Inbox failed: {str(e)[:80]}. Message Claude.")
        sys.exit(1)
