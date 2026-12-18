"""Background-only public scene schema corpus acquisition and analysis."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from . import core, workshop_schema


PUBLIC_CACHE_ENV = "WALLPAPER_ENGINE_MCP_PUBLIC_SCHEMA_CACHE"
MAX_PUBLIC_SOURCE_BYTES = workshop_schema.MAX_PACKAGE_BYTES
MAX_PUBLIC_SCENE_BYTES = workshop_schema.MAX_SCENE_JSON_BYTES
MAX_PUBLIC_SOURCES = 64
NETWORK_TIMEOUT_SECONDS = 20

DEFAULT_DIRECT_SOURCES: tuple[dict[str, str], ...] = (
    {
        "repository": "laobamac/MirageWallpaper",
        "commit": "5e5bdaa5c7357e0f1c6bd9fa4ad6ddbad69a8f37",
        "path": "assets/presets/lightning/previewthunderbolt/scene.json",
        "url": "https://raw.githubusercontent.com/laobamac/MirageWallpaper/5e5bdaa5c7357e0f1c6bd9fa4ad6ddbad69a8f37/assets/presets/lightning/previewthunderbolt/scene.json",
        "evidenceQuality": "direct_serialized_scene",
    },
    {
        "repository": "laobamac/MirageWallpaper",
        "commit": "5e5bdaa5c7357e0f1c6bd9fa4ad6ddbad69a8f37",
        "path": "assets/scenes/modeleditor/scene.json",
        "url": "https://raw.githubusercontent.com/laobamac/MirageWallpaper/5e5bdaa5c7357e0f1c6bd9fa4ad6ddbad69a8f37/assets/scenes/modeleditor/scene.json",
        "evidenceQuality": "direct_serialized_scene",
    },
)

SUPPORTING_SOURCES_SEARCHED: tuple[dict[str, str], ...] = (
    {
        "repository": "waywallen/open-wallpaper-engine",
        "evidenceQuality": "derived_parser_snapshots",
        "useForPromotion": "false",
        "finding": "checked-in Workshop dump snapshots are normalized parser output, not raw scene.json",
    },
    {
        "repository": "code-wolf-byte/open-wallpaper-engine",
        "evidenceQuality": "parser_and_synthetic_tests",
        "useForPromotion": "false",
        "finding": "recognizes lpoint/lspot/ltube/ldirectional but examples are parser tests",
    },
    {
        "repository": "XHR666/wallpaper-engine-web-loader",
        "evidenceQuality": "corpus_documentation_and_selected_raw_excerpts",
        "useForPromotion": "false",
        "finding": "documents real-package light corpus, but searched lpoint evidence was not a complete raw V5 scene",
    },
    {
        "repository": "yakisoba0728/Waple",
        "evidenceQuality": "corpus_summaries_and_synthetic_tests",
        "useForPromotion": "false",
        "finding": "Workshop corpus summaries exist, while searched lpoint JSON examples are synthetic tests",
    },
    {
        "repository": "Paradox07127/macos-wallpaperengine",
        "evidenceQuality": "parser_and_synthetic_tests",
        "useForPromotion": "false",
        "finding": "scene/light behavior tests are useful parser evidence but not direct serialized fixtures",
    },
    {
        "repository": "Unayung/wallpaper-engine-mac",
        "evidenceQuality": "parser_implementation",
        "useForPromotion": "false",
        "finding": "public PKGV and scene parser implementation; no direct V5 lpoint fixture found in search",
    },
    {
        "repository": "uKeps/wallpaper-pkg-extractor",
        "evidenceQuality": "pkg_format_parser",
        "useForPromotion": "false",
        "finding": "corroborates PKGV archive structure; not scene schema evidence",
    },
)


class PublicSchemaError(ValueError):
    """Public corpus source was unsafe, unavailable, or malformed."""


def public_cache_root() -> Path:
    configured = os.environ.get(PUBLIC_CACHE_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    return (core.SERVER_ROOT / "cache" / "public_schema").resolve()


def _is_public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _validate_public_https_url(url: str, *, resolve_host: bool = True) -> urllib.parse.ParseResult:
    if not isinstance(url, str) or not url.strip():
        raise PublicSchemaError("source URL must be a non-empty string")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.casefold() != "https":
        raise PublicSchemaError("public corpus URLs must use HTTPS")
    if not parsed.hostname or parsed.username or parsed.password:
        raise PublicSchemaError("public corpus URL has an invalid authority")
    if parsed.port not in (None, 443):
        raise PublicSchemaError("public corpus URL must use the default HTTPS port")
    host = parsed.hostname.casefold()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise PublicSchemaError("local/private hosts are not allowed")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None and not _is_public_ip(str(literal)):
        raise PublicSchemaError("private/non-routable IP URLs are not allowed")
    if resolve_host:
        try:
            addresses = {
                result[4][0]
                for result in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            }
        except OSError as exc:
            raise PublicSchemaError(f"public source hostname could not be resolved: {host}") from exc
        if not addresses or any(not _is_public_ip(address) for address in addresses):
            raise PublicSchemaError("source hostname resolved to a private/non-routable address")
    return parsed


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects before urllib can follow them to a non-public target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_public_https_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_url(url: str, *, max_bytes: int = MAX_PUBLIC_SOURCE_BYTES) -> tuple[bytes, str]:
    _validate_public_https_url(url)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "WallpaperEngineMCP-public-schema/0.10"},
    )
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    try:
        with opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            final_url = response.geturl()
            _validate_public_https_url(final_url)
            content_length = response.headers.get("Content-Length")
            if content_length:
                try:
                    declared = int(content_length)
                except ValueError:
                    declared = -1
                if declared > max_bytes:
                    raise PublicSchemaError(
                        f"public source exceeds size limit: {declared} > {max_bytes}"
                    )
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(min(1024 * 1024, max_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise PublicSchemaError(
                        f"public source exceeds size limit: > {max_bytes}"
                    )
                chunks.append(chunk)
    except PublicSchemaError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PublicSchemaError(f"public source download failed: {exc}") from exc
    return b"".join(chunks), final_url


def _repository_from_url(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]
    host = (parsed.hostname or "").casefold()
    if host == "raw.githubusercontent.com" and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    if host == "github.com" and len(parts) >= 2:
        return f"{parts[0]}/{parts[1]}"
    return None


def _cache_bytes(raw: bytes, suffix: str, category: str) -> Path:
    digest = hashlib.sha256(raw).hexdigest()
    root = (public_cache_root() / category / digest[:2]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    destination = (root / f"{digest}{suffix}").resolve()
    if destination.parent != root:
        raise PublicSchemaError("public cache path escaped MCP-owned storage")
    if not destination.exists() or destination.read_bytes() != raw:
        destination.write_bytes(raw)
    return destination


def _parse_scene_bytes(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_PUBLIC_SCENE_BYTES:
        raise PublicSchemaError(
            f"scene.json exceeds JSON read limit: {len(raw)} > {MAX_PUBLIC_SCENE_BYTES}"
        )
    try:
        scene = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PublicSchemaError(f"invalid public scene.json: {exc}") from exc
    if not isinstance(scene, dict):
        raise PublicSchemaError("public scene.json root must be an object")
    return scene


def _scene_from_pkg(raw: bytes) -> tuple[dict[str, Any], str, Path]:
    package_path = _cache_bytes(raw, ".pkg", "packages")
    try:
        index = workshop_schema.parse_pkg_index(package_path)
    except (OSError, workshop_schema.PackageError) as exc:
        raise PublicSchemaError(f"unsafe/malformed public PKGV package: {exc}") from exc
    matches = [entry for entry in index["entries"] if entry["name"] == "scene.json"]
    if len(matches) != 1:
        raise PublicSchemaError(
            f"public PKGV package must contain exactly one scene.json, found {len(matches)}"
        )
    entry = matches[0]
    size = int(entry["size"])
    if size > MAX_PUBLIC_SCENE_BYTES:
        raise PublicSchemaError(
            f"scene.json exceeds JSON read limit: {size} > {MAX_PUBLIC_SCENE_BYTES}"
        )
    with package_path.open("rb") as handle:
        handle.seek(int(index["dataOffset"]) + int(entry["offset"]))
        scene_raw = handle.read(size)
    if len(scene_raw) != size:
        raise PublicSchemaError("truncated public scene.json payload")
    scene = _parse_scene_bytes(scene_raw)
    cache_scene = _cache_bytes(scene_raw, ".json", "scenes")
    return scene, hashlib.sha256(scene_raw).hexdigest(), cache_scene


def _normalize_source(source: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(source, str):
        return {
            "url": source,
            "repository": _repository_from_url(source),
            "evidenceQuality": "direct_serialized_scene_or_package",
        }
    if not isinstance(source, dict) or not isinstance(source.get("url"), str):
        raise PublicSchemaError("each public source must be a URL string or object with url")
    normalized = dict(source)
    normalized.setdefault("repository", _repository_from_url(normalized["url"]))
    normalized.setdefault("evidenceQuality", "direct_serialized_scene_or_package")
    return normalized


def _acquire_direct_source(source: dict[str, Any]) -> dict[str, Any]:
    url = str(source["url"])
    raw, final_url = _download_url(url)
    source_hash = hashlib.sha256(raw).hexdigest()
    lowered_path = urllib.parse.urlparse(final_url).path.casefold()
    is_pkg = lowered_path.endswith(".pkg") or raw[4:8] == b"PKGV"
    package_hash: str | None = None
    if is_pkg:
        package_hash = source_hash
        scene, scene_hash, cache_path = _scene_from_pkg(raw)
        source_type = "scene_pkg"
    else:
        scene = _parse_scene_bytes(raw)
        scene_hash = source_hash
        cache_path = _cache_bytes(raw, ".json", "scenes")
        source_type = "scene_json"
    objects = scene.get("objects")
    if not isinstance(objects, list):
        objects = []
    return {
        "url": url,
        "finalUrl": final_url,
        "repository": source.get("repository") or _repository_from_url(final_url),
        "commit": source.get("commit"),
        "path": source.get("path"),
        "evidenceQuality": "direct_serialized_scene",
        "sourceType": source_type,
        "sourceHash": source_hash,
        "packageHash": package_hash,
        "sceneHash": scene_hash,
        "sceneVersion": scene.get("version"),
        "objectCount": len(objects),
        "cachePath": str(cache_path),
        "scene": scene,
    }


def _group_public_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if not record.get("validObject"):
            continue
        discriminator = json.dumps(
            record.get("discriminators", []), sort_keys=True, separators=(",", ":")
        )
        key = (str(record.get("sceneVersion")), discriminator, str(record["signature"]))
        grouped[key].append(record)

    output: list[dict[str, Any]] = []
    for key in sorted(grouped):
        examples = grouped[key]
        distinct_scene_hashes = sorted({str(item["sceneHash"]) for item in examples})
        distinct_repositories = sorted(
            {str(item["repository"]) for item in examples if item.get("repository")}
        )
        distinct_sources = sorted({str(item["url"]) for item in examples})
        direct_v5 = examples[0].get("sceneVersion") == 5
        discriminators = examples[0].get("discriminators", [])
        promotable = (
            direct_v5
            and len(distinct_scene_hashes) >= 2
            and len(distinct_sources) >= 2
            and len(discriminators) == 1
        )
        output.append(
            {
                "sceneVersion": examples[0].get("sceneVersion"),
                "signature": examples[0]["signature"],
                "discriminators": discriminators,
                "completeKeySet": examples[0].get("completeKeySet", []),
                "fieldTypes": examples[0].get("fieldTypes", {}),
                "nestedFieldTypes": examples[0].get("nestedFieldTypes", {}),
                "transformRepresentation": examples[0].get("transformRepresentation", {}),
                "idRepresentation": examples[0].get("idRepresentation"),
                "matchingExampleCount": len(examples),
                "distinctSceneCount": len(distinct_scene_hashes),
                "distinctSourceCount": len(distinct_sources),
                "repositories": distinct_repositories,
                "sourceUrls": distinct_sources,
                "sceneHashes": distinct_scene_hashes,
                "packageHashes": sorted(
                    {str(item["packageHash"]) for item in examples if item.get("packageHash")}
                ),
                "candidatePromotable": promotable,
                "confidence": (
                    "multiple_independent_direct_v5_serializations"
                    if promotable
                    else "direct_examples_below_promotion_threshold"
                ),
            }
        )
    return output


def _point_light_comparison(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lpoints = [
        record
        for record in records
        if record.get("sceneVersion") == 5
        and any(
            discriminator.get("field") == "light"
            and discriminator.get("value") == "lpoint"
            for discriminator in record.get("discriminators", [])
        )
    ]
    by_signature: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in lpoints:
        by_signature[str(record["signature"])].append(record)
    comparisons: list[dict[str, Any]] = []
    for signature, examples in sorted(by_signature.items()):
        objects = [item["object"] for item in examples]
        common_fields = sorted(set.intersection(*(set(obj) for obj in objects))) if objects else []
        stable_values: dict[str, Any] = {}
        differing_values: dict[str, list[Any]] = {}
        for field in common_fields:
            serialized = {
                json.dumps(obj[field], sort_keys=True, separators=(",", ":")) for obj in objects
            }
            if len(serialized) == 1:
                stable_values[field] = objects[0][field]
            else:
                differing_values[field] = [obj[field] for obj in objects]
        comparisons.append(
            {
                "signature": signature,
                "exampleCount": len(examples),
                "distinctSceneCount": len({item["sceneHash"] for item in examples}),
                "exactKeySet": examples[0].get("completeKeySet", []),
                "fieldTypes": examples[0].get("fieldTypes", {}),
                "transformRepresentation": examples[0].get("transformRepresentation", {}),
                "idRepresentation": examples[0].get("idRepresentation"),
                "stableDiscriminator": {"field": "light", "value": "lpoint"},
                "stableValues": stable_values,
                "differingValues": differing_values,
                "referenceLookingFields": [
                    item for example in examples for item in example.get("referenceLookingFields", [])
                ],
                "possibleDefaults": "not_inferred_from_serialized_examples",
            }
        )
    return comparisons


def scan_cached_public_schema_corpus() -> dict[str, Any]:
    """Re-analyze only previously approved cached public scene evidence.

    This path performs no network access. Public packages acquired by V0.10 already
    cache their extracted scene.json, so the scene cache is the authoritative
    refresh input.
    """
    root = public_cache_root().resolve()
    scenes_root = (root / "scenes").resolve()
    if not scenes_root.is_dir():
        return {
            "status": "public_cache_empty",
            "background_mode": True,
            "networkUsed": False,
            "uiAutomationUsed": False,
            "editorLaunched": False,
            "nativeIpcUsed": False,
            "cacheRoot": str(root),
            "uniqueScenes": 0,
            "sceneVersionsFound": {},
            "objectsFound": 0,
            "objectGroups": [],
            "candidatePromotableSchemas": [],
            "provenance": [],
        }

    records: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    version_counts: Counter[str] = Counter()
    seen_hashes: set[str] = set()
    failures: list[dict[str, str]] = []
    for path in sorted(scenes_root.rglob("*.json")):
        try:
            resolved = path.resolve()
            resolved.relative_to(scenes_root)
            if resolved.stat().st_size > MAX_PUBLIC_SCENE_BYTES:
                raise PublicSchemaError("cached scene exceeds JSON read limit")
            raw = resolved.read_bytes()
            scene_hash = hashlib.sha256(raw).hexdigest()
            if scene_hash in seen_hashes:
                continue
            scene = _parse_scene_bytes(raw)
        except (OSError, ValueError, PublicSchemaError) as exc:
            failures.append({"cachePath": str(path), "reason": str(exc)})
            continue
        seen_hashes.add(scene_hash)
        scene_version = scene.get("version")
        version_counts["missing" if scene_version is None else str(scene_version)] += 1
        objects = scene.get("objects")
        if not isinstance(objects, list):
            objects = []
        source_id = scene_hash[:16]
        source_name = resolved.relative_to(root).as_posix()
        for object_index, obj in enumerate(objects):
            record = workshop_schema._object_record(
                workshop_id=source_id,
                package_hash=scene_hash,
                scene_hash=scene_hash,
                scene_version=scene_version,
                object_index=object_index,
                obj=obj,
            )
            record.update(
                {
                    "sourceId": source_id,
                    "url": f"cached-public:{source_name}",
                    "repository": None,
                    "sourceHash": scene_hash,
                    "packageHash": None,
                    "sceneHash": scene_hash,
                    "evidenceQuality": "direct_serialized_scene_cached",
                }
            )
            if isinstance(obj, dict):
                record["object"] = obj
            records.append(record)
        provenance.append(
            {
                "cachePath": str(resolved),
                "sourceType": "cached_scene_json",
                "sourceHash": scene_hash,
                "sceneHash": scene_hash,
                "sceneVersion": scene_version,
                "objectCount": len(objects),
                "evidenceQuality": "direct_serialized_scene_cached",
                "cachedApproved": True,
            }
        )

    groups = _group_public_records(records)
    v5_records = [record for record in records if record.get("sceneVersion") == 5]
    return {
        "status": "ok" if provenance else "public_cache_empty",
        "background_mode": True,
        "networkUsed": False,
        "uiAutomationUsed": False,
        "editorLaunched": False,
        "nativeIpcUsed": False,
        "cacheRoot": str(root),
        "uniqueScenes": len(provenance),
        "sceneVersionsFound": dict(sorted(version_counts.items())),
        "objectsFound": len(records),
        "v5ScenesFound": sum(1 for item in provenance if item["sceneVersion"] == 5),
        "v5ObjectsFound": len(v5_records),
        "objectGroups": groups,
        "candidatePromotableSchemas": [group for group in groups if group["candidatePromotable"]],
        "v5PointLightComparisons": _point_light_comparison(records),
        "provenance": provenance,
        "failures": failures,
        "security": {
            "networkUsed": False,
            "scriptsExecuted": False,
            "dllExeLoaded": False,
            "wallpaperEngineLaunched": False,
            "uiAutomationUsed": False,
        },
    }


def scan_public_schema_corpus(
    sources: list[str] | None = None,
) -> dict[str, Any]:
    """Acquire and group direct public scene evidence without invoking Wallpaper Engine."""
    if sources is None:
        source_specs: list[str | dict[str, Any]] = [dict(item) for item in DEFAULT_DIRECT_SOURCES]
    else:
        if not isinstance(sources, list):
            raise ValueError("sources must be a list of HTTPS URLs or null")
        if len(sources) > MAX_PUBLIC_SOURCES:
            raise ValueError(f"sources exceeds limit: {len(sources)} > {MAX_PUBLIC_SOURCES}")
        source_specs = list(sources)

    normalized = [_normalize_source(source) for source in source_specs]
    acquired: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for source in normalized:
        try:
            acquired.append(_acquire_direct_source(source))
        except (PublicSchemaError, OSError) as exc:
            failures.append(
                {
                    "url": source.get("url"),
                    "repository": source.get("repository"),
                    "error": type(exc).__name__,
                    "reason": str(exc),
                }
            )

    unique_by_scene: dict[str, dict[str, Any]] = {}
    duplicate_provenance: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in acquired:
        scene_hash = str(item["sceneHash"])
        duplicate_provenance[scene_hash].append(
            {
                "url": item["url"],
                "repository": item.get("repository"),
                "sourceHash": item["sourceHash"],
                "packageHash": item.get("packageHash"),
            }
        )
        unique_by_scene.setdefault(scene_hash, item)

    records: list[dict[str, Any]] = []
    version_counts: Counter[str] = Counter()
    for scene_hash, item in sorted(unique_by_scene.items()):
        scene = item["scene"]
        scene_version = scene.get("version")
        version_counts["missing" if scene_version is None else str(scene_version)] += 1
        objects = scene.get("objects")
        if not isinstance(objects, list):
            objects = []
        source_id = hashlib.sha256(item["url"].encode("utf-8")).hexdigest()[:16]
        for object_index, obj in enumerate(objects):
            record = workshop_schema._object_record(
                workshop_id=source_id,
                package_hash=item.get("packageHash") or item["sourceHash"],
                scene_hash=scene_hash,
                scene_version=scene_version,
                object_index=object_index,
                obj=obj,
            )
            record["sourceId"] = source_id
            record["url"] = item["url"]
            record["repository"] = item.get("repository")
            record["sourceHash"] = item["sourceHash"]
            record["packageHash"] = item.get("packageHash")
            record["sceneHash"] = scene_hash
            record["evidenceQuality"] = "direct_serialized_scene"
            if isinstance(obj, dict):
                record["object"] = obj
            records.append(record)

    groups = _group_public_records(records)
    v5_records = [record for record in records if record.get("sceneVersion") == 5]
    v5_lpoints = [
        record
        for record in v5_records
        if any(
            discriminator.get("field") == "light"
            and discriminator.get("value") == "lpoint"
            for discriminator in record.get("discriminators", [])
        )
    ]
    candidates = [group for group in groups if group["candidatePromotable"]]
    rejected = [
        {
            "sceneVersion": group["sceneVersion"],
            "signature": group["signature"],
            "discriminators": group["discriminators"],
            "matchingExampleCount": group["matchingExampleCount"],
            "distinctSceneCount": group["distinctSceneCount"],
            "reason": "direct V5 evidence does not meet independent repeated-example promotion threshold",
        }
        for group in groups
        if group["sceneVersion"] == 5 and not group["candidatePromotable"]
    ]

    provenance = [
        {
            "url": item["url"],
            "finalUrl": item["finalUrl"],
            "repository": item.get("repository"),
            "commit": item.get("commit"),
            "path": item.get("path"),
            "sourceType": item["sourceType"],
            "sourceHash": item["sourceHash"],
            "packageHash": item.get("packageHash"),
            "sceneHash": item["sceneHash"],
            "sceneVersion": item["sceneVersion"],
            "objectCount": item["objectCount"],
            "evidenceQuality": item["evidenceQuality"],
            "cachePath": item["cachePath"],
        }
        for item in acquired
    ]

    return {
        "status": "ok" if acquired else "no_public_scenes_acquired",
        "background_mode": True,
        "uiAutomationUsed": False,
        "editorLaunched": False,
        "nativeIpcUsed": False,
        "cacheRoot": str(public_cache_root()),
        "sourcesSearched": [
            {
                "repository": item.get("repository"),
                "url": item.get("url"),
                "evidenceQuality": item.get("evidenceQuality"),
                "useForPromotion": True,
            }
            for item in normalized
        ]
        + [dict(item) for item in SUPPORTING_SOURCES_SEARCHED],
        "directSourcesRequested": len(normalized),
        "directSourcesAcquired": len(acquired),
        "failedSources": failures,
        "uniqueScenes": len(unique_by_scene),
        "deduplicatedSceneCopies": len(acquired) - len(unique_by_scene),
        "sceneVersionsFound": dict(sorted(version_counts.items())),
        "objectsFound": len(records),
        "v5ScenesFound": sum(1 for item in unique_by_scene.values() if item["sceneVersion"] == 5),
        "v5ObjectsFound": len(v5_records),
        "v5PointLightsFound": len(v5_lpoints),
        "objectGroups": groups,
        "repeatedV5Signatures": [
            group
            for group in groups
            if group["sceneVersion"] == 5 and group["distinctSceneCount"] >= 2
        ],
        "v5PointLightComparisons": _point_light_comparison(records),
        "candidatePromotableSchemas": candidates,
        "schemasPromoted": [],
        "schemasRejected": rejected,
        "provenance": provenance,
        "duplicateProvenance": dict(duplicate_provenance),
        "security": {
            "httpsOnly": True,
            "privateNetworkTargetsRejected": True,
            "downloadSizeLimit": MAX_PUBLIC_SOURCE_BYTES,
            "sceneJsonSizeLimit": MAX_PUBLIC_SCENE_BYTES,
            "publicPkgUsesExistingSafeParser": True,
            "pkgExtractedContent": ["scene.json"],
            "scriptsExecuted": False,
            "dllExeLoaded": False,
            "wallpaperEngineLaunched": False,
            "uiAutomationUsed": False,
        },
        "nextTarget": (
            "direct public V5 Point Light (light=lpoint) scene.json or scene.pkg"
            if not v5_lpoints
            else "second independent matching V5 Point Light serialization"
        ),
    }
