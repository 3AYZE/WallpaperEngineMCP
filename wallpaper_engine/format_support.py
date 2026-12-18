"""Read-only format identification and bounded MP4 metadata inspection.

Formats are recognized from native project metadata and verified main files.
No external application, media player, codec, or editor is executed.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mov", ".webm"}
APP_EXTENSIONS = {".exe", ".scr"}
MAX_MP4_BYTES = 2**34  # File size cap for random-access header inspection only.
MAX_BOXES = 15000


def identify_format(metadata: dict[str, Any], main_file: Path) -> dict[str, Any]:
    """Detect subtype without extrapolating unknown native Scene object schemas."""
    from . import core

    kind = metadata.get("type")
    ext = main_file.suffix.casefold()
    if kind == "web" and ext in {".html", ".htm"}:
        return {"format": "Web", "capability": "BACKGROUND_SUPPORTED", "preview": "HEADLESS_BROWSER"}
    if (kind == "scene" or (kind is None and ext == ".json")) and ext == ".json":
        try:
            scene = core._read_json(main_file)
        except (OSError, ValueError):
            return {"format": "Scene (unverified)", "capability": "READ_ONLY", "preview": "EDITOR_REQUIRED"}
        if isinstance(scene, dict) and isinstance(scene.get("general"), dict):
            projection = scene["general"].get("orthogonalprojection", "absent")
            if isinstance(projection, dict) and projection.get("width") and projection.get("height"):
                subtype = "2D Scene"
            elif projection is None:
                subtype = "3D Scene"
            else:
                subtype = "Scene (unverified)"
            return {"format": subtype, "sceneVersion": scene.get("version"),
                    "objectCount": len(scene.get("objects", [])) if isinstance(scene.get("objects"), list) else None,
                    "capability": "BACKGROUND_SUPPORTED" if subtype != "Scene (unverified)" and scene.get("objects") == [] else "READ_ONLY",
                    "objectEditing": "SCHEMA_GATED", "preview": "EDITOR_REQUIRED"}
    if ext in VIDEO_EXTENSIONS and kind in (None, "video"):
        return {"format": "Video", "capability": "READ_ONLY", "creation": "EDITOR_REQUIRED", "preview": "EDITOR_REQUIRED"}
    if ext in APP_EXTENSIONS and kind in (None, "application", "app"):
        return {"format": "Application", "capability": "READ_ONLY", "creation": "UNSUPPORTED", "preview": "UNSUPPORTED", "binaryExecution": False}
    return {"format": "Unknown", "capability": "READ_ONLY", "preview": "UNSUPPORTED"}


def _boxes(stream, start: int, end: int, budget: list[int]):
    """Walk bounded MP4 boxes without trusting file-controlled lengths."""
    position = start
    while position + 8 <= end:
        budget[0] += 1
        if budget[0] > MAX_BOXES:
            raise ValueError("too many MP4 boxes")
        stream.seek(position)
        header = stream.read(8)
        size, atom = struct.unpack(">I4s", header)
        prefix = 8
        if size == 1:
            if position + 16 > end:
                raise ValueError("invalid extended MP4 atom")
            size = struct.unpack(">Q", stream.read(8))[0]
            prefix = 16
        elif size == 0:
            size = end - position
        if size < prefix or size > end - position:
            raise ValueError("invalid MP4 box boundary")
        yield atom, position + prefix, position + size
        position += size
    if position != end:
        raise ValueError("trailing partial MP4 box")


def _mvhd(stream, begin: int, end: int) -> float | None:
    stream.seek(begin)
    data = stream.read(min(36, end-begin))
    if len(data) < 20:
        return None
    version = data[0]
    if version == 0 and len(data) >= 20:
        timescale, duration = struct.unpack_from(">II", data, 12)
    elif version == 1 and len(data) >= 32:
        timescale, duration = struct.unpack_from(">IQ", data, 20)
    else:
        return None
    if timescale == 0:
        return None
    return round(duration / timescale, 3)


def _track(stream, begin: int, end: int, budget: list[int]) -> dict[str, Any]:
    track: dict[str, Any] = {}
    timescale = 0
    ticks = 0
    frames = 0
    media_handler = None
    for atom, a, b in _boxes(stream, begin, end, budget):
        if atom == b"tkhd":
            stream.seek(a)
            version = stream.read(1)
            if version:
                offset = 88 if version[0] == 1 else 76
                if b - a >= offset + 8:
                    stream.seek(a + offset)
                    width, height = struct.unpack(">II", stream.read(8))
                    track.update({"width": width >> 16, "height": height >> 16})
        if atom != b"mdia":
            continue
        for child, c, d in _boxes(stream, a, b, budget):
            if child == b"hdlr" and d-c >= 12:
                stream.seek(c+8)
                media_handler = stream.read(4)
            if child == b"mdhd":
                stream.seek(c)
                version = stream.read(1)
                offset = 20 if version and version[0] == 1 else 12
                if d-c >= offset+4:
                    stream.seek(c+offset)
                    timescale = struct.unpack(">I", stream.read(4))[0]
            if child != b"minf":
                continue
            for st, s, e in _boxes(stream, c, d, budget):
                if st != b"stbl":
                    continue
                for leaf, l, r in _boxes(stream, s, e, budget):
                    if leaf == b"stsd" and r-l >= 16:
                        stream.seek(l+12)
                        track["codecFourCC"] = stream.read(4).decode("latin-1")
                    if leaf == b"stts" and r-l >= 8:
                        stream.seek(l+4)
                        count = struct.unpack(">I", stream.read(4))[0]
                        if count > MAX_BOXES or count * 8 > r-l-8:
                            raise ValueError("invalid MP4 time table")
                        for _ in range(count):
                            n, delta = struct.unpack(">II", stream.read(8))
                            frames += n
                            ticks += n * delta
    if media_handler == b"vide" and timescale and ticks and frames:
        track["framerate"] = round(frames * timescale / ticks, 3)
    track["kind"] = "video" if media_handler == b"vide" else "other"
    return track


def inspect_video_file(path: Path) -> dict[str, Any]:
    """Read a bounded ISO BMFF/MP4 header; other containers remain unverified."""
    size = path.stat().st_size
    result: dict[str, Any] = {"bytes": size, "container": path.suffix.casefold().lstrip('.'),
                              "videoInspection": "UNVERIFIED", "loopBehavior": "EDITOR_REQUIRED"}
    if path.suffix.casefold() not in {".mp4", ".m4v", ".mov"}:
        result["reason"] = "No confirmed safe metadata parser for this container"
        return result
    if size < 16 or size > MAX_MP4_BYTES:
        result["reason"] = "MP4 file is empty, truncated, or exceeds inspection limit"
        return result
    try:
        with path.open("rb") as stream:
            budget = [0]
            moov = None
            has_ftyp = False
            for atom, begin, end in _boxes(stream, 0, size, budget):
                if atom == b"ftyp":
                    has_ftyp = True
                if atom == b"moov":
                    moov = (begin, end)
            if not has_ftyp or moov is None:
                raise ValueError("missing MP4 ftyp/moov")
            tracks = []
            for atom, begin, end in _boxes(stream, *moov, budget):
                if atom == b"mvhd":
                    result["durationSeconds"] = _mvhd(stream, begin, end)
                elif atom == b"trak":
                    track = _track(stream, begin, end, budget)
                    if track["kind"] == "video":
                        tracks.append(track)
            result["videoTracks"] = tracks
            if not tracks:
                raise ValueError("MP4 does not describe a video track")
            result["videoInspection"] = "HEADER_PARSED"
            result["resolution"] = [tracks[0].get("width"), tracks[0].get("height")]
            result["framerate"] = tracks[0].get("framerate")
            result["codecFourCC"] = tracks[0].get("codecFourCC")
            result["codecCompatibility"] = "UNVERIFIED"
    except (OSError, ValueError, struct.error) as exc:
        result["reason"] = str(exc)[:200]
    return result


def inspect_format(project: str) -> dict[str, Any]:
    from . import core

    _, metadata = core._load_project_metadata(project)
    main = core._project_file(project, metadata["file"])
    result = identify_format(metadata, main)
    result["mainFile"] = main.relative_to(core._project_dir(project)).as_posix()
    if result["format"] == "Video":
        result["media"] = inspect_video_file(main)
    return result
