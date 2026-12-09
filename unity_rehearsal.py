"""unity_rehearsal.py — ซ้อมเส้นทางกล้องของ Unity โดยใช้คลิปแทนเว็บแคม แล้วตรวจคลิปรีเพลย์ที่ได้ (เครื่องมือทดสอบ ไม่ใช่ส่วนของเกม)

จำลองสิ่งที่ Unity (SquatCameraControl.cs) ทำ:
  - เปิด squat_detector.main(...) ด้วย argv แบบเดียวกับ Unity:
      --headless --start-now --no-turns --clip-style video --external-menu --rotate N --udp 127.0.0.1:<port> --cmd-port <port>
  - ภาพเข้าผ่าน PreviewSource ของ Tools/run_live_camera.py (ตัวห่อเดียวกับที่ Unity ใช้ — อ่านอย่างเดียว ไม่แก้)
  - ส่งคำสั่ง all_checks + recalibrate เหมือน SquatUdpReceiver.BeginCalibration
  - เล่นคลิปต่อกันตามเวลาจริง (30 fps) นำหน้าด้วยท่ายืนนิ่ง เพื่อให้ Calibrate ผ่านเอง
  - โฟลเดอร์คลิปเป็นโฟลเดอร์ชั่วคราวเสมอ (ไม่แตะ clips\\ ของผู้ใช้) พอร์ต UDP สุ่มว่าง

แล้วรายงาน "ต่อคลิป": wait_s (ใน event เทียบกับที่ผู้ฟัง UDP วัดเอง), เปิด MP4 ได้/มีเฟรม, ขนาด/ความยาว (≤ CLIP_MAX_OUT_S และตรง duration_s),
ชื่อ repNNN_ ตรงกับ rep_id, อยู่ใน index.json, คลุมทั้งรอบหรือไม่ (เฟรมแรก ≤ t_start_s และเฟรมสุดท้าย ≥ t_end_s - 1 เฟรม),
และ (ถ้าไม่ปิดด้วย --no-pose) ผ่าน PoseLandmarker ที่ถอดจาก MP4: เห็นจมูก(0)+เท้า(31,32) ความมั่นใจ ≥ 0.5 กี่ % ของเฟรมที่สุ่ม + หัวอยู่เหนือข้อเท้า (ภาพตั้งตรง)

ตัวอย่าง:
  .\\.venv\\Scripts\\python.exe unity_rehearsal.py try_clip\\It-2F.mp4 try_clip\\It-3F.mp4
  .\\.venv\\Scripts\\python.exe unity_rehearsal.py --slowx 2 try_clip\\Mint-1F.mp4          # คลิปช้าลง 2 เท่า (รอบนานขึ้น)
  .\\.venv\\Scripts\\python.exe unity_rehearsal.py --src-rot ccw --rotate 90 try_clip\\It-2F.mp4   # กล้องตะแคงแล้วบอก --rotate

exit 0 = ทุกคลิปผ่านเกณฑ์ A1 (คลุมทั้งรอบ, เปิดได้, ความยาว, ชื่อ, index) ; 1 = มีคลิปไม่ผ่าน ; 2 = ใช้งานผิด
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "Tools")]
os.chdir(HERE)

import cv2                      # noqa: E402
import numpy as np              # noqa: E402

import clip_recorder            # noqa: E402
import squat_detector           # noqa: E402

FRAME_TOL_S = 1.0 / 30.0       # ยอมคลาดได้ 1 เฟรม (A1)
POSE_MIN_FRACTION = 0.90       # เห็นจมูก+เท้าใน ≥ 90% ของเฟรมที่สุ่ม (A1)


LAST_MARKS: dict = {}           # build_frames: switch_t = เวลา (วินาที) ที่ภาพเริ่มตะแคง (ตอนทดสอบ set_rotate กลางเกม)
LAST: dict = {}                 # ผลรอบล่าสุด (ให้เทสต์เรียกใช้): events, rows, timing, clips_dir (ถ้า --keep)


def free_udp_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def build_frames(clips, src_rot, slowx, switch=None):
    """คลิปต่อกัน: ท่ายืนนิ่งนำหน้า (คลิปแรก 5 วิ, ต่อไป 1.5 วิ) + คลิป (ซ้ำเฟรม slowx เท่า) + ยืนท้าย 1 วิ; ย่อให้ด้านยาว 1280"""
    frames, marks = [], {}
    for i, p in enumerate(clips):
        if switch and i >= switch[0]:
            src_rot = switch[1]                                       # ตั้งแต่คลิปที่ N กล้อง "ตะแคง" (จำลองผู้ใช้หมุนกล้องกลางเกม)
            marks.setdefault("switch_t", len(frames) / 30.0)
        cap = cv2.VideoCapture(str(p))
        if not cap.isOpened():
            raise SystemExit(f"เปิดคลิปไม่ได้: {p}")
        fs = []
        while True:
            ok, f = cap.read()
            if not ok:
                break
            if src_rot == "ccw":
                f = cv2.rotate(f, cv2.ROTATE_90_COUNTERCLOCKWISE)
            elif src_rot == "180":
                f = cv2.rotate(f, cv2.ROTATE_180)
            elif src_rot == "cw":
                f = cv2.rotate(f, cv2.ROTATE_90_CLOCKWISE)
            h, w = f.shape[:2]
            k = 1280 / max(h, w)
            fs.append(cv2.resize(f, (int(w * k) // 2 * 2, int(h * k) // 2 * 2)))
        cap.release()
        fs = [g for g in fs for _ in range(slowx)]
        hold = int(30 * (5.0 if i == 0 else (3.5 if marks else 1.5)))
        frames += [fs[0]] * hold + fs + [fs[-1]] * 30
    LAST_MARKS.update(marks)
    return frames


class LiveSim:
    """กล้องสดจำลอง: คืนเฟรมตามนาฬิกาจริง 30 fps (เหมือนเว็บแคม)"""
    is_live, fps = True, 30.0

    def __init__(self, frames):
        self.frames, self.t0, self.last, self.dropped = frames, None, -1, 0

    def read(self):
        now = time.perf_counter()
        if self.t0 is None:
            self.t0 = now
        k = int((now - self.t0) * 30)
        if k <= self.last:
            time.sleep(max(0.0, (self.last + 1) / 30 - (now - self.t0)))
            now = time.perf_counter()
            k = int((now - self.t0) * 30)
        if k >= len(self.frames):
            return "end", None, None, None
        self.dropped += max(0, k - self.last - 1)
        self.last = k
        return "ok", self.frames[k], now - self.t0, now

    def close(self):
        pass


def pose_scan(path, n_samples=12):
    """ถอดเฟรมจาก MP4 แล้วให้ PoseLandmarker (โมเดลเดียวกับตัวตรวจ) ดู: คืน (สัดส่วนเฟรมที่เห็นจมูก+เท้า, สัดส่วนที่หัวอยู่เหนือข้อเท้า, จำนวนที่สุ่ม)"""
    import mediapipe as mp
    opts = mp.tasks.vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(HERE / "pose_landmarker_lite.task")),
        running_mode=mp.tasks.vision.RunningMode.IMAGE, num_poses=1)
    cap = cv2.VideoCapture(str(path))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    seen = upright = tot = 0
    with mp.tasks.vision.PoseLandmarker.create_from_options(opts) as det:
        for idx in np.linspace(0, max(n - 1, 0), n_samples).astype(int):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(idx))
            ok, fr = cap.read()
            if not ok:
                continue
            tot += 1
            rgb = cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)
            res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
            if not res.pose_landmarks:
                continue
            lm = res.pose_landmarks[0]
            if min(lm[0].visibility, lm[31].visibility, lm[32].visibility) >= 0.5:
                seen += 1
            ank_y = (lm[27].y + lm[28].y) / 2
            if lm[0].y < ank_y:
                upright += 1
    cap.release()
    return (seen / tot if tot else 0.0), (upright / tot if tot else 0.0), tot


def run(args) -> int:
    clips = [Path(c) for c in args.clips]
    for c in clips:
        if not c.is_file():
            print(f"ผิดพลาด: ไม่พบคลิป {c}", file=sys.stderr)
            return 2
    from run_live_camera import PreviewSource            # ตัวห่อของ Unity เอง (Tools/run_live_camera.py)
    cdir = Path(tempfile.mkdtemp(prefix="unity_rehearsal_"))
    udp, cmd = free_udp_port(), free_udp_port()
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", udp))
    rx.settimeout(0.3)
    evs, stop = [], [False]

    def listen():
        while not stop[0]:
            try:
                d, _ = rx.recvfrom(65535)
            except socket.timeout:
                continue
            evs.append((time.perf_counter(), len(d), json.loads(d.decode("utf-8"))))
    threading.Thread(target=listen, daemon=True).start()

    def send(c):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(c.encode(), ("127.0.0.1", cmd))
        s.close()

    def unity_begin_calibration():                      # สิ่งที่ SquatUdpReceiver.BeginCalibration ส่ง
        time.sleep(0.5)
        send('{"cmd":"all_checks"}')
        send('{"cmd":"recalibrate"}')
    threading.Thread(target=unity_begin_calibration, daemon=True).start()
    frames_all = build_frames(clips, args.src_rot, args.slowx, (args.switch_after, args.switch_src_rot) if args.switch_after else None)
    if args.switch_after:
        def unity_set_rotate():                          # ผู้ใช้หมุนกล้องกลางเกม → Unity ส่ง set_rotate
            time.sleep(max(0.0, LAST_MARKS["switch_t"] - 0.3))
            send(json.dumps({"cmd": "set_rotate", "deg": args.switch_rotate}))
        threading.Thread(target=unity_set_rotate, daemon=True).start()

    windows = {}
    orig_save = clip_recorder.ClipRecorder.save_async

    def spy(self, rep_id, annotations, fps=30.0, on_done=None, tag="", rep_span=None):
        if annotations:
            t0, t1 = self.plan_window(annotations, rep_span)
            e = self.ring.window(t0, t1)
            windows[rep_id] = {"first": e[0][0] if e else None, "last": e[-1][0] if e else None, "n": len(e)}
        return orig_save(self, rep_id, annotations, fps, on_done, tag, rep_span)
    clip_recorder.ClipRecorder.save_async = spy
    if args.fail_rep:
        ow = clip_recorder.write_mp4

        def fw(path, fr, fps, size):
            if f"rep{args.fail_rep:03d}_" in path:
                return 0
            return ow(path, fr, fps, size)
        clip_recorder.write_mp4 = fw

    argv = ["--source", "0", "--headless", "--start-now", "--no-turns", "--clip-style", "video", "--external-menu",
            "--rotate", str(args.rotate), "--clips-dir", str(cdir), "--udp", f"127.0.0.1:{udp}", "--cmd-port", str(cmd), "--quiet"]
    if args.quit_wait_s is not None:
        argv += ["--quit-wait-s", str(args.quit_wait_s)]
    print(f"โฟลเดอร์คลิปชั่วคราว: {cdir}\nargv: {' '.join(argv)}\nclips: {[str(c) for c in clips]}  slowx={args.slowx} src_rot={args.src_rot}", flush=True)
    t_start = time.perf_counter()
    try:
        squat_detector.main(argv, source=PreviewSource(LiveSim(frames_all)))
    finally:
        clip_recorder.ClipRecorder.save_async = orig_save
    time.sleep(0.8)
    stop[0] = True
    total_s = time.perf_counter() - t_start

    reps, clip_ev = {}, {}
    for w, _l, e in evs:
        if e["type"] == "rep":
            reps[e["rep_id"]] = (w, e)
        elif e["type"] == "clip_ready":
            clip_ev[e["rep_id"]] = (w, e)
    index = json.loads((cdir / "index.json").read_text(encoding="utf-8")) if (cdir / "index.json").is_file() else []
    in_index = {c["rep_id"] for c in index}
    timing = []
    if (cdir / "timing.jsonl").is_file():
        timing = [json.loads(x) for x in (cdir / "timing.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]

    rows, fails, pose_tot = [], 0, [0, 0]
    for rid, (rw, rep) in sorted(reps.items()):
        if not rep.get("annotations"):
            continue                                              # รอบถูก: ไม่มีคลิป
        row = {"rep_id": rid, "penalty_ids": rep["penalty_ids"], "rep_t": (round(rep["t_start_s"], 2), round(rep["t_end_s"], 2)), "problems": []}
        ce = clip_ev.get(rid)
        if ce is None:
            row["problems"].append("ไม่มี clip_ready")
            rows.append(row)
            fails += 1
            continue
        cw, e = ce
        row.update({"status": e["status"], "wait_s": e.get("wait_s"), "listener_wait_s": round(cw - rw, 2), "duration_s": e.get("duration_s")})
        if e.get("wait_s") is not None and abs(e["wait_s"] - (cw - rw)) > 0.2:
            row["problems"].append(f"wait_s {e['wait_s']} ต่างจากที่ผู้ฟังวัด {cw - rw:.2f} เกิน 0.2 วิ")
        if e["status"] != "ok" or not e.get("path"):
            row["problems"].append(f"คลิปไม่สำเร็จ: {e.get('error')}")
        else:
            path = Path(e["path"])
            cap = cv2.VideoCapture(str(path))
            wv, hv, nf = int(cap.get(3)), int(cap.get(4)), int(cap.get(7))
            cap.release()
            row.update({"size": f"{wv}x{hv}", "frames": nf, "mp4_s": round(nf / 30.0, 2)})
            if not path.is_file() or nf <= 0:
                row["problems"].append("เปิด MP4 ไม่ได้/ไม่มีเฟรม")
            if nf / 30.0 > clip_recorder.CLIP_MAX_OUT_S + 0.1:
                row["problems"].append(f"MP4 ยาว {nf / 30.0:.1f} วิ > {clip_recorder.CLIP_MAX_OUT_S:g}")
            if e.get("duration_s") is not None and abs(e["duration_s"] - nf / 30.0) > 0.1:
                row["problems"].append(f"duration_s {e['duration_s']} ไม่ตรงไฟล์ {nf / 30.0:.2f}")
            if not path.name.startswith(f"rep{rid:03d}_"):
                row["problems"].append("ชื่อไฟล์ไม่ตรง rep_id")
            if rid not in in_index:
                row["problems"].append("ไม่อยู่ใน index.json")
            row["upright_shape"] = hv > wv
            if hv <= wv:                                          # คลิปทดสอบเป็นภาพตั้ง (พอร์ตเทรต) → MP4 ต้องสูงกว่ากว้างเสมอ
                row["problems"].append("MP4 ไม่ตั้ง (สูง ≤ กว้าง)")
            wn = windows.get(rid)
            if wn and wn["first"] is not None:
                row["covers_start_margin_s"] = round(rep["t_start_s"] - wn["first"], 2)
                row["covers_end_margin_s"] = round(wn["last"] - rep["t_end_s"], 2)
                if wn["first"] > rep["t_start_s"] + 1e-6:
                    row["problems"].append("ไม่คลุมต้นรอบ")
                if wn["last"] < rep["t_end_s"] - FRAME_TOL_S:
                    row["problems"].append("ไม่คลุมท้ายรอบ")
            else:
                row["problems"].append("ไม่มีเฟรมใน ring")
            if not args.no_pose and nf > 0:
                seen, up, tot = pose_scan(path)
                row["pose_seen"], row["pose_upright"], row["pose_n"] = round(seen, 2), round(up, 2), tot
                if up < POSE_MIN_FRACTION:
                    row["problems"].append(f"หัวไม่อยู่เหนือข้อเท้าใน {1 - up:.0%} ของเฟรม (ภาพกลับหัว/ตะแคง?)")
                pose_tot[0] += round(seen * tot)
                pose_tot[1] += tot                                # ตัดสินที่ยอดรวมทุกคลิป (รายคลิปแค่แสดง: เฟรมต้นๆ ที่คนตัวเล็กมักหลุด)
        fails += bool(row["problems"])
        rows.append(row)

    LAST.update(events=[e for _, _, e in evs], rows=rows, timing=timing, windows=windows, index=index)
    print("\n=== ตารางต่อคลิป ===")
    hdr = ("rep", "ผิดข้อ", "rep t(s)", "wait_s", "ผู้ฟัง", "mp4", "เฟรม", "ต้น+", "ท้าย+", "pose", "ตั้ง", "ผล")
    print(" | ".join(hdr))
    for r in rows:
        print(" | ".join(str(x) for x in (
            r["rep_id"], r["penalty_ids"], r["rep_t"], r.get("wait_s"), r.get("listener_wait_s"), r.get("size"), r.get("frames"),
            r.get("covers_start_margin_s"), r.get("covers_end_margin_s"), r.get("pose_seen"), r.get("pose_upright"),
            "ผ่าน" if not r["problems"] else "ไม่ผ่าน: " + "; ".join(r["problems"]))))
    if pose_tot[1]:
        frac = pose_tot[0] / pose_tot[1]
        print(f"\nPoseLandmarker ถอดจาก MP4: เห็นจมูก+เท้า (vis>=0.5) {pose_tot[0]}/{pose_tot[1]} เฟรมที่สุ่ม = {frac:.0%} (เกณฑ์ >= {POSE_MIN_FRACTION:.0%})")
        if frac < POSE_MIN_FRACTION:
            fails += 1
    waits = [r["wait_s"] for r in rows if r.get("wait_s") is not None]
    if waits:
        print(f"\nwait_s: n={len(waits)} p50={np.percentile(waits, 50):.1f} p95={np.percentile(waits, 95):.1f} max={max(waits):.1f}")
    print(f"timing.jsonl: {len(timing)} บรรทัด ({'ตรงจำนวนคลิป' if len(timing) == len(rows) else 'ไม่ตรงจำนวนคลิป ' + str(len(rows))})")
    cnt = collections.Counter(e["type"] for _, _, e in evs)
    for w, _l, e in evs:
        if e["type"] == "rep_rejected":
            print(f"rep_rejected: reason={e.get('reason')} t={e.get('t')}")
    print(f"event: {dict(cnt)}  ใช้เวลาทั้งหมด {total_s:.0f} วิ")
    leftover = sorted(p.name for p in cdir.glob("*.part"))
    if leftover:
        print(f"ไฟล์ .part ค้าง: {leftover}")
        fails += 1
    print(f"\nสรุป: {len(rows)} คลิป ไม่ผ่าน {fails}")
    return 1 if fails else 0


def main(argv=None) -> int:
    for s_ in (sys.stdout, sys.stderr):
        try:
            s_.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clips", nargs="+", help="คลิปที่เล่นต่อกันเป็น 'กล้อง'")
    ap.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help="ค่า --rotate ที่ Unity จะส่ง")
    ap.add_argument("--src-rot", default="none", choices=["none", "ccw", "cw", "180"], help="หมุนภาพต้นทางก่อนป้อน (จำลองกล้องตั้งตะแคง)")
    ap.add_argument("--switch-after", type=int, default=0, help="ตั้งแต่คลิปลำดับที่ N (นับจาก 0) ภาพต้นทางหมุนตาม --switch-src-rot และส่ง set_rotate --switch-rotate กลางเกม")
    ap.add_argument("--switch-src-rot", default="ccw", choices=["ccw", "cw", "180"])
    ap.add_argument("--switch-rotate", type=int, default=90, choices=[0, 90, 180, 270])
    ap.add_argument("--slowx", type=int, default=1, help="ซ้ำเฟรมกี่เท่า (2 = รอบนานขึ้น 2 เท่า)")
    ap.add_argument("--fail-rep", type=int, default=0, help="บังคับให้คลิปของ rep นี้เขียนไม่สำเร็จ (ทดสอบ status=failed)")
    ap.add_argument("--quit-wait-s", type=float, default=None, help="ส่งต่อให้ squat_detector (--quit-wait-s)")
    ap.add_argument("--keep", action="store_true", help="ไม่ลบโฟลเดอร์คลิปชั่วคราวตอนจบ (ไว้เปิดดู MP4)")
    ap.add_argument("--no-pose", action="store_true", help="ไม่ตรวจ MP4 ด้วย PoseLandmarker (เร็วขึ้น)")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
