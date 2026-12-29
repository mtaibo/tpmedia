"""What prepare.py needs to read a video: ffprobe, and the languages of a Blu-ray's tracks.

A bare .m2ts doesn't say which language each of its tracks is in; the disc's playlists do."""

from __future__ import annotations

import glob
import json
import os
import struct
import subprocess

from common import ARTIFACTS
from common import downloads as downloads_dir

SOURCES = (".m2ts", ".mts", ".ts")


def tool(name: str) -> str:
    return os.path.join(ARTIFACTS, "ffmpeg", name)


# The disc's playlists: a bare .m2ts doesn't say its tracks' languages, BDMV/PLAYLIST does.

def playlist_languages(data: bytes, clip: str) -> dict[int, str]:
    """PID → language of a clip's tracks, from an .mpls ({} when it isn't about that clip)."""
    if data[:4] != b"MPLS":
        return {}
    at = struct.unpack_from(">I", data, 8)[0]
    items = struct.unpack_from(">H", data, at + 6)[0]
    at += 10
    for _ in range(items):
        end = at + 2 + struct.unpack_from(">H", data, at)[0]
        if data[at + 2:at + 7].decode("ascii", "replace") == clip:
            multi_angle = struct.unpack_from(">H", data, at + 11)[0] & 0x10
            stn = at + 34
            if multi_angle:
                stn += 2 + 10 * (data[stn] - 1)
            video, audio, subtitles = data[stn + 4:stn + 7]
            pos, out = stn + 16, {}
            for _ in range(video + audio + subtitles):
                entry, attrs = pos + 1, pos + 1 + data[pos]
                pid = struct.unpack_from(">H", data, entry + 1)[0] if data[entry] == 1 else None
                coding = data[attrs + 1]
                lang = None
                if coding in (0x03, 0x04, 0x0F, 0x11) or 0x80 <= coding <= 0x86 or coding in (0xA1, 0xA2):
                    lang = data[attrs + 3:attrs + 6]
                elif coding in (0x90, 0x91):
                    lang = data[attrs + 2:attrs + 5]
                elif coding == 0x92:
                    lang = data[attrs + 3:attrs + 6]
                if pid is not None and lang and lang.isalpha():
                    out[pid] = lang.decode("ascii").lower()
                pos = attrs + 1 + data[attrs]
            return out
        at = end
    return {}


def disc_languages(path: str) -> dict[int, str]:
    """The languages of a library file, when its download (the same file, hardlinked) is a disc."""
    me = os.stat(path)
    if me.st_nlink < 2:
        return {}
    for root, _, files in os.walk(downloads_dir("complete")):
        if os.path.basename(root).upper() != "STREAM":
            continue
        for name in files:
            try:
                same = os.path.samestat(me, os.stat(os.path.join(root, name)))
            except OSError:
                continue
            if not same:
                continue
            out: dict[int, str] = {}  # each playlist (one per region) names only some of the tracks
            for mpls in glob.glob(os.path.join(glob.escape(os.path.dirname(root)), "PLAYLIST", "*.mpls")):
                try:
                    with open(mpls, "rb") as f:
                        out.update(playlist_languages(f.read(), os.path.splitext(name)[0]))
                except (OSError, struct.error, IndexError):
                    continue
            return out
    return {}


def probe(path: str) -> dict:
    out = subprocess.run(
        [tool("ffprobe"), "-v", "error", "-analyzeduration", "200M", "-probesize", "1G",
         "-show_format", "-show_streams", "-of", "json", f"file:{path}"],
        check=True, capture_output=True, timeout=600).stdout
    return json.loads(out)
