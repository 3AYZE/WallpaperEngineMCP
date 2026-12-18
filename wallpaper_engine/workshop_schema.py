"""Safe read-only Workshop scene.pkg corpus mining for serialization evidence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

from . import core


APP_ID = "431960"
WORKSHOP_ROOT_ENV = "WALLPAPER_ENGINE_WORKSHOP_ROOT"
WORKSHOP_CACHE_ENV = "WALLPAPER_ENGINE_MCP_WORKSHOP_CACHE"

MAX_PACKAGE_BYTES = 512 * 1024 * 1024
MAX_FILE_COUNT = 20_000
MAX_NAME_BYTES = 16 * 1024
MAX_ENTRY_BYTES = 256 * 1024 * 1024
MAX_DECLARED_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_SCENE_JSON_BYTES = 32 * 1024 * 1024

DISCRIMINATOR_FIELDS = (
    "light",
    "image",
    "model",
    "particle",
    "solid",
    "sound",
    "text",
)


class PackageError(ValueError):
    """The PKGV archive is malformed, unsafe, or exceeds configured limits."""


def resolve_workshop_root() -> Path:
    configured = os.environ.get(WORKSHOP_ROOT_ENV)
    if configured:
        return Path(configured).expanduser().resolve()

    candidates: list[Path] = []
    for project_root in (core.myprojects_root(), core.DEFAULT_MYPROJECTS_ROOT.resolve()):
        try:
            steamapps = project_root.parents[3]
        except IndexError:
            continue
        candidates.append((steamapps / "workshop" / "content" / APP_ID).resolve())

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0] if candidates else Path("workshop/content") / APP_ID


def workshop_cache_root() -> Path:
    configured = os.environ.get(WORKSHOP_CACHE_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    return (core.SERVER_ROOT / "cache" / "workshop_schema").resolve()


def _read_u32(handle: BinaryIO) -> int:
    data = handle.read(4)
    if len(data) != 4:
        raise PackageError("truncated uint32")
    return struct.unpack("<I", data)[0]


def _safe_archive_name(raw_name: str) -> str:
    if not raw_name or "\x00" in raw_name:
        raise PackageError("unsafe empty/NUL archive path")
    normalized = raw_name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or normalized.startswith("/"):
        raise PackageError(f"absolute archive path rejected: {raw_name!r}")
    if any(part in ("", ".", "..") for part in path.parts):
        raise PackageError(f"archive traversal/dot path rejected: {raw_name!r}")
    if path.parts and re.match(r"^[A-Za-z]:$", path.parts[0]):
        raise PackageError(f"drive-qualified archive path rejected: {raw_name!r}")
    return "/".join(path.parts)


def parse_pkg_index(
    package_path: Path,
    *,
    max_package_bytes: int = MAX_PACKAGE_BYTES,
    max_file_count: int = MAX_FILE_COUNT,
    max_name_bytes: int = MAX_NAME_BYTES,
    max_entry_bytes: int = MAX_ENTRY_BYTES,
    max_declared_total_bytes: int = MAX_DECLARED_TOTAL_BYTES,
) -> dict[str, Any]:
    """Parse only PKGV metadata and validate every entry without extracting it."""
    package_path = package_path.resolve()
    package_size = package_path.stat().st_size
    if package_size > max_package_bytes:
        raise PackageError(
            f"package exceeds size limit: {package_size} > {max_package_bytes}"
        )

    with package_path.open("rb") as handle:
        version_length = _read_u32(handle)
        if version_length < 8 or version_length > 32:
            raise PackageError(f"invalid PKGV version length: {version_length}")
        version_raw = handle.read(version_length)
        if len(version_raw) != version_length:
            raise PackageError("truncated PKGV version")
        try:
            package_version = version_raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise PackageError("PKGV version is not ASCII") from exc
        if re.fullmatch(r"PKGV\d{4}", package_version) is None:
            raise PackageError(f"unsupported package signature: {package_version!r}")

        file_count = _read_u32(handle)
        if file_count > max_file_count:
            raise PackageError(
                f"package file count exceeds limit: {file_count} > {max_file_count}"
            )

        entries: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        declared_total = 0
        for index in range(file_count):
            name_length = _read_u32(handle)
            if name_length == 0 or name_length > max_name_bytes:
                raise PackageError(
                    f"invalid archive path length at entry {index}: {name_length}"
                )
            name_raw = handle.read(name_length)
            if len(name_raw) != name_length:
                raise PackageError(f"truncated archive path at entry {index}")
            try:
                name = name_raw.decode("utf-8")
            except UnicodeDecodeError:
                name = name_raw.decode("utf-8", errors="replace")
            safe_name = _safe_archive_name(name)
            duplicate_key = safe_name.casefold()
            if duplicate_key in seen_names:
                raise PackageError(f"duplicate archive entry rejected: {safe_name}")
            seen_names.add(duplicate_key)

            offset = _read_u32(handle)
            size = _read_u32(handle)
            if size > max_entry_bytes:
                raise PackageError(
                    f"entry exceeds size limit: {safe_name}: {size} > {max_entry_bytes}"
                )
            declared_total += size
            if declared_total > max_declared_total_bytes:
                raise PackageError(
                    "package declared content exceeds total extraction/read limit"
                )
            entries.append(
                {
                    "index": index,
                    "name": safe_name,
                    "offset": offset,
                    "size": size,
                }
            )

        data_offset = handle.tell()
        data_size = package_size - data_offset
        for entry in entries:
            offset = int(entry["offset"])
            size = int(entry["size"])
            if offset > data_size or size > data_size - offset:
                raise PackageError(
                    f"entry points outside package data: {entry['name']}"
                )

    return {
        "path": str(package_path),
        "packageVersion": package_version,
        "packageSize": package_size,
        "fileCount": file_count,
        "dataOffset": data_offset,
        "declaredTotalBytes": declared_total,
        "entries": entries,
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _read_scene_json_from_pkg(
    package_path: Path,
    index: dict[str, Any],
    *,
    workshop_id: str,
) -> dict[str, Any]:
    matches = [entry for entry in index["entries"] if entry["name"] == "scene.json"]
    if len(matches) != 1:
        raise PackageError(f"expected exactly one scene.json entry, found {len(matches)}")
    entry = matches[0]
    size = int(entry["size"])
    if size > MAX_SCENE_JSON_BYTES:
        raise PackageError(
            f"scene.json exceeds JSON read limit: {size} > {MAX_SCENE_JSON_BYTES}"
        )

    package_hash = _sha256_file(package_path)
    with package_path.open("rb") as handle:
        handle.seek(int(index["dataOffset"]) + int(entry["offset"]))
        raw = handle.read(size)
    if len(raw) != size:
        raise PackageError("truncated scene.json payload")

    try:
        text = raw.decode("utf-8-sig")
        scene = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageError(f"invalid scene.json: {exc}") from exc
    if not isinstance(scene, dict):
        raise PackageError("scene.json root must be an object")

    cache_dir = workshop_cache_root() / workshop_id / package_hash
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_scene = (cache_dir / "scene.json").resolve()
    if cache_scene.parent != cache_dir.resolve():
        raise PackageError("cache path escaped MCP-owned storage")
    if not cache_scene.exists() or cache_scene.read_bytes() != raw:
        cache_scene.write_bytes(raw)

    return {
        "scene": scene,
        "sceneHash": hashlib.sha256(raw).hexdigest(),
        "packageHash": package_hash,
        "cacheScenePath": str(cache_scene),
        "sceneSize": size,
    }


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {"object": [[key, _shape(value[key])] for key in sorted(value)]}
    if isinstance(value, list):
        return {"array": [_shape(item) for item in value]}
    return _json_type(value)


def _flatten_types(value: Any, path: str = "$") -> dict[str, str]:
    out = {path: _json_type(value)}
    if isinstance(value, dict):
        for key in sorted(value):
            out.update(_flatten_types(value[key], f"{path}.{key}"))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            out.update(_flatten_types(child, f"{path}[{index}]"))
    return out


def _vector_representation(value: Any) -> str:
    if not isinstance(value, str):
        return _json_type(value)
    tokens = value.split()
    try:
        [float(token) for token in tokens]
    except (TypeError, ValueError):
        return "string"
    return f"space_separated_vec{len(tokens)}_string" if tokens else "string"


def _discriminators(obj: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"field": field, "value": obj[field]}
        for field in DISCRIMINATOR_FIELDS
        if isinstance(obj.get(field), str) and obj[field]
    ]


def _reference_looking(value: Any, path: str = "$", key: str | None = None) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        for child_key in sorted(value):
            found.extend(_reference_looking(value[child_key], f"{path}.{child_key}", child_key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(_reference_looking(child, f"{path}[{index}]", key))
    elif key == "id" and isinstance(value, int) and not isinstance(value, bool):
        found.append({"path": path, "kind": "integer_id_field", "value": value})
    elif isinstance(value, str) and ("/" in value or "\\" in value):
        found.append({"path": path, "kind": "path_like_string", "value": value})
    return found


def _object_record(
    *,
    workshop_id: str,
    package_hash: str,
    scene_hash: str,
    scene_version: Any,
    object_index: int,
    obj: Any,
) -> dict[str, Any]:
    shape = _shape(obj)
    signature = hashlib.sha256(
        json.dumps(shape, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if not isinstance(obj, dict):
        return {
            "workshopId": workshop_id,
            "packageHash": package_hash,
            "sceneHash": scene_hash,
            "sceneVersion": scene_version,
            "objectIndex": object_index,
            "signature": signature,
            "validObject": False,
            "valueType": _json_type(obj),
        }
    return {
        "workshopId": workshop_id,
        "packageHash": package_hash,
        "sceneHash": scene_hash,
        "sceneVersion": scene_version,
        "objectIndex": object_index,
        "signature": signature,
        "validObject": True,
        "discriminators": _discriminators(obj),
        "completeKeySet": sorted(obj),
        "fieldTypes": {key: _json_type(obj[key]) for key in sorted(obj)},
        "nestedFieldTypes": _flatten_types(obj),
        "transformRepresentation": {
            "position": {"field": "origin", "representation": _vector_representation(obj.get("origin")) if "origin" in obj else "absent"},
            "rotation": {"field": "angles", "representation": _vector_representation(obj.get("angles")) if "angles" in obj else "absent"},
            "scale": {"field": "scale", "representation": _vector_representation(obj.get("scale")) if "scale" in obj else "absent"},
        },
        "idRepresentation": _json_type(obj.get("id")) if "id" in obj else "absent",
        "referenceLookingFields": _reference_looking(obj),
    }


def _group_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if not record.get("validObject"):
            continue
        discriminator = json.dumps(record.get("discriminators", []), sort_keys=True, separators=(",", ":"))
        group_key = (str(record.get("sceneVersion")), discriminator, str(record["signature"]))
        grouped[group_key].append(record)

    results: list[dict[str, Any]] = []
    for (_, _, signature), examples in sorted(grouped.items()):
        workshop_ids = sorted({str(example["workshopId"]) for example in examples})
        scene_version = examples[0].get("sceneVersion")
        discriminators = examples[0].get("discriminators", [])
        distinct_sources = len(workshop_ids)
        v5 = scene_version == 5
        promotable = v5 and len(examples) >= 2 and distinct_sources >= 2 and len(discriminators) == 1
        results.append(
            {
                "sceneVersion": scene_version,
                "signature": signature,
                "discriminators": discriminators,
                "completeKeySet": examples[0].get("completeKeySet", []),
                "fieldTypes": examples[0].get("fieldTypes", {}),
                "nestedFieldTypes": examples[0].get("nestedFieldTypes", {}),
                "transformRepresentation": examples[0].get("transformRepresentation", {}),
                "matchingExampleCount": len(examples),
                "distinctWorkshopCount": distinct_sources,
                "workshopIds": workshop_ids,
                "packageHashes": sorted({example["packageHash"] for example in examples}),
                "sceneHashes": sorted({example["sceneHash"] for example in examples}),
                "candidatePromotable": promotable,
                "confidence": "multiple_direct_v5_examples" if promotable else "observed_examples_only",
            }
        )
    return results


def scan_workshop_schema_corpus(*, limit: int | None = None) -> dict[str, Any]:
    """Mine installed Workshop scene.pkg files without executing or editing Workshop content."""
    root = resolve_workshop_root().resolve()
    cache = workshop_cache_root().resolve()
    if not root.is_dir():
        return {
            "status": "workshop_root_missing",
            "workshopRoot": str(root),
            "cacheRoot": str(cache),
            "packagesFound": 0,
            "packagesScanned": 0,
            "packagesParsed": 0,
            "failures": [],
        }

    directories = [path for path in root.iterdir() if path.is_dir()]
    directories.sort(key=lambda path: path.name)
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be a positive integer or null")
        directories = directories[:limit]

    packages_found = 0
    scene_wallpapers = 0
    parsed = 0
    failures: list[dict[str, Any]] = []
    package_reports: list[dict[str, Any]] = []
    object_records: list[dict[str, Any]] = []
    version_counts: Counter[str] = Counter()

    for directory in directories:
        workshop_id = directory.name
        project_path = directory / "project.json"
        package_path = directory / "scene.pkg"
        if not package_path.is_file():
            continue
        packages_found += 1

        project: dict[str, Any] | None = None
        if project_path.is_file():
            try:
                parsed_project = json.loads(project_path.read_text(encoding="utf-8-sig"))
                if isinstance(parsed_project, dict):
                    project = parsed_project
            except (OSError, UnicodeError, json.JSONDecodeError):
                project = None
        if project is not None and str(project.get("type", "")).casefold() == "scene":
            scene_wallpapers += 1

        workshop_before = {
            "packageSize": package_path.stat().st_size,
            "packageMtimeNs": package_path.stat().st_mtime_ns,
            "projectSize": project_path.stat().st_size if project_path.is_file() else None,
            "projectMtimeNs": project_path.stat().st_mtime_ns if project_path.is_file() else None,
        }
        try:
            index = parse_pkg_index(package_path)
            scene_result = _read_scene_json_from_pkg(
                package_path,
                index,
                workshop_id=workshop_id,
            )
            scene = scene_result["scene"]
            scene_version = scene.get("version")
            version_key = "missing" if scene_version is None else str(scene_version)
            version_counts[version_key] += 1
            objects = scene.get("objects")
            if not isinstance(objects, list):
                objects = []
            for object_index, obj in enumerate(objects):
                object_records.append(
                    _object_record(
                        workshop_id=workshop_id,
                        package_hash=scene_result["packageHash"],
                        scene_hash=scene_result["sceneHash"],
                        scene_version=scene_version,
                        object_index=object_index,
                        obj=obj,
                    )
                )
            parsed += 1
            package_reports.append(
                {
                    "workshopId": workshop_id,
                    "title": project.get("title") if project else None,
                    "projectType": project.get("type") if project else None,
                    "declaredMainFile": project.get("file") if project else None,
                    "packageVersion": index["packageVersion"],
                    "packageHash": scene_result["packageHash"],
                    "sceneHash": scene_result["sceneHash"],
                    "sceneVersion": scene_version,
                    "objectCount": len(objects),
                    "cacheScenePath": scene_result["cacheScenePath"],
                }
            )
        except (OSError, PackageError) as exc:
            failures.append(
                {
                    "workshopId": workshop_id,
                    "package": str(package_path),
                    "error": type(exc).__name__,
                    "reason": str(exc),
                }
            )

        workshop_after = {
            "packageSize": package_path.stat().st_size,
            "packageMtimeNs": package_path.stat().st_mtime_ns,
            "projectSize": project_path.stat().st_size if project_path.is_file() else None,
            "projectMtimeNs": project_path.stat().st_mtime_ns if project_path.is_file() else None,
        }
        if workshop_before != workshop_after:
            raise RuntimeError(f"Workshop mutation detected while scanning {workshop_id}")

    groups = _group_records(object_records)
    v5_records = [record for record in object_records if record.get("sceneVersion") == 5]
    v5_lpoints = [
        record
        for record in v5_records
        if any(
            discriminator.get("field") == "light" and discriminator.get("value") == "lpoint"
            for discriminator in record.get("discriminators", [])
        )
    ]
    candidates = [group for group in groups if group["candidatePromotable"]]

    schemas_rejected: list[dict[str, Any]] = []
    for group in groups:
        if group["sceneVersion"] != 5:
            continue
        if group["candidatePromotable"]:
            continue
        schemas_rejected.append(
            {
                "signature": group["signature"],
                "discriminators": group["discriminators"],
                "matchingExampleCount": group["matchingExampleCount"],
                "reason": "insufficient independent matching V5 evidence for promotion",
            }
        )

    return {
        "status": "ok",
        "background_mode": True,
        "uiAutomationUsed": False,
        "editorLaunched": False,
        "workshopRoot": str(root),
        "cacheRoot": str(cache),
        "workshopDirectoriesEnumerated": len(directories),
        "sceneWallpapersWithProjectJson": scene_wallpapers,
        "packagesFound": packages_found,
        "packagesScanned": packages_found,
        "packagesParsed": parsed,
        "failedOrCorruptPackages": len(failures),
        "failures": failures,
        "sceneVersionsFound": dict(sorted(version_counts.items())),
        "objectsFound": len(object_records),
        "v5ObjectsFound": len(v5_records),
        "v5PointLightExamples": len(v5_lpoints),
        "objectGroups": groups,
        "candidatePromotableSchemas": candidates,
        "schemasPromoted": [],
        "schemasRejected": schemas_rejected,
        "packageProvenance": package_reports,
        "v5PointLightRecords": v5_lpoints,
        "security": {
            "archiveTraversalRejected": True,
            "absolutePathsRejected": True,
            "duplicateEntriesRejected": True,
            "fileCountLimit": MAX_FILE_COUNT,
            "packageSizeLimit": MAX_PACKAGE_BYTES,
            "entrySizeLimit": MAX_ENTRY_BYTES,
            "declaredTotalBytesLimit": MAX_DECLARED_TOTAL_BYTES,
            "sceneJsonSizeLimit": MAX_SCENE_JSON_BYTES,
            "extractedContent": ["scene.json"],
            "scriptsExecuted": False,
            "dllExeLoaded": False,
            "workshopWrites": False,
        },
        "nextSchemaTarget": (
            "V5 point light (lpoint)"
            if not v5_lpoints
            else "next repeated V5 light/image/model signature"
        ),
    }
