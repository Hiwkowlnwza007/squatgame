"""pose_probe.py — เครื่องมือวินิจฉัย: รันเฉพาะ MediaPipe Pose (ไม่นับสควอช ไม่ตรวจท่า ไม่ส่ง UDP)
แล้วบันทึกว่า "โครงกระดูกหายตอนไหน เกิดอะไรขึ้น" และ "เท้าไม่อยู่ในระนาบเดียวกันตอนไหน"

ใช้: .venv\\Scripts\\python.exe pose_probe.py [--source 1] [--no-flip] [--max-seconds 600]   (กด q จบ)
ผลอยู่ที่ probe_logs\\<เวลา>\\ : frames.csv (ทุกเฟรม) / events.json (ช่วงที่เกิดเหตุ) / report.txt (สรุป) / snap_*.jpg (ภาพตอนเกิดเหตุ)
ภาพ snap เก็บหน้าผู้ทดสอบไว้ในเครื่อง (probe_logs/ ไม่ขึ้น git) ลบเองได้เมื่อไม่ใช้

เหตุการณ์ที่บันทึก (ค่าเกณฑ์อยู่ด้านล่าง เป็นค่าตั้งต้นให้ดูของจริงก่อน ไม่ใช่ค่าที่จูนแล้ว):
  pose_lost        โมเดลไม่คืนโครงกระดูกเลย (ดูสาเหตุคู่กัน: ขอบภาพ / ภาพเบลอ / มืด / จุดสุดท้ายที่ยังเห็น)
  feet_low_vis     เห็นโครงแต่ความมั่นใจของเท้า (ข้อเท้า/ส้น/ปลายเท้า) ข้างใดข้างหนึ่งต่ำ (< FOOT_VIS_MIN)
  feet_not_level   เท้าสองข้างต่างระดับสูงจาก "ท่ายืนนิ่งของตัวเอง" เกิน FEET_UP_M (ยกเท้า/พื้นต่างระดับ)
  feet_staggered   เท้าสองข้างเหลื่อมหน้า-หลังจากท่ายืนนิ่งเกิน FEET_FWD_M (ก้าวไปหน้า/หลัง)
  feet_width       ระยะห่างซ้าย-ขวาของเท้าเปลี่ยนจากท่ายืนนิ่งเกิน FEET_LAT_M (ยืนแคบ/กว้างขึ้น)
วัดในแกนของผู้เล่น (ซ้าย-ขวา/ขึ้น-ลง/หน้า-หลัง เหมือนที่เกมใช้) เทียบกับท่ายืนนิ่ง 20 เฟรมแรกที่ผ่าน Calibrate
(ยืนนิ่งท่าเตรียมสควอชตอนเริ่ม — ไม่ใช้ความต่างในแกนกล้องตรงๆ เพราะกล้องเฉียงทำให้ระยะห่างของเท้าปกติกลายเป็นความต่างของระยะลึก)
ถ้า Calibrate ไม่ผ่านใน CALIB_FALLBACK_S วินาที จะใช้ 40 เฟรมล่าสุดแทน (บันทึกไว้ใน report)  ปุ่ม c = Calibrate ใหม่
หมายเหตุ: ค่าเมตรมาจาก world landmarks (ประมาณ ไม่ใช่ค่าวัดจริง) ใช้ดูแนวโน้ม/ช่วงเวลาเท่านั้น"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np

import clip_recorder as cr
import squat_criteria as sc
from sources import CameraSource, to_model_rgb

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

MODEL_PATH = Path(__file__).with_name("pose_landmarker_lite.task")
CAM_W, CAM_H = 1280, 720          # ค่าเดียวกับเกม (squat_detector.CAM_*)
FOOT_VIS_MIN = 0.5                # ความมั่นใจของเท้าต่ำกว่านี้ = เท้าไม่ชัด
FEET_UP_M = 0.08                  # เท้าต่างระดับสูงจากท่ายืนนิ่งเกินกี่เมตร (ค่าตั้งต้น ยังไม่จูน)
FEET_FWD_M = 0.15                 # เท้าเหลื่อมหน้า-หลังจากท่ายืนนิ่งเกินกี่เมตร (ค่าตั้งต้น ยังไม่จูน)
FEET_LAT_M = 0.15                 # ระยะห่างซ้าย-ขวาของเท้าเปลี่ยนจากท่ายืนนิ่งเกินกี่เมตร (ค่าตั้งต้น ยังไม่จูน)
CALIB_FALLBACK_S = 15.0           # Calibrate ไม่ผ่านเกินนี้ ใช้ 40 เฟรมล่าสุดเป็นค่าฐานแทน
EDGE = 0.03                       # จุดอยู่ห่างขอบภาพไม่ถึงสัดส่วนนี้ = ชิดขอบ
MAX_SNAPS = 40
FEET = {"L": (27, 29, 31), "R": (28, 30, 32)}   # ข้อเท้า, ส้น, ปลายเท้า
KEYS = {"nose": 0, "sh_L": 11, "sh_R": 12, "hip_L": 23, "hip_R": 24, "knee_L": 25, "knee_R": 26,
        "ank_L": 27, "ank_R": 28, "heel_L": 29, "heel_R": 30, "toe_L": 31, "toe_R": 32}


class Interval:
    """ช่วงเวลาของเหตุการณ์หนึ่ง (เริ่ม-จบ) + ค่าที่แย่ที่สุดในช่วงนั้น"""

    def __init__(self, kind, t, frame_idx, info):
        self.kind, self.t0, self.t1, self.i0, self.i1 = kind, t, t, frame_idx, frame_idx
        self.info, self.peak, self.peak_t, self.peak_frame = info, None, t, None

    def to_dict(self):
        d = {"kind": self.kind, "start_s": round(self.t0, 3), "end_s": round(self.t1, 3),
             "duration_s": round(self.t1 - self.t0, 3), "frames": self.i1 - self.i0 + 1, **self.info}
        if self.peak is not None:
            d["worst_value"] = round(float(self.peak), 3)
            d["worst_at_s"] = round(self.peak_t, 3)
        return d


def frame_stats(frame):
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(g, (320, int(320 * g.shape[0] / g.shape[1])))
    return float(small.mean()), float(cv2.Laplacian(small, cv2.CV_64F).var())   # ความสว่าง, ความคมชัด(ต่ำ=เบลอ)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", default="1", help="เลขกล้อง หรือพาธคลิป")
    ap.add_argument("--no-flip", action="store_true", help="ไม่พลิกภาพซ้าย-ขวา (ค่าเริ่มต้นพลิก เหมือน --flip-source ของเกม)")
    ap.add_argument("--max-seconds", type=float, default=600)
    args = ap.parse_args()
    if not args.source.isdigit():
        raise SystemExit("pose_probe รับเฉพาะเลขกล้อง (ใช้กับคลิป: รัน squat_detector --headless)")
    out = Path(__file__).with_name("probe_logs") / datetime.now().strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    src = CameraSource(int(args.source), CAM_W, CAM_H, 30, wait_s=0.1)
    opts = mp.tasks.vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=mp.tasks.vision.RunningMode.VIDEO, num_poses=1)
    det = mp.tasks.vision.PoseLandmarker.create_from_options(opts)
    cols = ["i", "t", "found", "vis_min_body", "vis_min_feet", "bright", "sharp", "proc_ms",
            "feet_dy_m", "feet_dz_m", "ank_dy_img", "ank_dx_img", "calibrated", "dev_lat", "dev_up", "dev_fwd"] + [f"vis_{k}" for k in KEYS] + \
           [f"{k}_{a}" for k in ("ank_L", "ank_R", "toe_L", "toe_R") for a in ("x", "y")]
    csvf = open(out / "frames.csv", "w", newline="", encoding="utf-8")
    cw = csv.writer(csvf)
    cw.writerow(cols)

    events: list[Interval] = []
    open_iv: dict[str, Interval | None] = {"pose_lost": None, "feet_low_vis": None, "feet_not_level": None,
                                           "feet_staggered": None, "feet_width": None}
    last_good = {"t": None, "vis": None, "lm": None, "bright": None, "sharp": None}
    snaps = 0
    t_prev, last_ms, i, fps = None, -1, 0, 0.0
    sharp_hist: list[float] = []
    calib = sc.Calibrator("oblique")
    st = {"base": None, "diff0": None, "fallback": False, "since": None}
    recent_raws: list = []
    cv2.namedWindow("pose_probe (q = quit)", cv2.WINDOW_NORMAL)
    t_start = time.perf_counter()

    def snap(name, img):
        nonlocal snaps
        if snaps < MAX_SNAPS:
            cv2.imwrite(str(out / f"snap_{snaps:02d}_{name}.jpg"), img if args.no_flip else cv2.flip(img, 1))   # เก็บภาพแบบกระจกเหมือนที่เห็นในหน้าต่าง
            snaps += 1
            return f"snap_{snaps - 1:02d}_{name}.jpg"
        return None

    def update(kind, active, t, idx, info=None, value=None, frame=None):
        iv = open_iv[kind]
        if active:
            if iv is None:
                iv = open_iv[kind] = Interval(kind, t, idx, info or {})
                events.append(iv)
                if frame is not None and kind == "pose_lost":
                    iv.info["snapshot"] = snap("lost", frame)
            iv.t1, iv.i1 = t, idx
            if value is not None and (iv.peak is None or value > iv.peak):
                iv.peak, iv.peak_t = value, t
                if frame is not None and kind != "pose_lost" and iv.peak_frame is None:
                    iv.peak_frame = True
                    iv.info["snapshot"] = snap(kind, frame)
        elif iv is not None:
            open_iv[kind] = None

    try:
        while time.perf_counter() - t_start < args.max_seconds:
            status, frame, t, t_grab = src.read()
            if status != "ok":
                continue
            if not args.no_flip:
                frame = cv2.flip(frame, 1)
            if t_prev is not None and t > t_prev:
                fps = 0.9 * fps + 0.1 * float(np.clip(1.0 / (t - t_prev), 1, 60))
            t_prev = t
            ms = max(int(t * 1000), last_ms + 1)
            last_ms = ms
            res = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=to_model_rgb(frame)), ms)
            proc_ms = (time.perf_counter() - t_grab) * 1000
            bright, sharp = frame_stats(frame)
            sharp_hist.append(sharp)
            found = bool(res.pose_landmarks and res.pose_world_landmarks)
            row = {"i": i, "t": round(t, 3), "found": int(found), "bright": round(bright, 1), "sharp": round(sharp, 1),
                   "proc_ms": round(proc_ms, 1)}
            raw = None
            if found:
                raw = sc.raw_from_landmarks(res.pose_world_landmarks[0], t, res.pose_landmarks[0])
                vis, lm, W = raw.vis, raw.lm, raw.W
                feet_vis = {s: float(min(vis[j] for j in ids)) for s, ids in FEET.items()}
                body_vis = float(min(vis[j] for j in KEYS.values()))
                dy = abs(float(W[27][1] - W[28][1]))             # แนวดิ่ง (world y ชี้ลง)
                dz = abs(float(W[27][2] - W[28][2]))             # แนวลึก (z)
                row.update(vis_min_body=round(body_vis, 3), vis_min_feet=round(min(feet_vis.values()), 3),
                           feet_dy_m=round(dy, 3), feet_dz_m=round(dz, 3),
                           ank_dy_img=round(float(lm[27][1] - lm[28][1]), 4), ank_dx_img=round(float(lm[27][0] - lm[28][0]), 4))
                for k, j in KEYS.items():
                    row[f"vis_{k}"] = round(float(vis[j]), 3)
                for k, j in (("ank_L", 27), ("ank_R", 28), ("toe_L", 31), ("toe_R", 32)):
                    row[f"{k}_x"], row[f"{k}_y"] = round(float(lm[j][0]), 4), round(float(lm[j][1]), 4)
                last_good.update(t=t, vis=vis.copy(), lm=lm.copy(), bright=bright, sharp=sharp)
                low = [s for s, v in feet_vis.items() if v < FOOT_VIS_MIN]
                update("pose_lost", False, t, i)
                update("feet_low_vis", bool(low), t, i, {"feet": low}, value=1.0 - min(feet_vis.values()), frame=frame)
                recent_raws.append(raw)
                del recent_raws[:-40]
                if st["since"] is None:
                    st["since"] = t
                if st["base"] is None:
                    b = calib.add(raw)
                    if b is None and t - st["since"] > CALIB_FALLBACK_S and len(recent_raws) >= 40:
                        b = sc.make_baseline(list(recent_raws), "oblique")
                        st["fallback"] = b is not None
                        samples = list(recent_raws)
                    else:
                        samples = list(calib.samples)
                    if b is not None:
                        st["base"] = b
                        diffs = []
                        for r0 in samples:
                            P0 = sc.to_player(r0, b).P
                            diffs.append(P0[27] - P0[28])
                        st["diff0"] = np.median(np.array(diffs), axis=0)      # (lat, up, fwd) ของเท้าซ้าย-ขวาตอนยืนนิ่ง
                row["calibrated"] = int(st["base"] is not None)
                if st["base"] is not None:
                    P = sc.to_player(raw, st["base"]).P
                    dev = (P[27] - P[28]) - st["diff0"]
                    row.update(dev_lat=round(float(dev[0]), 3), dev_up=round(float(dev[1]), 3), dev_fwd=round(float(dev[2]), 3))
                    update("feet_not_level", abs(dev[1]) > FEET_UP_M, t, i, value=abs(float(dev[1])), frame=frame)
                    update("feet_staggered", abs(dev[2]) > FEET_FWD_M, t, i, value=abs(float(dev[2])), frame=frame)
                    update("feet_width", abs(dev[0]) > FEET_LAT_M, t, i, value=abs(float(dev[0])), frame=frame)
            else:
                # สาเหตุที่เป็นไปได้ (ดูจากเฟรมสุดท้ายที่ยังเห็นตัว + ภาพตอนนี้)
                info = {}
                if last_good["lm"] is not None:
                    lm0, vis0 = last_good["lm"], last_good["vis"]
                    edge = [n for n, j in KEYS.items()
                            if min(lm0[j][0], 1 - lm0[j][0], lm0[j][1], 1 - lm0[j][1]) < EDGE]
                    low_before = sorted(KEYS, key=lambda n: vis0[KEYS[n]])[:3]
                    info = {"joints_near_frame_edge_before": edge,
                            "lowest_vis_joints_before": [(n, round(float(vis0[KEYS[n]]), 2)) for n in low_before],
                            "since_last_seen_s": round(t - last_good["t"], 3),
                            "bright_before": round(last_good["bright"], 1), "sharp_before": round(last_good["sharp"], 1),
                            "bright_now": round(bright, 1), "sharp_now": round(sharp, 1),
                            "median_sharp": round(float(np.median(sharp_hist)), 1)}
                else:
                    info = {"never_seen_yet": True, "bright_now": round(bright, 1), "sharp_now": round(sharp, 1)}
                update("pose_lost", True, t, i, info, frame=frame)
                for k in ("feet_low_vis", "feet_not_level", "feet_staggered", "feet_width"):
                    update(k, False, t, i)
            cw.writerow([row.get(c, "") for c in cols])
            # แสดงผล (กระจก ถ้าพลิกแล้วคือภาพเหมือนกระจกอยู่แล้ว)
            disp = frame.copy()
            if raw is not None:
                cr.draw_skeleton(disp, raw.lm, raw.vis)
            if not args.no_flip:
                disp = cv2.flip(disp, 1)       # ตรวจท่าบนภาพที่พลิกแล้ว (ซ้าย-ขวาถูก) แต่แสดงเป็นกระจก: ยกมือขวา → ภาพยกด้านขวาของจอ
            lost_n = sum(1 for e in events if e.kind == "pose_lost")
            txt = [f"{fps:4.1f} fps  frame {i}", "POSE OK" if found else "POSE LOST!",
                   f"lost x{lost_n}  feet_low x{sum(1 for e in events if e.kind == 'feet_low_vis')}  "
                   f"not_level x{sum(1 for e in events if e.kind == 'feet_not_level')}  "
                   f"staggered x{sum(1 for e in events if e.kind == 'feet_staggered')}  "
                   f"width x{sum(1 for e in events if e.kind == 'feet_width')}",
                   ("CALIBRATING " + f"{int(calib.progress * 100)}%: stand still" if st["base"] is None
                    else "baseline OK" + (" (fallback)" if st["fallback"] else "") + "  [c = recalibrate]")]
            for k, s in enumerate(txt):
                cv2.putText(disp, s, (10, 28 + 26 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                            (0, 220, 0) if (found or k != 1) else (0, 0, 255), 2, cv2.LINE_AA)
            cv2.imshow("pose_probe (q = quit)", disp)
            key = cv2.waitKey(1) & 0xFF
            if key == ord("q"):
                break
            if key == ord("c"):
                calib = sc.Calibrator("oblique")
                st.update(base=None, diff0=None, fallback=False, since=None)
                recent_raws.clear()
            i += 1
    finally:
        src.close()
        det.close()
        csvf.close()
        cv2.destroyAllWindows()
        dur = (t_prev or 0.0)
        data = [e.to_dict() for e in events]
        (out / "events.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = [f"บันทึกที่ {out}", f"จำนวนเฟรม {i}  ความยาว ~{dur:.0f} วินาที  fps เฉลี่ย ~{i / max(dur, 1e-6):.1f}"]
        lines.append("ค่าฐานเท้า: " + ("ไม่ได้เก็บ (Calibrate ไม่ผ่าน/ไม่มีคนในภาพ)" if st["base"] is None else
                     f"เก็บแล้ว{' (fallback: 40 เฟรมล่าสุด)' if st['fallback'] else ''} ซ้าย-ขวา/ขึ้น-ลง/หน้า-หลัง = "
                     f"{[round(float(v), 3) for v in st['diff0']]} ม.  เกณฑ์เบี่ยง: ระดับ {FEET_UP_M} หน้า-หลัง {FEET_FWD_M} กว้าง {FEET_LAT_M}"))
        for kind in ("pose_lost", "feet_low_vis", "feet_not_level", "feet_staggered", "feet_width"):
            ev = [d for d in data if d["kind"] == kind]
            tot = sum(d["duration_s"] for d in ev)
            lines.append(f"- {kind}: {len(ev)} ครั้ง รวม {tot:.1f} วินาที" + (
                f" (ยาวสุด {max(d['duration_s'] for d in ev):.2f} วินาที)" if ev else ""))
        for d in [d for d in data if d["kind"] == "pose_lost"][:15]:
            lines.append(f"  · lost @{d['start_s']}s นาน {d['duration_s']}s ชิดขอบ={d.get('joints_near_frame_edge_before', 'ยังไม่เคยเห็นตัว')} "
                         f"จุดมั่นใจต่ำก่อนหาย={d.get('lowest_vis_joints_before')} "
                         f"คมชัดก่อน/ตอนหาย={d.get('sharp_before')}/{d.get('sharp_now')} (มัธยฐาน {d.get('median_sharp')}) "
                         f"สว่าง={d.get('bright_now')} ภาพ={d.get('snapshot')}")
        text = "\n".join(lines)
        (out / "report.txt").write_text(text, encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()
