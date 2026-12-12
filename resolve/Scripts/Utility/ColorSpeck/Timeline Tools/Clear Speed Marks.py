#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Clear Speed Marks — launcher only.

Its own .py file so Resolve can bind a keyboard shortcut to it
(Keyboard Customization, search the script name). All the logic lives in
_SpeedCore.pyinc next to this file; the .pyinc extension keeps that out of the
Scripts menu. exec runs it in this module's globals so the `resolve` object
Resolve injects here stays visible to it.
"""

import os

SPEED_MODE = "clear"
CORE_FILE = "_SpeedCore.pyinc"


def _core_path():
    here = ""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
    except Exception:
        pass
    candidates = [os.path.join(here, CORE_FILE)] if here else []

    # Fallbacks, in case this build hides __file__ from menu-launched scripts.
    appdata = os.environ.get("APPDATA")
    programdata = os.environ.get("PROGRAMDATA")
    home = os.path.expanduser("~")
    sub = os.path.join("Blackmagic Design", "DaVinci Resolve")
    if appdata:
        candidates.append(os.path.join(appdata, sub, "Support", "Fusion", "Scripts",
                                       "Utility", "ColorSpeck", "Timeline Tools", CORE_FILE))
    if programdata:
        candidates.append(os.path.join(programdata, sub, "Fusion", "Scripts",
                                       "Utility", "ColorSpeck", "Timeline Tools", CORE_FILE))
    candidates.append(os.path.join(home, "Library", "Application Support", sub, "Fusion",
                                   "Scripts", "Utility", "ColorSpeck", "Timeline Tools", CORE_FILE))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


_path = _core_path()
if not _path:
    print("Clear Speed Marks: cannot find %s. Keep it in the same folder as this launcher."
          % CORE_FILE)
else:
    with open(_path, encoding="utf-8") as _handle:
        exec(compile(_handle.read(), _path, "exec"), globals())
