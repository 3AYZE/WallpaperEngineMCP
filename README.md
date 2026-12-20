# WallpaperEngineMCP

MCP server that lets an AI assistant work on Wallpaper Engine projects safely.
It finds and opens projects, edits files, checks results, and runs editor
actions.

## How to use

1. Install Python 3 and the packages in `requirements.txt`.
2. Start the server with `python server.py`. By default, the server finds the
   projects folder and the Wallpaper Engine install folder from its own
   location. For other folder layouts, set `WALLPAPER_ENGINE_INSTALL_ROOT` and
   `WALLPAPER_ENGINE_MYPROJECTS`. See `.env.example` and
   `mcp_config.example.json` for all options.
3. Connect your MCP client to the server.
4. Set `WALLPAPER_ENGINE_UI_AUTOMATION_ENABLED=true` if you need editor UI
   actions.
5. Call `work_on_project` with a project name. It selects the project, checks
   it, records a baseline, and makes a backup.
6. Use `explore_project` to read files, `edit_project` to change text files,
   and `restore_project` to restore a backup.
7. Call `open_project_editor` when you need the editor. It opens or checks the
   selected project.

Keep the editor window open. Do not move the mouse while UI actions run. The
server asks for manual focus when it cannot safely reach the editor.

## What it does

- Selects one project and keeps its state in one workspace.
- Reads project files and searches verified text files.
- Applies explicit UTF-8 text edits safely. It checks paths, file hashes, and
  project validity, makes a backup first, and rolls back if validation fails.
- Restores text files from a backup.
- Creates and edits Web wallpapers offline, including layers, and previews
  them in a headless browser.
- Inspects and edits projects through semantic Windows UI Automation. It does
  not move the mouse or send global keyboard input.
- Reports editor capabilities, project dependencies, and schema evidence.

### Preferred tools

- `work_on_project(query, open_editor=false)` finds one editable project,
  selects it, checks it, makes a backup, and returns a ready-to-work result.
- `get_workspace()` returns active project data, validation, diff, recent
  backups, and editor state.
- `explore_project(relative_path?, query?, max_results=50)` lists the active
  project, reads one allowed UTF-8 file, or searches verified text files.
- `edit_project(edits)` applies explicit text edits with safety checks.
- `restore_project(backup_id)` restores allowed text files from a backup.
  Compiled shaders, executables, DLLs, packages, and unknown binaries are never
  overwritten or deleted.
- `open_project_editor()` opens or checks the selected project in the editor.

The lower-level tools stay available for compatibility and diagnostics.

### Supported projects and limits

- Web Blank, Interactive, Audio Visualizer, Clock, Night, and image-based Web
  projects support background text and settings edits, validation, and restore.
- Empty native 2D and 3D Scene templates support creation and confirmed
  top-level settings. Native images, models, particles, effects, and
  unconfirmed V5 objects are schema-gated and may need the editor.
- Video supports bounded header inspection.
- Application projects are read-only. Their executables never run.
- Headless previews deliver the active project's declared properties to its
  host callback. Audio and host properties are simulated. Browser previews do
  not prove Wallpaper Engine playback, native Scene rendering, or GPU timing.

## Web layer authoring

For Web wallpapers, the server can build layered scenes from local files and
preview them without opening the editor.

1. Select a Web project with `work_on_project(project="...")` or create a
   disposable one with `create_web_project(project="...", title="...",
   template="blank")`.
2. Call `enable_web_layers(width=1920, height=1080, fit="contain")` once. It
   keeps the existing HTML, installs the layer files under `mcp_layers/`, and
   makes a backup. Use `cover` to crop edges on purpose.
3. Call `inspect_web_layers()` to read the scene and its SHA-256 checksum.
   `scene.json` is the editable scene file. `scene_data.js` is generated from
   it and must stay consistent.
4. Call `import_web_layer_asset(source_path="...")` to copy a checked
   transparent PNG or static SVG into `mcp_layers/assets/`. Use the returned
   relative `source` in an image or SVG layer. To replace an asset, pass the
   previously inspected `expected_sha256`.
5. Call `edit_web_layers(operations=[...], expected_sha256="...")` for an
   atomic scene update. Operations are `add`, `remove`, `move`, `visibility`,
   `replace`, `update`, and `canvas`. Layer IDs stay stable.
6. Call `preview_web_layers(timestamps_ms=[...], viewports=[...])` to capture
   frames offline. You can pass `reference_frames` to compare against PNG
   files inside the project or backup folder. The result reports pixel
   difference, changed bounds, missing assets, page errors, and frame data.
   Captures go to a server-managed backup folder and are not published.
7. Call `restore_web_layer_checkpoint(backup_id="...")` to restore a saved
   layer edit, including managed PNG and SVG files. Unrelated project binaries
   are left alone. Each change makes its own safety checkpoint.

Layer types are `image`, `svg`, `text`, `shape`, and `connector`. Layers
support position, size, scale, rotation, opacity, visibility, anchor, optional
parent transforms, and draw order. Text supports font settings, color, and
optional shuffled `dynamicText` values with an interval.

Animation uses per-layer `keyframes` with `atMs` and values for `x`, `y`,
`scale`, `rotation`, `opacity`, and `reveal`. Easing may be `linear`,
`easeIn`, `easeOut`, `easeInOut`, or `step`. Set `loop=true` to repeat;
otherwise the last keyframe stays. The runtime honors reduced motion, pauses
animation and dynamic text while the page is hidden, and reports bounded
timing and asset diagnostics during browser checks.

Limits: Web layer scenes support at most 128 layers, 64 keyframes per layer,
and 20 MB per imported asset. Preview sizes and capture counts are bounded.
The SVG importer accepts static allowlisted elements and rejects scripts and
external references. Live Wallpaper Engine playback, GPU timing, and
suspension behavior still need a manual check.

## Background editor tools

Editor-only work can use the semantic Windows UI Automation backend. This
path does not move the physical mouse or send global keyboard input. On the
verified editor window, UI Automation can bring the editor to the foreground
before an action and reports that in the result.

- `inspect_editor_accessibility` inspects only the exact verified active
  project editor window. It reports names, control types, runtime IDs, process
  IDs, parent context, and supported UI Automation patterns.
- `get_editor_action_catalog` lists semantic actions exposed by the editor UI,
  including menu items and dialog controls. Each action has a stable ID,
  enabled state, supported patterns, and risk data.
- `invoke_editor_action(action_id, value=null, confirm=false)` runs one
  catalog action through UI Automation. Actions that can discard, delete,
  open external content, or change the desktop require `confirm=true`. It can
  set value patterns when `value` is given.
- `get_background_editor_capabilities` reports which editor features are
  available through semantic actions.
- `get_editor_bridge_capabilities` reports the read-only static boundary for
  the host-injected `editorObject`.
- `get_scene_serialization_research` records read-only shipped-resource
  evidence for scene load, save, and light creation.
- `scan_workshop_schema_corpus` reads installed Workshop `scene.pkg` files,
  extracts only `scene.json` into server-owned cache storage, and groups
  structural signatures. It never writes to Workshop content.
- `scan_public_schema_corpus` reads approved public `scene.json` and
  `scene.pkg` sources, caches them in server-owned storage, and parses them
  with the same bounds checks. Parser and test files are excluded from schema
  promotion.
- `refresh_schema_evidence` rescans shipped scenes, installed Workshop
  packages, and the approved public cache without network or editor access.
  It saves only new scene hashes and signatures.
- `inspect_scene_settings`, `inspect_project_dependencies`,
  `semantic_project_diff`, and `explain_unsupported_operation` add
  background-only inspection without guessing unknown serialization.
- `create_builtin_primitive("point_light")` uses only semantic UI Automation.
  It rechecks the editor window, process, project, and main file right before
  the single creation action. Other unconfirmed primitives are rejected.
- `save_active_project_editor()` invokes a unique semantic Save control, or
  opens File and invokes Save. It never sends Ctrl+S.

Scene schema states are `CONFIRMED_WRITABLE`, `CONFIRMED_READ_ONLY`,
`SINGLE_EXAMPLE`, `SUPPORTING_EVIDENCE`, and `UNKNOWN`. Read-only cases stay
inspection-only.

Every semantic action verifies the Wallpaper Engine process and fails closed if
the target is missing or ambiguous, the project changes, or foreground
ownership changes. These calls never fall back to the older focus, mouse, or
keyboard bridge. The older coordinate and focus tools stay available only as
explicit compatibility and diagnostic operations.

## Trust boundary

- Reads may use verified Wallpaper Engine install and reference data, editable
  project folders, and Workshop wallpaper data.
- Server writes are limited to the configured `projects/myprojects` root.
- Active-project state, backups, UI action logs, and text edits fail closed if
  they point outside `myprojects`.
- Project writes allow only UTF-8 text files with allowed extensions. Compiled
  `.dxs` files, executables, DLLs, packages, and unknown binaries stay
  protected.
- Project-relative paths, backup IDs, symlinks, junctions, and write roots are
  checked again before each change.
- Unknown Wallpaper Engine scene and object schemas stay unsupported rather
  than guessed.

## UI restriction model

Before targeting a window, the older UI bridge checks all of these:

- the top-level window is visible;
- its class is `WPEUI`;
- its process is `wallpaperui.exe`;
- the executable path is inside the configured Wallpaper Engine install;
- its title matches the observed Wallpaper Engine UI title family;
- client dimensions are positive.

Mouse tools accept client-relative integer coordinates only. Bounds are
checked against the current client area. Window identity and foreground
ownership are checked again right before input. No tool accepts absolute
desktop coordinates, arbitrary window handles, process names, executable
paths, or shell commands.

Keyboard input and allowed key tools require the verified Wallpaper Engine
window to own foreground focus. Typed text is not written to the UI action log.

Allowed `hotkey_editor` values: `Ctrl+S`, `Ctrl+Z`, `Ctrl+Y`, `Ctrl+C`,
`Ctrl+V`, `Escape`, `Enter`, and `Delete`.

`launch_wallpaper_engine` uses only the configured Wallpaper Engine install and
a fixed verified command: `wallpaper64.exe -window editor`. Callers cannot
pass an executable or arguments.

## Screenshots

Screenshot capture uses Win32 `PrintWindow` with client-only and full-content
flags. It converts the verified client bitmap to PNG with Pillow and rejects a
capture if its size does not exactly match the verified client size.

## Logging

UI actions are written as JSONL records to `logs/ui_actions.jsonl`. Records
include time, tool, window title, relative coordinates when relevant, success
or failure, and the check result. Typed text is never logged by default.

## Dependencies

Packages are listed in `requirements.txt`: `mcp`, `pytest`, `pywin32`, and
`Pillow`.

## Test

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Tests mock window discovery and input. They do not send mouse or keyboard
actions to unrelated applications.
