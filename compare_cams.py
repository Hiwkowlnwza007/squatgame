"""compare_cams.py — เครื่องมือทดลอง: เปิดกล้อง 2 ตัวพร้อมกัน แสดงเทียบกัน และตรวจท่าสควอชด้วยโค้ดเดียวกันคนละโหมด
  กล้องหน้า (front, ค่าเริ่มต้น = กล้องเลข 0 กล้องหน้าโน้ตบุ๊ก)  vs  กล้องเฉียง (oblique, ค่าเริ่มต้น = เลข 1 เว็บแคม)

ไม่ใช่ตัวเกม (ไม่ส่ง UDP ไม่ตัดคลิป) — ไว้ตอบคำถามว่า "มุมไหนวัดข้อไหนได้/แม่กว่า" จากการสควอชชุดเดียวกัน
ใช้: .venv\\Scripts\\python.exe compare_cams.py [--front-cam 0] [--oblique-cam 1] [--max-seconds 600]

ขั้นตอน: ยืนให้เห็นทั้งตัวในทั้งสองกล้อง ยืนนิ่งท่าเตรียมสควอช (Calibrate อัตโนมัติ) แล้วสควอช
ปุ่ม: g = รอบต่อไปตั้งใจทำท่าถูก | 1-9 และ 0 (=10) = ตั้งใจทำผิดข้อนั้น | n = ไม่ระบุ | c = Calibrate ใหม่ | q = จบ
  (กดปุ่มก่อนสควอชแต่ละรอบ ป้ายจะค้างจนกดใหม่ — ใช้คำนวณว่าแต่ละกล้องจับข้อที่ตั้งใจผิดได้ไหม)
ผลอยู่ที่ compare_logs/ (jsonl ต่อรอบ + summary.json) และสรุปพิมพ์ตอนจบ
หมายเหตุ: โปรไฟล์ front เป็นค่าเดิมที่ยังไม่เคยจูน ผลเทียบนี้ใช้ตัดสินใจเรื่องมุมเท่านั้น ไม่ใช่ตัวเลขความแม่น"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from PIL import Image, ImageDraw

import clip_recorder as cr
import squat_criteria as sc
from sources import CameraSource, to_model_rgb

MODEL_PATH = Path(__file__).with_name("pose_landmarker_lite.task")
PANEL_W, PANEL_H = 640, 400
TABLE_H = 330
WINDOW = "compare_cams  q=quit c=recalibrate g,1-9,0=tag"
MATCH_S = 1.5            # รอบของสองกล้องที่จบห่างกันไม่เกินนี้ (วินาทีนาฬิกาจริง) ถือเป็นรอบเดียวกัน


class Cam:
    """สถานะของกล้อง 1 ตัว: แหล่งภาพ + โมเดล + Calibrate + นับรอบ + ผลตรวจ"""

    def __init__(self, label: str, mode: str, index: int, size: tuple[int, int]):
        self.label, self.mode, self.index = label, mode, index
        self.src = CameraSource(index, width=size[0], height=size[1], fps=30, wait_s=0.05)
        opts = mp.tasks.vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
            running_mode=mp.tasks.vision.RunningMode.VIDEO, num_poses=1)
        self.det = mp.tasks.vision.PoseLandmarker.create_from_options(opts)
        self.last_ms = -1
        self.reset_session()
        self.frame = None
        self.raw = None
        self.fps = 0.0
        self.prev_t = None
        self.seen_frames = 0
        self.seen_person = 0

    def reset_session(self):
        self.calib = sc.Calibrator(self.mode)
        self.base = None
        self.tracker = sc.RepTracker()
        self.reps: list[dict] = []

    def step(self, tag, wall_ref):
        status, frame, t, t_grab = self.src.read()
        if status != "ok":
            return
        self.frame = frame
        if self.prev_t is not None and t > self.prev_t:
            self.fps = 0.9 * self.fps + 0.1 * float(np.clip(1.0 / (t - self.prev_t), 1, 60))
        self.prev_t = t
        ms = max(int(t * 1000), self.last_ms + 1)
        self.last_ms = ms
        res = self.det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=to_model_rgb(frame)), ms)
        raw = None
        if res.pose_world_landmarks and res.pose_landmarks:
            raw = sc.raw_from_landmarks(res.pose_world_landmarks[0], t, res.pose_landmarks[0])
        self.raw = raw
        self.seen_frames += 1
        self.seen_person += raw is not None
        if self.base is None:
            self.base = self.calib.add(raw)
            return
        fd = sc.to_player(raw, self.base) if raw is not None else None
        rep = self.tracker.update(fd, t)
        if rep is not None:
            results = sc.evaluate_rep(rep, self.base, self.mode)
            quality, damage = sc.rep_quality(results)
            self.reps.append({
                "cam": self.label, "mode": self.mode, "rep": len(self.reps) + 1, "tag": tag,
                "wall_t": round(t_grab - wall_ref, 3), "dur_s": round(rep.frames[-1].t - rep.frames[0].t, 2),
                "quality": quality, "penalty_ids": [r["id"] for r in sc.penalties(results)],
                "checks": [{"id": r["id"], "name": r["name"], "ok": r["ok"], "conf": r["confidence"],
                            "value": None if r["value"] is None else round(float(r["value"]), 3)} for r in results],
            })

    def close(self):
        self.src.close()
        self.det.close()


def _sym(c):
    if c["ok"] is None:
        return "--"
    return ("OK" if c["ok"] else "ผิด") + {"high": "", "medium": "", "low": "?"}[c["conf"]]


def panel(cam: Cam):
    img = np.full((PANEL_H, PANEL_W, 3), (28, 28, 28), np.uint8)
    if cam.frame is not None:
        f = cam.frame
        s = min(PANEL_W / f.shape[1], PANEL_H / f.shape[0])
        r = cv2.resize(f, (int(f.shape[1] * s), int(f.shape[0] * s)))
        if cam.raw is not None:
            cr.draw_skeleton(r, cam.raw.lm, cam.raw.vis)
        y0, x0 = (PANEL_H - r.shape[0]) // 2, (PANEL_W - r.shape[1]) // 2
        img[y0:y0 + r.shape[0], x0:x0 + r.shape[1]] = r
    return img


def render(a: Cam, b: Cam, tag: str, elapsed: float):
    top = np.hstack([panel(a), panel(b)])
    canvas = Image.new("RGB", (PANEL_W * 2, PANEL_H + TABLE_H), (20, 20, 20))
    canvas.paste(Image.fromarray(cv2.cvtColor(top, cv2.COLOR_BGR2RGB)), (0, 0))
    d = ImageDraw.Draw(canvas)
    f_s, f_m = cr._font(18), cr._font(22)

    def T(x, y, text, font=f_s, fill=(235, 235, 235)):
        cr.draw_thai(d, (x, y), text, font, fill)

    for i, c in enumerate((a, b)):
        x = i * PANEL_W + 8
        if c.base is None:
            st = f"Calibrate {int(c.calib.progress * 100)}% — {c.calib.message}"
        else:
            st = f"นับได้ {len(c.reps)} รอบ"
        T(x, 6, f"{c.label}  [{c.mode}]  {c.fps:4.1f} fps  {st}", f_m, (255, 220, 120))
    T(8, PANEL_H + 4, f"ป้ายท่าที่กำลังทำ: {tag}   เวลา {elapsed:4.0f} วินาที", f_m, (160, 255, 160))
    T(8, PANEL_H + 34, "ข้อ", f_s, (160, 160, 160))
    T(220, PANEL_H + 34, f"{a.label}", f_s, (160, 160, 160))
    T(420, PANEL_H + 34, f"{b.label}", f_s, (160, 160, 160))
    ra = a.reps[-1] if a.reps else None
    rb = b.reps[-1] if b.reps else None
    T(220, PANEL_H + 56, f"(รอบที่ {ra['rep']}: {ra['quality']})" if ra else "(ยังไม่มีรอบ)", f_s, (160, 160, 160))
    T(420, PANEL_H + 56, f"(รอบที่ {rb['rep']}: {rb['quality']})" if rb else "(ยังไม่มีรอบ)", f_s, (160, 160, 160))
    for k in range(10):
        y = PANEL_H + 78 + k * 24
        ca = ra["checks"][k] if ra else None
        cb = rb["checks"][k] if rb else None
        name = (ca or cb or {"id": k + 1, "name": ""})
        T(8, y, f"{name['id']}. {name['name']}")
        for x, c in ((220, ca), (420, cb)):
            if c is None:
                continue
            col = (120, 220, 120) if c["ok"] else ((120, 120, 120) if c["ok"] is None else (255, 110, 110))
            T(x, y, _sym(c), f_s, col)
    T(640, PANEL_H + 34, "OK = ผ่าน | ผิด = ผิด | -- = วัดไม่ได้ | ? = ความเชื่อถือต่ำ (ไม่หักดาเมจ)", f_s, (160, 160, 160))
    # คู่มือปุ่ม (กดตอนยืนนิ่งก่อนย่อ ป้ายค้างจนกดใหม่) + จำนวนรอบที่ได้ต่อป้าย
    guide = [("g", "ตั้งใจทำท่าถูก"), ("1", "ตั้งใจผิด: ก้มหน้า"), ("3", "ลำตัวโน้มมาก"), ("4", "สะโพกเอียง"),
             ("5", "เข่าหุบเข้าใน"), ("6", "หน้าแข้งเอียงมาก"), ("7", "ส้นเท้ายก"), ("8", "ลงเร็วเกิน"),
             ("9", "ย่อไม่ลึก/ตื้น"), ("0", "ขึ้นเร็วเกิน (ข้อ 10)"), ("n", "ไม่ระบุ"), ("c/q", "Calibrate ใหม่ / จบ")]
    counts = {}
    for r in a.reps:
        counts[r["tag"]] = counts.get(r["tag"], 0) + 1
    T(640, PANEL_H + 60, "ปุ่ม  →  ความหมาย (นับรอบที่ได้แล้ว)", f_s, (255, 220, 120))
    for i, (key, desc) in enumerate(guide):
        tg = "ท่าถูก" if key == "g" else (f"ผิดข้อ {10 if key == '0' else key}" if key.isdigit() else None)
        n = f"  [{counts.get(tg, 0)} รอบ]" if tg else ""
        col = (160, 255, 160) if tg is not None and tg == tag else (220, 220, 220)
        T(640 + (i // 6) * 320, PANEL_H + 84 + (i % 6) * 24, f"{key:>3}  {desc}{n}", f_s, col)
    return cv2.cvtColor(np.array(canvas), cv2.COLOR_RGB2BGR)


def summarize(a: Cam, b: Cam) -> dict:
    out = {"cams": {}, "matched_reps": 0, "per_check": {}}
    for c in (a, b):
        out["cams"][c.label] = {"mode": c.mode, "reps": len(c.reps), "frames": c.seen_frames,
                                "person_seen_frac": round(c.seen_person / max(c.seen_frames, 1), 3),
                                "calibrated": c.base is not None}
    # จับคู่รอบของสองกล้องตามเวลาจริง (รอบที่ไม่มีคู่ในอีกกล้อง = กล้องใดกล้องหนึ่งนับไม่ได้/นับเกิน)
    pairs, used = [], set()
    for ra in a.reps:
        best = min(((abs(ra["wall_t"] - rb["wall_t"]), j) for j, rb in enumerate(b.reps) if j not in used),
                   default=None)
        if best and best[0] <= MATCH_S:
            used.add(best[1])
            pairs.append((ra, b.reps[best[1]]))
    out["matched_reps"] = len(pairs)
    out["unmatched"] = {a.label: len(a.reps) - len(pairs), b.label: len(b.reps) - len(pairs)}
    for cid in range(1, 11):
        row = {"name": sc.CHECKS[cid - 1].__name__}
        for c in (a, b):
            vals = [r["checks"][cid - 1] for r in c.reps]
            row[c.label] = {"ผิด": sum(1 for v in vals if v["ok"] is False),
                            "ผ่าน": sum(1 for v in vals if v["ok"] is True),
                            "วัดไม่ได้": sum(1 for v in vals if v["ok"] is None)}
        agree = sum(1 for ra, rb in pairs
                    if ra["checks"][cid - 1]["ok"] is not None and rb["checks"][cid - 1]["ok"] is not None
                    and ra["checks"][cid - 1]["ok"] == rb["checks"][cid - 1]["ok"])
        both = sum(1 for ra, rb in pairs
                   if ra["checks"][cid - 1]["ok"] is not None and rb["checks"][cid - 1]["ok"] is not None)
        row["ตรงกัน/วัดได้ทั้งคู่"] = f"{agree}/{both}"
        # ป้ายที่ตั้งใจผิดข้อนี้: แต่ละกล้องจับได้กี่รอบ
        for c in (a, b):
            tagged = [r for r in c.reps if r["tag"] == f"ผิดข้อ {cid}"]
            if tagged:
                row[f"{c.label}: จับข้อที่ตั้งใจผิดได้"] = f"{sum(1 for r in tagged if r['checks'][cid - 1]['ok'] is False)}/{len(tagged)}"
        out["per_check"][cid] = row
    good = {c.label: [r for r in c.reps if r["tag"] == "ท่าถูก"] for c in (a, b)}
    out["good_form_false_alarms"] = {k: f"{sum(1 for r in v if r['penalty_ids'])}/{len(v)}" for k, v in good.items() if v}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--front-cam", type=int, default=0, help="เลขกล้องที่ตั้งหน้าตรง (ค่าเริ่มต้น 0 = กล้องหน้าโน้ตบุ๊ก)")
    ap.add_argument("--oblique-cam", type=int, default=1, help="เลขกล้องที่ตั้งเฉียง (ค่าเริ่มต้น 1 = เว็บแคม)")
    ap.add_argument("--res", default="640x480", help="ความละเอียดกล้อง (2 กล้องพร้อมกัน แนะนำ 640x480 กันแบนด์วิดท์ USB เต็ม)")
    ap.add_argument("--max-seconds", type=float, default=600)
    args = ap.parse_args()
    w, h = (int(x) for x in args.res.lower().split("x"))
    outdir = Path(__file__).with_name("compare_logs")
    outdir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    wall_ref = time.perf_counter()
    a = Cam("กล้องหน้า", "front", args.front_cam, (w, h))
    b = Cam("กล้องเฉียง", "oblique", args.oblique_cam, (w, h))
    tag, t0 = "ไม่ระบุ", time.perf_counter()
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    logged = {a.label: 0, b.label: 0}
    log = open(outdir / f"{stamp}.jsonl", "w", encoding="utf-8")
    try:
        while time.perf_counter() - t0 < args.max_seconds:
            for c in (a, b):
                c.step(tag, wall_ref)
                while logged[c.label] < len(c.reps):
                    log.write(json.dumps(c.reps[logged[c.label]], ensure_ascii=False) + "\n")
                    log.flush()
                    logged[c.label] += 1
            cv2.imshow(WINDOW, render(a, b, tag, time.perf_counter() - t0))
            k = cv2.waitKey(1) & 0xFF
            if k == ord("q"):
                break
            if k == ord("c"):
                a.reset_session()
                b.reset_session()
                logged = {a.label: 0, b.label: 0}
            elif k == ord("g"):
                tag = "ท่าถูก"
            elif k == ord("n"):
                tag = "ไม่ระบุ"
            elif ord("1") <= k <= ord("9"):
                tag = f"ผิดข้อ {k - ord('0')}"
            elif k == ord("0"):
                tag = "ผิดข้อ 10"
    finally:
        summary = summarize(a, b)
        for c in (a, b):
            c.close()
        log.close()
        cv2.destroyAllWindows()
        (outdir / f"{stamp}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
