"""Measure MP3s on GitHub Pages and reuse results while their Git blobs are unchanged."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import re
import struct
import urllib.error
import urllib.request

from mutagen.mp3 import MP3, error as MP3Error

from gh_pages_mp3 import REF, git

CACHE_NAME = "podcast-durations.json"
PREFIX_SIZE = 4096


def previous_file(name):
    """Read only small files from the same gh-pages tree as the MP3 catalog."""
    path = f"docs/{name}"
    if not git("ls-tree", REF, "--", path):
        return None
    return git("show", f"{REF}:{path}", binary=True)


def read_prefix(url, size):
    """Reject error pages, generic downloads, stale sizes and hosts ignoring Range."""
    length = min(PREFIX_SIZE, size)
    req = urllib.request.Request(url, headers={"Range": f"bytes=0-{length - 1}"})
    with urllib.request.urlopen(req, timeout=20) as response:
        content_type = response.headers.get_content_type()
        if content_type not in ("audio/mpeg", "audio/mp3"):
            raise ValueError(f"Expected MP3, received {content_type}")
        expected = f"bytes 0-{length - 1}/{size}"
        if response.status != 206 or response.headers.get("Content-Range") != expected:
            raise ValueError(f"Invalid MP3 range, expected {expected}")
        data = response.read(length + 1)
        if len(data) != length:
            raise ValueError("Incomplete MP3 range")
        return data


def indexed_seconds(data, size):
    """Use an indexed MP3's frame count. Never extrapolate from a VBR sample."""
    # The encoder used by the downloader writes Xing (VBR) or Info (CBR).
    # Only trust a prefix when the frame count and stream size are both present.
    for match in re.finditer(b"Xing|Info", data):
        offset = match.end()
        if len(data) < offset + 12:
            continue
        flags, frames, audio_bytes = struct.unpack_from(">III", data, offset)
        if flags & 3 != 3 or not frames or not 0 <= size - audio_bytes <= match.start():
            continue
        try:
            info = MP3(BytesIO(data)).info
        except MP3Error:
            break
        if not info.sketchy and info.length >= 1:
            return int(info.length)
    return None


def git_seconds(blob, size):
    """Read a new MP3 from Git, even if the Pages build has not finished yet."""
    raw = git("cat-file", "blob", blob, binary=True)
    if len(raw) != size:
        raise ValueError("Wrong Git blob size")
    info = MP3(BytesIO(raw)).info
    if info.sketchy or info.length < 1:
        raise ValueError("Cannot determine MP3 duration")
    return int(info.length)


def bootstrap(entry):
    """On the first run, avoid checking out several GB of archived audio."""
    blob, (url, size) = entry
    try:
        seconds = indexed_seconds(read_prefix(url, size), size)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        seconds = None  # a brand new episode may not be live yet
    except (TimeoutError, urllib.error.URLError):
        seconds = None
    return blob, seconds


def durations(episodes, cache):
    """Return a fresh cache with entries for the current feed only."""
    media = {ep["blob"]: (ep["url"], ep["size"]) for ep in episodes}
    result = {sha: cache[sha] for sha in media
              if type(cache.get(sha)) is int and cache[sha] > 0}
    missing = [(sha, media[sha]) for sha in media if sha not in result]
    print(f"MP3: {len(episodes)} episodes, {len(result)} cached, {len(missing)} to measure")
    if not cache and missing:
        with ThreadPoolExecutor(max_workers=4) as pool:
            result.update((sha, seconds) for sha, seconds in pool.map(bootstrap, missing)
                          if seconds is not None)
    for sha, (_, size) in missing:
        if sha not in result:
            result[sha] = git_seconds(sha, size)
    return result
