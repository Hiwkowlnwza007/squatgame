"""clip_test.py — รัน pipeline กับคลิปแบบไม่เปิดหน้าต่าง (ใช้ทดสอบหลังแก้โค้ดแต่ละข้อ)

ใช้: .venv\\Scripts\\python.exe clip_test.py testclips\\mixkit_52117.mp4 [mode]
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import json
import sys
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np

import squat_criteria as sc
from sources import to_model_rgb

MODEL_PATH = Path(__file__).with_name("pose_landmarker_lite.task")


_ROTATE_CODES = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}


def orient_frame(frame, rotate: int = 0, flip: bool = False):
    """พลิกซ้าย-ขวาก่อน แล้วหมุน — ลำดับเดียวกับลูปหลักใน squat_detector (flip ก่อน rotate)"""
    if flip:
        frame = cv2.flip(frame, 1)
    if rotate:
        frame = cv2.rotate(frame, _ROTATE_CODES[rotate])
    return frame


def extract_raws(video_path: str, rotate: int = 0, flip: bool = False):
    """อ่านคลิป → (RawFrame หรือ None ต่อเฟรม, fps)  timestamp = frame_idx / fps (เพิ่มขึ้นเสมอ)
    rotate/flip: ปรับภาพก่อนตรวจเหมือนตอนเล่นสด (--rotate/--flip-source) ไม่งั้น --auto-baseline กับคลิปที่หมุนอยู่จะนับ 0 รอบ"""
    options = mp.tasks.vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=mp.tasks.vision.RunningMode.VIDEO, num_poses=1)
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    raws, i = [], 0
    with mp.tasks.vision.PoseLandmarker.create_from_options(options) as det:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            rgb = to_model_rgb(orient_frame(frame, rotate, flip))                 # ความละเอียดเดียวกับเกมจริง (squat_detector)
            res = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb),
                                       int(i * 1000 / fps))
            t = i / fps
            raws.append(sc.raw_from_landmarks(res.pose_world_landmarks[0], t, res.pose_landmarks[0])
                        if res.pose_world_landmarks and res.pose_landmarks else None)
            i += 1
    cap.release()
    return raws, fps


def run(video_path: str, mode: str = "oblique", verbose: bool = True, partial: bool = False):
    raws, fps = extract_raws(video_path)
    found = sum(r is not None for r in raws)
    base = sc.calibrate_offline([r for r in raws if r is not None], mode)
    out = {"video": video_path, "frames": len(raws), "pose_found": found, "reps": []}
    if base is None:
        out["error"] = "calibrate ไม่ได้ (ตรวจจับตัวครบไม่พอ)"
        if verbose:
            print(json.dumps(out, ensure_ascii=False, indent=1))
        return out
    out["fwd_known"] = base.fwd_known
    out["base"] = {k: round(v, 3) for k, v in base.feat.items() if np.isfinite(v)}
    tracker = sc.RepTracker(accept_partial=partial)
    for i, raw in enumerate(raws):
        t = i / fps
        fd = sc.to_player(raw, base) if raw is not None and sc.core_visible(raw.vis) else None
        rep = tracker.update(fd, t)
        if rep is not None:
            results = sc.evaluate_rep(rep, base, mode)
            out["reps"].append(sc.rep_payload(tracker.rep_count, rep, results, base=base))
    tail = tracker.flush()                       # partial=True: คลิปตัดก่อนยืนสุด → ประเมินเท่าที่มี
    if tail is not None:
        out["reps"].append(sc.rep_payload(tracker.rep_count, tail, sc.evaluate_rep(tail, base, mode), base=base))
    out["rep_count"] = tracker.rep_count
    if verbose:
        print(f"{video_path}: frames={len(raws)} pose={found} reps={tracker.rep_count} fwd_known={base.fwd_known}")
        for p in out["reps"]:
            print(f" rep {p['rep_id']}  {p['quality']}  t={p['t_start_s']:.2f}-{p['t_end_s']:.2f}s  penalties={p['penalty_ids']}")
            for c in p["checks"]:
                v = "-" if c["value"] is None else f"{c['value']:.3f}"
                print(f"   {c['id']:>2} {c['name']:<12} ok={str(c['ok']):<5} conf={c['confidence']:<6} val={v:<7} {', '.join(c['issues'])}")
    return out


def run_with_clips(video_path: str, mode: str = "oblique", out_dir: str = "clips_test"):
    """ผ่านที่ 1: หา pose ทั้งคลิป → ผ่านที่ 2: อ่านภาพซ้ำ ป้อน FrameRing แล้วตัดคลิปเมื่อจบแต่ละรอบ"""
    import clip_recorder as cr
    raws, fps = extract_raws(video_path)
    base = sc.calibrate_offline([r for r in raws if r is not None], mode)
    if base is None:
        print("calibrate ไม่ได้")
        return []
    ring, rec, tracker = cr.FrameRing(), None, sc.RepTracker()
    rec = cr.ClipRecorder(ring, out_dir)
    cap = cv2.VideoCapture(video_path)
    saved = []
    for i, raw in enumerate(raws):
        ok, frame = cap.read()
        if not ok:
            break
        t = i / fps
        ring.add(t, frame, None if raw is None else raw.lm, None if raw is None else raw.vis)
        fd = sc.to_player(raw, base) if raw is not None and sc.core_visible(raw.vis) else None
        rep = tracker.update(fd, t)
        if rep is not None:
            res = sc.evaluate_rep(rep, base, mode)
            payload = sc.rep_payload(tracker.rep_count, rep, res)
            path = rec.save_async(tracker.rep_count, payload["annotations"], fps)
            payload["clip"] = path
            saved.append(payload)
            print(f"rep {payload['rep_id']} {payload['quality']} penalties={payload['penalty_ids']} clip={path}")
    cap.release()
    rec.wait()
    return saved


if __name__ == "__main__":
    if "--clips" in sys.argv:
        args = [a for a in sys.argv[1:] if a != "--clips"]
        run_with_clips(args[0], args[1] if len(args) > 1 else "oblique")
    else:
        run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "oblique")
