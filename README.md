# WallpaperEngineMCP

MCP server for safe Wallpaper Engine project work. It lets an AI assistant
find and open projects, inspect and edit files, check results, and run editor
actions.

## How to use

1. Install Python 3 and the packages in `requirements.txt`.
2. If the server is not inside a `projects/myprojects` folder, set the folder
   paths as shown in the Configuration section.
3. Start the server with `python server.py`.
4. Connect your MCP client. See `.env.example` and `mcp_config.example.json`
   for the options.
5. Set `WALLPAPER_ENGINE_UI_AUTOMATION_ENABLED=true` if you need editor UI
   actions.
6. Call `work_on_project` to select a project. Then use `explore_project`,
   `edit_project`, and `restore_project`.
7. Call `open_project_editor` when you need the editor. It opens or checks the
   selected project.

Keep the editor window open and do not move the mouse while UI actions run.

Background-first stdio MCP server for safe Wallpaper Engine project inspection,
transactional editing, and offline Web wallpaper authoring. Legacy editor/UI tools
are retained for explicit opt-in compatibility; normal workflows do not use them.

## Configuration

Paths are read from environment variables. By default the server uses its own
location inside `projects/myprojects/WallpaperEngineMCP` to find the projects root
and the Wallpaper Engine install root. For other layouts, set
`WALLPAPER_ENGINE_INSTALL_ROOT` and `WALLPAPER_ENGINE_MYPROJECTS`. See
`.env.example` and `mcp_config.example.json` for all options. Do not commit your
local paths, backups, cache, logs, or state files; they are ignored by git.

## Current integration and editing guarantees

The current source reports version **1.4.0** with **86 tools**. Use
`get_server_info()` to check the live PID, registry fingerprint, background mode,
and `sourceStatus.changedSinceStartup` before relying on a connector. A process
that reports source drift is still using its imported Python code; a successful
fresh stdio test does not activate that code in an older Codex connection. The
registration is reused, and the MCP never kills or restarts the Codex host.

Normal work uses `work_on_project`, `plan_project_changes`, and
`apply_project_plan`. Plans remain SHA-bound, risk-classified, and checked against
actual semantic changes; unsupported portions are reported explicitly. Creation
results include a usable `backupId` for `restore_project` as well as the existing
backup path. No arbitrary editor input is part of this workflow.

- Web Blank, Interactive, Audio Visualizer, Clock, Night, and image-based Web
  projects support background text/settings edits, validation, and restoration.
- Empty native 2D/3D Scene templates support creation and confirmed top-level
  settings. Native images, models, particles, effects, and unconfirmed V5 objects
  remain schema-gated and may require the editor.
- Video supports bounded header inspection. Application projects are read-only;
  their executables are never run.

Headless previews deliver the active project's declared properties to its host
callback and report observed settings when the bundled debug hook is available.
Disabled parallax is checked for absence of motion. Screenshots capture authored
defaults before temporary pointer/property/audio probes. An ignored setting fails
the preview instead of silently passing with JavaScript defaults. Audio and host
properties are simulated; browser previews do not establish Wallpaper Engine
runtime compatibility or native Scene rendering.

`tests/test_mcp_stdio.py::test_stdio_template_edit_preview_restore` checks eight
supported template/source variants through actual MCP stdio, including three
preview resolutions when Chromium is available, edit validation, immutable backups,
and byte-for-byte restoration. The remaining template catalog tests ensure that
editor-required options fail without creating a partial project.

## V1.4 reusable Web layer authoring

V1.4 adds six opt-in MCP tools for **Web** wallpapers. Existing projects and
the original 78 tools continue to work without adopting layer authoring.
These tools use local project files and headless previews; normal calls never
focus Wallpaper Engine or send desktop input.

1. Select an existing Web wallpaper with `work_on_project(project="...")` or
   create a disposable one with `create_web_project(project="...", title="...",
   template="blank")`.
2. Call `enable_web_layers(width=1920, height=1080, fit="contain")` once. This
   preserves existing HTML, installs `mcp_layers/{scene.json,scene_data.js,
   runtime.js,runtime.css}`, and creates a pre-edit backup. Use `cover` for
   intentional edge cropping. The `safeArea` canvas property contains four
   pixel offsets `[top,right,bottom,left]` in the viewport.
3. Call `inspect_web_layers()` to retrieve the scene and SHA-256 checksum.
   The `scene.json` file is the reusable, editable configuration: it contains
   canvas properties and an ordered `layers` array. `scene_data.js` is generated
   from the same scene and must stay consistent with it.
4. Use `import_web_layer_asset(source_path="C:/.../overlay.png")` to copy a
   validated transparent PNG, or a restricted static SVG, into the wallpaper's
   `mcp_layers/assets/` directory. Use its returned relative `source` in an
   image (`type="image"`) or SVG (`type="svg"`) layer. To replace an existing
   asset under the same name, provide the previously inspected asset
   `expected_sha256`. Source files outside the wallpaper are not modified.
5. Use `edit_web_layers(operations=[...], expected_sha256="...")` for an atomic
   scene update. Operations are `add` (with `layer` and optional `index`),
   `remove`, `move` (with `index`), `visibility` (with boolean `visible`),
   `replace` (with imported asset `source`), `update` (with `changes`), and
   `canvas` (with canvas `changes`). Existing layer IDs remain stable.
6. Use `preview_web_layers(timestamps_ms=[0,500,1000],
   viewports=[[1920,1080],[2560,1080]], reduced_motion=False)` to capture
   time-specific frames offline. Optionally provide `reference_frames` as a
   map from keys such as `1920x1080@500` to PNGs inside the project or MCP
   backup root. It reports mean absolute RGB channel difference (0..255),
   changed bounds, missing assets, page errors, and per-frame diagnostics.
   Captures go to an MCP-managed backup directory; they are not published.
7. Use `restore_web_layer_checkpoint(backup_id="...")` to restore a saved
   layer edit including managed PNG/SVG binaries, leaving unrelated project
   binaries untouched. Every mutation creates its own safety checkpoint.

Layer types are `image`, `svg`, `text`, `shape` (rectangle, ellipse or line),
and `connector` (line between two named layers). Layers support `x`, `y`,
`width`, `height`, `scale`, `rotation`, `opacity`, `visible`, and normalized
`anchor=[0.5,0.5]`; `parentId` inherits a linked transform, and the array
order determines draw order. Text supports `fontFamily`, `fontSize`,
`fontWeight`, `color`, and optional `dynamicText={"values":[...],
"intervalMs":20000}` with shuffled, nonrepeating cycles.

Animation uses per-layer `keyframes=[{"atMs":0,"opacity":0,"reveal":0},
{"atMs":1000,"opacity":1,"reveal":1,"ease":"easeInOut"}]`. Supported
interpolated properties are position (`x`,`y`), `scale`, `rotation`,
`opacity`, and horizontal `reveal`. Easing may be `linear`, `easeIn`,
`easeOut`, `easeInOut`, or `step`. Set `loop=true` for repetition; otherwise
the final keyframe is held. The runtime honors reduced motion and optional
`motion` / `reducedmotion` Wallpaper Engine user-property signals, pauses
animation and dynamic text while the document is hidden, and exposes bounded
frame pacing, asset loading, and timer diagnostics during browser QA.

**Scope and limits:** This is Web-layer composition, not native Wallpaper
Engine Scene image/model/particle serialization. Layer scenes support at most
128 layers, 64 keyframes per layer, and 20 MB per imported asset. Browser
preview dimensions and capture counts are bounded. The SVG importer accepts
static allowlisted elements and rejects scripting/external references. Live
Wallpaper Engine playback, GPU timing, and native suspension behavior must
still be checked manually; Chromium QA cannot certify them. Layer presets,
quotes, and artwork remain in each project's own configuration and assets.

Focused validation: `.venv\\Scripts\\python.exe -m pytest -q
tests/test_layer_authoring.py tests/test_mcp_stdio.py`. Full validation:
`.venv\\Scripts\\python.exe -m pytest -q tests`.

## V1.4.0 final verification — 2026-11-22

- Full serial regression: **299 passed, 1 skipped, 0 failed** (300 tests),
  158.89 seconds, exit code `0`. The single skip is
  `test_web_template_rejects_symlink_before_writes`: Windows did not permit
  creating the file symlink without elevated privileges.
- Windows junction fallback: **2 passed**. The core project-file escape test
  and managed layer-asset import/restore test were run with `os.symlink`
  deliberately unavailable, forcing `mklink /J`. Both rejected the junction;
  the external sentinel remained unchanged.
- Fresh stdio client: **84 unique tools** enumerated. `get_server_info()`
  reported version `1.4.0`, tool count `84`, and manifest SHA-256
  `84abc75a16134d5cce40ade47edb5a7c142a6918ab759de24482b80c264e90c5`.
  The six layer tools completed create, enable, inspect, PNG import, image-layer
  edit, preview, checkpoint restore, and post-restore inspection in one session.
- PNG rendering: **PASS** at 640×480. The captured PNG decoded successfully,
  the expected red image layer appeared at the center pixel, and the browser
  reported no page errors or missing assets. Evidence is saved at
  `logs/v14_layer_preview_20261122.png` and
  `logs/v14_stdio_audit_20261122.json`.
- Connected MCP: the active connection reports `1.4.0`, 84 tools, PID `18516`,
  and `sourceStatus.changedSinceStartup=false`. No supported reload action was
  exposed. This connection is already on V1.4; if another Codex process still
  reports V1.2.0, fully restart Codex to refresh its cached MCP process and
  registry. No registration was reinstalled or duplicated.

Regression logs and exit codes are saved under `logs/v14_*_20261122.*`.
These checks validate the source and headless Chromium workflow; they do not
certify live Wallpaper Engine playback, native Scene rendering, or GPU timing.

## Background editor accessibility

Editor-only discovery now has a semantic Windows UI Automation backend. The high-level
editor mutation path does not move the physical mouse or send global keyboard input.
On 2.9.50, UI Automation actions can bring the verified editor window to the
foreground; `invoke_editor_action`, `save_active_project_editor`, and
`create_builtin_primitive` permit this only for the same attested editor.
`invoke_editor_action` reports `foregroundChanged` and `editorActivated`; the older
tools keep their existing return fields and report `foregroundChanged`.

- `inspect_editor_accessibility` inspects only the exact attested active-project editor
  HWND and reports exposed names, control types, runtime IDs, process IDs, ancestor
  context, and supported `InvokePattern`, `SelectionItemPattern`,
  `ExpandCollapsePattern`, and `ValuePattern` capabilities.
- `get_editor_action_catalog` discovers all semantic actions exposed by the current
  editor UI, including File/Edit/View/Workshop/Help menu items and dialog controls.
  Each action has a stable ID, enabled state, supported patterns, and risk metadata.
- `invoke_editor_action(action_id, value=null, confirm=false)` invokes one catalog
  action through semantic UI Automation without physical mouse or global keyboard input.
  UI Automation can activate the verified editor window and reports that in the result.
  Actions that can discard, delete, open external content, or change the desktop require
  `confirm=true`. It can set `ValuePattern` fields when `value` is provided.
- `get_background_editor_capabilities` reports whether Add Asset, Point Light/Light,
  File/Save, Layers, Properties, and project evidence are semantically available.
- `get_editor_bridge_capabilities` reports the V0.7 read-only static boundary for the
  host-injected `editorObject`. Current classification is `INTERNAL_ONLY` with status
  `internal_bridge_only`; no external native transport is exposed unless a directly
  confirmed contract is found.
- `get_scene_serialization_research` performs V0.8 read-only shipped-resource research.
  It records source hashes and exact provenance for the load/save/Add Light boundary and
  returns `v5_point_light_still_unconfirmed` until direct V5 evidence or explicit shipped
  migration/serializer code proves the schema.
- `scan_workshop_schema_corpus` performs V0.9 read-only mining of installed Workshop
  `scene.pkg` archives. The built-in PKGV parser validates all archive paths and bounds,
  extracts only `scene.json` into MCP-owned cache storage, groups exact structural
  signatures, and never writes to Workshop content or invokes Wallpaper Engine.
- `scan_public_schema_corpus` performs V0.10 background-only public evidence mining.
  Direct HTTPS `scene.json` and `scene.pkg` sources are cached under MCP-owned storage,
  public PKGV packages pass through the existing hardened parser, scene hashes are
  deduplicated, and parser/test/document evidence is excluded from schema promotion.
- V0.11 adds `refresh_schema_evidence`, which rescans shipped scenes, installed
  Workshop packages, and the already-approved public cache without network or editor
  access. Evidence is hash-deduplicated and persisted so later refreshes report only
  newly observed scene hashes/signatures. `get_operation_capabilities` now exposes
  schema evidence status, MCP/registry/corpus versions, detected Wallpaper Engine
  version, corpus hash, and last refresh time.
- V0.11 schema states are `CONFIRMED_WRITABLE`, `CONFIRMED_READ_ONLY`,
  `SINGLE_EXAMPLE`, `SUPPORTING_EVIDENCE`, and `UNKNOWN`. The direct V5
  thunderbolt particle fixture is registered as inspection-only
  `CONFIRMED_READ_ONLY`; creation/property/transform/deletion remain rejected.
- `inspect_scene_settings`, `inspect_project_dependencies`,
  `semantic_project_diff`, and `explain_unsupported_operation` expand
  background-only inspection without inferring unknown serialization.
- `create_builtin_primitive("point_light")` uses only semantic UIA actions. It
  revalidates the attested HWND/PID/process/project/mainFile immediately before the
  single creation action. Other unconfirmed editor primitives fail closed.
- `save_active_project_editor()` invokes a unique semantic Save control directly, or
  semantically expands File and invokes Save. It never sends Ctrl+S.

Every semantic action verifies the Wallpaper Engine process identity and fails closed
if the target is missing/ambiguous, the attested project changes, or foreground
ownership changes. There is no automatic fallback from these high-level calls to the
legacy focus/mouse/keyboard bridge.

The existing coordinate/focus tools remain available only as explicit compatibility
and diagnostic operations.

## Autonomous application API

WallpaperEngineMCP now exposes an additive high-level API so callers do not need to manage project paths, active-project state, backup paths, editor HWND/PID values, or multi-step preparation flows themselves.

Preferred tools:

- `work_on_project(query, open_editor=false)` — uniquely find an editable project, select it, capture a SHA-256 baseline, inspect it, validate it, create a backup, and return one ready-to-work result. A request such as `Work on gpt` maps to this workflow without hardcoding `gpt` in the server.
- `get_workspace()` — return active project metadata, validation, diff, recent backup IDs, and current editor-attestation state.
- `explore_project(relative_path?, query?, max_results=50)` — inventory the active project and optionally read one allowlisted UTF-8 file and/or search verified text files.
- `edit_project(edits)` — apply explicit allowlisted UTF-8 text edits only. It preflights paths/types/race hashes, creates a pre-edit backup, uses atomic file replacement, validates the project, reports the diff, and rolls back if structural validation fails. It does not infer or rewrite unknown Wallpaper Engine serialization.
- `restore_project(backup_id)` — restore allowlisted text files from an MCP backup using a safe backup identifier. Compiled shaders, executables, DLLs, packages, and unknown binary files are never overwritten or deleted by restore.
- `open_project_editor()` — ensure the selected project is open through the existing verified Wallpaper Engine editor workflow and fresh editor-session attestation.

All V0.2.4 tools remain available as compatibility/diagnostic APIs. No working tool was removed in this migration. A later breaking version can retire low-level tools only after the high-level equivalents have matching test and live evidence.

### Trust boundary

- Reads may use verified Wallpaper Engine installation/reference data, editable Wallpaper Engine project directories, and Workshop wallpaper data.
- MCP-owned writes are confined to the configured `projects\myprojects` root.
- Active-project state, backups, UI action logs, and project text edits fail closed if redirected outside `myprojects`.
- Project writes are extension-allowlisted UTF-8 text only. Compiled `.dxs`, executables, DLLs, packages, and unknown binaries remain protected.
- Project-relative paths, backup IDs, symlinks/junctions, and configured write roots are revalidated before mutation.
- Unknown Wallpaper Engine scene/object schemas remain unsupported rather than guessed.

## UI restriction model

The bridge verifies all of the following before targeting a window:

- the top-level window is visible;
- its class is `WPEUI`;
- its process is `wallpaperui.exe`;
- the executable path is inside the configured Wallpaper Engine installation;
- its title matches the observed Wallpaper Engine UI title family;
- client dimensions are positive.

Mouse tools accept client-relative integer coordinates only. Bounds are checked against the current client area, then window identity and foreground ownership are re-verified immediately before input. No MCP tool accepts absolute desktop coordinates, arbitrary HWNDs, process names, executable paths, or shell commands.

Keyboard input and allowlisted key/hotkey tools require the verified Wallpaper Engine window to own foreground focus. Typed text contents are not written to the UI action log.

Allowed `hotkey_editor` values are:

- `Ctrl+S`
- `Ctrl+Z`
- `Ctrl+Y`
- `Ctrl+C`
- `Ctrl+V`
- `Escape`
- `Enter`
- `Delete`

`launch_wallpaper_engine` uses only the configured Wallpaper Engine installation and a fixed locally verified invocation: `wallpaper64.exe -window editor`. Callers cannot provide an executable or arguments.

## Screenshots

Screenshot capture uses Win32 `PrintWindow` with client-only/full-content flags and converts the verified client bitmap to PNG with Pillow. The returned PNG dimensions must exactly match the verified client width and height or the capture is rejected.

## Logging

UI actions are JSONL records under:

`logs/ui_actions.jsonl`

Records include timestamp, tool, Wallpaper Engine window title, relative coordinates when applicable, success/failure, and verification result. Typed text contents are never logged by default.

## Dependencies

- `mcp==1.30.0`
- `pytest==9.1.1`
- `pywin32==312`
- `Pillow==12.3.0`

## Test

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Current additive application-layer suite: **107 passed**.

Tests mock window discovery and input. They do not send mouse or keyboard actions to unrelated applications.

