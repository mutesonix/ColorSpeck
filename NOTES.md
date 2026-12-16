ColorSpeck 1.1.0

spread. 2.3
- New button "Copy เกรดไปช็อตจากไฟล์เดียวกัน": grade one shot and the grade goes to every other shot cut from the same camera file. On an editor export it reads the EP's FCPXML (EP.x.fcpxmld next to EP.x.mp4, found automatically, or pick it by hand) with the same parser as conform., so multicam angles are resolved to the file that is actually on screen. On a timeline of real camera files it uses each clip's own file. Without an XML it falls back to comparing frames, with a stricter threshold than the grouping step.
- The "กำลังแก้กลุ่ม" card also shows the source file of the selected shot and how many other shots come from it.

spread. 2.2
- iOS-style layout with big full-width buttons, no clipped Thai text.
- Thumbnail strip on every group, cached so regrouping is instant.
- Live "กำลังแก้กลุ่ม" card that follows the selected shot; the Copy button shows the group name and shot count.
- Stricter complete-linkage grouping on colour palette + layout, so a shot joins a group only if it matches every shot in it.
- Regroups when the slider is released.

ColorSpeck 1.0.1

- Credit is now "by SUNN." only (LAB. removed from the Manager, scripts and DCTLs).

1.0.0 — first release: ColorSpeck Manager (install, backup of old copies, update check, self-update), ColorSpeck Skin + Skin Matte DCTLs, Resolve scripts under Scripts › Utility › ColorSpeck, Dock with an update button.
