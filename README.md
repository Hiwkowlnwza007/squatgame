# Form Quest — ส่วนตรวจท่าสควอช (Python)

โปรแกรม Python ที่ดูผู้เล่นผ่านเว็บแคม 1 ตัว (ตั้งเฉียง 30–45°) นับรอบสควอช ตรวจท่า 10 ข้อ (Myer et al. 2014)
แล้ว **ส่งผลให้เกม (Unity) ทันทีที่จบแต่ละรอบ** ถ้ารอบไหนผิด จะตัดคลิปสโลว์ที่บอกว่า "ผิดตรงไหน" เก็บไว้ให้เกมเล่นตอนจบ

> สถานะ: ทดสอบกับคลิปและกล้องสดจำลองแล้ว **ยังไม่ได้ทดสอบกับคนจริงหน้ากล้องเดโม** และค่าเกณฑ์ยังเป็นค่าประมาณ
> ดู `PROGRESS.md` (ส่วนที่ทดสอบแล้ว/ยังไม่ได้ทดสอบ) และ `TODO_real_world.pdf`

---

## สำหรับคนทำ Unity — อ่านแค่นี้ก่อน

**1. รันโปรแกรม** (Python 3.12, ติดตั้งแพ็กเกจตาม "ติดตั้ง" ด้านล่าง):

```
.venv\Scripts\python.exe squat_detector.py --source 0 --mode oblique --no-turns --udp 127.0.0.1:5005
```
โปรแกรมเริ่มที่หน้า **MENU** — ผู้เล่นกางแขน T ค้าง 1 วิ หรือเกมส่งคำสั่ง `start` ผ่าน `--cmd-port 5006` (ใส่ `--start-now` เพื่อข้ามเมนู) แล้วผ่าน PREP → CALIBRATE → PLAY; `--no-turns` = เกมนับเทิร์น/ดาเมจเอง (ไม่มี `turn_end`)

**2. ฟังข้อมูล:** โปรแกรมส่ง **JSON 1 บรรทัดต่อ 1 event** (UTF-8) ทาง UDP ไปที่ `127.0.0.1:5005` (และพิมพ์ stdout ด้วย)
รูปแบบทุก event และตัวอย่างอยู่ใน **`PROTOCOL.md`** — event ที่เกมต้องใช้:

| event | ความหมาย | เกมทำอะไร |
|---|---|---|
| `rep` | ผู้เล่นสควอชจบ 1 ครั้ง (ส่งทันที) มี `correct` true/false, `quality` PERFECT/GOOD/BAD, `damage` 1.0/0.5/0 | ตัดสินการโจมตี/ป้องกันของรอบนั้น |
| `rep_start` | ผู้เล่นเริ่มย่อ | (ถ้าต้องการ) ใช้ทำแอนิเมชัน |
| `rep_rejected` | ย่อแล้วแต่รอบนี้ไม่นับ (`reason`, `message` ไทย) — ปิดท้าย `rep_start` เสมอถ้าไม่มี `rep` | โชว์ `message` ไม่หักเลือด ไม่นับครั้ง |
| `calib_status` | ระหว่าง Calibrate: `message` ไทย (เช่น "ยืนตรงก่อน เหยียดเข่าให้สุด") + `progress` | โชว์ข้อความให้ผู้เล่นทำตาม |
| `clip_ready` | ไฟล์คลิปรอบที่ผิดเขียนเสร็จ (ช้ากว่า `rep` ได้หลายวินาทีถึงหลายสิบวินาที ขึ้นกับจำนวนคลิปที่ค้างคิว (คลิปละ ~6–10 วิ)) | เก็บพาธไว้ |
| `turn_end` | จบเทิร์น (นับได้ 3 ครั้ง หรือลองครบ 5) มี `coach_card` — **เฉพาะโหมดที่ Python คุมเทิร์น; ถ้าใช้ `--no-turns` จะไม่มี** | โชว์ Coach card |
| `tracking_lost` / `camera_lost` | มองไม่เห็นผู้เล่น/กล้องหลุด | หยุดเกมและเตือน **ไม่หักเลือด** (กลับมาเองเมื่อเห็นตัวอีกครั้ง `camera_ok`) |
| `state` | เปลี่ยนสถานะ MENU / PREP / CALIBRATE / PLAY / PAUSED / LOST / TURN_END | แสดงข้อความตามสถานะ |
| `pointer` | ตำแหน่งมือ (0–1) ช่วงเมนู — **UDP เท่านั้น** | ใช้เป็นเมาส์ |
| `gesture` | ทำท่าสัญญาณครบ: `start` (กางแขน T ค้าง 1 วิ), `pause` (สองมือเหนือหัวค้าง 1 วิ) | เริ่ม/พักเกม |

**3. คลิปที่ผิด:** เมื่อจบเกม อ่าน **`clips/index.json`** (รายการคลิปทั้งเซสชัน: `rep_id`, `path`, `duration_s`, `annotations`)
แล้วเล่นไฟล์ `.mp4` ตามพาธ (H.264, 30 fps, ด้านสั้น 480 px, ยาว ~4–10 วิ/คลิป) คำอธิบายภาษาไทย ไฮไลต์ และสโลว์ **ฝังอยู่ในภาพแล้ว** เกมแค่เล่นไฟล์
`annotations` ใช้วาดข้อความ/ไทม์ไลน์เองเพิ่มได้ ไม่ต้องรอ UDP เพราะ index.json กันพลาด/เกมเปิดทีหลัง

**4. ลองโดยไม่ต้องมีกล้อง:** ใช้คลิปแทนกล้องได้ ส่ง event ให้เกมเหมือนกัน
```
.venv\Scripts\python.exe squat_detector.py --source testclips\mendeley\subject_003_squat_good_front.mp4 --auto-baseline --headless --udp 127.0.0.1:5005
```
(ต้องดึงคลิปก่อนด้วย `fetch_dataset.py` หรือใช้คลิปของคุณเอง; `--loop` เล่นวน)

### เทสโดยไม่ต้องมีกล้อง/ไม่ต้องเปิด Unity (ทำตามลำดับ)
1. ติดตั้งตามหัวข้อ "ติดตั้ง" ด้านล่าง แล้ว `git checkout mediapipe`
2. ได้คลิปทดสอบ 2 ทาง: (ก) คลิป Mixkit มีใน repo แล้วที่ `testclips/mixkit_52117.mp4` (เป็นท่าถูก ใช้เช็คการนับ/ส่ง event ได้ ไม่มีคลิปผิด และไม่ใช่กล้องตั้งนิ่ง; `mixkit_52082` ใช้ไม่ได้ เห็นตัวไม่พอหา baseline) หรือ (ข) ดึงชุดข้อมูลสควอช: `.venv\Scripts\python.exe fetch_dataset.py 3` (โหลดราว 1–2 นาที ได้ใน `testclips\mendeley\`)
3. **หน้าต่างที่ 1** (ตัวรับแทนเกม): `.venv\Scripts\python.exe udp_listen.py 5005`
4. **หน้าต่างที่ 2** (ตัวตรวจท่า เล่นคลิปแทนกล้อง):
   `.venv\Scripts\python.exe squat_detector.py --source testclips\mendeley\subject_003_squat_bad_front.mp4 --auto-baseline --headless --quiet --no-turns --udp 127.0.0.1:5005`
5. หน้าต่างที่ 1 จะพิมพ์ `REP #n correct=... quality=... ข้อที่ผิด=[...]`, `CLIP ...` ส่วนคลิปที่ผิดอยู่ที่ `clips\` พร้อม `clips\index.json`
6. ตัวอย่าง JSON จริงของทุก event: รันข้อ 4 โดยไม่ใส่ `--quiet` ดูที่ stdout หรือดู `PROTOCOL.md`
7. ถ้าเกมเขียนฝั่งรับเสร็จ ให้เปลี่ยนจากข้อ 3 เป็นเกมฟังพอร์ต 5005 แทน; ใส่ `--loop` เพื่อเล่นคลิปวนไม่หยุด
(ผลถูก/ผิดจากคลิปเหล่านี้ใช้ดูว่าระบบทำงานครบ **ไม่ใช่ดูว่าตัดสินแม่น** — ค่าเกณฑ์ยังไม่จูน)

**สิ่งที่ต้องคุยกับฝั่ง Python:** UDP หรือ WebSocket, พอร์ต, โฟลเดอร์ `clips/`, เมนูให้ Unity วาดเอง (ใช้ `pointer`) หรือใช้ปุ่มฝั่ง Python
ถ้าเล่น mp4 H.264 ใน Unity ไม่ได้ บอกมา จะแปลงรูปแบบให้

---

## แผนที่ไฟล์ (เปิดไฟล์ไหนทำอะไร)

### โค้ดหลัก
| ไฟล์ | หน้าที่ |
|---|---|
| `squat_detector.py` | **โปรแกรมหลัก** อ่านกล้อง/คลิป รันสถานะเกม ส่ง event (UDP + stdout) เขียน `clips/index.json` ตัวเลือก: `--source` `--mode` (`oblique`/`front`) `--udp` `--cmd-port` (รับคำสั่งจากเกม) `--no-turns` (เกมคุมเทิร์นเอง) `--turn-end-s` `--clip-style` (`video`/`skeleton`) `--clips-dir` `--headless` `--loop` ดู `--help` |
| `squat_criteria.py` | **เกณฑ์ตรวจท่า 10 ข้อ** (1 ข้อ = 1 ฟังก์ชัน `check_XX`), Calibrate, ตัวนับรอบ, ตัดสินคุณภาพ (`rep_quality`), สร้างข้อมูลของ event `rep` (`rep_payload`), ค่าเกณฑ์ `TH` / `TH_MODE`, ข้อความแนะนำ `TIPS_TH` |
| `clip_recorder.py` | ตัดคลิปรอบที่ผิด: สโลว์ 0.4 เท่า หยุดภาพที่จุดผิด สปอตไลต์ ป้ายและคำอธิบายไทย (ปรับ `SLOW`, `HOLD_S` ที่บนไฟล์) |
| `sources.py` | แหล่งภาพ: ไฟล์คลิป, กล้องสด (ต่อใหม่เองเมื่อหลุด), กล้องสดจำลอง (`SimLiveSource`) |
| `body_control.py` | ควบคุมเมนูด้วยร่างกาย: ยกมือชี้ = เคอร์เซอร์ ค้าง 1.2 วิ = กด, ท่า T = เริ่ม, สองมือเหนือหัว = พัก |
| `session.py` | กติกาเทิร์น (นับ 3 ครั้ง ลองได้ 5 ครั้ง) และ Coach card |
| `udp_listen.py` | ตัวรับ event แทนเกม ไว้ทดสอบ (พิมพ์สรุปทีละบรรทัด) |
| `pose_landmarker_lite.task` | โมเดล MediaPipe (ต้องอยู่โฟลเดอร์เดียวกับโค้ด) |

### เอกสาร
| ไฟล์ | อ่านเมื่อ |
|---|---|
| `PROTOCOL.md` | **ฝั่ง Unity ต้องอ่าน** รูปแบบ event/JSON ทั้งหมด และ flow "บอสตี → สควอช → ผลทันที → คลิปตอนจบ" |
| `PROGRESS.md` | ดูว่าทำอะไรไปแล้ว ทดสอบอะไรแล้ว/ยังไม่ได้ทดสอบ ปัญหาที่ข้ามไว้ งานที่เหลือ |
| `REVIEW.md` | ผลตรวจโค้ดทั้งโปรเจกต์ (บั๊กที่เจอ เรียงตามความร้ายแรง สิ่งที่แก้แล้ว/ยังไม่แก้) |
| `TUNING.md` | คู่มือจูนค่าถูก/ผิด |
| `CLAUDE.md` | บริบทและการตัดสินใจของโปรเจกต์ (เหตุผลที่เลือกวิธีนี้ และสิ่งที่ห้ามทำ) |
| `TODO_real_world.pdf` | สิ่งที่ต้องทำในชีวิตจริง (กล้อง คลิป ผู้รู้ Unity) |

### ทดสอบและจูน
| ไฟล์ | หน้าที่ |
|---|---|
| `test_protocol.py` | **เทสต์สัญญากับ Unity**: รันโปรแกรมจริงกับคลิป ส่ง UDP จริง แล้วตรวจทุก event ตรงกับ `PROTOCOL.md` (JSON ถูกต้อง ฟิลด์ครบ ลำดับ ไฟล์คลิปเปิดได้) |
| `test_fixes.py`, `test_synthetic.py`, `test_session.py`, `test_body_control.py`, `test_live_sim.py` | ชุดทดสอบอัตโนมัติ (รันด้วย `.venv\Scripts\python.exe <ไฟล์>`) |
| `clip_test.py` | รันเกณฑ์กับคลิปเดียวแล้วดูผล |
| `tune_report.py` | รายงานจูนค่าจากคลิปชื่อ `good_*` / `bad<ID>_*` |
| `fetch_dataset.py`, `eval_dataset.py`, `tune_from_eval.py` | ดึงชุดข้อมูล Mendeley, ประเมินทั้งชุด, เสนอค่าเกณฑ์ |
| `tune_suggestions.json` | ผลเสนอค่าเกณฑ์ |
| `testclips/mendeley/ATTRIBUTION.md` | เครดิตชุดข้อมูล (CC BY 4.0) |

### ที่อื่นๆ
- `clips/` — คลิปผลลัพธ์ตอนรัน (สร้างเอง ไม่อยู่ใน git)

---

## ติดตั้ง
```
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```
โมเดลอยู่ใน repo แล้ว (`pose_landmarker_lite.task`) ถ้าหาย โหลดใหม่ได้ที่
https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task

(ต้องใช้ Python 3.12 — 3.13 ใช้กับ mediapipe ไม่ได้ ใน PowerShell อย่าพิมพ์ `python` เฉยๆ)

## ข้อมูล/ลิขสิทธิ์
คลิป Mixkit 3 ไฟล์ใน `testclips/` มาจาก mixkit.co (Mixkit Free License — **ตรวจสัญญาก่อนเผยแพร่ repo สาธารณะ**; ถ้าไม่แน่ใจ ให้ลบออกจาก repo)
คลิปทดสอบจากชุดข้อมูล Mendeley (CC BY 4.0) — ดู `testclips/mendeley/ATTRIBUTION.md`

## ข้อควรระวัง (เดิมจาก README ของทีม — ยังเป็นจริง)
เป็นต้นแบบที่ใช้กล้อง RGB ตัวเดียว ยังไม่ผ่านการยืนยันความแม่น ไม่ใช่การวินิจฉัยทางกายภาพ/ชีวกลศาสตร์
และไม่ใช่การประเมินเทคนิคสควอชแบบสมบูรณ์ ค่าเกณฑ์ต้องประเมินด้วยคลิปที่ผู้รู้ติดป้ายจากหลายคนก่อนอ้างผลใดๆ
เอกสาร Python video-mode API: https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker/python
