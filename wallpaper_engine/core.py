"""Safe Wallpaper Engine project inspection helpers."""

from __future__ import annotations

import json
import hashlib
import logging
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from . import scene_schema

LOGGER = logging.getLogger("wallpaper_engine")
if not LOGGER.handlers:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    LOGGER.addHandler(handler)
LOGGER.setLevel(logging.INFO)

SERVER_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MYPROJECTS_ROOT = SERVER_ROOT.parent
DEFAULT_SCENESCRIPT_REFERENCE = (
    SERVER_ROOT.parents[2] / "ui" / "dist" / "monaco" / "autocomplete" / "lib.sceneScript.d.ts"
)
ACTIVE_STATE_ENV = "WALLPAPER_ENGINE_MCP_STATE_FILE"
DEFAULT_ACTIVE_STATE_PATH = SERVER_ROOT / "state" / "active_project.json"
TEXT_EXTENSIONS = {
    ".json",
    ".txt",
    ".md",
    ".js",
    ".ts",
    ".html",
    ".htm",
    ".css",
    ".ini",
    ".cfg",
    ".xml",
    ".vdf",
}
READ_ONLY_BINARY_EXTENSIONS = {".dxs"}
MAX_TEXT_READ_BYTES = 2_000_000
MAX_SEARCH_RESULTS = 200
MAX_EDIT_FILES = 50
_WARN_TIMES: dict[str, float] = {}
_ACTIVE_LOCK = threading.RLock()
_ACTIVE_PROJECT: str | None = None
_ACTIVE_ROOT: Path | None = None
_ACTIVE_BASELINE: dict[str, dict[str, Any]] | None = None
_ACTIVE_SELECTED_AT: float | None = None


def _warn_throttled(key: str, message: str, interval: float = 10.0) -> None:
    now = time.monotonic()
    if now - _WARN_TIMES.get(key, 0.0) >= interval:
        LOGGER.warning(message)
        _WARN_TIMES[key] = now


def myprojects_root() -> Path:
    configured = os.environ.get("WALLPAPER_ENGINE_MYPROJECTS")
    if configured:
        return Path(configured).expanduser().resolve()
    return DEFAULT_MYPROJECTS_ROOT.resolve()


def backup_root() -> Path:
    configured = os.environ.get("WALLPAPER_ENGINE_MCP_BACKUPS")
    if configured:
        return Path(configured).expanduser().resolve()
    return (SERVER_ROOT / "backups").resolve()


def active_state_path() -> Path:
    """Return the MCP-owned active-project state file path."""
    configured = os.environ.get(ACTIVE_STATE_ENV)
    candidate = (
        Path(configured).expanduser().resolve()
        if configured
        else DEFAULT_ACTIVE_STATE_PATH.resolve()
    )
    root = myprojects_root().resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError("active project state file must stay inside myprojects") from exc
    return candidate


def _require_within(path: Path, root: Path, label: str) -> Path:
    resolved = path.resolve()
    root = root.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        _warn_throttled(
            f"path:{label}:{resolved}",
            "module=core function=_require_within object=%s state=rejected "
            "failed_condition=outside_root final_decision=deny "
            "fail_reason=path_escape check_next=use_path_inside_configured_root"
            % label,
        )
        raise PermissionError(f"{label} escapes the configured root") from exc
    return resolved


def _project_dir(project: str) -> Path:
    if not isinstance(project, str) or not project.strip():
        raise ValueError("project must be a non-empty directory name")
    if Path(project).name != project or "/" in project or "\\" in project or project in {".", ".."}:
        raise PermissionError("project must be an immediate child directory name")

    root = myprojects_root()
    candidate = _require_within(root / project, root, "project")
    if candidate.parent != root:
        raise PermissionError("project must be an immediate child of myprojects")
    if not candidate.is_dir():
        raise FileNotFoundError(f"project not found: {project}")
    if not (candidate / "project.json").is_file():
        raise ValueError(f"directory is not a Wallpaper Engine project: {project}")
    return candidate


def _project_file(project: str, relative_path: str) -> Path:
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("relative_path must be non-empty")
    rel = Path(relative_path)
    if rel.is_absolute():
        raise PermissionError("absolute paths are not allowed")

    project_dir = _project_dir(project)
    candidate = _require_within(project_dir / rel, project_dir, "project_file")
    if not candidate.is_file():
        raise FileNotFoundError(f"project file not found: {relative_path}")
    return candidate


def _project_text_target(project: str, relative_path: str, *, must_exist: bool) -> Path:
    """Resolve one writable text target inside an editable project.

    The target may be missing only when ``must_exist`` is false. Existing or
    future file types outside the explicit text allowlist remain read-only.
    """
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError("relative_path must be non-empty")
    rel = Path(relative_path)
    if rel.is_absolute():
        raise PermissionError("absolute paths are not allowed")

    project_dir = _project_dir(project)
    candidate = _require_within(project_dir / rel, project_dir, "project_text_target")
    if candidate == project_dir:
        raise PermissionError("project root is not a writable file target")
    if candidate.suffix.lower() not in TEXT_EXTENSIONS:
        raise PermissionError("only allowlisted text file types may be written")

    # Resolve the parent independently so junction/symlink escapes are rejected
    # even when the target file does not exist yet.
    parent = _require_within(candidate.parent, project_dir, "project_text_parent")
    if must_exist and not candidate.is_file():
        raise FileNotFoundError(f"project file not found: {relative_path}")
    if candidate.exists() and not candidate.is_file():
        raise PermissionError("writable target must be a regular file")
    if parent.exists() and not parent.is_dir():
        raise PermissionError("writable target parent is not a directory")
    return candidate


def _validate_text_content(path: Path, content: str) -> bytes:
    if not isinstance(content, str):
        raise ValueError("content must be UTF-8 text")
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_TEXT_READ_BYTES:
        raise ValueError(f"text content exceeds {MAX_TEXT_READ_BYTES} bytes")
    if path.suffix.lower() == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"invalid JSON for {path.name} at line {exc.lineno}, column {exc.colno}"
            ) from exc
    return encoded


def _validate_text_bytes(path: Path, payload: bytes) -> None:
    if len(payload) > MAX_TEXT_READ_BYTES:
        raise ValueError(f"text content exceeds {MAX_TEXT_READ_BYTES} bytes")
    try:
        content = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"backup text file is not valid UTF-8: {path.name}") from exc
    if path.suffix.lower() == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"invalid JSON for {path.name} at line {exc.lineno}, column {exc.colno}"
            ) from exc


def _read_json(path: Path) -> Any:
    if path.stat().st_size > MAX_TEXT_READ_BYTES:
        raise ValueError(f"JSON file exceeds {MAX_TEXT_READ_BYTES} bytes")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ValueError(f"JSON file is not UTF-8 text: {path.name}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"invalid JSON in {path.name} at line {exc.lineno}, column {exc.colno}"
        ) from exc


def _classify_file(path: Path) -> str:
    if path.suffix.lower() in READ_ONLY_BINARY_EXTENSIONS:
        return "binary_read_only"
    if path.suffix.lower() in TEXT_EXTENSIONS:
        return "text"
    return "unknown_read_only"


def _safe_inventory(project_dir: Path) -> list[dict[str, Any]]:
    inventory: list[dict[str, Any]] = []
    for path in sorted(project_dir.rglob("*")):
        if not path.is_file():
            continue
        try:
            resolved = _require_within(path, project_dir, "inventory_file")
        except PermissionError:
            inventory.append(
                {
                    "path": path.relative_to(project_dir).as_posix(),
                    "kind": "unsafe_link",
                    "readOnly": True,
                }
            )
            continue
        kind = _classify_file(resolved)
        inventory.append(
            {
                "path": resolved.relative_to(project_dir).as_posix(),
                "size": resolved.stat().st_size,
                "kind": kind,
                "readOnly": kind != "text",
            }
        )
    return inventory


def _load_project_metadata(project: str) -> tuple[Path, dict[str, Any]]:
    project_dir = _project_dir(project)
    metadata = _read_json(project_dir / "project.json")
    if not isinstance(metadata, dict):
        raise ValueError("project.json must contain a JSON object")
    return project_dir, metadata


def _scene_path(project: str, metadata: dict[str, Any]) -> Path:
    scene_ref = metadata.get("file")
    if not isinstance(scene_ref, str) or not scene_ref.strip():
        raise ValueError("project.json does not contain a valid 'file' reference")
    path = _project_file(project, scene_ref)
    if path.suffix.lower() != ".json":
        raise ValueError("only verified JSON scene files are supported")
    return path


def _object_kind(obj: dict[str, Any]) -> str:
    # V0.2 intentionally does not infer object types from field names. No inner
    # object schema has yet been captured from Wallpaper Engine serialization.
    return "unknown"


def _load_scene(project: str) -> tuple[Path, Path, dict[str, Any], list[Any]]:
    project_dir, metadata = _load_project_metadata(project)
    scene_path = _scene_path(project, metadata)
    scene = _read_json(scene_path)
    if not isinstance(scene, dict):
        raise ValueError("scene file must contain a JSON object")

    objects = scene.get("objects", [])
    if objects is None:
        objects = []
    if not isinstance(objects, list):
        raise ValueError("scene 'objects' must be an array when present")
    return project_dir, scene_path, scene, objects


def scenescript_reference_path() -> Path:
    configured = os.environ.get("WALLPAPER_ENGINE_SCENESCRIPT_REFERENCE")
    path = Path(configured).expanduser() if configured else DEFAULT_SCENESCRIPT_REFERENCE
    resolved = path.resolve()
    if resolved.name != "lib.sceneScript.d.ts":
        raise ValueError("SceneScript reference must be lib.sceneScript.d.ts")
    return resolved


def _clear_persisted_active_project() -> None:
    path = active_state_path()
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        _warn_throttled(
            f"active_state_clear:{path}",
            "module=core function=_clear_persisted_active_project object=%s state=warning "
            "failed_condition=state_file_delete final_decision=memory_state_cleared "
            "fail_reason=%s check_next=remove_stale_state_file" % (path, exc),
        )


def _clear_active_project(*, persisted: bool = False) -> None:
    global _ACTIVE_PROJECT, _ACTIVE_ROOT, _ACTIVE_BASELINE, _ACTIVE_SELECTED_AT
    with _ACTIVE_LOCK:
        _ACTIVE_PROJECT = None
        _ACTIVE_ROOT = None
        _ACTIVE_BASELINE = None
        _ACTIVE_SELECTED_AT = None
    if persisted:
        _clear_persisted_active_project()


def _persist_active_project(project: str) -> None:
    """Atomically persist only the validated immediate-child project identifier."""
    if Path(project).name != project or project in {".", ".."} or "/" in project or "\\" in project:
        raise PermissionError("active project state must contain an immediate child directory name")
    path = active_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    payload = {"version": 1, "project": project}
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _restore_persisted_active_project() -> bool:
    """Restore a safe active project from MCP-owned state, rebuilding a fresh baseline."""
    global _ACTIVE_PROJECT, _ACTIVE_ROOT, _ACTIVE_BASELINE, _ACTIVE_SELECTED_AT
    path = active_state_path()
    if not path.is_file():
        return False
    try:
        raw = _read_json(path)
        if not isinstance(raw, dict) or raw.get("version") != 1:
            raise ValueError("active project state must be a version 1 JSON object")
        project = raw.get("project")
        if not isinstance(project, str) or not project.strip():
            raise ValueError("active project state is missing the project identifier")
        project = project.strip()
        if Path(project).name != project or project in {".", ".."} or "/" in project or "\\" in project:
            raise PermissionError("persisted project identifier is not an immediate child directory name")
        project_dir = _project_dir(project)
        descriptor = _describe_project(project_dir)
        if not descriptor.get("selectable"):
            raise ValueError(
                f"persisted project is not selectable: {descriptor.get('error', 'invalid metadata')}"
            )
        baseline, unsafe_paths = _snapshot_project(project)
        if unsafe_paths:
            raise PermissionError(
                "persisted project contains unsafe paths: " + ", ".join(unsafe_paths)
            )
        selected_at = time.time()
        with _ACTIVE_LOCK:
            _ACTIVE_PROJECT = project
            _ACTIVE_ROOT = myprojects_root()
            _ACTIVE_BASELINE = baseline
            _ACTIVE_SELECTED_AT = selected_at
        LOGGER.info(
            "module=core function=_restore_persisted_active_project object=%s state=restored "
            "final_decision=active_project_restored files=%d check_next=get_active_project",
            project,
            len(baseline),
        )
        return True
    except Exception as exc:
        _clear_active_project(persisted=True)
        _warn_throttled(
            f"active_state_invalid:{path}",
            "module=core function=_restore_persisted_active_project object=%s state=cleared "
            "failed_condition=invalid_persisted_state final_decision=fail_closed "
            "fail_reason=%s check_next=select_project"
            % (path, exc),
        )
        return False


def _validate_project_query(query: str) -> str:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("project query must be non-empty")
    query = query.strip()
    if query in {".", ".."} or "/" in query or "\\" in query:
        raise PermissionError("project query must be a name or title, not a path")
    return query


def _describe_project(child: Path) -> dict[str, Any]:
    root = myprojects_root()
    safe_child = _require_within(child, root, "discovered_project")
    if safe_child.parent != root:
        raise PermissionError("project must be an immediate child of myprojects")

    descriptor: dict[str, Any] = {
        "name": child.name,
        "path": str(safe_child),
        "title": None,
        "type": None,
        "mainFile": None,
        "version": None,
        "validMetadata": False,
        "selectable": False,
    }
    try:
        metadata = _read_json(safe_child / "project.json")
        if not isinstance(metadata, dict):
            raise ValueError("project.json must contain a JSON object")
        descriptor.update(
            {
                "title": metadata.get("title"),
                "type": metadata.get("type"),
                "mainFile": metadata.get("file"),
                "version": metadata.get("version"),
                "validMetadata": True,
            }
        )
        main_ref = metadata.get("file")
        if not isinstance(main_ref, str) or not main_ref.strip():
            descriptor["error"] = "project.json does not contain a valid 'file' reference"
            return descriptor
        try:
            main_path = _project_file(child.name, main_ref)
        except Exception as exc:
            descriptor["error"] = str(exc)
            return descriptor
        descriptor["mainFile"] = main_path.relative_to(safe_child).as_posix()
        descriptor["mainFileKind"] = _classify_file(main_path)
        from .format_support import identify_format
        descriptor["wallpaperFormat"] = identify_format(metadata, main_path)["format"]
        descriptor["selectable"] = True
        return descriptor
    except Exception as exc:
        descriptor["error"] = str(exc)
        return descriptor


def _discover_projects() -> list[dict[str, Any]]:
    root = myprojects_root()
    if not root.is_dir():
        raise FileNotFoundError(f"myprojects root not found: {root}")

    projects: list[dict[str, Any]] = []
    for child in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        if not child.is_dir() or not (child / "project.json").is_file():
            continue
        try:
            projects.append(_describe_project(child))
        except Exception as exc:
            projects.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "title": None,
                    "type": None,
                    "mainFile": None,
                    "version": None,
                    "validMetadata": False,
                    "selectable": False,
                    "error": str(exc),
                }
            )
    return projects


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot_project(project: str) -> tuple[dict[str, dict[str, Any]], list[str]]:
    project_dir = _project_dir(project)
    snapshot: dict[str, dict[str, Any]] = {}
    unsafe_paths: list[str] = []
    for item in _safe_inventory(project_dir):
        relative = item["path"]
        if item.get("kind") == "unsafe_link":
            unsafe_paths.append(relative)
            continue
        path = _project_file(project, relative)
        snapshot[relative] = {
            "sha256": _hash_file(path),
            "size": path.stat().st_size,
            "kind": item.get("kind"),
        }
    return snapshot, unsafe_paths


def _require_active_project() -> str:
    with _ACTIVE_LOCK:
        project = _ACTIVE_PROJECT
        selected_root = _ACTIVE_ROOT
    if project is None or selected_root is None:
        if not _restore_persisted_active_project():
            raise RuntimeError("no active project selected")
        with _ACTIVE_LOCK:
            project = _ACTIVE_PROJECT
            selected_root = _ACTIVE_ROOT
        if project is None or selected_root is None:
            raise RuntimeError("no active project selected")

    current_root = myprojects_root()
    if current_root != selected_root:
        # The persisted state contains only a safe relative project identifier,
        # so re-resolve it against the newly configured root instead of carrying
        # any absolute path across roots.
        _clear_active_project()
        if not _restore_persisted_active_project():
            raise RuntimeError("active project was cleared because the configured myprojects root changed")
        with _ACTIVE_LOCK:
            project = _ACTIVE_PROJECT
            selected_root = _ACTIVE_ROOT
        if project is None or selected_root != current_root:
            raise RuntimeError("active project was cleared because the configured myprojects root changed")
    try:
        _project_dir(project)
    except Exception as exc:
        _clear_active_project(persisted=True)
        _warn_throttled(
            f"active_missing:{project}",
            "module=core function=_require_active_project object=%s state=cleared "
            "failed_condition=active_project_unavailable final_decision=fail_closed "
            "fail_reason=%s check_next=select_project" % (project, exc),
        )
        raise RuntimeError(f"active project is no longer available: {project}") from exc
    return project


def list_projects() -> dict[str, Any]:
    root = myprojects_root()
    projects = _discover_projects()
    return {
        "root": str(root),
        "projects": projects,
        "projectCount": len(projects),
        "selectableCount": sum(bool(item.get("selectable")) for item in projects),
    }


def restore_active_project_state() -> dict[str, Any]:
    """Restore persisted active-project selection for MCP process startup."""
    with _ACTIVE_LOCK:
        already_selected = _ACTIVE_PROJECT is not None and _ACTIVE_ROOT is not None
    if not already_selected:
        _restore_persisted_active_project()
    return get_active_project()


def find_project(query: str) -> dict[str, Any]:
    query = _validate_project_query(query)
    projects = _discover_projects()
    folded = query.casefold()

    exact_name = [item for item in projects if item["name"].casefold() == folded]
    if exact_name:
        matches = exact_name
        match_type = "directory_name"
    else:
        exact_title = [
            item
            for item in projects
            if isinstance(item.get("title"), str) and item["title"].casefold() == folded
        ]
        if exact_title:
            matches = exact_title
            match_type = "title"
        else:
            matches = [
                item
                for item in projects
                if folded in item["name"].casefold()
                or (isinstance(item.get("title"), str) and folded in item["title"].casefold())
            ]
            match_type = "partial"

    return {
        "query": query,
        "matchType": match_type,
        "matchCount": len(matches),
        "unique": len(matches) == 1,
        "ambiguous": len(matches) > 1,
        "matches": matches,
    }


def select_project(query: str) -> dict[str, Any]:
    global _ACTIVE_PROJECT, _ACTIVE_ROOT, _ACTIVE_BASELINE, _ACTIVE_SELECTED_AT
    found = find_project(query)
    if found["matchCount"] == 0:
        raise FileNotFoundError(f"no Wallpaper Engine project matches: {query}")
    if found["matchCount"] != 1:
        names = ", ".join(item["name"] for item in found["matches"])
        raise ValueError(f"project query is ambiguous; matches: {names}")

    descriptor = found["matches"][0]
    if not descriptor.get("selectable"):
        raise ValueError(
            f"project is not selectable: {descriptor['name']}: {descriptor.get('error', 'invalid metadata')}"
        )

    project = descriptor["name"]
    project_dir = _project_dir(project)
    refreshed = _describe_project(project_dir)
    if not refreshed.get("selectable"):
        raise RuntimeError("project changed during selection and is no longer selectable")
    baseline, unsafe_paths = _snapshot_project(project)
    if unsafe_paths:
        raise PermissionError(
            "project contains paths that resolve outside the project: " + ", ".join(unsafe_paths)
        )

    selected_at = time.time()
    with _ACTIVE_LOCK:
        _ACTIVE_PROJECT = project
        _ACTIVE_ROOT = myprojects_root()
        _ACTIVE_BASELINE = baseline
        _ACTIVE_SELECTED_AT = selected_at
    try:
        _persist_active_project(project)
    except Exception:
        _clear_active_project()
        raise

    LOGGER.info(
        "module=core function=select_project object=%s state=selected "
        "final_decision=active_project_set files=%d check_next=inspect_active_project",
        project,
        len(baseline),
    )
    return {
        "selected": True,
        "activeProject": refreshed,
        "baseline": {
            "algorithm": "sha256",
            "fileCount": len(baseline),
            "selectedAt": selected_at,
        },
    }


def get_active_project() -> dict[str, Any]:
    try:
        project = _require_active_project()
    except RuntimeError as exc:
        return {"selected": False, "reason": str(exc)}

    descriptor = _describe_project(_project_dir(project))
    with _ACTIVE_LOCK:
        baseline_count = len(_ACTIVE_BASELINE or {})
        selected_at = _ACTIVE_SELECTED_AT
    return {
        "selected": True,
        "activeProject": descriptor,
        "baseline": {
            "algorithm": "sha256",
            "fileCount": baseline_count,
            "selectedAt": selected_at,
        },
    }


def inspect_active_project() -> dict[str, Any]:
    project = _require_active_project()
    result = inspect_project(project)
    metadata = result["metadata"]
    if metadata.get("type") == "scene":
        try:
            scene = inspect_scene(project)
            scene_support: dict[str, Any] = {"status": "supported", "scene": scene}
            if scene["objectCount"] and "unknown" in scene["objectKinds"]:
                scene_support["objectSchemaStatus"] = "unsupported"
                scene_support["note"] = (
                    "serialized object types are not inferred without a verified schema"
                )
        except Exception as exc:
            scene_support = {"status": "unsupported", "reason": str(exc)}
    else:
        scene_support = {
            "status": "unsupported",
            "reason": "project type is not the verified scene type; no structure was guessed",
        }
    result["sceneInspection"] = scene_support
    return result


def read_active_project_file(relative_path: str) -> dict[str, Any]:
    return read_project_file(_require_active_project(), relative_path)


def backup_active_project() -> dict[str, Any]:
    return backup_project(_require_active_project())


def validate_active_project() -> dict[str, Any]:
    return validate_project(_require_active_project())


def diff_active_project() -> dict[str, Any]:
    project = _require_active_project()
    with _ACTIVE_LOCK:
        baseline = dict(_ACTIVE_BASELINE or {})
        selected_at = _ACTIVE_SELECTED_AT
    current, unsafe_paths = _snapshot_project(project)

    baseline_paths = set(baseline)
    current_paths = set(current)
    added = sorted(current_paths - baseline_paths)
    removed = sorted(baseline_paths - current_paths)
    modified = sorted(
        path
        for path in baseline_paths & current_paths
        if baseline[path]["sha256"] != current[path]["sha256"]
    )
    unchanged = len(baseline_paths & current_paths) - len(modified)
    differences = [
        {
            "path": path,
            "change": "added",
            "sha256": current[path]["sha256"],
            "size": current[path]["size"],
        }
        for path in added
    ]
    differences.extend(
        {
            "path": path,
            "change": "removed",
            "sha256": baseline[path]["sha256"],
            "size": baseline[path]["size"],
        }
        for path in removed
    )
    differences.extend(
        {
            "path": path,
            "change": "modified",
            "beforeSha256": baseline[path]["sha256"],
            "afterSha256": current[path]["sha256"],
            "beforeSize": baseline[path]["size"],
            "afterSize": current[path]["size"],
        }
        for path in modified
    )
    return {
        "project": project,
        "baselineSelectedAt": selected_at,
        "algorithm": "sha256",
        "complete": not unsafe_paths,
        "unsafePaths": unsafe_paths,
        "differenceCount": len(differences),
        "addedCount": len(added),
        "removedCount": len(removed),
        "modifiedCount": len(modified),
        "unchangedCount": unchanged,
        "differences": differences,
    }


def search_active_project(query: str, max_results: int = 50) -> dict[str, Any]:
    project = _require_active_project()
    if not isinstance(query, str) or not query:
        raise ValueError("query must be non-empty text")
    if len(query) > 1000:
        raise ValueError("query is too long")
    if not isinstance(max_results, int) or isinstance(max_results, bool):
        raise ValueError("max_results must be an integer")
    if max_results < 1 or max_results > MAX_SEARCH_RESULTS:
        raise ValueError(f"max_results must be between 1 and {MAX_SEARCH_RESULTS}")

    project_dir = _project_dir(project)
    needle = query.casefold()
    results: list[dict[str, Any]] = []
    searched_files = 0
    skipped_files: list[dict[str, str]] = []
    truncated = False

    for item in _safe_inventory(project_dir):
        if item.get("kind") != "text":
            continue
        relative = item["path"]
        try:
            content = read_project_file(project, relative)["content"]
        except Exception as exc:
            skipped_files.append({"path": relative, "reason": str(exc)})
            continue
        searched_files += 1
        for line_number, line in enumerate(content.splitlines(), start=1):
            column = line.casefold().find(needle)
            if column < 0:
                continue
            results.append(
                {
                    "path": relative,
                    "line": line_number,
                    "column": column + 1,
                    "preview": line[:300],
                }
            )
            if len(results) >= max_results:
                truncated = True
                break
        if truncated:
            break

    return {
        "project": project,
        "query": query,
        "searchedFiles": searched_files,
        "resultCount": len(results),
        "truncated": truncated,
        "results": results,
        "skippedFiles": skipped_files,
    }


def _backup_identifier(path: Path) -> str:
    return path.name


def _resolve_project_backup(project: str, backup_id: str) -> Path:
    if not isinstance(backup_id, str) or not backup_id.strip():
        raise ValueError("backup_id must be non-empty")
    backup_id = backup_id.strip()
    if (
        Path(backup_id).name != backup_id
        or backup_id in {".", ".."}
        or "/" in backup_id
        or "\\" in backup_id
    ):
        raise PermissionError("backup_id must be one backup directory name")

    root = _require_within(backup_root(), myprojects_root(), "backup_root")
    project_root = _require_within(root / project, root, "project_backup_root")
    backup = _require_within(project_root / backup_id, project_root, "project_backup")
    if backup.parent != project_root or not backup.is_dir():
        raise FileNotFoundError(f"backup not found: {backup_id}")
    if any(path.is_symlink() for path in backup.rglob("*")):
        raise PermissionError("backup contains symlinks and cannot be restored")
    return backup


def list_active_project_backups(limit: int = 20) -> dict[str, Any]:
    project = _require_active_project()
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 100:
        raise ValueError("limit must be an integer between 1 and 100")
    root = _require_within(backup_root(), myprojects_root(), "backup_root")
    project_root = _require_within(root / project, root, "project_backup_root")
    if not project_root.is_dir():
        return {"project": project, "backupCount": 0, "backups": []}
    backups: list[dict[str, Any]] = []
    for path in sorted(project_root.iterdir(), key=lambda item: item.name, reverse=True):
        if len(backups) >= limit:
            break
        try:
            safe = _require_within(path, project_root, "project_backup")
        except PermissionError:
            continue
        if safe.parent != project_root or not safe.is_dir() or safe.is_symlink():
            continue
        backups.append(
            {
                "id": safe.name,
                "fileCount": sum(1 for item in safe.rglob("*") if item.is_file()),
                "modifiedAt": safe.stat().st_mtime,
            }
        )
    return {"project": project, "backupCount": len(backups), "backups": backups}


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=".wallpaper-engine-mcp-",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            temporary_path = Path(handle.name)
        os.replace(temporary_path, target)
        temporary_path = None
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def _restore_supported_text_from_backup(
    project: str,
    backup: Path,
    *,
    remove_extra_text: bool,
) -> dict[str, Any]:
    project_dir = _project_dir(project)
    restored: list[str] = []
    removed: list[str] = []
    protected: list[str] = []
    backup_text: dict[str, Path] = {}

    for source in sorted(backup.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(backup).as_posix()
        kind = _classify_file(source)
        if kind != "text":
            protected.append(relative)
            continue
        target = _project_text_target(project, relative, must_exist=False)
        payload = source.read_bytes()
        _validate_text_bytes(target, payload)
        backup_text[relative] = source
        # Re-resolve after creating any missing parent to keep junction/symlink
        # replacement races fail-closed before the atomic replace.
        target.parent.mkdir(parents=True, exist_ok=True)
        target = _project_text_target(project, relative, must_exist=False)
        _atomic_write_bytes(target, payload)
        restored.append(relative)

    if "project.json" not in backup_text:
        raise ValueError("backup is missing writable project.json")

    if remove_extra_text:
        for item in _safe_inventory(project_dir):
            if item.get("kind") != "text":
                continue
            relative = item["path"]
            if relative in backup_text:
                continue
            target = _project_text_target(project, relative, must_exist=True)
            target.unlink()
            removed.append(relative)

    return {
        "restoredTextFiles": sorted(restored),
        "removedExtraTextFiles": sorted(removed),
        "protectedFilesUntouched": sorted(protected),
    }


def write_active_project_files(edits: list[dict[str, Any]]) -> dict[str, Any]:
    """Atomically write explicit allowlisted text content to the active project.

    This function does not infer or transform Wallpaper Engine serialization.
    JSON edits must be syntactically valid, and a structurally invalid project is
    rolled back to the automatically-created pre-edit backup.
    """
    project = _require_active_project()
    if not isinstance(edits, list) or not edits:
        raise ValueError("edits must be a non-empty list")
    if len(edits) > MAX_EDIT_FILES:
        raise ValueError(f"at most {MAX_EDIT_FILES} files may be edited at once")

    prepared: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, edit in enumerate(edits):
        if not isinstance(edit, dict):
            raise ValueError(f"edit {index} must be an object")
        unknown = set(edit) - {"path", "content", "expected_sha256"}
        if unknown:
            raise ValueError(f"edit {index} has unsupported fields: {', '.join(sorted(unknown))}")
        relative = edit.get("path")
        content = edit.get("content")
        if not isinstance(relative, str) or not relative.strip():
            raise ValueError(f"edit {index} path must be non-empty")
        relative = relative.strip().replace("\\", "/")
        if relative.casefold() in seen:
            raise ValueError(f"duplicate edit path: {relative}")
        seen.add(relative.casefold())

        target = _project_text_target(project, relative, must_exist=False)
        payload = _validate_text_content(target, content)
        exists = target.is_file()
        expected = edit.get("expected_sha256")
        if expected is not None:
            if not isinstance(expected, str) or len(expected) != 64 or any(
                ch not in "0123456789abcdefABCDEF" for ch in expected
            ):
                raise ValueError(f"edit {index} expected_sha256 must be a 64-character hex digest")
            if not exists:
                raise RuntimeError(f"edit race detected: {relative} no longer exists")
            current_hash = _hash_file(target)
            if current_hash.casefold() != expected.casefold():
                raise RuntimeError(f"edit race detected: {relative} changed before write")
        elif exists:
            expected = _hash_file(target)

        current = target.read_bytes() if exists else None
        prepared.append(
            {
                "relative": relative,
                "target": target,
                "payload": payload,
                "changed": current != payload,
                "existed_at_plan": exists,
                "expected_sha256": expected,
            }
        )

    changed = [item for item in prepared if item["changed"]]
    if not changed:
        return {
            "project": project,
            "edited": False,
            "reason": "no_changes",
            "changedPaths": [],
            "validation": validate_active_project(),
            "diff": diff_active_project(),
        }

    def revalidate_preconditions() -> None:
        failures: list[str] = []
        for item in prepared:
            target: Path = _project_text_target(
                project, item["relative"], must_exist=False
            )
            exists_now = target.is_file()
            if item["existed_at_plan"]:
                if not exists_now:
                    failures.append(f"{item['relative']} no longer exists")
                    continue
                current_hash = _hash_file(target)
                if current_hash.casefold() != str(item["expected_sha256"]).casefold():
                    failures.append(f"{item['relative']} changed before write")
            elif exists_now:
                failures.append(f"{item['relative']} appeared before write")
        if failures:
            raise RuntimeError("edit race detected: " + "; ".join(failures))

    # Validate every file precondition together before taking the backup. The
    # second pass below runs after backup creation and immediately before the
    # first project write, so no file is written after a known stale plan.
    revalidate_preconditions()
    backup = backup_active_project()
    backup_path = Path(backup["backup"])
    revalidate_preconditions()
    try:
        for item in changed:
            target: Path = item["target"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target = _project_text_target(project, item["relative"], must_exist=False)
            _atomic_write_bytes(target, item["payload"])
    except Exception as exc:
        rollback = _restore_supported_text_from_backup(
            project, backup_path, remove_extra_text=True
        )
        rollback_validation = validate_active_project()
        _warn_throttled(
            f"edit_rollback:{project}",
            "module=core function=write_active_project_files object=%s state=rolled_back "
            "failed_condition=atomic_write_failed final_decision=restore_backup "
            "fail_reason=%s check_next=inspect_project" % (project, exc),
        )
        return {
            "project": project,
            "edited": False,
            "rolledBack": True,
            "reason": "atomic_write_failed",
            "error": str(exc),
            "backupId": _backup_identifier(backup_path),
            "attemptedPaths": [item["relative"] for item in changed],
            "rollback": rollback,
            "rollbackValidation": rollback_validation,
            "validation": rollback_validation,
            "diff": diff_active_project(),
        }

    try:
        mismatches: list[str] = []
        for item in changed:
            target = _project_text_target(project, item["relative"], must_exist=True)
            if target.read_bytes() != item["payload"]:
                mismatches.append(item["relative"])
        if mismatches:
            raise RuntimeError(
                "post-write byte verification failed: " + ", ".join(mismatches)
            )
    except Exception as exc:
        rollback = _restore_supported_text_from_backup(
            project, backup_path, remove_extra_text=True
        )
        rollback_validation = validate_active_project()
        _warn_throttled(
            f"edit_readback_rollback:{project}",
            "module=core function=write_active_project_files object=%s state=rolled_back "
            "failed_condition=post_write_readback_failed final_decision=restore_backup "
            "fail_reason=%s check_next=inspect_storage_and_retry" % (project, exc),
        )
        return {
            "project": project,
            "edited": False,
            "rolledBack": True,
            "reason": "post_write_readback_failed",
            "error": str(exc),
            "backupId": _backup_identifier(backup_path),
            "attemptedPaths": [item["relative"] for item in changed],
            "rollback": rollback,
            "rollbackValidation": rollback_validation,
            "validation": rollback_validation,
            "diff": diff_active_project(),
        }

    validation = validate_active_project()
    if not validation.get("valid"):
        rollback = _restore_supported_text_from_backup(
            project, backup_path, remove_extra_text=True
        )
        rollback_validation = validate_active_project()
        _warn_throttled(
            f"edit_validation_rollback:{project}",
            "module=core function=write_active_project_files object=%s state=rolled_back "
            "failed_condition=post_edit_validation_failed final_decision=restore_backup "
            "fail_reason=%s check_next=review_edit_content"
            % (project, "; ".join(validation.get("errors", []))),
        )
        return {
            "project": project,
            "edited": False,
            "rolledBack": True,
            "reason": "post_edit_validation_failed",
            "backupId": _backup_identifier(backup_path),
            "attemptedPaths": [item["relative"] for item in changed],
            "validation": validation,
            "rollback": rollback,
            "rollbackValidation": rollback_validation,
            "diff": diff_active_project(),
        }

    LOGGER.info(
        "module=core function=write_active_project_files object=%s state=edited "
        "final_decision=commit_text_edits files=%d check_next=validate_and_diff",
        project,
        len(changed),
    )
    return {
        "project": project,
        "edited": True,
        "rolledBack": False,
        "backupId": _backup_identifier(backup_path),
        "changedPaths": [item["relative"] for item in changed],
        "validation": validation,
        "diff": diff_active_project(),
        "raceProtection": "sha256_all_files_revalidated_before_first_write",
        "staged": True,
    }


def restore_active_project_backup(backup_id: str) -> dict[str, Any]:
    """Restore allowlisted text files from one MCP backup.

    Opaque binaries, compiled shaders, executables, packages, and unknown file
    types are never overwritten or deleted by restore.
    """
    project = _require_active_project()
    source_backup = _resolve_project_backup(project, backup_id)
    safety_backup = backup_active_project()
    safety_path = Path(safety_backup["backup"])
    try:
        restored = _restore_supported_text_from_backup(
            project, source_backup, remove_extra_text=True
        )
        validation = validate_active_project()
        if not validation.get("valid"):
            rollback = _restore_supported_text_from_backup(
                project, safety_path, remove_extra_text=True
            )
            rollback_validation = validate_active_project()
            return {
                "project": project,
                "restored": False,
                "rolledBack": True,
                "reason": "restored_backup_failed_validation",
                "backupId": backup_id,
                "safetyBackupId": _backup_identifier(safety_path),
                "validation": validation,
                "rollback": rollback,
                "rollbackValidation": rollback_validation,
                "diff": diff_active_project(),
            }
    except Exception as exc:
        try:
            _restore_supported_text_from_backup(project, safety_path, remove_extra_text=True)
        except Exception as rollback_exc:
            raise RuntimeError(
                f"restore failed ({exc}) and safety rollback also failed ({rollback_exc})"
            ) from rollback_exc
        raise RuntimeError(f"restore failed and was rolled back: {exc}") from exc

    LOGGER.info(
        "module=core function=restore_active_project_backup object=%s state=restored "
        "final_decision=restore_supported_text backup=%s check_next=validate_and_diff",
        project,
        backup_id,
    )
    return {
        "project": project,
        "restored": True,
        "rolledBack": False,
        "backupId": backup_id,
        "safetyBackupId": _backup_identifier(safety_path),
        **restored,
        "validation": validation,
        "diff": diff_active_project(),
    }


def inspect_project(project: str) -> dict[str, Any]:
    project_dir, metadata = _load_project_metadata(project)
    inventory = _safe_inventory(project_dir)
    from .format_support import inspect_format
    return {
        "project": project,
        "path": str(project_dir),
        "metadata": metadata,
        "formatInspection": inspect_format(project),
        "files": inventory,
        "fileCount": len(inventory),
        "textFileCount": sum(item.get("kind") == "text" for item in inventory),
        "binaryReadOnlyCount": sum(
            item.get("kind") == "binary_read_only" for item in inventory
        ),
    }


def read_project_file(project: str, relative_path: str) -> dict[str, Any]:
    path = _project_file(project, relative_path)
    kind = _classify_file(path)
    if kind != "text":
        _warn_throttled(
            f"binary:{project}:{relative_path}",
            "module=core function=read_project_file object=%s/%s state=rejected "
            "failed_condition=non_text_file final_decision=deny fail_reason=%s "
            "check_next=read_verified_text_file" % (project, relative_path, kind),
        )
        raise PermissionError("binary or unverified file types cannot be read through MCP")
    if path.stat().st_size > MAX_TEXT_READ_BYTES:
        raise ValueError(f"text file exceeds {MAX_TEXT_READ_BYTES} bytes")
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("file is not valid UTF-8 text") from exc

    return {
        "project": project,
        "path": path.relative_to(_project_dir(project)).as_posix(),
        "size": path.stat().st_size,
        "content": content,
    }


def inspect_scene(project: str) -> dict[str, Any]:
    project_dir, scene_path, scene, objects = _load_scene(project)

    summaries: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for index, raw in enumerate(objects):
        if not isinstance(raw, dict):
            kind = "invalid"
            summary = {"index": index, "kind": kind, "keys": []}
        else:
            kind = _object_kind(raw)
            summary = {"index": index, "kind": kind, "keys": sorted(raw.keys())}
        counts[kind] = counts.get(kind, 0) + 1
        summaries.append(summary)

    return {
        "project": project,
        "sceneFile": scene_path.relative_to(project_dir).as_posix(),
        "version": scene.get("version"),
        "topLevelKeys": sorted(scene.keys()),
        "camera": scene.get("camera"),
        "general": scene.get("general"),
        "objectCount": len(objects),
        "objectKinds": counts,
        "objects": summaries,
    }


def list_objects(project: str) -> dict[str, Any]:
    project_dir, scene_path, _, objects = _load_scene(project)
    items: list[dict[str, Any]] = []
    for index, raw in enumerate(objects):
        if isinstance(raw, dict):
            items.append(
                {
                    "index": index,
                    "kind": "unknown",
                    "keys": sorted(raw.keys()),
                    "validObject": True,
                }
            )
        else:
            items.append(
                {
                    "index": index,
                    "kind": "invalid",
                    "keys": [],
                    "validObject": False,
                }
            )
    return {
        "project": project,
        "sceneFile": scene_path.relative_to(project_dir).as_posix(),
        "count": len(items),
        "objects": items,
        "classification": "unconfirmed",
    }


def inspect_object(project: str, index: int) -> dict[str, Any]:
    project_dir, scene_path, _, objects = _load_scene(project)
    if not isinstance(index, int) or isinstance(index, bool):
        raise ValueError("index must be an integer")
    if index < 0 or index >= len(objects):
        raise IndexError("object index out of range")
    raw = objects[index]
    return {
        "project": project,
        "sceneFile": scene_path.relative_to(project_dir).as_posix(),
        "index": index,
        "validObject": isinstance(raw, dict),
        "kind": "unknown" if isinstance(raw, dict) else "invalid",
        "serialized": raw,
        "classification": "unconfirmed",
    }


def list_cameras(project: str) -> dict[str, Any]:
    project_dir, scene_path, scene, _ = _load_scene(project)
    camera = scene.get("camera")
    cameras: list[dict[str, Any]] = []
    if isinstance(camera, dict):
        cameras.append(
            {
                "source": "scene.camera",
                "keys": sorted(camera.keys()),
                "serialized": camera,
            }
        )
    return {
        "project": project,
        "sceneFile": scene_path.relative_to(project_dir).as_posix(),
        "count": len(cameras),
        "cameras": cameras,
    }


def inspect_camera(project: str) -> dict[str, Any]:
    project_dir, scene_path, scene, _ = _load_scene(project)
    camera = scene.get("camera")
    if not isinstance(camera, dict):
        raise ValueError("scene.camera is not present as a serialized object")
    return {
        "project": project,
        "sceneFile": scene_path.relative_to(project_dir).as_posix(),
        "source": "scene.camera",
        "serialized": camera,
        "objectCameraConfirmed": False,
    }


def get_scenescript_reference() -> dict[str, Any]:
    path = scenescript_reference_path()
    if not path.is_file():
        raise FileNotFoundError("official lib.sceneScript.d.ts was not found")
    if path.stat().st_size > MAX_TEXT_READ_BYTES:
        raise ValueError(f"SceneScript reference exceeds {MAX_TEXT_READ_BYTES} bytes")
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("SceneScript reference is not valid UTF-8 text") from exc
    return {
        "name": path.name,
        "size": path.stat().st_size,
        "content": content,
        "source": "official_local_wallpaper_engine_definition",
    }


def backup_project(project: str) -> dict[str, Any]:
    source = _project_dir(project)
    root = myprojects_root()
    backups = _require_within(backup_root(), root, "backup_root")
    if backups == source or source in backups.parents:
        raise PermissionError("backup directory cannot be inside the source project")
    symlinks = [path for path in source.rglob("*") if path.is_symlink()]
    if symlinks:
        _warn_throttled(
            f"backup_symlink:{project}",
            "module=core function=backup_project object=%s state=rejected "
            "failed_condition=project_contains_symlink final_decision=deny "
            "fail_reason=symlink_escape_risk check_next=remove_or_verify_symlink"
            % project,
        )
        raise PermissionError("projects containing symlinks cannot be backed up")
    backups.mkdir(parents=True, exist_ok=True)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    project_backups = backups / project
    project_backups.mkdir(parents=True, exist_ok=True)
    destination = project_backups / timestamp
    suffix = 1
    while destination.exists():
        destination = project_backups / f"{timestamp}-{suffix}"
        suffix += 1

    shutil.copytree(source, destination, copy_function=shutil.copy2)
    file_count = sum(1 for path in destination.rglob("*") if path.is_file())
    return {
        "project": project,
        "source": str(source),
        "backupId": destination.name,
        "backup": str(destination),
        "fileCount": file_count,
    }


def validate_project(project: str) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    details: dict[str, Any] = {"project": project}

    try:
        project_dir, metadata = _load_project_metadata(project)
        details["projectPath"] = str(project_dir)
        details["metadata"] = metadata
    except Exception as exc:
        return {"project": project, "valid": False, "errors": [str(exc)], "warnings": []}

    main_ref = metadata.get("file")
    try:
        if not isinstance(main_ref, str) or not main_ref.strip():
            raise ValueError("project.json does not contain a valid 'file' reference")
        main_path = _project_file(project, main_ref)
        details["mainFile"] = main_path.relative_to(project_dir).as_posix()
        details["mainFileKind"] = _classify_file(main_path)
        from .format_support import identify_format, inspect_video_file
        format_info = identify_format(metadata, main_path)
        details["wallpaperFormat"] = format_info["format"]
        details["formatCapability"] = format_info["capability"]
        if format_info["format"] == "Video":
            details["videoInspection"] = inspect_video_file(main_path)
            if details["videoInspection"]["videoInspection"] != "HEADER_PARSED":
                warnings.append("video format/duration/framerate could not be fully verified without editor import")
            details["structureSupport"] = "video_read_only_editor_import_required"
        elif format_info["format"] == "Application":
            details["structureSupport"] = "application_read_only_no_execution"
    except Exception as exc:
        errors.append(str(exc))
        main_path = None

    if metadata.get("type") == "scene" and main_path is not None:
        try:
            if main_path.suffix.lower() != ".json":
                raise ValueError("verified scene projects must reference a JSON scene file")
            scene = _read_json(main_path)
            if not isinstance(scene, dict):
                errors.append("scene file root must be a JSON object")
            else:
                details["sceneFile"] = main_path.relative_to(project_dir).as_posix()
                details["sceneVersion"] = scene.get("version")
                details["sceneStructureSupport"] = "verified_top_level_only"
                if "objects" in scene and not isinstance(scene["objects"], list):
                    errors.append("scene.objects must be an array")
                elif isinstance(scene.get("objects"), list) and scene["objects"]:
                    registry_validation = scene_schema.validate_scene_registry(scene)
                    details["sceneObjectRegistry"] = registry_validation
                    errors.extend(registry_validation["errors"])
                    if registry_validation["unsupportedObjectCount"]:
                        warnings.append(
                            f"{registry_validation['unsupportedObjectCount']} serialized scene object(s) "
                            "remain outside the confirmed V0.4 schema registry"
                        )
                    if registry_validation["supportedObjectCount"]:
                        details["sceneStructureSupport"] = "verified_top_level_plus_confirmed_objects"
                if "general" in scene and not isinstance(scene["general"], dict):
                    errors.append("scene.general must be an object")
                if "camera" in scene and not isinstance(scene["camera"], dict):
                    errors.append("scene.camera must be an object")
        except Exception as exc:
            errors.append(str(exc))
    elif metadata.get("type") == "web" and main_path is not None:
        from .web_wallpaper import validate_web_project

        try:
            web = validate_web_project(project, metadata=metadata)
            details["webValidation"] = web
            details["structureSupport"] = "web_reference_graph_and_properties"
            errors.extend(web["errors"])
            warnings.extend(web["warnings"])
        except Exception as exc:
            errors.append(f"Web validation failed: {exc}")
    elif metadata.get("type") != "scene":
        if details.get("wallpaperFormat") not in {"Video", "Application"}:
            details["structureSupport"] = "unsupported"
            warnings.append(
                "project type is not the verified 'scene' type; only metadata, containment, and file safety were validated"
            )

    inventory = _safe_inventory(project_dir)
    unsafe = [item["path"] for item in inventory if item.get("kind") == "unsafe_link"]
    if unsafe:
        errors.append("project contains paths that resolve outside the project: " + ", ".join(unsafe))

    binaries = [
        item["path"] for item in inventory if item.get("kind") == "binary_read_only"
    ]
    if binaries:
        warnings.append(
            f"{len(binaries)} compiled .dxs file(s) detected; treated as opaque read-only binaries"
        )

    details["fileCount"] = len(inventory)
    return {
        "project": project,
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "details": details,
    }
