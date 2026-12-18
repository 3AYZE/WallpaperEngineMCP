from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image as PILImage

from wallpaper_engine import editor_workflow as workflow
from wallpaper_engine import ui_control as ui


ROOT = Path(__file__).resolve().parents[1]
VERIFIED_LIBRARY_CAPTURE = ROOT / "live_editor_capture_v021_verify.png"
_INSTALL_ROOT = ui.DEFAULT_INSTALL_ROOT
_MYPROJECTS_ROOT = _INSTALL_ROOT / "projects" / "myprojects"


def _png() -> bytes:
    image = PILImage.new("RGB", (1000, 700), (20, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class FakeDriver:
    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.events: list[tuple] = []
        self.png = _png()

    def automation_enabled(self) -> bool:
        self.events.append(("automation_enabled",))
        return self.enabled

    def capture(self, role: str) -> dict:
        self.events.append(("capture", role))
        return {"png": self.png}

    def focus(self, role: str) -> dict:
        self.events.append(("focus", role))
        return {"foreground": True, "role": role}

    def click(self, role: str, x: int, y: int) -> dict:
        self.events.append(("click", role, x, y))
        return {"success": True, "x": x, "y": y}


ACTIVE = {
    "name": "selected_project",
    "path": str(_MYPROJECTS_ROOT / "selected_project"),
    "projectJson": str(_MYPROJECTS_ROOT / "selected_project" / "project.json"),
    "title": "Selected Project",
    "type": "scene",
    "mainFile": "scene.json",
}
ACTIVE_MAIN = str(_MYPROJECTS_ROOT / "selected_project" / "scene.json")


def _window() -> dict:
    return {
        "clientWidth": 1000,
        "clientHeight": 700,
        "title": "Selected Project - Wallpaper Engine",
    }


def _element(
    *,
    name: str = "",
    automation_id: str = "",
    class_name: str = "",
    control_type: str = "ControlType.Text",
    value: str = "",
    card_id: str = "",
    left: float = 10,
    top: float = 10,
    width: float = 100,
    height: float = 30,
    enabled: bool = True,
    offscreen: bool = False,
    patterns: list[str] | None = None,
    runtime_id: list[int] | None = None,
    process_id: int = 202,
    has_modal_ancestor: bool = False,
    ancestor_names: list[str] | None = None,
    ancestor_classes: list[str] | None = None,
) -> dict:
    return {
        "name": name,
        "automationId": automation_id,
        "className": class_name,
        "controlType": control_type,
        "value": value,
        "cardId": card_id,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "enabled": enabled,
        "offscreen": offscreen,
        "patterns": list(patterns or []),
        "runtimeId": list(runtime_id or []),
        "processId": process_id,
        "hasModalAncestor": has_modal_ancestor,
        "ancestorNames": list(ancestor_names or []),
        "ancestorClasses": list(ancestor_classes or []),
    }


def test_mocked_navigation_captures_before_every_click_and_never_saves() -> None:
    driver = FakeDriver()
    states = [
        {"state": "library", "target": (120, 650)},
        {"state": "welcome", "target": (700, 300)},
        {"state": "project_candidate", "target": (300, 250)},
        {"state": "open_verified", "target": (900, 650), "visiblePath": ACTIVE_MAIN},
        {"state": "workspace", "activeProjectVisible": True},
    ]
    result = workflow._open_active_project_with_driver_for_tests(driver, ACTIVE, states)
    assert result["opened"] is True
    assert result["saved"] is False
    assert result["sceneModified"] is False
    assert [event[0] for event in driver.events] == [
        "automation_enabled",
        "capture", "focus", "click",
        "capture", "focus", "click",
        "capture", "focus", "click",
        "capture", "focus", "click",
    ]
    assert not any("double" in str(event[0]).casefold() for event in driver.events)


def test_disabled_automation_sends_no_ui_input() -> None:
    driver = FakeDriver(enabled=False)
    with pytest.raises(ui.AutomationDisabledError):
        workflow._open_active_project_with_driver_for_tests(driver, ACTIVE, [])
    assert driver.events == [("automation_enabled",)]


def test_mocked_ambiguous_target_fails_without_click() -> None:
    driver = FakeDriver()
    with pytest.raises(workflow.EditorWorkflowError, match="ambiguous"):
        workflow._open_active_project_with_driver_for_tests(
            driver, ACTIVE, [{"state": "library", "target": None}]
        )
    assert not any(event[0] == "click" for event in driver.events)


def test_visible_project_path_must_match_before_open() -> None:
    driver = FakeDriver()
    with pytest.raises(workflow.EditorWorkflowError, match="does not match"):
        workflow._open_active_project_with_driver_for_tests(
            driver,
            ACTIVE,
            [{
                "state": "open_verified",
                "target": (900, 650),
                "visiblePath": r"E:\wrong\project.json",
            }],
        )
    assert not any(event[0] == "click" for event in driver.events)


def test_workspace_requires_active_project_verification() -> None:
    driver = FakeDriver()
    with pytest.raises(workflow.EditorWorkflowError, match="active project is not verified"):
        workflow._open_active_project_with_driver_for_tests(
            driver, ACTIVE, [{"state": "workspace", "activeProjectVisible": False}]
        )


def test_role_classifier_accepts_only_exact_known_roles() -> None:
    editor = r'wallpaperui.exe -messagehandler WPEhandlerEditor -window editor'
    browser = r'wallpaperui.exe -messagehandler WPEhandlerBrowseWallpapers -window browsewallpapers'
    mixed = r'wallpaperui.exe -messagehandler WPEhandlerEditor -window browsewallpapers'
    assert workflow._classify_window_role(editor) == "editor"
    assert workflow._classify_window_role(browser) == "browser"
    assert workflow._classify_window_role(mixed) is None
    assert workflow._classify_window_role("wallpaperui.exe -window editor") is None


def test_focus_role_retries_if_foreground_is_stolen_after_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_window = object()
    focus_calls: list[object] = []
    foreground_checks = iter([False, True])

    monkeypatch.setattr(workflow.ui, "_require_automation", lambda tool: None)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: fake_window)
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        workflow.ui._BACKEND,
        "focus_window",
        lambda current: focus_calls.append(current) or True,
    )

    def reverify(info: object, role: str, *, require_foreground: bool):
        if require_foreground and not next(foreground_checks):
            raise ui.UIControlError("verified Wallpaper Engine window is not foreground")
        if require_foreground:
            return type(
                "Verified",
                (),
                {"public": lambda self: {"foreground": True}},
            )()
        return info

    monkeypatch.setattr(workflow, "_reverify_role", reverify)
    result = workflow._focus_role("browser")
    assert result == {"foreground": True, "role": "browser"}
    assert focus_calls == [fake_window, fake_window]


def test_focus_role_fails_closed_after_bounded_foreground_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_window = object()
    focus_calls: list[object] = []

    monkeypatch.setattr(workflow.ui, "_require_automation", lambda tool: None)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: fake_window)
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(
        workflow.ui._BACKEND,
        "focus_window",
        lambda current: focus_calls.append(current) or True,
    )

    def reverify(info: object, role: str, *, require_foreground: bool):
        if require_foreground:
            raise ui.UIControlError("verified Wallpaper Engine window is not foreground")
        return info

    monkeypatch.setattr(workflow, "_reverify_role", reverify)
    with pytest.raises(workflow.EditorWorkflowError, match="bounded retries"):
        workflow._focus_role("browser")
    assert focus_calls == [fake_window, fake_window, fake_window]


def test_click_role_allows_foreground_transfer_only_after_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_window = object()
    foreground_requirements: list[bool] = []
    clicks: list[tuple] = []

    monkeypatch.setattr(workflow.ui, "_require_automation", lambda tool: None)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: fake_window)
    monkeypatch.setattr(workflow.ui, "_require_coordinates", lambda current, x, y: (x, y))

    def reverify(info: object, role: str, *, require_foreground: bool):
        foreground_requirements.append(require_foreground)
        return info

    monkeypatch.setattr(workflow, "_reverify_role", reverify)
    monkeypatch.setattr(
        workflow.ui._BACKEND,
        "click",
        lambda current, x, y, button, double=False: clicks.append(
            (current, x, y, button, double)
        ),
    )

    result = workflow._click_role("browser", 142, 1068)
    assert result == {
        "success": True,
        "x": 142,
        "y": 1068,
        "role": "browser",
    }
    assert foreground_requirements == [True, True, False]
    assert clicks == [(fake_window, 142, 1068, "left", False)]


@pytest.mark.skipif(not VERIFIED_LIBRARY_CAPTURE.is_file(), reason="local editor capture not available")
def test_verified_library_capture_locates_wallpaper_editor_button() -> None:
    target = workflow._library_target(VERIFIED_LIBRARY_CAPTURE.read_bytes())
    assert 0 < target[0] < 400
    assert target[1] > 900


def test_project_picker_semantics_keep_duplicate_titles_separate() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(name="Open Wallpaper"),
            _element(
                name="Search",
                automation_id="WallpaperSearchFilter",
                control_type="ControlType.Edit",
                value="",
            ),
            _element(automation_id="wpimg0", control_type="ControlType.Group", left=100, top=100, width=220, height=180),
            _element(name="Selected Project", card_id="wpimg0", left=120, top=240),
            _element(automation_id="wpimg1", control_type="ControlType.Group", left=350, top=100, width=220, height=180),
            _element(name="Selected Project", card_id="wpimg1", left=370, top=240),
            _element(name="OK", control_type="ControlType.Button", left=800, top=640),
            _element(name="Cancel", control_type="ControlType.Button", left=900, top=640),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["state"] == "project_picker"
    assert [card["id"] for card in state["cards"]] == ["wpimg0", "wpimg1"]
    assert all("Selected Project" in card["texts"] for card in state["cards"])


def test_project_picker_2950_grid_cards_and_footer_path() -> None:
    snapshot = {
        "window": {
            "clientWidth": 1475,
            "clientHeight": 1101,
            "title": "Wallpaper UI",
        },
        "elements": [
            _element(name="Open Wallpaper", class_name="modal-title", left=46, top=56, width=1383, height=26),
            _element(
                name="Search",
                automation_id="WallpaperSearchFilter",
                control_type="ControlType.Edit",
                left=46,
                top=112,
                width=1173,
                height=34,
            ),
            _element(
                class_name="wallpaperBrowseInner wallpaperThumbnailGrid",
                control_type="ControlType.Group",
                left=47,
                top=162,
                width=1381,
                height=160,
            ),
            _element(name="Selected Project", left=390, top=297, width=138, height=13),
            _element(name=ACTIVE_MAIN, left=46, top=1019, width=500, height=13),
            _element(name="OK", class_name="btn btn-primary", control_type="ControlType.Hyperlink", left=1210, top=1019, width=101, height=26),
            _element(name="Cancel", class_name="btn btn-default", control_type="ControlType.Hyperlink", left=1319, top=1019, width=100, height=26),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["state"] == "project_picker"
    assert state["cards"] == [{"id": "grid-0", "center": (459, 303), "texts": ["Selected Project"]}]
    assert state["visiblePaths"] == [ACTIVE_MAIN]
    assert state["ok"] is not None


def test_welcome_2950_semantic_state() -> None:
    snapshot = {
        "window": {
            "clientWidth": 1475,
            "clientHeight": 1101,
            "title": "Wallpaper UI",
        },
        "elements": [
            _element(name="Welcome", left=34, top=7, width=80, height=16),
            _element(
                name="\uf15b Create Wallpaper Drop wallpaper file here Supported file types: .html",
                class_name="btn btn-primary editorWelcomeWallpaperNewBtn",
                control_type="ControlType.Hyperlink",
                left=40,
                top=200,
                width=300,
                height=100,
            ),
            _element(
                name="View all Projects",
                class_name="btn btn-default editorWelcomeWallpaperTemplateBtn",
                control_type="ControlType.Hyperlink",
                left=751,
                top=317,
                width=271,
                height=51,
            ),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["state"] == "welcome"
    assert state["viewAll"] is not None


def test_workspace_2950_web_editor_layout() -> None:
    snapshot = {
        "window": {
            "clientWidth": 1475,
            "clientHeight": 1101,
            "title": "Wallpaper UI",
        },
        "elements": [
            _element(
                class_name="WPEUIPreview",
                control_type="ControlType.Window",
                left=314,
                top=94,
                width=1149,
                height=995,
            ),
            _element(name="Selected Project - ", left=34, top=7, width=200, height=16),
            _element(name="Imported Files", left=37, top=70, width=90, height=17),
            _element(name="Preview", left=339, top=70, width=51, height=17),
            _element(
                name="\ue022 index.html",
                class_name="btn activeBackHighlight editorTreeViewSceneGraphBtn",
                control_type="ControlType.Hyperlink",
                left=37,
                top=100,
                width=100,
                height=20,
            ),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["state"] == "workspace"
    assert state["viewportVisible"] is True
    assert state["hierarchyVisible"] is True
    assert state["propertiesVisible"] is False
    assert state["webEditorLayout"] is True
    assert state["titleVisible"] is True


def test_wait_for_editor_state_tolerates_transient_previous_state(monkeypatch: pytest.MonkeyPatch) -> None:
    states = iter([
        {"state": "welcome"},
        {"state": "project_picker"},
    ])
    monkeypatch.setattr(
        workflow,
        "_capture_semantic_state",
        lambda active: ({}, next(states)),
    )
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    _, state = workflow._wait_for_editor_state(
        ACTIVE,
        {"project_picker"},
        transient={"welcome"},
    )
    assert state["state"] == "project_picker"


def test_project_picker_exposes_only_visible_footer_path() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(name="Open Wallpaper"),
            _element(automation_id="WallpaperSearchFilter", control_type="ControlType.Edit"),
            _element(
                name=ACTIVE_MAIN,
                class_name="ellipsis",
                left=300,
                top=650,
                width=420,
            ),
            _element(
                name=r"E:\hidden\project.json",
                class_name="ellipsis",
                offscreen=True,
            ),
            _element(name="OK", control_type="ControlType.Button", left=800, top=640),
            _element(name="Cancel", control_type="ControlType.Button", left=900, top=640),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["visiblePaths"] == [ACTIVE_MAIN]


def test_project_picker_accepts_classless_visible_footer_project_path() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(name="Open Wallpaper"),
            _element(automation_id="WallpaperSearchFilter", control_type="ControlType.Edit"),
            _element(
                name=ACTIVE_MAIN,
                class_name="",
                top=600,
                left=250,
                width=430,
            ),
            _element(name="OK", control_type="ControlType.Button", left=800, top=640),
            _element(name="Cancel", control_type="ControlType.Button", left=900, top=640),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["visiblePaths"] == [ACTIVE_MAIN]


def test_footer_path_verifier_rejects_nonfooter_and_outside_myprojects() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(
                name=ACTIVE_MAIN,
                class_name="",
                top=100,
                left=250,
                width=430,
            ),
            _element(
                name=r"E:\outside\scene.json",
                class_name="",
                top=600,
                left=250,
                width=430,
            ),
        ],
    }
    assert workflow._visible_footer_project_paths(snapshot) == []


def test_project_picker_nonempty_search_is_detected() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(name="Open Wallpaper"),
            _element(
                automation_id="WallpaperSearchFilter",
                control_type="ControlType.Edit",
                value="stale filter",
            ),
            _element(name="Cancel", control_type="ControlType.Button", left=900, top=640),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["state"] == "project_picker"
    assert state["searchValue"] == "stale filter"
    assert state["cancel"] is not None


def test_workspace_requires_viewport_hierarchy_and_properties() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(class_name="editorLayoutPreview", control_type="ControlType.Pane"),
            _element(class_name="editorSceneGraphRootContainer", control_type="ControlType.Pane"),
            _element(class_name="editorPropertyPaneRoot", control_type="ControlType.Pane"),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state == {
        "state": "workspace",
        "viewportVisible": True,
        "hierarchyVisible": True,
        "propertiesVisible": True,
        "titleVisible": True,
        "windowTitle": "Selected Project - Wallpaper Engine",
    }


def test_workspace_accepts_current_live_editor_layout_signals() -> None:
    snapshot = {
        "window": {
            "clientWidth": 1475,
            "clientHeight": 1100,
            "title": "Wallpaper UI",
        },
        "elements": [
            _element(
                automation_id="previewPlugin",
                class_name="previewEmbed",
                control_type="ControlType.Image",
                left=264,
                top=126,
                width=897,
                height=795,
            ),
            _element(name="Layers", left=37, top=102, width=43, height=17),
            _element(name="Properties", left=1198, top=102, width=65, height=17),
            _element(name="Selected Project - ", left=658, top=6, width=120, height=17),
        ],
    }
    state = workflow._semantic_state(snapshot, ACTIVE)
    assert state["state"] == "workspace"
    assert state["viewportVisible"] is True
    assert state["hierarchyVisible"] is True
    assert state["propertiesVisible"] is True
    assert state["titleVisible"] is True


def test_partial_workspace_is_ambiguous() -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(class_name="editorLayoutPreview", control_type="ControlType.Pane"),
            _element(class_name="editorSceneGraphRootContainer", control_type="ControlType.Pane"),
        ],
    }
    assert workflow._semantic_state(snapshot, ACTIVE)["state"] == "unknown"


def test_duplicate_title_resolution_opens_only_after_exact_path(monkeypatch: pytest.MonkeyPatch) -> None:
    state = {
        "state": "project_picker",
        "searchValue": "",
        "cards": [
            {"id": "wpimg0", "center": (200, 200), "texts": ["Selected Project"]},
            {"id": "wpimg1", "center": (500, 200), "texts": ["Selected Project"]},
        ],
        "visiblePaths": [],
        "ok": (900, 650),
        "cancel": (950, 650),
    }
    actions: list[dict] = []
    clicked: list[tuple[str, tuple[int, int]]] = []
    observations = iter([
        ({}, {**state, "visiblePaths": [r"E:\other\scene.json"]}),
        ({}, {**state, "visiblePaths": [ACTIVE_MAIN]}),
    ])
    monkeypatch.setattr(
        workflow,
        "_click_with_capture",
        lambda role, target, *, action_name, actions: (
            clicked.append((action_name, target)),
            actions.append({"target": action_name}),
        ),
    )
    monkeypatch.setattr(workflow, "_wait_for_editor_state", lambda active, allowed: next(observations))
    monkeypatch.setattr(
        workflow,
        "_click_verified_project_ok",
        lambda active, expected_path, actions: clicked.append(("Open verified active project", (900, 650))) or ACTIVE_MAIN,
    )
    matched = workflow._open_project_from_picker(ACTIVE, state, actions)
    assert workflow._normalize_path(matched) == workflow._normalize_path(ACTIVE_MAIN)
    assert clicked == [
        ("project candidate wpimg0", (200, 200)),
        ("project candidate wpimg1", (500, 200)),
        ("Open verified active project", (900, 650)),
    ]


def test_duplicate_title_resolution_fails_if_no_exact_path(monkeypatch: pytest.MonkeyPatch) -> None:
    state = {
        "state": "project_picker",
        "searchValue": "",
        "cards": [{"id": "wpimg0", "center": (200, 200), "texts": ["Selected Project"]}],
        "visiblePaths": [],
        "ok": (900, 650),
        "cancel": (950, 650),
    }
    monkeypatch.setattr(workflow, "_click_with_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        workflow,
        "_wait_for_editor_state",
        lambda active, allowed: ({}, {**state, "visiblePaths": [r"E:\other\scene.json"]}),
    )
    with pytest.raises(workflow.EditorWorkflowError, match="none visibly exposed"):
        workflow._open_project_from_picker(ACTIVE, state, [])


def test_verified_ok_fails_closed_if_selected_path_changes_before_click(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = {
        "window": _window(),
        "elements": [
            _element(name="Open Wallpaper"),
            _element(automation_id="WallpaperSearchFilter", control_type="ControlType.Edit"),
            _element(
                name=str(_MYPROJECTS_ROOT / "other_project" / "scene.json"),
                top=650,
                left=250,
                width=430,
            ),
            _element(name="OK", control_type="ControlType.Button", left=800, top=640),
            _element(name="Cancel", control_type="ControlType.Button", left=900, top=640),
        ],
    }
    clicks: list[tuple] = []
    monkeypatch.setattr(workflow, "_capture_role", lambda role: {"png": b"fresh"})
    monkeypatch.setattr(workflow, "_uia_snapshot", lambda role: snapshot)
    monkeypatch.setattr(workflow, "_focus_role", lambda role: {"foreground": True})
    monkeypatch.setattr(workflow, "_click_role", lambda *args: clicks.append(args))
    with pytest.raises(workflow.EditorWorkflowError, match="changed before"):
        workflow._click_verified_project_ok(ACTIVE, ACTIVE_MAIN, [])
    assert clicks == []


def test_candidate_without_visible_path_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    state = {
        "state": "project_picker",
        "searchValue": "",
        "cards": [{"id": "wpimg0", "center": (200, 200), "texts": ["Selected Project"]}],
        "visiblePaths": [],
        "ok": (900, 650),
        "cancel": (950, 650),
    }
    monkeypatch.setattr(workflow, "_click_with_capture", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        workflow,
        "_wait_for_editor_state",
        lambda active, allowed: ({}, {**state, "visiblePaths": []}),
    )
    with pytest.raises(workflow.EditorWorkflowError, match="none visibly exposed"):
        workflow._open_project_from_picker(ACTIVE, state, [])


def test_public_tool_requires_active_project(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        workflow.core,
        "get_active_project",
        lambda: {"selected": False, "reason": "no active project selected"},
    )
    with pytest.raises(workflow.EditorWorkflowError, match="no active project selected"):
        workflow.open_active_project_in_editor()


def test_open_active_project_restores_browser_before_library_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[object] = []
    monkeypatch.setattr(workflow.ui, "automation_enabled", lambda: True)
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: ACTIVE)
    monkeypatch.setattr(workflow, "_session_snapshot", lambda: None)
    monkeypatch.setattr(
        workflow,
        "_get_role_window",
        lambda role: {"found": False} if role == "editor" else {"found": True, "role": role},
    )
    monkeypatch.setattr(
        workflow,
        "_restore_role_window",
        lambda role: events.append(("restore", role)) or {"role": role, "restored": True},
    )
    monkeypatch.setattr(
        workflow,
        "_focus_role",
        lambda role: events.append(("focus", role)) or {"foreground": True, "role": role},
    )

    def stop_after_lookup():
        events.append("library_lookup")
        raise workflow.EditorWorkflowError("stop after library lookup")

    monkeypatch.setattr(workflow, "_wait_for_library_target", stop_after_lookup)
    with pytest.raises(workflow.EditorWorkflowError, match="stop after library lookup"):
        workflow.open_active_project_in_editor()
    assert events == [
        ("restore", "browser"),
        ("focus", "browser"),
        "library_lookup",
    ]


def test_restore_role_window_reports_minimized_browser_restored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Verified:
        def public(self) -> dict:
            return {"hwnd": 100, "pid": 200}

    fake_window = Verified()
    restored: list[object] = []

    def reverify(info: object, role: str, *, require_foreground: bool) -> object:
        return info

    monkeypatch.setattr(workflow.ui, "_require_automation", lambda tool: None)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: fake_window)
    monkeypatch.setattr(workflow, "_reverify_role", reverify)
    monkeypatch.setattr(
        workflow.ui,
        "restore_minimized_window",
        lambda info: restored.append(info) or True,
    )
    result = workflow._restore_role_window("browser")
    assert result == {"hwnd": 100, "pid": 200, "role": "browser", "restored": True}
    assert restored == [fake_window]


def test_browser_editor_target_uses_semantic_uia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        workflow,
        "_uia_snapshot",
        lambda role: {
            "window": {
                "clientWidth": 1475,
                "clientHeight": 1101,
                "title": "Wallpaper UI",
            },
            "elements": [
                _element(
                    name="Wallpaper Editor",
                    class_name="btn btn-primary",
                    control_type="ControlType.Hyperlink",
                    left=18,
                    top=950,
                    width=250,
                    height=26,
                )
            ],
        },
    )
    assert workflow._browser_editor_target() == (143, 963)


def test_library_target_prefers_semantic_browser_target(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workflow, "_capture_role", lambda role: {"png": b"frame"})
    monkeypatch.setattr(workflow, "_browser_editor_target", lambda: (143, 963))
    monkeypatch.setattr(
        workflow,
        "_library_target",
        lambda png: (_ for _ in ()).throw(AssertionError("pixel fallback must not run")),
    )
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    assert workflow._wait_for_library_target() == (143, 963)


def test_library_target_requires_two_stable_fresh_captures(monkeypatch: pytest.MonkeyPatch) -> None:
    captures = iter([{"png": b"one"}, {"png": b"two"}, {"png": b"three"}])
    targets = iter([None, (142, 1068), (142, 1068)])
    monkeypatch.setattr(workflow, "_capture_role", lambda role: next(captures))
    monkeypatch.setattr(workflow, "_browser_editor_target", lambda: None)
    monkeypatch.setattr(
        workflow,
        "_library_target",
        lambda png: (
            (_ for _ in ()).throw(workflow.EditorWorkflowError("loading"))
            if (value := next(targets)) is None
            else value
        ),
    )
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    assert workflow._wait_for_library_target() == (142, 1068)


def test_library_target_bounded_ambiguity_sends_no_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workflow, "_capture_role", lambda role: {"png": b"frame"})
    monkeypatch.setattr(workflow, "_browser_editor_target", lambda: None)
    monkeypatch.setattr(
        workflow,
        "_library_target",
        lambda png: (_ for _ in ()).throw(workflow.EditorWorkflowError("ambiguous frame")),
    )
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    with pytest.raises(workflow.EditorWorkflowError, match="bounded capture polling"):
        workflow._wait_for_library_target()


def test_verified_welcome_capture_locates_view_all_projects() -> None:
    png = (ROOT / "verified_window_6950238.png").read_bytes()
    target = workflow._welcome_target_from_png(png)
    assert target is not None
    assert 752 <= target[0] <= 1020
    assert 319 <= target[1] <= 366


def test_welcome_locator_rejects_blank_capture() -> None:
    image = PILImage.new("RGB", (1475, 1100), (34, 34, 34))
    assert workflow._locate_welcome_view_all(image) is None


def test_semantic_capture_uses_fresh_welcome_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    png = (ROOT / "verified_window_6950238.png").read_bytes()
    monkeypatch.setattr(
        workflow,
        "_capture_role",
        lambda role: {"png": png, "role": role, "clientWidth": 1475, "clientHeight": 1100},
    )
    monkeypatch.setattr(
        workflow,
        "_uia_snapshot",
        lambda role: {"window": _window(), "elements": []},
    )
    _, state = workflow._capture_semantic_state(ACTIVE)
    assert state["state"] == "welcome"
    assert state["evidence"] == "fresh_capture_verified_welcome_button_pair"


SESSION_EXE = str(_INSTALL_ROOT / "wallpaperui.exe")


def _session_window(
    *,
    hwnd: int = 101,
    pid: int = 202,
    foreground: bool = True,
) -> ui.EditorWindow:
    return ui.EditorWindow(
        hwnd=hwnd,
        pid=pid,
        title="Wallpaper UI",
        process_name="wallpaperui.exe",
        executable=SESSION_EXE,
        client_left=0,
        client_top=0,
        client_width=1475,
        client_height=1100,
        foreground=foreground,
    )


def _session_record(*, hwnd: int = 101, pid: int = 202) -> dict:
    return {
        "hwnd": hwnd,
        "pid": pid,
        "processName": "wallpaperui.exe",
        "executable": SESSION_EXE,
        "project": ACTIVE["name"],
        "projectPath": ACTIVE["path"],
        "mainFilePath": ACTIVE_MAIN,
        "visibleSelectedPath": ACTIVE_MAIN,
        "verifiedAt": 123.0,
    }


class SessionBackend:
    def __init__(
        self,
        windows: dict[int, ui.EditorWindow],
        *,
        foreground_hwnd: int = 101,
    ) -> None:
        self.windows = windows
        self.current_foreground = foreground_hwnd
        self.list_calls = 0
        self.described: list[int] = []
        self.captures: list[int] = []
        self.clicks: list[tuple] = []
        self.moves: list[tuple] = []
        self.keys: list[tuple] = []
        self.hotkeys: list[tuple] = []

    def list_allowed_windows(self) -> list[ui.EditorWindow]:
        self.list_calls += 1
        raise AssertionError("session-specific tools must not enumerate WPEUI windows")

    def describe_allowed_window(self, hwnd: int) -> ui.EditorWindow | None:
        self.described.append(hwnd)
        item = self.windows.get(hwnd)
        if item is None:
            return None
        return ui.EditorWindow(
            **{
                **item.__dict__,
                "foreground": hwnd == self.current_foreground,
            }
        )

    def foreground_hwnd(self) -> int:
        return self.current_foreground

    def capture_client_png(self, info: ui.EditorWindow) -> bytes:
        self.captures.append(info.hwnd)
        image = PILImage.new("RGB", (info.client_width, info.client_height), (20, 20, 20))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()

    def click(self, info: ui.EditorWindow, x: int, y: int, button: str, *, double: bool) -> None:
        self.clicks.append((info.hwnd, x, y, button, double))

    def move_cursor(self, info: ui.EditorWindow, x: int, y: int) -> None:
        self.moves.append((info.hwnd, x, y))

    def press_key(self, info: ui.EditorWindow, key: str) -> None:
        self.keys.append((info.hwnd, key))

    def hotkey(self, info: ui.EditorWindow, keys: tuple[str, ...]) -> None:
        self.hotkeys.append((info.hwnd, keys))


def _install_session_test_context(
    monkeypatch: pytest.MonkeyPatch,
    backend: SessionBackend,
    *,
    session: dict | None = None,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(workflow, "_EDITOR_SESSION", _session_record() if session is None else session)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(workflow, "_role_for_window", lambda info: "editor")
    monkeypatch.setattr(
        workflow,
        "_uia_snapshot_for_window",
        lambda info, role="editor": {"window": {**info.public(), "role": role}, "elements": []},
    )
    monkeypatch.setattr(
        workflow,
        "_semantic_state",
        lambda snapshot, active: {
            "state": "workspace",
            "titleVisible": True,
            "viewportVisible": True,
            "hierarchyVisible": True,
            "propertiesVisible": True,
            "windowTitle": "Wallpaper UI",
        },
    )
    monkeypatch.setattr(ui, "_append_action_log", lambda **kwargs: None)


def test_attested_session_uses_exact_hwnd_with_multiple_wallpaper_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend(
        {
            101: _session_window(hwnd=101, pid=202),
            303: _session_window(hwnd=303, pid=404),
        }
    )
    _install_session_test_context(monkeypatch, backend)
    result = workflow.get_active_editor_window()
    assert result["attested"] is True
    assert result["hwnd"] == 101
    assert result["pid"] == 202
    assert backend.list_calls == 0
    assert set(backend.described) == {101}


def test_attested_session_rejects_wrong_editor_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window(hwnd=101, pid=999)})
    _install_session_test_context(monkeypatch, backend)
    with pytest.raises(workflow.EditorWorkflowError, match="identity changed"):
        workflow.get_active_editor_window()
    assert workflow._session_snapshot() is None
    assert backend.list_calls == 0


def test_attested_session_rejects_changed_process_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wrong = ui.EditorWindow(
        **{
            **_session_window().__dict__,
            "executable": r"E:\other\wallpaperui.exe",
        }
    )
    backend = SessionBackend({101: wrong})
    _install_session_test_context(monkeypatch, backend)
    with pytest.raises(workflow.EditorWorkflowError, match="identity changed"):
        workflow.get_active_editor_window()
    assert workflow._session_snapshot() is None


@pytest.mark.parametrize(
    ("window_hwnd", "window_pid"),
    [(101, 999), (999, 202)],
)
def test_changed_pid_or_hwnd_invalidates_attestation(
    monkeypatch: pytest.MonkeyPatch,
    window_hwnd: int,
    window_pid: int,
) -> None:
    backend = SessionBackend({101: _session_window(hwnd=window_hwnd, pid=window_pid)})
    _install_session_test_context(monkeypatch, backend)
    with pytest.raises(workflow.EditorWorkflowError):
        workflow.get_active_editor_window()
    assert workflow._session_snapshot() is None


def test_attested_editor_session_clears_when_active_project_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    changed = {
        **ACTIVE,
        "name": "other_project",
        "path": str(_MYPROJECTS_ROOT / "other_project"),
        "mainFilePath": str(_MYPROJECTS_ROOT / "other_project" / "scene.json"),
    }
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: changed)
    monkeypatch.setattr(workflow, "_EDITOR_SESSION", _session_record())
    result = workflow.inspect_active_editor_session()
    assert result["attested"] is False
    assert "active project changed" in result["reason"]
    assert workflow._session_snapshot() is None


def test_foreground_false_returns_manual_focus_required_without_focus_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=0)
    _install_session_test_context(monkeypatch, backend)
    monkeypatch.setattr(ui, "automation_enabled", lambda: True)
    with pytest.raises(workflow.EditorWorkflowError, match="manual_focus_required"):
        workflow.click_active_project_editor(100, 100)
    assert backend.clicks == []
    assert workflow._session_snapshot() is not None


def test_foreground_true_permits_attested_click_key_and_hotkey(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    _install_session_test_context(monkeypatch, backend)
    monkeypatch.setattr(ui, "automation_enabled", lambda: True)
    click = workflow.click_active_project_editor(100, 120)
    double = workflow.double_click_active_project_editor(110, 130)
    key = workflow.press_active_project_editor_key("Escape")
    hotkey = workflow.hotkey_active_project_editor("Ctrl+C")
    assert click["success"] is True
    assert double["double"] is True
    assert key["key"] == "escape"
    assert hotkey["hotkey"] == "ctrl+c"
    assert backend.clicks == [
        (101, 100, 120, "left", False),
        (101, 110, 130, "left", True),
    ]
    assert backend.keys == [(101, "escape")]
    assert backend.hotkeys == [(101, ("ctrl", "c"))]
    assert backend.list_calls == 0


def test_capture_active_project_editor_always_targets_attested_hwnd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend(
        {
            101: _session_window(hwnd=101, pid=202),
            303: _session_window(hwnd=303, pid=404),
        },
        foreground_hwnd=303,
    )
    _install_session_test_context(monkeypatch, backend)
    result = workflow.capture_active_project_editor()
    assert result["project"] == ACTIVE["name"]
    assert backend.captures == [101]
    assert backend.list_calls == 0


def test_capture_active_project_editor_requires_attested_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(workflow, "_EDITOR_SESSION", None)
    with pytest.raises(workflow.EditorWorkflowError, match="not attested"):
        workflow.capture_active_project_editor()


def test_ensure_active_project_editor_reuses_valid_session_without_navigation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=0)
    _install_session_test_context(monkeypatch, backend)
    monkeypatch.setattr(
        workflow,
        "open_active_project_in_editor",
        lambda: (_ for _ in ()).throw(AssertionError("valid session must be reused")),
    )

    result = workflow.ensure_active_project_editor()
    assert isinstance(result, dict)
    assert result["ensured"] is True
    assert result["reusedSession"] is True
    assert result["launched"] is False
    assert result["project"] == ACTIVE["name"]
    assert result["window"]["hwnd"] == 101
    assert result["saved"] is False
    assert result["sceneModified"] is False
    assert backend.list_calls == 0


def test_ensure_active_project_editor_recovers_after_editor_process_disappears_and_relaunches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({}, foreground_hwnd=0)
    _install_session_test_context(monkeypatch, backend)
    open_calls: list[str] = []

    def fake_open() -> dict:
        open_calls.append("open")
        fresh = _session_window(hwnd=505, pid=606, foreground=False)
        backend.windows[505] = fresh
        fresh_session = _session_record(hwnd=505, pid=606)
        fresh_session["verifiedAt"] = 456.0
        workflow._EDITOR_SESSION = fresh_session
        return {
            "opened": True,
            "project": ACTIVE["name"],
            "visibleSelectedPath": ACTIVE_MAIN,
            "uiActions": [{"action": "launch", "target": "Wallpaper Engine"}],
            "saved": False,
            "sceneModified": False,
        }

    monkeypatch.setattr(workflow, "open_active_project_in_editor", fake_open)

    result = workflow.ensure_active_project_editor()
    assert isinstance(result, dict)
    assert open_calls == ["open"]
    assert result["ensured"] is True
    assert result["reusedSession"] is False
    assert result["launched"] is True
    assert result["window"]["hwnd"] == 505
    assert result["window"]["pid"] == 606
    assert result["visibleSelectedPath"] == ACTIVE_MAIN
    assert result["saved"] is False
    assert result["sceneModified"] is False
    session = workflow._session_snapshot()
    assert session is not None
    assert session["hwnd"] == 505
    assert session["pid"] == 606


def test_ensure_active_project_editor_stale_pid_recovers_with_fresh_attestation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window(hwnd=101, pid=999)}, foreground_hwnd=0)
    _install_session_test_context(monkeypatch, backend)

    def fake_open() -> dict:
        backend.windows = {707: _session_window(hwnd=707, pid=808, foreground=False)}
        workflow._EDITOR_SESSION = _session_record(hwnd=707, pid=808)
        return {
            "opened": True,
            "project": ACTIVE["name"],
            "visibleSelectedPath": ACTIVE_MAIN,
            "uiActions": [],
            "saved": False,
            "sceneModified": False,
        }

    monkeypatch.setattr(workflow, "open_active_project_in_editor", fake_open)
    result = workflow.ensure_active_project_editor()
    assert isinstance(result, dict)
    assert result["window"]["hwnd"] == 707
    assert result["window"]["pid"] == 808
    assert result["saved"] is False
    assert result["sceneModified"] is False


def test_ensure_active_project_editor_returns_exact_manual_focus_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(workflow, "_EDITOR_SESSION", None)
    monkeypatch.setattr(
        workflow,
        "open_active_project_in_editor",
        lambda: (_ for _ in ()).throw(
            workflow.EditorWorkflowError(
                "Wallpaper Engine editor could not retain verified foreground focus"
            )
        ),
    )
    assert workflow.ensure_active_project_editor() == "manual_focus_required"


def _workspace_state() -> dict:
    return {
        "state": "workspace",
        "titleVisible": True,
        "viewportVisible": True,
        "hierarchyVisible": True,
        "propertiesVisible": True,
        "windowTitle": "Wallpaper UI",
    }


def _snapshot(*elements: dict) -> dict:
    return {
        "window": {
            "clientWidth": 1475,
            "clientHeight": 1100,
            "title": "Wallpaper UI",
        },
        "elements": list(elements),
    }


def test_existing_workspace_reattests_exact_first_open_recent_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    open_recent = _element(
        name="Open Recent\ue250",
        control_type="ControlType.ListItem",
        left=10,
        top=110,
        width=160,
        height=28,
    )
    expected_project_json = ACTIVE["projectJson"]
    recent = _element(
        name=expected_project_json,
        control_type="ControlType.Button",
        left=175,
        top=120,
        width=680,
        height=28,
    )
    snapshots = iter([_snapshot(open_recent), _snapshot(open_recent, recent)])

    monkeypatch.setattr(workflow, "_EDITOR_SESSION", None)
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: _session_window())
    monkeypatch.setattr(workflow, "_reverify_role", lambda info, role, require_foreground: info)
    monkeypatch.setattr(workflow, "_semantic_state", lambda snapshot, active: _workspace_state())
    monkeypatch.setattr(workflow, "_uia_snapshot_for_window", lambda info, role="editor": next(snapshots))
    monkeypatch.setattr(workflow, "_capture_verified_window", lambda info, role: {"hwnd": info.hwnd})
    monkeypatch.setattr(workflow, "_focus_role", lambda role: {"foreground": True, "role": role})
    monkeypatch.setattr(workflow, "_hover_role", lambda role, x, y: {"success": True, "x": x, "y": y})
    monkeypatch.setattr(workflow, "_dismiss_editor_overlay_with_escape", lambda active, function: None)
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(core := workflow.core, "myprojects_root", lambda: Path(ACTIVE["path"]).parent)

    result = workflow._reattest_open_workspace_from_recent(active)
    assert result["attested"] is True
    assert workflow._normalize_path(result["projectJsonEvidence"]) == workflow._normalize_path(expected_project_json)
    assert result["mainFilePath"] == ACTIVE_MAIN
    session = workflow._session_snapshot()
    assert session is not None
    assert session["project"] == ACTIVE["name"]
    assert session["visibleSelectedPath"] == ACTIVE_MAIN


def test_dismiss_editor_overlay_handles_menu_hiding_workspace_markers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    _install_session_test_context(monkeypatch, backend)
    monkeypatch.setattr(
        workflow,
        "_semantic_state",
        lambda snapshot, active: {
            "state": "workspace" if backend.keys else "unknown",
            "titleVisible": bool(backend.keys),
        },
    )
    monkeypatch.setattr(
        workflow,
        "_capture_verified_window",
        lambda info, role: {"hwnd": info.hwnd},
    )
    monkeypatch.setattr(
        workflow,
        "_focus_role",
        lambda role: {"foreground": True, "role": role},
    )
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)

    workflow._dismiss_editor_overlay_with_escape(
        {**ACTIVE, "mainFilePath": ACTIVE_MAIN},
        function="ensure_project_editor",
    )

    assert backend.keys == [(101, "escape"), (101, "escape")]
    assert backend.clicks == []
    assert workflow._session_snapshot() is not None


def test_existing_workspace_retries_open_recent_until_path_appears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    open_recent = _element(
        name="Open Recent\ue250",
        control_type="ControlType.ListItem",
        left=10,
        top=110,
        width=160,
        height=28,
    )
    recent = _element(
        name=ACTIVE["projectJson"],
        control_type="ControlType.Button",
        left=175,
        top=120,
        width=680,
        height=28,
    )
    snapshots = iter(
        [_snapshot(open_recent), _snapshot(open_recent), _snapshot(open_recent, recent)]
    )
    hovers: list[tuple[str, int, int]] = []

    monkeypatch.setattr(workflow, "_EDITOR_SESSION", None)
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: _session_window())
    monkeypatch.setattr(workflow, "_reverify_role", lambda info, role, require_foreground: info)
    monkeypatch.setattr(workflow, "_semantic_state", lambda snapshot, active: _workspace_state())
    monkeypatch.setattr(workflow, "_uia_snapshot_for_window", lambda info, role="editor": next(snapshots))
    monkeypatch.setattr(workflow, "_capture_verified_window", lambda info, role: {"hwnd": info.hwnd})
    monkeypatch.setattr(workflow, "_focus_role", lambda role: {"foreground": True, "role": role})
    monkeypatch.setattr(
        workflow,
        "_hover_role",
        lambda role, x, y: hovers.append((role, x, y)) or {"success": True, "x": x, "y": y},
    )
    monkeypatch.setattr(workflow, "_dismiss_editor_overlay_with_escape", lambda active, function: None)
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(workflow.core, "myprojects_root", lambda: Path(ACTIVE["path"]).parent)

    result = workflow._reattest_open_workspace_from_recent(active)

    assert result["attested"] is True
    assert len(hovers) == 2
    assert hovers[0] == hovers[1]
    assert hovers[0][0] == "editor"
    assert workflow._session_snapshot() is not None


def test_existing_workspace_uses_semantic_file_action_for_open_recent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=0)
    file_button = _element(
        name="File",
        control_type="ControlType.Button",
        left=8,
        top=30,
        width=43,
        height=24,
        patterns=["ExpandCollapsePattern"],
        runtime_id=[1, 20],
    )
    recent = _element(
        name=ACTIVE["projectJson"],
        control_type="ControlType.Button",
        left=175,
        top=120,
        width=680,
        height=28,
    )
    snapshots = iter([_snapshot(file_button), _snapshot(file_button, recent)])
    uia_calls: list[tuple] = []
    hovers: list[tuple[str, int, int]] = []

    monkeypatch.setattr(workflow, "_EDITOR_SESSION", None)
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: _session_window())
    monkeypatch.setattr(workflow, "_reverify_role", lambda info, role, require_foreground: info)
    monkeypatch.setattr(workflow, "_semantic_state", lambda snapshot, active: _workspace_state())
    monkeypatch.setattr(workflow, "_uia_snapshot_for_window", lambda info, role="editor": next(snapshots))
    monkeypatch.setattr(workflow, "_capture_verified_window", lambda info, role: {"hwnd": info.hwnd})
    monkeypatch.setattr(workflow, "_focus_role", lambda role: {"foreground": True, "role": role})
    monkeypatch.setattr(
        workflow,
        "_run_uia_action",
        lambda info, element, action, **kwargs: uia_calls.append((element["name"], action, kwargs))
        or {"success": True},
    )
    monkeypatch.setattr(
        workflow,
        "_click_with_capture",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not click File")),
    )
    monkeypatch.setattr(
        workflow,
        "_hover_role",
        lambda role, x, y: hovers.append((role, x, y)) or {"success": True, "x": x, "y": y},
    )
    monkeypatch.setattr(workflow, "_dismiss_editor_overlay_with_escape", lambda active, function: None)
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(workflow.core, "myprojects_root", lambda: Path(ACTIVE["path"]).parent)

    result = workflow._reattest_open_workspace_from_recent(active)

    assert result["attested"] is True
    assert uia_calls == [
        ("File", "ExpandCollapsePattern", {"allow_editor_activation": True}),
        (
            "File",
            "ExpandCollapsePattern",
            {
                "value": "collapse",
                "allow_editor_activation": True,
                "allow_owned_editor_foreground": True,
            },
        ),
    ]
    assert hovers == [("editor", 29, 42), ("editor", 51, 130)]
    assert workflow._session_snapshot() is not None


def test_open_active_project_recovers_workspace_reattest_after_focus_denied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    calls: list[str] = []

    monkeypatch.setattr(workflow.ui, "automation_enabled", lambda: True)
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: active)
    monkeypatch.setattr(workflow, "_session_snapshot", lambda: None)
    monkeypatch.setattr(workflow, "_get_role_window", lambda role: {"found": role == "editor", "role": role})
    monkeypatch.setattr(
        workflow,
        "_focus_role",
        lambda role: (_ for _ in ()).throw(
            workflow.EditorWorkflowError(
                "Wallpaper Engine editor could not retain verified foreground focus after bounded retries"
            )
        ),
    )
    monkeypatch.setattr(
        workflow,
        "_wait_for_editor_state",
        lambda active, allowed: ({}, {"state": "workspace", "titleVisible": True}),
    )
    monkeypatch.setattr(workflow, "inspect_active_editor_session", lambda: {"attested": False})

    def fake_reattest(active_arg):
        calls.append("reattest")
        return {"projectJsonEvidence": ACTIVE["projectJson"]}

    monkeypatch.setattr(workflow, "_reattest_open_workspace_from_recent", fake_reattest)
    monkeypatch.setattr(
        workflow,
        "get_active_editor_window",
        lambda: {
            "visibleSelectedPath": ACTIVE_MAIN,
            "viewportVisible": True,
            "hierarchyVisible": True,
            "propertiesVisible": True,
        },
    )

    result = workflow.open_active_project_in_editor()

    assert calls == ["reattest"]
    assert result["opened"] is True
    assert result["reverifiedExistingWorkspace"] is True
    assert result["projectJsonEvidence"] == ACTIVE["projectJson"]


def test_open_active_project_keeps_focus_error_when_editor_not_workspace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(workflow.ui, "automation_enabled", lambda: True)
    monkeypatch.setattr(workflow, "_active_descriptor", lambda: ACTIVE)
    monkeypatch.setattr(workflow, "_session_snapshot", lambda: None)
    monkeypatch.setattr(workflow, "_get_role_window", lambda role: {"found": role == "editor", "role": role})
    monkeypatch.setattr(
        workflow,
        "_focus_role",
        lambda role: (_ for _ in ()).throw(
            workflow.EditorWorkflowError(
                "Wallpaper Engine editor could not retain verified foreground focus after bounded retries"
            )
        ),
    )
    monkeypatch.setattr(
        workflow,
        "_wait_for_editor_state",
        lambda active, allowed: ({}, {"state": "project_picker"}),
    )
    monkeypatch.setattr(
        workflow,
        "_reattest_open_workspace_from_recent",
        lambda active: (_ for _ in ()).throw(AssertionError("must not reattest non-workspace")),
    )

    with pytest.raises(workflow.EditorWorkflowError, match="foreground focus"):
        workflow.open_active_project_in_editor()


def test_uia_foreground_change_allows_owned_editor_child_only_with_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=202)
    backend.is_owned_by_window = lambda owner, hwnd: (owner, hwnd) == (101, 202)  # type: ignore[attr-defined]
    monkeypatch.setattr(ui, "_BACKEND", backend)
    window = _session_window()

    assert workflow._uia_foreground_change_allowed(101, 202, window) is False
    assert (
        workflow._uia_foreground_change_allowed(
            101,
            202,
            window,
            allow_owned_editor_foreground=True,
        )
        is True
    )
    assert (
        workflow._uia_foreground_change_allowed(
            101,
            404,
            window,
            allow_owned_editor_foreground=True,
        )
        is False
    )


def test_existing_workspace_rejects_wrong_open_recent_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    wrong_project_json = str(Path(ACTIVE["path"]).parent / "other_project" / "project.json")
    open_recent = _element(
        name="Open Recent\ue250",
        control_type="ControlType.ListItem",
        left=10,
        top=110,
        width=160,
        height=28,
    )
    wrong = _element(
        name=wrong_project_json,
        control_type="ControlType.Button",
        left=175,
        top=120,
        width=680,
        height=28,
    )
    snapshots = iter([_snapshot(open_recent), _snapshot(open_recent, wrong)])
    monkeypatch.setattr(workflow, "_EDITOR_SESSION", None)
    monkeypatch.setattr(workflow, "_select_role_window", lambda role: _session_window())
    monkeypatch.setattr(workflow, "_reverify_role", lambda info, role, require_foreground: info)
    monkeypatch.setattr(workflow, "_semantic_state", lambda snapshot, active: _workspace_state())
    monkeypatch.setattr(workflow, "_uia_snapshot_for_window", lambda info, role="editor": next(snapshots))
    monkeypatch.setattr(workflow, "_capture_verified_window", lambda info, role: {"hwnd": info.hwnd})
    monkeypatch.setattr(workflow, "_focus_role", lambda role: {"foreground": True, "role": role})
    monkeypatch.setattr(workflow, "_hover_role", lambda role, x, y: {"success": True, "x": x, "y": y})
    monkeypatch.setattr(workflow, "_dismiss_unattested_editor_menu", lambda: None)
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(workflow.core, "myprojects_root", lambda: Path(ACTIVE["path"]).parent)

    with pytest.raises(workflow.EditorWorkflowError, match="ambiguous or does not match"):
        workflow._reattest_open_workspace_from_recent(active)
    assert workflow._session_snapshot() is None


def test_closed_file_menu_derives_open_recent_hover_from_fresh_file_geometry() -> None:
    snapshot = _snapshot(
        _element(
            name="File",
            control_type="ControlType.Button",
            left=8,
            top=30,
            width=43,
            height=24,
        )
    )
    assert workflow._closed_file_menu_open_recent_hover_target(snapshot) == (51, 130)


def _install_high_level_mutation_context(
    monkeypatch: pytest.MonkeyPatch,
    backend: SessionBackend,
    snapshots: list[dict],
    *,
    sessions: list[dict] | None = None,
) -> None:
    active = {**ACTIVE, "mainFilePath": ACTIVE_MAIN}
    window = backend.windows[101]
    session_values = sessions or [_session_record()]
    calls = {"index": 0}

    def require_context(*, function: str, require_foreground: bool):
        index = min(calls["index"], len(session_values) - 1)
        calls["index"] += 1
        return active, dict(session_values[index]), window, _workspace_state()

    snapshot_values = iter(snapshots)
    monkeypatch.setattr(ui, "_require_automation", lambda tool: None)
    monkeypatch.setattr(workflow, "_require_attested_editor_context", require_context)
    monkeypatch.setattr(workflow, "_capture_verified_window", lambda info, role: {"hwnd": info.hwnd})
    monkeypatch.setattr(workflow, "_uia_snapshot_for_window", lambda info, role="editor": next(snapshot_values))
    monkeypatch.setattr(workflow.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(ui, "_append_action_log", lambda **kwargs: None)
    monkeypatch.setattr(ui, "_BACKEND", backend)


def _add_asset_snapshot(*, duplicate: bool = False) -> dict:
    elements = [
        _element(
            name="+ Add Asset",
            control_type="ControlType.Hyperlink",
            left=12,
            top=126,
            width=240,
            height=26,
            patterns=["InvokePattern"],
            runtime_id=[1, 10],
        )
    ]
    if duplicate:
        elements.append(
            _element(
                name="+ Add Asset",
                control_type="ControlType.Button",
                left=12,
                top=170,
                width=240,
                height=26,
                patterns=["InvokePattern"],
                runtime_id=[1, 11],
            )
        )
    return _snapshot(*elements)


def _point_light_modal_snapshot(*, duplicate_light: bool = False) -> dict:
    elements = [
        _element(
            name="Assets",
            class_name="modal-content",
            control_type="ControlType.Group",
            left=250,
            top=100,
            width=900,
            height=800,
            has_modal_ancestor=True,
            ancestor_names=["Assets"],
        ),
        _element(
            name="Light",
            control_type="ControlType.Button",
            left=350,
            top=250,
            width=180,
            height=50,
            patterns=["InvokePattern"],
            runtime_id=[2, 20],
            has_modal_ancestor=True,
            ancestor_names=["Light", "Add Asset", "Assets"],
            ancestor_classes=["asset-card", "modal-content"],
        ),
    ]
    if duplicate_light:
        elements.append(
            _element(
                name="Light",
                control_type="ControlType.Button",
                left=550,
                top=250,
                width=180,
                height=50,
                patterns=["InvokePattern"],
                runtime_id=[2, 21],
                has_modal_ancestor=True,
                ancestor_names=["Light", "Add Asset", "Assets"],
                ancestor_classes=["asset-card", "modal-content"],
            )
        )
    return _snapshot(*elements)


def _install_semantic_action_recorder(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, str]]:
    actions: list[tuple[str, str]] = []

    def run_action(info, element, action, *, role="editor", value="", **kwargs):
        actions.append((str(element.get("name") or ""), action))
        return {
            "success": True,
            "action": action,
            "foregroundChanged": False,
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
        }

    monkeypatch.setattr(workflow, "_run_uia_action", run_action)
    return actions


def test_create_builtin_point_light_uses_semantic_uia_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    modal = _point_light_modal_snapshot()
    _install_high_level_mutation_context(
        monkeypatch,
        backend,
        [_add_asset_snapshot(), modal, modal],
    )
    actions = _install_semantic_action_recorder(monkeypatch)
    result = workflow.create_builtin_primitive("point_light")
    assert result["success"] is True
    assert result["primitive"] == "point_light"
    assert result["creationActions"] == 1
    assert actions == [("+ Add Asset", "InvokePattern"), ("Light", "InvokePattern")]
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_create_builtin_non_point_light_fails_closed_without_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    monkeypatch.setattr(
        workflow,
        "_active_descriptor",
        lambda: {**ACTIVE, "mainFilePath": ACTIVE_MAIN},
    )
    monkeypatch.setattr(ui, "_BACKEND", backend)
    result = workflow.create_builtin_primitive("simplest")
    assert result["success"] is False
    assert result["status"] == "editor_required"
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_create_builtin_primitive_rejects_ambiguous_add_asset_without_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    _install_high_level_mutation_context(monkeypatch, backend, [_add_asset_snapshot(duplicate=True)])
    actions = _install_semantic_action_recorder(monkeypatch)
    with pytest.raises(workflow.EditorWorkflowError, match="ambiguous"):
        workflow.create_builtin_primitive("point_light")
    assert actions == []
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_create_builtin_primitive_rejects_ambiguous_option_without_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    _install_high_level_mutation_context(
        monkeypatch,
        backend,
        [_add_asset_snapshot(), _point_light_modal_snapshot(duplicate_light=True)],
    )
    actions = _install_semantic_action_recorder(monkeypatch)
    monkeypatch.setattr(
        workflow,
        "_semantic_modal_cancel",
        lambda window, **kwargs: False,
    )
    with pytest.raises(workflow.EditorWorkflowError, match="ambiguous"):
        workflow.create_builtin_primitive("point_light")
    assert actions == [("+ Add Asset", "InvokePattern")]
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_save_active_project_editor_requires_attested_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    monkeypatch.setattr(ui, "_require_automation", lambda tool: None)
    monkeypatch.setattr(
        workflow,
        "_require_attested_editor_context",
        lambda **kwargs: (_ for _ in ()).throw(workflow.EditorWorkflowError("active editor session is not attested")),
    )
    monkeypatch.setattr(ui, "_BACKEND", backend)
    with pytest.raises(workflow.EditorWorkflowError, match="not attested"):
        workflow.save_active_project_editor()
    assert backend.hotkeys == []


def test_create_builtin_point_light_allows_only_editor_activation_allowance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    modal = _point_light_modal_snapshot()
    _install_high_level_mutation_context(
        monkeypatch,
        backend,
        [_add_asset_snapshot(), modal, modal],
    )
    calls: list[tuple[str, bool]] = []

    def run_action(
        info,
        element,
        action,
        *,
        role="editor",
        value="",
        allow_editor_activation=False,
    ):
        calls.append(
            (str(element.get("name") or ""), bool(allow_editor_activation))
        )
        return {
            "success": True,
            "action": action,
            "foregroundChanged": True,
            "editorActivated": True,
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
        }

    monkeypatch.setattr(workflow, "_run_uia_action", run_action)
    result = workflow.create_builtin_primitive("point_light")
    assert result["success"] is True
    assert calls == [("+ Add Asset", True), ("Light", True)]
    assert result["foregroundChanged"] is True
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_save_active_project_editor_rejects_session_change_before_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    first = _session_record()
    changed = {**first, "verifiedAt": 456.0}
    save_snapshot = _snapshot(
        _element(
            name="Save",
            control_type="ControlType.MenuItem",
            patterns=["InvokePattern"],
            runtime_id=[3, 30],
        )
    )
    _install_high_level_mutation_context(
        monkeypatch,
        backend,
        [save_snapshot],
        sessions=[first, changed],
    )
    actions = _install_semantic_action_recorder(monkeypatch)
    with pytest.raises(workflow.EditorWorkflowError, match="changed immediately before save"):
        workflow.save_active_project_editor()
    assert actions == []
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_save_active_project_editor_uses_semantic_uia_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    save_snapshot = _snapshot(
        _element(
            name="Save",
            control_type="ControlType.MenuItem",
            patterns=["InvokePattern"],
            runtime_id=[3, 30],
        )
    )
    _install_high_level_mutation_context(monkeypatch, backend, [save_snapshot, save_snapshot])
    actions = _install_semantic_action_recorder(monkeypatch)
    result = workflow.save_active_project_editor()
    assert result["success"] is True
    assert result["saveAction"] == "UIA:InvokePattern:Save"
    assert actions == [("Save", "InvokePattern")]
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_semantic_uia_target_label_ignores_icon_glyphs() -> None:
    snapshot = _snapshot(
        _element(
            name="\uf0c7 Save",
            control_type="ControlType.Button",
            patterns=["InvokePattern"],
            runtime_id=[3, 30],
        )
    )
    target = workflow._unique_semantic_uia_element(
        snapshot,
        names={"Save"},
        control_types={"button", "hyperlink", "listitem", "menuitem"},
        require_patterns={"InvokePattern", "SelectionItemPattern", "ExpandCollapsePattern"},
    )
    assert target is not None
    assert target["name"] == "\uf0c7 Save"


def test_save_active_project_editor_allows_only_editor_activation_allowance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    save_snapshot = _snapshot(
        _element(
            name="Save",
            control_type="ControlType.MenuItem",
            patterns=["InvokePattern"],
            runtime_id=[3, 30],
        )
    )
    _install_high_level_mutation_context(
        monkeypatch,
        backend,
        [save_snapshot, save_snapshot],
    )
    calls: list[tuple[str, bool]] = []

    def run_action(
        info,
        element,
        action,
        *,
        role="editor",
        value="",
        allow_editor_activation=False,
    ):
        calls.append(
            (str(element.get("name") or ""), bool(allow_editor_activation))
        )
        return {
            "success": True,
            "action": action,
            "foregroundChanged": True,
            "editorActivated": True,
            "physicalMouseUsed": False,
            "globalKeyboardUsed": False,
        }

    monkeypatch.setattr(workflow, "_run_uia_action", run_action)
    result = workflow.save_active_project_editor()
    assert result["success"] is True
    assert calls == [("Save", True)]
    assert result["foregroundChanged"] is True
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_save_active_project_editor_opens_file_menu_semantically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    file_snapshot = _snapshot(
        _element(
            name="File",
            control_type="ControlType.Button",
            patterns=["ExpandCollapsePattern"],
            runtime_id=[4, 40],
        )
    )
    save_snapshot = _snapshot(
        _element(
            name="Save",
            control_type="ControlType.MenuItem",
            patterns=["InvokePattern"],
            runtime_id=[4, 41],
        )
    )
    _install_high_level_mutation_context(
        monkeypatch,
        backend,
        [file_snapshot, save_snapshot, save_snapshot],
    )
    actions = _install_semantic_action_recorder(monkeypatch)
    result = workflow.save_active_project_editor()
    assert result["success"] is True
    assert actions == [
        ("File", "ExpandCollapsePattern"),
        ("Save", "InvokePattern"),
    ]
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_run_uia_action_fails_closed_if_foreground_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=777)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(
        workflow,
        "_reverify_role",
        lambda info, role, require_foreground: info,
    )
    monkeypatch.setattr(workflow, "_verify_uia_element_process", lambda element, window: None)
    values = iter([777, 101])
    monkeypatch.setattr(backend, "foreground_hwnd", lambda: next(values))

    class Completed:
        returncode = 0
        stdout = '{"success":true,"action":"InvokePattern","name":"Save"}'
        stderr = ""

    monkeypatch.setattr(workflow.subprocess, "run", lambda *args, **kwargs: Completed())
    element = _element(
        name="Save",
        control_type="ControlType.MenuItem",
        patterns=["InvokePattern"],
        runtime_id=[5, 50],
    )
    with pytest.raises(workflow.EditorWorkflowError, match="changed foreground ownership"):
        workflow._run_uia_action(_session_window(), element, "InvokePattern")
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def _editor_action_snapshot() -> dict:
    return _snapshot(
        _element(
            name="File",
            class_name="btn btn-default dropdown-toggle",
            control_type="ControlType.Button",
            patterns=["ExpandCollapsePattern"],
            runtime_id=[4, 40],
            ancestor_classes=["btn-group", "filemenu"],
        ),
        _element(
            name="\ue022 New",
            class_name="btn",
            control_type="ControlType.Button",
            patterns=["InvokePattern"],
            runtime_id=[4, 41],
            ancestor_classes=["btn", "dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="\uf1b6 Show in Workshop",
            class_name="btn disabled",
            control_type="ControlType.Button",
            patterns=["InvokePattern"],
            runtime_id=[4, 42],
            ancestor_classes=["btn disabled", "dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="Open Recent\ue250",
            control_type="ControlType.ListItem",
            runtime_id=[4, 46],
            ancestor_classes=["dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="",
            class_name="btn filemenuNestedIndicatorElement",
            control_type="ControlType.Group",
            patterns=["InvokePattern"],
            runtime_id=[4, 47],
            ancestor_classes=["btn filemenuNestedIndicatorElement", "dropdown-menu", "btn-group"],
        ),
        _element(
            name="Open Recent",
            control_type="ControlType.Text",
            runtime_id=[4, 48],
            ancestor_classes=["item", "btn filemenuNestedIndicatorElement", "dropdown-menu"],
        ),
        _element(
            name="\uf011 Quit",
            class_name="btn",
            control_type="ControlType.Button",
            patterns=["InvokePattern"],
            runtime_id=[4, 43],
            ancestor_classes=["btn", "dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="View",
            class_name="btn btn-default dropdown-toggle",
            control_type="ControlType.Button",
            patterns=["ExpandCollapsePattern"],
            runtime_id=[4, 44],
            ancestor_classes=["btn-group", "filemenu"],
        ),
        _element(
            name="\uf2f1Restart Preview",
            control_type="ControlType.ListItem",
            runtime_id=[4, 49],
            ancestor_classes=["dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="\uf2f1 Restart Preview",
            class_name="btn",
            control_type="ControlType.Button",
            patterns=["InvokePattern"],
            runtime_id=[4, 45],
            ancestor_classes=["btn", "dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="Preview Aspect Ratio\ue250\ue013",
            control_type="ControlType.ListItem",
            runtime_id=[4, 52],
            ancestor_classes=["dropdown-menu", "btn-group", "filemenu"],
        ),
        _element(
            name="",
            class_name="btn filemenuNestedIndicatorElement",
            control_type="ControlType.Group",
            patterns=["InvokePattern"],
            runtime_id=[4, 53],
            ancestor_classes=["btn filemenuNestedIndicatorElement", "dropdown-menu", "btn-group"],
        ),
        _element(
            name="Preview Aspect Ratio",
            control_type="ControlType.Text",
            runtime_id=[4, 54],
            ancestor_classes=["item", "btn filemenuNestedIndicatorElement", "dropdown-menu"],
        ),
        _element(
            name="+ Add Asset",
            class_name="btn",
            control_type="ControlType.Hyperlink",
            patterns=["InvokePattern"],
            runtime_id=[5, 50],
        ),
        _element(
            name="\ue022 index.html",
            class_name="btn activeBackHighlight editorTreeViewSceneGraphBtn",
            control_type="ControlType.Hyperlink",
            patterns=["InvokePattern", "ValuePattern"],
            runtime_id=[6, 60],
        ),
    )


def test_editor_action_catalog_discovers_menus_direct_controls_and_risk() -> None:
    actions, elements = workflow._build_editor_action_catalog(_editor_action_snapshot())
    by_id = {item["id"]: item for item in actions}
    assert set(by_id) == {
        "menu.file",
        "menu.file.new",
        "menu.file.show-in-workshop",
        "menu.file.open-recent",
        "menu.file.quit",
        "menu.view",
        "menu.view.restart-preview",
        "menu.view.preview-aspect-ratio",
        "control.add-asset",
        "control.index-html",
    }
    assert by_id["menu.file.new"]["label"] == "New"
    assert by_id["menu.file.new"]["confirmationRequired"] is True
    assert by_id["menu.file.quit"]["risk"] == "destructive"
    assert by_id["menu.file.show-in-workshop"]["enabled"] is False
    assert by_id["menu.file.show-in-workshop"]["invokable"] is False
    assert by_id["menu.file.open-recent"]["invokable"] is True
    assert by_id["menu.file.open-recent"]["preferredPattern"] == "InvokePattern"
    assert by_id["menu.file.new"]["menu"] == "File"
    assert by_id["menu.view.restart-preview"]["preferredPattern"] == "InvokePattern"
    assert by_id["menu.view.restart-preview"]["controlType"] == "ControlType.Button"
    assert by_id["menu.view.preview-aspect-ratio"]["controlType"] == "ControlType.Group"
    assert elements["menu.view.restart-preview"]["runtimeId"] == [4, 45]
    assert elements["menu.view.preview-aspect-ratio"]["runtimeId"] == [4, 53]
    assert by_id["control.index-html"]["acceptsValue"] is True
    assert set(elements) == set(by_id)


def test_invoke_editor_action_runs_semantic_uia_without_foreground_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    snapshot = _editor_action_snapshot()
    _install_high_level_mutation_context(monkeypatch, backend, [snapshot, snapshot])
    actions = _install_semantic_action_recorder(monkeypatch)
    result = workflow.invoke_editor_action("menu.view.restart-preview")
    assert result["success"] is True
    assert result["pattern"] == "InvokePattern"
    assert actions == [("\uf2f1 Restart Preview", "InvokePattern")]
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []


def test_invoke_editor_action_requires_confirmation_for_destructive_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    snapshot = _editor_action_snapshot()
    _install_high_level_mutation_context(monkeypatch, backend, [snapshot])
    actions = _install_semantic_action_recorder(monkeypatch)
    result = workflow.invoke_editor_action("menu.file.quit")
    assert result["success"] is False
    assert result["status"] == "confirmation_required"
    assert actions == []
    assert backend.clicks == []
    assert backend.keys == []


def test_invoke_editor_action_rejects_disabled_action_without_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    snapshot = _editor_action_snapshot()
    _install_high_level_mutation_context(monkeypatch, backend, [snapshot])
    actions = _install_semantic_action_recorder(monkeypatch)
    with pytest.raises(workflow.EditorWorkflowError, match="disabled"):
        workflow.invoke_editor_action("menu.file.show-in-workshop", confirm=True)
    assert actions == []
    assert backend.clicks == []
    assert backend.keys == []


def test_invoke_editor_action_uses_value_pattern_for_editor_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=101)
    snapshot = _snapshot(
        _element(
            name="Search",
            control_type="ControlType.Edit",
            patterns=["ValuePattern"],
            runtime_id=[7, 70],
        )
    )
    _install_high_level_mutation_context(monkeypatch, backend, [snapshot, snapshot])
    actions = _install_semantic_action_recorder(monkeypatch)
    result = workflow.invoke_editor_action("control.search", value="project")
    assert result["success"] is True
    assert result["pattern"] == "ValuePattern"
    assert result["valueApplied"] is True
    assert actions == [("Search", "ValuePattern")]
    assert backend.keys == []


def test_run_uia_action_allows_only_attested_editor_activation_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=777)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(workflow, "_reverify_role", lambda info, role, require_foreground: info)
    monkeypatch.setattr(workflow, "_verify_uia_element_process", lambda element, window: None)
    values = iter([777, 101])
    monkeypatch.setattr(backend, "foreground_hwnd", lambda: next(values))

    class Completed:
        returncode = 0
        stdout = '{"success":true,"action":"InvokePattern","name":"Restart Preview"}'
        stderr = ""

    monkeypatch.setattr(workflow.subprocess, "run", lambda *args, **kwargs: Completed())
    element = _element(
        name="Restart Preview",
        control_type="ControlType.Button",
        patterns=["InvokePattern"],
        runtime_id=[5, 51],
    )
    result = workflow._run_uia_action(
        _session_window(),
        element,
        "InvokePattern",
        allow_editor_activation=True,
    )
    assert result["foregroundChanged"] is True
    assert result["editorActivated"] is True
    assert backend.clicks == []
    assert backend.keys == []


def test_run_uia_action_rejects_unrelated_foreground_change_even_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=777)
    monkeypatch.setattr(ui, "_BACKEND", backend)
    monkeypatch.setattr(workflow, "_reverify_role", lambda info, role, require_foreground: info)
    monkeypatch.setattr(workflow, "_verify_uia_element_process", lambda element, window: None)
    values = iter([777, 888])
    monkeypatch.setattr(backend, "foreground_hwnd", lambda: next(values))

    class Completed:
        returncode = 0
        stdout = '{"success":true,"action":"InvokePattern","name":"Restart Preview"}'
        stderr = ""

    monkeypatch.setattr(workflow.subprocess, "run", lambda *args, **kwargs: Completed())
    element = _element(
        name="Restart Preview",
        control_type="ControlType.Button",
        patterns=["InvokePattern"],
        runtime_id=[5, 51],
    )
    with pytest.raises(workflow.EditorWorkflowError, match="changed foreground ownership"):
        workflow._run_uia_action(
            _session_window(),
            element,
            "InvokePattern",
            allow_editor_activation=True,
        )


def test_inspect_editor_accessibility_is_read_only_and_reports_patterns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = SessionBackend({101: _session_window()}, foreground_hwnd=777)
    snapshot = _snapshot(
        _element(
            name="+ Add Asset",
            control_type="ControlType.Hyperlink",
            patterns=["InvokePattern"],
            runtime_id=[6, 60],
        ),
        _element(name="Layers", control_type="ControlType.Text"),
        _element(name="Properties", control_type="ControlType.Text"),
    )
    _install_high_level_mutation_context(monkeypatch, backend, [snapshot])
    result = workflow.inspect_editor_accessibility()
    assert result["success"] is True
    assert result["patternCounts"]["InvokePattern"] == 1
    assert len(result["controls"]["addAsset"]) == 1
    assert result["actionCount"] == 1
    assert result["actions"][0]["id"] == "control.add-asset"
    assert result["foregroundChanged"] is False
    assert result["physicalMouseUsed"] is False
    assert result["globalKeyboardUsed"] is False
    assert backend.clicks == []
    assert backend.moves == []
    assert backend.keys == []
    assert backend.hotkeys == []
