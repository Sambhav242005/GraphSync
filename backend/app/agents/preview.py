"""Discover a single web target and validate only bounded Chromium pixel data from Docker."""

from base64 import b64decode
import json
import re
import struct
from uuid import uuid4
import zlib

from app.db.verification import PreviewFrame

from .context import safe_text

DEVICES = {"desktop": (1440, 900), "tablet": (820, 1180), "mobile": (390, 844)}
PNG = b"\x89PNG\r\n\x1a\n"


def web_root(files):
    roots = {}
    for path in files:
        directory, _, name = path.rpartition("/")
        if name not in ("index.html", "package.json") or not re.fullmatch(r"[\w./@ +\-]*", directory):
            continue
        if any(not item or item.startswith(".") or re.search(r"secret|password|token|credential|private", item, re.I)
               for item in directory.split("/") if directory):
            continue
        prefix = directory + "/" if directory else ""
        try:
            build = json.loads(files.get(prefix+"package.json", b"{}")).get("scripts", {}).get("build")
        except (ValueError, AttributeError):
            continue
        if build and re.search(r"\bnext\s+build\b", str(build)):
            roots[prefix] = "next"
        elif build and (prefix+"index.html" in files or
                        re.search(r"\b(vite|react-scripts|astro|webpack)\b", str(build))):
            roots[prefix] = "build"
        elif name == "index.html" and not build:
            roots[prefix] = "static"
    return next(iter(roots.items())) if len(roots) == 1 else None


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def clean_png(data, width, height):
    """Keep decoded scanlines for the requested RGB(A) viewport. Discard ancillary chunks."""
    if not data.startswith(PNG) or len(data) > 2_000_000 or not 1 <= width <= 1440 or not 1 <= height <= 1180:
        raise ValueError
    offset, header, compressed, ended = 8, None, bytearray(), False
    while offset+12 <= len(data):
        size = int.from_bytes(data[offset:offset+4], "big")
        end = offset+8+size
        if end+4 > len(data) or ended or zlib.crc32(data[offset+4:end]) != int.from_bytes(data[end:end+4], "big"):
            raise ValueError
        tag = data[offset+4:offset+8]
        payload = data[offset+8:end]
        if tag == b"IHDR":
            if header is not None or offset != 8 or size != 13:
                raise ValueError
            w, h, depth, color, comp, filters, interlace = struct.unpack(">IIBBBBB", payload)
            if (w, h, depth, comp, filters, interlace) != (width, height, 8, 0, 0, 0) or color not in (2, 6):
                raise ValueError
            header = payload
        elif tag == b"IDAT":
            compressed.extend(payload)
        elif tag == b"IEND" and not payload:
            ended = True
        elif not tag[:1].islower():
            raise ValueError
        offset = end+4
    if not ended or offset != len(data) or not header:
        raise ValueError
    stride = 1 + width * (3 if header[9] == 2 else 4)
    decoder = zlib.decompressobj()
    try:
        pixels = decoder.decompress(compressed, stride*height+1)
    except zlib.error:
        raise ValueError from None
    if (len(pixels) != stride*height or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail
            or any(flag > 4 for flag in pixels[::stride])):
        raise ValueError
    result = PNG + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(pixels)) + _chunk(b"IEND", b"")
    if len(result) > 2_000_000:
        raise ValueError
    return result


def capture(trace, response, duration_ms):
    """A preview is auxiliary. Its presence or failure cannot manufacture passing test evidence."""
    frames = []
    try:
        if not isinstance(response, dict) or len(response["frames"]) != len(DEVICES):
            raise ValueError
        for (device, (width, height)), item in zip(DEVICES.items(), response["frames"], strict=True):
            if (item["device"] != device or not isinstance(item["text"], str) or
                    len(item["text"]) > 128_000 or not safe_text(item["text"]) or
                    not isinstance(item["data"], str) or len(item["data"]) > 2_700_000):
                raise ValueError
            frame = PreviewFrame(id=uuid4(), device=device, width=width, height=height,
                                 page_errors=item["pageErrors"], request_errors=item["requestErrors"])
            frames.append((frame, clean_png(b64decode(item["data"], validate=True), width, height)))
    except (ValueError, KeyError, TypeError):
        trace.add("Preview unavailable or restricted", "preview", None, duration_ms=duration_ms)
        return
    for frame, pixels in frames:
        trace.files[frame.id] = ("png", pixels)
        trace.frames.append(frame)
    trace.add("Playwright · Chromium", "preview", 0, duration_ms=duration_ms)
