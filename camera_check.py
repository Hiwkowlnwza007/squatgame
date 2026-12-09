"""camera_check.py - หาว่ากล้องเบอร์ไหน/วิธีเปิดแบบไหนให้ภาพไม่ดำ (ใช้เมื่อเปิดกล้องแล้วจอดำ)

รัน:  .\\.venv\\Scripts\\python.exe camera_check.py          (ลองเบอร์ 0-3)
      .\\.venv\\Scripts\\python.exe camera_check.py 1        (ลองเฉพาะเบอร์ 1)
ปิดโปรแกรมอื่นที่ใช้กล้อง (Camera, Zoom, OBS, trainer_record) ก่อนรัน
ผล: พิมพ์ความสว่างเฉลี่ยของแต่ละวิธี (ใกล้ 0 = ภาพดำ) และเซฟรูป camera_check_<เบอร์>_<วิธี>.jpg ไว้ดู
"""
import sys
import time

import cv2

BACKENDS = {"DSHOW": cv2.CAP_DSHOW, "MSMF": cv2.CAP_MSMF}


def try_open(index, backend, mjpg, size):
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        return None, "เปิดไม่ได้"
    if mjpg:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    if size:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    best, frame = -1.0, None
    t0 = time.time()
    while time.time() - t0 < 4.0:                    # กล้องบางตัวสองสามเฟรมแรกดำ — ดูถึง 4 วินาที
        ok, f = cap.read()
        if ok and f is not None:
            m = float(f.mean())
            if m > best:
                best, frame = m, f
            if m > 15:
                break
    cap.release()
    return frame, f"สว่างเฉลี่ย {best:.1f}" if frame is not None else "อ่านภาพไม่ได้"


def main():
    idxs = [int(sys.argv[1])] if len(sys.argv) > 1 else range(4)
    for i in idxs:
        for bname, b in BACKENDS.items():
            for mjpg, size in ((True, True), (False, False), (False, True)):
                tag = f"{bname}{'+MJPG' if mjpg else ''}{'+720p' if size else '+ค่าเริ่มต้น'}"
                frame, msg = try_open(i, b, mjpg, size)
                if frame is not None and frame.mean() > 15:
                    fn = f"camera_check_{i}_{tag.replace('+', '_')}.jpg"
                    cv2.imwrite(fn, frame)
                    msg += f"  -> ภาพปกติ เซฟ {fn} ({frame.shape[1]}x{frame.shape[0]})"
                print(f"กล้อง {i}  {tag:24s} {msg}", flush=True)


if __name__ == "__main__":
    main()
