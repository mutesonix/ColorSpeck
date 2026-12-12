# Resolve Utility Scripts — ชุดรวม (v2)

## โครงไฟล์

```
Utility/
├── Apply Grade/
│   ├── _ApplyGradeCore.luainc            ← logic ทั้งหมดอยู่ไฟล์นี้ไฟล์เดียว
│   ├── Apply Grade - Same Clip Name.lua      (launcher 6 บรรทัด)
│   ├── Apply Grade - Same File Name.lua      (launcher)
│   └── Apply Grade - Same Source Media.lua   (launcher)
├── Timeline Tools/
│   ├── Mark Speed Clips.lua
│   └── Clear Speed Marks.lua
├── Batch_Start_TC.py                     ← UI ใหม่ logic เดิม
└── Auto Balance Pregrade.py              ← ตัวใหม่
```

ก๊อปทั้งโฟลเดอร์ลง:

- Windows: `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility\`
- macOS: `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility/`

แล้ว restart Resolve หรือกด Workspace > Scripts > Reload

## เรื่อง keyboard shortcut

Resolve ผูก shortcut กับ **ไฟล์สคริปต์** ไม่ใช่กับ argument ที่ส่งเข้าไป
เพราะงั้น "รวมเป็นไฟล์เดียว" แบบตรงตัวจะเหลือ shortcut ได้แค่อันเดียว
ที่ทำให้จริง ๆ คือ: logic รวมอยู่ `_ApplyGradeCore.luainc` ไฟล์เดียว
แล้วมี launcher 3 ตัว ตัวละ 6 บรรทัด ที่แค่ตั้งโหมดแล้ว `dofile()` core
แก้ behaviour ที่ core ที่เดียว มีผลทั้ง 3 โหมด และยังผูก shortcut ได้ 3 ปุ่ม

ตั้ง shortcut: `DaVinci Resolve > Keyboard Customization` (Ctrl+Alt+K)
พิมพ์ชื่อสคริปต์ในช่อง search แล้วใส่ปุ่ม

นามสกุล `.luainc` ตั้งใจใช้ เพื่อให้ core ไม่ไปโผล่ในเมนู Scripts

## Apply Grade (3 โหมด)

วางเพลย์เฮดบนคลิปที่เกรดแล้ว (อยู่หน้า Color จะชัวร์สุด) กด shortcut
สคริปต์จะ `CopyGrades()` ไปทุกคลิปในไทม์ไลน์ที่ match key เดียวกัน
ผลลัพธ์ออกที่ Console (Workspace > Console)

พฤติกรรมเหมือน v1.1/v1.2 เป๊ะ ไม่ได้แก้ตรรกะ
ถ้าอยากได้ .txt report กลับมา เปิด `APPLY_GRADE_WRITE_REPORT = true` ใน launcher

## Mark Speed Clips

หา VIDEO clip ทุกตัวที่ speed ไม่ใช่ 100% (slow, fast, freeze, reverse) แล้ว:

- ติดธง **แดง** ที่คลิปติด speed
- ติดธง **เขียว** ที่คลิป 100%
- ปัก marker บนไทม์ไลน์ตรงหัวคลิปที่ติด speed พร้อม % ในโน้ต
- print ตารางลง Console

`Clear Speed Marks.lua` ลบเฉพาะธง/marker ที่สคริปต์นี้สร้าง (marker ใช้ customData `SPEEDMARK`)

### เรื่อง select / deselect — ทำตรง ๆ ไม่ได้

Resolve scripting API **ไม่มี** คำสั่ง select หรือ deselect คลิปบนไทม์ไลน์เลย
ไม่มีทางอ้อมด้วย ตัวที่ใกล้ที่สุดคือธง แล้วใช้ UI กรอง:

หน้า Color > dropdown "Clips" เหนือ thumbnail timeline > **Flag > Red**
= เหลือแต่คลิปติด speed / เลือก Green = เหลือแต่คลิปปกติ
จากนั้น Ctrl+A ในนั้นได้เลย ซึ่งใช้งานได้จริงกว่า selection ในหน้า Edit

### ข้อจำกัดที่ต้องรู้

- วัดจาก "source frame ที่ใช้ / duration บนไทม์ไลน์" เพราะ API ไม่เปิด retime curve
  **speed ramp ที่เฉลี่ยแล้วได้ 100% พอดี จะจับไม่ได้**
- 60p ในไทม์ไลน์ 24p ที่ conform ธรรมดา ไม่ถูกนับเป็น slow motion
  (`CONFORM_AWARE = true` หัวไฟล์ ปิดได้ถ้าอยากให้นับ)
- Title / generator / adjustment clip / Fusion comp วัดไม่ได้ → เข้าช่อง "Not measurable"
- tolerance 1% กันเศษเฟรมบนคลิปยาว ปรับที่ `SPEED_TOLERANCE`

## Batch Start TC v2.0

**แก้แค่หน้าตา** context/preview/verify/apply เหมือนเดิมทุกบรรทัด
ของใหม่: layout เป็นแถบ, ช่อง TC เป็น monospace 22px, ปุ่ม preset 3 ปุ่ม,
เช็คฟอร์แมตสดขณะพิมพ์, status เป็น TextEdit เลื่อนได้
flow เดิม: Preview → ติ๊ก confirm → Set Start TC และยัง re-verify ว่า selection
ไม่เปลี่ยนหลัง preview

## Auto Balance Pregrade

### วิธีอ่านภาพ (ตอบเรื่อง "อ่านจาก waveform")

API อ่าน scope ไม่ได้ และอ่าน pixel ไม่ได้เลย ทางที่ใช้จริงคือ:
grab still ของคลิปจาก Gallery (= decode + color management ของ Resolve เอง
ภาพเดียวกับที่ Waveform/Parade โชว์) → export เป็น PPM → ทำ histogram
ต่อ channel ใน Python เอง (ไม่ต้องลง numpy / ffmpeg / lib อะไรเพิ่ม)

### ต่างจาก Auto Balance ของ Resolve ยังไง

Auto ของ Resolve เกาะ min/max สัมบูรณ์ → hot pixel เม็ดเดียวหรือ specular จุดเดียว
กำหนดจุดดำ/จุดขาวให้ทั้งช็อต เลยได้ผลมั่ว ๆ

ตัวนี้ใช้ **percentile 10 กับค่าเฉลี่ย** ของแต่ละ channel เป็นจุดอ้าง
แล้ว fit เป็น CDL: จุดดำไปที่ black target, ค่าเฉลี่ยไปที่ mid target
ทั้ง 3 channel → ได้จุดดำ neutral + midtone neutral ในทีเดียว
ตัด outlier ออกด้วย ไม่นับขอบภาพ 10% (letterbox / vignette ไม่มากวน)

กันพังเพิ่ม:

- gain cap 2.5x — fit ที่ขอ 5x ใส่แล้วช็อตเจ๊ง
- ถ้าจะทะลุ clip ceiling จะ **สเกลทั้ง 3 channel ลงเท่ากัน** แล้วคำนวณ offset ใหม่
  ไม่ clamp แยก channel (clamp แยกคือเหตุที่ auto ทั่วไปทำ WB เพี้ยนกลับมา)
- ถ้า source แบน/เป็น log จนต้องหั่น fit ต่ำกว่า 50% จะเปลี่ยนไปใช้โหมด mid only
  เองแล้วเขียนบอกในรายงาน
- สไลเดอร์ White balance / Exposure แยกกัน ลดน้ำหนักได้เป็น %

### ผลลัพธ์ไปอยู่ไหน

node 1 ของ Color Version ชื่อ `PREGRADE_AUTO` (สร้างใหม่ให้)
เกรดเดิมไม่ถูกทับ ทำงานต่อได้เลย: ต่อ node 2 ขึ้นไปเป็นงาน creative
หรือสลับ version เทียบก่อน/หลัง ปุ่ม `Remove PREGRADE_AUTO` ลบทิ้งได้ทั้ง track

### ขั้นตอนใช้

1. เปิดหน้า Color
2. เลือก Target: คลิปที่เพลย์เฮด หรือทุกคลิปใน V1 / V2 / ...
3. กด **Analyse** อ่านตัวเลขในรายงานก่อน (before RGB / after RGB / slope)
4. พอใจแล้วกด **Analyse + apply**

ค่าตั้งต้น: mid 43.5 IRE (mid grey), black 2.0 IRE (ไม่ให้ crush), ceiling 98 IRE

- ฟุตเทจ 709 / กล้องปกติ → โหมด **Black + mid** WB 100%
- ฟุตเทจ log (S-Log3, V-Log, C-Log) ที่ยังไม่ใส่ CST/LUT → โหมด **Mid only**
  หรือใส่ CST ก่อนแล้วรันทีหลัง จะได้ผลตรงกว่า
- ช็อตที่ตั้งใจให้มีสี (sunset, ไฟสีเดียว) → ลด WB เหลือ 50–70%
  ไม่งั้น grey-world assumption จะลากสีที่ตั้งใจออกหมด

### ข้อจำกัด

- **grey-world assumption**: บังคับให้ค่าเฉลี่ยเฟรมเป็นเทากลาง ผิดกับช็อตที่ตั้งใจมีสีเดียว
  → ใช้สไลเดอร์ WB ลดน้ำหนัก หรือรันเป็นช็อต ๆ
- อ่านจาก output ที่เพลย์เฮด → คลิปที่มีคลิปทึบทับอยู่ track บนวัดไม่ได้ (ขึ้นใน Skipped)
- เกรดที่มีอยู่แล้วใน version ที่วัด จะติดไปในค่าที่วัดด้วย
  แต่ node 1 ถูกรีเซ็ตเป็น identity ก่อนวัดทุกครั้ง รันซ้ำจึงลู่เข้า ไม่ทับซ้อน
- วัด 1 เฟรม (กลางคลิป) ต่อคลิป ช็อตที่แสงเปลี่ยนกลางช็อตต้องจัดมือ
- grab still คลิปละ ~1 วินาที ทั้งไทม์ไลน์ 200 คลิปคือ ~3 นาที
  progress ดูที่ Console
- drop-frame timecode รองรับแล้ว แต่ถ้า frame rate แปลก ๆ เทสต์คลิปเดียวก่อนรันทั้งเส้น
