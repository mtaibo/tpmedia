"""Every film and episode made ready, once, to be sent to any player just as it is.

Whatever a download brings (a Blu-ray stream, a dozen languages, subtitles as pictures, a disc's
Dolby Vision, an audio format TVs don't play), what would make the server convert things while a
film plays is fixed here, after the import, so that playing is only sending the file. The video is
never re-encoded: a small server can't do that faster than the film plays, and players take it.

What stays in the library is an MKV with:
- the video as it was, without a disc's Dolby Vision (profile 7), which leaves its HDR10,
- the film's English track first, in a format every TV plays (made from DTS or TrueHD when it's
  in one of those, the original kept after it), then Spanish; other languages, commentaries and
  narration for the blind go,
- English and Spanish subtitles as text (pictures read with Tesseract), English on by default,
- nothing else.

When a download's videos are all ready, qBittorrent deletes it (it stops seeding): the library has
the only copy, and deleting a film frees its space."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from common import DATA, STORAGE, base, downloads, library, log, request
from remux import SOURCES, disc_languages, probe, tool
import subtitles

VIDEOS = (".mkv", ".mp4", ".m4v", ".avi", *SOURCES)
KEEP = ("eng", "spa")  # in this order
NAMES = {"eng": "English", "spa": "Spanish"}
ALIASES = {"en": "eng", "english": "eng", "es": "spa", "esp": "spa", "spanish": "spa"}
PLAYS_EVERYWHERE = ("eac3", "ac3", "aac")
TEXT = ("subrip", "ass", "ssa", "mov_text", "webvtt", "text")
TO_SRT = ("mov_text", "webvtt", "text")  # text MKV players don't all take
NOT_FILM = re.compile(r"comment|descri|narrat|director|\bAD\b", re.I)
FORCED = re.compile(r"forced|sign|song", re.I)
SDH = re.compile(r"sdh|\bcc\b|hearing", re.I)
EXTRAS = re.compile(r"sample|featurette|extra|trailer|bonus|behind.the|deleted|interview|making.of", re.I)
MAIN = 200 << 20  # bytes: a download's smaller videos are extras
EVERY = 30  # seconds between looks at the library
SETTLED = 60  # seconds a file must have gone unchanged
SPARE = 5 << 30  # bytes left free on the disk
PART = ".prepare.part"
VERSION = 1  # a file prepared by an older version is looked at again


def lang_of(s: dict, disc: dict[int, str]) -> str:
    tagged = ((s.get("tags") or {}).get("language") or "").lower()
    if not tagged or tagged == "und":
        try:
            tagged = disc.get(int(s.get("id", "0"), 16), "")
        except ValueError:
            tagged = ""
    tagged = tagged.split("-")[0]
    return ALIASES.get(tagged, tagged)


def title_of(s: dict) -> str:
    return (s.get("tags") or {}).get("title", "")


def flags_of(s: dict) -> dict:
    return s.get("disposition") or {}


def is_dv7(video: dict) -> bool:
    return any(d.get("dv_profile") == 7 for d in video.get("side_data_list") or [])


# ── What the file should be ──────────────────────────────────────────────────────────────

def plan(info: dict, disc: dict[int, str], texts: dict) -> tuple[list[str], list[tuple], bool]:
    """(ffmpeg's output options, the SRT files to add as (path, lang, forced), whether the file
    changes at all). `texts` has what was read from pictures: lang → {"full": path, "forced": path}."""
    streams = info["streams"]
    videos = [s for s in streams if s["codec_type"] == "video" and s.get("width") and not flags_of(s).get("attached_pic")]
    if not videos:
        raise ValueError("no video in it")
    video = max(videos, key=lambda s: s["width"] * s["height"])  # a disc's second one is Dolby Vision's
    audios = [s for s in streams if s["codec_type"] == "audio" and s.get("channels")]
    subs = [s for s in streams if s["codec_type"] == "subtitle"]
    fonts = [s for s in streams if s["codec_type"] == "attachment"]

    out: list[tuple[dict, dict]] = []  # (input stream or None, what to do with it)
    out.append((video, {"default": True}))

    # Audio: the film's English track first, playable everywhere; Spanish after; and when there's
    # neither, whatever the film has.
    film = [s for s in audios if not NOT_FILM.search(title_of(s))]
    kept = [s for s in film if lang_of(s, disc) in KEEP] or film[:1] or audios[:1]
    # The first English track is the film's own: a later one TVs do play may be the narration
    # for the blind, which discs don't always say (Rocky's AC-3 5.1 is).
    main = next((s for s in kept if lang_of(s, disc) == "eng"), kept[0] if kept else None)
    ordered = sorted(kept, key=lambda s: (s is not main, KEEP.index(lang_of(s, disc)) if lang_of(s, disc) in KEEP else 9))
    tracks = []
    if main is not None and main["codec_name"] not in PLAYS_EVERYWHERE:
        tracks.append((main, {"encode": "ac3"}))
    tracks += [(s, {}) for s in ordered]
    for n, (s, how) in enumerate(tracks):
        out.append((s, {**how, "default": n == 0}))

    # Subtitles: text only, English and Spanish (or untagged); pictures become the SRTs in `texts`.
    added: list[tuple] = []
    sub_out: list[tuple[dict | None, dict]] = []
    for lang in KEEP:
        for kind in ("full", "forced"):
            text = [s for s in subs if s.get("codec_name") in TEXT and lang_of(s, disc) == lang
                    and bool(flags_of(s).get("forced") or FORCED.search(title_of(s))) == (kind == "forced")]
            for s in text:
                sub_out.append((s, {"forced": kind == "forced", "srt": s.get("codec_name") in TO_SRT}))
            made = (texts.get(lang) or {}).get(kind)
            if made and not text:
                added.append((made, lang, kind == "forced"))
                sub_out.append((None, {"file": len(added) - 1, "forced": kind == "forced", "lang": lang}))
            if not text and not made:  # pictures that couldn't be read stay rather than nothing
                for s in subs:
                    if (s.get("codec_name") not in TEXT and lang_of(s, disc) == lang
                            and bool(flags_of(s).get("forced") or FORCED.search(title_of(s))) == (kind == "forced")):
                        sub_out.append((s, {"forced": kind == "forced"}))
    for s in subs:
        if s.get("codec_name") in TEXT and not lang_of(s, disc):
            sub_out.append((s, {"forced": bool(flags_of(s).get("forced"))}))
    # On by default: full English text (never pictures: showing them re-encodes the video).
    first = next((n for n, (s, how) in enumerate(sub_out) if not how["forced"]
                  and (s is None or s.get("codec_name") in TEXT) and (how.get("lang") or lang_of(s, disc)) == "eng"), None)
    for n, (s, how) in enumerate(sub_out):
        out.append((s, {**how, "default": n == first}))
    fonts_kept = [(s, {}) for s in fonts]
    out += fonts_kept

    # ffmpeg's options.
    args: list[str] = []
    counts = {"v": 0, "a": 0, "s": 0, "t": 0}
    for s, how in out:
        kind = {"video": "v", "audio": "a", "subtitle": "s", "attachment": "t"}[s["codec_type"]] if s else "s"
        n = counts[kind]
        counts[kind] += 1
        args += ["-map", f"{1 + how['file']}:0" if s is None else f"0:{s['index']}"]
        spec = f"{kind}:{n}"
        if kind == "v":
            args += [f"-c:{spec}", "copy"]
            if is_dv7(s):
                args += [f"-bsf:{spec}", "dovi_rpu=strip=1"]
            tags = {k.upper() for k in (s.get("tags") or {})}
            if not s.get("bit_rate") and "BPS" not in tags:
                # Without a bitrate of its own Jellyfin refuses to copy the video when it repackages it.
                try:
                    rate = int(info["format"]["bit_rate"]) - sum(int(a.get("bit_rate") or 0) for a in audios)
                    if rate > 0:
                        args += [f"-metadata:s:{spec}", f"BPS={rate}"]
                except (KeyError, ValueError):
                    pass
        elif kind == "a":
            if how.get("encode"):
                channels = 6 if s["channels"] >= 6 else min(s["channels"], 2)
                args += [f"-c:{spec}", "ac3", f"-ac:{spec}", str(channels), f"-b:{spec}", "640k" if channels == 6 else "256k",
                         f"-metadata:s:{spec}", f"title={NAMES.get(lang_of(s, disc), 'Film')} {'5.1' if channels == 6 else 'Stereo'}",
                         f"-metadata:s:{spec}", "BPS=", f"-metadata:s:{spec}", "NUMBER_OF_BYTES="]  # the original's
            else:  # MKV has no Blu-ray PCM: FLAC, just as lossless
                args += [f"-c:{spec}", "flac" if s["codec_name"].startswith("pcm_") else "copy"]
        elif kind == "s":
            args += [f"-c:{spec}", "srt" if s is None or how.get("srt") else "copy"]
            if s is None:
                name = NAMES[how["lang"]] + (" (forced)" if how["forced"] else "")
                args += [f"-metadata:s:{spec}", f"title={name}"]
        else:
            args += [f"-c:{spec}", "copy"]
        lang = how.get("lang") or (lang_of(s, disc) if s else "")
        if lang and kind in "as":
            args += [f"-metadata:s:{spec}", f"language={lang}"]
        if kind in "vas":
            marks = [m for m, on in (("default", how.get("default")), ("forced", how.get("forced"))) if on]
            if kind == "s" and s is not None and (flags_of(s).get("hearing_impaired") or SDH.search(title_of(s))):
                marks.append("hearing_impaired")
            args += [f"-disposition:{spec}", "+".join(marks) or "0"]

    # Does it change? Not for a file that's already all this.
    mapped = [s["index"] for s, _ in out if s is not None]
    kept_all = [s["index"] for s in streams if not (s["codec_type"] == "video" and flags_of(s).get("attached_pic"))]

    def same_flags(s: dict, how: dict) -> bool:
        f = flags_of(s)
        return bool(f.get("default")) == bool(how.get("default")) and bool(f.get("forced")) == bool(how.get("forced"))

    changes = (info["format"].get("format_name", "").split(",")[0] != "matroska"
               or is_dv7(video) or added or mapped != kept_all
               or any(how.get("encode") or how.get("srt") for _, how in out)
               or not all(same_flags(s, how) for s, how in out if s is not None and s["codec_type"] != "attachment")
               or any(lang_of(s, disc) and not (s.get("tags") or {}).get("language") for s, _ in out if s is not None and s["codec_type"] in ("audio", "subtitle")))
    return args, added, bool(changes)


def read_pictures(path: str, info: dict, disc: dict[int, str], folder: str, have: set[str]) -> dict:
    """lang → {"full": srt path, "forced": srt path} read from the picture subtitles English and
    Spanish only have as pictures (`have`: languages with full text beside the video already). A
    language that can't be read is left out (its pictures stay)."""
    subs = [s for s in info["streams"] if s["codec_type"] == "subtitle"]
    wanted: dict[tuple[str, str], list[dict]] = {}
    for lang in KEEP:
        for kind in ("full", "forced"):
            def is_kind(s: dict) -> bool:
                return bool(flags_of(s).get("forced") or FORCED.search(title_of(s))) == (kind == "forced")
            if any(s.get("codec_name") in TEXT and lang_of(s, disc) == lang and is_kind(s) for s in subs):
                continue
            if kind == "full" and lang in have:
                continue
            found = [s for s in subs if s.get("codec_name") in subtitles.PICTURES and lang_of(s, disc) == lang
                     and is_kind(s) and not NOT_FILM.search(title_of(s))]
            if found:
                wanted[(lang, kind)] = found
    if not wanted:
        return {}
    cues = subtitles.pictures(path, sorted({(s["index"], s["codec_name"]) for found in wanted.values() for s in found}))
    out: dict = {}
    for (lang, kind), found in wanted.items():
        tracks = [(bool(flags_of(s).get("hearing_impaired") or SDH.search(title_of(s))), cues.get(s["index"]) or [])
                  for s in found]
        tracks = [t for t in tracks if t[1]]
        if not tracks:
            continue
        try:
            text = subtitles.to_text(subtitles.complete(tracks) if kind == "full" else max(tracks, key=lambda t: len(t[1]))[1], lang)
        except Exception as e:
            log(f"prepare: {path}: {NAMES[lang]} {kind} subtitles stay as pictures: {e}")
            continue
        target = os.path.join(folder, f"{lang}.{kind}.srt")
        with open(target, "w", encoding="utf-8") as f:
            f.write(text)
        out.setdefault(lang, {})[kind] = target
    return out


# ── Doing it ─────────────────────────────────────────────────────────────────────────────

def _sidecar(path: str) -> str:
    """The .en.srt older versions left beside a video."""
    return os.path.splitext(path)[0] + ".en.srt"


def _beside(path: str) -> set[str]:
    """Languages of the full text subtitles beside a video (Jellyfin shows them, prefers them)."""
    stem, out = os.path.splitext(os.path.basename(path))[0] + ".", set()
    for name in os.listdir(os.path.dirname(path)):
        if name.startswith(stem) and name.lower().endswith((".srt", ".ass", ".ssa", ".vtt")):
            marks = name[len(stem):].lower().split(".")[:-1]
            if "forced" not in marks:
                out |= {ALIASES.get(m, m) for m in marks} & set(KEEP)
    return out


def _ours() -> dict:
    try:
        with open(os.path.join(DATA, "subtitles.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def prepare(path: str) -> tuple[str, bool]:
    """(the video's path now, whether it was rewritten)."""
    folder, name = os.path.split(path)
    before = os.stat(path)
    info = probe(path)
    disc = disc_languages(path) if name.lower().endswith(SOURCES) else {}
    with tempfile.TemporaryDirectory() as work:
        # English an older version read already, beside the video: put inside instead of read again.
        old = _sidecar(path)
        ours = bool((_ours().get(path) or {}).get("ours")) and os.path.exists(old)
        texts = read_pictures(path, info, disc, work, _beside(path))
        if ours:
            texts.setdefault("eng", {})["full"] = old
        args, added, changes = plan(info, disc, texts)
        if not changes:
            return path, False
        target = os.path.join(folder, os.path.splitext(name)[0] + ".mkv")
        if target != path and os.path.exists(target):
            raise FileExistsError(f"{target} is already there")
        if shutil.disk_usage(folder).free < before.st_size + SPARE:
            raise OSError("not enough free space")
        part = os.path.join(folder, f".{name}{PART}")
        inputs = [a for srt_path, _, _ in added for a in ("-i", f"file:{srt_path}")]
        try:
            done = subprocess.run(
                ["nice", "-n", "15", tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                 "-fflags", "+genpts", "-analyzeduration", "200M", "-probesize", "1G", "-i", f"file:{path}", *inputs,
                 *args, "-map_metadata", "0", "-max_muxing_queue_size", "4096", "-f", "matroska", f"file:{part}"],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if done.returncode:
                raise RuntimeError(done.stderr.decode(errors="replace").strip()[-400:] or f"ffmpeg ended with {done.returncode}")
            was, now = float(info["format"]["duration"]), float(probe(part)["format"]["duration"])
            if abs(was - now) > max(5, was * 0.005):
                raise RuntimeError(f"it came out {now:.0f} s long instead of {was:.0f} s")
            after = os.stat(path)  # deleted or replaced meanwhile: this one isn't wanted any more
            if (after.st_ino, after.st_size) != (before.st_ino, before.st_size):
                raise RuntimeError("the file changed meanwhile")
            os.chmod(part, before.st_mode & 0o777)
            os.replace(part, target)
            if target != path:
                os.remove(path)
            if ours:
                os.remove(old)
        finally:
            if os.path.exists(part):
                os.remove(part)
    return target, True


# ── Its downloads ────────────────────────────────────────────────────────────────────────

def _key(st: os.stat_result) -> str:
    return f"{st.st_dev}:{st.st_ino}"


def clean_downloads(done: set[str]) -> None:
    """Deletes from qBittorrent each finished download whose videos are all in the library, ready."""
    qb = f"{base('qbittorrent')}/api/v2"
    root = os.path.realpath(downloads("complete"))
    for t in request("GET", f"{qb}/torrents/info") or []:
        if t.get("progress", 0) < 1 or not os.path.realpath(t.get("save_path", "")).startswith(root):
            continue
        files = request("GET", f"{qb}/torrents/files?hash={t['hash']}") or []
        videos = [f for f in files if f["name"].lower().endswith(VIDEOS) and f.get("size", 0) >= MAIN
                  and not EXTRAS.search(f["name"])]
        if not videos:
            continue
        try:
            ready = all(_key(os.stat(os.path.join(t["save_path"], f["name"]))) in done for f in videos)
        except OSError:
            continue
        if ready:
            request("POST", f"{qb}/torrents/delete", form={"hashes": t["hash"], "deleteFiles": "true"})
            log(f"prepare: download {t['name']} deleted, its films are in the library")


# ── The library ──────────────────────────────────────────────────────────────────────────

def _state_file() -> str:
    return os.path.join(DATA, "prepared.json")


def _load() -> dict:
    try:
        with open(_state_file()) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    return {"files": state.get("files") or {}, "done": state.get("done") or []}


def _save(state: dict) -> None:
    tmp = _state_file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, _state_file())


def pending(state: dict) -> list[tuple[str, str]]:
    """(kind, path) of the videos not prepared yet, the last imported first (it's what will be
    watched next), leaving alone what's still being copied."""
    out = []
    for kind in ("movies", "series"):
        for root, _, files in os.walk(library(kind)):
            for name in files:
                path = os.path.join(root, name)
                if name.startswith(".") or not name.lower().endswith(VIDEOS):
                    continue
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                # ctime: a hardlinked import keeps the download's old mtime
                if time.time() - max(st.st_mtime, st.st_ctime) < SETTLED:
                    continue
                seen = state["files"].get(path)
                if seen and seen["file"] == [st.st_size, int(st.st_mtime)] and seen.get("v", 0) >= VERSION:
                    continue
                out.append((-max(st.st_mtime, st.st_ctime), kind, path))
    return [(kind, path) for _, kind, path in sorted(out)]


def _file(path: str) -> list | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_size, int(st.st_mtime)]


def look(prepared, failed: dict) -> None:
    """The library until nothing is left to prepare, then the downloads."""
    state = _load()
    while True:
        # Looked at again after each file: one imported meanwhile goes ahead of the older ones.
        todo = [(k, p) for k, p in pending(state) if failed.get(p) != _file(p)]
        if not todo:
            break
        kind, path = todo[0]
        failed[path] = _file(path)  # first: whatever goes wrong, it isn't tried again in a loop
        try:
            st = os.stat(path)
            started = time.time()
            target, rewritten = prepare(path)
            failed.pop(path, None)
            new = os.stat(target)
            state["files"].pop(path, None)
            state["files"][target] = {"file": [new.st_size, int(new.st_mtime)], "v": VERSION}
            # The download's copy is the file as it came: its videos are ready when this one is.
            state["done"] = sorted({*state["done"], _key(st), _key(new)})
            _save(state)
            if rewritten:
                log(f"prepare: {target} ready in {time.time() - started:.0f} s")
                prepared(kind, path, target)
        except Exception as e:
            log(f"prepare: {path} stays as it is: {e}")
    present = {p for p in state["files"] if os.path.exists(p)}
    if present != set(state["files"]):
        state["files"] = {p: v for p, v in state["files"].items() if p in present}
        _save(state)
    try:
        clean_downloads(set(state["done"]))
    except Exception as e:
        log(f"prepare: downloads: {e}")


def forever(prepared) -> None:
    """Watches the library in the background; `prepared(kind, old, new)` tells the apps."""
    def loop():
        for kind in ("movies", "series"):  # what a restart left halfway
            for root, _, files in os.walk(library(kind)):
                for name in files:
                    if name.endswith(PART) or name.endswith(".remux.part"):
                        os.remove(os.path.join(root, name))
        failed: dict = {}  # not tried again until the file changes or the module restarts
        while True:
            try:
                look(prepared, failed)
            except Exception as e:
                log(f"prepare: {e}")
            time.sleep(EVERY)
    if STORAGE:
        threading.Thread(target=loop, daemon=True).start()
