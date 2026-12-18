"""Create isolated image-based Web wallpapers without editor/UI automation."""

from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat, UnidentifiedImageError

from . import web_wallpaper

LOGGER = logging.getLogger("wallpaper_engine")
EXTENSIONS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG",
              ".webp": "WEBP", ".gif": "GIF"}
PRESETS: dict[str, dict[str, Any]] = {
    "cinematic": {"particlecount": 58, "glow": .66, "brightness": .93, "saturation": .88,
                  "rain": False, "snow": False, "dust": True},
    "anime": {"particlecount": 45, "glow": .78, "brightness": 1.08, "saturation": 1.20,
              "rain": False, "snow": False, "dust": True},
    "nature": {"particlecount": 36, "glow": .45, "brightness": 1.0, "saturation": 1.08,
               "rain": True, "snow": False, "dust": False},
    "minimalist": {"particlecount": 12, "glow": .22, "brightness": 1.0, "saturation": .94,
                    "rain": False, "snow": False, "dust": False},
}
NUMERIC = {
    "particlecount": (0, 180), "glow": (0, 1), "brightness": (.5, 1.5),
    "saturation": (0, 2), "motionspeed": (0, 3), "effectintensity": (0, 2),
    "quality": (1, 3), "maxfps": (15, 60), "parallaxintensity": (0, 2),
}
BOOLEAN = {"particles", "parallax", "audioreactive", "idle", "rain", "snow", "dust",
           "mist", "reducedmotion"}


def _optional_maps(paths: list[str | None] | None, count: int, label: str) -> list[dict | None]:
    if paths is None:
        return [None] * count
    if not isinstance(paths, list) or len(paths) != count:
        raise ValueError(f"{label} must align exactly with image layers")
    return [None if path is None else _read_image(path) for path in paths]


def _read_image(path_text: str) -> dict[str, Any]:
    if not isinstance(path_text, str) or not path_text.strip():
        raise ValueError("image paths must be explicit non-empty local paths")
    if path_text.startswith(("//", "\\\\")):
        raise PermissionError("remote/UNC image paths are not supported")
    original = Path(path_text).expanduser()
    if not original.is_absolute() or original.is_symlink() or not original.is_file():
        raise ValueError("image source must be an existing regular local file")
    path = original.resolve(strict=True)
    extension = path.suffix.casefold()
    if extension not in EXTENSIONS:
        raise ValueError("supported images are PNG, JPG, WebP and GIF")
    if path.stat().st_size > web_wallpaper.MAX_ASSET_BYTES:
        raise ValueError("image source exceeds 20 MB")
    payload = path.read_bytes()
    if not payload or len(payload) > web_wallpaper.MAX_ASSET_BYTES:
        raise ValueError("invalid or oversized image source")
    try:
        with Image.open(io.BytesIO(payload)) as image:
            image.verify()
        with Image.open(io.BytesIO(payload)) as image:
            if image.format != EXTENSIONS[extension]:
                raise ValueError("image extension does not match decoded format")
            width, height = image.size
            frames = getattr(image, "n_frames", 1)
            if (width < 1 or height < 1 or width > 8192 or height > 8192
                    or width * height > 40_000_000
                    or frames > 120 or width * height * frames > 120_000_000):
                raise ValueError("image dimension/frame budget exceeded")
            for frame in range(frames):
                image.seek(frame)
                image.load()
    except (UnidentifiedImageError, OSError, EOFError) as exc:
        LOGGER.warning(
            "module=image_wallpaper function=_read_image object=image_source "
            "state=rejected failed_condition=image_decode "
            "final_decision=deny fail_reason=%s check_next=verify_image_integrity",
            type(exc).__name__,
        )
        raise ValueError("image source is corrupt or cannot be decoded") from exc
    return {"extension": extension, "bytes": payload, "width": width,
            "height": height, "frames": frames, "animated": frames > 1}


def create_image_wallpaper(
    project: str, title: str, images: list[str], preset: str = "cinematic",
    atmosphere: str | None = None, settings: dict[str, Any] | None = None,
    masks: list[str | None] | None = None,
    depth_maps: list[str | None] | None = None,
) -> dict[str, Any]:
    """Import up to six explicit image layers into a new background-only Web wallpaper.

    The native V5 Scene image/layer serializer remains unsupported.
    """
    if not isinstance(images, list) or not 1 <= len(images) <= 6:
        raise ValueError("images must contain 1..6 image source paths")
    if preset not in PRESETS:
        raise ValueError("preset must be cinematic, anime, nature or minimalist")
    if atmosphere is not None and atmosphere not in {"none", "rain", "snow", "dust", "mist"}:
        raise ValueError("atmosphere must be none, rain, snow, dust or mist")
    if settings is not None and (not isinstance(settings, dict) or
                                 set(settings) - set(NUMERIC) - BOOLEAN):
        raise ValueError("unknown effect setting")
    configured: dict[str, Any] = {
        "particles": True, "parallax": True, "idle": True,
        "audioreactive": False, "motionspeed": 1.0, "effectintensity": 1.0,
        "quality": 2, "maxfps": 60, "parallaxintensity": 1.0,
        "mist": False, "reducedmotion": False, **PRESETS[preset],
    }
    if atmosphere is not None:
        for effect in ("rain", "snow", "dust", "mist"):
            configured[effect] = atmosphere == effect
    if settings:
        configured.update(settings)
    for key, value in configured.items():
        if key in BOOLEAN and type(value) is not bool:
            raise ValueError(f"{key} must be a boolean")
        if key in NUMERIC:
            lower, upper = NUMERIC[key]
            if type(value) not in (int, float) or not lower <= value <= upper:
                raise ValueError(f"{key} must be between {lower} and {upper}")
    if sum(bool(configured[k]) for k in ("rain", "snow", "dust", "mist")) > 1:
        raise ValueError("only one atmospheric mode may be enabled")
    assets = [_read_image(source) for source in images]
    mask_assets = _optional_maps(masks, len(assets), "masks")
    depth_assets = _optional_maps(depth_maps, len(assets), "depth_maps")
    if mask_assets[0] is not None:
        raise ValueError("the base/background image must remain opaque and unmasked")
    for index, (asset, mask, depth_map) in enumerate(zip(assets, mask_assets, depth_assets)):
        for label, extra in (("mask", mask), ("depth map", depth_map)):
            if extra is not None and (extra["frames"] != 1 or
                                       (extra["width"], extra["height"]) !=
                                       (asset["width"], asset["height"])):
                raise ValueError(f"layer {index} {label} must be static and match image dimensions")
        if mask is not None:
            if asset["animated"]:
                raise ValueError("masking animated image layers is not verified")
            with Image.open(io.BytesIO(asset["bytes"])) as original:
                with Image.open(io.BytesIO(mask["bytes"])) as source_mask:
                    rgba = original.convert("RGBA")
                    mask_rgba = source_mask.convert("RGBA")
                    transparency = mask_rgba.getchannel("A")
                    alpha = (transparency if transparency.getextrema() != (255, 255)
                             else source_mask.convert("L"))
                    rgba.putalpha(ImageChops.multiply(rgba.getchannel("A"), alpha))
                    stream = io.BytesIO()
                    rgba.save(stream, format="PNG")
                    payload = stream.getvalue()
                    if len(payload) > web_wallpaper.MAX_ASSET_BYTES:
                        raise ValueError("composited mask exceeds 20 MB asset limit")
                    asset.update(bytes=payload, extension=".png", masked=True)
        if depth_map is not None:
            with Image.open(io.BytesIO(depth_map["bytes"])) as image:
                # Depth controls this layer's motion strength; no unverified pixel warp.
                with image.convert("L") as grayscale:
                    mean = ImageStat.Stat(grayscale.resize((64, 64))).mean[0] / 255
            asset["depth"] = round(.12 + .76 * mean, 4)
            asset["depthMapped"] = True
    if sum(len(a["bytes"]) for a in assets) > 80_000_000:
        raise ValueError("image layers exceed aggregate 80 MB limit")
    result = web_wallpaper.create_web_project(
        project, title, "image2d",
        image_bundle={"assets": assets, "settings": configured, "preset": preset},
    )
    result.update({
        "preset": preset, "atmosphere": next(
            (mode for mode in ("rain", "snow", "dust", "mist") if configured[mode]), "none"),
        "assetInfo": [
            {"file": f"assets/layer_{i}{item['extension']}", "width": item["width"],
             "height": item["height"], "frames": item["frames"],
            "animated": item["animated"], "masked": item.get("masked", False),
             "depthMapped": item.get("depthMapped", False),
             "depth": item.get("depth", round(.18 + .20 * i, 2))}
            for i, item in enumerate(assets)
        ],
        "sceneV5Authoring": "EDITOR_REQUIRED",
        "depthMapBehavior": "verified mean layer depth; no per-pixel depth warp",
        "preview": "HEADLESS_BROWSER",
    })
    return result
