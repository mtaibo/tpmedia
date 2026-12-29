"""English subtitles as text for every film and episode that only brings them as pictures.

A Blu-ray's subtitles are images (PGS), and so are a DVD's (VobSub), which many 4K releases still
carry as their only English ones. A player that can't draw them, which is most of them, has
the server paint them into the video: a full 4K re-encode that a small server can't keep up with.
This reads the images with Tesseract, once, and leaves an .en.srt beside the video: text any
player shows on its own, with the video untouched."""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import tempfile
import threading
import time

from common import ARTIFACTS, DATA, STORAGE, library, log
from remux import EVERY, SETTLED, probe, tool

TEXT = ("subrip", "ass", "ssa", "mov_text", "webvtt", "text")
ENGLISH = ("eng", "en")
PARTIAL = re.compile(r"forced|comment|sign|song", re.I)
SDH = re.compile(r"sdh|\bcc\b|hearing", re.I)
PICTURES = ("hdmv_pgs_subtitle", "dvd_subtitle")
BATCH = 100  # images Tesseract reads per run
MARGIN = 20  # white pixels around the text
READER = 2  # 1: Blu-ray pictures only; 2: DVD ones too


# ── The images ───────────────────────────────────────────────────────────────────────────

def _rle(data: bytes, width: int, height: int) -> list[bytes]:
    """A PGS object's rows of palette indexes."""
    rows, row, i, n = [], bytearray(), 0, len(data)
    while i < n and len(rows) < height:
        b = data[i]
        i += 1
        if b:
            row.append(b)
            continue
        if i >= n:
            break
        flags = data[i]
        i += 1
        if not flags:
            rows.append(bytes(row[:width].ljust(width, b"\0")))
            row = bytearray()
            continue
        run = flags & 0x3F
        if flags & 0x40:
            run = run << 8 | data[i]
            i += 1
        color = 0
        if flags & 0x80:
            color = data[i]
            i += 1
        row += bytes([color]) * run
    while len(rows) < height:
        rows.append(bytes(row[:width].ljust(width, b"\0")))
        row = bytearray()
    return rows


def _image(placed: list, objects: dict, palette: bytes) -> bytes | None:
    """What's on screen as a PGM, dark text on white; None when there's nothing to read."""
    parts = [(x, y, *objects[ident]) for ident, x, y in placed if ident in objects]
    if not parts:
        return None
    left, top = min(p[0] for p in parts), min(p[1] for p in parts)
    width = max(x + w for x, _, w, _, _ in parts) - left + 2 * MARGIN
    height = max(y + h for _, y, _, h, _ in parts) - top + 2 * MARGIN
    canvas = bytearray(b"\xff") * (width * height)
    for x, y, w, h, data in parts:
        for n, row in enumerate(_rle(data, w, h)):
            at = (y - top + MARGIN + n) * width + x - left + MARGIN
            canvas[at:at + w] = row.translate(palette)
    if min(canvas) > 128:
        return None
    return b"P5 %d %d 255\n" % (width, height) + bytes(canvas)


def cues(sup: bytes) -> list[tuple[float, float, bytes]]:
    """(start, end, image) of every subtitle in a PGS stream."""
    out, at = [], 0
    objects: dict[int, tuple[int, int, bytes]] = {}
    palettes: dict[int, bytearray] = {}
    placed, palette_id, when, partial = [], 0, 0.0, None
    showing = None  # (start, image)
    while at + 13 <= len(sup) and sup[at:at + 2] == b"PG":
        pts, _, kind, size = struct.unpack_from(">IIBH", sup, at + 2)
        body = sup[at + 13:at + 13 + size]
        at += 13 + size
        if kind == 0x16 and len(body) >= 11:  # what's shown from now on
            when, palette_id, placed = pts / 90000, body[9], []
            if body[7] & 0x80:
                objects, palettes = {}, {}
            pos = 11
            for _ in range(body[10]):
                ident, _, flags, x, y = struct.unpack_from(">HBBHH", body, pos)
                placed.append((ident, x, y))
                pos += 16 if flags & 0x80 else 8
        elif kind == 0x14:
            table = palettes.setdefault(body[0], bytearray(b"\xff") * 256)
            for i in range(2, len(body) - 4, 5):
                index, luma, _, _, alpha = body[i:i + 5]
                table[index] = 255 - luma * alpha // 255
        elif kind == 0x15 and len(body) >= 4:
            ident, _, flags = struct.unpack_from(">HBB", body)
            if flags & 0x80:
                partial = (ident, *struct.unpack_from(">HH", body, 7), bytearray(body[11:]))
            elif partial and partial[0] == ident:
                partial[3].extend(body[4:])
            if flags & 0x40 and partial:
                objects[ident] = (partial[1], partial[2], bytes(partial[3]))
                partial = None
        elif kind == 0x80:
            image = _image(placed, objects, bytes(palettes.get(palette_id, b"\xff" * 256))) if placed else None
            if showing and image == showing[1]:
                continue  # the same picture again, for whoever jumps in here
            if showing:
                out.append((showing[0], when, showing[1]))
            showing = (when, image) if image else None
    if showing:
        out.append((showing[0], showing[0] + 4, showing[1]))
    return [c for c in out if c[1] > c[0]]


def dvd_palette(extradata: str) -> list[int]:
    """The brightness of the 16 colours a DVD's subtitles pick from (its .idx header's palette)."""
    found = re.search(r"palette:\s*([0-9a-fA-F,\s]+)", extradata)
    colors = [int(c, 16) for c in re.findall(r"[0-9a-fA-F]{6}", found.group(1))] if found else []
    lumas = [(299 * (c >> 16) + 587 * (c >> 8 & 0xFF) + 114 * (c & 0xFF)) // 1000 for c in colors]
    # Without one, the usual: black background, white text, grey outlines.
    return (lumas + [0, 240, 204, 153] * 4)[:16]


def _dvd_field(data: bytes, at: int, width: int, rows: int) -> list[bytes]:
    """One field (every other line) of a DVD subtitle: 2-bit colours, run-length coded in nibbles."""
    out, nib, end = [], at * 2, len(data) * 2

    def nibble() -> int:
        nonlocal nib
        if nib >= end:
            return 0
        b = data[nib >> 1]
        nib += 1
        return b >> 4 if nib & 1 else b & 0xF  # high half first

    for _ in range(rows):
        row, x = bytearray(), 0
        while x < width:
            v = nibble()
            for limit in (0x4, 0x10, 0x40):  # 1 to 4 nibbles: a code is as long as it needs
                if v >= limit:
                    break
                v = v << 4 | nibble()
            run = v >> 2 or width - x
            row += bytes([v & 3]) * min(run, width - x)
            x += run
            if nib >= end:
                break
        out.append(bytes(row.ljust(width, b"\0")))
        nib += nib & 1  # each line starts on a whole byte
    return out


def _dvd_packet(data: bytes, lumas: list[int]) -> tuple[float, float | None, bytes | None]:
    """(shown after, hidden after, image) of one DVD subtitle packet, in seconds from its time."""
    size, control = struct.unpack_from(">HH", data)
    data = data[:size]
    start, stop = 0.0, None
    colors, alphas, box, fields = (0, 1, 2, 3), (0, 15, 15, 15), None, None
    at = control
    while at + 4 <= len(data):
        delay, following = struct.unpack_from(">HH", data, at)
        when = (delay << 10) / 90000
        pos = at + 4
        while pos < len(data):
            cmd = data[pos]
            pos += 1
            if cmd == 0xFF:
                break
            if cmd in (0x00, 0x01):
                start = when
            elif cmd == 0x02:
                stop = when
            elif cmd in (0x03, 0x04):
                b = data[pos:pos + 2]
                nibbles = (b[1] & 0xF, b[1] >> 4, b[0] & 0xF, b[0] >> 4)
                colors, alphas = (nibbles, alphas) if cmd == 0x03 else (colors, nibbles)
                pos += 2
            elif cmd == 0x05:
                b = data[pos:pos + 6]
                box = (b[0] << 4 | b[1] >> 4, (b[1] & 0xF) << 8 | b[2], b[3] << 4 | b[4] >> 4, (b[4] & 0xF) << 8 | b[5])
                pos += 6
            elif cmd == 0x06:
                fields = struct.unpack_from(">HH", data, pos)
                pos += 4
            elif cmd == 0x07:  # colour changes along the lines: rare, and not needed to read it
                pos += struct.unpack_from(">H", data, pos)[0]
            else:
                break
        if following <= at:
            break
        at = following
    if not box or not fields:
        return start, stop, None
    width, height = box[1] - box[0] + 1, box[3] - box[2] + 1
    if width <= 0 or height <= 0:
        return start, stop, None
    top = _dvd_field(data, fields[0], width, (height + 1) // 2)
    bottom = _dvd_field(data, fields[1], width, height // 2)
    # Bright and opaque is the text: dark on white for Tesseract, like the PGS images.
    gray = bytes(255 - lumas[colors[i]] * alphas[i] // 15 for i in range(4)) + b"\xff" * 252
    full = width + 2 * MARGIN
    canvas = bytearray(b"\xff") * (full * (height + 2 * MARGIN))
    for y in range(height):
        row = (top if y % 2 == 0 else bottom)[y // 2]
        at = (y + MARGIN) * full + MARGIN
        canvas[at:at + width] = row.translate(gray)
    if min(canvas) > 128:
        return start, stop, None
    return start, stop, b"P5 %d %d 255\n" % (full, height + 2 * MARGIN) + bytes(canvas)


def dvd_cues(packets: list[tuple[float, float, bytes]], lumas: list[int]) -> list[tuple[float, float, bytes]]:
    """(start, end, image) of every subtitle in a DVD stream, from its (time, duration, data) packets."""
    out = []
    for n, (pts, duration, data) in enumerate(packets):
        try:
            start, stop, image = _dvd_packet(data, lumas)
        except (struct.error, IndexError):
            continue
        if not image:
            continue
        end = pts + stop if stop else pts + duration if duration else None
        if end is None:  # until the next one, at most a few seconds
            end = min(packets[n + 1][0], pts + 5) if n + 1 < len(packets) else pts + 4
        out.append((pts + start, end, image))
    return [c for c in out if c[1] > c[0]]


# ── The text ─────────────────────────────────────────────────────────────────────────────

def read_images(images: list[bytes]) -> list[str]:
    out = []
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    with tempfile.TemporaryDirectory() as folder:
        # Tesseract wants the language in the file's name; TPCloud saves it under the artifact's.
        os.symlink(os.path.join(ARTIFACTS, "tessdata", "tessdata"), os.path.join(folder, "eng.traineddata"))
        for first in range(0, len(images), BATCH):
            names = []
            for n, image in enumerate(images[first:first + BATCH]):
                names.append(os.path.join(folder, f"{n}.pgm"))
                with open(names[-1], "wb") as f:
                    f.write(image)
            listing = os.path.join(folder, "list.txt")
            with open(listing, "w") as f:
                f.write("\n".join(names) + "\n")
            done = subprocess.run(
                ["nice", "-n", "15", os.path.join(ARTIFACTS, "tesseract", "tesseract"), listing, "stdout",
                 "--tessdata-dir", folder, "-l", "eng", "--psm", "6", "--dpi", "150", "-c", "page_separator=\f"],
                check=True, capture_output=True, env=env, timeout=1800)
            pages = done.stdout.decode(errors="replace").split("\f")  # between pages, not after the last
            if len(pages) != len(names):
                raise RuntimeError(f"tesseract read {len(pages)} of {len(names)} images")
            out += pages
    return out


def tidy(text: str) -> str:
    """Tesseract's usual slips with subtitles."""
    lines = []
    for line in text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').splitlines():
        line = re.sub(r"\s+", " ", line).strip().replace("|", "I")
        line = re.sub(r"^[-–—_~=]\s*(?=\S)", "- ", line)
        if re.search(r"\w|♪|\.\.\.|\?|!", line):
            lines.append(line)
    return "\n".join(lines)


def srt(timed: list[tuple[float, float, str]]) -> str:
    def stamp(t: float) -> str:
        ms = round(t * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    merged: list[list] = []
    for start, end, text in timed:
        if not text:
            continue
        if merged and merged[-1][2] == text and start - merged[-1][1] < 0.1:
            merged[-1][1] = end
        else:
            merged.append([start, end, text])
    return "".join(f"{n}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n" for n, (a, b, text) in enumerate(merged, 1))


# ── The library ──────────────────────────────────────────────────────────────────────────

def _tags(s: dict) -> tuple[str, str]:
    tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
    return tags.get("language", "").lower(), tags.get("title", "")


def wanted(info: dict) -> list[tuple[int, bool, str]]:
    """(stream, for the deaf, codec) of the English pictures; none when there's English text already."""
    out = []
    for s in info["streams"]:
        lang, title = _tags(s)
        flags = s.get("disposition") or {}
        if s["codec_type"] != "subtitle" or lang not in ENGLISH or flags.get("forced") or PARTIAL.search(title):
            continue
        if s.get("codec_name") in TEXT:
            return []
        if s.get("codec_name") in PICTURES:
            out.append((s["index"], bool(flags.get("hearing_impaired") or SDH.search(title)), s["codec_name"]))
    return out


def complete(tracks: list[tuple[bool, list]]) -> list:
    """The cues of the best track: the plain one, unless it only has a few lines (signs, another
    language's dialogue), which discs don't always say."""
    most = max(len(found) for _, found in tracks)
    return min((t for t in tracks if len(t[1]) >= most / 2), key=lambda t: t[0])[1]


def _beside(path: str) -> str:
    return os.path.splitext(path)[0] + ".en.srt"


def _has_english(path: str) -> bool:
    stem = os.path.splitext(os.path.basename(path))[0] + "."
    for name in os.listdir(os.path.dirname(path)):
        if name.startswith(stem) and name.lower().endswith((".srt", ".ass", ".ssa", ".vtt")):
            marks = name[len(stem):].lower().split(".")[:-1]
            if any(m in (*ENGLISH, "english") for m in marks) and "forced" not in marks:
                return True
    return False


def _hexdump(text: str) -> bytes:
    """The bytes of ffprobe's -show_data dump."""
    return bytes.fromhex("".join("".join(line.split(":", 1)[1][:41].split())
                                 for line in text.splitlines() if ":" in line))


def _dvd_track(small: str, n: int, folder: str) -> tuple[list, list[int]]:
    """(time, duration, data) of each packet of the nth track of an MKV of DVD subtitles, and its palette."""
    raw = os.path.join(folder, f"dvd{n}.bin")
    subprocess.run([tool("ffmpeg"), "-v", "error", "-nostdin", "-i", f"file:{small}", "-map", f"0:{n}",
                    "-c", "copy", "-f", "data", raw], check=True, capture_output=True, timeout=600)
    info = json.loads(subprocess.run(
        [tool("ffprobe"), "-v", "error", "-select_streams", str(n), "-show_streams", "-show_data",
         "-show_entries", "packet=pts_time,duration_time,size", "-show_packets", "-of", "json", f"file:{small}"],
        check=True, capture_output=True, timeout=600).stdout)
    with open(raw, "rb") as f:
        data = f.read()
    packets, at = [], 0
    for p in info.get("packets", []):
        size = int(p["size"])
        packets.append((float(p.get("pts_time") or 0), float(p.get("duration_time") or 0), data[at:at + size]))
        at += size
    if at != len(data):
        raise RuntimeError(f"DVD subtitle packets add up to {at} bytes, the track has {len(data)}")
    extradata = (info.get("streams") or [{}])[0].get("extradata", "")
    return packets, dvd_palette(_hexdump(extradata).decode("latin-1"))


def make(path: str) -> str | None:
    """The .en.srt made for a video, or None when it has no use for one."""
    streams = wanted(probe(path))
    if not streams:
        return None
    with tempfile.TemporaryDirectory() as folder:
        # One read of the whole film: Blu-ray tracks to .sup files, DVD ones into a small MKV.
        pgs = [(i, sdh) for i, sdh, codec in streams if codec == "hdmv_pgs_subtitle"]
        dvd = [(i, sdh) for i, sdh, codec in streams if codec == "dvd_subtitle"]
        args = [a for i, _ in pgs for a in ("-map", f"0:{i}", "-c", "copy", os.path.join(folder, f"{i}.sup"))]
        small = os.path.join(folder, "dvd.mkv")
        if dvd:
            args += [a for i, _ in dvd for a in ("-map", f"0:{i}")] + ["-c", "copy", small]
        subprocess.run(["nice", "-n", "15", tool("ffmpeg"), "-v", "error", "-nostdin", "-i", f"file:{path}", *args],
                       check=True, capture_output=True, timeout=7200)
        tracks = []
        for i, sdh in pgs:
            with open(os.path.join(folder, f"{i}.sup"), "rb") as f:
                tracks.append((sdh, cues(f.read())))
        for n, (_, sdh) in enumerate(dvd):
            tracks.append((sdh, dvd_cues(*_dvd_track(small, n, folder))))
    found = complete(tracks)
    texts = [tidy(t) for t in read_images([image for _, _, image in found])]
    if not texts or sum(map(bool, texts)) < len(texts) * 0.8:
        raise RuntimeError(f"only {sum(map(bool, texts))} of {len(texts)} subtitles could be read")
    target = _beside(path)
    part = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}.part")
    with open(part, "w", encoding="utf-8") as f:
        f.write(srt([(a, b, text) for (a, b, _), text in zip(found, texts)]))
    os.chmod(part, os.stat(path).st_mode & 0o777)
    os.replace(part, target)
    return target


def _ours_file() -> str:
    return os.path.join(DATA, "subtitles.json")


def _load() -> dict:
    """Video → [size, mtime] when it was looked at, and whether its .en.srt is ours."""
    try:
        with open(_ours_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(seen: dict) -> None:
    tmp = _ours_file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(seen, f, indent=2)
    os.replace(tmp, _ours_file())


def look(made, failed: dict) -> None:
    """One pass over the library."""
    seen, present = _load(), set()
    before = json.dumps(seen)
    for kind in ("movies", "series"):
        for root, _, files in os.walk(library(kind)):
            for name in sorted(files):
                path = os.path.join(root, name)
                if name.startswith(".") or not name.lower().endswith(".mkv"):
                    continue
                try:
                    st = os.stat(path)
                    present.add(path)
                    if time.time() - max(st.st_mtime, st.st_ctime) < SETTLED:
                        continue
                    now = [st.st_size, int(st.st_mtime)]
                    old = seen.get(path)
                    # Looked at already, unless an older reader didn't know its kind of pictures.
                    if failed.get(path) == now or old and old["file"] == now and (old["ours"] or old.get("reader", 1) >= READER):
                        continue
                    failed[path] = now
                    if old and old["ours"] and os.path.exists(_beside(path)):
                        os.remove(_beside(path))  # it was timed for the file this one replaced
                    target = None
                    if not _has_english(path):
                        started = time.time()
                        target = make(path)
                        if target:
                            log(f"subtitles: {target} ready in {time.time() - started:.0f} s")
                    seen[path] = {"file": now, "ours": bool(target), "reader": READER}
                    failed.pop(path, None)
                    _save(seen)
                    if target:
                        made(path)
                except Exception as e:
                    log(f"subtitles: {path} stays without English text: {e}")
    if STORAGE and os.path.isdir(library("movies")):
        seen = {p: v for p, v in seen.items() if p in present}
    if json.dumps(seen) != before:
        _save(seen)


def forever(made) -> None:
    """Watches the library in the background; `made(video)` tells Jellyfin."""
    def loop():
        failed: dict = {}  # not tried again until the file changes or the module restarts
        while True:
            try:
                look(made, failed)
            except Exception as e:
                log(f"subtitles: {e}")
            time.sleep(EVERY)
    if STORAGE:
        threading.Thread(target=loop, daemon=True).start()
