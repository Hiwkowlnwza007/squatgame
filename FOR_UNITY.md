# สำหรับเพื่อนทำ Unity — ฝั่งตรวจท่าสควอช (Python)

Branch: `mediapipe` · ตัวตรวจท่า "ส่ง event ให้เกม" ผ่าน **UDP `127.0.0.1:5005`** (JSON 1 บรรทัดต่อ 1 event)

## เกมต้องทำ 3 อย่าง
1. **ฟัง UDP พอร์ต 5005** แล้วอ่าน event (รายละเอียดทุกฟิลด์: `PROTOCOL.md`)
2. **เมื่อได้ `rep`** (ผู้เล่นสควอชจบ 1 ครั้ง ส่งทันที) → ดู `correct` / `damage` ตัดสินตาบอสนั้น
3. **ตอนจบเกม** อ่าน `clips/index.json` แล้วเล่นคลิป `.mp4` ของรอบที่ผิด (คำอธิบายไทย + สโลว์ ฝังในคลิปแล้ว)

## event ที่ต้องใช้
| event | ความหมาย | เกมทำอะไร |
|---|---|---|
| `rep` | จบ 1 ครั้ง · `correct` true/false · `quality` PERFECT/GOOD/BAD · `damage` 1.0/0.5/0 · `annotations` (ผิดอะไร) | ตัดสินการโจมตี/ป้องกัน |
| `clip_ready` | คลิปรอบที่ผิดเขียนเสร็จ (ช้ากว่า `rep` 3–6 วิ) · `path` | เก็บไว้โชว์ตอนจบ |
| `turn_end` | จบเทิร์น · `coach_card` = ข้อที่ผิดบ่อยสุด | โชว์ Coach card |
| `tracking_lost` / `camera_lost` | มองไม่เห็นคน / กล้องหลุด | **หยุดเกม เตือน ไม่หักเลือด** (`camera_ok` = กลับมา) |
| `state` | MENU / PREP / CALIBRATE / PLAY / PAUSED / LOST / TURN_END | แสดงข้อความตามสถานะ |
| `pointer` | ตำแหน่งมือ x,y (0–1) ช่วงเมนู | ใช้เป็นเมาส์ |
| `gesture` | `start` (กางแขน T ค้าง 1 วิ) / `pause` (สองมือเหนือหัว) | เริ่ม / พักเกม |

ตัวอย่าง `rep` (ย่อ):
```json
{"type":"rep","rep_id":3,"correct":false,"quality":"BAD","damage":0.0,
 "penalty_ids":[8,10],
 "annotations":[{"check_id":8,"name":"จังหวะลง","what_wrong":"ลงเร็วเกินไป ควบคุมจังหวะ","start_s":7.9,"end_s":8.2}],
 "clip":"clips\\rep003_8-10.mp4","clip_status":"pending"}
```

## ลองเทสเลย (ไม่ต้องมีกล้อง ไม่ต้องรอเกม)
```
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

# หน้าต่าง 1: ตัวรับแทนเกม
.venv\Scripts\python.exe udp_listen.py 5005

# หน้าต่าง 2: เล่นคลิปแทนกล้อง (ใช้คลิป Mixkit ที่มีใน repo ได้เลย)
.venv\Scripts\python.exe squat_detector.py --source testclips\mixkit_52117.mp4 --auto-baseline --headless --quiet --udp 127.0.0.1:5005
```
หน้าต่าง 1 จะพิมพ์ `REP #n correct=… ` (คลิป Mixkit เป็นท่าถูก จึง**ไม่มีคลิปผิด** ใช้เช็คว่า event มาถึงเท่านั้น)
**อยากเห็นรอบผิด + คลิปสโลว์:** `.venv\Scripts\python.exe fetch_dataset.py 3` แล้วใช้ `--source testclips\mendeley\subject_003_squat_bad_front.mp4` → คลิปอยู่ใน `clips\` + `clips\index.json` · รายละเอียดเต็มดู `README.md`

## ที่ต้องคุยกัน
- UDP พอไหม หรืออยากได้ **WebSocket**
- Unity **เล่นคลิป mp4 (H.264)** จากพาธไฟล์ได้ไหม (ถ้าไม่ได้ จะแปลงรูปแบบให้)
- เมนู: Unity วาดเองโดยใช้ `pointer` หรือใช้ปุ่มฝั่ง Python
- ใครเปิดโปรแกรม Python (Unity สั่งเปิด หรือเปิดแยก)

## ข้อควรรู้
ยังไม่ได้ทดสอบกับคนจริงหน้ากล้องสด และค่าเกณฑ์ตัดสินถูก/ผิดเป็นค่าประมาณ (ยังไม่จูน)
ผลจากคลิปทดสอบใช้ดูว่าระบบ **ทำงานครบ** ไม่ใช่ดูว่า **ตัดสินแม่**
