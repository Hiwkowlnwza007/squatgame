"""trainer_session.py — เครื่องมือเดียวสำหรับ "เก็บข้อมูลสควอช -> ให้เทรนเนอร์ตัดสินแบบตาบอด -> เทียบกับโปรแกรม"

ขั้นตอน (ดู TRAINER_STUDY.md):
  1) py -3.12 trainer_session.py record --name สมชาย          บันทึกวิดีโอทั้งเซสชัน + ผลโปรแกรมทีละครั้ง
  2) py -3.12 trainer_session.py pack --all                    สร้างแพ็กเกจให้เทรนเนอร์ (ไม่มีผลโปรแกรมอยู่ในไฟล์)
  3) py -3.12 trainer_session.py compare --answers trainer_answers.json --all   เทียบคำตอบเทรนเนอร์กับโปรแกรม

หลักการ: ไม่แก้ตัวตรวจท่า (squat_criteria.py) — ใช้ App/main ของ squat_detector.py ตามเดิม แล้วเสียบ "ตัวบันทึก" ครอบ
(เขียนวิดีโอในเธรดแยก ไม่ถ่วงลูปตรวจท่า) ผลโปรแกรมทุกครั้งถูกเก็บลง results.json ในโฟลเดอร์เซสชัน
"""
from __future__ import annotations

import argparse
import csv
import html as htmlmod
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
STUDY_DIR = "trainer_study"
RESULTS_NAME = "results.json"
VIDEO_NAME = "video.mp4"
PAD_S = 0.6                       # ขยายช่วงวิดีโอของแต่ละครั้งก่อน/หลังเล็กน้อย ให้เทรนเนอร์เห็นการเริ่ม/จบท่า (ค่าตั้งต้น)

# ท่าที่ "สั่งให้ทำ" (ปุ่มตัวเลขตอนบันทึก; ไม่บังคับ; ค่าค้างไว้จนกว่าจะกดเปลี่ยน)
INSTRUCT_LABELS = {0: "ท่าถูก", 1: "ตื้นเกินไป", 2: "ลึกเกินไป", 3: "เข่าหุบ", 4: "เท้ากว้าง", 5: "เท้าแคบ"}
# ชนิดที่ผิดที่เทรนเนอร์ติ๊กได้ (id -> ข้อความ)
WRONG_KINDS = [("shallow", "ตื้นไป"), ("deep", "ลึกเกิน"), ("knee", "เข่าหุบ"),
               ("wide", "เท้ากว้าง"), ("narrow", "เท้าแคบ"), ("other", "อื่นๆ")]
CATEGORY_NAMES = {"shallow": "ย่อตื้นไป (ข้อ 9)", "deep": "ย่อลึกเกิน (ข้อ 9)", "knee": "เข่าหุบ (ข้อ 5)",
                  "wide": "เท้ากว้าง (ข้อ 11)", "narrow": "เท้าแคบ (ข้อ 11)"}
CATEGORY_ORDER = ["shallow", "deep", "knee", "wide", "narrow"]


class ThaiArgumentParser(argparse.ArgumentParser):
    """ข้อความ error เป็นภาษาไทยที่อ่านง่าย (argparse เดิมเป็นอังกฤษ)"""

    def error(self, message):
        self.exit(2, f"ผิดพลาด: {message}\nลองพิมพ์ -h เพื่อดูวิธีใช้ (ภาษาไทย)\n")


def _utf8_stdout():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(HERE), capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() or None
    except Exception:                                    # noqa: BLE001
        return None


def _safe_name(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip())
    return s.strip("._") or "player"


def _write_json_atomic(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# บันทึกวิดีโอทั้งเซสชัน (เธรดแยก: ลูปตรวจท่าแค่ส่งเฟรมเข้าคิว ไม่เข้ารหัสเอง)
# ---------------------------------------------------------------------------
class SessionVideo:
    """เขียน H.264 (ffmpeg ของ imageio-ffmpeg) ด้วยอัตราเฟรมคงที่ — เวลาในวิดีโอ = เวลาจริงของเซสชัน
    (เฟรมที่หายถูกเติมซ้ำเฟรมล่าสุด เฟรมที่เกินถูกข้าม) จึงใช้เวลาของครั้งที่ตรวจเจอชี้ตำแหน่งในวิดีโอได้ตรงๆ"""

    def __init__(self, path: Path, fps: float, blocking: bool, max_dim: int = 960):
        self.path = Path(path)
        self.vf = int(min(30, max(10, round(fps))))
        self.blocking, self.max_dim = blocking, max_dim
        self.q: queue.Queue = queue.Queue(maxsize=120)
        self.n_written = 0
        self.dropped = 0                  # เฟรมที่ทิ้งเพราะเธรดเขียนตามไม่ทัน (กล้องสด) — วิดีโอยังเวลาตรง แค่กระตุกขึ้น
        self.codec, self.error, self.size = "h264", None, None
        self._proc, self._cv_writer = None, None
        self._part = Path(str(self.path) + ".part")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def put(self, tt: float, frame) -> None:
        if self.blocking:
            self.q.put((tt, frame))
        else:
            try:
                self.q.put_nowait((tt, frame))
            except queue.Full:
                self.dropped += 1

    def _open(self, frame) -> None:
        import cv2
        h, w = frame.shape[:2]
        if max(w, h) > self.max_dim:                       # ย่อให้ด้านยาวไม่เกิน max_dim (คลิปแนวตั้ง/แนวนอนก็ได้)
            k = self.max_dim / max(w, h)
            w, h = int(w * k), int(h * k)
        w, h = w - (w % 2), h - (h % 2)
        self.size = (w, h)
        try:
            import imageio_ffmpeg
            cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                   "-s", f"{w}x{h}", "-r", str(self.vf), "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "24", "-threads", "2", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4",
                   str(self._part)]
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except Exception as exc:                          # noqa: BLE001  ไม่มี ffmpeg → วิดีโอที่เบราว์เซอร์อาจเล่นไม่ได้
            self.codec = "mp4v"
            self.error = f"ไม่มี imageio-ffmpeg ({type(exc).__name__}) ใช้ mp4v แทน (เบราว์เซอร์บางตัวอาจเล่นไม่ได้)"
            self._cv_writer = cv2.VideoWriter(str(self._part), cv2.VideoWriter_fourcc(*"mp4v"), self.vf, (w, h))

    def _write(self, tt: float, frame) -> None:
        import cv2
        if self._proc is None and self._cv_writer is None:
            self._open(frame)
        w, h = self.size
        if frame.shape[1] != w or frame.shape[0] != h:
            frame = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        data = None
        target = int(round(tt * self.vf))
        while self.n_written <= target:
            if self._proc is not None:
                if data is None:
                    data = np.ascontiguousarray(frame).tobytes()
                self._proc.stdin.write(data)
            else:
                self._cv_writer.write(frame)
            self.n_written += 1

    def _run(self) -> None:
        failed = False
        while True:
            item = self.q.get()
            if item is None:
                break
            if failed:
                continue                                   # พังแล้ว: ระบายคิวทิ้ง ไม่ให้ลูปหลักค้าง
            try:
                self._write(*item)
            except Exception as exc:                       # noqa: BLE001
                failed = True
                self.error = f"เขียนวิดีโอไม่สำเร็จ: {type(exc).__name__}: {exc}"[:200]
        self._close()

    def _close(self) -> None:
        try:
            if self._proc is not None:
                try:
                    self._proc.stdin.close()
                except OSError:
                    pass
                err = self._proc.stderr.read()
                rc = self._proc.wait(timeout=120)
                if rc != 0:
                    self.error = self.error or f"ffmpeg ล้มเหลว: {err[:150]!r}"
            if self._cv_writer is not None:
                self._cv_writer.release()
            if self._part.exists() and self.n_written > 0 and (self._proc is None or self._proc.returncode == 0):
                os.replace(self._part, self.path)
            elif self._part.exists():
                self._part.unlink()
        except Exception as exc:                           # noqa: BLE001
            self.error = self.error or f"ปิดวิดีโอไม่สำเร็จ: {exc}"[:200]

    def finish(self) -> None:
        self.q.put(None)
        self._thread.join(timeout=300)

    @property
    def duration_s(self) -> float:
        return self.n_written / self.vf if self.n_written else 0.0


# ---------------------------------------------------------------------------
# ตัวเก็บข้อมูลเซสชัน (ครอบ App เดิมของ squat_detector — ไม่แก้ตัวตรวจท่า)
# ---------------------------------------------------------------------------
class Recorder:
    def __init__(self, folder: Path, player: str, source: str, argv: list, live: bool):
        import squat_criteria as sc
        self.sc = sc
        self.folder, self.player, self.source, self.live = Path(folder), player, source, live
        self.video: SessionVideo | None = None
        self.t0: float | None = None
        self.label = 0                                     # ท่าที่สั่ง (ค้างไว้จนกด 0-5 ใหม่)
        self.pending_label = 0
        self.reps: list[dict] = []
        self.rejected: list[dict] = []
        self.events: list[dict] = []                       # เหตุการณ์สำคัญ (tracking_lost ฯลฯ)
        self.calib: dict = {"calibrated": False, "stance_blocked": False, "stance_msgs": 0, "last_message": None}
        self.app = None
        self.created = datetime.now().isoformat(timespec="seconds")
        self.finished = False
        self.commit = _git_commit()
        self.argv = argv
        self.notes: list[str] = []
        # เก็บเกณฑ์ที่ใช้จริงไว้กับข้อมูล (เผื่อปรับเกณฑ์ทีหลังแล้วต้องรู้ว่าตัดสินด้วยค่าไหน)
        self.th_snapshot = json.loads(json.dumps(sc.TH, default=float))
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(HERE / "squat_criteria.py", self.folder / "squat_criteria_snapshot.py")
        except OSError:
            self.notes.append("คัดลอก squat_criteria.py ไม่ได้")

    # ----- วิดีโอ -----
    def on_frame(self, app, frame, t: float) -> None:
        if self.t0 is None:
            self.t0 = t
        if self.video is None:
            self.video = SessionVideo(self.folder / VIDEO_NAME, getattr(app, "fps", 30.0) or 30.0, blocking=not self.live)
        self.video.put(t - self.t0, frame)

    # ----- เหตุการณ์จากตัวตรวจท่า -----
    def on_event(self, ev: dict) -> None:
        ty = ev.get("type")
        if ty == "calibrated":
            self.calib.update({"calibrated": True, "stance_ratio": ev.get("stance_ratio"),
                               "hip_height_m": ev.get("hip_height_m"), "fwd_known": ev.get("fwd_known"),
                               "t": ev.get("t")})
            print("  [Calibrate สำเร็จ] ทำสควอชได้เลย", flush=True)
        elif ty == "calib_status":
            msg = ev.get("message") or ""
            self.calib["last_message"] = msg
            if "สะโพก" in msg:                              # ข้อความของด่านระยะเท้า (กว้างเกิน/ชิดเกิน)
                self.calib["stance_blocked"] = True
                self.calib["stance_msgs"] += 1
        elif ty == "rep_start":
            self.pending_label = self.label
        elif ty == "rep":
            self._add_rep(ev)
        elif ty == "rep_rejected":
            self.rejected.append({"t": ev.get("t"), "reason": ev.get("reason"), "message": ev.get("message")})
        elif ty in ("tracking_lost", "camera_lost", "camera_back"):
            self.events.append({"type": ty, "t": ev.get("t")})

    def _add_rep(self, ev: dict) -> None:
        t0 = self.t0 or 0.0
        ts, te = ev.get("t_start_s"), ev.get("t_end_s")
        rec = {"rep_id": ev.get("rep_id"), "t_start_s": ts, "t_end_s": te,
               "video_start_s": None if ts is None else round(max(0.0, ts - t0 - PAD_S), 3),
               "video_end_s": None if te is None else round(te - t0 + PAD_S, 3),
               "instructed_label": self.pending_label, "instructed_name": INSTRUCT_LABELS.get(self.pending_label),
               "correct": ev.get("correct"), "penalty_ids": ev.get("penalty_ids", []),
               "quality": ev.get("quality"), "damage": ev.get("damage"),
               "checks": ev.get("checks", []), "annotations": ev.get("annotations", []),
               "latency_ms": ev.get("latency_ms")}
        self.reps.append(rec)
        verdict = "ถูก" if rec["correct"] else "โปรแกรมหักโทษข้อ " + ",".join(map(str, rec["penalty_ids"]))
        print(f"  [ครั้งที่ {rec['rep_id']}] บันทึกแล้ว ({verdict})", flush=True)
        self.save()                                         # บันทึกทุกครั้ง: ปิดโปรแกรมกลางทางก็ไม่เสียข้อมูล

    # ----- บันทึกไฟล์ -----
    def build(self, final: bool) -> dict:
        v = self.video
        pm = list(self.app.proc_ms) if self.app is not None else []
        return {
            "format": "trainer_session/1", "player": self.player, "created": self.created, "finished": final,
            "commit": self.commit, "source": self.source, "live_camera": self.live, "argv": self.argv,
            "video": {"file": VIDEO_NAME if (v is not None and v.n_written) else None,
                      "fps": None if v is None else v.vf,
                      "size": None if v is None or v.size is None else list(v.size),
                      "duration_s": None if v is None else round(v.duration_s, 3),
                      "codec": None if v is None else v.codec,
                      "dropped_frames": None if v is None else v.dropped,
                      "error": None if v is None else v.error},
            "t0": self.t0,
            "calibration": self.calib,
            "penalized_ids": list(self.sc.PENALIZED_IDS) if self.sc.PENALIZED_IDS is not None else None,
            "th": self.th_snapshot,
            "instruct_labels": {str(k): v_ for k, v_ in INSTRUCT_LABELS.items()},
            "reps": self.reps, "rejected": self.rejected, "events": self.events,
            "frame_ms": ({"n": len(pm), "mean": round(float(np.mean(pm)), 2), "p50": round(float(np.percentile(pm, 50)), 2),
                          "p95": round(float(np.percentile(pm, 95)), 2), "max": round(float(max(pm)), 2)} if pm else None),
            "notes": self.notes,
        }

    def save(self, final: bool = False) -> None:
        try:
            _write_json_atomic(self.folder / RESULTS_NAME, self.build(final))
        except Exception as exc:                            # noqa: BLE001  บันทึกพังต้องไม่ทำให้ตัวตรวจท่าล้ม
            print(f"[คำเตือน] บันทึก results.json ไม่ได้: {exc}", file=sys.stderr, flush=True)

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        if self.video is not None:
            self.video.finish()
        self.save(final=True)

    # ----- ปุ่ม + แถบสถานะบนหน้าจอ -----
    def set_label(self, n: int) -> None:
        if n in INSTRUCT_LABELS:
            self.label = n
            print(f"  [ท่าที่สั่งครั้งต่อไป = {n}: {INSTRUCT_LABELS[n]}]", flush=True)

    def compose(self, disp, app):
        """ต่อแถบข้อความใต้ภาพ (ไม่ทับภาพ/ข้อความของตัวตรวจท่า) บอกผู้เล่นว่าอยู่ขั้นไหน"""
        import cv2
        h, w = disp.shape[:2]
        strip = np.zeros((104, w, 3), np.uint8)
        st = app.state
        if st == "PLAY":
            n = app.tracker.rep_count
            line1, col = f"ขั้น 3/3  ทำได้เลย!  ครั้งที่ {n + 1}", (0, 255, 0)
        elif st == "CALIBRATE":
            line1, col = f"ขั้น 2/3  ยืนนิ่งๆ ให้เห็นทั้งตัว ({app.calib.message})", (0, 255, 255)
        elif st == "LOST":
            line1, col = "ตรวจจับตัวไม่ได้ — ถอยให้เห็นทั้งตัว", (0, 0, 255)
        else:
            line1, col = "ขั้น 1/3  ยืนตรงในท่าเตรียมสควอช เท้าห่างช่วงสะโพก เห็นทั้งตัว", (0, 255, 255)
        elapsed = 0.0 if self.t0 is None else max(0.0, app.last_t - self.t0)
        lab = f"ท่าที่สั่ง: {self.label} = {INSTRUCT_LABELS[self.label]}"
        T = app.tt.draw
        T(strip, line1, (12, 6), 26, col)
        T(strip, f"{lab}    (กด 0-5 เปลี่ยน)", (12, 40), 22, (255, 255, 255))
        T(strip, f"● REC {int(elapsed // 60):02d}:{int(elapsed % 60):02d}   กด q = จบเซสชัน   c = Calibrate ใหม่", (12, 72), 20, (80, 80, 255))
        return cv2.vconcat([disp, strip])


def _make_rec_app(base_cls, rec: Recorder):
    class RecApp(base_cls):                                # type: ignore[misc, valid-type]
        def __init__(self, args):
            super().__init__(args)
            rec.app = self
            orig = self.out.emit

            def emit(ev, stdout=True, _orig=orig):
                try:
                    rec.on_event(ev)
                except Exception as exc:                   # noqa: BLE001  ตัวบันทึกพังต้องไม่ทำให้ตัวตรวจท่าล้ม
                    print(f"[คำเตือน] บันทึกเหตุการณ์ไม่ได้: {exc}", file=sys.stderr, flush=True)
                return _orig(ev, stdout)
            self.out.emit = emit

        def step(self, frame, raw, t, t_grab):
            try:
                rec.on_frame(self, frame, t)               # แค่ใส่คิว (ไม่ copy, ไม่เข้ารหัสในลูปนี้)
            except Exception as exc:                       # noqa: BLE001
                print(f"[คำเตือน] ส่งเฟรมเข้าวิดีโอไม่ได้: {exc}", file=sys.stderr, flush=True)
            return super().step(frame, raw, t, t_grab)

        def draw(self, frame, raw, ctrl, t):
            return rec.compose(super().draw(frame, raw, ctrl, t), self)

        def on_key(self, key):
            if ord("0") <= key <= ord("9"):
                rec.set_label(key - ord("0"))
    return RecApp


# ---------------------------------------------------------------------------
# subcommand: record
# ---------------------------------------------------------------------------
def _probe_camera(index: int) -> bool:
    import cv2
    cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    try:
        if not cap.isOpened():
            return False
        t0 = time.time()
        while time.time() - t0 < 3.0:
            ok, _ = cap.read()
            if ok:
                return True
        return False
    finally:
        cap.release()


def cmd_record(a) -> int:
    import squat_detector as sd
    if not a.name or not a.name.strip():
        print("ผิดพลาด: ต้องใส่ชื่อผู้เล่นด้วย เช่น  --name สมชาย", file=sys.stderr)
        return 2
    live = a.source.isdigit()
    if live:
        print(f"กำลังตรวจกล้องหมายเลข {a.source} ...", flush=True)
        if not _probe_camera(int(a.source)):
            print(f"ผิดพลาด: เปิดกล้องหมายเลข {a.source} ไม่ได้ — ลองเสียบกล้องใหม่/ปิดโปรแกรมอื่นที่ใช้กล้อง/ลอง --source 1\n"
                  f"(ซ้อมระบบโดยไม่ใช้กล้อง: --source <ไฟล์คลิป.mp4>)", file=sys.stderr)
            return 2
    elif not Path(a.source).is_file():
        print(f"ผิดพลาด: ไม่พบไฟล์คลิป {a.source}", file=sys.stderr)
        return 2
    folder = Path(a.out_dir) / f"{_safe_name(a.name)}_{datetime.now():%Y%m%d_%H%M%S}"
    argv = ["--source", a.source, "--no-clips", "--no-turns", "--start-now", "--external-menu", "--quiet",
            "--clips-dir", str(folder / "_unused_clips")]          # --no-clips = ไม่แตะโฟลเดอร์ clips\ ของผู้ใช้
    if a.headless:
        argv.append("--headless")
    if a.rotate:
        argv += ["--rotate", str(a.rotate)]
    if a.flip_source:
        argv.append("--flip-source")
    if a.max_seconds:
        argv += ["--max-seconds", str(a.max_seconds)]
    if a.auto_baseline:
        argv.append("--auto-baseline")
    rec = Recorder(folder, a.name.strip(), a.source, argv, live)
    print(f"เริ่มบันทึกเซสชันของ '{a.name}' -> {folder}", flush=True)
    if not a.headless:
        print("  ขั้น 1: ยืนท่าเตรียม  ขั้น 2: ยืนนิ่งรอ Calibrate  ขั้น 3: ทำสควอชได้เลย   (กด q ที่หน้าต่างภาพ = จบ, 0-5 = ท่าที่สั่ง)",
              flush=True)
    orig_app = sd.App
    sd.App = _make_rec_app(orig_app, rec)
    rc = 0
    try:
        sd.main(argv)
    except KeyboardInterrupt:
        print("\nหยุดด้วย Ctrl+C — กำลังบันทึกไฟล์ให้ครบ ...", flush=True)
    except Exception as exc:                                 # noqa: BLE001
        print(f"\nเกิดข้อผิดพลาด: {type(exc).__name__}: {exc}\n(ข้อมูลที่บันทึกไว้แล้วยังอยู่ครบในโฟลเดอร์เซสชัน)", file=sys.stderr)
        rec.notes.append(f"จบด้วยข้อผิดพลาด: {type(exc).__name__}: {exc}"[:200])
        rc = 1
    finally:
        sd.App = orig_app
        rec.finish()
    r = rec.build(True)
    print(f"\nจบเซสชัน: บันทึก {len(rec.reps)} ครั้ง, วิดีโอ {r['video']['duration_s']} วินาที  -> {folder}", flush=True)
    if not rec.calib["calibrated"]:
        why = " (ค้างที่ด่านระยะเท้า: ยืนกว้าง/ชิดเกินไป)" if rec.calib["stance_blocked"] else ""
        print(f"คำเตือน: ไม่เคย Calibrate สำเร็จ{why} — จะไม่มีข้อมูลรายครั้ง", file=sys.stderr)
    if r["video"]["error"]:
        print(f"คำเตือนวิดีโอ: {r['video']['error']}", file=sys.stderr)
    return rc


# ---------------------------------------------------------------------------
# อ่านเซสชัน
# ---------------------------------------------------------------------------
def find_sessions(paths: list[str], use_all: bool, study_dir: str) -> list[Path]:
    out: list[Path] = []
    if use_all:
        base = Path(study_dir)
        if base.is_dir():
            out += sorted(p for p in base.iterdir() if (p / RESULTS_NAME).is_file())
    for p in paths:
        pp = Path(p)
        if (pp / RESULTS_NAME).is_file():
            out.append(pp)
        else:
            raise SystemExit(f"ผิดพลาด: โฟลเดอร์ '{p}' ไม่ใช่เซสชัน (ไม่มี {RESULTS_NAME})")
    seen, uniq = set(), []
    for p in out:
        if str(p.resolve()) not in seen:
            seen.add(str(p.resolve()))
            uniq.append(p)
    if not uniq:
        raise SystemExit("ผิดพลาด: ไม่พบเซสชัน — ระบุโฟลเดอร์เซสชัน หรือใช้ --all (ค้นใน trainer_study/)")
    return uniq


def load_session(folder: Path) -> dict:
    try:
        data = json.loads((folder / RESULTS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ผิดพลาด: อ่าน {folder / RESULTS_NAME} ไม่ได้ ({exc})")
    data["_folder"] = folder
    data["_key"] = folder.name
    return data


# ---------------------------------------------------------------------------
# subcommand: pack (ไฟล์ที่ส่งเทรนเนอร์ต้อง "ไม่มี" ผลโปรแกรม)
# ---------------------------------------------------------------------------
PACK_ALLOWED_REP_KEYS = ("rep_id", "start", "end")


def build_pack_data(sessions: list[dict], videos: list[str]) -> dict:
    players = []
    for s, vid in zip(sessions, videos):
        dur = (s.get("video") or {}).get("duration_s") or 0
        reps = []
        for r in s["reps"]:
            if r.get("video_start_s") is None or r.get("video_end_s") is None:
                continue
            reps.append({"rep_id": r["rep_id"], "start": round(max(0.0, r["video_start_s"]), 2),
                         "end": round(min(r["video_end_s"], dur) if dur else r["video_end_s"], 2)})
        players.append({"key": s["_key"], "name": s.get("player", s["_key"]), "video": vid,
                        "duration": round(dur, 2), "reps": reps})
    return {"pack_id": f"pack_{datetime.now():%Y%m%d_%H%M%S}", "kinds": [{"id": k, "label": v} for k, v in WRONG_KINDS],
            "players": players}


def cmd_pack(a) -> int:
    folders = find_sessions(a.sessions, a.all, a.study_dir)
    sessions = [load_session(f) for f in folders]
    out = Path(a.out) if a.out else Path(a.study_dir) / f"pack_{datetime.now():%Y%m%d_%H%M%S}"
    if out.exists() and any(out.iterdir()):
        print(f"ผิดพลาด: โฟลเดอร์ปลายทาง {out} มีไฟล์อยู่แล้ว — ระบุ --out ชื่ออื่น", file=sys.stderr)
        return 2
    (out / "videos").mkdir(parents=True, exist_ok=True)
    vids, used = [], []
    for i, s in enumerate(sessions, start=1):
        src = s["_folder"] / VIDEO_NAME
        if not src.is_file() or not s["reps"]:
            print(f"ข้าม '{s['_key']}': {'ไม่มีวิดีโอ' if not src.is_file() else 'ไม่มีครั้งที่ตรวจเจอ'}", file=sys.stderr)
            continue
        dst = f"videos/p{i}.mp4"
        shutil.copy2(src, out / dst)
        vids.append(dst)
        used.append(s)
    if not used:
        print("ผิดพลาด: ไม่มีเซสชันที่ใช้ได้ (ต้องมี video.mp4 และอย่างน้อย 1 ครั้ง)", file=sys.stderr)
        return 2
    data = build_pack_data(used, vids)
    page = render_trainer_html(data)
    (out / "เปิดไฟล์นี้.html").write_text(page, encoding="utf-8")
    (out / "อ่านก่อน.txt").write_text(TRAINER_README, encoding="utf-8")
    n = sum(len(p["reps"]) for p in data["players"])
    print(f"สร้างแพ็กเกจแล้ว: {out}  ({len(data['players'])} คน, {n} ครั้ง)")
    if not a.no_zip:
        zpath = Path(str(out) + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.rglob("*")):
                if f.is_file():
                    z.write(f, Path(out.name) / f.relative_to(out))
        print(f"zip สำหรับส่ง: {zpath}")
    print("ส่งโฟลเดอร์/zip นี้ให้เทรนเนอร์ได้เลย (เปิด 'เปิดไฟล์นี้.html' ได้ทันที ไม่ต้องติดตั้งอะไร)")
    return 0


TRAINER_README = """ทำ 3 ขั้น (ใช้เวลาประมาณ 15-20 นาที)

1) ดับเบิลคลิกไฟล์  "เปิดไฟล์นี้.html"   (เปิดในเบราว์เซอร์ Chrome / Edge / Safari ได้ ไม่ต้องต่ออินเทอร์เน็ต ไม่ต้องติดตั้งอะไร)
2) ดูวิดีโอทีละครั้ง แล้วตอบ  "ถูก / ผิด / ไม่แน่ใจ"
     - ถ้าผิด ให้ติ๊กว่าผิดข้อไหน (ย่อตื้นไป / ลึกเกิน / เข่าหุบ / เท้ากว้าง / เท้าแคบ / อื่นๆ)
     - ช่อง "เหตุผล / ความเห็น" สำคัญที่สุด — เขียนสั้นๆ ได้เลยว่าดูอะไรถึงตัดสินแบบนั้น (ไม่บังคับ แต่ช่วยเราปรับเกณฑ์ได้มาก)
3) กดปุ่มใหญ่ "บันทึก / ส่งคำตอบ" จะได้ไฟล์ trainer_answers.json  ->  ส่งไฟล์นี้กลับมาให้ทีม

* ระบบบันทึกคำตอบในเครื่องให้อัตโนมัติ ปิดหน้าต่างแล้วกลับมาทำต่อได้ (ใช้เครื่อง/เบราว์เซอร์เดิม)
* ในไฟล์นี้ไม่มีผลของโปรแกรมใดๆ ตัดสินด้วยสายตาของคุณได้เลย
"""


def render_trainer_html(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return TRAINER_HTML.replace("__DATA__", payload)


TRAINER_HTML = r"""<!DOCTYPE html>
<html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ตรวจท่าสควอช — แบบประเมินสำหรับเทรนเนอร์</title>
<style>
*{box-sizing:border-box}
body{font-family:"Segoe UI",Tahoma,"Noto Sans Thai",sans-serif;margin:0;background:#f3f5f8;color:#1b2430;font-size:18px}
header{position:sticky;top:0;z-index:5;background:#12304f;color:#fff;padding:10px 16px}
header h1{margin:0 0 6px;font-size:20px}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.bar{flex:1;min-width:160px;height:16px;background:#355777;border-radius:8px;overflow:hidden}
.bar>div{height:100%;background:#4cd37b;width:0}
button{font:inherit;cursor:pointer;border:2px solid #12304f;background:#fff;color:#12304f;border-radius:10px;padding:8px 14px}
button.on{background:#12304f;color:#fff}
button.good.on{background:#1a8f4a;border-color:#1a8f4a}
button.bad.on{background:#c62828;border-color:#c62828}
button.unsure.on{background:#b26a00;border-color:#b26a00}
#save{background:#ffd23f;border-color:#ffd23f;color:#000;font-weight:bold;font-size:20px;padding:10px 18px}
main{max-width:980px;margin:0 auto;padding:12px}
.how{background:#fffbe6;border:2px solid #f0d56a;border-radius:12px;padding:10px 16px;margin:12px 0;font-size:19px}
.how ol{margin:6px 0 4px 20px;padding:0}
.tabs{display:flex;flex-wrap:wrap;gap:8px;margin:10px 0}
#vwrap{position:sticky;top:100px;z-index:4;background:#f3f5f8;padding:4px 0 6px}
video{width:100%;max-height:44vh;background:#000;border-radius:10px}
.ctrl{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:8px 0}
.card{background:#fff;border:3px solid #d4dbe5;border-radius:14px;padding:12px;margin:12px 0}
.card.active{border-color:#2f7de1}
.card.done{background:#f1fbf4}
.card h3{margin:0 0 8px;font-size:20px}
.kinds{margin:8px 0;display:flex;flex-wrap:wrap;gap:6px 16px}
.kinds label{display:flex;align-items:center;gap:6px;font-size:18px}
textarea,input[type=text]{width:100%;font:inherit;padding:8px;border:2px solid #9fb0c6;border-radius:8px}
textarea{min-height:84px;border-color:#2f7de1;background:#f7fbff}
.lab{font-weight:bold;margin:8px 0 4px}
.note{color:#52627a;font-size:16px}
@media (max-width:600px){body{font-size:17px}header h1{font-size:17px}}
</style></head><body>
<header>
  <h1>ตรวจท่าสควอช — แบบประเมินสำหรับเทรนเนอร์</h1>
  <div class="row">
    <div>ตอบแล้ว <b id="cnt">0/0</b></div><div class="bar"><div id="barfill"></div></div>
    <input type="text" id="tname" placeholder="ชื่อเทรนเนอร์ (ไม่บังคับ)" style="max-width:220px">
    <button id="save">บันทึก / ส่งคำตอบ</button>
  </div>
</header>
<main>
  <div class="how"><b>ทำ 3 ขั้น:</b>
    <ol><li>เลือกผู้เล่น แล้วกด <b>▶ ดูครั้งนี้</b> (วิดีโอจะเล่นเฉพาะช่วงของครั้งนั้น วนซ้ำ/เล่นช้าได้)</li>
    <li>ตอบ <b>ถูก / ผิด / ไม่แน่ใจ</b> ถ้าผิดให้ติ๊กว่าผิดข้อไหน และ <b>เขียนเหตุผล/ความเห็น</b> (สำคัญมาก)</li>
    <li>เสร็จแล้วกดปุ่มเหลือง <b>บันทึก / ส่งคำตอบ</b> ส่งไฟล์ trainer_answers.json กลับให้ทีม</li></ol>
    <div class="note">คำตอบถูกบันทึกในเครื่องอัตโนมัติ ปิดหน้าต่างแล้วกลับมาทำต่อได้ ไม่มีผลของโปรแกรมอยู่ในไฟล์นี้ ตัดสินด้วยสายตาได้เลย</div>
  </div>
  <div class="tabs" id="tabs"></div>
  <div id="vwrap"><video id="vid" controls playsinline preload="metadata"></video>
  <div class="ctrl">
    <span>ความเร็ว:</span>
    <button data-rate="0.25">0.25x</button><button data-rate="0.5">0.5x</button><button data-rate="1" class="on">1x</button>
    <label><input type="checkbox" id="loop" checked> วนซ้ำเฉพาะช่วงนี้</label>
  </div></div>
  <div id="cards"></div>
</main>
<script>
const DATA = __DATA__;
const KEY = "fq_pack_" + DATA.pack_id;
let ans = {};
try { ans = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { ans = {}; }
let tname = ans.__trainer || "";
const $ = (id) => document.getElementById(id);
let curPlayer = 0, seg = null, rate = 1;
function akey(p, r) { return p.key + "|" + r.rep_id; }
function get(p, r) { return ans[akey(p, r)] || (ans[akey(p, r)] = {verdict: null, kinds: [], other: "", comment: ""}); }
function persist() { ans.__trainer = $("tname").value; try { localStorage.setItem(KEY, JSON.stringify(ans)); } catch (e) {} updateProgress(); }
function total() { let n = 0; DATA.players.forEach(p => n += p.reps.length); return n; }
function answered() { let n = 0; DATA.players.forEach(p => p.reps.forEach(r => { if (get(p, r).verdict) n++; })); return n; }
function updateProgress() {
  const a = answered(), t = total();
  $("cnt").textContent = a + "/" + t;
  $("barfill").style.width = (t ? 100 * a / t : 0) + "%";
  document.querySelectorAll(".tabs button").forEach((b, i) => {
    const p = DATA.players[i]; const d = p.reps.filter(r => get(p, r).verdict).length;
    b.textContent = p.name + " (" + d + "/" + p.reps.length + ")";
  });
}
function showTabs() {
  const t = $("tabs"); t.innerHTML = "";
  DATA.players.forEach((p, i) => {
    const b = document.createElement("button"); b.className = i === curPlayer ? "on" : "";
    b.onclick = () => { curPlayer = i; seg = null; showTabs(); loadPlayer(); }; t.appendChild(b);
  });
}
function loadPlayer() {
  const p = DATA.players[curPlayer]; const v = $("vid");
  v.src = p.video; v.playbackRate = rate;
  renderCards(); updateProgress();
}
function playSeg(i) {
  const p = DATA.players[curPlayer], r = p.reps[i]; seg = {start: r.start, end: r.end, i: i};
  const v = $("vid"); v.currentTime = r.start; v.playbackRate = rate; v.play().catch(() => {});
  document.querySelectorAll(".card").forEach((c, k) => c.classList.toggle("active", k === i));
}
function tick() {
  const v = $("vid");
  if (seg && !v.paused && v.currentTime >= seg.end) {
    if ($("loop").checked) { v.currentTime = seg.start; } else { v.pause(); v.currentTime = seg.end; }
  }
  requestAnimationFrame(tick);
}
function renderCards() {
  const p = DATA.players[curPlayer], box = $("cards"); box.innerHTML = "";
  p.reps.forEach((r, i) => {
    const a = get(p, r);
    const c = document.createElement("div"); c.className = "card" + (a.verdict ? " done" : "");
    const h = document.createElement("h3"); h.textContent = p.name + " — ครั้งที่ " + r.rep_id; c.appendChild(h);
    const pb = document.createElement("button"); pb.textContent = "▶ ดูครั้งนี้"; pb.onclick = () => playSeg(i); c.appendChild(pb);
    const vr = document.createElement("div"); vr.className = "row"; vr.style.margin = "10px 0";
    [["correct", "ถูก", "good"], ["wrong", "ผิด", "bad"], ["unsure", "ไม่แน่ใจ", "unsure"]].forEach(([val, lab, cls]) => {
      const b = document.createElement("button"); b.textContent = lab; b.className = cls + (a.verdict === val ? " on" : "");
      b.onclick = () => { a.verdict = val; persist(); renderCards(); }; vr.appendChild(b);
    });
    c.appendChild(vr);
    if (a.verdict === "wrong") {
      const lab = document.createElement("div"); lab.className = "lab"; lab.textContent = "ผิดข้อไหน (ติ๊กได้หลายข้อ):"; c.appendChild(lab);
      const kd = document.createElement("div"); kd.className = "kinds";
      DATA.kinds.forEach(k => {
        const l = document.createElement("label"); const cb = document.createElement("input"); cb.type = "checkbox";
        cb.checked = a.kinds.indexOf(k.id) >= 0;
        cb.onchange = () => { const s = new Set(a.kinds); cb.checked ? s.add(k.id) : s.delete(k.id); a.kinds = Array.from(s); persist(); renderCards(); };
        l.appendChild(cb); l.appendChild(document.createTextNode(k.label)); kd.appendChild(l);
      });
      c.appendChild(kd);
      if (a.kinds.indexOf("other") >= 0) {
        const ot = document.createElement("input"); ot.type = "text"; ot.placeholder = "อื่นๆ: พิมพ์ว่าผิดอะไร"; ot.value = a.other;
        ot.oninput = () => { a.other = ot.value; persist(); }; c.appendChild(ot);
      }
    }
    const cl = document.createElement("div"); cl.className = "lab"; cl.textContent = "เหตุผล / ความเห็น (สำคัญ — เขียนสั้นๆ ได้ทุกครั้ง)"; c.appendChild(cl);
    const ta = document.createElement("textarea"); ta.value = a.comment; ta.placeholder = "เช่น เข่าเลยปลายเท้าแต่ยังโอเค / ลงไม่ถึงขนาน / เท้ากว้างเกินไหล่ ...";
    ta.oninput = () => { a.comment = ta.value; persist(); }; c.appendChild(ta);
    box.appendChild(c);
  });
}
$("save").onclick = () => {
  persist();
  const out = {pack_id: DATA.pack_id, trainer: $("tname").value, saved_at: new Date().toISOString(), answers: []};
  DATA.players.forEach(p => p.reps.forEach(r => { const a = get(p, r);
    out.answers.push({player_key: p.key, rep_id: r.rep_id, verdict: a.verdict, wrong_kinds: a.kinds, other_text: a.other, comment: a.comment}); }));
  const blob = new Blob([JSON.stringify(out, null, 1)], {type: "application/json"});
  const el = document.createElement("a"); el.href = URL.createObjectURL(blob); el.download = "trainer_answers.json";
  document.body.appendChild(el); el.click(); el.remove();
  alert("บันทึกแล้ว: ไฟล์ trainer_answers.json อยู่ในโฟลเดอร์ดาวน์โหลด — ส่งไฟล์นี้กลับมาให้ทีม (ตอบแล้ว " + answered() + "/" + total() + " ครั้ง)");
};
document.querySelectorAll("[data-rate]").forEach(b => b.onclick = () => {
  rate = parseFloat(b.dataset.rate); $("vid").playbackRate = rate;
  document.querySelectorAll("[data-rate]").forEach(x => x.classList.toggle("on", x === b));
});
$("tname").value = tname; $("tname").oninput = persist;
function fitTop() { $("vwrap").style.top = document.querySelector("header").offsetHeight + "px"; }
window.addEventListener("resize", fitTop); fitTop();
showTabs(); loadPlayer(); requestAnimationFrame(tick);
</script></body></html>
"""


# ---------------------------------------------------------------------------
# subcommand: compare
# ---------------------------------------------------------------------------
def program_flags(rep: dict) -> dict:
    """ผลโปรแกรมของรอบนี้แยกเป็น 5 ชนิดที่เทียบกับเทรนเนอร์ได้ (ตามข้อที่ 'นับโทษ' จริง = penalty_ids)"""
    pen = set(rep.get("penalty_ids") or [])
    chk = {c["id"]: c for c in rep.get("checks", [])}
    flags = {k: False for k in CATEGORY_ORDER}
    if 5 in pen:
        flags["knee"] = True
    if 9 in pen:
        text = " ".join((chk.get(9) or {}).get("issues") or [])
        flags["deep" if "ลึกเกิน" in text else "shallow"] = True
    if 11 in pen:
        text = " ".join((chk.get(11) or {}).get("issues") or [])
        flags["narrow" if "ชิด" in text else "wide"] = True
    return flags


def _fmt_val(v, unit=""):
    return "-" if v is None else f"{v:.3f}{unit}"


def compare_data(answers: dict, sessions: list[dict]) -> dict:
    """จับคู่คำตอบเทรนเนอร์กับผลโปรแกรมตาม (ผู้เล่น, rep_id) — ไม่พังเมื่อตอบไม่ครบ/จำนวนไม่ตรง"""
    by_key = {s["_key"]: s for s in sessions}
    ans_map, extra_ans, dup = {}, [], 0
    for a in answers.get("answers", []):
        k = (a.get("player_key"), a.get("rep_id"))
        if k in ans_map:
            dup += 1
        ans_map[k] = a
    rows, unanswered = [], []
    cat_stats = {c: {"agree": 0, "false_alarm": 0, "miss": 0} for c in CATEGORY_ORDER}
    overall = {"agree": 0, "false_alarm": 0, "miss": 0}
    unsure = unspecified = 0
    players = []
    used_keys = set()
    for s in sessions:
        pl = {"key": s["_key"], "name": s.get("player", s["_key"]), "n_reps": len(s["reps"]), "answered": 0, "unsure": 0,
              "program_wrong": 0, "trainer_wrong": 0, "agree": 0, "compared": 0,
              "calibrated": (s.get("calibration") or {}).get("calibrated"),
              "stance_ratio": (s.get("calibration") or {}).get("stance_ratio"),
              "stance_blocked": (s.get("calibration") or {}).get("stance_blocked"), "in_answers": False}
        for rep in s["reps"]:
            k = (s["_key"], rep["rep_id"])
            a = ans_map.get(k)
            used_keys.add(k)
            pf = program_flags(rep)
            prog_wrong = not rep.get("correct", True)
            pl["program_wrong"] += prog_wrong
            row = {"player": pl["name"], "key": s["_key"], "rep_id": rep["rep_id"], "program_wrong": prog_wrong,
                   "program_flags": [c for c in CATEGORY_ORDER if pf[c]], "instructed": rep.get("instructed_name"),
                   "verdict": None, "trainer_kinds": [], "comment": "", "status": "no_answer",
                   "v5": _val(rep, 5), "v9": _val(rep, 9), "v11": _val(rep, 11)}
            if a is not None:
                pl["in_answers"] = True
                v = a.get("verdict")
                row.update({"verdict": v, "trainer_kinds": list(a.get("wrong_kinds") or []),
                            "comment": (a.get("comment") or "").strip(), "other_text": (a.get("other_text") or "").strip()})
            if a is None or v not in ("correct", "wrong", "unsure"):
                row["status"] = "no_answer"
                unanswered.append(row)
            elif v == "unsure":
                row["status"] = "unsure"
                unsure += 1
                pl["answered"] += 1
                pl["unsure"] += 1
            else:
                pl["answered"] += 1
                pl["compared"] += 1
                tw = v == "wrong"
                pl["trainer_wrong"] += tw
                if prog_wrong == tw:
                    overall["agree"] += 1
                    pl["agree"] += 1
                    row["status"] = "agree"
                elif prog_wrong and not tw:
                    overall["false_alarm"] += 1
                    row["status"] = "false_alarm"
                else:
                    overall["miss"] += 1
                    row["status"] = "miss"
                kinds = set(row["trainer_kinds"])
                if tw and not (kinds - {"other"}) and "other" not in kinds:
                    unspecified += 1                                   # ผิดแต่ไม่ระบุข้อ → เทียบรายข้อไม่ได้
                    row["cat_note"] = "เทรนเนอร์ไม่ระบุข้อที่ผิด"
                else:
                    for c in CATEGORY_ORDER:
                        t_c = c in kinds
                        if pf[c] == t_c:
                            cat_stats[c]["agree"] += 1
                        elif pf[c]:
                            cat_stats[c]["false_alarm"] += 1
                        else:
                            cat_stats[c]["miss"] += 1
            rows.append(row)
        players.append(pl)
    orphan = [{"player_key": k[0], "rep_id": k[1]} for k in ans_map if k not in used_keys]
    return {"rows": rows, "overall": overall, "cat_stats": cat_stats, "unsure": unsure, "unspecified": unspecified,
            "unanswered": len(unanswered), "players": players, "orphan_answers": orphan, "duplicate_answers": dup,
            "pack_id": answers.get("pack_id"), "trainer": answers.get("trainer"),
            "n_reps": sum(len(s["reps"]) for s in sessions)}


def _val(rep: dict, cid: int):
    for c in rep.get("checks", []):
        if c.get("id") == cid:
            return c.get("value")
    return None


def _pct(a, n):
    return "-" if not n else f"{100.0 * a / n:.0f}%"


STATUS_TH = {"agree": "ตรงกัน", "false_alarm": "false alarm (โปรแกรมหัก เทรนเนอร์ว่าถูก)", "miss": "miss (โปรแกรมปล่อย เทรนเนอร์ว่าผิด)",
             "unsure": "เทรนเนอร์ไม่แน่ใจ (ไม่นับ)", "no_answer": "ยังไม่ตอบ"}
KIND_TH = dict(WRONG_KINDS)
SMALL_N_NOTE = ("หมายเหตุ: ตัวอย่างน้อย (ผู้เล่นไม่กี่คน คนละไม่กี่ครั้ง) และเทรนเนอร์ 1 คน — ตัวเลขนี้ใช้ดูว่าเกณฑ์ผิดทางตรงไหน "
                "ไม่ใช่ความแม่นยำที่แท้จริงของระบบ; รายการ 'ตรงกัน' ของรายข้อนับ 'ไม่ได้ติ๊ก' เป็นไม่ผิด (ถ้าเทรนเนอร์ติ๊กไม่ครบ ตัวเลข miss จะต่ำกว่าจริง)")


def render_console(res: dict) -> str:
    o = res["overall"]
    n = sum(o.values())
    lines = ["=" * 60, "สรุปผลเทียบเทรนเนอร์ vs โปรแกรม", "=" * 60,
             f"จำนวนครั้งที่โปรแกรมตรวจเจอทั้งหมด {res['n_reps']}  | เทียบได้ {n}  | ไม่แน่ใจ (ไม่นับ) {res['unsure']}  | ยังไม่ตอบ {res['unanswered']}",
             f"รวม: ตรงกัน {o['agree']}/{n} ({_pct(o['agree'], n)})  false alarm {o['false_alarm']}  miss {o['miss']}", "",
             "รายข้อที่นับโทษ (ติ๊กจากเทรนเนอร์ เทียบกับที่โปรแกรมหัก):"]
    for c in CATEGORY_ORDER:
        st = res["cat_stats"][c]
        m = sum(st.values())
        lines.append(f"  {CATEGORY_NAMES[c]:<22} ตรงกัน {st['agree']}/{m} ({_pct(st['agree'], m)})  false alarm {st['false_alarm']}  miss {st['miss']}")
    if res["unspecified"]:
        lines.append(f"  (เทรนเนอร์ตอบ 'ผิด' แต่ไม่ระบุข้อ {res['unspecified']} ครั้ง — นับเฉพาะรวม ไม่นับรายข้อ)")
    lines += ["", "ต่อผู้เล่น:"]
    for p in res["players"]:
        cal = "Calibrate ผ่าน" if p["calibrated"] else ("ค้างที่ด่านระยะเท้า (ไม่ผ่าน Calibrate)" if p["stance_blocked"] else "ไม่เคยผ่าน Calibrate")
        sr = "" if p["stance_ratio"] is None else f" stance_ratio={p['stance_ratio']}"
        lines.append(f"  {p['name']}: {p['n_reps']} ครั้ง ตอบแล้ว {p['answered']} (ไม่แน่ใจ {p['unsure']}) "
                     f"ตรงกัน {p['agree']}/{p['compared']}  [{cal}{sr}]" + ("" if p["in_answers"] or not p["n_reps"] else "  ** ไม่มีคำตอบของคนนี้เลย **"))
    mism = [r for r in res["rows"] if r["status"] in ("false_alarm", "miss")]
    lines += ["", f"ครั้งที่ไม่ตรงกัน {len(mism)} ครั้ง (รายละเอียดในไฟล์รายงาน HTML/CSV)"]
    for r in mism[:15]:
        lines.append(f"  {r['player']} ครั้งที่ {r['rep_id']}: {STATUS_TH[r['status']]}  "
                     f"[โปรแกรม: {','.join(CATEGORY_NAMES[c] for c in r['program_flags']) or 'ผ่าน'} | เทรนเนอร์: "
                     f"{','.join(KIND_TH.get(k, k) for k in r['trainer_kinds']) or r['verdict']}]  {r['comment'][:60]}")
    if res["orphan_answers"]:
        lines.append(f"\nคำเตือน: มีคำตอบ {len(res['orphan_answers'])} รายการที่หาครั้งในเซสชันไม่เจอ (จำนวนครั้งไม่ตรง/เซสชันไม่ครบ?)")
    if res["duplicate_answers"]:
        lines.append(f"คำเตือน: มีคำตอบซ้ำ {res['duplicate_answers']} รายการ (ใช้รายการหลังสุด)")
    if res["unanswered"]:
        lines.append(f"คำเตือน: เทรนเนอร์ยังไม่ได้ตอบ {res['unanswered']} ครั้ง")
    lines += ["", SMALL_N_NOTE]
    return "\n".join(lines)


def render_report_html(res: dict) -> str:
    e = htmlmod.escape
    o = res["overall"]
    n = sum(o.values())
    cat_rows = ""
    for c in CATEGORY_ORDER:
        st = res["cat_stats"][c]
        m = sum(st.values())
        cat_rows += (f"<tr><td>{e(CATEGORY_NAMES[c])}</td><td>{m}</td><td>{st['agree']} ({_pct(st['agree'], m)})</td>"
                     f"<td>{st['false_alarm']}</td><td>{st['miss']}</td></tr>")
    pl_rows = ""
    for p in res["players"]:
        cal = "ผ่าน" if p["calibrated"] else ("ค้างด่านระยะเท้า" if p["stance_blocked"] else "ไม่ผ่าน")
        pl_rows += (f"<tr><td>{e(p['name'])}</td><td>{p['n_reps']}</td><td>{p['answered']}</td><td>{p['unsure']}</td>"
                    f"<td>{p['agree']}/{p['compared']}</td><td>{p['program_wrong']}</td><td>{p['trainer_wrong']}</td>"
                    f"<td>{e(cal)}</td><td>{'-' if p['stance_ratio'] is None else p['stance_ratio']}</td></tr>")
    mm = ""
    for r in res["rows"]:
        if r["status"] not in ("false_alarm", "miss"):
            continue
        mm += (f"<tr><td>{e(r['player'])}</td><td>{r['rep_id']}</td><td>{e(STATUS_TH[r['status']])}</td>"
               f"<td>{e(', '.join(CATEGORY_NAMES[c] for c in r['program_flags']) or 'ผ่าน')}</td>"
               f"<td>{e(', '.join(KIND_TH.get(k, k) for k in r['trainer_kinds']) or r['verdict'] or '')}</td>"
               f"<td>เข่า(ข้อ5) {_fmt_val(r['v5'])}<br>ลึก(ข้อ9) {_fmt_val(r['v9'], ' ม.')}<br>ระยะเท้า(ข้อ11) {_fmt_val(r['v11'])}</td>"
               f"<td>{e(r['comment'])} {e(r.get('other_text', ''))}</td></tr>")
    return f"""<!DOCTYPE html><html lang="th"><head><meta charset="utf-8"><title>รายงานเทียบเทรนเนอร์ vs โปรแกรม</title>
<style>body{{font-family:Tahoma,sans-serif;margin:20px;max-width:1100px}}table{{border-collapse:collapse;margin:10px 0}}
td,th{{border:1px solid #999;padding:5px 9px;vertical-align:top}}th{{background:#e8eef6}}.note{{color:#555}}</style></head><body>
<h1>รายงานเทียบเทรนเนอร์ vs โปรแกรม</h1>
<p>ผู้ตอบ: {e(str(res.get('trainer') or '-'))} | แพ็กเกจ: {e(str(res.get('pack_id') or '-'))}</p>
<p>ครั้งที่โปรแกรมตรวจเจอ {res['n_reps']} | เทียบได้ {n} | ไม่แน่ใจ (ไม่นับ) {res['unsure']} | ยังไม่ตอบ {res['unanswered']}</p>
<h2>รวม</h2><p>ตรงกัน {o['agree']}/{n} ({_pct(o['agree'], n)}) | false alarm (โปรแกรมหัก เทรนเนอร์ว่าถูก) {o['false_alarm']} | miss (โปรแกรมปล่อย เทรนเนอร์ว่าผิด) {o['miss']}</p>
<h2>รายข้อที่นับโทษ</h2><table><tr><th>ข้อ</th><th>เทียบได้</th><th>ตรงกัน</th><th>false alarm</th><th>miss</th></tr>{cat_rows}</table>
<p class="note">เทรนเนอร์ตอบ 'ผิด' แต่ไม่ระบุข้อ {res['unspecified']} ครั้ง (ไม่นับรายข้อ)</p>
<h2>ต่อผู้เล่น</h2><table><tr><th>ผู้เล่น</th><th>จำนวนครั้ง</th><th>ตอบแล้ว</th><th>ไม่แน่ใจ</th><th>ตรงกัน</th><th>โปรแกรมหัก</th><th>เทรนเนอร์ว่าผิด</th><th>Calibrate</th><th>stance_ratio</th></tr>{pl_rows}</table>
<h2>ครั้งที่ไม่ตรงกัน (ใช้ปรับเกณฑ์)</h2><table><tr><th>ผู้เล่น</th><th>ครั้งที่</th><th>ผล</th><th>โปรแกรมหัก</th><th>เทรนเนอร์</th><th>ค่าที่วัดได้</th><th>ความเห็นเทรนเนอร์</th></tr>{mm or '<tr><td colspan=7>ไม่มี</td></tr>'}</table>
<p class="note">{e(SMALL_N_NOTE)}</p></body></html>"""


def write_csv(res: dict, path: Path) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["ผู้เล่น", "ครั้งที่", "ผลเทียบ", "โปรแกรมหัก", "ข้อที่โปรแกรมหัก", "คำตอบเทรนเนอร์", "ข้อที่เทรนเนอร์ติ๊ก",
                    "ท่าที่สั่ง", "ค่าข้อ5(เข่า)", "ค่าข้อ9(ลึก ม.)", "ค่าข้อ11(ระยะเท้า)", "ความเห็นเทรนเนอร์"])
        for r in res["rows"]:
            w.writerow([r["player"], r["rep_id"], STATUS_TH[r["status"]], "ใช่" if r["program_wrong"] else "ไม่",
                        ",".join(CATEGORY_NAMES[c] for c in r["program_flags"]), r["verdict"] or "",
                        ",".join(KIND_TH.get(k, k) for k in r["trainer_kinds"]), r.get("instructed") or "",
                        r["v5"], r["v9"], r["v11"], r["comment"]])


def cmd_compare(a) -> int:
    try:
        answers = json.loads(Path(a.answers).read_text(encoding="utf-8"))
    except OSError:
        print(f"ผิดพลาด: ไม่พบไฟล์คำตอบ {a.answers}", file=sys.stderr)
        return 2
    except ValueError:
        print(f"ผิดพลาด: ไฟล์ {a.answers} ไม่ใช่ trainer_answers.json ที่ถูกต้อง (อ่าน JSON ไม่ได้)", file=sys.stderr)
        return 2
    if not isinstance(answers, dict) or "answers" not in answers:
        print(f"ผิดพลาด: ไฟล์ {a.answers} ไม่ใช่ไฟล์คำตอบของเทรนเนอร์ (ไม่มีรายการ answers)", file=sys.stderr)
        return 2
    folders = find_sessions(a.sessions, a.all, a.study_dir)
    sessions = [load_session(f) for f in folders]
    res = compare_data(answers, sessions)
    print(render_console(res))
    out = Path(a.out) if a.out else Path(a.study_dir) / f"compare_{datetime.now():%Y%m%d_%H%M%S}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.html").write_text(render_report_html(res), encoding="utf-8")
    write_csv(res, out / "report.csv")
    _write_json_atomic(out / "report.json", {k: v for k, v in res.items()})
    print(f"\nบันทึกรายงาน: {out / 'report.html'}  และ {out / 'report.csv'}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = ThaiArgumentParser(
        prog="trainer_session.py",
        description="เครื่องมือเก็บข้อมูลสควอช -> ให้เทรนเนอร์ตัดสินแบบตาบอด -> เทียบกับโปรแกรม (ดู TRAINER_STUDY.md)",
        epilog="ตัวอย่าง:\n  py -3.12 trainer_session.py record --name สมชาย\n  py -3.12 trainer_session.py pack --all\n"
               "  py -3.12 trainer_session.py compare --answers trainer_answers.json --all",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", parser_class=ThaiArgumentParser, title="คำสั่ง", metavar="record|pack|compare")
    r = sub.add_parser("record", help="บันทึกวิดีโอ + ผลโปรแกรมทีละครั้ง", description="บันทึกเซสชันของผู้เล่น 1 คน: วิดีโอทั้งเซสชัน + ผลโปรแกรมทุกครั้ง "
                       "(กด q ที่หน้าต่างภาพ = จบ, กด 0-5 = ท่าที่สั่งให้ทำ: 0=ถูก 1=ตื้น 2=ลึกเกิน 3=เข่าหุบ 4=เท้ากว้าง 5=เท้าแคบ — ไม่บังคับ)")
    r.add_argument("--name", required=False, help="ชื่อผู้เล่น (ใช้ตั้งชื่อโฟลเดอร์)")
    r.add_argument("--source", default="0", help="เลขกล้อง (ค่าเริ่มต้น 0) หรือพาธคลิป .mp4 เพื่อซ้อม/ทดสอบ")
    r.add_argument("--out-dir", default=STUDY_DIR, help=f"โฟลเดอร์เก็บเซสชัน (ค่าเริ่มต้น {STUDY_DIR})")
    r.add_argument("--headless", action="store_true", help="ไม่เปิดหน้าต่าง (ใช้กับคลิป)")
    r.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help="หมุนภาพถ้ากล้องตะแคง")
    r.add_argument("--flip-source", action="store_true", help="กลับด้านภาพที่กล้องกลับมาให้")
    r.add_argument("--max-seconds", type=float, default=0, help="หยุดเองเมื่อครบกี่วินาที (0 = ไม่จำกัด)")
    r.add_argument("--auto-baseline", action="store_true", help="(เฉพาะคลิปซ้อม) ข้าม Calibrate สดโดยหาค่าฐานจากคลิป")
    r.add_argument("--list-labels", action="store_true", help=argparse.SUPPRESS)
    r.set_defaults(fn=cmd_record)
    p = sub.add_parser("pack", help="สร้างแพ็กเกจให้เทรนเนอร์ (ไม่มีผลโปรแกรม)", description="รวมวิดีโอ + หน้าเว็บแบบประเมิน (เปิดไฟล์นี้.html) "
                       "เป็นโฟลเดอร์และ zip เดียว ไฟล์ที่ส่งไม่มีผลโปรแกรมใดๆ")
    p.add_argument("sessions", nargs="*", help="โฟลเดอร์เซสชัน (หลายอันได้)")
    p.add_argument("--all", action="store_true", help=f"ใช้ทุกเซสชันใน {STUDY_DIR}/")
    p.add_argument("--study-dir", default=STUDY_DIR)
    p.add_argument("--out", default=None, help="โฟลเดอร์ปลายทาง (ค่าเริ่มต้น trainer_study/pack_วันเวลา)")
    p.add_argument("--no-zip", action="store_true", help="ไม่สร้างไฟล์ zip")
    p.set_defaults(fn=cmd_pack)
    c = sub.add_parser("compare", help="เทียบคำตอบเทรนเนอร์กับผลโปรแกรม", description="จับคู่ trainer_answers.json กับผลโปรแกรม ออกรายงาน HTML/CSV + สรุปในคอนโซล")
    c.add_argument("sessions", nargs="*", help="โฟลเดอร์เซสชัน (หลายอันได้)")
    c.add_argument("--answers", required=True, help="ไฟล์ trainer_answers.json ที่เทรนเนอร์ส่งกลับมา")
    c.add_argument("--all", action="store_true", help=f"ใช้ทุกเซสชันใน {STUDY_DIR}/")
    c.add_argument("--study-dir", default=STUDY_DIR)
    c.add_argument("--out", default=None, help="โฟลเดอร์รายงาน (ค่าเริ่มต้น trainer_study/compare_วันเวลา)")
    c.set_defaults(fn=cmd_compare)
    return ap


def main(argv=None) -> int:
    _utf8_stdout()
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "fn", None):
        ap.print_help()
        return 2
    try:
        return a.fn(a)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
