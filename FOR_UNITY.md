# สำหรับเพื่อนทำ Unity — ฝั่งตรวจท่าสควอช (Python)

Branch: `mediapipe` · ตัวตรวจท่า "ส่ง event ให้เกม" ผ่าน **UDP `127.0.0.1:5005`** (JSON 1 บรรทัดต่อ 1 event)

## ⚠️ เปลี่ยนแปลงล่าสุด (2026-12-01) — ฝั่ง Unity ควรรู้
1. **พาธคลิปเป็นพาธเต็มแล้ว** (`clip`, `clip_ready.path`, `index.json`) — ถ้าเคยต่อพาธเอง ให้ใช้ค่าที่ได้ตรงๆ
2. **`clips/index.json` ถูกล้างตอนเปิดโปรแกรม** — อ่านได้แค่คลิปของเซสชันปัจจุบัน (เดิมค้างของคนก่อน)
3. **event ใหม่ `rep_rejected`** — ผู้เล่นย่อแล้วแต่รอบไม่นับ มี `message` ภาษาไทยให้โชว์ (ไม่หักเลือด ไม่นับครั้ง)
4. **(ไม่บังคับ) เกมสั่ง Python ได้แล้ว**: รันด้วย `--cmd-port 5006 --turn-end-s 0` แล้วส่ง UDP `pause` / `resume` / `next_turn` / `start` / `recalibrate` / `quit` ไปที่ `127.0.0.1:5006` → เกมคุมจังหวะเทิร์นเองได้ (เดิม Python ข้ามเทิร์นเองหลัง 8 วิ) ไม่ใส่ = เหมือนเดิม
5. **(ไม่บังคับ) โหมดสอนทีละข้อ**: ส่ง UDP JSON `{"cmd":"tutorial_step","step":N}` (N=1..11 = ตรวจข้อ 1..N) ไปที่ `--cmd-port`; `get_tutorial` ขอข้อความสอนทั้ง 11 ขั้น (`scored=false` = ขั้นนั้นไม่มีข้อที่หักคะแนนได้ ไม่มีทาง failed — ตอนนี้ขั้น 1–4); `rep` จะนับเฉพาะข้อที่เลือก และมี `step_status` (`passed`/`failed`/`unmeasured`) ไว้ตัดสินผ่านขั้นสอน (ใช้กับ `--no-turns`) ดูหัวข้อ "โหมดสอน" ใน `PROTOCOL.md`; ข้อความ `detail` ใน `rep`/คลิปเป็นคำธรรมดาแล้ว (ข้อความองศาเดิมอยู่ที่ `detail_tech`) — Python ให้ข้อความ/ผลตรวจ ส่วนแอนิเมชันสอนโชว์ท่า Unity ทำเอง
5. เหลือมุมกล้องเดียวคือ `oblique` (กล้องเฉียง 30-45°) — `--mode front` / `front_side` ถูกเอาออกแล้ว
6. แก้บั๊ก: event `rep` หายถ้าเกมเปิด Python แล้วอ่าน stdout (เครื่องภาษาไทย) — ตอนนี้ UDP ส่งก่อนเสมอ
7. **(แนะนำ) เกมคุมเทิร์น/ดาเมจเอง → รันด้วย `--no-turns`**: Python แค่จับท่าแล้วส่ง `rep` ทุกครั้งที่ผู้เล่นสควอชจบ (ไม่มี `turn_end`/สถานะ TURN_END ไม่ข้ามเทิร์นเอง) เกมจับคู่กับตาบอส บันทึกผลเอง แล้วตอนจบเกมอ่าน `clips/index.json` โชว์คลิป
8. **event ใหม่ `calib_status`** (ระหว่าง Calibrate: `message` ไทยบอกผู้เล่นว่าต้องทำอะไร + `progress`) และ **`rep_rejected` reason `interrupted`** (ย่อแล้วแต่ถูกพัก/มองไม่เห็นตัว/กล้องหลุดกลางรอบ — ปิดท้าย `rep_start`); โปรแกรม**ลบ `rep*.mp4` เก่า**ตอนเปิด; `summary` ไม่มี NaN แล้ว **หมายเหตุ Unity (รอบ 12):** (ก) `calib_status.progress` อาจเป็น 0 นานๆ พร้อมข้อความ "กล้องช้าเกินไป…" (ยาวราว 100 ตัวอักษร อาจถูกตัดใน UI → ตรวจว่า label ไม่ตัดข้อความ); (ข) Lobby (`LobbyMenu.cs:80-81` → `SquatHandPointer.cs:100-107`) ส่ง `pause` ภายใน ~0.25 วิถ้าไม่มี pointer ตอน PREP/CALIBRATE และตั้งแต่รอบ 6 Python รับ `pause` ในสถานะนี้ → Calibrate ใน Lobby ถูกพักทันที (ไม่ค้าง; Battle ส่ง recalibrate ตอนเริ่มจึงกลับ PREP) แนะนำให้ Lobby ไม่ส่ง `pause` ตอน Python อยู่ PREP/CALIBRATE หรือใช้ `--external-menu`
9. คลิปรีวิวสั้นลง (ช่วงจริงไม่เกิน 4 วิ → คลิปราว 4–10 วิ); ถ้ารัน `--clip-style skeleton` จะไม่มีภาพผู้เล่นเลย (วาดโครงกระดูก+หัว/คอบนพื้นเรียบ)
รายละเอียด: `PROTOCOL.md`

## เกมต้องทำ 3 อย่าง
1. **ฟัง UDP พอร์ต 5005** แล้วอ่าน event (รายละเอียดทุกฟิลด์: `PROTOCOL.md`)
2. **เมื่อได้ `rep`** (ผู้เล่นสควอชจบ 1 ครั้ง ส่งทันที) → ดู `correct` / `damage` ตัดสินตาบอสนั้น
3. **ตอนจบเกม** อ่าน `clips/index.json` แล้วเล่นคลิป `.mp4` ของรอบที่ผิด (คำอธิบายไทย + สโลว์ ฝังในคลิปแล้ว) — คลิปสร้างทีละอัน (~2.7 วิ/คลิป วัดบนคลิปทดสอบ 15 fps ไม่ใช่กล้องจริง; ผิดติดกันถี่ ๆ ความหน่วงสะสม) **ให้รอจน `clip_ready` ครบทุก `rep` ที่ `clip_status="pending"` (หรือ `pending_clips` = 0) ก่อนอ่าน index**

## event ที่ต้องใช้
| event | ความหมาย | เกมทำอะไร |
|---|---|---|
| `calib_status` | ระหว่าง Calibrate: `message` ไทย (บอกผู้เล่นว่าต้องทำอะไร เช่น "ยืนตรงก่อน เหยียดเข่าให้สุด") + `progress` 0–1 | โชว์ข้อความ **หมายเหตุ Unity (รอบ 12):** (ก) `calib_status.progress` อาจเป็น 0 นานๆ พร้อมข้อความ "กล้องช้าเกินไป…" (ยาวราว 100 ตัวอักษร อาจถูกตัดใน UI → ตรวจว่า label ไม่ตัดข้อความ); (ข) Lobby (`LobbyMenu.cs:80-81` → `SquatHandPointer.cs:100-107`) ส่ง `pause` ภายใน ~0.25 วิถ้าไม่มี pointer ตอน PREP/CALIBRATE และตั้งแต่รอบ 6 Python รับ `pause` ในสถานะนี้ → Calibrate ใน Lobby ถูกพักทันที (ไม่ค้าง; Battle ส่ง recalibrate ตอนเริ่มจึงกลับ PREP) แนะนำให้ Lobby ไม่ส่ง `pause` ตอน Python อยู่ PREP/CALIBRATE หรือใช้ `--external-menu` |
| `position_hint` | คำแนะนำตำแหน่งยืน (ชิดขอบ/ไกล/เท้าไม่ชัด) · `code`, `message` | โชว์ `message` ที่ขอบจอจนได้ `code: null` · **ไม่หยุดเกม ไม่หักเลือด** |
| `rep_rejected` | ย่อแล้วแต่รอบนี้ไม่นับ · `reason`, `message` | โชว์ `message` ไม่หักเลือด |
| `rep` | จบ 1 ครั้ง · `correct` true/false · `quality` PERFECT/GOOD/BAD · `damage` 1.0/0.5/0 · `annotations` (ผิดอะไร) | ตัดสินการโจมตี/ป้องกัน |
| `clip_ready` | คลิปรอบที่ผิดเขียนเสร็จ (ช้ากว่า `rep` ได้หลายวินาทีถึงหลายสิบวินาที ขึ้นกับจำนวนคลิปที่ค้างคิว (คลิปละ ~2.7 วิ ทำทีละอัน)) · `path` (null ถ้า `status="failed"`), **`status`** `ok`/`failed`, **`error`** (ข้อความสั้น ๆ เมื่อ failed) | เก็บไว้โชว์ตอนจบ; ถ้า failed ข้ามคลิปนั้น (ปิดโปรแกรมเกินเวลารอ: คลิปที่ **ค้างในคิว** ได้ `failed`; คลิปที่ **กำลังเขียนอยู่** ตอนนั้นจะไม่มี event และเหลือไฟล์ `.part`) |
| `clip_ready` (ฟิลด์เพิ่ม) | `captions_path` (JSON ข้อความ+ช่วงเวลาในวิดีโอ, ขนาด/ทิศภาพ; null ถ้าเขียนไม่ได้; มีใน `index.json` ด้วย) และ `text_burned_in` · รัน `--clip-text none` ถ้าจะวาดข้อความเองใน Unity · ภาพคลิปเป็นแนวตั้ง (portrait) ถ้าเห็นนอน ให้เช็คการหมุน/aspect ของ RawImage/VideoPlayer ฝั่ง Unity (ไฟล์ไม่มี rotation metadata) |
| `turn_end` | จบเทิร์น · `coach_card` = ข้อที่ผิดบ่อยสุด | โชว์ Coach card |
| `tracking_lost` / `camera_lost` | มองไม่เห็นคน / กล้องหลุด | **หยุดเกม เตือน ไม่หักเลือด** (`camera_ok` = กลับมา) |
| `state` | MENU / PREP / CALIBRATE / PLAY / PAUSED / LOST / TURN_END | แสดงข้อความตามสถานะ |
| `pointer` | ตำแหน่งมือ x,y (0–1) ช่วงเมนู (พิกัดภาพหลังหมุนแบบกระจก) · `state` · `reason` เมื่อ `active=false` ใน `--external-menu`: `no_pose`/`no_hand`/`camera_lost` | ใช้เป็นเมาส์ |
| `gesture` | `start` (กางแขน T ค้าง 1 วิ) / `pause` (สองมือเหนือหัว) | เริ่ม / พักเกม |

ตัวอย่าง `rep` (ย่อ):
```json
{"type":"rep","rep_id":3,"correct":false,"quality":"BAD","damage":0.0,
 "penalty_ids":[9],
 "annotations":[{"check_id":9,"name":"ความลึก","what_wrong":"ย่อไม่ลึกพอ สะโพกยังสูงกว่าเข่า","how_to_fix":"ย่อให้ลึกขึ้นอีกนิด ให้ต้นขาใกล้ขนานพื้น","start_s":7.9,"end_s":8.1}],
 "clip":"D:\\...\\clips\\rep003_9.mp4","clip_status":"pending"}   // พาธเต็ม (ใน JSON ตัว \\ ซ้ำสองตัว)
```

## ลองเทสเลย (ไม่ต้องมีกล้อง ไม่ต้องรอเกม)
```
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# หน้าต่าง 1: ตัวรับแทนเกม
.venv\Scripts\python.exe udp_listen.py 5005

# หน้าต่าง 2: เล่นคลิปแทนกล้อง (ใช้คลิป Mixkit ที่มีใน repo ได้เลย)
.venv\Scripts\python.exe squat_detector.py --source testclips\mixkit_52117.mp4 --auto-baseline --headless --quiet --no-turns --udp 127.0.0.1:5005
```
หน้าต่าง 1 จะพิมพ์ `REP #n correct=… ` (คลิป Mixkit ขาตั้งกว้างกว่าไหล่ (`mixkit_52117` ratio ≈1.56, `mixkit_52116` ≈1.28) จึง**ถูกข้อ 11 ผิดทุกรอบ → คาดว่าได้ `correct=false` `penalty_ids=[11]`** ใช้เช็คว่า event มาถึงเท่านั้น; ถ้ามีคลิปใน `try_clip\` ในเครื่อง (เช่น `try_clip\It-1F.mp4` → ผิดข้อ 9) ใช้ลองรอบผิดได้)
**อยากเห็นรอบผิด + คลิปสโลว์:** `.venv\Scripts\python.exe fetch_dataset.py 3` แล้วใช้ `--source testclips\mendeley\subject_002_squat_bad_diagonal.mp4` → คลิปอยู่ใน `clips\` + `clips\index.json` · รายละเอียดเต็มดู `README.md`

## ที่ต้องคุยกัน
- UDP พอไหม หรืออยากได้ **WebSocket**
- Unity **เล่นคลิป mp4 (H.264)** จากพาธไฟล์ได้ไหม (ถ้าไม่ได้ จะแปลงรูปแบบให้)
- เมนู: Unity วาดเองโดยใช้ `pointer` หรือใช้ปุ่มฝั่ง Python
- ใครเปิดโปรแกรม Python (Unity สั่งเปิด หรือเปิดแยก)

## ข้อควรรู้
ยังไม่ได้ทดสอบกับคนจริงหน้ากล้องสด และค่าเกณฑ์ตัดสินถูก/ผิดเป็นค่าประมาณ (ยังไม่จูน)
ผลจากคลิปทดสอบใช้ดูว่าระบบ **ทำงานครบ** ไม่ใช่ดูว่า **ตัดสินแม่**

## ตัวเลือก/event ที่เพิ่มมาล่าสุด — แยกว่าอะไรจำเป็น อะไรเป็นทางเลือก
**จำเป็นกับ Unity ตอนนี้ (ถ้าใช้เมนูของ Unity)**
- รัน Python ด้วย `--external-menu --start-now --no-turns --cmd-port 5006` — เมนูอยู่ที่เกม Python ไม่เล่นต่อ/พัก/เริ่มเองจากท่ามือ: ต้องรับ `gesture` `start` แล้วส่ง `{"cmd":"resume"}` เอง และรับ `gesture` `pause` แล้วส่ง `{"cmd":"pause"}` เอง
- `pointer` ฟิลด์ `reason` (`no_pose`/`no_hand` เฉพาะ external-menu; `camera_lost` ส่งเมื่อกล้องหลุดทุกครั้งที่มี `--udp`) และ `state`; พิกัด x,y อยู่ในภาพ "หลังหมุนแบบกระจก" (พรีวิว 8766 ของเพื่อนเป็นภาพ "ก่อนหมุน" ต่างกัน)
- `clip_ready` ต้องรับ `path = null` / `status = "failed"` (+ `error`)
- `--rotate` ตอนเปิด ต้องตรงกับปุ่ม Rotate ฝั่งเกม (หรือส่ง `{"cmd":"set_rotate","deg":90}` ตอนผู้เล่นกดปุ่ม — Python จะ recalibrate เอง)

**ทางเลือก (ไม่ใช้ก็เล่นได้)**
- `calibrated.rotate` / `calibrated.flip_source` (ไว้เช็คว่าตั้งตรงกัน), `--flip-source`
- `position_hint` (`code`, `message`) โชว์คำเตือนตำแหน่งยืนที่ขอบจอ — ไม่หยุดเกม
- `captions_path` / `text_burned_in` (`--clip-text none` ถ้าจะวาดข้อความเอง)

## เกณฑ์ที่นับโทษตอนนี้ (เทรนเนอร์ 2026-12-08)
นับโทษเฉพาะข้อ 5 (เข่า), 9 (ความลึก) และ 11 (ระยะเท้า) ข้ออื่นอยู่ใน `checks` เป็นข้อมูลประกอบ ไม่หักดาเมจ
- ข้อ 9 ผิดได้ 2 ทาง: ย่อไม่ลึกพอ และ **ย่อลึกเกินไป** (สะโพกต่ำกว่าเข่าเกิน 9 ซม. — `depth_too_deep_m` ค่าตั้งต้นจากตัวอย่างเดียว ยังไม่ผ่านผู้รู้ อาจเตือนท่าถูกเกิน)
- ข้อ 11: เท้ากางประมาณช่วงสะโพก ไม่เกินช่วงไหล่ (อัตราส่วน 0.5–1.25); ตอน Calibrate ใช้ช่วงเดียวกันเป็นด่านท่ายืน — ตีกลับทั้งกว้างเกิน (>1.25) และชิดเกิน (<0.5) **ไม่มีทางออกตามเวลา** — ผู้เล่นจะค้างที่ CALIBRATE จนกว่าจะยืนกางเท้าถูก (เกมต้องโชว์ `calib_status` ตลอดเพื่อบอกว่าต้องทำอะไร); event `calibrated` มี `stance_ratio` (มัธยฐานของตัวอย่างที่ใช้ทำ baseline หลังกรองเฟรมกว้างผิดปกติออก); ผู้เล่นที่ค้างที่ CALIBRATE ส่ง `{"cmd":"pause"}` ได้แล้ว (ใช้ได้ใน PREP/CALIBRATE ด้วย) และ `resume` จะกลับไป PREP เพื่อ Calibrate ใหม่
