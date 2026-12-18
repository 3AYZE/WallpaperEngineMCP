"""Background-only, verified Web wallpaper authoring and static validation."""

from __future__ import annotations

import json
import hashlib
import math
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from . import core


TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "web"
WEB_TEXT = {".html", ".htm", ".css", ".js", ".json", ".txt", ".md"}
ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".wav", ".mp3", ".ogg", ".webm"}
MAX_ASSET_BYTES = 20_000_000
MAX_REFERENCES = 500
IMAGE_SETTINGS_PREFIX = "window.__wallpaperInitialProperties = Object.freeze("


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        attr = "src" if tag in {"script", "img", "audio", "video", "source"} else "href" if tag == "link" else None
        if attr and values.get(attr):
            self.references.append(str(values[attr]))


def _local_reference(base: Path, reference: str, root: Path) -> tuple[Path | None, str | None]:
    reference = reference.strip()
    if not reference or reference.startswith("#"):
        return None, None
    if reference.startswith(("data:", "blob:")):
        return None, "embedded or dynamic dependency is not verified offline: " + reference[:100]
    parsed = urlsplit(reference)
    if parsed.scheme or parsed.netloc or reference.startswith(("/", "\\")):
        return None, f"non-local dependency: {reference}"
    unescaped = unquote(parsed.path).replace("\\", "/")
    if unescaped.startswith("/") or re.match(r"^[A-Za-z]:", unescaped):
        return None, f"invalid dependency path: {reference}"
    if not unescaped:
        return None, None
    path = (base.parent / unescaped).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        return None, f"dependency escapes project: {reference}"
    if not path.is_file():
        return None, f"missing local dependency: {reference} (from {base.relative_to(root).as_posix()})"
    return path, None


def _scan_refs(path: Path) -> list[str]:
    if path.stat().st_size > core.MAX_TEXT_READ_BYTES:
        raise ValueError(f"web source exceeds text limit: {path.name}")
    source = path.read_text(encoding="utf-8-sig")
    ext = path.suffix.casefold()
    if ext in {".html", ".htm"}:
        parser = _Links()
        parser.feed(source)
        return parser.references
    if ext == ".css":
        # CSS image/font urls and relative @imports, excluding gradients.
        return re.findall(r"url\(\s*['\"]?([^'\"\)]+)", source, flags=re.I) + re.findall(
            r"@import\s+['\"]([^'\"]+)['\"]", source, flags=re.I
        )
    if ext == ".js":
        return re.findall(r"\b(?:import|export)\s+(?:[^;\n]*?\s+from\s+)?['\"]([^'\"]+)['\"]", source)
    return []


def validate_web_project(project: str, *, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    root, loaded = core._load_project_metadata(project)
    metadata = loaded if metadata is None else metadata
    errors: list[str] = []
    warnings: list[str] = []
    if metadata.get("type") != "web":
        errors.append("Web project type must equal 'web'")
    main = metadata.get("file")
    if not isinstance(main, str) or Path(main).suffix.casefold() not in {".html", ".htm"}:
        errors.append("Web mainFile must be HTML")
    else:
        try:
            core._project_file(project, main)
        except (ValueError, FileNotFoundError, PermissionError) as exc:
            errors.append(f"invalid Web mainFile: {exc}")
    general = metadata.get("general", {})
    if not isinstance(general, dict):
        errors.append("general must be an object")
        general = {}
    properties = general.get("properties", {})
    if not isinstance(properties, dict):
        errors.append("general.properties must be an object")
        properties = {}
    for name, item in properties.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
            errors.append(f"invalid Web property key: {name!r}")
            continue
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            errors.append(f"Web property {name} must declare a type")
            continue
        kind, value = item["type"], item.get("value")
        if kind == "bool" and not isinstance(value, bool):
            errors.append(f"{name}: bool property requires a boolean")
        if kind == "slider" and (isinstance(value, bool) or not isinstance(value, (int, float)) or
                                  not isinstance(item.get("min"), (int, float)) or
                                  not isinstance(item.get("max"), (int, float)) or
                                  not item["min"] <= value <= item["max"]):
            errors.append(f"{name}: invalid slider range/default")
        if kind == "color" and (not isinstance(value, str) or len(value.split()) != 3 or
                                 any(not re.fullmatch(r"(?:0(?:\.\d+)?|1(?:\.0+)?)", x) for x in value.split())):
            errors.append(f"{name}: expected normalized RGB color")

    dependencies: list[str] = []
    checked: set[Path] = set()
    if not errors:
        queue = [core._project_file(project, str(main))]
        while queue and len(checked) < MAX_REFERENCES:
            file = queue.pop(0)
            if file in checked:
                continue
            checked.add(file)
            if file.suffix.casefold() not in {".html", ".htm", ".css", ".js"}:
                continue
            try:
                references = _scan_refs(file)
            except (UnicodeError, ValueError) as exc:
                errors.append(str(exc))
                continue
            for ref in references:
                path, error = _local_reference(file, ref, root)
                if error:
                    errors.append(error)
                elif path:
                    dependencies.append(path.relative_to(root).as_posix())
                    if path.suffix.casefold() in {".html", ".htm", ".css", ".js"}:
                        queue.append(path)
        if queue:
            errors.append("Web reference graph exceeds safety limit")
    return {"valid": not errors, "errors": errors, "warnings": warnings,
            "mainFile": main, "propertyCount": len(properties),
            "dependencies": sorted(set(dependencies)), "inspectedSources": len(checked),
            "offlineDependencies": not any("non-local dependency" in err for err in errors)}


def _active_web() -> dict[str, Any]:
    active = core.get_active_project()
    if not active.get("selected") or active["activeProject"].get("type") != "web":
        raise ValueError("select a verified Web wallpaper project first")
    return active["activeProject"]


def _web_properties(metadata: dict[str, Any]) -> dict[str, Any]:
    general = metadata.get("general")
    if not isinstance(general, dict) or not isinstance(general.get("properties"), dict):
        raise ValueError("Web general.properties is unavailable or malformed")
    return general["properties"]


def validate_setting_value(name: str, declaration: dict[str, Any], value: Any) -> None:
    """Validate only the user-property types and constraints declared by this project."""
    if not isinstance(declaration, dict):
        raise ValueError(f"{name}: property declaration is malformed")
    kind = declaration.get("type")
    if kind == "bool":
        if type(value) is not bool:
            raise ValueError(f"{name}: expected boolean")
    elif kind == "slider":
        lo, hi = declaration.get("min"), declaration.get("max")
        if (type(value) not in (float, int) or type(lo) not in (float, int)
                or type(hi) not in (float, int) or not all(math.isfinite(n) for n in (value, lo, hi))
                or lo > hi or not lo <= value <= hi):
            raise ValueError(f"{name}: value outside finite declared slider bounds")
        if not declaration.get("fraction", False) and int(value) != value:
            raise ValueError(f"{name}: slider requires a whole number")
    elif kind == "color":
        if (not isinstance(value, str) or len(value.split()) != 3 or
                any(not re.fullmatch(r"(?:0(?:\.\d+)?|1(?:\.0+)?)", x) for x in value.split())):
            raise ValueError(f"{name}: expected normalized RGB color")
    else:
        raise ValueError(f"{name}: unsupported user-property type {kind!r}")


def _image_settings_state(project: str, metadata: dict[str, Any]) -> tuple[Path, dict[str, Any], str] | None:
    """Recognize only the exact MCP image template's static initial-settings file."""
    path = core._project_text_target(project, "image-settings.js", must_exist=False)
    if not path.exists():
        return None
    source = path.read_text(encoding="utf-8")
    if not source.startswith(IMAGE_SETTINGS_PREFIX) or not source.endswith(");\n"):
        raise ValueError("image-settings.js uses unknown initialization syntax; no settings edited")
    data = json.loads(source[len(IMAGE_SETTINGS_PREFIX):-3])
    if not isinstance(data, dict) or not data:
        raise ValueError("image-settings.js has invalid initial settings")
    declared = _web_properties(metadata)
    if any(key not in declared or declared[key].get("value") != value for key, value in data.items()):
        raise ValueError("image-settings.js and project.json defaults disagree; reconcile before editing")
    return path, data, hashlib.sha256(path.read_bytes()).hexdigest()


def prepare_template_setting_edits(settings: dict[str, Any]) -> dict[str, Any]:
    """Prepare race-checked, all-or-nothing changes for declared Web defaults."""
    active = _active_web()
    if not isinstance(settings, dict) or not settings or len(settings) > 64:
        raise ValueError("settings must be a nonempty object with at most 64 properties")
    project = active["name"]
    path = core._project_text_target(project, "project.json", must_exist=True)
    payload = path.read_bytes()
    metadata = json.loads(payload.decode("utf-8-sig"))
    declared = _web_properties(metadata)
    image_state = _image_settings_state(project, metadata)
    changes: dict[str, dict[str, Any]] = {}
    for name, value in settings.items():
        if not isinstance(name, str) or name not in declared:
            raise ValueError(f"unknown Web property {name!r}; inspect declared properties")
        validate_setting_value(name, declared[name], value)
        old = declared[name]["value"]
        if old != value:
            changes[name] = {"before": old, "after": value}
    edits: list[dict[str, Any]] = []
    if changes:
        for name in changes:
            declared[name]["value"] = settings[name]
        edits.append({"path": "project.json", "content": json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
                      "expected_sha256": hashlib.sha256(payload).hexdigest()})
        if image_state:
            image_path, initial, digest = image_state
            for name in changes:
                if name in initial:
                    initial[name] = settings[name]
            if any(name in initial for name in changes):
                edits.append({"path": "image-settings.js", "content":
                              IMAGE_SETTINGS_PREFIX + json.dumps(initial, sort_keys=True, allow_nan=False) + ");\n",
                              "expected_sha256": digest})
    return {"project": project, "changes": changes, "edits": edits,
            "changedPaths": [item["path"] for item in edits],
            "background_mode": True}


def edit_template_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Edit the active Web template's declared settings via the existing transaction."""
    prepared = prepare_template_setting_edits(settings)
    if not prepared["edits"]:
        return {"edited": False, "reason": "no_changes", "changes": {},
                "changedPaths": [], "validation": core.validate_active_project(), "background_mode": True}
    result = core.write_active_project_files(prepared["edits"])
    result["changes"] = prepared["changes"] if result.get("edited") else {}
    result["background_mode"] = True
    result["webValidation"] = validate_web_project(prepared["project"])
    return result


def create_web_project(
    project: str, title: str, template: str = "night",
    *, image_bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create one isolated editable Web project using shipped local sources."""
    if not isinstance(project, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", project) or project.startswith("_"):
        raise ValueError("project must be a simple new directory name")
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        raise ValueError("title must contain 1..120 characters")
    if template not in {"night", "blank", "interactive", "audio_visualizer", "clock", "image2d"}:
        raise ValueError("unknown verified Web template")
    if (template == "image2d") != (image_bundle is not None):
        raise ValueError("image2d template requires prevalidated image sources")
    root = core.myprojects_root()
    destination = root / project
    core._require_within(destination, root, "web_project_create")
    if destination.exists():
        raise FileExistsError("project directory already exists; existing projects are preserved")
    source_dir = TEMPLATES / template
    if source_dir.is_symlink() or not source_dir.is_dir():
        raise ValueError("built-in Web template directory is missing or unsafe")
    if any(path.is_symlink() for path in source_dir.rglob("*")):
        raise ValueError("built-in Web template contains a symbolic link")
    sources = sorted(path for path in source_dir.rglob("*") if path.is_file())
    if not sources or len(sources) > core.MAX_EDIT_FILES:
        raise ValueError("built-in Web template is missing or exceeds file limit")
    destination.mkdir(parents=False, exist_ok=False)
    try:
        for source in sources:
            relative = source.relative_to(source_dir)
            target = core._require_within(destination / relative, destination, "web_template_file")
            if target.suffix.casefold() not in WEB_TEXT:
                raise PermissionError("template contains a non-text file")
            data = source.read_bytes()
            core._validate_text_bytes(target, data)
            target.parent.mkdir(parents=True, exist_ok=True)
            core._atomic_write_bytes(target, data)
        asset_names: list[str] = []
        if image_bundle is not None:
            items = image_bundle["assets"]
            if not 1 <= len(items) <= 6:
                raise ValueError("image wallpaper requires 1..6 layers")
            markup: list[str] = []
            for i, item in enumerate(items):
                suffix = item["extension"]
                if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
                    raise ValueError("invalid verified image extension")
                payload = item["bytes"]
                if not isinstance(payload, bytes) or len(payload) > MAX_ASSET_BYTES:
                    raise ValueError("image payload exceeds asset limit")
                name = f"assets/layer_{i}{suffix}"
                dest = core._require_within(destination / name, destination, "image_asset")
                core._atomic_write_bytes(dest, payload)
                asset_names.append(name)
                depth = item.get("depth", round(.18 + .20 * i, 2))
                markup.append(f'<img class="image-layer" src="{name}" alt="" '
                              f'style="--depth:{depth};z-index:{10+i*20}" draggable="false">')
            index = destination / "index.html"
            html = index.read_text(encoding="utf-8")
            if html.count("<!-- MCP_IMAGE_LAYERS -->") != 1:
                raise ValueError("image2d template layer marker missing or ambiguous")
            core._atomic_write_bytes(
                index, html.replace("<!-- MCP_IMAGE_LAYERS -->", "\n".join(markup)).encode("utf-8")
            )
        metadata = json.loads((destination / "project.json").read_text(encoding="utf-8"))
        metadata["title"] = title.strip()
        if image_bundle is not None:
            for name, value in image_bundle["settings"].items():
                metadata["general"]["properties"][name]["value"] = value
            metadata["description"] = (
                f"Offline layered 2D image animation (Web wallpaper; {image_bundle['preset']} preset)"
            )
            settings_path = core._require_within(
                destination / "image-settings.js", destination, "image_settings_source"
            )
            serialized = json.dumps(image_bundle["settings"], sort_keys=True, allow_nan=False)
            config_source = f"window.__wallpaperInitialProperties = Object.freeze({serialized});\n"
            core._atomic_write_bytes(settings_path, config_source.encode("utf-8"))
        core._atomic_write_bytes(destination / "project.json", json.dumps(metadata, indent=2).encode("utf-8"))
        if image_bundle is not None:
            verification = validate_web_project(project)
            if not verification["valid"]:
                raise ValueError(f"image wallpaper failed Web validation: {verification['errors']}")
            if not set(asset_names).issubset(verification["dependencies"]):
                raise ValueError("image asset dependency verification incomplete")
        validation = core.validate_project(project)
        if not validation["valid"]:
            raise ValueError(f"template failed validation: {validation['errors']}")
        backup = core.backup_project(project)
        selected = core.select_project(project)
        return {"created": True, "project": project, "title": title, "template": template,
                "files": ([p.relative_to(source_dir).as_posix() for p in sources] +
                          (["image-settings.js"] if image_bundle else []) + asset_names),
                "validation": validation, "baseline": selected["baseline"],
                "backupId": backup.get("backupId"), "backup": backup.get("backup"),
                "background_mode": True, "editorUsed": False,
                "projectType": "web",
                "nativeSceneStatus": "EDITOR_REQUIRED" if image_bundle else None,
                "imageLayers": len(asset_names)}
    except Exception:
        shutil.rmtree(destination)  # Only a brand-new directory owned by this attempt.
        raise


def inspect_web_project() -> dict[str, Any]:
    active = _active_web()
    metadata = core._load_project_metadata(active["name"])[1]
    props = metadata.get("general", {}).get("properties", {})
    return {"project": active["name"], "metadata": metadata,
            "editableSettings": props if isinstance(props, dict) else {},
            "settingsEditTool": "edit_template_settings",
            "webValidation": validate_web_project(active["name"]),
            "inventory": core.inspect_active_project(), "background_mode": True}


def edit_web_project(edits: list[dict[str, Any]]) -> dict[str, Any]:
    active = _active_web()
    if not isinstance(edits, list) or not edits or len(edits) > core.MAX_EDIT_FILES:
        raise ValueError("edits must be a bounded nonempty list")
    metadata = core._load_project_metadata(active["name"])[1]
    prepared = []
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) - {"path", "content", "expected_sha256"}:
            raise ValueError("Web edit accepts only path/content/expected_sha256")
        path = edit.get("path")
        if not isinstance(path, str) or Path(path).suffix.casefold() not in WEB_TEXT:
            raise PermissionError("Web edits are restricted to supported text sources")
        target = core._project_text_target(active["name"], path, must_exist=False)
        if target.name.casefold() == "project.json":
            updated = json.loads(str(edit.get("content")))
            if not isinstance(updated, dict) or updated.get("type") != "web" or updated.get("file") != metadata.get("file"):
                raise ValueError("project.json cannot change Web type or mainFile")
            if any(updated.get(key) != metadata.get(key) for key in set(updated) | set(metadata)
                   if key not in {"title", "description", "general"}):
                raise ValueError("project.json changes limited to title, description and Web general settings")
        prepared.append(edit)
    result = core.write_active_project_files(prepared)
    result["background_mode"] = True
    result["webValidation"] = validate_web_project(active["name"])
    return result
