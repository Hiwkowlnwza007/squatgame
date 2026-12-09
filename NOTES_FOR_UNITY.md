# NOTES_FOR_UNITY.md — รายการที่ต้องแจ้งฝั่ง Unity (ฝั่ง Python ไม่แก้ไฟล์ Unity เอง)
อ้างไฟล์:บรรทัด จาก `origin/game` commit `68464b9` (อ่านจริงเมื่อ 2026-12-09) รายละเอียด event/คำสั่ง: `PROTOCOL.md`, `FOR_UNITY.md`

## ยังเหลือ (เพื่อนยังไม่ได้ทำ / ต้องยืนยัน)
- **U1 commit ที่ปักใน README เก่า** — `README.md` ยังปัก commit เก่า ให้อัปเดตเป็น commit ใหม่หลังเรา push
- **U7 ตัวเปิดหา `squat_detector.py`** — `Tools/run_live_camera.py:102` ค่าเริ่ม `detector_dir` = `Tools/MediaPipe` (ไม่มีใน repo) และ `:112` error ถ้าไม่เจอ; `SquatCameraControl.cs:149-153` ใช้ `Tools/MediaPipeCurrent` เฉพาะเมื่อมี `squat_detector.py` อยู่ในนั้น ไม่งั้นถอยไป `Tools/MediaPipe` โดยไม่เปิด `--external-menu` → บนเครื่องที่ไม่มีโฟลเดอร์นี้ (ไม่อยู่ใน git) จะไม่ได้เมนูมือแบบใหม่ ต้องวางสำเนา `squat_detector.py` ชุดปัจจุบันไว้ที่ `Tools/MediaPipeCurrent` (หรือแก้ให้ชี้โฟลเดอร์รากของ repo); พาธ Python ใน `Start-LiveCamera.cmd` เป็นของเครื่องเพื่อน
- **U8 `position_hint` (ไม่บังคับ)** — ถ้าอยากโชว์คำเตือนตำแหน่งยืนที่ขอบจอ ให้รับ event `position_hint` (`code`, `message`; `code:null` = ปกติ)
- **งานที่ไม่ใช่โค้ด** — ส่งให้เพื่อน: รูปตำแหน่งตั้งกล้อง, มุมเฉียง 30–45°, ตัวอย่างภาพต้นทางจากกล้อง (ก่อนหมุน/พลิก) เพื่อให้ตั้ง `--rotate`/`--flip-source` ถูก

## รายการใหม่จากการทดสอบฝั่ง Python (N1–N5)
- **N1 ปุ่ม Rotate กลางเกมไม่ถูกส่งให้ Python** — `SquatCameraOrientation.cs:44-48` เปลี่ยนค่า `PlayerPrefs` แล้วหมุนพรีวิวเท่านั้น (`SquatCameraPreview.cs:127-132`) ค่าที่ส่งให้ Python มีครั้งเดียวตอนเปิดกล้อง (`SquatCameraControl.cs:158,162` `--rotate`) ถ้าผู้เล่นกด Rotate ระหว่างเล่น พรีวิวกับตัวตรวจจะหมุนไม่ตรงกัน (คลิปรีเพลย์ก็หมุนตามตัวตรวจ ไม่ตามพรีวิว) แก้: ส่ง `{"cmd":"set_rotate","deg":N}` ทุกครั้งที่กดปุ่ม (ผ่าน `SquatPracticeReceiver.SendCommand`) — ฝั่ง Python ทดสอบแล้วว่าสลับกลางเซสชันได้ (หมุน 90/180/270 ได้คลิป MP4 ตั้งตรงขนาดถูก) **ยังไม่ได้วัดกรณีภาพกลับด้านซ้าย-ขวา (mirror/`--flip-source`)** เพราะไม่มีคลิปจากกล้องที่กลับด้านจริง: ถ้ากล้องเพื่อนแสดงภาพเหมือนกระจก ให้ส่งภาพตัวอย่างมาก่อน แล้วค่อยตั้ง `--flip-source`
- **N2 เวลารอ `clip_ready`** — วัดจากการซ้อมกับคลิปจริง (`unity_rehearsal.py`) ได้ ~2.6–3.5 วินาทีต่อรอบที่ผิด (นับจากส่ง `rep` ถึง `clip_ready`) `clip_ready` มีฟิลด์ `wait_s`; Python เขียน `timing.jsonl` ในโฟลเดอร์คลิปทุกรอบ UI ควรแสดง "กำลังเตรียมคลิป" และรับได้ว่า `clip_ready` มาช้ากว่า `rep` หลายวินาทีหรือไม่มาเลย (`SquatClipReview.cs:114-135` `MarkReady` รับ `failed` และ `path` ว่างได้แล้ว — ถูกต้อง)
- **N3 ปิดกล้อง: Python ต้องปิดให้ทันก่อนถูกฆ่า** — `SquatCameraControl.cs:287-289` ส่ง `quit` แล้ว `WaitForExit(1500)` ก่อน `Kill` ฝั่ง Python ตั้งให้ตอนมี `--cmd-port` (เกมคุมอยู่) รอคลิปค้างไม่เกิน 2 วินาที (`--quit-wait-s`) แล้วยกเลิกและลบ `.part` ทดสอบแล้ว: ไม่มี `.part` ค้าง; ถ้าอยากให้คลิปสุดท้ายไม่หาย ให้เพิ่ม `WaitForExit` เป็น ~3000 ms (ไม่บังคับ)
- **N4 คลิป MP4 มีหน้าผู้เล่น** — `SquatCameraControl.cs:158` บังคับ `--clip-style video` คลิปเก็บในเครื่องเท่านั้น (`LocalClips\session-*`) ไม่มีใครลบ: ควรลบคลิปเก่าตอนเปิดเกม/ขอความยินยอมผู้เล่นวันเดโม และห้ามเอาเข้า git (ฝั่ง Python ตั้ง `.gitignore` แล้ว)
- **N5 `unmeasured_penalized_ids` ใน event `rep`** — รายชื่อข้อที่นับโทษ (5/9/11) แต่ครั้งนั้นวัดไม่ได้ (`ok=null`) เช่น `[9]` แปลว่ารอบนี้ `correct:true` เพราะ "ไม่พบข้อผิด" ไม่ใช่ "ผ่านทุกข้อ" ถ้า UI อยากเตือน ("ตรวจความลึกไม่ได้ ลองถอยให้เห็นทั้งตัว") ให้อ่านฟิลด์นี้ — ไม่บังคับ ไม่กระทบดาเมจ

## เพื่อนแก้แล้ว (ตรวจกับ `68464b9`)
- U2 `--external-menu` + `--rotate` ตอนเปิด: `SquatCameraControl.cs:158,162` ส่งให้แล้ว (ปัญหาที่เหลือของ rotate กลางเกม = N1)
- U3/U4 เมื่อ `--external-menu`: `SquatHandPointer.cs:111,121-133` ไม่ส่ง `pause` เอง (`ExternalMenuActive`) และรับ `gesture` `start` → ส่ง `resume`, `gesture` `pause` → ส่ง `pause` แล้ว (ตัวกันโซน Quit `:198-201` ใช้เฉพาะโหมดไม่มีเมนูภายนอก)
- U5 `clip_ready` `path` ว่าง/`status:"failed"`: `SquatUdpReceiver.cs:177,190`, `SquatClipReview.cs:114-125`
- U6 อ่านซ็อกเก็ตทุกเฟรม (`SquatUdpReceiver.cs:77-85` ลูป `MaxPacketsPerFrame`)
- U9 Battle โชว์คำแก้ไขจาก `annotations`: `SquatUdpReceiver.cs:32,175`, `BattleController.cs:78-86` (`Annotation.GetCorrection`)
- U10 ข้อความ Calibrate บอกกางเท้าประมาณสะโพก: `SquatUdpReceiver.cs:243`
- U11 `PacketTimeout` เมนูมือ 0.5 วินาที: `SquatHandPointer.cs:10`
