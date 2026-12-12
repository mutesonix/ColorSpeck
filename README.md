# ColorSpeck

Colour tools for DaVinci Resolve: scripts, a floating Dock and the Skin DCTL, installed and kept up to date by **ColorSpeck Manager**.

ColorSpeck · by LAB. x SUNN. (Trithaset Chaimongkol)

## Install (Windows)

Download **ColorSpeck-Setup.exe** from the [latest release](https://github.com/mutesonix/ColorSpeck/releases/latest) and run it, or paste this into PowerShell (no SmartScreen prompt):

```powershell
irm https://github.com/mutesonix/ColorSpeck/releases/latest/download/install-win.ps1 | iex
```

The Manager installs per user, with no admin rights. The DCTL folder lives in ProgramData, so Windows may ask once for permission.

| What | Where |
|---|---|
| Scripts | `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\ColorSpeck` |
| Color-page script | `...\Fusion\Scripts\Color\ColorSpeck` |
| DCTLs | `%PROGRAMDATA%\Blackmagic Design\DaVinci Resolve\Support\LUT\ColorSpeck` |
| Manager | `%LOCALAPPDATA%\Programs\ColorSpeck\ColorSpeck.exe` (Start menu: ColorSpeck) |
| Old copies it moved | `%APPDATA%\ColorSpeck\backup\<date>` |

Restart Resolve after installing.

## Updates

- The Manager checks GitHub every time it opens and, if you leave the option on, at Windows sign-in. It opens only when there's something new.
- The **ColorSpeck Dock** checks every 6 hours. Its last button (the arrow) turns red when an update is out, and clicking it opens the Manager.
- Updating downloads the new `ColorSpeck-Setup.exe` and installs it over the old one.

## What's inside

**DCTL** (Color page › OpenFX › ResolveFX Color › DCTL, then pick from the list)

- **ColorSpeck Skin**: finds skin by its angle on the vectorscope (skin tone line ≈ 123°) and pulls it back onto the line, so yellow skin and pink skin are both fixed in one node. Sliders: Show Mask, Skin Line Angle, Hue Width/Softness, Chroma Min/Max, Luma Min/Max, Protect Lips, Align to Skin Line, Target Hue Offset, Skin Saturation (minus = paler), Skin Lift, Amount. Put it **after** your CST/look (Rec.709 display image).
- **ColorSpeck Skin Matte**: the same qualifier, but it outputs the skin mask as **alpha** (Resolve 19.1+). Right-click the node › Use OFX Alpha, then use the key output, blurring or softening it with Resolve's own tools.

A DCTL works pixel by pixel. It selects skin by colour, so beige walls, wood or leather in the skin range get selected too. Tune it with Show Mask, or limit it with a window or Magic Mask.

**Scripts** (Workspace › Scripts › ColorSpeck)

ColorSpeck Dock · Grab Stills · Batch Start TC · Make Episode Bins · Auto Balance Pregrade · Apply Grade (Same Clip Name / Same File Name / Same Source Media) · Timeline Tools › Mark Speed Clips / Clear Speed Marks · conform. FCPXML Import · spread. Shot Group & Copy Grade · Color › Auto Neutral PreBalance

Notes on the scripts (Thai): [docs/scripts-notes_TH.md](docs/scripts-notes_TH.md)

## Repo layout

```
resolve/            what gets installed (mirrors Resolve's Support folder)
  Scripts/Utility/ColorSpeck/
  Scripts/Color/ColorSpeck/
  LUT/ColorSpeck/   *.dctl
manager/            ColorSpeck Manager (Go + WebView2), UI in ui.html
tools/build.sh      builds dist/ColorSpeck-Setup.exe (the payload is embedded)
.github/workflows/release.yml
VERSION, NOTES.md
```

## Releasing a new version

1. Change files in `resolve/` or `manager/`.
2. Bump `VERSION` and write `NOTES.md`.
3. Commit and push to `main`. The workflow builds `ColorSpeck-Setup.exe` and publishes release `v<VERSION>`. Every Manager and Dock sees it on its next check.

Build locally: `./tools/build.sh` (needs Go 1.24+ and `go install github.com/akavel/rsrc@latest`).
