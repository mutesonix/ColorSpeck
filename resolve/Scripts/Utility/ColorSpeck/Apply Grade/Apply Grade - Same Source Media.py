#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply Grade — Same Source Media (launcher only).

Its own .py file so Resolve can bind a keyboard shortcut to it: Resolve binds
shortcuts per script file, so there is one launcher per match mode. All the
logic lives in _ApplyGradeCore.pyinc next to this file; the .pyinc extension
keeps it out of the Scripts menu. exec runs it in this module's globals so the
`resolve`, `fusion` and `bmd` objects Resolve injects here stay visible to it.
"""

import os

APPLY_GRADE_MODE = "media_id"
CORE_FILE = "_ApplyGradeCore.pyinc"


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
                                       "Utility", "ColorSpeck", "Apply Grade", CORE_FILE))
    if programdata:
        candidates.append(os.path.join(programdata, sub, "Fusion", "Scripts",
                                       "Utility", "ColorSpeck", "Apply Grade", CORE_FILE))
    candidates.append(os.path.join(home, "Library", "Application Support", sub, "Fusion",
                                   "Scripts", "Utility", "ColorSpeck", "Apply Grade", CORE_FILE))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


_path = _core_path()
if not _path:
    print("Apply Grade: cannot find %s. Keep it in the same folder as this launcher."
          % CORE_FILE)
else:
    with open(_path, encoding="utf-8") as _handle:
        exec(compile(_handle.read(), _path, "exec"), globals())
