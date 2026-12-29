"""Subtitles that come as pictures, read into text.

A Blu-ray's subtitles are images (PGS), and so are a DVD's (VobSub), which many 4K releases still
carry as their only English ones. A player that can't draw them, which is most of them, has
the server paint them into the video: a full 4K re-encode that a small server can't keep up with.
This decodes the images and reads them with Tesseract, once, into SRT: text any player shows on
its own. prepare.py puts it in the film."""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import tempfile

from common import ARTIFACTS
from remux import tool

PICTURES = ("hdmv_pgs_subtitle", "dvd_subtitle")
BATCH = 100  # images Tesseract reads per run
MARGIN = 20  # white pixels around the text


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

# Tesseract's models, as TPCloud saves them: under the artifact's name.
MODELS = {"eng": ("tessdata", "tessdata"), "spa": ("tessdata-spa", "tessdata-spa")}


def read_images(images: list[bytes], lang: str = "eng") -> list[str]:
    out = []
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    with tempfile.TemporaryDirectory() as folder:
        # Tesseract wants the language in the file's name; TPCloud saves it under the artifact's.
        os.symlink(os.path.join(ARTIFACTS, *MODELS[lang]), os.path.join(folder, f"{lang}.traineddata"))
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
                 "--tessdata-dir", folder, "-l", lang, "--psm", "6", "--dpi", "150", "-c", "page_separator=\f"],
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


# ── What prepare.py asks for ─────────────────────────────────────────────────────────────

def complete(tracks: list[tuple[bool, list]]) -> list:
    """The cues of the best track: the plain one, unless it only has a few lines (signs, another
    language's dialogue), which discs don't always say."""
    most = max(len(found) for _, found in tracks)
    return min((t for t in tracks if len(t[1]) >= most / 2), key=lambda t: t[0])[1]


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


def pictures(path: str, tracks: list[tuple[int, str]]) -> dict[int, list]:
    """Stream → its cues, for picture subtitle tracks (stream, codec) of a video, in one read of it."""
    out: dict[int, list] = {}
    if not tracks:
        return out
    with tempfile.TemporaryDirectory() as folder:
        pgs = [i for i, codec in tracks if codec == "hdmv_pgs_subtitle"]
        dvd = [i for i, codec in tracks if codec == "dvd_subtitle"]
        args = [a for i in pgs for a in ("-map", f"0:{i}", "-c", "copy", os.path.join(folder, f"{i}.sup"))]
        small = os.path.join(folder, "dvd.mkv")
        if dvd:  # into a small MKV, read again packet by packet
            args += [a for i in dvd for a in ("-map", f"0:{i}")] + ["-c", "copy", small]
        subprocess.run(["nice", "-n", "15", tool("ffmpeg"), "-v", "error", "-nostdin", "-i", f"file:{path}", *args],
                       check=True, capture_output=True, timeout=7200)
        for i in pgs:
            with open(os.path.join(folder, f"{i}.sup"), "rb") as f:
                out[i] = cues(f.read())
        for n, i in enumerate(dvd):
            out[i] = dvd_cues(*_dvd_track(small, n, folder))
    return out


def to_text(found: list, lang: str) -> str:
    """The SRT of a track's cues, read in its language; an error when too little could be read."""
    if not found:
        raise RuntimeError("the track is empty")
    texts = [tidy(t) for t in read_images([image for _, _, image in found], lang)]
    if sum(map(bool, texts)) < len(texts) * 0.8:
        raise RuntimeError(f"only {sum(map(bool, texts))} of {len(texts)} subtitles could be read")
    return srt([(a, b, text) for (a, b, _), text in zip(found, texts)])
