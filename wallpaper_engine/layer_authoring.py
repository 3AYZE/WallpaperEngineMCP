"""Opt-in, background Web layer authoring. Native Scene serialization is untouched."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from . import core
from .web_wallpaper import _active_web, validate_web_project

DIR = "mcp_layers"
CONFIG = DIR + "/scene.json"
DATA_JS = DIR + "/scene_data.js"
RUNTIME_JS = DIR + "/runtime.js"
RUNTIME_CSS = DIR + "/runtime.css"
MAX_LAYERS = 128
MAX_ASSET = 20_000_000
ID_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{3,8}$")
ALLOWED = {"id", "type", "source", "text", "x", "y", "width", "height",
           "scale", "rotation", "opacity", "visible", "anchor", "parentId",
           "fontFamily", "fontSize", "fontWeight", "color", "shape",
           "keyframes", "loop", "dynamicText"}
MOTION_KEYS = {"x", "y", "scale", "rotation", "opacity", "reveal"}
RUNTIME_SOURCE = Path(__file__).with_name("layer_runtime.js")
RUNTIME_STYLES = Path(__file__).with_name("layer_runtime.css")


def _reject_asset_directory_links(root: Path) -> None:
    """Do not follow substituted managed-asset directories during binary writes."""
    for path in (root / DIR, root / DIR / "assets"):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise PermissionError("managed layer asset directories cannot be links or junctions")


def _linked_directory(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _finite(v: Any, minimum: float, maximum: float, name: str) -> float:
    if type(v) not in (float, int) or not math.isfinite(v) or not minimum <= v <= maximum:
        raise ValueError(f"{name} must be a finite number in [{minimum}, {maximum}]")
    return v


def _id(v: Any, name: str = "id") -> str:
    if not isinstance(v, str) or not ID_PATTERN.fullmatch(v):
        raise ValueError(f"{name} must be a safe nonempty identifier")
    return v


def _asset_path(v: Any) -> str:
    if (not isinstance(v, str) or not re.fullmatch(
        r"mcp_layers/assets/[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.(png|svg)", v
    ) or ".." in v):
        raise ValueError("layer source must be an imported PNG or SVG in mcp_layers/assets")
    return v


def _validate_layer(layer: dict, root: Path) -> None:
    if not isinstance(layer, dict) or set(layer) - ALLOWED:
        raise ValueError("invalid layer attributes")
    _id(layer.get("id"))
    kind = layer.get("type")
    if kind not in {"image", "svg", "text", "shape", "connector"}:
        raise ValueError("unsupported Web layer type")
    for key, lo, hi in (("x", -20000, 20000), ("y", -20000, 20000),
                        ("width", 1, 16384), ("height", 1, 16384),
                        ("scale", 0.01, 100), ("rotation", -36000, 36000),
                        ("opacity", 0, 1)):
        if key in layer:
            _finite(layer[key], lo, hi, key)
    if "visible" in layer and type(layer["visible"]) is not bool:
        raise ValueError("visible must be boolean")
    anchor = layer.get("anchor", [0.5, 0.5])
    if not isinstance(anchor, list) or len(anchor) != 2:
        raise ValueError("anchor must contain [x, y]")
    for n in anchor:
        _finite(n, 0, 1, "anchor")
    if "parentId" in layer:
        _id(layer["parentId"], "parentId")
    if kind in {"image", "svg"}:
        rel = _asset_path(layer.get("source"))
        if rel.endswith(".png") != (kind == "image"):
            raise ValueError("layer type and asset extension disagree")
        dest = core._require_within(root / rel, root, "layer_image")
        if not dest.is_file() or dest.is_symlink():
            raise ValueError("import the asset before adding the layer")
    if kind == "text":
        if not isinstance(layer.get("text"), str) or len(layer["text"]) > 2000:
            raise ValueError("text layer requires bounded text")
        if "fontFamily" in layer and (not isinstance(layer["fontFamily"], str) or
                                     len(layer["fontFamily"]) > 120 or
                                     any(ch in layer["fontFamily"] for ch in "<>;{}")):
            raise ValueError("fontFamily is unsafe")
        if "fontSize" in layer:
            _finite(layer["fontSize"], 1, 600, "fontSize")
        if "fontWeight" in layer:
            _finite(layer["fontWeight"], 100, 900, "fontWeight")
        if "color" in layer and not COLOR_PATTERN.fullmatch(str(layer["color"])):
            raise ValueError("text color requires hex")
        dynamic = layer.get("dynamicText")
        if dynamic is not None:
            if (not isinstance(dynamic, dict) or set(dynamic) != {"values", "intervalMs"}
                or not isinstance(dynamic["values"], list)
                or not 1 <= len(dynamic["values"]) <= 100
                or any(not isinstance(v, str) or len(v) > 300 for v in dynamic["values"])):
                raise ValueError("dynamicText values must contain 1..100 bounded strings")
            _finite(dynamic["intervalMs"], 1000, 3600000, "dynamicText.intervalMs")
    elif "dynamicText" in layer:
        raise ValueError("dynamicText applies to text layers")
    if kind in {"shape", "connector"}:
        shape = layer.get("shape")
        if not isinstance(shape, dict):
            raise ValueError("shape data required")
        required = {"kind", "stroke", "strokeWidth"}
        if kind == "connector":
            required |= {"fromId", "toId"}
        if not required <= set(shape) or set(shape) - (required | {"fill", "points"}):
            raise ValueError("invalid shape parameters")
        if shape["kind"] not in ({"line"} if kind == "connector" else {"line", "rect", "ellipse"}):
            raise ValueError("invalid shape kind")
        for key in ("stroke", "fill"):
            if key in shape and shape[key] != "none" and not COLOR_PATTERN.fullmatch(str(shape[key])):
                raise ValueError("shape color requires hex or none")
        _finite(shape["strokeWidth"], 0, 100, "strokeWidth")
        if kind == "connector":
            _id(shape["fromId"], "fromId")
            _id(shape["toId"], "toId")
        if "points" in shape:
            points = shape["points"]
            if not isinstance(points, list) or len(points) != 4:
                raise ValueError("line points require [x1,y1,x2,y2]")
            for n in points:
                _finite(n, -20000, 20000, "point")
    frames = layer.get("keyframes", [])
    if not isinstance(frames, list) or len(frames) > 64:
        raise ValueError("keyframes must be an array of at most 64")
    previous = -1
    for frame in frames:
        if (not isinstance(frame, dict) or "atMs" not in frame or
            set(frame) - (MOTION_KEYS | {"atMs", "ease"})):
            raise ValueError("invalid keyframe")
        at = _finite(frame["atMs"], 0, 3600000, "atMs")
        if at <= previous:
            raise ValueError("keyframes must have increasing atMs")
        previous = at
        if frame.get("ease", "linear") not in {"linear", "easeIn", "easeOut", "easeInOut", "step"}:
            raise ValueError("unknown easing")
        for key, value in frame.items():
            if key in MOTION_KEYS:
                lo, hi = {"opacity": (0, 1), "reveal": (0, 1),
                          "scale": (.01, 100)}.get(key, (-20000, 20000))
                _finite(value, lo, hi, key)
    if "loop" in layer and type(layer["loop"]) is not bool:
        raise ValueError("loop must be boolean")


def _validate_scene(scene: dict, root: Path) -> None:
    if not isinstance(scene, dict) or set(scene) != {"schema", "canvas", "layers"} or scene["schema"] != 1:
        raise ValueError("unsupported Web layer scene schema")
    canvas = scene["canvas"]
    if not isinstance(canvas, dict) or set(canvas) != {"width", "height", "fit", "safeArea"}:
        raise ValueError("invalid canvas")
    _finite(canvas["width"], 320, 7680, "canvas.width")
    _finite(canvas["height"], 240, 4320, "canvas.height")
    if canvas["fit"] not in {"contain", "cover"}:
        raise ValueError("fit must be contain or cover")
    if (not isinstance(canvas["safeArea"], list) or len(canvas["safeArea"]) != 4):
        raise ValueError("safeArea must be [top,right,bottom,left]")
    for n in canvas["safeArea"]:
        _finite(n, 0, 1000, "safeArea")
    layers = scene["layers"]
    if not isinstance(layers, list) or len(layers) > MAX_LAYERS:
        raise ValueError("too many layers")
    ids = set()
    for layer in layers:
        _validate_layer(layer, root)
        if layer["id"] in ids:
            raise ValueError("duplicate layer id")
        ids.add(layer["id"])
    # Every parent/connector is within the same scene; reject cycles.
    parents = {}
    for layer in layers:
        name = layer["id"]
        parent = layer.get("parentId")
        if parent:
            if parent == name or parent not in ids:
                raise ValueError("parentId must name a different existing layer")
            if layer["type"] == "connector":
                raise ValueError("connector layers must live directly on the canvas")
            parents[name] = parent
        if layer["type"] == "connector":
            for field in ("fromId", "toId"):
                if layer["shape"][field] not in ids or layer["shape"][field] == name:
                    raise ValueError("connector endpoint missing or self-linked")
    for name in parents:
        seen = {name}
        cursor = name
        while cursor in parents:
            cursor = parents[cursor]
            if cursor in seen:
                raise ValueError("parent link cycle")
            seen.add(cursor)


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _scene_js(scene: dict) -> str:
    return "window.__mcpLayerScene = " + json.dumps(scene, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + ";\n"


def _active_scene() -> tuple[str, Path, dict, str]:
    project = _active_web()["name"]
    root = core._project_dir(project)
    path = core._project_text_target(project, CONFIG, must_exist=True)
    if not (root / RUNTIME_JS).is_file() or not (root / RUNTIME_CSS).is_file():
        raise ValueError("layer runtime missing; inspect project before editing")
    payload = path.read_bytes()
    scene = json.loads(payload.decode("utf-8-sig"))
    _validate_scene(scene, root)
    data = core._project_text_target(project, DATA_JS, must_exist=True)
    if data.read_text(encoding="utf-8-sig") != _scene_js(scene):
        raise RuntimeError("scene.json and scene_data.js differ; restore a consistent checkpoint")
    return project, root, scene, hashlib.sha256(payload).hexdigest()


def enable_web_layers(width: int = 1920, height: int = 1080, fit: str = "contain") -> dict:
    """Opt-in installation; existing HTML is preserved except for three marked additions."""
    project = _active_web()["name"]
    root, meta = core._load_project_metadata(project)
    entry_rel = meta["file"]
    entry = core._project_text_target(project, entry_rel, must_exist=True)
    if (root / CONFIG).exists() or (root / RUNTIME_JS).exists():
        raise FileExistsError("layer authoring already installed or partially present")
    source = entry.read_text(encoding="utf-8-sig")
    if (source.lower().count("</head>") != 1 or source.lower().count("</body>") != 1 or
        "data-mcp-layer-runtime" in source or 'id="mcp-layer-canvas"' in source):
        raise ValueError("ambiguous HTML; cannot safely install layer authoring")
    canvas = {"width": width, "height": height, "fit": fit, "safeArea": [0, 0, 0, 0]}
    scene = {"schema": 1, "canvas": canvas, "layers": []}
    _validate_scene(scene, root)
    prefix = "../" * (len(Path(entry_rel).parts) - 1)
    source = re.sub(r"</head>", f'<link rel="stylesheet" href="{prefix}mcp_layers/runtime.css" data-mcp-layer-runtime>\n</head>',
                    source, flags=re.I)
    source = re.sub(r"</body>", '<div id="mcp-layer-canvas" data-mcp-layer-runtime></div>\n'
                    f'<script src="{prefix}mcp_layers/scene_data.js" data-mcp-layer-runtime></script>\n'
                    f'<script src="{prefix}mcp_layers/runtime.js" data-mcp-layer-runtime></script>\n</body>',
                    source, flags=re.I)
    result = core.write_active_project_files([
        {"path": entry_rel, "content": source, "expected_sha256": hashlib.sha256(entry.read_bytes()).hexdigest()},
        {"path": CONFIG, "content": _json(scene)},
        {"path": DATA_JS, "content": _scene_js(scene)},
        {"path": RUNTIME_JS, "content": RUNTIME_SOURCE.read_text(encoding="utf-8")},
        {"path": RUNTIME_CSS, "content": RUNTIME_STYLES.read_text(encoding="utf-8")},
    ])
    result["capability"] = "web_layer_authoring"
    return result


def inspect_web_layers() -> dict:
    project, root, scene, digest = _active_scene()
    return {"project": project, "scene": scene, "sha256": digest,
            "layerCount": len(scene["layers"]), "webValidation": validate_web_project(project),
            "previewKind": "headless_available", "background_mode": True}


def edit_web_layers(operations: list[dict], expected_sha256: str | None = None) -> dict:
    project, root, scene, digest = _active_scene()
    if expected_sha256 is not None and digest.lower() != str(expected_sha256).lower():
        raise RuntimeError("scene edit race detected: expected_sha256 mismatch")
    if not isinstance(operations, list) or not 1 <= len(operations) <= 50:
        raise ValueError("operations must contain 1..50 edits")
    edited = copy.deepcopy(scene)
    layers = edited["layers"]
    for change in operations:
        if not isinstance(change, dict) or "op" not in change:
            raise ValueError("operation needs op")
        kind = change["op"]
        if kind == "canvas":
            if set(change) != {"op", "changes"} or not isinstance(change["changes"], dict):
                raise ValueError("canvas changes required")
            if set(change["changes"]) - {"width", "height", "fit", "safeArea"}:
                raise ValueError("unsupported canvas change")
            edited["canvas"].update(change["changes"])
            continue
        if kind == "add":
            if set(change) - {"op", "layer", "index"} or not isinstance(change.get("layer"), dict):
                raise ValueError("add requires a layer")
            if len(layers) >= MAX_LAYERS:
                raise ValueError("layer count limit exceeded")
            idx = change.get("index", len(layers))
            if type(idx) is not int or not 0 <= idx <= len(layers):
                raise ValueError("invalid insertion index")
            layers.insert(idx, copy.deepcopy(change["layer"]))
            continue
        name = _id(change.get("id"))
        indices = [i for i, item in enumerate(layers) if item["id"] == name]
        if len(indices) != 1:
            raise ValueError(f"unknown layer: {name}")
        index = indices[0]
        if kind == "remove":
            if set(change) != {"op", "id"}:
                raise ValueError("remove accepts op/id")
            layers.pop(index)
        elif kind == "move":
            if set(change) != {"op", "id", "index"} or type(change["index"]) is not int:
                raise ValueError("move requires numeric index")
            index_to = change["index"]
            if not 0 <= index_to < len(layers):
                raise ValueError("invalid move index")
            layers.insert(index_to, layers.pop(index))
        elif kind == "visibility":
            if set(change) != {"op", "id", "visible"} or type(change["visible"]) is not bool:
                raise ValueError("visibility requires boolean")
            layers[index]["visible"] = change["visible"]
        elif kind == "replace":
            if set(change) != {"op", "id", "source"}:
                raise ValueError("replace accepts op/id/source")
            if layers[index]["type"] not in {"image", "svg"}:
                raise ValueError("replace only applies to image/svg layers")
            layers[index]["source"] = _asset_path(change["source"])
        elif kind == "update":
            if set(change) != {"op", "id", "changes"} or not isinstance(change["changes"], dict):
                raise ValueError("update requires changes")
            if set(change["changes"]) - (ALLOWED - {"id", "type", "source"}):
                raise ValueError("invalid update fields; use replace to change an asset")
            layers[index].update(copy.deepcopy(change["changes"]))
        else:
            raise ValueError(f"unknown layer operation: {kind}")
    _validate_scene(edited, root)
    return core.write_active_project_files([
        {"path": CONFIG, "content": _json(edited), "expected_sha256": digest},
        {"path": DATA_JS, "content": _scene_js(edited),
         "expected_sha256": hashlib.sha256(core._project_file(project, DATA_JS).read_bytes()).hexdigest()},
    ])


def _verified_asset(source: Path) -> bytes:
    if not source.is_file() or source.is_symlink() or source.stat().st_size > MAX_ASSET:
        raise ValueError("asset must be a regular file under 20 MB")
    data = source.read_bytes()
    if source.suffix.lower() == ".png":
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(data)) as image:
            image.load()
            if image.format != "PNG" or image.mode not in {"RGBA", "LA", "P"}:
                raise ValueError("PNG must contain an alpha channel")
            alpha = image.convert("RGBA").getchannel("A")
            if alpha.getextrema()[0] >= 255:
                raise ValueError("PNG has no transparent pixels")
            if image.width * image.height > 80_000_000:
                raise ValueError("PNG exceeds safe decode dimensions")
    elif source.suffix.lower() == ".svg":
        if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
            raise ValueError("SVG external entities are forbidden")
        element = ET.fromstring(data)
        if not element.tag.endswith("svg"):
            raise ValueError("not an SVG")
        allowed_tags = {"svg", "g", "defs", "path", "rect", "circle", "ellipse", "line",
                        "polyline", "polygon", "text", "tspan", "linearGradient", "radialGradient",
                        "stop", "clipPath", "mask", "title", "desc"}
        for node in element.iter():
            if node.tag.rsplit("}", 1)[-1] not in allowed_tags:
                raise ValueError("unsafe SVG element")
            for key, val in node.attrib.items():
                value = str(val)
                if (key.lower().startswith("on") or key.endswith("}href") or key == "href"
                    or key == "style" or re.search(r"https?:|file:|data:|javascript:|@import", value, re.I)
                    or ("url(" in value.lower() and not re.fullmatch(r"url\(#[A-Za-z][\w-]*\)", value))):
                    raise ValueError("SVG contains external or executable references")
    else:
        raise ValueError("only PNG and SVG layer assets are supported")
    return data


def import_web_layer_asset(source_path: str, name: str | None = None,
                           expected_sha256: str | None = None) -> dict:
    """Copy validated transparent artwork with rollback of this one binary path."""
    project, root, _, _ = _active_scene()
    _reject_asset_directory_links(root)
    raw_source = Path(source_path).expanduser()
    if raw_source.is_symlink():
        raise PermissionError("asset source must not be a symlink")
    source = raw_source.resolve(strict=True)
    if source.suffix.lower() not in {".png", ".svg"}:
        raise ValueError("only PNG/SVG assets can be imported")
    data = _verified_asset(source)
    filename = name if name is not None else source.name
    if (not isinstance(filename, str) or filename != Path(filename).name or
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.(png|svg)", filename) or
        filename.lower().endswith(source.suffix.lower()) is False or ".." in filename):
        raise ValueError("unsafe destination asset name or extension")
    rel = DIR + "/assets/" + filename
    raw_target = root / rel
    if raw_target.is_symlink() or raw_target.parent.is_symlink():
        raise PermissionError("asset target must not be a symlink")
    target = core._require_within(raw_target, root, "web_layer_asset")
    if target.exists() and not target.is_file():
        raise PermissionError("asset target must be a regular file")
    old = target.read_bytes() if target.exists() else None
    if old is not None:
        digest = hashlib.sha256(old).hexdigest()
        if expected_sha256 is None or expected_sha256.lower() != digest:
            raise RuntimeError("existing asset requires matching expected_sha256")
    elif expected_sha256 is not None:
        raise RuntimeError("asset edit race detected: destination absent")
    if old == data:
        return {"imported": False, "reason": "unchanged", "source": rel,
                "sha256": hashlib.sha256(data).hexdigest()}
    # Recheck immediately before write and leave the original data available for rollback.
    backup = core.backup_active_project()
    _reject_asset_directory_links(root)
    if raw_target.is_symlink() or raw_target.parent.is_symlink():
        raise PermissionError("asset destination changed to a symlink")
    current = target.read_bytes() if target.is_file() else None
    if current != old:
        raise RuntimeError("asset edit race detected before write")
    try:
        core._atomic_write_bytes(core._require_within(root / rel, root, "web_layer_asset"), data)
        if target.read_bytes() != data or not core.validate_active_project()["valid"] or not validate_web_project(project)["valid"]:
            raise RuntimeError("asset post-write validation failed")
    except Exception:
        if old is None:
            target.unlink(missing_ok=True)
        else:
            core._atomic_write_bytes(target, old)
        core._warn_throttled("layer_asset_rollback:" + project,
            "module=layer_authoring function=import_web_layer_asset object=%s state=rolled_back "
            "failed_condition=asset_validation final_decision=restore_original "
            "fail_reason=invalid_asset_or_write check_next=inspect_layer_source" % rel)
        raise
    return {"imported": True, "source": rel, "sha256": hashlib.sha256(data).hexdigest(),
            "backupId": backup["backupId"], "webValidation": validate_web_project(project),
            "background_mode": True}


def restore_web_layer_checkpoint(backup_id: str) -> dict:
    """Restore both text and MCP-owned imported images, preserving other project binaries."""
    project, root, _, _ = _active_scene()
    backup = core._resolve_project_backup(project, backup_id)
    asset_dir = root / DIR / "assets"
    before_dir = backup / DIR / "assets"
    _reject_asset_directory_links(root)
    if _linked_directory(before_dir):
        raise PermissionError("unsafe linked asset backup directory")
    if before_dir.exists() and any(p.is_symlink() for p in before_dir.rglob("*")):
        raise PermissionError("unsafe asset backup")
    # Only owned asset paths are restored. Keep a full safety checkpoint first.
    safety = core.backup_active_project()
    safety_dir = core._resolve_project_backup(project, safety["backupId"])
    def sync_assets(source_dir: Path) -> None:
        _reject_asset_directory_links(root)
        if _linked_directory(source_dir):
            raise PermissionError("unsafe linked asset backup directory")
        wanted = {}
        if source_dir.is_dir():
            for item in source_dir.iterdir():
                rel = _asset_path(DIR + "/assets/" + item.name)
                if not item.is_file() or item.is_symlink():
                    raise PermissionError("unsafe backup asset")
                wanted[item.name] = _verified_asset(item)
        if asset_dir.is_dir():
            for item in asset_dir.iterdir():
                if item.is_file() and not item.is_symlink() and item.suffix.lower() in {".png", ".svg"}:
                    if item.name not in wanted:
                        core._require_within(item, root, "restore_asset").unlink()
        for filename, payload in wanted.items():
            core._atomic_write_bytes(core._require_within(asset_dir / filename, root, "restore_asset"), payload)
    try:
        result = core.restore_active_project_backup(backup_id)
        if not result.get("restored"):
            raise RuntimeError("text restoration did not complete")
        sync_assets(before_dir)
        _active_scene()  # Require valid scene.json and synchronized scene_data.js.
        if not validate_web_project(project)["valid"]:
            raise RuntimeError("restored Web project is invalid")
    except Exception:
        core.restore_active_project_backup(safety["backupId"])
        sync_assets(safety_dir / DIR / "assets")
        raise
    return {"restored": True, "backupId": backup_id, "safetyBackupId": safety["backupId"],
            "managedAssetsRestored": True, "validation": validate_web_project(project)}

