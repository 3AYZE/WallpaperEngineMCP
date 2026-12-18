"""Verified background-first template selection and isolated project creation.

Native Scene templates contain captured top-level serialized structures only.
Objects without a verified schema must be created explicitly in the editor.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from . import core, web_wallpaper

SCENE_TEMPLATES = Path(__file__).resolve().parents[1] / "templates" / "scene"

# Catalog entries requiring an editor are honest capability descriptions, not
# placeholders that produce unusable project files.
CATALOG: dict[str, dict[str, str]] = {
    "2d_blank": {"label": "2D Blank", "format": "2D Scene", "status": "BACKGROUND_SUPPORTED",
                 "source": "Wallpaper Engine shipped GIF template orthographic camera/general (objects removed)"},
    "2d_image_animation": {"label": "2D Image Animation", "format": "2D Scene", "status": "EDITOR_REQUIRED",
                           "source": "Shipped GIF template requires native image/texture asset import"},
    "2d_parallax": {"label": "2D Parallax", "format": "2D Scene", "status": "EDITOR_REQUIRED",
                    "source": "Native layered Scene object serialization unverified for V5"},
    "2d_particle_effects": {"label": "2D Particle Effects", "format": "2D Scene", "status": "EDITOR_REQUIRED",
                            "source": "V5 particle creation serialization unverified"},
    "3d_blank": {"label": "3D Blank", "format": "3D Scene", "status": "BACKGROUND_SUPPORTED",
                 "source": "Direct empty scene.version=5 editable project snapshot"},
    "3d_model_showcase": {"label": "3D Model Showcase", "format": "3D Scene", "status": "EDITOR_REQUIRED",
                          "source": "Shipped Arsenal model project is not a verified V5 model schema"},
    "web_blank": {"label": "Web Blank", "format": "Web", "status": "BACKGROUND_SUPPORTED",
                  "source": "Existing offline HTML/CSS/JS template"},
    "web_interactive": {"label": "Web Interactive", "format": "Web", "status": "BACKGROUND_SUPPORTED",
                        "source": "Local HTML/CSS/JS and Wallpaper Engine user-property APIs"},
    "web_audio_visualizer": {"label": "Web Audio Visualizer", "format": "Web", "status": "BACKGROUND_SUPPORTED",
                             "source": "Documented wallpaperRegisterAudioListener and local HTML/CSS/JS"},
    "web_clock": {"label": "Web Clock", "format": "Web", "status": "BACKGROUND_SUPPORTED",
                  "source": "Local responsive HTML/CSS/JS"},
    "video_wallpaper": {"label": "Video Wallpaper", "format": "Video", "status": "EDITOR_REQUIRED",
                        "source": "Official editor imports MP4; no verified native video project serializer"},
}

WEB_FOLDERS = {
    "web_blank": "blank",
    "web_interactive": "interactive",
    "web_audio_visualizer": "audio_visualizer",
    "web_clock": "clock",
}


def list_wallpaper_templates(goal: str | None = None) -> dict[str, Any]:
    """Expose execution truth alongside suggestions from bounded goal keywords."""
    if goal is not None and (not isinstance(goal, str) or len(goal) > 500):
        raise ValueError("goal must be text of at most 500 characters")
    suggested = []
    if goal:
        search = goal.casefold()
        if "video" in search or ".mp4" in search:
            suggested = ["video_wallpaper"]
        elif "clock" in search or "time" in search:
            suggested = ["web_clock"]
        elif "music" in search or "audio" in search or "visualiz" in search:
            suggested = ["web_audio_visualizer"]
        elif "particle" in search and ("scene" in search or "2d" in search):
            suggested = ["2d_particle_effects"]
        elif "parallax" in search and "2d" in search:
            suggested = ["2d_parallax"]
        elif "model" in search or "3d" in search:
            suggested = ["3d_model_showcase" if "model" in search else "3d_blank"]
        elif "image" in search and "animation" in search:
            suggested = ["2d_image_animation"]
        elif "2d" in search or "scene" in search:
            suggested = ["2d_blank"]
        elif "interaction" in search or "interactive" in search:
            suggested = ["web_interactive"]
        else:
            suggested = ["web_blank"]
    return {
        "templates": [{"id": key, **item,
                       "editing": {
                           "metadata": "BACKGROUND_SUPPORTED" if item["status"] == "BACKGROUND_SUPPORTED" else "INSPECTION_ONLY",
                           "declaredUserProperties": "BACKGROUND_SUPPORTED" if item["format"] == "Web" else "NOT_APPLICABLE",
                           "sourceFiles": "BACKGROUND_SUPPORTED" if item["format"] == "Web" else "SCHEMA_GATED",
                           "objectsAndAssets": "EDITOR_REQUIRED" if item["format"] != "Web" else "VERIFIED_TEXT_AND_LOCAL_ASSETS_ONLY",
                           "nativeSceneV5Objects": "SCHEMA_GATED" if "Scene" in item["format"] else "NOT_APPLICABLE",
                       },
                       "preview": "HEADLESS_BROWSER" if item["format"] == "Web" else "EDITOR_REQUIRED"}
                      for key, item in CATALOG.items()],
        "suggested": suggested,
        "background_mode": True,
        "editorAutomation": False,
    }


def create_wallpaper_from_template(project: str, title: str, template: str) -> dict[str, Any]:
    """Create only supported project formats, preserving every existing project."""
    if template not in CATALOG:
        raise ValueError("unknown template identifier")
    item = CATALOG[template]
    if item["status"] != "BACKGROUND_SUPPORTED":
        return {"created": False, "status": "EDITOR_REQUIRED", "template": template,
                "reason": item["source"], "background_mode": True, "editorUsed": False}
    if template in WEB_FOLDERS:
        result = web_wallpaper.create_web_project(project, title, WEB_FOLDERS[template])
        result.update({"templateId": template, "format": "Web", "status": "COMPLETE",
                       "preview": "HEADLESS_BROWSER"})
        return result

    if not isinstance(project, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", project) or project.startswith("_"):
        raise ValueError("project must be a simple new directory name")
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        raise ValueError("title must contain 1..120 characters")
    root = core.myprojects_root()
    destination = core._require_within(root / project, root, "scene_template_create")
    if destination.exists():
        raise FileExistsError("project directory already exists; existing projects are preserved")
    source = SCENE_TEMPLATES / template
    if source.is_symlink() or not source.is_dir():
        raise ValueError("verified native template is missing or unsafe")
    sources = sorted(source.iterdir())
    if {p.name for p in sources} != {"project.json", "scene.json"} or any(p.is_symlink() or not p.is_file() for p in sources):
        raise ValueError("native template contains unexpected or unsafe files")
    # Preflight both bundled files before creating any destination.
    payloads = {}
    for path in sources:
        data = path.read_bytes()
        core._validate_text_bytes(path, data)
        payloads[path.name] = data
    metadata = json.loads(payloads["project.json"].decode("utf-8"))
    if metadata.get("type") != "scene" or metadata.get("file") != "scene.json":
        raise ValueError("invalid frozen native template metadata")
    scene = json.loads(payloads["scene.json"].decode("utf-8"))
    if not isinstance(scene, dict) or scene.get("objects") != []:
        raise ValueError("scene template must be an empty native scene")
    metadata["title"] = title.strip()
    destination.mkdir(parents=False, exist_ok=False)
    try:
        for name, data in payloads.items():
            if name == "project.json":
                data = json.dumps(metadata, indent=2).encode("utf-8")
            core._atomic_write_bytes(core._require_within(destination / name, destination, "scene_template_file"), data)
        validation = core.validate_project(project)
        if not validation["valid"]:
            raise ValueError(f"created scene failed validation: {validation['errors']}")
        backup = core.backup_project(project)
        selected = core.select_project(project)
        return {"created": True, "status": "COMPLETE", "project": project,
                "templateId": template, "format": item["format"],
                "files": sorted(payloads), "validation": validation,
                "baseline": selected["baseline"], "backupId": backup.get("backupId"),
                "backup": backup.get("backup"), "preview": "EDITOR_REQUIRED",
                "background_mode": True, "editorUsed": False}
    except Exception:
        shutil.rmtree(destination)
        raise
