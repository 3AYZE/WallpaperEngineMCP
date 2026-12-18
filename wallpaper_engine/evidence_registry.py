"""Persistent background-only schema evidence refresh and capability metadata."""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import core, public_schema, scene_schema, workshop_schema


MCP_VERSION = "1.4.0"
EVIDENCE_CORPUS_VERSION = 1
EVIDENCE_STATE_ENV = "WALLPAPER_ENGINE_MCP_EVIDENCE_STATE_FILE"
MAX_SHIPPED_SCENES = 10_000
MAX_EVIDENCE_STATE_BYTES = 32 * 1024 * 1024


def evidence_state_path() -> Path:
    configured = os.environ.get(EVIDENCE_STATE_ENV)
    project_root = core.myprojects_root().resolve()
    path = (
        Path(configured).expanduser().resolve()
        if configured
        else (
            (core.SERVER_ROOT / "state" / "schema_evidence.json").resolve()
            if project_root == core.DEFAULT_MYPROJECTS_ROOT.resolve()
            else (project_root / "_mcp_state" / "schema_evidence.json").resolve()
        )
    )
    try:
        path.relative_to(project_root)
    except ValueError as exc:
        # The default repository lives below projects/myprojects. Custom test/runtime
        # roots must explicitly place their state file inside their configured root.
        raise PermissionError("schema evidence state must stay inside myprojects") from exc
    return path


def _install_root() -> Path:
    configured = os.environ.get("WALLPAPER_ENGINE_INSTALL_ROOT")
    if configured:
        return Path(configured).expanduser().resolve()
    return core.DEFAULT_MYPROJECTS_ROOT.resolve().parent.parent


def detect_wallpaper_engine_version() -> dict[str, Any]:
    root = _install_root()
    version_path = (root / "version.json").resolve()
    try:
        version_path.relative_to(root)
    except ValueError:
        return {"detectable": False, "version": None, "source": None}
    try:
        if not version_path.is_file() or version_path.stat().st_size > core.MAX_TEXT_READ_BYTES:
            return {"detectable": False, "version": None, "source": str(version_path)}
        payload = json.loads(version_path.read_text(encoding="utf-8-sig"))
        version = payload.get("version") if isinstance(payload, dict) else None
        if not isinstance(version, str) or not version.strip():
            return {"detectable": False, "version": None, "source": str(version_path)}
        return {"detectable": True, "version": version.strip(), "source": str(version_path)}
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"detectable": False, "version": None, "source": str(version_path)}


def _scene_group_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return workshop_schema._group_records(records)


def scan_shipped_schema_corpus() -> dict[str, Any]:
    """Read shipped scene.json files only; never enter projects/myprojects."""
    root = _install_root().resolve()
    myprojects = (root / "projects" / "myprojects").resolve()
    records: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    versions: Counter[str] = Counter()
    failures: list[dict[str, str]] = []
    seen_hashes: set[str] = set()
    inspected = 0
    if not root.is_dir():
        return {
            "status": "installation_missing",
            "installationRoot": str(root),
            "uniqueScenes": 0,
            "sceneVersionsFound": {},
            "objectsFound": 0,
            "objectGroups": [],
            "candidatePromotableSchemas": [],
            "provenance": [],
            "failures": [],
        }

    for scene_path in root.rglob("scene.json"):
        if inspected >= MAX_SHIPPED_SCENES:
            failures.append(
                {
                    "sourceFile": str(scene_path),
                    "reason": f"shipped scene scan limit reached: {MAX_SHIPPED_SCENES}",
                }
            )
            break
        inspected += 1
        try:
            resolved = scene_path.resolve()
            resolved.relative_to(root)
            try:
                resolved.relative_to(myprojects)
                continue
            except ValueError:
                pass
            if not resolved.is_file() or resolved.stat().st_size > core.MAX_TEXT_READ_BYTES:
                continue
            raw = resolved.read_bytes()
            scene_hash = hashlib.sha256(raw).hexdigest()
            if scene_hash in seen_hashes:
                continue
            scene = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(scene, dict):
                raise ValueError("scene.json root is not an object")
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            failures.append({"sourceFile": str(scene_path), "reason": str(exc)})
            continue

        seen_hashes.add(scene_hash)
        scene_version = scene.get("version")
        versions["missing" if scene_version is None else str(scene_version)] += 1
        objects = scene.get("objects")
        if not isinstance(objects, list):
            objects = []
        relative = resolved.relative_to(root).as_posix()
        source_id = "shipped:" + relative
        for index, obj in enumerate(objects):
            record = workshop_schema._object_record(
                workshop_id=source_id,
                package_hash=scene_hash,
                scene_hash=scene_hash,
                scene_version=scene_version,
                object_index=index,
                obj=obj,
            )
            records.append(record)
        provenance.append(
            {
                "sourceType": "shipped_scene_json",
                "sourceFile": relative,
                "sceneHash": scene_hash,
                "sceneVersion": scene_version,
                "objectCount": len(objects),
            }
        )

    groups = _scene_group_records(records)
    return {
        "status": "ok",
        "background_mode": True,
        "uiAutomationUsed": False,
        "editorLaunched": False,
        "installationRoot": str(root),
        "scannedSceneFiles": inspected,
        "uniqueScenes": len(provenance),
        "sceneVersionsFound": dict(sorted(versions.items())),
        "objectsFound": len(records),
        "objectGroups": groups,
        "candidatePromotableSchemas": [group for group in groups if group["candidatePromotable"]],
        "provenance": provenance,
        "failures": failures,
    }


def _scene_hashes(report: dict[str, Any]) -> set[str]:
    hashes: set[str] = set()
    for key in ("provenance", "packageProvenance"):
        for item in report.get(key, []) or []:
            value = item.get("sceneHash") if isinstance(item, dict) else None
            if isinstance(value, str) and len(value) == 64:
                hashes.add(value.casefold())
    return hashes


def _signature_records(source: str, report: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for group in report.get("objectGroups", []) or []:
        if not isinstance(group, dict) or not isinstance(group.get("signature"), str):
            continue
        scene_hashes = sorted(
            {
                str(value).casefold()
                for value in group.get("sceneHashes", []) or []
                if isinstance(value, str) and len(value) == 64
            }
        )
        result.append(
            {
                "source": source,
                "sceneVersion": group.get("sceneVersion"),
                "signature": group["signature"],
                "discriminators": group.get("discriminators", []),
                "completeKeySet": group.get("completeKeySet", []),
                "fieldTypes": group.get("fieldTypes", {}),
                "nestedFieldTypes": group.get("nestedFieldTypes", {}),
                "transformRepresentation": group.get("transformRepresentation", {}),
                "sceneHashes": scene_hashes,
                "matchingExampleCount": group.get("matchingExampleCount", group.get("exampleCount", 0)),
            }
        )
    return result


def _merge_signatures(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        key = (str(record.get("sceneVersion")), str(record["signature"]))
        current = merged.setdefault(
            key,
            {
                "sceneVersion": record.get("sceneVersion"),
                "signature": record["signature"],
                "discriminators": record.get("discriminators", []),
                "completeKeySet": record.get("completeKeySet", []),
                "fieldTypes": record.get("fieldTypes", {}),
                "nestedFieldTypes": record.get("nestedFieldTypes", {}),
                "transformRepresentation": record.get("transformRepresentation", {}),
                "sceneHashes": set(),
                "sources": set(),
            },
        )
        current["sceneHashes"].update(record.get("sceneHashes", []))
        current["sources"].add(record["source"])
    output: list[dict[str, Any]] = []
    for key in sorted(merged):
        item = merged[key]
        scene_hashes = sorted(item["sceneHashes"])
        discriminators = item.get("discriminators", [])
        registry_status = None
        registry_schema_id = None
        for schema_id, schema in scene_schema.SCHEMA_REGISTRY.items():
            discriminator = schema.get("discriminator", {})
            if (
                item.get("sceneVersion") in schema.get("sceneVersions", [])
                and discriminators == [
                    {
                        "field": discriminator.get("field"),
                        "value": discriminator.get("value"),
                    }
                ]
                and sorted(item.get("completeKeySet", []))
                == sorted(schema.get("requiredFields", []))
            ):
                registry_status = schema.get("status", scene_schema.UNKNOWN)
                registry_schema_id = schema_id
                break
        evidence_status = (
            registry_status
            if registry_status is not None
            else (
                scene_schema.SINGLE_EXAMPLE
                if len(scene_hashes) == 1
                else scene_schema.SUPPORTING_EVIDENCE
            )
        )
        direct_v5_candidate = (
            item.get("sceneVersion") == 5
            and len(scene_hashes) >= 2
            and len(discriminators) == 1
            and registry_status not in {
                scene_schema.CONFIRMED_WRITABLE,
                scene_schema.CONFIRMED_READ_ONLY,
            }
        )
        output.append(
            {
                **{k: v for k, v in item.items() if k not in {"sceneHashes", "sources"}},
                "sceneHashes": scene_hashes,
                "distinctSceneCount": len(scene_hashes),
                "sources": sorted(item["sources"]),
                "evidenceStatus": evidence_status,
                "registrySchemaId": registry_schema_id,
                "candidateForReview": direct_v5_candidate,
            }
        )
    return output


def _snapshot_hash(scene_hashes: list[str], signatures: list[dict[str, Any]]) -> str:
    payload = {
        "evidenceCorpusVersion": EVIDENCE_CORPUS_VERSION,
        "sceneHashes": scene_hashes,
        "signatures": [
            {
                "sceneVersion": item.get("sceneVersion"),
                "signature": item.get("signature"),
                "sceneHashes": item.get("sceneHashes", []),
            }
            for item in signatures
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _load_previous_snapshot() -> dict[str, Any] | None:
    path = evidence_state_path()
    try:
        if not path.is_file() or path.stat().st_size > MAX_EVIDENCE_STATE_BYTES:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None


def _store_snapshot(payload: dict[str, Any]) -> None:
    path = evidence_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def get_evidence_metadata() -> dict[str, Any]:
    previous = _load_previous_snapshot()
    version = detect_wallpaper_engine_version()
    return {
        "mcpVersion": MCP_VERSION,
        "schemaRegistryVersion": scene_schema.REGISTRY_VERSION,
        "evidenceCorpusVersion": EVIDENCE_CORPUS_VERSION,
        "evidenceCorpusHash": previous.get("evidenceCorpusHash") if previous else None,
        "wallpaperEngineVersion": version.get("version"),
        "wallpaperEngineVersionDetectable": version.get("detectable", False),
        "wallpaperEngineVersionSource": version.get("source"),
        "lastSchemaRefresh": previous.get("lastSchemaRefresh") if previous else None,
    }


def refresh_schema_evidence() -> dict[str, Any]:
    """Refresh all approved local evidence sources and persist a deterministic snapshot."""
    previous = _load_previous_snapshot() or {}
    shipped = scan_shipped_schema_corpus()
    workshop = workshop_schema.scan_workshop_schema_corpus()
    public_cached = public_schema.scan_cached_public_schema_corpus()

    all_scene_hashes = sorted(
        _scene_hashes(shipped) | _scene_hashes(workshop) | _scene_hashes(public_cached)
    )
    signatures = _merge_signatures(
        [
            *_signature_records("shipped", shipped),
            *_signature_records("workshop", workshop),
            *_signature_records("public_cache", public_cached),
        ]
    )
    corpus_hash = _snapshot_hash(all_scene_hashes, signatures)
    previous_hashes = set(previous.get("sceneHashes", []) or [])
    previous_signatures = {
        f"{item.get('sceneVersion')}:{item.get('signature')}"
        for item in previous.get("signatures", []) or []
        if isinstance(item, dict)
    }
    current_signatures = {
        f"{item.get('sceneVersion')}:{item.get('signature')}" for item in signatures
    }
    added_hashes = sorted(set(all_scene_hashes) - previous_hashes)
    added_signature_ids = sorted(current_signatures - previous_signatures)
    candidate_schemas = [item for item in signatures if item.get("candidateForReview")]
    new_candidates = [
        item
        for item in candidate_schemas
        if f"{item.get('sceneVersion')}:{item.get('signature')}" in added_signature_ids
    ]
    refreshed_at = datetime.now(timezone.utc).isoformat()
    version = detect_wallpaper_engine_version()
    snapshot = {
        "snapshotVersion": 1,
        "mcpVersion": MCP_VERSION,
        "schemaRegistryVersion": scene_schema.REGISTRY_VERSION,
        "evidenceCorpusVersion": EVIDENCE_CORPUS_VERSION,
        "evidenceCorpusHash": corpus_hash,
        "wallpaperEngineVersion": version.get("version"),
        "wallpaperEngineVersionDetectable": version.get("detectable", False),
        "lastSchemaRefresh": refreshed_at,
        "sceneHashes": all_scene_hashes,
        "signatures": signatures,
    }
    _store_snapshot(snapshot)
    return {
        "status": "ok",
        "background_mode": True,
        "uiAutomationUsed": False,
        "editorLaunched": False,
        "networkUsed": False,
        "sources": {
            "shipped": shipped,
            "workshop": workshop,
            "cachedPublic": public_cached,
        },
        "sceneHashCount": len(all_scene_hashes),
        "signatureCount": len(signatures),
        "deduplicatedBySceneHash": True,
        "evidenceCorpusHash": corpus_hash,
        "previousEvidenceCorpusHash": previous.get("evidenceCorpusHash"),
        "newSceneHashes": added_hashes,
        "newSignatures": added_signature_ids,
        "candidateSchemas": candidate_schemas,
        "newCandidateSchemas": new_candidates,
        "schemasPromotedWritable": [],
        "schemasPromotedReadOnly": [],
        "promotionPolicy": "refresh records evidence only; writable promotion requires explicit registry review",
        "supportingEvidence": [
            {
                "repository": item.get("repository"),
                "status": scene_schema.SUPPORTING_EVIDENCE,
                "finding": item.get("finding"),
            }
            for item in public_schema.SUPPORTING_SOURCES_SEARCHED
        ],
        "metadata": snapshot,
        "wallpaperEngineVersionChanged": (
            bool(previous)
            and previous.get("wallpaperEngineVersion") != snapshot.get("wallpaperEngineVersion")
        ),
    }
