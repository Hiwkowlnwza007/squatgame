# NOTES_FOR_UNITY.md — รายการที่ต้องแจ้งฝั่ง Unity (ฝั่ง Python ไม่แก้ไฟล์ Unity เอง)
อ้างไฟล์:บรรทัด จาก `origin/game` commit `68464b9` (อ่านจริงเมื่อ 2026-12-09) รายละเอียด event/คำสั่ง: `PROTOCOL.md`, `FOR_UNITY.md`

## ยังเหลือ (เพื่อนยังไม่ได้ทำ / ต้องยืนยัน)
- **U1 commit ที่ปักใน README เก่า** — `README.md` ยังปัก commit เก่า ให้อัปเดตเป็น commit ใหม่หลังเรา push
- **U7 ตัวเปิดหา `squat_detector.py`** — `Tools/run_live_camera.py:102` ค่าเริ่ม `detector_dir` = `Tools/MediaPipe` (ไม่มีใน repo) และ `:112` error ถ้าไม่เจอ; `SquatCameraControl.cs:149-153` ใช้ `Tools/MediaPipeCurrent` เฉพาะเมื่อมี `squat_detector.py` อยู่ในนั้น ไม่งั้นถอยไป `Tools/MediaPipe` โดยไม่เปิด `--external-menu` → บนเครื่องที่ไม่มีโฟลเดอร์นี้ (ไม่อยู่ใน git) จะไม่ได้เมนูมือแบบใหม่ ต้องวางสำเนา `squat_detector.py` ชุดปัจจุบันไว้ที่ `Tools/MediaPipeCurrent` (หรือแก้ให้ชี้โฟลเดอร์รากของ repo); พาธ Python ใน `Start-LiveCamera.cmd` เป็นของเครื่องเพื่อน
- **U8 `position_hint` (ไม่บังคับ)** — ถ้าอยากโชว์คำเตือนตำแหน่งยืนที่ขอบจอ ให้รับ event `position_hint` (`code`, `message`; `code:null` = ปกติ)
- **งานที่ไม่ใช่โค้ด** — ส่งให้เพื่อน: รูปตำแหน่งตั้งกล้อง, มุมเฉียง 30–45°, ตัวอย่างภาพต้นทางจากกล้อง (ก่อนหมุน/พลิก) เพื่อให้ตั้ง `--rotate`/`--flip-source` ถูก

## รายการใหม่จากการทดสอบฝั่ง Python (N1–N5)
- **N1 ปุ่ม Rotate ตอนไม่มีเมนูภายนอก (ไม่บังคับ)** — Unity ส่ง `set_rotate` ให้แล้วเฉพาะเมื่อ `ExternalMenuActive` (`SquatCameraOrientation.cs:49-50`); ถ้าไม่มี `Tools/MediaPipeCurrent` (ดู U7) ปุ่มหมุนพรีวิวอย่างเดียว ไม่ส่งให้ตัวตรวจ — ซึ่งในโหมดนั้นไม่ได้ส่ง `--rotate` ตอนเปิดด้วย (`SquatCameraControl.cs:158`) จึงไม่ถือเป็นปัญหาตราบใดที่ไม่ใช่ external menu. **ภาพกลับซ้าย-ขวา (`--flip-source`) ยังไม่ได้วัด** เพราะไม่มีคลิปจากกล้องที่กลับด้านจริง: ถ้ากล้องเพื่อนแสดงภาพเหมือนกระจก ให้ส่งภาพตัวอย่างมาก่อน แล้วค่อยตั้ง `--flip-source`
- **N2 เวลารอ `clip_ready`** — วัดจากการซ้อมกับคลิปจริง (`unity_rehearsal.py`) ได้ ~2.6–3.5 วินาทีต่อรอบที่ผิด (นับจากส่ง `rep` ถึง `clip_ready`) `clip_ready` มีฟิลด์ `wait_s`; Python เขียน `timing.jsonl` ในโฟลเดอร์คลิปทุกรอบ UI ควรแสดง "กำลังเตรียมคลิป" และรับได้ว่า `clip_ready` มาช้ากว่า `rep` หลายวินาทีหรือไม่มาเลย (`SquatClipReview.cs:114-135` `MarkReady` รับ `failed` และ `path` ว่างได้แล้ว — ถูกต้อง)
- **N3 ปิดกล้อง: Python ต้องปิดให้ทันก่อนถูกฆ่า** — Unity ตอนปิดแอปส่ง `quit` แล้ว `WaitForExit(1500)` ก่อน `Kill` (`SquatCameraControl.cs:286-289`) และปุ่มปิดกล้อง Kill หลัง ~3 วินาที (`:224-226`, `:235-243`) ฝั่ง Python ตอนมี `--cmd-port` รอคลิปค้างไม่เกิน 0.8 วินาที (`QUIT_WAIT_GAME_S`, ปรับด้วย `--quit-wait-s`) แล้วยกเลิกคิว/ฆ่า ffmpeg และรอเธรดปิดงานอีกไม่เกิน 0.3 วินาที (`SHUTDOWN_JOIN_S`) = ส่วนคลิป ≤ ~1.1 วินาที; เธรดกล้อง (`CameraSource`) รอปิดไม่เกิน 0.2 วินาที (เดิม 2 วินาที). **เวลา quit → โปรเซสจบ ที่วัดได้จริง (subprocess `squat_detector.py` กับคลิป + `--cmd-port` ส่ง `quit` ทาง UDP ตอนกำลังสร้างคลิป) = 1.13 และ 1.14 วินาที** (แหล่งภาพเป็นไฟล์คลิป ไม่ได้วัดกับกล้องสด/เธรดกล้องจริง) และฝั่ง Unity `run_live_camera.py` `server.shutdown` อาจกินได้อีกถึง 0.5 วินาทีต่อท้าย (poll_interval 0.5) — รวมแล้วเฉียด/เกิน 1.5 วินาทีของ `WaitForExit` ได้. **ข้อเสนอ (ไม่บังคับ): เพิ่ม `WaitForExit` เป็น ~3000 ms.** ถ้าถูก `Kill` ก่อนปิดเสร็จ จะไม่มี `clip_ready failed` และไม่มีการเขียน `index.json` และอาจมี ffmpeg/`.part` ค้าง (ทดสอบฝั่ง Python เท่านั้น ไม่ได้จำลอง Kill)
- **N4 คลิป MP4 มีหน้าผู้เล่น** — `SquatCameraControl.cs:158` บังคับ `--clip-style video` คลิปเก็บในเครื่องเท่านั้น (`LocalClips\session-*`) ไม่มีใครลบ: ควรลบคลิปเก่าตอนเปิดเกม/ขอความยินยอมผู้เล่นวันเดโม และห้ามเอาเข้า git (ฝั่ง Python ตั้ง `.gitignore` แล้ว)
- **N5 `unmeasured_penalized_ids` ใน event `rep`** — รายชื่อข้อที่นับโทษ (5/9/11) แต่ครั้งนั้นวัดไม่ได้ (`ok=null`) เช่น `[9]` แปลว่ารอบนี้ `correct:true` เพราะ "ไม่พบข้อผิด" ไม่ใช่ "ผ่านทุกข้อ" ถ้า UI อยากเตือน ("ตรวจความลึกไม่ได้ ลองถอยให้เห็นทั้งตัว") ให้อ่านฟิลด์นี้ — ไม่บังคับ ไม่กระทบดาเมจ

## เพื่อนแก้แล้ว (ตรวจกับ `68464b9`)
- U2 `--external-menu` + `--rotate` ตอนเปิด: `SquatCameraControl.cs:158,162` ส่งให้แล้ว (rotate กลางเกมในโหมดเมนูภายนอกส่ง `set_rotate` แล้ว ดู N1)
- U3/U4 เมื่อ `--external-menu`: `SquatHandPointer.cs:111,121-133` ไม่ส่ง `pause` เอง (`ExternalMenuActive`) และรับ `gesture` `start` → ส่ง `resume`, `gesture` `pause` → ส่ง `pause` แล้ว (ตัวกันโซน Quit `:198-201` ใช้เฉพาะโหมดไม่มีเมนูภายนอก)
- U5 `clip_ready` `path` ว่าง/`status:"failed"`: `SquatUdpReceiver.cs:177,190`, `SquatClipReview.cs:114-125`
- U6 อ่านซ็อกเก็ตทุกเฟรม (`SquatUdpReceiver.cs:77-85` ลูป `MaxPacketsPerFrame`)
- U9 Battle โชว์คำแก้ไขจาก `annotations`: `SquatUdpReceiver.cs:32,175`, `BattleController.cs:78-86` (`Annotation.GetCorrection`)
- U10 ข้อความ Calibrate บอกกางเท้าประมาณสะโพก: `SquatUdpReceiver.cs:243`
- N1 (ส่วนเมนูภายนอก) `set_rotate` ตอนกดปุ่ม Rotate: `SquatCameraOrientation.cs:49-50` (ส่งเมื่อ `ExternalMenuActive`)
- U11 `PacketTimeout` เมนูมือ 0.5 วินาที: `SquatHandPointer.cs:10`
