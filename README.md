# WallpaperEngineMCP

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

The current source reports version **1.4.0** with **84 tools**. Use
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

## V1.1 multi-format template support

The high-level `list_wallpaper_templates(goal=None)` tool lists **11 template options**
and recommends a format from a natural-language goal. `create_wallpaper_from_template`
creates a new, isolated wallpaper project only for verified background-supported
formats, then validates, backs up, establishes its SHA-256 baseline, and selects
it. These tools extend the existing V1.0 API; no prior tools were removed.

| Template | Background create | Preview | Notes |
| --- | --- | --- | --- |
| 2D Blank | Yes | Editor required | Empty orthographic Scene scaffold derived from shipped GIF template; source omits a scene version. |
| 2D Image Animation | Editor required | Editor required | Native image/texture import not verified. |
| 2D Parallax | Editor required | Editor required | Layer serialization unverified. |
| 2D Particle Effects | Editor required | Editor required | Native particle serialization unverified. |
| 3D Blank | Yes | Editor required | Exact empty V5 3D Scene scaffold from a disposable verified sample. |
| 3D Model Showcase | Editor required | Editor required | Native V5 model import schema unverified. |
| Web Blank | Yes | Headless browser | Offline HTML/CSS/JS scaffold. |
| Web Interactive | Yes | Headless browser | Configurable effects, animation and pointer parallax. |
| Web Audio Visualizer | Yes | Headless browser | Local interactive visualizer with Wallpaper Engine audio-listener callback. |
| Web Clock | Yes | Headless browser | Responsive animated clock with configurable properties. |
| Video Wallpaper | Editor required | Editor required | MP4/M4V/MOV header inspection available for existing projects; native import unverified. |

`inspect_project` and `validate_project` identify Web, verified empty 2D/3D
Scene, Video and Application projects. Video header inspection reads duration,
resolution, frame rate and codec FourCC when present, but does not certify
codec compatibility, playback or loop behavior. Application projects support
read-only inventory/validation: executables are never run. Native Scene object
creation/editing remains evidence-gated; unsupported V5 objects are not
fabricated. Existing supported metadata, SceneScript and Web editing tools
remain available through their established transactions.

All creation is background-only under the confined editable-project root. Native
scene templates are copied from verified sources without modifying originals.
Browser previews run at 1920x1080 and 2560x1080 with simulated Wallpaper Engine
callbacks; they verify browser behavior, not Wallpaper Engine runtime compatibility.
No editor, focus, mouse, keyboard, or desktop UI automation is invoked.

Run `.venv\\Scripts\\python.exe -m pytest -q tests/test_template_catalog.py`
for template/format verification or `.venv\\Scripts\\python.exe -m pytest -q`
for the complete regression suite. A local stdio handshake proves source-side
registration; Codex must reconnect its live MCP session to load the two added
tools (source count **76** versus the previous live V1.0 count **74**).

## V1.0 Web wallpapers and connection diagnostics

The existing high-level Scene project APIs remain intact. Version 1.0 adds five
MCP tools:

- `get_server_info()` reports the current server version, health, process/startup
  state, background mode, transport, and SHA-256 tool-manifest hash. The manifest
  is calculated from the actual FastMCP registration. Startup errors and diagnostics
  go to stderr; stdout is reserved for MCP stdio JSON-RPC traffic.
- `create_web_project(project, title, template="night")` creates a new project
  under the confined `myprojects` root. It validates and backs up the project,
  then selects it. The destination must not exist.
- `inspect_web_project()` validates the active Web wallpaper's metadata,
  user properties, and local HTML/CSS/JS asset references.
- `edit_web_project(edits)` applies bounded HTML/CSS/JS/JSON/text edits through
  the existing atomic write, backup, SHA-256 race-check, validation, and
  rollback transaction. Web `project.json` edits are restricted to title,
  description, and general settings.
- `preview_web_project()` renders the selected Web project in headless Chromium
  at 1920x1080 (16:9) and 2560x1080 (21:9). It reports browser exceptions,
  console errors, failed requests, missing images, overflow, and, when exposed
  by the bundled template, animation, parallax, properties, and mocked audio
  callbacks. Screenshots are written to MCP-owned backup storage under
  `web_previews/<project>/<unique-id>/`, outside the wallpaper project.

The `night` template contains procedural stars, particle animation, mouse
parallax, configurable glow/particles, and audio reaction support. `blank` is a
minimal HTML/CSS/JS starting point. Both work offline with local dependencies.
The preview blocks outside-project/network resource requests, page WebSockets,
and service workers. All previews are browser smoke tests; the audio and
Wallpaper Engine user-property host behaviors are simulated and do not prove
compatibility inside Wallpaper Engine. Report performance only when measured.

Use the pinned Python virtual environment (`.venv\\Scripts\\python.exe` on
Windows) and `pip install -r requirements.txt` when provisioning dependencies.
Playwright also needs an installed Microsoft Edge or Google Chrome executable
(or an explicitly provisioned supported Chromium runtime). No editor, desktop
focus, physical mouse, or global keyboard input is required.

To verify a live stdio MCP connection and tool manifest, run
`.venv\\Scripts\\python.exe -m pytest -q tests/test_mcp_stdio.py`.
For the complete regression suite, run
`.venv\\Scripts\\python.exe -m pytest -q`.
If Codex still shows older tools, restart/reconnect the configured MCP server;
a successful subprocess handshake alone does not update an already-running
client's cached tool registry. The existing Codex configuration is preserved.

Scene V5 object creation remains restricted to proven serialization schemas.
Attaching newly authored SceneScript sources to unconfirmed scene structures
still requires explicit editor interaction. Web wallpaper preview does not
alter or save live Wallpaper Engine projects.

## V0.13 goal-driven background workflow

V0.13 adds pre-change impact and risk analysis to the V0.12 planner. Plans now report
affected files/systems, existing similar SceneScripts, project-local references,
performance findings, unsupported/editor-required portions, and the expected semantic
diff. Risk is classified as `LOW`, `MEDIUM`, or `HIGH`; `HIGH` plans are review-only
and `apply_project_plan` refuses to auto-apply them.

After a supported plan writes, the MCP compares the actual file footprint and semantic
JSON/text changes against the plan, verifies protected files are unchanged, checks that
existing references remain valid and no new broken reference-looking paths appeared,
revalidates new SceneScript source/API/performance checks, and validates the project.
Unexpected impact triggers rollback and returns `PLAN_DEVIATION`.

The workflow remains background-only. V0.13 does not expand any unsupported scene
schema and does not invoke editor/UI automation.

## V0.12 foundation

Normal work can now be expressed as a project plus a goal:

- `work_on_project(project, goal=None)` keeps the existing preparation workflow when
  no goal is supplied. With a goal, it inspects the selected project, builds a
  capability-classified plan, applies every confirmed background operation, validates,
  and returns `COMPLETE`, `PARTIAL`, or `BLOCKED`.
- `plan_project_changes(goal)` creates a non-mutating plan tied to the complete
  project SHA manifest. Every operation is classified as `BACKGROUND_SUPPORTED`,
  `READ_ONLY`, `EDITOR_REQUIRED`, or `UNSUPPORTED_SCHEMA`, with dependencies,
  blockers, and expected changed files.
- `apply_project_plan(plan_id)` rejects stale project baselines, rechecks operation
  capabilities, stages supported mutations in dependency order, and uses one existing
  atomic backup/write/validation/rollback transaction where practical.

The goal workflow never invokes editor/UI automation or automatically falls back to
focus, mouse, keyboard, or UIA. Unsupported and editor-required operations are returned
as explicit non-executed results rather than being silently skipped.

Current background authoring includes project-title metadata, existing
`scene.general` leaf fields with preserved types, confirmed V3 Point Lights,
SceneScript source files, and exact UTF-8 `.txt`/`.md` assets under
`assets/text/`. Camera writes and
SceneScript property attachment remain blocked until their serialization passes the
evidence policy.

SceneScript source is checked against the official local `lib.sceneScript.d.ts`.
Unknown `engine`, `thisScene`, or `thisLayer` members are rejected. The validator
also flags obvious per-frame allocations and rejects API calls explicitly forbidden
inside `update()`.

## Background editor accessibility

Editor-only discovery now has a semantic Windows UI Automation backend. The high-level
editor mutation path does not focus Wallpaper Engine, move the physical mouse, or send
global keyboard input.

- `inspect_editor_accessibility` inspects only the exact attested active-project editor
  HWND and reports exposed names, control types, runtime IDs, process IDs, ancestor
  context, and supported `InvokePattern`, `SelectionItemPattern`,
  `ExpandCollapsePattern`, and `ValuePattern` capabilities.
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

## V0.2.4

V0.2.4 adds persistent active-project recovery and an idempotent `ensure_active_project_editor` workflow on top of the V0.2.3 session-routed editor controls. It remains a restricted Wallpaper Engine-only bridge, not a general desktop automation server.

### Project tools

- `list_projects`
- `find_project`
- `select_project`
- `get_active_project`
- `inspect_active_project`
- `read_active_project_file`
- `search_active_project`
- `diff_active_project`
- `backup_active_project`
- `validate_active_project`
- `open_active_project_in_editor`
- `ensure_active_project_editor`
- `get_active_editor_window`
- `inspect_active_editor_session`
- `capture_active_project_editor`
- `click_active_project_editor`
- `double_click_active_project_editor`
- `press_active_project_editor_key`
- `hotkey_active_project_editor`
- `inspect_project`
- `read_project_file`
- `inspect_scene`
- `list_objects`
- `inspect_object`
- `list_cameras`
- `inspect_camera`
- `get_scenescript_reference`
- `backup_project`
- `validate_project`

Projects are discovered from immediate child directories of the configured `myprojects` root that contain `project.json`. Discovery reads each `project.json` and reports the directory name, title, type, main file, version, metadata validity, and whether the project is selectable. `find_project` prefers an exact directory-name match, then an exact project-title match, then partial matches. Ambiguous matches fail closed.

`select_project` stores the verified selection in process memory and atomically persists only a versioned immediate-child project identifier (for example `gpt`) in the MCP-owned `state/active_project.json`. No absolute project path, HWND, PID, or editor attestation is persisted. On MCP startup the identifier is re-resolved under the configured `myprojects` root, `project.json` and the declared main file are revalidated, and a fresh SHA-256 baseline is captured. Missing, malformed, unsafe, or traversal state is cleared fail-closed.

`ensure_active_project_editor` first restores/requires the active project, then reuses a valid live editor attestation when possible. If the attested HWND/PID/process disappears or changes, only the editor attestation is invalidated; the active-project selection remains available for recovery. With no live session it uses the existing restricted launcher and exact-path project-opening workflow, verifies the declared main file plus Preview/Layers/Properties/project title, and creates a fresh in-memory editor attestation. It never saves or intentionally modifies the wallpaper. If foreground acquisition is required but cannot be completed safely, the recovery result is `manual_focus_required`.

`open_active_project_in_editor` verifies the selected card by the project metadata's declared main file immediately before the final Open action. After the editor workspace is verified, the MCP process records an in-memory attestation tying the exact active project to the verified editor HWND/PID/process path. Session-specific tools address only that recorded HWND and never enumerate other WPEUI windows. They revalidate project identity, HWND/PID/process identity, and the live Preview/Layers/Properties workspace before use. Capture does not require foreground ownership. Session-specific mouse/key/hotkey input requires the attested HWND to already own foreground focus; otherwise it fails closed with `manual_focus_required` and does not attempt to focus the window. Changing the active project, replacing the editor window, or losing the verified workspace invalidates the session.

Safe text reading/search is extension-allowlisted and remains size-limited. Compiled `.dxs` and all unverified/unknown binary files remain opaque and are never edited by these tools.

### Restricted UI tools

- `get_editor_window`
- `launch_wallpaper_engine`
- `focus_editor`
- `capture_editor`
- `click_editor`
- `double_click_editor`
- `type_editor`
- `press_editor_key`
- `hotkey_editor`

Generic UI tools remain available for pre-session navigation. Once a project editor session is attested, prefer `get_active_editor_window`, `capture_active_project_editor`, `click_active_project_editor`, `double_click_active_project_editor`, `press_active_project_editor_key`, and `hotkey_active_project_editor`.

`capture_editor` returns a native MCP PNG image containing only the verified Wallpaper Engine client area.

Input-producing tools are disabled by default. Enable them only for an intentional UI-control session:

```text
WALLPAPER_ENGINE_UI_AUTOMATION_ENABLED=true
```

The default remains `false` when the variable is absent.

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

## Live V0.2.2 verification

A fresh isolated automation session successfully:

1. selected `gpt` through the active-project workflow;
2. distinguished duplicate visible project titles by the exact selected `scene.json` footer path;
3. opened the project only after a fresh pre-Open path recheck;
4. verified the 3D Preview, Layers, Properties, and project title in Wallpaper Engine 2.8.42;
5. confirmed scene version 5, object count 0, and project validation PASS;
6. confirmed the selection-time SHA-256 diff remained zero changes.

No Save action was sent during navigation. The six compiled `.dxs` files remain opaque read-only binaries.

## Live V0.2.4 recovery status

The real `gpt_mcp_lab` selection was persisted as the safe identifier `gpt_mcp_lab`, then restored successfully in a fresh Python process with a fresh 8-file SHA-256 baseline. Read-only verification reported zero project differences and no running verified Wallpaper Engine windows. The subsequent input-producing automatic relaunch/open check was blocked by the execution platform before the command ran, so no alternate focus/launch mechanism was attempted and the wallpaper remained untouched. Automated coverage verifies the relaunch/fresh-attestation recovery path.
