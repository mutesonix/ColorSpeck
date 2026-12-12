#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Batch Start TC for DaVinci Resolve — v2.0 (UI revamp)
Run from: Workspace > Scripts > Utility > ColorSpeck > ColorSpeck > Batch Start TC

Sets the Media Pool clip property "Start TC" for either:
1) clips currently multiselected in the Media Pool (recommended),
2) every clip in the current Media Pool bin, or
3) every clip in the current bin and its subfolders.

The script always asks for a preview and confirmation before changing metadata.

v2.0 changes the window only: layout, palette, monospace timecode field,
quick presets, live format check and a scrollable status log. The context,
preview, verification and apply logic are byte-for-byte the same as v1.
"""

import re

SCRIPT_TITLE = "Batch Start TC"
DEFAULT_TC = "00:00:00:00"
SCOPE_SELECTED = 0
SCOPE_BIN = 1
SCOPE_BIN_RECURSIVE = 2

TC_PRESETS = ("00:00:00:00", "01:00:00:00", "10:00:00:00")

# --- palette -----------------------------------------------------------------
BG = "#1b1b1d"
PANEL = "#232327"
FIELD = "#2a2a30"
LINE = "#3a3a42"
TEXT = "#d9d9de"
MUTED = "#8b8b94"
ACCENT = "#e0a03c"
OK = "#7fb069"
BAD = "#d2686c"

WINDOW_QSS = """
* {{ color: {text}; }}
QWidget {{ background-color: {bg}; }}
QLabel {{ background-color: transparent; }}
QLineEdit, QComboBox, QTextEdit {{
    background-color: {field}; border: 1px solid {line};
    border-radius: 2px; padding: 4px 6px; selection-background-color: {accent};
}}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {accent}; }}
QPushButton {{
    background-color: {panel}; border: 1px solid {line};
    border-radius: 2px; padding: 5px 10px;
}}
QPushButton:hover {{ border: 1px solid {accent}; }}
QPushButton:pressed {{ background-color: {field}; }}
QCheckBox {{ background-color: transparent; }}
""".format(text=TEXT, bg=BG, field=FIELD, line=LINE, accent=ACCENT, panel=PANEL)


def get_resolve_context():
    """Use Resolve's injected objects when launched from Workspace > Scripts."""
    try:
        resolve_obj = resolve  # noqa: F821 - injected by Resolve
    except NameError:
        try:
            import DaVinciResolveScript as dvr_script
            resolve_obj = dvr_script.scriptapp("Resolve")
        except Exception as exc:
            raise RuntimeError(
                "Could not connect to DaVinci Resolve. Run this from "
                "Workspace > Scripts inside Resolve."
            ) from exc

    if not resolve_obj:
        raise RuntimeError("No active DaVinci Resolve instance was found.")

    try:
        fusion_obj = fusion  # noqa: F821 - injected by Resolve
    except NameError:
        fusion_obj = resolve_obj.Fusion()

    try:
        bmd_obj = bmd  # noqa: F821 - injected by Resolve
    except NameError as exc:
        raise RuntimeError(
            "The settings window requires Resolve's internal UI API. "
            "Run this from Workspace > Scripts, not an external terminal."
        ) from exc

    return resolve_obj, fusion_obj, bmd_obj


def valid_timecode(value):
    """Accept HH:MM:SS:FF plus normal semicolon drop-frame separators."""
    return bool(re.match(r"^\d{2}[:;]\d{2}[:;]\d{2}[:;]\d{2}$", value.strip()))


class BatchStartTCApp(object):
    def __init__(self):
        self.resolve, self.fusion, self.bmd = get_resolve_context()
        self.ui = self.fusion.UIManager
        self.dispatcher = self.bmd.UIDispatcher(self.ui)
        self.preview = None

        ui = self.ui
        mono = ui.Font({"Family": "Consolas", "PixelSize": 13})
        mono_big = ui.Font({"Family": "Consolas", "PixelSize": 21})

        # Layout rule for this window: never cap the height of anything holding
        # text. A MaximumSize shorter than the wrapped text is what makes rows
        # overlap and pushes the button bar off the bottom edge. Rows get a
        # fixed height instead, and the outer group is left free to grow.
        def row(label_text, control, hint=None, height=30):
            children = [
                ui.Label({
                    "Text": label_text,
                    "MinimumSize": [100, height],
                    "MaximumSize": [100, height],
                    "StyleSheet": "color: %s;" % MUTED,
                    "Alignment": {"AlignRight": True, "AlignVCenter": True},
                }),
                control,
            ]
            if hint is not None:
                children.append(hint)
            children.append(ui.HGap(0, 1))
            return ui.HGroup({"Spacing": 10,
                              "MinimumSize": [0, height],
                              "MaximumSize": [16777215, height]}, children)

        self.window = self.dispatcher.AddWindow(
            {
                "ID": "BatchStartTCWindow",
                "WindowTitle": SCRIPT_TITLE,
                "Geometry": [240, 120, 720, 660],
                "Spacing": 0,
                "Margin": 0,
                "StyleSheet": WINDOW_QSS,
            },
            [
                ui.VGroup(
                    {"Spacing": 10, "Margin": 18},
                    [
                        ui.Label({
                            "Text": "Batch Start TC",
                            "StyleSheet": "font-size: 17px; font-weight: 600;",
                            "MinimumSize": [0, 26], "MaximumSize": [16777215, 26],
                        }),
                        ui.Label({
                            "Text": "Writes the Start TC metadata of Media Pool clips. "
                                    "Multi-select the clips on the Media page first.",
                            "WordWrap": True,
                            "StyleSheet": "color: %s;" % MUTED,
                            "MinimumSize": [0, 36], "MaximumSize": [16777215, 52],
                        }),
                        ui.VGap(2),
                        row("Project", ui.Label({"ID": "projectLabel", "Text": "-",
                                                 "Font": mono})),
                        row("Current bin", ui.Label({"ID": "binLabel", "Text": "-",
                                                     "Font": mono})),
                        ui.VGap(4),
                        row(
                            "Start TC",
                            ui.LineEdit({
                                "ID": "timecodeField",
                                "Text": DEFAULT_TC,
                                "PlaceholderText": "00:00:00:00",
                                "Font": mono_big,
                                "MinimumSize": [210, 44], "MaximumSize": [210, 44],
                                "Alignment": {"AlignHCenter": True, "AlignVCenter": True},
                            }),
                            ui.Label({
                                "ID": "tcStateLabel", "Text": "format ok",
                                "MinimumSize": [150, 44], "MaximumSize": [150, 44],
                                "StyleSheet": "color: %s;" % OK,
                                "Alignment": {"AlignLeft": True, "AlignVCenter": True},
                            }),
                            height=46,
                        ),
                        row(
                            "Presets",
                            ui.HGroup(
                                {"Spacing": 6, "MinimumSize": [0, 28],
                                 "MaximumSize": [16777215, 28]},
                                [
                                    ui.Button({"ID": "preset0", "Text": TC_PRESETS[0],
                                               "Font": mono, "MinimumSize": [116, 28],
                                               "MaximumSize": [116, 28]}),
                                    ui.Button({"ID": "preset1", "Text": TC_PRESETS[1],
                                               "Font": mono, "MinimumSize": [116, 28],
                                               "MaximumSize": [116, 28]}),
                                    ui.Button({"ID": "preset2", "Text": TC_PRESETS[2],
                                               "Font": mono, "MinimumSize": [116, 28],
                                               "MaximumSize": [116, 28]}),
                                    ui.HGap(0, 1),
                                ],
                            ),
                        ),
                        row(
                            "Apply to",
                            ui.ComboBox({"ID": "scopeCombo",
                                         "MinimumSize": [380, 28],
                                         "MaximumSize": [380, 28]}),
                        ),
                        ui.CheckBox({
                            "ID": "confirmCheck",
                            "Text": "Run Preview to unlock the confirmation.",
                            "Checked": False,
                            "Enabled": False,
                            "MinimumSize": [0, 28], "MaximumSize": [16777215, 28],
                        }),
                        ui.Label({
                            "Text": "Status",
                            "StyleSheet": "color: %s;" % MUTED,
                            "MinimumSize": [0, 18], "MaximumSize": [16777215, 18],
                        }),
                        ui.TextEdit({
                            "ID": "statusLog",
                            "PlainText": "Ready.",
                            "ReadOnly": True,
                            "Font": mono,
                            "MinimumSize": [0, 130],
                        }),
                        ui.HGroup(
                            {"Spacing": 8, "MinimumSize": [0, 38],
                             "MaximumSize": [16777215, 38]},
                            [
                                ui.Button({"ID": "refreshButton", "Text": "Refresh",
                                           "MinimumSize": [92, 34], "MaximumSize": [92, 34]}),
                                ui.Button({"ID": "previewButton", "Text": "Preview",
                                           "MinimumSize": [110, 34], "MaximumSize": [110, 34]}),
                                ui.HGap(0, 1),
                                ui.Button({"ID": "applyButton", "Text": "Set Start TC",
                                           "MinimumSize": [140, 34], "MaximumSize": [140, 34],
                                           "StyleSheet": "background-color: %s; color: #1b1b1d;"
                                                         " font-weight: 600; border: 1px solid %s;"
                                                         % (ACCENT, ACCENT)}),
                                ui.Button({"ID": "closeButton", "Text": "Close",
                                           "MinimumSize": [88, 34], "MaximumSize": [88, 34]}),
                            ],
                        ),
                    ],
                )
            ],
        )

        self.items = self.window.GetItems()
        self.items["scopeCombo"].AddItem("Selected clips in Media Pool (recommended)")
        self.items["scopeCombo"].AddItem("Current bin only")
        self.items["scopeCombo"].AddItem("Current bin + all subfolders")
        self.items["scopeCombo"].CurrentIndex = SCOPE_SELECTED

        self.window.On.BatchStartTCWindow.Close = self.on_close
        self.window.On.refreshButton.Clicked = self.on_refresh
        self.window.On.previewButton.Clicked = self.on_preview
        self.window.On.applyButton.Clicked = self.on_apply
        self.window.On.closeButton.Clicked = self.on_close
        self.window.On.preset0.Clicked = self.make_preset_handler(TC_PRESETS[0])
        self.window.On.preset1.Clicked = self.make_preset_handler(TC_PRESETS[1])
        self.window.On.preset2.Clicked = self.make_preset_handler(TC_PRESETS[2])
        try:
            self.window.On.timecodeField.TextChanged = self.on_tc_changed
        except Exception:
            pass

        self.refresh_context()
        self.update_tc_state()

    # ------------------------------------------------------------------ UI only
    def make_preset_handler(self, value):
        def handler(_event):
            self.items["timecodeField"].Text = value
            self.update_tc_state()
        return handler

    def on_tc_changed(self, _event):
        self.update_tc_state()

    def update_tc_state(self):
        value = self.items["timecodeField"].Text.strip()
        if valid_timecode(value):
            self.items["tcStateLabel"].Text = "format ok"
            self.items["tcStateLabel"].StyleSheet = "color: %s;" % OK
        else:
            self.items["tcStateLabel"].Text = "needs HH:MM:SS:FF"
            self.items["tcStateLabel"].StyleSheet = "color: %s;" % BAD

    def set_status(self, message):
        self.items["statusLog"].PlainText = message

    def clear_preview(self):
        self.preview = None
        self.items["confirmCheck"].Checked = False
        self.items["confirmCheck"].Enabled = False
        self.items["confirmCheck"].Text = "Run Preview to unlock the confirmation."

    # ------------------------------------------------------------------ logic (unchanged)
    def get_context(self):
        project_manager = self.resolve.GetProjectManager()
        project = project_manager.GetCurrentProject() if project_manager else None
        if not project:
            raise RuntimeError("No Resolve project is currently open.")

        media_pool = project.GetMediaPool()
        if not media_pool:
            raise RuntimeError("Could not access the Media Pool.")

        folder = media_pool.GetCurrentFolder()
        if not folder:
            raise RuntimeError(
                "No active Media Pool bin found. Open the Media page and select a bin."
            )

        return project, media_pool, folder

    @staticmethod
    def folder_id(folder):
        try:
            return folder.GetUniqueId()
        except Exception:
            return folder.GetName()

    @staticmethod
    def clip_id(clip):
        for method_name in ("GetMediaId", "GetUniqueId"):
            try:
                identifier = getattr(clip, method_name)()
                if identifier:
                    return str(identifier)
            except Exception:
                pass
        try:
            return "name:" + clip.GetName()
        except Exception:
            return "unknown"

    @staticmethod
    def clip_name(clip):
        try:
            return clip.GetName()
        except Exception:
            return "<unnamed item>"

    @staticmethod
    def as_list(value):
        if not value:
            return []
        if isinstance(value, dict):
            return list(value.values())
        return list(value)

    def get_selected_clips(self, media_pool):
        try:
            return self.as_list(media_pool.GetSelectedClips())
        except AttributeError as exc:
            raise RuntimeError(
                "This Resolve build does not expose MediaPool.GetSelectedClips(). "
                "Use the bin modes instead, or update Resolve."
            ) from exc
        except Exception as exc:
            raise RuntimeError("Could not read the Media Pool selection: {0}".format(exc)) from exc

    def get_direct_clips(self, folder):
        try:
            return self.as_list(folder.GetClipList())
        except AttributeError:
            return self.as_list(folder.GetClips())

    def collect_bin_clips(self, folder, recursive=False):
        clips = self.get_direct_clips(folder)
        if recursive:
            try:
                subfolders = self.as_list(folder.GetSubFolderList())
            except AttributeError:
                subfolders = self.as_list(folder.GetSubFolders())
            for subfolder in subfolders:
                clips.extend(self.collect_bin_clips(subfolder, recursive=True))
        return clips

    def get_targets(self, media_pool, folder, scope):
        if scope == SCOPE_SELECTED:
            clips = self.get_selected_clips(media_pool)
            label = "selected Media Pool clip(s)"
        elif scope == SCOPE_BIN:
            clips = self.collect_bin_clips(folder, recursive=False)
            label = "clip(s) in the current bin"
        else:
            clips = self.collect_bin_clips(folder, recursive=True)
            label = "clip(s) in the current bin and subfolders"
        return clips, label

    def refresh_context(self):
        try:
            project, _media_pool, folder = self.get_context()
            self.items["projectLabel"].Text = project.GetName()
            self.items["binLabel"].Text = folder.GetName()
            self.set_status(
                "Ready. Select the target clips in Media Pool, choose a target mode, "
                "then click Preview."
            )
        except Exception as exc:
            self.items["projectLabel"].Text = "-"
            self.items["binLabel"].Text = "-"
            self.set_status("Error: {0}".format(exc))

    def on_refresh(self, _event):
        self.clear_preview()
        self.refresh_context()

    def on_preview(self, _event):
        self.clear_preview()
        try:
            _project, media_pool, folder = self.get_context()
            scope = self.items["scopeCombo"].CurrentIndex
            clips, label = self.get_targets(media_pool, folder, scope)

            if not clips:
                if scope == SCOPE_SELECTED:
                    raise RuntimeError(
                        "No clips are selected. Close this window, multi-select clips in "
                        "the Media Pool (Ctrl/Shift-click), then open it again and Preview."
                    )
                raise RuntimeError("No Media Pool clips were found in this scope.")

            ids = [self.clip_id(clip) for clip in clips]
            sample_names = [self.clip_name(clip) for clip in clips[:8]]
            sample = ", ".join(sample_names)

            self.preview = {
                "folder_id": self.folder_id(folder),
                "scope": scope,
                "clip_ids": ids,
                "count": len(clips),
                "label": label,
            }

            self.items["confirmCheck"].Enabled = True
            self.items["confirmCheck"].Text = (
                "I understand: change Start TC for {0} {1}."
            ).format(len(clips), label)
            self.set_status(
                "Preview complete: {0} {1} will be updated.\n"
                "Examples: {2}\n"
                "Tick confirmation, then click Set Start TC."
                .format(len(clips), label, sample)
            )
        except Exception as exc:
            self.set_status("Preview failed: {0}".format(exc))

    def preview_is_current(self, media_pool, folder, scope, clips):
        if not self.preview:
            return False
        if self.preview["scope"] != scope:
            return False
        if self.preview["folder_id"] != self.folder_id(folder):
            return False
        current_ids = [self.clip_id(clip) for clip in clips]
        return current_ids == self.preview["clip_ids"]

    def on_apply(self, _event):
        target_tc = self.items["timecodeField"].Text.strip()
        if not valid_timecode(target_tc):
            self.set_status("Invalid timecode. Use HH:MM:SS:FF, e.g. 00:00:00:00.")
            return

        if not self.items["confirmCheck"].Checked:
            self.set_status("Tick the confirmation checkbox before changing clip timecode.")
            return

        try:
            _project, media_pool, folder = self.get_context()
            scope = self.items["scopeCombo"].CurrentIndex
            clips, label = self.get_targets(media_pool, folder, scope)

            if not self.preview_is_current(media_pool, folder, scope, clips):
                self.clear_preview()
                self.set_status(
                    "The selected clips, bin, or scope changed after Preview. "
                    "Click Preview again before applying."
                )
                return

            changed = 0
            failed = []
            for clip in clips:
                try:
                    result = clip.SetClipProperty("Start TC", target_tc)
                    if result:
                        changed += 1
                    else:
                        failed.append(self.clip_name(clip))
                except Exception:
                    failed.append(self.clip_name(clip))

            self.clear_preview()
            if failed:
                self.set_status(
                    "Done. Updated {0}/{1} {2} to {3}.\n"
                    "Could not update {4}: {5}\n"
                    "Verify a clip in Clip Attributes, then save the Resolve project."
                    .format(
                        changed,
                        len(clips),
                        label,
                        target_tc,
                        len(failed),
                        ", ".join(failed[:8]),
                    )
                )
            else:
                self.set_status(
                    "Done. Updated {0}/{0} {1} to {2}.\n"
                    "Verify a clip in Clip Attributes, then save the Resolve project."
                    .format(changed, label, target_tc)
                )
        except Exception as exc:
            self.set_status("Update failed: {0}".format(exc))

    def on_close(self, _event):
        self.dispatcher.ExitLoop()

    def run(self):
        self.window.Show()
        self.dispatcher.RunLoop()
        self.window.Hide()


if __name__ == "__main__":
    try:
        BatchStartTCApp().run()
    except Exception as error:
        try:
            print("{0} failed: {1}".format(SCRIPT_TITLE, error))
        except Exception:
            pass
        raise
