#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Make Episode Bins for DaVinci Resolve — v1.0
Run from: Workspace > Scripts > Utility > ColorSpeck > Make Episode Bins

Builds a numbered run of Media Pool bins (EP01 ... EP20) inside the bin that is
currently open on the Media page, each with the same set of subfolders (FT by
default). Existing bins are never duplicated or replaced: a run over a folder
that already holds EP01-EP05 adds EP06 onward, and fills in any subfolder that
is missing from the ones already there.

Preview lists exactly what will be created before anything is written.
"""

SCRIPT_TITLE = "Make Episode Bins"

# --- palette (shared with the other tools in this set) -----------------------
BG = "#1b1b1d"
PANEL = "#232327"
FIELD = "#2a2a30"
LINE = "#3a3a42"
TEXT = "#d9d9de"
MUTED = "#8b8b94"
ACCENT = "#7ea8d8"
OK = "#7fb069"
BAD = "#d2686c"

WINDOW_QSS = """
* {{ color: {text}; }}
QWidget {{ background-color: {bg}; }}
QLabel {{ background-color: transparent; }}
QLineEdit, QComboBox, QTextEdit, QSpinBox {{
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
        fusion_obj = fusion  # noqa: F821
    except NameError:
        fusion_obj = resolve_obj.Fusion()

    try:
        bmd_obj = bmd  # noqa: F821
    except NameError as exc:
        raise RuntimeError(
            "This window needs Resolve's internal UI API. Run it from "
            "Workspace > Scripts, not an external terminal."
        ) from exc

    return resolve_obj, fusion_obj, bmd_obj


def as_list(value):
    if not value:
        return []
    if isinstance(value, dict):
        return list(value.values())
    return list(value)


class MakeEpisodeBinsApp(object):
    def __init__(self):
        self.resolve, self.fusion, self.bmd = get_resolve_context()
        self.ui = self.fusion.UIManager
        self.dispatcher = self.bmd.UIDispatcher(self.ui)
        self.plan = None

        ui = self.ui
        mono = ui.Font({"Family": "Consolas", "PixelSize": 13})

        # Layout rule: never cap the height of anything holding text. A
        # MaximumSize shorter than the wrapped text makes rows overlap and
        # pushes the button bar off the bottom of the window.
        def row(label_text, control, hint=None, height=30):
            children = [
                ui.Label({
                    "Text": label_text,
                    "MinimumSize": [104, height],
                    "MaximumSize": [104, height],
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

        def hint(text_value, width=280):
            return ui.Label({
                "Text": text_value,
                "StyleSheet": "color: %s;" % MUTED,
                "MinimumSize": [width, 26], "MaximumSize": [16777215, 30],
            })

        self.window = self.dispatcher.AddWindow(
            {
                "ID": "MakeEpisodeBinsWindow",
                "WindowTitle": SCRIPT_TITLE,
                "Geometry": [240, 120, 760, 680],
                "Spacing": 0,
                "Margin": 0,
                "StyleSheet": WINDOW_QSS,
            },
            [
                ui.VGroup(
                    {"Spacing": 10, "Margin": 18},
                    [
                        ui.Label({
                            "Text": "Make Episode Bins",
                            "StyleSheet": "font-size: 17px; font-weight: 600;",
                            "MinimumSize": [0, 26], "MaximumSize": [16777215, 26],
                        }),
                        ui.Label({
                            "Text": "Creates a numbered run of bins inside the bin open on the "
                                    "Media page, each with the same subfolders. Bins that "
                                    "already exist are left alone.",
                            "WordWrap": True,
                            "StyleSheet": "color: %s;" % MUTED,
                            "MinimumSize": [0, 40], "MaximumSize": [16777215, 60],
                        }),
                        ui.VGap(2),
                        row("Project", ui.Label({"ID": "projectLabel", "Text": "-",
                                                 "Font": mono})),
                        row("Create inside", ui.Label({"ID": "binLabel", "Text": "-",
                                                       "Font": mono})),
                        ui.VGap(4),
                        row("Prefix",
                            ui.LineEdit({"ID": "prefixField", "Text": "EP", "Font": mono,
                                         "MinimumSize": [120, 28],
                                         "MaximumSize": [120, 28]}),
                            hint("EP, SC, REEL — anything before the number")),
                        row("From",
                            ui.HGroup(
                                {"Spacing": 8, "MinimumSize": [0, 28],
                                 "MaximumSize": [16777215, 28]},
                                [
                                    ui.LineEdit({"ID": "startField", "Text": "1", "Font": mono,
                                                 "MinimumSize": [70, 28],
                                                 "MaximumSize": [70, 28]}),
                                    ui.Label({"Text": "to", "MinimumSize": [22, 28],
                                              "MaximumSize": [22, 28],
                                              "StyleSheet": "color: %s;" % MUTED,
                                              "Alignment": {"AlignHCenter": True,
                                                            "AlignVCenter": True}}),
                                    ui.LineEdit({"ID": "endField", "Text": "20", "Font": mono,
                                                 "MinimumSize": [70, 28],
                                                 "MaximumSize": [70, 28]}),
                                    ui.HGap(0, 1),
                                ],
                            )),
                        row("Digits",
                            ui.ComboBox({"ID": "digitsCombo",
                                         "MinimumSize": [150, 28],
                                         "MaximumSize": [150, 28]}),
                            hint("zero padding on the number")),
                        row("Subfolders",
                            ui.LineEdit({"ID": "subsField", "Text": "FT", "Font": mono,
                                         "PlaceholderText": "FT, VFX, EXPORT",
                                         "MinimumSize": [280, 28],
                                         "MaximumSize": [280, 28]}),
                            hint("comma separated, made inside every bin", 240)),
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
                            "PlainText": "Open the target bin on the Media page, set the range, "
                                         "then click Preview.",
                            "ReadOnly": True,
                            "Font": mono,
                            "MinimumSize": [0, 190],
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
                                ui.Button({"ID": "createButton", "Text": "Create bins",
                                           "MinimumSize": [140, 34], "MaximumSize": [140, 34],
                                           "StyleSheet": "background-color: %s; color: #14181a;"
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
        for label in ("1  (EP1)", "2  (EP01)", "3  (EP001)"):
            self.items["digitsCombo"].AddItem(label)
        self.items["digitsCombo"].CurrentIndex = 1

        self.window.On.MakeEpisodeBinsWindow.Close = self.on_close
        self.window.On.closeButton.Clicked = self.on_close
        self.window.On.refreshButton.Clicked = self.on_refresh
        self.window.On.previewButton.Clicked = self.on_preview
        self.window.On.createButton.Clicked = self.on_create

        self.refresh_context()

    # ------------------------------------------------------------------ helpers
    def set_status(self, message):
        self.items["statusLog"].PlainText = message

    def clear_plan(self):
        self.plan = None
        self.items["confirmCheck"].Checked = False
        self.items["confirmCheck"].Enabled = False
        self.items["confirmCheck"].Text = "Run Preview to unlock the confirmation."

    def context(self):
        manager = self.resolve.GetProjectManager()
        project = manager.GetCurrentProject() if manager else None
        if not project:
            raise RuntimeError("No Resolve project is currently open.")
        media_pool = project.GetMediaPool()
        if not media_pool:
            raise RuntimeError("Could not access the Media Pool.")
        folder = media_pool.GetCurrentFolder()
        if not folder:
            raise RuntimeError("No active Media Pool bin. Open the Media page and pick a bin.")
        return project, media_pool, folder

    def read_settings(self):
        prefix = self.items["prefixField"].Text.strip()
        subs = [part.strip() for part in self.items["subsField"].Text.split(",")]
        subs = [part for part in subs if part]
        digits = int(self.items["digitsCombo"].CurrentIndex) + 1

        try:
            start = int(self.items["startField"].Text.strip())
            end = int(self.items["endField"].Text.strip())
        except ValueError:
            raise RuntimeError("From and to must be whole numbers.")

        if start > end:
            start, end = end, start
        if start < 0:
            raise RuntimeError("Numbering cannot start below 0.")
        if end - start + 1 > 200:
            raise RuntimeError("That is more than 200 bins. Narrow the range.")
        if not prefix and digits == 1:
            raise RuntimeError("With no prefix the bins would be named 1, 2, 3 — add a prefix.")

        names = ["%s%0*d" % (prefix, digits, number) for number in range(start, end + 1)]
        return names, subs

    @staticmethod
    def subfolder_map(folder):
        result = {}
        try:
            children = as_list(folder.GetSubFolderList())
        except AttributeError:
            children = as_list(folder.GetSubFolders())
        for child in children:
            try:
                result[child.GetName()] = child
            except Exception:
                pass
        return result

    # ------------------------------------------------------------------ actions
    def refresh_context(self):
        self.clear_plan()
        try:
            project, _media_pool, folder = self.context()
            self.items["projectLabel"].Text = project.GetName()
            self.items["binLabel"].Text = folder.GetName()
            self.set_status("Ready. Set the range and subfolders, then click Preview.")
        except Exception as exc:
            self.items["projectLabel"].Text = "-"
            self.items["binLabel"].Text = "-"
            self.set_status("Error: %s" % exc)

    def on_refresh(self, event):
        self.refresh_context()

    def on_preview(self, event):
        self.clear_plan()
        try:
            _project, _media_pool, folder = self.context()
            names, subs = self.read_settings()
            existing = self.subfolder_map(folder)

            to_create = [name for name in names if name not in existing]
            to_fill = []
            for name in names:
                if name in existing:
                    present = self.subfolder_map(existing[name])
                    missing = [sub for sub in subs if sub not in present]
                    if missing:
                        to_fill.append((name, missing))

            self.plan = {
                "bin": folder.GetName(),
                "names": names,
                "subs": subs,
                "to_create": to_create,
                "to_fill": to_fill,
            }

            lines = ["Inside: %s" % folder.GetName(),
                     "Range: %s ... %s  (%d bin(s))" % (names[0], names[-1], len(names)),
                     "Subfolders in each: %s" % (", ".join(subs) if subs else "(none)"),
                     ""]
            if to_create:
                lines.append("New bins to create: %d" % len(to_create))
                lines.append("  " + ", ".join(to_create[:24])
                             + ("  ..." if len(to_create) > 24 else ""))
            else:
                lines.append("New bins to create: none, all of them already exist.")
            if to_fill:
                lines.append("")
                lines.append("Existing bins missing a subfolder: %d" % len(to_fill))
                for name, missing in to_fill[:12]:
                    lines.append("  %s -> add %s" % (name, ", ".join(missing)))
                if len(to_fill) > 12:
                    lines.append("  ... and %d more" % (len(to_fill) - 12))

            total = len(to_create) * (1 + len(subs)) + sum(len(m) for _n, m in to_fill)
            if total == 0:
                lines.append("")
                lines.append("Nothing to do — the structure is already there.")
                self.set_status("\n".join(lines))
                return

            lines.append("")
            lines.append("Total folders to add: %d. Tick the confirmation, then Create bins."
                         % total)
            self.items["confirmCheck"].Enabled = True
            self.items["confirmCheck"].Text = ("I understand: add %d folder(s) under %s."
                                               % (total, folder.GetName()))
            self.set_status("\n".join(lines))
        except Exception as exc:
            self.set_status("Preview failed: %s" % exc)

    def on_create(self, event):
        if not self.plan:
            self.set_status("Click Preview first.")
            return
        if not self.items["confirmCheck"].Checked:
            self.set_status("Tick the confirmation checkbox before creating bins.")
            return

        try:
            _project, media_pool, folder = self.context()
        except Exception as exc:
            self.set_status("Error: %s" % exc)
            return

        if folder.GetName() != self.plan["bin"]:
            self.clear_plan()
            self.set_status("The current bin changed after Preview. Run Preview again.")
            return

        subs = self.plan["subs"]
        created_bins = 0
        created_subs = 0
        failed = []

        for name in self.plan["names"]:
            existing = self.subfolder_map(folder)
            target = existing.get(name)
            if target is None:
                target = media_pool.AddSubFolder(folder, name)
                if not target:
                    failed.append(name)
                    continue
                created_bins += 1

            present = self.subfolder_map(target)
            for sub in subs:
                if sub in present:
                    continue
                if media_pool.AddSubFolder(target, sub):
                    created_subs += 1
                else:
                    failed.append("%s/%s" % (name, sub))

        self.clear_plan()
        lines = ["Done.",
                 "Bins created: %d" % created_bins,
                 "Subfolders created: %d" % created_subs]
        if failed:
            lines.append("")
            lines.append("Resolve refused %d folder(s):" % len(failed))
            lines.append("  " + ", ".join(failed[:20]))
            lines.append("A name that already exists elsewhere in the pool is the usual cause.")
        lines.append("")
        lines.append("Click Refresh, or reopen the bin on the Media page, to see them.")
        self.set_status("\n".join(lines))

    def on_close(self, event):
        self.dispatcher.ExitLoop()

    def run(self):
        self.window.Show()
        self.dispatcher.RunLoop()
        self.window.Hide()


if __name__ == "__main__":
    try:
        MakeEpisodeBinsApp().run()
    except Exception as error:
        try:
            print("%s failed: %s" % (SCRIPT_TITLE, error))
        except Exception:
            pass
        raise
