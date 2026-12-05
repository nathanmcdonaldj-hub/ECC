# Stratus House Media dashboard

A local dashboard for the clip autopilot: a "studio floor" of little workers,
one per step, from adding a video to posting, stats, KDP book sales, UGC
videos and a Social Media Manager you can talk to.

## The "SH Studio" look (2026-11-29)

The Studio Floor is Mr. McDonald's own pixel-art office picture. Everything live is drawn on top of it:

- `static/studio-floor.jpg` is the whole floor. Each employee has a click area and a live status mark
  (`SPOTS` in `static/index.html`). The wall screens show his real top 4 posts and real view total.
- `static/studio-crew.jpg` is one sheet with a scene banner and a face per employee, used by the panel
  that slides in when an employee is clicked.
- Both pictures are made by `assets/make-studio-art.py` from the design picture
  (kept in the project files under `media-dashboard/design/`). Run it again only if the design changes.
- Still pictures only: nothing on the floor moves.

## Cartoon Studio tab (2026-12-03)

His ask: a tab next to Warm-Up that makes cartoon shorts for YouTube, Instagram and TikTok in one of his
5 styles, from a typed idea and an optional reference link, with the finished video shown in the studio
and a button that sends it to Your Desk.

- **The form:** style (the 5 pictures in `static/cartoon/`), type of video, the idea, an optional link
  (YouTube or Instagram is read with yt-dlp; a GitHub repo named in the link or the idea has its README
  read), length (15, 30, 45, 65 or 90 seconds as 5-second shots; 65 is the default, see "Over 1 minute" below), Animated or Moving pictures, narrator, and
  words on screen. **Plan it** asks Claude for a title, one picture + move + narrator line per shot, a
  caption and hashtags. Nothing is spent on Higgsfield until **Make it**, and the button carries the price.
- **Making it** (`_cartoon_run` in `server.py`), in this order so a problem early costs nothing:
  1. narrator: one free request to Google's AI voice (`gemini-3.8-flash-lite-tts`, the clipper's Gemini
     key) for the whole script, or the Mac's own voice. A slow read is sped up, never past 1.5x, and the
     pauses between sentences decide where each shot ends;
  2. one still per shot from Higgsfield `higgsfield-ai/soul/reference`, with his style picture as the
     reference and the same host described in every prompt;
  3. Animated only: each still becomes a 5-second shot with `kling-video/v2.5-turbo/pro/image-to-video`;
  4. ffmpeg on the Mac builds each shot at 1080x1920, 30 frames a second, burns in the big words (ASS),
     joins the shots and adds the narrator. The video is saved to `~/Movies/Cartoon Studio/`.
- **Price** (Higgsfield's free estimate, else its quote of 2026-12-03): $0.094 a picture and $0.2625 a
  5-second move, so about $1.07 for 15 seconds animated and $0.28 as moving pictures.
- **Try again never pays twice:** finished pictures and shots are kept, and a job Higgsfield already has
  is collected instead of being sent again, even when another shot of the same video failed.
- **Send to my desk** adds one card at Your Desk (source "Cartoon Studio", status ready, caption and
  hashtags filled in). Nothing posts without his approval there. Delete only takes a cartoon off the
  list; the video file stays in the folder.
- **Top 5 countdown type (his ask 2026-12-03, from a reel):** the host counts down five items and a small gold
  robot sidekick reacts in his own voice (Sidekick = Fenrir, or Puck when the host is Fenrir). Google's
  two-speaker request was refused on his Mac (http 400), so the host's lines and the sidekick's lines are read
  in one free request each, cut apart at the pause after each line, and joined in shot order; where each line
  ends is then known exactly. One voice for both if the second voice fails. Each shot can carry 1 to 4 words in gold
  on a navy band at the top ("#1 ITEM NAME"), put on by the Mac, so changing them costs nothing.
- **Look-only check on the Mac:** `python3 -I ~/stratus-media/tools/cartoon_check.py OUT_FOLDER` (free
  price estimate, the four Google voices, the video tool's filters, one test shot with words on it).
- Not proven with real money yet: how closely `soul/reference` keeps each of his 5 styles. His first
  **Make it** is that test unless he OKs a small paid test first.

## Debate clips hold the whole point (2026-11-30)

Clips from debates and podcasts used to stop before the point was finished. OpenShorts chops the
ENDING of a moment that runs past the length limit, and nothing made a clip end on the finished point.

- For every big moment kept from a conversation, `process_video.py` (`whole_points`) has Gemini read the
  transcript around it (OpenShorts saves it in the job's `_metadata.json`) and mark the line where the
  point begins and the line that settles it.
- When that differs from the clip by more than about a second, the point is cut out of the full video
  on the Mac and sent through OpenShorts again as one clip that fills it (the same path as "Clip only
  one part"). When the limit (90 s) is too short, the ENDING is kept and the start moves later. A
  point shorter than 64 s is widened around it, whole transcript lines before and after in turn.
- Any failure keeps the clip OpenShorts made, so a run never ends with fewer clips. Each re-cut adds a
  few minutes. Log lines start with `POINT:`.
- Not used for game-play runs, "Hide the streamer" runs, or a part he picked himself.
- Look only, nothing cut: `process_video.py "CLIPS_READY_FOLDER" --points`.

## Clip only one part of a video (2026-11-29)

The Inbox Clerk has optional Start and End boxes (minutes and seconds). Empty boxes change nothing.

- The dashboard saves the times in `~/Movies/Clip Inbox/trim.json`
  (`{"links": {url: [start, end]}, "files": {name: [start, end]}}`, whole seconds, `end` null = to the end).
- `autopilot-patches/process_video.py` cuts that part out on the Mac (its own ffmpeg) before OpenShorts
  sees the video, so every clip comes from inside it:
  - a part shorter than 64 s is first widened evenly around it to 64 s (clips are 61 s or more);
  - a part that fits in one clip (90 s) becomes exactly one clip that fills it;
  - a part up to 2 minutes becomes one clip, the best stretch inside it;
  - a longer part is clipped the usual way (up to 3 clips, the usual checks).
- OpenShorts cannot be handed exact clip times. The one clip is asked for through its length rule
  (`clip_min_seconds` 2 s under the part), so it may start or end up to 2 s inside the part.
- OpenShorts refuses a video shorter than its `MIN_SOURCE_SECONDS` (45 unless `~/openshorts/.env`
  sets it lower). The dashboard's `part_min_seconds` (config.json, default 45) must be the same number.

## Clipper waits out a busy Google AI (2026-12-03)

What happened: two Clip Hunter videos ended with "Clipping hit a problem (x4) ... status=failed after 60 s".
The download and the transcript were fine. OpenShorts picks the moments with Gemini, Gemini answered
`503 UNAVAILABLE ... high demand`, OpenShorts failed the whole job, and `night_run.sh` then marked the
video as done, so it was never tried again.

Now (`autopilot-patches/process_video.py`):

- A link whose job fails only because Gemini is too busy is handed in again in the same run, after 2 and
  then 5 minutes (`STRATUS_BUSY_WAITS`). The status bar says so (step `busy`).
- Still busy after that: the video is left in line (exit 75, the same code the hide step uses) and the next
  run tries again. A video right behind one that was just left busy gets one try instead of the waits.
- Dropped files and "Hide the streamer" videos get one try per run, then stay in line the same way.
- After 4 runs in a row the video is given up, so the line cannot loop for ever. Counts live in
  `~/openshorts/autopilot/busy.json` and are cleared when a video goes through.
- Nothing else is retried: a private video, a full disk and Gemini's daily limit (429) behave as before.

And in `server.py`: the alert now says in plain words that Google's AI was too busy and whether the video
stays in line. The lines that only repeat that a job ended badly (`status=failed after N s`, the closing
`Night run done: ...` line) no longer raise the "The clipper's log says" alert that hid the real reason.

### Backup Google model, and a video that is too long (same day)

Seen on the real run after the fix above went in: the engine's model (`gemini-3.1-flash-lite`) stayed
"503 high demand" for over half an hour while `gemini-3.5-flash-lite` answered at once. So:

- `tools/openshorts_backup_model.py` patches `~/openshorts/main.py` (`_run_gemini_stage`): when the last
  try of the usual model ends too busy, the backup model is asked once before the job is given up. The
  usual model still picks the moments on a normal day. `--check` says whether the patch is in, `--undo`
  takes it out, `GEMINI_BACKUP_MODEL` in `~/openshorts/.env` names another backup (empty = off). An
  update of OpenShorts overwrites main.py: run the tool again afterwards.
- `process_video.py` does the same for its own checks (game play, big moments, whole point) through
  `gemini_call()`; while the usual model is busy the backup is asked first for 10 minutes
  (`STRATUS_GEMINI_BACKUP`).
- A 74-minute video was shut down hard while being transcribed (`Process failed with exit code -9`; Docker
  has 4 GB, the longest video that worked is 48 min). The alert for that now says the video is too long and
  to use Start and End times. Before, the digits 429 inside the video's download address raised a false
  "Gemini hit its free daily limit" alert; that rule now needs the 429 to come from Gemini.
- The run's closing `FAILED: video` line no longer raises a second "The clipper's log says" alert when the
  line before it already explained the failure.

## Caption Writer alerts clear themselves (2026-12-03)

One dropped connection to Claude used to leave the Caption Writer red for good when its cards got their
captions another way (a hand-off). Now the Caption Writer tries a dropped connection three times before it
raises an alert, and once no clip is waiting for a caption its passing alerts (no connection, busy, server
trouble, unreadable answer) move to past alerts by themselves. Alerts that need him (no key, key refused,
request not accepted) stay until he presses "Got it". Look-only check on the Mac:
`/usr/bin/python3 -I tools/caption_check.py` (add `--try` to send one test caption request; it writes nothing).

## Connection watcher (2026-12-05)

Upload-Post emailed him that Instagram couldn't be renewed, and he rarely reads email. Every 5 minutes
(`connection_check_minutes`) the dashboard asks Upload-Post `GET /api/uploadposts/users` (one request) and
looks at profile `MAIN`'s `social_accounts` for each place it posts to (Instagram, YouTube, TikTok).
An account object = connected; `reauth_required: true` = login expired; empty string, null or missing =
not connected. A dropped account raises one red Courier alert with a "Reconnect" button (opens
`upload_post_reconnect_url`) and a Mac notification; it clears by itself on the first good check. If he
presses "Got it" while it is still broken, it comes back after 3 hours. No answer from Upload-Post is shown
only after 3 checks in a row; a refused key or missing profile is shown at once. A strip under the alerts
shows the three accounts (green / red), when it last checked, and "Check now" (`/api/check-connections`).

## Auto-approve on Your Desk (2026-12-05)

A switch at the top of Your Desk, OFF by default. While it is ON, each clip that reaches the desk with its
caption written (status `ready`) is approved by itself, exactly like pressing Approve: same caption,
platforms and music from its card. The second switch picks "Post right away" or "Post at each clip's set
time" (a set time that already passed posts now). Clips already waiting when it is turned on, and any clip
he sends "Back to desk", wait for him. Each auto-approval sends a Mac notification. Saved in state as
`auto_approve` (`on`, `when`, `left`); route `/api/auto-approve`. NOTE for other threads: while it is ON,
a desk hand-off (set-caption) or Cartoon Studio "Send to my desk" posts without another OK.

## Over 1 minute: 61-second clips and cartoons, TikTok's AI label (2026-12-05)

His ask: clips at least 61 s long, Cartoon Studio 61 to 90 s by default (TikTok's Creator Rewards pay
only for videos over 1 minute), and every AI-made video posted to TikTok labeled AI-generated.

- **Clipper** (`autopilot-patches/process_video.py`, `CLIP_MIN` 61, `CLIP_ASK_MIN` 63, `CLIP_MAX` 90,
  `WIDEN_TO` 64): OpenShorts is asked for 63 to 90 s clips, reactor runs included (the old 54 s reactor
  limit is gone; his intro comes on top). OpenShorts only follows lengths through its AI prompt, so a
  kept clip that still comes back under 61 s is widened to 64 s around its moment (whole transcript
  lines before and after in turn, plain seconds when nobody talks) and cut again like a whole point
  (`widen_short`, log lines `LENGTH:`). A widened clip that would repeat another kept clip is dropped.
  Big moments and the whole point work as before. Not re-cut: "Hide the streamer" runs (a re-cut would
  use the video before the streamer was hidden) and his own parts (the part is widened before cutting).
- **Cartoon Studio:** lengths 15, 30, 45, 65 and 90 s (💰 marks the ones over 1 minute), 65 by default
  and for the Top 5 countdown. 55 s plans made before still work. A 65 or 90 s narrator may fill its
  whole length (up to 55 s it must still end before 56 s); a read that ends short gets an even pause
  after every line so the video is at least 61.5 s. The price is on the form and on Make it, as before.
  Moving pictures is the default (his call 2026-12-05: "we will do moving pictures for now"); Animated is one tap away.
- **TikTok AI label:** `_post_clip` sends Upload-Post's `is_aigc=true` with every TikTok post of an
  AI-made clip (TikTok shows "Creator labeled as AI-generated"; docs.upload-post.com/guides/ai-content-labeling).
  AI-made (`clip_ai`): source Cartoon Studio or UGC (also the Create tab), "Stratus House ..." files and
  clips with the reactor (the clipper notes `"reactor"` per clip in `clips.json`). Each desk card has a
  "🤖 AI-made · TikTok label" chip he can switch; his choice is saved as `ai` (also accepted by
  `/api/set-caption`). YouTube and Instagram labels are not sent.

## Instagram off (2026-12-05)

Instagram disabled @stratushouse, so he asked to take Instagram out of posting. Config `instagram_off`
(Settings > "📷 Post to Instagram" switches it, route `/api/instagram` {on}). While it is off:
`all_platforms()` / `auto_platforms()` leave Instagram out, so new cards, the Caption Writer's picks,
approvals, Auto-approve, `/api/set-caption` hand-offs and made videos can only carry YouTube and TikTok;
`drop_instagram()` (every background round) takes it off cards that haven't posted, and a card that was
going ONLY to Instagram goes back to Your Desk with no places picked; the connection watcher skips it and
its alert is closed. Turning it back on gives new cards Instagram again; cards already waiting keep
their places.

## What it needs

- macOS with Apple's Python 3.9+ (`/usr/bin/python3`). No other packages.
- The OpenShorts autopilot folders: `~/Movies/Clip Inbox`, `~/Movies/Clips Ready`.
- Optional: `ffmpeg` in `~/stratus-media/bin/` for background music.

## Install

```bash
bash apps/stratus-media/install.sh
```

It copies the app to `~/stratus-media`, starts it at login with a low-priority
LaunchAgent (`com.stratushouse.media`) and adds **Stratus House Media** to
`~/Applications`. The dashboard runs at <http://127.0.0.1:5190> and only
answers this Mac.

## Where things live

| What | Where |
| --- | --- |
| Queue, posts, sales, chat | `~/Library/Application Support/StratusMedia/state.json` |
| Keys (never shown) | `~/Library/Application Support/StratusMedia/secrets.json` (mode 600) |
| Settings overrides | `~/Library/Application Support/StratusMedia/config.json` |
| Music tracks | `~/Movies/Stratus Music` |
| Finished UGC videos | `~/Movies/UGC Videos` |
| Log | `~/Library/Logs/StratusMedia.log` |

Set `"dry_run_posting": true` in `config.json` to test without posting.

## Remove

```bash
launchctl bootout gui/$(id -u)/com.stratushouse.media
rm ~/Library/LaunchAgents/com.stratushouse.media.plist
```
