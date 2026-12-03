#!/usr/bin/env python3
"""Give the OpenShorts engine a backup Google model for when the usual one is too busy.

Why: on 2026-12-03 the engine's model (gemini-3.1-flash-lite) answered "503 high demand" for over half
an hour, so no video could be clipped, while gemini-3.5-flash-lite answered at once. The engine retries a
busy model 3 times and then fails the whole job; it has no second model.

What this does: in ~/openshorts/main.py, inside _run_gemini_stage, when the last try of the usual model
ends "too busy", the backup model is asked once before the job is given up. Nothing else changes: on a
normal day the usual model picks the moments exactly as before. The backup's name can be set with
GEMINI_BACKUP_MODEL in ~/openshorts/.env.

The container runs the host copy of main.py (compose mounts .:/app) and starts it fresh for every job,
so the change is live for the next job with no rebuild.

Usage: openshorts_backup_model.py [--check | --undo] [PATH_TO_main.py]
  (no flag) patch, after saving a copy next to the dashboard's other backups
  --check   say whether the file is patched, change nothing
  --undo    take the patch out again
"""
import ast
import os
import shutil
import sys
import time

HOME = os.path.expanduser("~")
MAIN = os.path.join(HOME, "openshorts", "main.py")
BACKUPS = os.path.join(HOME, "stratus-media", "backups")
MARK = "# --- Stratus House: backup Google model"
END = "# --- end Stratus House backup model ---\n"

HELPER = MARK + ''' (tools/openshorts_backup_model.py, 2026-12-03) ---
def _stratus_backup(client, model_name, prompt, schema, msg, transient, use_local):
    """The usual model is too busy (503 high demand): ask the backup model once.
    Returns what _run_gemini_stage returns, or None to let the first error stand."""
    import os as _os
    backup = _os.environ.get("GEMINI_BACKUP_MODEL", "gemini-3.5-flash-lite")
    busy = any(tok in msg for tok in ('503', 'UNAVAILABLE', 'overloaded', 'high demand'))
    if use_local or not (transient and busy) or not backup or backup == model_name:
        return None
    print(f"\\u26a0\\ufe0f Gemini model {model_name} is too busy, asking the backup model {backup}")
    try:
        return _run_gemini_stage(client, backup, prompt, schema)
    except Exception as e2:
        print(f"\\u26a0\\ufe0f Backup model {backup} did not answer either: {str(e2)[:150]}")
        return None
''' + END + "\n\n"

DEF = "def _run_gemini_stage(client, model_name, prompt, schema):\n"
OLD = '''            if attempt == max_attempts or not transient:
                raise
'''
NEW = '''            if attempt == max_attempts or not transient:
                _answer = _stratus_backup(client, model_name, prompt, schema, msg, transient, use_local)  # Stratus House
                if _answer is not None:
                    return _answer
                raise
'''


def stage_span(text):
    """(start, end) of _run_gemini_stage in the file text."""
    if text.count(DEF) != 1:
        raise SystemExit("NOT DONE: expected exactly one _run_gemini_stage(client, model_name, prompt, schema) in main.py, found {}."
                         .format(text.count(DEF)))
    start = text.index(DEF)
    nxt = text.find("\ndef ", start + len(DEF))
    return start, (nxt + 1 if nxt != -1 else len(text))


def patch(text):
    start, end = stage_span(text)
    body = text[start:end]
    if body.count(OLD) != 1:
        raise SystemExit("NOT DONE: the lines to change were not found exactly once inside _run_gemini_stage "
                         "(found {}). The engine's code is different from what this patch was written for.".format(body.count(OLD)))
    for name in ("msg", "transient", "use_local", "max_attempts"):
        if name not in body:
            raise SystemExit("NOT DONE: _run_gemini_stage has no '{}', so the patch does not fit.".format(name))
    return text[:start] + HELPER + body.replace(OLD, NEW, 1) + text[end:]


def unpatch(text):
    a = text.index(MARK)
    b = text.index(END, a) + len(END)
    while text[b:b + 1] == "\n":
        b += 1
    out = text[:a] + text[b:]
    if out.count(NEW) != 1:
        raise SystemExit("NOT DONE: the patched lines were not found exactly once, nothing was changed.")
    return out.replace(NEW, OLD, 1)


def check_code(text):
    """The changed part must be valid Python. (The whole engine file may use newer syntax than this Mac's own Python.)"""
    start, end = stage_span(text)
    a = text.index(MARK) if MARK in text else start
    ast.parse(text[a:end])


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    path = args[0] if args else MAIN
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    done = MARK in text
    if "--check" in sys.argv:
        print("PATCHED" if done else "NOT PATCHED", "|", path)
        return
    if "--undo" in sys.argv:
        if not done:
            print("RESULT: nothing to undo, the file is not patched")
            return
        new = unpatch(text)
    else:
        if done:
            print("RESULT: already patched, nothing changed")
            return
        new = patch(text)
    check_code(new)
    os.makedirs(BACKUPS, exist_ok=True)
    keep = os.path.join(BACKUPS, "openshorts-main.py." + time.strftime("%Y%m%d-%H%M%S") + ("-before-undo" if "--undo" in sys.argv else "-before-backup-model"))
    shutil.copy2(path, keep)
    tmp = path + ".stratus-tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(new)
    shutil.copymode(path, tmp)
    os.replace(tmp, path)
    print("RESULT: {} | {} lines before, {} after | copy of the old file: {}".format(
        "patch taken out" if "--undo" in sys.argv else "backup model added to _run_gemini_stage",
        text.count("\n"), new.count("\n"), keep))


if __name__ == "__main__":
    main()
