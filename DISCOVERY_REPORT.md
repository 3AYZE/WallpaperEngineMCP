# Discovery Report — V0.2

## Experiment project

Original project:

`<myprojects>\gpt`

Disposable experiment copy:

`<myprojects>\gpt_mcp_lab`

Before discovery, `gpt` validated successfully. A fresh MCP backup was created at:

`<myprojects>\WallpaperEngineMCP\backups\gpt\20261002-005906`

The initial lab copy contained the same 8 relative files as `gpt`; SHA-256 comparison reported zero differences. All discovery was scoped to the lab copy. No Wallpaper Editor mutation was performed because Windows computer-control tools were not available in the active runtime.

## 3D OBJECT STRUCTURE

**OBJECT TYPE:** Generic serialized entry in `scene.objects`  
**EDITOR ACTION:** None; editor automation unavailable  
**FILES CHANGED:** None in `gpt_mcp_lab`  
**BEFORE STRUCTURE:** `objects: []`  
**AFTER STRUCTURE:** unchanged  
**FIELDS ADDED:** none  
**REFERENCES CREATED:** none  
**REQUIRED FIELDS:** UNKNOWN for inner objects  
**OPTIONAL FIELDS:** UNKNOWN  
**UNKNOWN FIELDS:** all inner object fields  
**VALIDATION RESULT:** PASS for the unchanged lab project  
**CONFIDENCE:** CONFIRMED only that `scene.objects` is an array container; UNKNOWN for inner object schema

V0.2 therefore exposes `list_objects` and `inspect_object` as raw read-only inspection. It intentionally returns `kind: unknown` for dictionary entries rather than inferring type from field names.

## MODEL STRUCTURE

**OBJECT TYPE:** UNKNOWN  
**EDITOR ACTION:** Not performed  
**FILES CHANGED:** None  
**BEFORE STRUCTURE:** no model object present  
**AFTER STRUCTURE:** unchanged  
**FIELDS ADDED:** none  
**REFERENCES CREATED:** none  
**REQUIRED FIELDS:** UNKNOWN  
**OPTIONAL FIELDS:** UNKNOWN  
**UNKNOWN FIELDS:** all  
**VALIDATION RESULT:** N/A  
**CONFIDENCE:** UNKNOWN

`list_models` / `inspect_model` are not implemented.

## LIGHT STRUCTURE

No serialized light was produced in a controlled editor action. Structure, transform, color, intensity, range, and required/optional properties remain UNKNOWN. `list_lights` / `inspect_light` are not implemented.

**CONFIDENCE:** UNKNOWN

## CAMERA STRUCTURE

**OBJECT TYPE:** scene-level camera configuration  
**EDITOR ACTION:** none required; present in the editor-created base project  
**FILES CHANGED:** none  
**BEFORE STRUCTURE:** `scene.camera` exists  
**AFTER STRUCTURE:** unchanged  
**FIELDS ADDED:** none  
**REFERENCES CREATED:** none  
**REQUIRED FIELDS OBSERVED:** `center`, `eye`, `up`  
**OPTIONAL FIELDS:** UNKNOWN  
**UNKNOWN FIELDS:** whether additional camera-object fields exist  
**VALIDATION RESULT:** PASS  
**CONFIDENCE:** CONFIRMED for the scene-level camera

Observed serialization:

```json
{
  "camera": {
    "center": "0.00000 0.00000 0.00000",
    "eye": "2.00000 2.00000 2.00000",
    "up": "0.00000 1.00000 0.00000"
  }
}
```

No evidence confirms a camera object inside `scene.objects`. V0.2 adds `list_cameras` and `inspect_camera` only for `scene.camera`.

## MATERIAL STRUCTURE

No editor-generated material structure was captured. The base project contains six compiled `.dxs` shader blobs; they remain opaque and read-only. No material file/reference schema is inferred.

**CONFIDENCE:** UNKNOWN

`list_materials` / `inspect_material` are not implemented.

## PARTICLE STRUCTURE

No controlled particle-system serialization was captured.

**CONFIDENCE:** UNKNOWN

`list_particle_systems` / `inspect_particle_system` are not implemented.

## EFFECT STRUCTURE

No controlled effect serialization was captured.

**CONFIDENCE:** UNKNOWN

`list_effects` / `inspect_effect` are not implemented.

## SCENESCRIPT STRUCTURE

No SceneScript binding was created in the editor, so binding metadata, object/property references, generated identifiers, and scene references remain UNKNOWN.

The official local API definition was found at:

`<install_root>\ui\dist\monaco\autocomplete\lib.sceneScript.d.ts`

It is 66,051 bytes. V0.2 adds `get_scenescript_reference`, which reads only this fixed definition source and accepts no caller-supplied path. Tests use an exact copied fixture of the definition.

**CONFIDENCE:** CONFIRMED for the official API reference location/content source; UNKNOWN for serialized SceneScript bindings

`list_scenescripts`, `read_scenescript`, and `inspect_scenescript_binding` are not implemented.

## Binary/read-only structures

The six `.dxs` files are compiled shader blobs. They are inventoried as `binary_read_only`, rejected by `read_project_file`, and only copied byte-for-byte by backup operations. They are never parsed or edited.

## Security checks

Confirmed by tests:

- binary `.dxs` rejection;
- `..` traversal rejection;
- resolved-path escape rejection through a Windows symlink/junction/reparse path;
- immediate-child project restriction;
- missing scene reference rejection;
- malformed scene object entries handled without type inference;
- unknown object fields remain unclassified;
- empty-scene handling;
- backup preserves source bytes;
- no arbitrary shell MCP tool;
- no arbitrary filesystem MCP tool;
- `get_scenescript_reference` accepts no path parameter.

## New MCP tools

- `list_objects`
- `inspect_object`
- `list_cameras`
- `inspect_camera`
- `get_scenescript_reference`

No write tools were added.

## Test results

V0.1 baseline before changes: **9 passed**.

V0.2 final suite: **16 passed**.

The stdio integration test verifies the exact exported tool set and successfully calls `inspect_scene`, `inspect_camera`, and `get_scenescript_reference` against copied fixtures.

## Unsupported / blocked discovery

Windows computer-control/editor automation was not available in the active tool runtime. Per the discovery rules, no Wallpaper Editor actions were guessed or replaced with hand-authored scene JSON.

Still UNKNOWN:

- model object serialization;
- light object serialization;
- camera objects beyond top-level `scene.camera`;
- material/reference serialization;
- particle systems;
- visual effects;
- SceneScript binding serialization.

## Next step

Repeat the lab workflow in a session with reliable Windows computer control. For each structure, perform one Wallpaper Editor action, save, semantic-diff the entire lab project, validate, and only then add the matching specialized read tools and copied fixtures.
