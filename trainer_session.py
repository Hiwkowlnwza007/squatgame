r"""trainer_session.py — เครื่องมือเดียวสำหรับ "เก็บข้อมูลสควอช -> ให้เทรนเนอร์ตัดสินแบบตาบอด -> เทียบกับโปรแกรม"

ขั้นตอน (ดู TRAINER_STUDY.md):
  1) .\.venv\Scripts\python.exe trainer_session.py record --name สมชาย          บันทึกวิดีโอทั้งเซสชัน + ผลโปรแกรมทีละครั้ง
  2) .\.venv\Scripts\python.exe trainer_session.py pack --all                    สร้างแพ็กเกจให้เทรนเนอร์ (ไม่มีผลโปรแกรมอยู่ในไฟล์)
  3) .\.venv\Scripts\python.exe trainer_session.py compare --answers trainer_answers.json --all   เทียบคำตอบเทรนเนอร์กับโปรแกรม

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
STUDY_DIR = str(HERE / "trainer_study")      # ไม่ขึ้นกับโฟลเดอร์ที่รันคำสั่ง
PRACTICE_SUBDIR = "_practice"               # เซสชันซ้อม (source เป็นคลิป) ลงที่นี่ ไม่ปนกับเซสชันจริง
RESULTS_NAME = "results.json"
VIDEO_NAME = "video.mp4"
PARTIAL_NAME = "video_partial.mp4"  # ffmpeg พังกลางทาง: ไฟล์ที่เหลือ (ไม่ลบทิ้ง)
QUEUE_FRAMES = 30                 # คิวเฟรมวิดีโอ (ย่อแล้ว) — เต็มแล้วกล้องสดจะทิ้งเฟรมและแจ้งเตือน
VIDEO_WARN_EVERY_S = 5.0          # แจ้งเตือนวิดีโอทิ้งเฟรม/พังทางคอนโซลได้ไม่ถี่เกินนี้
STOP_AFTER_REPS_S = 3.0           # --reps: ครบแล้วรอกี่วินาทีก่อนปิดเอง
REJECT_REASON_TH = {"interrupted": "ครั้งนี้ถูกตัดกลางคัน (มองไม่เห็นตัว/พัก)", "too_shallow": "ย่อตื้นเกินกว่าจะนับเป็นครั้ง",
                    "too_fast": "เร็วเกินไป", "too_slow": "ช้าเกินไป/นานเกินไป"}      # สำรองเมื่อ event ไม่มีข้อความ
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

    def __init__(self, path: Path, fps: float, blocking: bool, max_dim: int = 960, queue_size: int = QUEUE_FRAMES):
        self.path = Path(path)
        self.vf = int(min(30, max(10, round(fps))))
        self.blocking, self.max_dim = blocking, max_dim
        self.q: queue.Queue = queue.Queue(maxsize=queue_size)   # เฟรมถูกย่อก่อนเข้าคิว (<= 960x540) 30 เฟรม ~ 45 MB สูงสุด
        self.n_written = 0
        self.dropped = 0                  # เฟรมที่ทิ้งเพราะเธรดเขียนตามไม่ทัน (กล้องสด) — วิดีโอยังเวลาตรง แค่กระตุกขึ้น
        self.codec, self.error, self.size = "h264", None, None
        self.partial_path: Path | None = None   # ถ้า ffmpeg พังกลางทาง: ไฟล์ที่เหลือเก็บไว้ที่นี่ (ไม่ลบ)
        self._proc, self._cv_writer = None, None
        self._part = Path(str(self.path) + ".part")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _target_size(self, frame) -> tuple[int, int]:
        h, w = frame.shape[:2]
        if max(w, h) > self.max_dim:                       # ย่อให้ด้านยาวไม่เกิน max_dim (คลิปแนวตั้ง/แนวนอนก็ได้)
            k = self.max_dim / max(w, h)
            w, h = int(w * k), int(h * k)
        return w - (w % 2), h - (h % 2)

    def put(self, tt: float, frame) -> None:
        import cv2
        tw, th = self._target_size(frame)
        if (tw, th) != (frame.shape[1], frame.shape[0]):   # ย่อก่อนเข้าคิว: คิวไม่ถือภาพเต็มความละเอียด (และไม่ใช่บัฟเฟอร์เดียวกับตัวตรวจ)
            frame = cv2.resize(frame, (tw, th), interpolation=cv2.INTER_AREA)
        if self.blocking:
            self.q.put((tt, frame))
        else:
            try:
                self.q.put_nowait((tt, frame))
            except queue.Full:
                self.dropped += 1

    def _open(self, frame) -> None:
        import cv2
        w, h = self._target_size(frame)
        self.size = (w, h)
        try:
            import imageio_ffmpeg
            cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                   "-s", f"{w}x{h}", "-r", str(self.vf), "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "24", "-threads", "2", "-pix_fmt", "yuv420p",
                   "-g", str(self.vf * 2), "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", str(self._part)]
            # ffmpeg อยู่ "กลุ่มโปรเซสแยก" → Ctrl+C ที่คอนโซลไม่ฆ่า ffmpeg (ให้ Python ปิดมันเองอย่างเรียบร้อย)
            # และใช้ fragmented mp4: ถ้าโปรแกรมถูกฆ่ากลางทางจริงๆ ไฟล์ .part ที่ได้ก็ยังเล่นได้
            kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)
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
            rc_ok = True
            if self._proc is not None:
                try:
                    self._proc.stdin.close()
                except OSError:
                    pass
                err = self._proc.stderr.read()
                rc = self._proc.wait(timeout=120)
                if rc != 0:
                    rc_ok = False
                    self.error = self.error or f"ffmpeg ล้มเหลว: {err[:150]!r}"
            if self._cv_writer is not None:
                self._cv_writer.release()
            if self._part.exists() and self.n_written > 0 and rc_ok:
                self._finalize()
            elif self._part.exists():
                if self.n_written > 0:                      # ffmpeg พัง: ไม่ลบ เก็บเป็น video_partial.mp4 (fragmented ยังเล่นได้ส่วนใหญ่)
                    self.partial_path = self.path.with_name(PARTIAL_NAME)
                    os.replace(self._part, self.partial_path)
                else:
                    self._part.unlink()
        except Exception as exc:                           # noqa: BLE001
            self.error = self.error or f"ปิดวิดีโอไม่สำเร็จ: {exc}"[:200]

    def _finalize(self) -> None:
        """จบปกติ: แปลง fragmented -> mp4 ธรรมดาแบบ faststart (copy ไม่เข้ารหัสซ้ำ, เร็ว) เพื่อให้เบราว์เซอร์ทุกตัวเล่น/กรอได้ดี
        ถ้าแปลงไม่สำเร็จ ใช้ไฟล์ fragmented ตรงๆ (ยังเล่นได้)"""
        if self._proc is not None:
            try:
                import imageio_ffmpeg
                tmp = Path(str(self.path) + ".remux")
                r = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(self._part), "-c", "copy",
                                    "-movflags", "+faststart", "-f", "mp4", str(tmp)], capture_output=True, timeout=300)
                if r.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                    os.replace(tmp, self.path)
                    self._part.unlink()
                    return
                if tmp.exists():
                    tmp.unlink()
            except Exception:                              # noqa: BLE001
                pass
        os.replace(self._part, self.path)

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
    def __init__(self, folder: Path, player: str, source: str, argv: list, live: bool, show_result: bool = False, max_reps: int = 0):
        import squat_criteria as sc
        self.sc = sc
        self.folder, self.player, self.source, self.live = Path(folder), player, source, live
        self.video: SessionVideo | None = None
        self.t0: float | None = None
        self.label = 0                                     # ท่าที่สั่ง (ค้างไว้จนกด 0-5 ใหม่)
        self.pending_label = 0
        self.max_reps = max(0, int(max_reps or 0))          # >0 = จบเซสชันเองเมื่อตรวจเจอครบกี่ครั้ง (ผู้เล่นละ 10 ครั้ง)
        self.close_requested = False                       # ปิดหน้าต่างคอนโซล/logoff: ให้ตัวตรวจจบเองแล้วบันทึกให้เรียบร้อย
        self.notice: tuple[str, float] | None = None       # (ข้อความ "[ไม่นับ] ...", เวลาที่หมดอายุ) แสดงในแถบสถานะ
        self.n_lost = 0                                    # ตรวจจับตัวไม่ได้ (นับแยกจากครั้งที่ถูกปฏิเสธ)
        self.n_uncounted = 0                               # ครั้งที่ถูกปฏิเสธ (rep_rejected)
        self._last_reject_t = -1e9
        self.stop_at: float | None = None                  # เวลา (วินาทีของตัวตรวจ) ที่จะปิดเอง หลังครบจำนวนครั้ง
        self.show_result = show_result                     # False = ซ่อนผลโปรแกรมจากผู้เล่น (ผู้เล่นจะได้ไม่ปรับท่าตามคำติ — ข้อมูลเพี้ยน)
        self.presses: list[dict] = []                      # ผู้ดูแลกด Enter ทุกครั้งที่ผู้เล่น "ทำจริง" 1 ครั้ง (เวลาในวิดีโอ + ท่าที่สั่ง)
        self._warn_t, self._warn_dropped, self._warn_err = -1e9, 0, None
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
        self.th_snapshot = json.loads(json.dumps(sc.th_for("oblique"), default=float))   # โปรไฟล์ที่ตัดสินจริง (sc.TH ตอนนี้ยังเป็น TH_STRICT จนกว่า evaluate_rep จะสลับโปรไฟล์ -> เคยเก็บผิด 10 ค่า)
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
        self._video_warn()
        if self.close_requested or (self.stop_at is not None and t >= self.stop_at):
            app.quit = True                                # ครบจำนวนครั้งแล้ว: ปิดเองหลังเผื่อเวลาให้เห็นข้อความ (ไฟล์ปิดสมบูรณ์ตามปกติ)

    def video_problem(self) -> str | None:
        v = self.video
        if v is None:
            return None
        if v.error:
            return f"วิดีโอมีปัญหา: {v.error[:70]}"
        if v.dropped:
            return f"วิดีโอมีปัญหา: ทิ้ง {v.dropped} เฟรม"
        return None

    def _video_warn(self) -> None:
        """ทิ้งเฟรม/เขียนวิดีโอพัง → เตือนทางคอนโซล (ไม่ถี่เกิน VIDEO_WARN_EVERY_S) ส่วนแถบบนจอแสดงตลอด"""
        v = self.video
        now = time.monotonic()
        if v is None or now - self._warn_t < VIDEO_WARN_EVERY_S:
            return
        if (v.dropped and v.dropped != self._warn_dropped) or (v.error and v.error != self._warn_err):
            self._warn_t, self._warn_dropped, self._warn_err = now, v.dropped, v.error
            print(f"  [คำเตือนวิดีโอ] {self.video_problem()} (ผลตรวจท่ายังบันทึกครบ)", file=sys.stderr, flush=True)

    # ----- ปุ่ม -----
    def handle_key(self, key: int) -> bool:
        """คืน True = ปุ่มนี้ใช้แล้ว ห้ามส่งต่อให้ตัวตรวจท่า (Space = พักตัวตรวจ ซึ่งทำให้ครั้งที่ทำระหว่างพักหายไป)"""
        if ord("0") <= key <= ord("9"):
            self.set_label(key - ord("0"))
            return False
        if key in (13, 10):
            self.press_rep()
            return True
        if key == ord(" "):
            print("  [Space ถูกปิดไว้ตอนบันทึก: ไม่พักตัวตรวจ (กดนับครั้งด้วย Enter)]", flush=True)
            return True
        return False

    def press_rep(self) -> None:
        if self.t0 is None or self.app is None:
            return
        t = round(max(0.0, self.app.last_t - self.t0), 3)
        self.presses.append({"t": t, "label": self.label})
        print(f"  [กด Enter: นับด้วยมือครั้งที่ {len(self.presses)} ที่ {t:.1f} วิ]", flush=True)
        self.save()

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
            self.n_uncounted += 1
            self._last_reject_t = self.app.last_t if self.app is not None else 0.0
            self._tell_uncounted(ev.get("message") or REJECT_REASON_TH.get(ev.get("reason"), "ท่าไม่เข้าเกณฑ์ที่นับ"))
        elif ty in ("tracking_lost", "camera_lost", "camera_back"):
            self.events.append({"type": ty, "t": ev.get("t")})
            if ty == "tracking_lost":                          # แสดงให้เห็น แต่นับแยก (ไม่ใช่ครั้งที่ถูกปฏิเสธ)
                self.n_lost += 1
                print("  [ตรวจจับตัวไม่ได้] ให้ผู้เล่นถอยให้เห็นทั้งตัว", flush=True)
                if self.app is not None:
                    self.notice = ("[ตรวจจับตัวไม่ได้] ให้ผู้เล่นถอยให้เห็นทั้งตัว", self.app.last_t + 5.0)

    def _tell_uncounted(self, why: str) -> None:
        """ผู้ควบคุมต้องรู้ทันทีว่าครั้งไหนไม่ถูกนับ (ทั้งคอนโซลและแถบสถานะ ~5 วินาที)"""
        print(f"  [ไม่นับ] {why}", flush=True)
        if self.app is not None:
            self.notice = (f"[ไม่นับ] {why}", self.app.last_t + 5.0)

    def _add_rep(self, ev: dict) -> None:
        if self.max_reps and len(self.reps) >= self.max_reps:     # ครบแล้ว (รอปิดเอง): ไม่รับครั้งที่เกินมา (เคยได้ 11/10)
            print(f"  [ครั้งที่เกิน {self.max_reps} ไม่ถูกบันทึก]", flush=True)
            return
        t0 = self.t0 or 0.0
        ts, te = ev.get("t_start_s"), ev.get("t_end_s")
        rec = {"rep_id": ev.get("rep_id"), "t_start_s": ts, "t_end_s": te,
               "video_start_s": None if ts is None else round(max(0.0, ts - t0 - PAD_S), 3),
               "video_end_s": None if te is None else round(te - t0 + PAD_S, 3),
               "instructed_label": self.pending_label, "instructed_name": INSTRUCT_LABELS.get(self.pending_label),
               "correct": ev.get("correct"), "penalty_ids": ev.get("penalty_ids", []),
               "quality": ev.get("quality"), "damage": ev.get("damage"),
               "checks": ev.get("checks", []), "annotations": ev.get("annotations", []),
               "aux": ev.get("aux"), "latency_ms": ev.get("latency_ms")}
        self.reps.append(rec)
        verdict = "ถูก" if rec["correct"] else "โปรแกรมหักโทษข้อ " + ",".join(map(str, rec["penalty_ids"]))
        print(f"  [ครั้งที่ {rec['rep_id']}] บันทึกแล้ว ({verdict})", flush=True)
        if self.max_reps and len(self.reps) >= self.max_reps and self.stop_at is None and self.app is not None:
            self.stop_at = self.app.last_t + STOP_AFTER_REPS_S
            print(f"  [ครบ {self.max_reps} ครั้งแล้ว — กด q หรือรอปิดเองใน {STOP_AFTER_REPS_S:g} วินาที]", flush=True)
        self.save()                                         # บันทึกทุกครั้ง: ปิดโปรแกรมกลางทางก็ไม่เสียข้อมูล

    # ----- บันทึกไฟล์ -----
    def build(self, final: bool) -> dict:
        v = self.video
        pm = list(self.app.proc_ms) if self.app is not None else []
        return {
            "format": "trainer_session/1", "player": self.player, "created": self.created, "finished": final,
            "commit": self.commit, "source": self.source, "live_camera": self.live, "argv": self.argv,
            "session_kind": "live" if self.live else "practice",
            "show_result": self.show_result,
            "presses": self.presses,
            "video": {"file": VIDEO_NAME if (v is not None and v.n_written and v.partial_path is None) else None,
                      "partial_file": None if v is None or v.partial_path is None else v.partial_path.name,
                      "fps": None if v is None else v.vf,
                      "size": None if v is None or v.size is None else list(v.size),
                      "duration_s": None if v is None else round(v.duration_s, 3),
                      "codec": None if v is None else v.codec,
                      "dropped_frames": None if v is None else v.dropped,
                      "error": None if v is None else v.error},
            "t0": self.t0,
            "calibration": self.calib,
            "penalized_ids": list(self.sc.PENALIZED_IDS) if self.sc.PENALIZED_IDS is not None else None,
            "th": self.th_snapshot, "th_profile": "oblique",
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
        strip = np.zeros((136, w, 3), np.uint8)
        st = app.state
        if st == "PAUSED":
            line1, col = "หยุดชั่วคราว (ตัวตรวจพักอยู่ ครั้งที่ทำตอนนี้ไม่ถูกนับ)", (0, 165, 255)
        elif st == "PLAY":
            n = app.tracker.rep_count
            line1, col = f"ขั้น 3/3  ทำได้เลย!  ครั้งที่ {n + 1}", (0, 255, 0)
        elif st == "CALIBRATE":
            line1, col = f"ขั้น 2/3  ยืนนิ่งๆ ให้เห็นทั้งตัว ({app.calib.message})", (0, 255, 255)
        elif st == "LOST":
            line1, col = "ตรวจจับตัวไม่ได้ — ถอยให้เห็นทั้งตัว", (0, 0, 255)
        else:
            line1, col = "ขั้น 1/3  ยืนตรงในท่าเตรียมสควอช เท้าห่างช่วงสะโพก เห็นทั้งตัว", (0, 255, 255)
        if self.stop_at is not None:
            line1, col = f"ครบ {self.max_reps} ครั้งแล้ว — กด q หรือรอปิดเอง", (0, 255, 0)
        elapsed = 0.0 if self.t0 is None else max(0.0, app.last_t - self.t0)
        lab = f"ท่าที่สั่ง: {self.label} = {INSTRUCT_LABELS[self.label]}"
        T = app.tt.draw
        T(strip, line1, (12, 6), 26, col)
        T(strip, f"{lab}    (กด 0-5 เปลี่ยน)    นับด้วยมือ {len(self.presses)} ครั้ง (กด Enter ทุกครั้งที่ผู้เล่นทำ 1 ครั้ง)", (12, 40), 22, (255, 255, 255))
        T(strip, f"● REC {int(elapsed // 60):02d}:{int(elapsed % 60):02d}   กด q = จบเซสชัน   c = Calibrate ใหม่", (12, 72), 20, (80, 80, 255))
        prob = self.video_problem()
        if prob:
            T(strip, "⚠ " + prob, (12, 102), 22, (0, 0, 255))
        elif self.notice and app.last_t <= self.notice[1]:
            T(strip, self.notice[0], (12, 102), 22, (0, 165, 255))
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
            if rec.show_result:
                return rec.compose(super().draw(frame, raw, ctrl, t), self)
            # ซ่อนผลโปรแกรม (PERFECT/GOOD/BAD, คำแนะนำ, เส้นแดงเตือนสด) จากผู้เล่น: ปิดชั่วคราวตอนวาดเท่านั้น ไม่กระทบการตัดสิน
            saved = (self.last_rep, self.live)
            self.last_rep, self.live = None, {}
            try:
                disp = super().draw(frame, raw, ctrl, t)
            finally:
                self.last_rep, self.live = saved
            return rec.compose(disp, self)

        def on_key(self, key):
            return rec.handle_key(key)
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


CAMERA_SCAN_MAX = 4        # ลองเบอร์กล้อง 0..3


def _choose_camera() -> str:
    """ลองเปิดกล้องเบอร์ 0..3 แล้วให้เลือก (ค่าเริ่มต้น = กล้องภายนอกตัวแรกที่เจอ คือเบอร์ที่ไม่ใช่ 0 ถ้ามี)"""
    print("กำลังหากล้องที่ต่ออยู่ ...", flush=True)
    found = []
    for i in range(CAMERA_SCAN_MAX):
        if _probe_camera(i):
            found.append(i)
            print(f"  พบกล้องเบอร์ {i}" + ("  (มักเป็นกล้องในโน้ตบุ๊ก)" if i == 0 else ""), flush=True)
    if not found:
        print("  ไม่พบกล้อง — จะลองเบอร์ 0", flush=True)
        return "0"
    default = next((i for i in found if i != 0), found[0])
    try:
        ans = input(f"เลือกเบอร์กล้อง (กด Enter = {default}): ").strip()
    except (EOFError, KeyboardInterrupt):
        return str(default)
    return ans if ans.isdigit() else str(default)


def cmd_record(a) -> int:
    import squat_detector as sd
    if (not a.name or not a.name.strip()) and sys.stdin is not None and sys.stdin.isatty():
        try:                                                   # launcher ไม่ถามชื่อเอง (cmd เพี้ยนภาษาไทย) — ถามที่นี่ พิมพ์ไทยหรืออังกฤษได้
            a.name = input("พิมพ์ชื่อผู้เล่น (ภาษาไทยหรืออังกฤษได้) แล้วกด Enter: ")
        except EOFError:
            a.name = ""                                        # อ่านชื่อไม่ได้ -> ไปที่ข้อความ "ต้องใส่ชื่อ" ด้านล่าง
        except KeyboardInterrupt:
            print("\nยกเลิกแล้ว", file=sys.stderr)
            return 130
    if not a.name or not a.name.strip():
        print("ผิดพลาด: ต้องใส่ชื่อผู้เล่นด้วย เช่น  --name สมชาย", file=sys.stderr)
        return 2
    if getattr(a, "source", None) is None:                     # ไม่ได้ระบุ --source: ให้เลือกกล้อง (กล้องโน้ตบุ๊กมักเป็นเบอร์ 0, กล้องภายนอกมักเป็น 1+)
        a.source = _choose_camera() if (sys.stdin is not None and sys.stdin.isatty()) else "0"
    live = a.source.isdigit()
    if live and a.headless:
        print("ผิดพลาด: --headless ใช้กับกล้องสดไม่ได้ (ไม่มีหน้าต่างให้ผู้ดูแลกด q/Enter และผู้เล่นดูภาพไม่ได้) — "
              "ใช้ --headless เฉพาะกับ --source <ไฟล์คลิป>", file=sys.stderr)
        return 2
    if live:
        if not getattr(a, "yes", False):
            print(f"จะเปิดกล้อง {a.source} — กด Enter เพื่อเริ่ม (Ctrl+C ยกเลิก)", flush=True)
            try:
                input()
            except EOFError:
                print("ผิดพลาด: อ่านการกด Enter ไม่ได้ (ไม่ได้รันในหน้าต่างคอนโซลปกติ) — ไม่เปิดกล้อง; ใส่ --yes ถ้าตั้งใจให้เริ่มเลย", file=sys.stderr)
                return 2
            except KeyboardInterrupt:
                print("\nยกเลิกแล้ว (ยังไม่ได้เปิดกล้อง)")
                return 130
        print(f"กำลังตรวจกล้องหมายเลข {a.source} ...", flush=True)
        if not _probe_camera(int(a.source)):
            print(f"ผิดพลาด: เปิดกล้องหมายเลข {a.source} ไม่ได้ — ลองเสียบกล้องใหม่/ปิดโปรแกรมอื่นที่ใช้กล้อง/ลอง --source 1\n"
                  f"(ซ้อมระบบโดยไม่ใช้กล้อง: --source <ไฟล์คลิป.mp4>)", file=sys.stderr)
            return 2
    elif not Path(a.source).is_file():
        print(f"ผิดพลาด: ไม่พบไฟล์คลิป {a.source}", file=sys.stderr)
        return 2
    base_dir = Path(a.out_dir) if live else Path(a.out_dir) / PRACTICE_SUBDIR   # ซ้อมกับคลิป -> _practice/ (ไม่ปนกับข้อมูลจริง)
    folder = base_dir / f"{_safe_name(a.name)}_{datetime.now():%Y%m%d_%H%M%S}"
    k_dup = 2
    while folder.exists():                                     # ชื่อ/วินาทีซ้ำ: ห้ามทับเซสชันเดิม
        folder = base_dir / f"{_safe_name(a.name)}_{datetime.now():%Y%m%d_%H%M%S}_{k_dup}"
        k_dup += 1
    if not live:
        print(f"(source เป็นคลิป = เซสชันซ้อม เก็บที่ {base_dir} — pack --all จะไม่รวม)", flush=True)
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
    rec = Recorder(folder, a.name.strip(), a.source, argv, live, show_result=bool(getattr(a, "show_result", False)),
                   max_reps=int(getattr(a, "reps", 0) or 0))
    print(f"เริ่มบันทึกเซสชันของ '{a.name}' -> {folder}", flush=True)
    if not a.headless:
        print("  ขั้น 1: ยืนท่าเตรียม  ขั้น 2: ยืนนิ่งรอ Calibrate  ขั้น 3: ทำสควอชได้เลย\n"
              "  ผู้ดูแล: กด Enter ทุกครั้งที่ผู้เล่นทำสควอช 1 ครั้ง (ใช้เทียบกับที่โปรแกรมนับได้) | 0-5 = ท่าที่สั่ง | "
              "จบเซสชัน: กด q ที่หน้าต่างภาพ (วิธีหลัก) — Ctrl+C ก็ได้ ไฟล์ไม่เสีย | Space ถูกปิดไว้", flush=True)
    orig_app = sd.App
    sd.App = _make_rec_app(orig_app, rec)
    rc = 0
    done_evt = threading.Event()
    restore = _install_stop_handlers(rec, done_evt)
    try:
        sd.main(argv)
    except KeyboardInterrupt:
        print("\nหยุดด้วย Ctrl+C — กำลังบันทึกไฟล์ให้ครบ ...", flush=True)
    except Exception as exc:                                 # noqa: BLE001
        print(f"\nเกิดข้อผิดพลาด: {type(exc).__name__}: {exc}\n(ข้อมูลที่บันทึกไว้แล้วยังอยู่ครบ)", file=sys.stderr, flush=True)
        rec.notes.append(f"จบด้วยข้อผิดพลาด: {type(exc).__name__}: {exc}"[:200])
        rc = 1
    finally:
        sd.App = orig_app
        rec.finish()
        done_evt.set()
        restore()
    r = rec.build(True)
    n = len(rec.reps)
    print(f"\nจบเซสชัน: โปรแกรมนับได้ {n} ครั้ง, ไม่นับ (ถูกปฏิเสธ) {rec.n_uncounted} ครั้ง, ตรวจจับตัวไม่ได้ {rec.n_lost} ครั้ง, ผู้ควบคุมกด Enter {len(rec.presses)} ครั้ง, "
          f"วิดีโอ {r['video']['duration_s']} วินาที  -> {folder}", flush=True)
    if len(rec.presses) > n:
        print(f"คำเตือน: ผู้ควบคุมกด Enter {len(rec.presses)} ครั้ง แต่โปรแกรมนับได้ {n} — อาจมี {len(rec.presses) - n} ครั้งที่ไม่ถูกนับ (ดูบรรทัด [ไม่นับ] ด้านบน)", file=sys.stderr)
    if rec.video is not None and rec.video.partial_path is not None:
        print(f"คำเตือน: ffmpeg ล้มเหลวกลางทาง เก็บไฟล์ที่ได้ไว้ที่ {rec.video.partial_path.name} (ไม่ปิดสมบูรณ์ แต่ยังเล่น/ส่งออกได้)", file=sys.stderr)
    calib_ok = rec.calib["calibrated"] or bool(a.auto_baseline)
    if not calib_ok:
        why = " (ค้างที่ด่านระยะเท้า: ยืนกว้าง/ชิดเกินไป)" if rec.calib["stance_blocked"] else ""
        if not calib_ok:
            print(f"คำเตือน: ไม่เคย Calibrate สำเร็จ{why} — จะไม่มีข้อมูลรายครั้ง", file=sys.stderr)
    if r["video"]["error"]:
        print(f"คำเตือนวิดีโอ: {r['video']['error']}", file=sys.stderr)
    bar = "=" * 64
    if not calib_ok or (n == 0 and (rec.max_reps or live)):
        print(f"\n{bar}\n  ได้ {n}/{rec.max_reps or '?'} ครั้ง — ไม่มีข้อมูลที่ใช้ได้ บันทึกใหม่\n{bar}")
        if calib_ok:
            print("  Calibrate ผ่านแล้ว แต่ไม่พบการย่อที่นับได้ — ให้ผู้เล่นย่อให้ลึกขึ้น และอยู่ในกรอบกล้องให้เห็นทั้งตัว (ดูบรรทัด [ไม่นับ] ด้านบนว่าถูกตัดเพราะอะไร)")
            print("  ทำอะไรต่อ: แก้ตามนั้นแล้วรัน trainer_record.cmd ใหม่ (ชื่อเดิมได้)", flush=True)
        else:
            print("  สาเหตุที่น่าจะเป็น: ยืนเท้ากว้างเกินช่วงสะโพก/ชิดเกิน (Calibrate ไม่ผ่าน), กล้องไม่เห็นตัวครบตั้งแต่หัวถึงเท้า, หรือผู้เล่นไม่นิ่งตอน Calibrate")
            print("  ทำอะไรต่อ: ให้ผู้เล่นถอยให้เห็นทั้งตัว ยืนท่าเตรียมสควอช (เท้าห่างประมาณช่วงสะโพก) นิ่ง ~1 วินาที แล้วรัน trainer_record.cmd ใหม่ (ชื่อเดิมได้)", flush=True)
        return rc or 3
    if rec.max_reps and n < rec.max_reps:
        print(f"\n{bar}\n  ได้ {n}/{rec.max_reps} ครั้ง — ไม่ครบ บันทึกใหม่ (ถ้าใช้ชื่อเดิม export จะเลือกเซสชันที่ได้ครั้งมากสุดเพียงอันเดียว ไม่รวมหลายเซสชัน)\n{bar}", flush=True)
        return rc or 3
    if rec.max_reps:
        print(f"\n{bar}\n  ครบ {n}/{rec.max_reps} ครั้ง - ไปขั้นต่อไป: ผู้เล่นคนถัดไป หรือดับเบิลคลิก trainer_export.cmd\n{bar}", flush=True)
    return rc


def _install_stop_handlers(rec, done_evt):
    """Ctrl+C = KeyboardInterrupt (ปกติของ Python); Windows: CTRL_BREAK (SIGBREAK) ทำแบบเดียวกัน ไม่ฆ่าโปรเซสทันที;
    ปิดหน้าต่างคอนโซล/logoff/shutdown (CTRL_CLOSE_EVENT) -> บอกตัวตรวจให้จบ รอบันทึกเสร็จ (<= 4.5 วิ) ก่อนโปรเซสถูกปิด
    คืนฟังก์ชันถอด handler"""
    import signal
    undo = []
    try:
        if hasattr(signal, "SIGBREAK"):
            old = signal.signal(signal.SIGBREAK, signal.default_int_handler)
            undo.append(lambda: signal.signal(signal.SIGBREAK, old))
    except (ValueError, OSError):                              # ไม่ใช่เธรดหลัก
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

            def on_ctrl(ev):
                if ev in (2, 5, 6):                            # CLOSE / LOGOFF / SHUTDOWN
                    rec.close_requested = True
                    done_evt.wait(4.5)
                    return True
                return False                                   # Ctrl+C / Ctrl+Break: ให้ Python จัดการ
            cb = HANDLER(on_ctrl)
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            if k32.SetConsoleCtrlHandler(cb, True):
                undo.append(lambda: (k32.SetConsoleCtrlHandler(cb, False), None)[1])
                undo.append(lambda keep=cb: None)               # เก็บ cb ไว้ไม่ให้ถูกเก็บขยะ
        except Exception:                                       # noqa: BLE001
            pass

    def restore():
        for f in reversed(undo):
            try:
                f()
            except Exception:                                   # noqa: BLE001
                pass
    return restore


# ---------------------------------------------------------------------------
# อ่านเซสชัน
# ---------------------------------------------------------------------------
def _is_practice(folder: Path) -> bool:
    try:
        return json.loads((folder / RESULTS_NAME).read_text(encoding="utf-8")).get("session_kind") == "practice"
    except (OSError, ValueError):
        return False


def find_sessions(paths: list[str], use_all: bool, study_dir: str, include_practice: bool = False) -> list[Path]:
    """--all = เซสชันจริงใน trainer_study/ เท่านั้น (ไม่รวม _practice/ และเซสชันที่ source เป็นคลิป) เว้นแต่ --include-practice"""
    out: list[Path] = []
    if use_all:
        base = Path(study_dir)
        if base.is_dir():
            out += sorted(p for p in base.iterdir() if (p / RESULTS_NAME).is_file())
            if include_practice and (base / PRACTICE_SUBDIR).is_dir():
                out += sorted(p for p in (base / PRACTICE_SUBDIR).iterdir() if (p / RESULTS_NAME).is_file())
            if not include_practice:
                out = [p for p in out if not _is_practice(p)]
    for p in paths:
        pp = Path(p)
        for cand in (pp, Path(study_dir) / p, Path(study_dir) / PRACTICE_SUBDIR / p):      # ชื่อโฟลเดอร์เปล่าๆ ก็ได้ (หาใน trainer_study\ ให้)
            if (cand / RESULTS_NAME).is_file():
                pp = cand
                break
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
        raise SystemExit("ผิดพลาด: ไม่พบเซสชัน — ระบุโฟลเดอร์เซสชัน หรือใช้ --all (ค้นใน trainer_study/ เฉพาะเซสชันจริง; "
                         "เซสชันซ้อมอยู่ใน trainer_study/_practice/ ใช้ --include-practice ถ้าต้องการ)")
    return uniq


def session_video_file(folder: Path) -> Path | None:
    """video.mp4 > video_partial.mp4 > video.mp4.part (กรณีโปรแกรมถูกฆ่ากลางทาง — fragmented ยังเล่นได้)"""
    for n in (VIDEO_NAME, PARTIAL_NAME, VIDEO_NAME + ".part"):
        if (folder / n).is_file() and (folder / n).stat().st_size > 0:
            return folder / n
    return None


def load_session(folder: Path) -> dict:
    try:
        data = json.loads((folder / RESULTS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ผิดพลาด: อ่าน {folder / RESULTS_NAME} ไม่ได้ ({exc})")
    data["_folder"] = folder
    data["_key"] = folder.name
    if data.get("th_profile") != "oblique":                # เซสชันที่บันทึกก่อนแก้: th ที่เก็บไว้เป็น TH_STRICT (ผิด) -> ใช้ชุดที่ตัดสินจริงแทน
        import squat_criteria as sc
        data["th"] = json.loads(json.dumps(sc.th_for("oblique"), default=float))
        data["_th_recomputed"] = True
    return data


# ---------------------------------------------------------------------------
# subcommand: export — วิดีโอต่อ 1 ครั้ง "พร้อมคำอธิบายของโปรแกรม" ให้เทรนเนอร์ 1 คนดูแล้วบอกว่าเห็นด้วยไหม (ไม่ตาบอด ไม่มีหน้าเว็บตอบ)
# ---------------------------------------------------------------------------
EXPORT_WARN_MB = 25.0                       # เกินนี้ส่งอีเมลไม่ได้ → แนะนำ Drive/LINE
JUDGED = (5, 9, 11)                         # ข้อที่โปรแกรมนับโทษ (ชื่อไทยใช้ในข้อความถึงเทรนเนอร์)
JUDGED_NAMES = {5: "เข่า", 9: "ความลึก", 11: "ระยะเท้า"}
EXPORT_GREEN, EXPORT_RED = (60, 150, 40), (40, 40, 200)      # BGR


TRAINER_NAMES = {5: "เข่า (หุบเข้าด้านใน)", 9: "ความลึก", 11: "ระยะเท้า"}      # ข้อ 5 ตัดสินเฉพาะเข่าหุบ ไม่ใช่เข่าเลยปลายเท้า


def rep_explanation(rep: dict, th: dict | None = None, pen_ids=JUDGED) -> dict:
    """ข้อความที่เทรนเนอร์เห็น แบ่ง 2 ส่วน (ทั้งในแถบใต้ภาพและไฟล์สรุป):
    1) trainer = ผลตามเกณฑ์เทรนเนอร์ (ข้อที่นับโทษ 5/9/11 ตัดสินถูก/ผิดของโปรแกรม): ผ่าน/ไม่ผ่าน + คำอธิบายของโปรแกรม (annotations) + ค่าที่วัด
    2) paper = ข้อสังเกตจากเกณฑ์ paper (Myer) ข้ออื่นที่โปรแกรมคำนวณ — ข้อมูลประกอบ ไม่หักคะแนน: ok=False (ความเชื่อถือ >= medium) = "พบ";
       ok=False แต่ความเชื่อถือต่ำ = "ความเชื่อถือต่ำ" (ไม่ตีว่าผิด); ok=None = "วัดไม่ได้" (ไม่ตีว่าผิด)
    level: "ok" (ผ่านทั้ง 3 ข้อและเชื่อถือได้) / "wrong" (มีข้อผิด) / "unsure" (ไม่พบข้อผิด แต่มีข้อที่วัดไม่ได้/เชื่อถือต่ำ — ไม่ใช่ 'ถูก')
    th = เกณฑ์ที่ใช้ตัดสินจริง (sc.th_for("oblique")) ตัวเลขในข้อความดึงจากนี้เสมอ
    ตั้งใจไม่ใส่: ท่าที่สั่ง (instructed), ค่า confidence ดิบ, ค่า checks ครบ 11 ข้อ, stance_ratio ตอน Calibrate"""
    import squat_criteria as sc
    th = th or {}
    pen_ids = tuple(pen_ids) if pen_ids is not None else tuple(sc.NAMES_TH)
    chk = {c.get("id"): c for c in rep.get("checks", [])}
    ann = {a.get("check_id"): a for a in rep.get("annotations") or []}
    ok_conf = lambda c: sc.CONF_RANK.get(c.get("confidence"), 0) >= sc.CONF_RANK["medium"]
    pname = lambda cid: f"ข้อ {cid} {TRAINER_NAMES.get(cid) or sc.NAMES_TH.get(cid, '')}".strip()
    trainer, wrong_names, unsure_names = [], [], []
    for cid in sorted(pen_ids):
        c, nm = chk.get(cid), pname(cid)
        if c is None:
            unsure_names.append(nm)
            trainer.append(("unmeasured", f"{nm}: ไม่มีผลการวัดของข้อนี้ — ไม่ตัดสินว่าผิด"))
            continue
        a_ = ann.get(cid)
        if c.get("ok") is True and ok_conf(c):
            trainer.append(("ok", f"{nm}: ผ่าน"))
        elif c.get("ok") is True:
            unsure_names.append(nm)
            trainer.append(("lowconf", f"{nm}: ผ่าน แต่ความเชื่อถือต่ำ — ยังสรุปไม่ได้"))
        elif c.get("ok") is False and ok_conf(c):
            wrong_names.append(nm)
            trainer.append(("wrong", f"{nm}: ไม่ผ่าน — {(a_ or {}).get('what_wrong') or '; '.join(c.get('issues') or [])}"))
            if (a_ or {}).get("detail"):
                trainer.append(("detail", a_["detail"]))
            trainer.append(("fix", "แก้: " + ((a_ or {}).get("how_to_fix") or sc.tip_for(c))))
        elif c.get("ok") is False:
            unsure_names.append(nm)
            trainer.append(("lowconf", f"{nm}: อาจผิดแต่ความเชื่อถือต่ำ — ไม่ตัดสินว่าผิด"))
        else:
            unsure_names.append(nm)
            trainer.append(("unmeasured", f"{nm}: โปรแกรมวัดไม่ได้ในครั้งนี้ — ไม่ตัดสินว่าผิด"))
        v = c.get("value")
        if cid == 5:
            # ข้อ 5 ตัดสินจากค่าที่ "ต่อเนื่องพอ" (aux) เท่านั้น — value ดิบของข้อ = ยอดก่อนกรองรบกวน (เคยขัดกับคำตัดสิน ~9% ของครั้ง)
            aux = rep.get("aux") or {}
            if "knee_ratio_drop" not in aux and "knee_in_m" not in aux:
                continue
            kr, ki = aux.get("knee_ratio_drop"), aux.get("knee_in_m")
            thr_r, thr_i = th.get("knee_ratio_drop"), th.get("knee_in_m")
            parts = []
            if isinstance(kr, (int, float)) and kr > 0:
                over = isinstance(thr_r, (int, float)) and kr > thr_r
                parts.append(f"ระยะห่างเข่าแคบลงต่อเนื่องสูงสุด {kr * 100:.1f}% ของระยะห่างข้อเท้า"
                             + (f" (เกณฑ์ไม่เกิน {thr_r * 100:.0f}%{' — เกินเกณฑ์' if over else ''})" if isinstance(thr_r, (int, float)) else ""))
            else:
                parts.append("ระยะห่างเข่าไม่แคบลงอย่างต่อเนื่อง")
            if isinstance(ki, (int, float)) and ki > 0:
                over = isinstance(thr_i, (int, float)) and ki > thr_i
                parts.append(f"เข่าเคลื่อนเข้าด้านในต่อเนื่องสูงสุด {ki * 100:.1f} ซม."
                             + (f" (เกณฑ์ไม่เกิน {thr_i * 100:.0f} ซม.{' — เกินเกณฑ์' if over else ''})" if isinstance(thr_i, (int, float)) else ""))
            if (chk.get(5) or {}).get("ok") is False:           # ตัดสินว่าผิดแต่ไม่มีตัวเลขเดี่ยวเกินเกณฑ์ (ตัวตัดสินรวมหลายตัววัดก่อนกรองความต่อเนื่อง)
                r_over = isinstance(kr, (int, float)) and isinstance(thr_r, (int, float)) and kr > thr_r
                i_over = isinstance(ki, (int, float)) and isinstance(thr_i, (int, float)) and ki > thr_i
                if not (r_over or i_over):
                    parts.append("เกินเกณฑ์เป็นช่วงสั้นๆ จากหลายตัววัดรวมกัน (ตัวเลขแต่ละตัวไม่เกินเกณฑ์เดี่ยวๆ)")
            trainer.append(("info", "วัดได้ เข่า: " + "; ".join(parts)))
            continue
        if not isinstance(v, (int, float)):
            continue
        if cid == 9:
            pos = f"สะโพกสูงกว่าเข่า {v * 100:.1f} ซม." if v >= 0 else f"สะโพกต่ำกว่าเข่า {-v * 100:.1f} ซม."
            la, lb = th.get("depth_hip_above_knee_m"), th.get("depth_too_deep_m")
            rule = (f" (ยอมรับ: สูงกว่าเข่าไม่เกิน {la * 100:.0f} ซม. / ต่ำกว่าเข่าไม่เกิน {lb * 100:.0f} ซม.)"
                    if isinstance(la, (int, float)) and isinstance(lb, (int, float)) else "")
            trainer.append(("info", f"วัดได้ ความลึก: {pos}{rule}"))
        elif cid == 11:
            lo, hi = th.get("stance_ratio_min"), th.get("stance_ratio_max")
            rule = f" (ยอมรับ {lo:.2f}-{hi:.2f})" if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) else ""
            trainer.append(("info", f"วัดได้ ระยะเท้า: ข้อเท้าห่างกัน {v:.3f} เท่าของความกว้างไหล่{rule}"))
    paper, paper_wrong, paper_unsure = [], [], []
    for cid in sorted(chk):
        if cid in pen_ids:
            continue
        c, nm = chk[cid], f"ข้อ {cid} {sc.NAMES_TH.get(cid, '')}"
        if c.get("ok") is False and ok_conf(c):
            paper_wrong.append(nm)
            paper.append(("wrong", f"{nm}: {'; '.join(c.get('issues') or []) or 'ผิดเกณฑ์'}"))
            paper.append(("fix", "แก้: " + sc.tip_for(c)))
        elif c.get("ok") is False:
            paper_unsure.append(nm)
            paper.append(("lowconf", f"{nm}: ความเชื่อถือต่ำ ({'; '.join(c.get('issues') or [])}) — ไม่ตีว่าผิด"))
        elif c.get("ok") is None:
            paper_unsure.append(nm)
            paper.append(("unmeasured", f"{nm}: วัดไม่ได้ — ไม่ตีว่าผิด"))
    if not paper_wrong:
        paper.insert(0, ("info", "ไม่พบจุดผิดตามเกณฑ์ paper"))
    correct = bool(rep.get("correct", True))
    if wrong_names or not correct:
        level, headline = "wrong", "โปรแกรมบอกว่า: ผิด — " + (", ".join(wrong_names) if wrong_names else "มีข้อที่ผิด")
    elif unsure_names:
        level, headline = "unsure", "โปรแกรมไม่พบข้อผิด แต่ " + ", ".join(unsure_names) + " วัดไม่ได้/เชื่อถือต่ำ (ยังสรุปว่าถูกไม่ได้)"
    else:
        level, headline = "ok", "โปรแกรมบอกว่า: ถูก — ผ่านทั้ง 3 ข้อ (เข่า / ความลึก / ระยะเท้า)"
    return {"correct": correct, "level": level, "headline": headline, "trainer": trainer, "paper": paper,
            "paper_wrong": paper_wrong, "paper_unsure": paper_unsure}


def _even(n: int) -> int:
    return n + (n % 2)


LEVEL_COLOR = {"ok": (60, 150, 40), "wrong": (40, 40, 200), "unsure": (0, 150, 230)}      # BGR: เขียว / แดง / เหลืองส้ม
EXPORT_SHORT_SIDE = 480            # ภาพกล้องในคลิปส่งออก: ด้านสั้น <= 480 (ลดขนาดไฟล์; ยังเห็นท่า)
EXPORT_CRF = 26
LANDSCAPE_PANEL_FRAC = 0.62        # ภาพแนวนอน: ข้อความเป็นแผงด้านขวา กว้างเท่านี้ของภาพ (แถบใต้ภาพกินสูงเกิน 50%)
PORTRAIT_MAX_STRIP_FRAC = 0.38     # ภาพแนวตั้ง: แถบใต้ภาพสูงไม่เกินเท่านี้ของความสูงภาพ


def _build_strip(width: int, player: str, rep_id: int, ex: dict, max_h: int | None = None, exact_h: int | None = None, base_cap: int | None = None):
    """กล่องข้อความ (พื้นเข้ม ฟอนต์ไทยแบบเดียวกับคลิปรีเพลย์) — วางใต้ภาพหรือเป็นแผงข้างภาพ ไม่ทับภาพคน
    ผลตามเกณฑ์เทรนเนอร์เด่น (แถบสี + รายละเอียด) ตามด้วยข้อสังเกต paper แบบย่อ (รายละเอียดเต็มอยู่ใน สรุปคำอธิบาย.txt)
    max_h: ถ้าไม่พอ ลดฟอนต์ก่อน แล้วค่อยตัดบรรทัด detail / info ออก; exact_h: ปรับความสูงให้เป๊ะ (แผงข้างภาพ)"""
    import cv2
    import clip_recorder as cr
    colors = {"wrong": (90, 90, 255), "detail": (0, 220, 255), "fix": (255, 255, 255), "info": (200, 200, 200),
              "ok": (120, 220, 120), "lowconf": (160, 190, 255), "unmeasured": (160, 190, 255)}
    pad_l = 12
    top = int(base_cap or min(30, max(17, width / 18)))
    ptxt = ("ข้อสังเกตจากเกณฑ์ paper (ข้อมูลประกอบ ไม่หักคะแนน): "
            + ("พบ " + "; ".join(ex["paper_wrong"]) if ex["paper_wrong"] else "ไม่พบจุดผิดตามเกณฑ์ paper")
            + (f" | วัดไม่ได้/ความเชื่อถือต่ำ: {len(ex['paper_unsure'])} ข้อ" if ex["paper_unsure"] else ""))
    tried = [(sz, drop) for drop in ((), ("detail",), ("detail", "info")) for sz in range(top, 13, -2)]
    lay = None
    for sz, drop in tried:
        f_cap, f_title, f_small = cr._font(sz), cr._font(sz + 3), cr._font(max(14, sz - 3))
        title = cr._wrap(f"ผู้เล่น {player} · ครั้งที่ {rep_id}", f_title, width - 2 * pad_l)
        band = cr._wrap(ex["headline"], f_title, width - 2 * pad_l - 48)
        body = [(f_cap, colors[k], ln) for k, t in ex["trainer"] if k not in drop for ln in cr._wrap(t, f_cap, width - 2 * pad_l)]
        pl = [(f_small, (255, 200, 120) if ex["paper_wrong"] else (170, 170, 170), ln) for ln in cr._wrap(ptxt, f_small, width - 2 * pad_l)]
        lh_t, lh_c, lh_s = int(f_title.size * 1.45), int(f_cap.size * 1.4), int(f_small.size * 1.4)
        band_h = lh_t * len(band) + 10
        h = _even(8 + lh_t * len(title) + band_h + 8 + lh_c * len(body) + 12 + lh_s * len(pl) + 10)
        lay = (h, title, band, body, pl, lh_t, lh_c, lh_s, band_h, f_title)
        if max_h is None or h <= max_h:
            break
    h, title, band, body, pl, lh_t, lh_c, lh_s, band_h, f_title = lay
    H = _even(exact_h) if exact_h else h
    st = np.full((H, width, 3), (30, 30, 30), np.uint8)
    y = 8 + lh_t * len(title)
    cv2.rectangle(st, (0, y), (width, y + band_h), LEVEL_COLOR[ex["level"]], -1)
    cx, cy = pad_l + 18, y + band_h // 2                  # เครื่องหมายวาดเอง (ฟอนต์ไม่มีสัญลักษณ์ ✔ ✘ แน่นอน)
    if ex["level"] == "ok":
        cv2.polylines(st, [np.array([[cx - 12, cy], [cx - 3, cy + 10], [cx + 14, cy - 11]], np.int32)], False, (255, 255, 255), 5, cv2.LINE_AA)
    elif ex["level"] == "wrong":
        cv2.line(st, (cx - 11, cy - 11), (cx + 11, cy + 11), (255, 255, 255), 5, cv2.LINE_AA)
        cv2.line(st, (cx - 11, cy + 11), (cx + 11, cy - 11), (255, 255, 255), 5, cv2.LINE_AA)
    else:
        cv2.putText(st, "?", (cx - 9, cy + 13), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (255, 255, 255), 4, cv2.LINE_AA)
    sep = y + band_h + 8 + lh_c * len(body) + 5
    cv2.line(st, (pad_l, sep), (width - pad_l, sep), (90, 90, 90), 1)
    tx = cr._Texts()
    for i, t in enumerate(title):
        tx.add(t, (pad_l, 8 + i * lh_t), f_title, (255, 255, 255))
    for i, t in enumerate(band):
        tx.add(t, (pad_l + 44, y + 5 + i * lh_t), f_title, (255, 255, 255))
    for i, (f, c, t) in enumerate(body):
        tx.add(t, (pad_l, y + band_h + 8 + i * lh_c), f, c)
    for i, (f, c, t) in enumerate(pl):
        tx.add(t, (pad_l, sep + 7 + i * lh_s), f, c)
    tx.flush(st)
    return st


def _write_mp4_stream(path: Path, frames, fps: float, size) -> int:
    """เขียน H.264 yuv420p (crf EXPORT_CRF) ทีละเฟรมจากตัวสร้างเฟรม (ไม่เก็บทั้งคลิปในหน่วยความจำ) คืนจำนวนเฟรม; ล้มเหลว = ลบไฟล์ครึ่งๆ คืน 0"""
    w, h = size
    part = str(path) + ".part"
    p, n, done = None, 0, False
    try:
        import imageio_ffmpeg
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
               "-r", f"{fps:.3f}", "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(EXPORT_CRF),
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", part]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for f in frames:
            p.stdin.write(np.ascontiguousarray(f).tobytes())
            n += 1
        p.stdin.close()
        err = p.stderr.read()
        if p.wait(timeout=120) == 0 and Path(part).is_file() and n:
            os.replace(part, path)
            done = True
            return n
        print(f"[export] ffmpeg error: {err[:200]!r}", file=sys.stderr, flush=True)
    except Exception as exc:                              # noqa: BLE001
        print(f"[export] เขียนคลิปไม่ได้: {exc}", file=sys.stderr, flush=True)
    finally:
        if p is not None and p.poll() is None:
            p.kill()
            p.wait()
        if not done:
            try:
                Path(part).unlink()
            except OSError:
                pass
    return 0


def _export_clip(src: Path, fps: float, start_s: float, end_s: float, player: str, rep_id: int, ex: dict, out_path: Path) -> tuple[int, int, int]:
    """ตัดช่วง [start_s, end_s] จากวิดีโอเซสชัน (ภาพดิบ) ต่อข้อความ (แถบใต้ภาพ / แผงข้างภาพถ้าภาพแนวนอน) เขียนแบบสตรีม
    คืน (เฟรมที่เขียน, เฟรมที่อ่านได้, เฟรมที่ควรได้) — อ่านได้ < 80% ของที่ควรได้ (วิดีโอเสียบางส่วน) = ไม่เก็บคลิป (คืน 0 เฟรมที่เขียน)"""
    import cv2
    cap = cv2.VideoCapture(str(src))
    try:
        i0 = max(0, int(round(start_s * fps)))
        expected = max(1, int(round(end_s * fps)) - i0 + 1)
        cap.set(cv2.CAP_PROP_POS_FRAMES, i0)
        ok, first = cap.read()
        if not ok:
            return 0, 0, expected
        h0, w0 = first.shape[:2]
        k = min(1.0, EXPORT_SHORT_SIDE / min(w0, h0))
        w, h = _even(int(w0 * k)), _even(int(h0 * k))
        if w > h * 1.2:                                    # แนวนอน -> แผงข้างภาพ (ข้อความอ่านออกโดยแถบไม่กินสูงเกิน)
            pw = _even(int(w * LANDSCAPE_PANEL_FRAC))
            overlay = _build_strip(pw, player, rep_id, ex, max_h=h, exact_h=h, base_cap=int(min(26, max(15, h / 18))))
            combine = lambda fr: np.hstack([fr, overlay])
            size = (w + pw, h)
        else:
            overlay = _build_strip(w, player, rep_id, ex, max_h=int(h * PORTRAIT_MAX_STRIP_FRAC))
            combine = lambda fr: np.vstack([fr, overlay])
            size = (w, h + overlay.shape[0])
        read = [0]

        def gen():
            fr = first
            while True:
                read[0] += 1
                if fr.shape[1] != w or fr.shape[0] != h:
                    fr = cv2.resize(fr, (w, h), interpolation=cv2.INTER_AREA)
                yield combine(fr)
                if read[0] >= expected:
                    return
                ok2, fr = cap.read()
                if not ok2:
                    return
        n = _write_mp4_stream(out_path, gen(), float(fps), size)
        if n and read[0] < 0.8 * expected:
            try:
                out_path.unlink()
            except OSError:
                pass
            return 0, read[0], expected
        return n, read[0], expected
    finally:
        cap.release()


def select_export_sessions(sessions: list[dict]) -> tuple[list[dict], list[tuple[dict, str]]]:
    """ค่าเริ่มต้นของ export: ต่อชื่อผู้เล่น 1 เซสชัน = อันที่ได้ครั้งมากสุด (เท่ากัน = ใหม่สุด); ข้ามเซสชันที่ไม่มีวิดีโอ/ไม่มีครั้งที่ตรวจเจอ;
    เรียงตามเวลาที่บันทึก (created) — คืน (ที่เลือก, [(ที่ข้าม, เหตุผล)])"""
    skipped, by_name = [], {}
    for s_ in sessions:
        if session_video_file(s_["_folder"]) is None:
            skipped.append((s_, "ไม่มีไฟล์วิดีโอ"))
        elif not s_["reps"]:
            skipped.append((s_, "ไม่มีครั้งที่ตรวจเจอ"))
        else:
            by_name.setdefault(str(s_.get("player", s_["_key"])).strip().lower(), []).append(s_)
    chosen = []
    for _nm, lst in by_name.items():
        best = max(lst, key=lambda x: (len(x["reps"]), x.get("created") or "", x["_key"]))
        chosen.append(best)
        for o in lst:
            if o is not best:
                skipped.append((o, f"ชื่อผู้เล่นซ้ำ — เลือกอันที่ได้ {len(best['reps'])} ครั้ง ({best['_key']}) แทน (อันนี้ได้ {len(o['reps'])} ครั้ง)"))
    chosen.sort(key=lambda x: (x.get("created") or "", x["_key"]))
    return chosen, skipped


def _folder_size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6


EXPECTED_REPS = 10                                              # จำนวนครั้งต่อผู้เล่นตามแผน (เตือนเมื่อน้อยกว่า)
EXPORT_README = """สำหรับเทรนเนอร์ — ขอบคุณที่ช่วยดูครับ/ค่ะ

ในโฟลเดอร์นี้มี:
  - โฟลเดอร์ "คนที่1_...", "คนที่2_..." = ผู้เล่นแต่ละคน ข้างในเป็นคลิป "ครั้งที่01.mp4" ... (1 คลิป = สควอช 1 ครั้ง)
  - "สรุปคำอธิบาย.txt" = รายการทุกคลิป พร้อมสิ่งที่โปรแกรมบอก และช่องให้เขียนความเห็น

วิธีดู (ประมาณ 15-20 นาที):
  1) เปิดคลิปทีละอัน (เล่นได้ทั้งคอมและมือถือ) ข้อความของโปรแกรม 2 ส่วนอยู่ใต้ภาพ (คลิปแนวตั้ง) หรือแผงด้านขวาของภาพ (คลิปแนวนอน)
       ส่วนแรก = ผลตามเกณฑ์ของท่านที่ใช้ตัดสินในเกม (เข่า / ความลึก / ระยะเท้า): ถูก/ผิด ผิดตรงไหน วัดได้เท่าไร
       ส่วนที่สอง = ข้อสังเกตจากเกณฑ์ใน paper (Myer et al.) ที่โปรแกรมวัดไว้เป็นข้อมูลประกอบ ไม่หักคะแนนในเกม
       ช่วยบอกว่าส่วนที่สองจริงไหม เผื่อเราจะนำมาใช้ตัดสินในเกมด้วย (รายละเอียดเต็มอยู่ใน สรุปคำอธิบาย.txt)
  2) ดูว่าคุณเห็นด้วยกับโปรแกรมไหม
       - เกณฑ์ของท่าน: โปรแกรมบอกว่าผิด ผิดจริงไหม (ถ้าไม่ใช่ บอกว่าที่ถูกคืออะไรและทำไม); โปรแกรมบอกว่าถูก ถูกจริงไหม (ช่วยดูครั้งที่ถูกด้วย)
       - ข้อสังเกต paper: ใช่ / ไม่ใช่ / ไม่แน่ใจ
  3) ตอบกลับเป็นข้อความ / ไฟล์ "สรุปคำอธิบาย.txt" ที่เขียนความเห็นแล้ว / ข้อความในแชต — อะไรก็ได้ที่สะดวก
     (ระบุชื่อคลิปด้วย เช่น "คนที่2 ครั้งที่05 ผิดจริง เพราะ ...")

หมายเหตุ:
  - เกณฑ์ที่ใช้ตัดสินถูก/ผิดในเกมมี 3 ข้อ: เข่า (หุบเข้าด้านใน) / ความลึก (ต้นขาขนานพื้น ไม่ตื้นและไม่ลึกเกิน) / ระยะเท้า (ประมาณช่วงสะโพก ไม่เกินหัวไหล่)
  - ตัวเลขเป็นค่าประมาณจากกล้องตัวเดียว อาจคลาดได้
  - ข้อความแนะนำ ("แก้: ...") และคำอธิบายเป็นร่างที่ยังไม่ผ่านผู้รู้ — ช่วยตรวจถ้อยคำด้วยถ้าเห็นว่าไม่ถูก
  - ข้อที่โปรแกรมวัดไม่ได้ หรือความเชื่อถือต่ำ จะเขียนแยกไว้ ไม่ตีว่าผิด

คลิปมีใบหน้าผู้เล่น (ผู้เล่นยินยอมให้ดูเพื่อการศึกษานี้เท่านั้น) — กรุณาอย่าเผยแพร่ต่อ
"""


def cmd_export(a) -> int:
    explicit = list(a.sessions or []) + list(getattr(a, "sessions_opt", None) or [])
    folders = find_sessions(explicit, False if explicit else True, a.study_dir, getattr(a, "include_practice", False))   # ระบุเซสชันเอง -> ไม่สน --all
    sessions = [load_session(f) for f in folders]
    chosen, skipped = select_export_sessions(sessions)       # ระบุเองหรือไม่ก็ตัดชื่อซ้ำ (ไม่สนตัวพิมพ์) เหมือนกัน: 1 เซสชันที่ได้ครั้งมากสุดต่อผู้เล่น
    print(f"เซสชันที่เลือก ({len(chosen)}):")
    for i, s_ in enumerate(chosen, 1):
        print(f"  คนที่{i}: {s_.get('player')}  [{s_['_key']}]  {len(s_['reps'])} ครั้ง")
    for s_, why in skipped:
        print(f"  ข้าม {s_['_key']}: {why}")
    if len(chosen) and skipped:
        print("  (ไม่ใช่ตามนี้? ใส่ --sessions <โฟลเดอร์เซสชัน...> เพื่อเลือกเอง หรือย้าย/ลบเซสชันที่ไม่ใช้ออกจาก trainer_study\\)")
    if not chosen:
        print("ผิดพลาด: ไม่มีเซสชันที่ใช้ได้ (ต้องมี video.mp4 และอย่างน้อย 1 ครั้งที่ตรวจเจอ)", file=sys.stderr)
        return 2
    out = Path(a.out) if a.out else Path(a.study_dir) / f"ส่งเทรนเนอร์_{datetime.now():%Y%m%d_%H%M%S}"
    if out.exists() and any(out.iterdir()):
        print(f"ผิดพลาด: โฟลเดอร์ปลายทาง {out} มีไฟล์อยู่แล้ว — ระบุ --out ชื่ออื่น", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    summary = ["สรุปคำอธิบาย — ผลที่โปรแกรมบอกในแต่ละครั้ง (ใช้ประกอบการดูคลิป)",
               "เติมความเห็นของคุณที่สองบรรทัดท้ายของแต่ละครั้ง (เกณฑ์เทรนเนอร์ / ข้อสังเกต paper) แล้วส่งไฟล์นี้กลับมาได้เลย", ""]
    n_clips, n_players, rows_for_report, skipped_clips = 0, 0, [], []
    for s_ in chosen:
        src = session_video_file(s_["_folder"])
        vinfo = s_.get("video") or {}
        fps = vinfo.get("fps") or 30.0
        dur = vinfo.get("duration_s") or 0
        spans = _rep_spans(s_, dur)
        by_id = {r["rep_id"]: r for r in s_["reps"]}
        no = n_players + 1                                     # เลขคนจริง (นับเฉพาะคนที่ได้คลิป ไม่ข้ามเลข)
        mark_sum, mark_rows = len(summary), len(rows_for_report)
        player = s_.get("player", s_["_key"])
        if src.name != VIDEO_NAME:
            print(f"คำเตือน: '{s_['_key']}' ใช้ไฟล์ {src.name} (วิดีโอไม่ได้ปิดสมบูรณ์ เช่น ปิดหน้าต่าง/โปรแกรมค้างกลางทาง — กู้มาใช้ได้ ตรวจดูคลิปด้วย)", file=sys.stderr)
        pdir = out / f"คนที่{no}_{_safe_name(player)}"
        pdir.mkdir(parents=True, exist_ok=True)
        summary += ["=" * 60, f"คนที่ {no}: {player}  (โฟลเดอร์ {pdir.name}, {len(spans)} ครั้ง)", "=" * 60, ""]
        made = 0
        for sp in spans:
            rep = by_id[sp["rep_id"]]
            ex = rep_explanation(rep, s_.get("th") or {}, s_.get("penalized_ids", JUDGED))
            name = f"ครั้งที่{sp['rep_id']:02d}.mp4"
            n, got, want = _export_clip(src, fps, sp["start"], sp["end"], player, sp["rep_id"], ex, pdir / name)
            if not n:
                msg = f"ข้ามคลิป {pdir.name}/{name}: วิดีโอเสียบางส่วน (อ่านได้ {got}/{want} เฟรม)" if got else f"ข้ามคลิป {pdir.name}/{name}: ตัดวิดีโอไม่ได้"
                print("คำเตือน: " + msg, file=sys.stderr)
                summary += [f"[ไม่มีคลิป] {pdir.name}/{name} — {msg}", ""]
                skipped_clips.append(msg)
                continue
            made += 1
            n_clips += 1
            rows_for_report.append({"player_no": no, "player": player, "rep_id": sp["rep_id"], "file": f"{pdir.name}/{name}",
                                    "level": ex["level"], "headline": ex["headline"], "start": sp["start"], "end": sp["end"], "frames": n})
            summary += [f"[{pdir.name}/{name}]", ex["headline"], "",
                        "  ผลตามเกณฑ์เทรนเนอร์ (ตัดสินถูก/ผิด):"]
            summary += ["     " + t for _k, t in ex["trainer"]]
            summary += ["", "  ข้อสังเกตจากเกณฑ์ paper (ข้อมูลประกอบ ไม่หักคะแนนในเกม):"]
            summary += ["     " + t for _k, t in ex["paper"]]
            summary += ["", "  เกณฑ์เทรนเนอร์: เห็นด้วย / ไม่เห็นด้วย เพราะ ____________________________________________",
                        "  ข้อสังเกต paper: ใช่ / ไม่ใช่ / ไม่แน่ใจ เพราะ ____________________________________________", ""]
        if not made:
            shutil.rmtree(pdir, ignore_errors=True)               # ไม่ทิ้งโฟลเดอร์ผู้เล่นว่างๆ ให้เทรนเนอร์
            del summary[mark_sum:], rows_for_report[mark_rows:]    # ไม่เว้นเลขคน/ไม่ทิ้งหัวข้อคนที่ไม่มีคลิป
            summary += [f"[ไม่มีคลิป] ผู้เล่น {player} ({s_['_key']}) — ตัดคลิปไม่ได้เลย (วิดีโอเสีย)", ""]
        else:
            n_players = no
            if len(spans) < EXPECTED_REPS:
                print(f"คำเตือน: {player} มีแค่ {len(spans)} ครั้ง (ปกติ {EXPECTED_REPS}) — ถ้าอยากได้ครบ ให้บันทึกใหม่ (export ใช้เซสชันที่ได้ครั้งมากสุดอันเดียว ไม่รวมหลายเซสชัน)", file=sys.stderr)
    if not n_clips:
        print("ผิดพลาด: ไม่มีคลิปที่ตัดได้ (ต้องมี video.mp4 และอย่างน้อย 1 ครั้งที่ตรวจเจอ)", file=sys.stderr)
        shutil.rmtree(out, ignore_errors=True)
        return 2
    # เขียนเป็น bytes เอง (write_text บน Windows จะแปลง \n ซ้ำเป็น \r\r\n); BOM: Notepad เปิดภาษาไทยถูก
    (out / "สรุปคำอธิบาย.txt").write_bytes(("\r\n".join(summary) + "\r\n").encode("utf-8-sig"))
    (out / "อ่านก่อน.txt").write_bytes(EXPORT_README.replace("\n", "\r\n").encode("utf-8-sig"))
    _write_json_atomic(Path(str(out) + "_รายการ.json"), {"created": datetime.now().isoformat(timespec="seconds"), "clips": rows_for_report,
                                                         "skipped_clips": skipped_clips})   # ฝั่งทีม: อยู่นอกโฟลเดอร์ที่ส่ง
    size = _folder_size_mb(out)
    print(f"สร้างแล้ว: {out}\n  ผู้เล่น {n_players} คน, คลิป {n_clips} อัน, ขนาดรวม {size:.1f} MB")
    if skipped_clips:
        print(f"  คำเตือน: ข้ามคลิป {len(skipped_clips)} อัน (วิดีโอเสียบางส่วน) — ดูใน สรุปคำอธิบาย.txt", file=sys.stderr)
    if not a.no_zip:
        zpath = Path(str(out) + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_STORED) as z:            # mp4 บีบอัดแล้ว: เก็บตรงๆ (เร็ว)
            for f in sorted(out.rglob("*")):
                if f.is_file():
                    z.write(f, Path(out.name) / f.relative_to(out))
        print(f"  zip สำหรับส่ง: {zpath} ({zpath.stat().st_size / 1e6:.1f} MB)")
    if size > EXPORT_WARN_MB:
        print(f"คำเตือน: ขนาดรวมเกิน {EXPORT_WARN_MB:g} MB — ส่งอีเมลไม่ได้ ให้อัปโหลดขึ้น Google Drive / LINE แล้วส่งลิงก์", flush=True)
    print("ส่งโฟลเดอร์/zip นี้ให้เทรนเนอร์ (ในคลิปมีใบหน้าผู้เล่น: ขอความยินยอมก่อน และอย่าเผยแพร่)")
    return 0


# ---------------------------------------------------------------------------
# subcommand: pack (ไฟล์ที่ส่งเทรนเนอร์ต้อง "ไม่มี" ผลโปรแกรม)
# ---------------------------------------------------------------------------
PACK_ALLOWED_REP_KEYS = ("rep_id", "start", "end")


def _rep_spans(s: dict, dur: float) -> list[dict]:
    """ช่วงวิดีโอของแต่ละครั้ง = ช่วงจริง ± PAD_S แต่ไม่ล้ำเข้าครั้งถัดไป (รอยต่อ = กึ่งกลางระหว่างจบครั้งก่อน/เริ่มครั้งถัดไป)"""
    t0 = s.get("t0") or 0.0
    items = []
    for r in s["reps"]:
        ts, te = r.get("t_start_s"), r.get("t_end_s")
        if ts is None or te is None:
            if r.get("video_start_s") is None or r.get("video_end_s") is None:
                continue
            rs, re_ = r["video_start_s"] + PAD_S, r["video_end_s"] - PAD_S
        else:
            rs, re_ = ts - t0, te - t0
        items.append({"rep_id": r["rep_id"], "rs": rs, "re": re_})
    items.sort(key=lambda x: x["rs"])
    out = []
    for i, it in enumerate(items):
        a = max(0.0, it["rs"] - PAD_S)
        b = it["re"] + PAD_S
        if i > 0:
            a = max(a, (items[i - 1]["re"] + it["rs"]) / 2.0 if items[i - 1]["re"] + PAD_S > it["rs"] - PAD_S else a)
        if i + 1 < len(items):
            nx = items[i + 1]
            if b > nx["rs"] - PAD_S:
                b = min(b, (it["re"] + nx["rs"]) / 2.0)
        if dur:
            b = min(b, dur)
        out.append({"rep_id": it["rep_id"], "start": round(a, 2), "end": round(max(b, a + 0.3), 2)})
    return out


def build_pack_data(sessions: list[dict], videos: list[str], pack_id: str | None = None) -> dict:
    players = []
    for s, vid in zip(sessions, videos):
        dur = (s.get("video") or {}).get("duration_s") or 0
        players.append({"key": s["_key"], "name": s.get("player", s["_key"]), "video": vid,
                        "duration": round(dur, 2), "reps": _rep_spans(s, dur)})
    return {"pack_id": pack_id or f"pack_{datetime.now():%Y%m%d_%H%M%S}", "kinds": [{"id": k, "label": v} for k, v in WRONG_KINDS],
            "players": players}


def manifest_path(out: Path, study_dir: str) -> Path:
    return Path(study_dir) / (out.name + ".manifest.json")     # ฝั่งทีม (ใน trainer_study/) อยู่นอกแพ็กเกจ — ไม่ส่งให้เทรนเนอร์


def cmd_pack(a) -> int:
    folders = find_sessions(a.sessions, a.all, a.study_dir, getattr(a, "include_practice", False))
    sessions = [load_session(f) for f in folders]
    print(f"เซสชันที่จะรวมในแพ็กเกจ ({len(sessions)}):")
    for s_ in sessions:
        kind = "ซ้อม(คลิป)" if s_.get("session_kind") == "practice" or not s_.get("live_camera", True) else "จริง"
        print(f"  - {s_['_key']}  [{kind}]  ผู้เล่น {s_.get('player')}  {len(s_['reps'])} ครั้ง")
    out = Path(a.out) if a.out else Path(a.study_dir) / f"pack_{datetime.now():%Y%m%d_%H%M%S}"
    if out.exists() and any(out.iterdir()):
        print(f"ผิดพลาด: โฟลเดอร์ปลายทาง {out} มีไฟล์อยู่แล้ว — ระบุ --out ชื่ออื่น", file=sys.stderr)
        return 2
    (out / "videos").mkdir(parents=True, exist_ok=True)
    vids, used = [], []
    for s_ in sessions:
        src = session_video_file(s_["_folder"])
        if src is None or not s_["reps"]:
            print(f"ข้าม '{s_['_key']}': {'ไม่มีวิดีโอ' if src is None else 'ไม่มีครั้งที่ตรวจเจอ'}", file=sys.stderr)
            continue
        if src.name != VIDEO_NAME:
            print(f"คำเตือน: '{s_['_key']}' ใช้ไฟล์ {src.name} (วิดีโอไม่ได้ปิดสมบูรณ์ — เล่นได้แต่ระยะเวลาอาจไม่ครบ)", file=sys.stderr)
        dst = f"videos/p{len(used) + 1}.mp4"                     # เลขต่อเนื่องไม่มีช่องว่าง
        shutil.copy2(src, out / dst)
        vids.append(dst)
        used.append(s_)
    if not used:
        print("ผิดพลาด: ไม่มีเซสชันที่ใช้ได้ (ต้องมี video.mp4 และอย่างน้อย 1 ครั้ง)", file=sys.stderr)
        return 2
    data = build_pack_data(used, vids)
    page = render_trainer_html(data)
    (out / "เปิดไฟล์นี้.html").write_text(page, encoding="utf-8")
    (out / "อ่านก่อน.txt").write_text(TRAINER_README, encoding="utf-8")
    mf = {"pack_id": data["pack_id"], "created": datetime.now().isoformat(timespec="seconds"), "study_dir": str(Path(a.study_dir).resolve()),
          "sessions": [{"key": s_["_key"], "folder": str(s_["_folder"].resolve()), "player": s_.get("player"),
                        "n_reps": len(s_["reps"])} for s_ in used]}
    Path(a.study_dir).mkdir(parents=True, exist_ok=True)
    _write_json_atomic(manifest_path(out, a.study_dir), mf)
    n = sum(len(p["reps"]) for p in data["players"])
    print(f"สร้างแพ็กเกจแล้ว: {out}  ({len(data['players'])} คน, {n} ครั้ง, pack_id={data['pack_id']})")
    print(f"บันทึกรายการเซสชันของแพ็กเกจนี้ไว้ที่ {manifest_path(out, a.study_dir)} (ฝั่งทีม ไม่อยู่ใน zip — compare จะใช้เลือกเซสชันเองจาก pack_id)")
    if not a.no_zip:
        zpath = Path(str(out) + ".zip")
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(out.rglob("*")):
                if f.is_file():
                    z.write(f, Path(out.name) / f.relative_to(out))
        print(f"zip สำหรับส่ง: {zpath}")
    print("ส่งโฟลเดอร์/zip นี้ให้เทรนเนอร์ (ต้องแตก zip ก่อนเปิด และใช้คอมพิวเตอร์ ไม่ใช่มือถือ)")
    return 0


TRAINER_README = """*** ต้องแตก zip ก่อน (คลิกขวาที่ไฟล์ zip > แตกไฟล์ทั้งหมด) แล้วเปิดในคอมพิวเตอร์ — เปิดจากในซิป/จากมือถือ วิดีโอจะเล่นไม่ได้ ***

ทำ 3 ขั้น (ใช้เวลาประมาณ 15-20 นาที)

1) ดับเบิลคลิกไฟล์  "เปิดไฟล์นี้.html"   (เปิดในเบราว์เซอร์ Chrome / Edge / Safari ได้ ไม่ต้องต่ออินเทอร์เน็ต ไม่ต้องติดตั้งอะไร)
2) ดูวิดีโอทีละครั้ง แล้วตอบ  "ถูก / ผิด / ไม่แน่ใจ"
     - ถ้าผิด ให้ติ๊กว่าผิดข้อไหน (ย่อตื้นไป / ลึกเกิน / เข่าหุบ / เท้ากว้าง / เท้าแคบ / อื่นๆ)
     - ช่อง "เหตุผล / ความเห็น" สำคัญที่สุด — เขียนสั้นๆ ได้เลยว่าดูอะไรถึงตัดสินแบบนั้น (ไม่บังคับ แต่ช่วยเราปรับเกณฑ์ได้มาก)
3) กดปุ่มใหญ่ "บันทึก / ส่งคำตอบ" จะได้ไฟล์ trainer_answers.json  ->  ส่งไฟล์นี้กลับมาให้ทีม

* โปรแกรมอาจนับครั้งที่ทำจริงไม่ครบ: ถ้าต้องการ กด "ดูวิดีโอเต็มของผู้เล่นนี้" แล้วกรอกช่อง "ผู้เล่นทำกี่ครั้งทั้งหมด /
  มีครั้งไหนที่ไม่อยู่ในรายการ (บอกเวลา)" ของผู้เล่นแต่ละคน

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
.warn1{background:#ffe9e9;border:3px solid #c62828;border-radius:12px;padding:10px 16px;margin:10px 0;font-weight:bold;font-size:19px}
#verr{display:none;background:#c62828;color:#fff;border-radius:10px;padding:18px;margin:6px 0;font-size:24px;font-weight:bold;text-align:center}
.pn{background:#eef4ff;border:2px solid #9fb0c6;border-radius:12px;padding:10px 12px;margin:10px 0}
.pn input[type=number]{font:inherit;width:90px;padding:6px;border:2px solid #9fb0c6;border-radius:8px}
@media (max-width:700px){body{font-size:17px}header{position:static}header h1{font-size:17px}
 #vwrap{top:0 !important}video{max-height:26vh}.ctrl{margin:4px 0;gap:4px}.ctrl button{padding:4px 8px}.how{font-size:16px;padding:8px 10px}}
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
  <div class="warn1">ต้องแตก zip ก่อน (คลิกขวาที่ไฟล์ zip &gt; แตกไฟล์ทั้งหมด) แล้วเปิดไฟล์นี้ในคอมพิวเตอร์ — ไม่ใช่มือถือ/ไม่ใช่เปิดจากในซิป</div>
  <div class="how"><b>ทำ 3 ขั้น:</b>
    <ol><li>เลือกผู้เล่น แล้วกด <b>▶ ดูครั้งนี้</b> (วิดีโอจะเล่นเฉพาะช่วงของครั้งนั้น วนซ้ำ/เล่นช้าได้)</li>
    <li>ตอบ <b>ถูก / ผิด / ไม่แน่ใจ</b> ถ้าผิดให้ติ๊กว่าผิดข้อไหน และ <b>เขียนเหตุผล/ความเห็น</b> (สำคัญมาก)</li>
    <li>เสร็จแล้วกดปุ่มเหลือง <b>บันทึก / ส่งคำตอบ</b> ส่งไฟล์ trainer_answers.json กลับให้ทีม</li></ol>
    <div class="note">คำตอบถูกบันทึกในเครื่องอัตโนมัติ ปิดหน้าต่างแล้วกลับมาทำต่อได้ ไม่มีผลของโปรแกรมอยู่ในไฟล์นี้ ตัดสินด้วยสายตาได้เลย</div>
  </div>
  <div class="tabs" id="tabs"></div>
  <div id="vwrap"><div id="verr">เปิดวิดีโอไม่ได้: คลิกขวาที่ zip &gt; แตกไฟล์ทั้งหมด แล้วเปิดใหม่ (ใช้คอมพิวเตอร์)</div>
  <video id="vid" controls playsinline preload="metadata"></video>
  <div class="ctrl">
    <span>ความเร็ว:</span>
    <button data-rate="0.25">0.25x</button><button data-rate="0.5">0.5x</button><button data-rate="1" class="on">1x</button>
    <label><input type="checkbox" id="loop" checked> วนซ้ำเฉพาะช่วงนี้</label>
    <button id="fullbtn">ดูวิดีโอเต็มของผู้เล่นนี้</button>
  </div></div>
  <div class="pn" id="pn"></div>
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
function pget(p) { const k = "__p|" + p.key; return ans[k] || (ans[k] = {total: "", missing: ""}); }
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
  $("verr").style.display = "none"; v.style.display = "";
  v.src = p.video; v.playbackRate = rate;
  renderCards(); renderPN(); updateProgress();
}
function playSeg(i) {
  const p = DATA.players[curPlayer], r = p.reps[i]; seg = {start: r.start, end: r.end, i: i};
  const v = $("vid"); v.currentTime = r.start; v.playbackRate = rate; v.play().catch(() => {});
  document.querySelectorAll(".card").forEach((c, k) => c.classList.toggle("active", k === i));
}
function playFull() {
  seg = null; const v = $("vid"); v.currentTime = 0; v.playbackRate = rate; v.play().catch(() => {});
  document.querySelectorAll(".card").forEach(c => c.classList.remove("active"));
}
function renderPN() {
  const p = DATA.players[curPlayer], a = pget(p), box = $("pn"); box.innerHTML = "";
  const t = document.createElement("div"); t.className = "lab";
  t.textContent = "ผู้เล่น " + p.name + ": ระบบอาจนับไม่ครบ — ดูวิดีโอเต็ม แล้วบอกจำนวนที่ผู้เล่นทำจริง"; box.appendChild(t);
  const l1 = document.createElement("label"); l1.appendChild(document.createTextNode("นับได้ทั้งหมดกี่ครั้ง (ที่ผู้เล่นทำสควอชจริง): "));
  const n = document.createElement("input"); n.type = "number"; n.min = 0; n.value = a.total; n.oninput = () => { a.total = n.value; persist(); };
  l1.appendChild(n); box.appendChild(l1);
  const l2 = document.createElement("div"); l2.className = "lab"; l2.textContent = "มีครั้งที่ไม่อยู่ในรายการด้านล่างไหม (บอกเวลาในวิดีโอ เช่น 0:42, 1:15):"; box.appendChild(l2);
  const m = document.createElement("input"); m.type = "text"; m.value = a.missing; m.placeholder = "ไม่มี / หรือพิมพ์เวลา";
  m.oninput = () => { a.missing = m.value; persist(); }; box.appendChild(m);
}
function tick() {
  const v = $("vid");
  if (seg && !v.paused && v.currentTime >= seg.end) {
    if ($("loop").checked) { v.currentTime = seg.start; } else { v.pause(); v.currentTime = Math.min(seg.end, v.duration || seg.end); }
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
    const ta = document.createElement("textarea"); ta.value = a.comment; ta.placeholder = "เขียนสิ่งที่คุณสังเกตเห็น เช่น ดูลงลึกพอดี เข่าอยู่แนวเท้า แต่จังหวะขึ้นช้าไปนิด";
    ta.oninput = () => { a.comment = ta.value; persist(); }; c.appendChild(ta);
    box.appendChild(c);
  });
}
$("save").onclick = () => {
  persist();
  const out = {pack_id: DATA.pack_id, trainer: $("tname").value, saved_at: new Date().toISOString(), answers: [],
    player_notes: DATA.players.map(p => { const a = pget(p); return {player_key: p.key, total_reps: a.total === "" ? null : Number(a.total), missing_note: a.missing}; })};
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
$("fullbtn").onclick = playFull;
$("vid").onended = () => { if (seg && $("loop").checked) { const v = $("vid"); v.currentTime = seg.start; v.play().catch(() => {}); } };
$("vid").onerror = () => { $("verr").style.display = "block"; $("vid").style.display = "none"; };
function fitTop() { $("vwrap").style.top = document.querySelector("header").offsetHeight + "px"; }
window.addEventListener("resize", fitTop); fitTop();
showTabs(); loadPlayer(); requestAnimationFrame(tick);
</script></body></html>
"""


# ---------------------------------------------------------------------------
# subcommand: compare
# ---------------------------------------------------------------------------
def program_flags(rep: dict, th: dict | None = None) -> dict:
    """ผลโปรแกรมของรอบนี้แยกเป็น 5 ชนิดที่เทียบกับเทรนเนอร์ได้ (ตามข้อที่ 'นับโทษ' จริง = penalty_ids)
    ทิศ (ตื้น/ลึก, กว้าง/แคบ) ตัดสินจากค่า `value` ของข้อ 9/11 เทียบเกณฑ์ที่เก็บไว้ใน results (th) — ไม่อ่านข้อความไทยใน issues
    (ข้อความ issues เป็นแค่ตัวสำรองเมื่อ value หาย)"""
    pen = set(rep.get("penalty_ids") or [])
    chk = {c["id"]: c for c in rep.get("checks", [])}
    th = th or {}
    flags = {k: False for k in CATEGORY_ORDER}
    if 5 in pen:
        flags["knee"] = True
    if 9 in pen:
        v = (chk.get(9) or {}).get("value")
        if isinstance(v, (int, float)):
            deep = v < 0                                   # value = สะโพกสูงกว่าเข่ากี่เมตร: > เกณฑ์ = ตื้น, < -เกณฑ์ลึกเกิน = ลึก
        else:
            deep = "ลึกเกิน" in " ".join((chk.get(9) or {}).get("issues") or [])
        flags["deep" if deep else "shallow"] = True
    if 11 in pen:
        v = (chk.get(11) or {}).get("value")
        lo, hi = th.get("stance_ratio_min", 0.5), th.get("stance_ratio_max", 1.25)
        if isinstance(v, (int, float)):
            narrow = v < (lo + hi) / 2.0
        else:
            narrow = "ชิด" in " ".join((chk.get(11) or {}).get("issues") or [])
        flags["narrow" if narrow else "wide"] = True
    return flags


def _fmt_val(v, unit=""):
    return "-" if v is None else f"{v:.3f}{unit}"


PRESS_BEFORE_S, PRESS_AFTER_S = 1.5, 3.5      # กด Enter ได้ก่อนเริ่ม/หลังจบครั้งนั้นภายในกี่วินาทีถึงนับว่าเป็นครั้งเดียวกัน (ค่าตั้งต้น)


def match_presses(session: dict) -> dict:
    """จับคู่ 'ผู้ดูแลกด Enter' กับ 'ครั้งที่โปรแกรมตรวจเจอ' ตามเวลา (กดแล้วไม่มีครั้งที่ตรวจเจอ = นับพลาด) แยกตามท่าที่สั่ง"""
    t0 = session.get("t0") or 0.0
    reps = []
    for r in session.get("reps", []):
        if r.get("t_start_s") is None or r.get("t_end_s") is None:
            continue
        reps.append({"rep_id": r["rep_id"], "s": r["t_start_s"] - t0, "e": r["t_end_s"] - t0, "label": r.get("instructed_label")})
    presses = sorted(session.get("presses") or [], key=lambda x: x["t"])
    used = set()
    unmatched_p = []
    for pr in presses:
        best, bd = None, None
        for i, r in enumerate(reps):
            if i in used or not (r["s"] - PRESS_BEFORE_S <= pr["t"] <= r["e"] + PRESS_AFTER_S):
                continue
            d = abs(pr["t"] - r["e"])
            if bd is None or d < bd:
                best, bd = i, d
        if best is None:
            unmatched_p.append(pr)
        else:
            used.add(best)
    by_label: dict = {}
    for pr in presses:
        by_label.setdefault(pr.get("label", 0), {"pressed": 0, "detected": 0, "missed": 0})["pressed"] += 1
    for pr in unmatched_p:
        by_label[pr.get("label", 0)]["missed"] += 1
    for r in session.get("reps", []):
        by_label.setdefault(r.get("instructed_label", 0), {"pressed": 0, "detected": 0, "missed": 0})["detected"] += 1
    return {"n_pressed": len(presses), "n_detected": len(session.get("reps", [])), "missed": len(unmatched_p),
            "missed_times": [pr["t"] for pr in unmatched_p], "detected_without_press": len(reps) - len(used) if presses else None,
            "by_label": {str(k): v for k, v in sorted(by_label.items())}}


def compare_data(answers: dict, sessions: list[dict]) -> dict:
    """จับคู่คำตอบเทรนเนอร์กับผลโปรแกรมตาม (ผู้เล่น, rep_id) — ไม่พังเมื่อตอบไม่ครบ/จำนวนไม่ตรง"""
    ans_map, dup = {}, 0
    for a in answers.get("answers", []):
        k = (a.get("player_key"), a.get("rep_id"))
        if k in ans_map:
            dup += 1
        ans_map[k] = a
    notes_map = {n.get("player_key"): n for n in (answers.get("player_notes") or []) if isinstance(n, dict)}
    rows, unanswered = [], []
    # รายข้อ: เทรนเนอร์ว่าผิดข้อนี้กี่ครั้ง / โปรแกรมจับได้กี่ครั้ง / ทั้งคู่ (ไม่นับครั้งที่ทั้งสองฝ่ายว่าไม่ผิดข้อนี้ — กันตัวเลขสวยเกินจริง)
    cat_stats = {c: {"trainer": 0, "program": 0, "both": 0, "false_alarm": 0, "miss": 0} for c in CATEGORY_ORDER}
    cat_mismatch = []
    overall = {"agree": 0, "false_alarm": 0, "miss": 0}
    unsure = unspecified = 0
    players = []
    used_keys = set()
    for s in sessions:
        th = s.get("th") or {}
        pl = {"key": s["_key"], "name": s.get("player", s["_key"]), "n_reps": len(s["reps"]), "answered": 0, "unsure": 0,
              "program_wrong": 0, "trainer_wrong": 0, "agree": 0, "compared": 0,
              "calibrated": (s.get("calibration") or {}).get("calibrated"),
              "stance_ratio": (s.get("calibration") or {}).get("stance_ratio"),
              "stance_blocked": (s.get("calibration") or {}).get("stance_blocked"), "in_answers": False,
              "counts": match_presses(s), "trainer_total": None, "trainer_missing_note": ""}
        nt = notes_map.get(s["_key"])
        if nt:
            pl["trainer_total"] = nt.get("total_reps")
            pl["trainer_missing_note"] = (nt.get("missing_note") or "").strip()
        for rep in s["reps"]:
            k = (s["_key"], rep["rep_id"])
            a = ans_map.get(k)
            used_keys.add(k)
            pf = program_flags(rep, th)
            prog_wrong = not rep.get("correct", True)
            pl["program_wrong"] += prog_wrong
            row = {"player": pl["name"], "key": s["_key"], "rep_id": rep["rep_id"], "program_wrong": prog_wrong,
                   "program_flags": [c for c in CATEGORY_ORDER if pf[c]], "instructed": rep.get("instructed_name"),
                   "verdict": None, "trainer_kinds": [], "comment": "", "status": "no_answer",
                   "v5": _val(rep, 5), "v9": _val(rep, 9), "v11": _val(rep, 11)}
            v = None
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
                    t_set = {c for c in CATEGORY_ORDER if c in kinds}
                    p_set = {c for c in CATEGORY_ORDER if pf[c]}
                    for c in CATEGORY_ORDER:
                        st = cat_stats[c]
                        st["trainer"] += c in t_set
                        st["program"] += c in p_set
                        if c in t_set and c in p_set:
                            st["both"] += 1
                        elif c in p_set:
                            st["false_alarm"] += 1
                        elif c in t_set:
                            st["miss"] += 1
                    if t_set != p_set:                                 # ไม่ตรงรายข้อ (รวมกรณี "ผิดจริงทั้งคู่แต่คนละข้อ" เช่น ลึกเกิน vs ตื้นไป)
                        typ = "different" if (t_set and p_set) else ("false_alarm" if p_set else "miss")
                        cat_mismatch.append({"player": pl["name"], "rep_id": rep["rep_id"], "type": typ,
                                             "program_flags": sorted(p_set, key=CATEGORY_ORDER.index),
                                             "trainer_kinds": sorted(t_set, key=CATEGORY_ORDER.index),
                                             "v5": row["v5"], "v9": row["v9"], "v11": row["v11"],
                                             "comment": row["comment"]})
            rows.append(row)
        players.append(pl)
    orphan = [{"player_key": k[0], "rep_id": k[1]} for k in ans_map if k not in used_keys]
    return {"rows": rows, "overall": overall, "cat_stats": cat_stats, "cat_mismatch": cat_mismatch, "unsure": unsure,
            "unspecified": unspecified,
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
MISMATCH_TH = {"false_alarm": "โปรแกรมหักข้อนี้ เทรนเนอร์ไม่ได้ว่าผิดข้อนี้", "miss": "เทรนเนอร์ว่าผิดข้อนี้ โปรแกรมไม่หัก",
               "different": "ผิดทั้งคู่แต่คนละข้อ"}
KIND_TH = dict(WRONG_KINDS)
SMALL_N_NOTE = ("หมายเหตุ: ตัวอย่างน้อย (ผู้เล่นไม่กี่คน คนละไม่กี่ครั้ง) และเทรนเนอร์ 1 คน — ตัวเลขนี้ใช้ดูว่าเกณฑ์ผิดทางตรงไหน "
                "ไม่ใช่ความแม่นยำที่แท้จริงของระบบ; ตารางรายข้อไม่นับครั้งที่ทั้งสองฝ่ายว่า 'ไม่ผิดข้อนี้' (ไม่ใช่การตรงกันจริง) "
                "ถ้าเทรนเนอร์ติ๊กข้อไม่ครบ ตัวเลข miss จะต่ำกว่าจริง")


def _names(cs):
    return ", ".join(CATEGORY_NAMES[c] for c in cs) or "ไม่หัก"


def render_console(res: dict) -> str:
    o = res["overall"]
    n = sum(o.values())
    lines = ["=" * 60, "สรุปผลเทียบเทรนเนอร์ vs โปรแกรม", "=" * 60,
             f"จำนวนครั้งที่โปรแกรมตรวจเจอทั้งหมด {res['n_reps']}  | เทียบได้ {n}  | ไม่แน่ใจ (ไม่นับ) {res['unsure']}  | ยังไม่ตอบ {res['unanswered']}",
             f"รวม (ถูก/ผิด): ตรงกัน {o['agree']}/{n} ({_pct(o['agree'], n)})  false alarm {o['false_alarm']}  miss {o['miss']}", "",
             "รายข้อที่นับโทษ — เทรนเนอร์ว่าผิดข้อนี้ N ครั้ง / โปรแกรมจับได้ M (ทั้งคู่ K):"]
    for c in CATEGORY_ORDER:
        st = res["cat_stats"][c]
        lines.append(f"  {CATEGORY_NAMES[c]:<22} เทรนเนอร์ว่าผิด {st['trainer']} ครั้ง / โปรแกรมจับได้ {st['program']}  "
                     f"(ทั้งคู่ {st['both']}, โปรแกรมหักเกิน {st['false_alarm']}, โปรแกรมพลาด {st['miss']})")
    if res["unspecified"]:
        lines.append(f"  (เทรนเนอร์ตอบ 'ผิด' แต่ไม่ระบุข้อ {res['unspecified']} ครั้ง — นับเฉพาะรวม ไม่นับรายข้อ)")
    cm = res["cat_mismatch"]
    lines += ["", f"ครั้งที่ไม่ตรงรายข้อ {len(cm)} ครั้ง (รวมผิดทั้งคู่แต่คนละข้อ) — พร้อมค่าที่วัดได้:"]
    for r in cm[:20]:
        lines.append(f"  {r['player']} ครั้งที่ {r['rep_id']}: {MISMATCH_TH[r['type']]}  [โปรแกรม: {_names(r['program_flags'])} | "
                     f"เทรนเนอร์: {', '.join(CATEGORY_NAMES[c] for c in r['trainer_kinds']) or 'ไม่ผิด'}]  "
                     f"เข่า {_fmt_val(r['v5'])} ลึก {_fmt_val(r['v9'], ' ม.')} ระยะเท้า {_fmt_val(r['v11'])}")
    lines += ["", "ต่อผู้เล่น:"]
    for p in res["players"]:
        cal = "Calibrate ผ่าน" if p["calibrated"] else ("ค้างที่ด่านระยะเท้า (ไม่ผ่าน Calibrate)" if p["stance_blocked"] else "ไม่เคยผ่าน Calibrate")
        sr = "" if p["stance_ratio"] is None else f" stance_ratio={p['stance_ratio']}"
        lines.append(f"  {p['name']}: {p['n_reps']} ครั้ง ตอบแล้ว {p['answered']} (ไม่แน่ใจ {p['unsure']}) "
                     f"ตรงกัน {p['agree']}/{p['compared']}  [{cal}{sr}]" + ("" if p["in_answers"] or not p["n_reps"] else "  ** ไม่มีคำตอบของคนนี้เลย **"))
    lines += ["", "จำนวนครั้ง: ผู้ดูแลกด Enter / โปรแกรมนับได้ / เทรนเนอร์นับจากวิดีโอเต็ม:"]
    for p in res["players"]:
        c = p["counts"]
        tt = "ไม่ได้กรอก" if p["trainer_total"] is None else f"{p['trainer_total']}"
        if c["n_pressed"]:
            lines.append(f"  {p['name']}: กด Enter {c['n_pressed']} / โปรแกรมนับ {c['n_detected']} / เทรนเนอร์นับ {tt}  "
                         f"-> โปรแกรมนับพลาด {c['missed']} ครั้ง (กดแล้วไม่มีครั้งที่ตรวจเจอ)  ตรวจเจอแต่ไม่ได้กด {c['detected_without_press']}")
            for lab, d in c["by_label"].items():
                lines.append(f"      ท่าที่สั่ง {lab} ({INSTRUCT_LABELS.get(int(lab), '?')}): กด {d['pressed']} / ตรวจเจอ {d['detected']} / นับพลาด {d['missed']}")
        else:
            lines.append(f"  {p['name']}: (ไม่ได้กด Enter ตอนบันทึก) โปรแกรมนับ {c['n_detected']} / เทรนเนอร์นับ {tt}")
        if p["trainer_missing_note"]:
            lines.append(f"      เทรนเนอร์บอกครั้งที่ไม่อยู่ในรายการ: {p['trainer_missing_note']}")
    mism = [r for r in res["rows"] if r["status"] in ("false_alarm", "miss")]
    lines += ["", f"ครั้งที่ ถูก/ผิด ไม่ตรงกัน {len(mism)} ครั้ง (รายละเอียดในไฟล์รายงาน HTML/CSV)"]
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
        cat_rows += (f"<tr><td>{e(CATEGORY_NAMES[c])}</td><td>{st['trainer']}</td><td>{st['program']}</td><td>{st['both']}</td>"
                     f"<td>{st['false_alarm']}</td><td>{st['miss']}</td></tr>")
    pl_rows = cnt_rows = ""
    for p in res["players"]:
        cal = "ผ่าน" if p["calibrated"] else ("ค้างด่านระยะเท้า" if p["stance_blocked"] else "ไม่ผ่าน")
        pl_rows += (f"<tr><td>{e(p['name'])}</td><td>{p['n_reps']}</td><td>{p['answered']}</td><td>{p['unsure']}</td>"
                    f"<td>{p['agree']}/{p['compared']}</td><td>{p['program_wrong']}</td><td>{p['trainer_wrong']}</td>"
                    f"<td>{e(cal)}</td><td>{'-' if p['stance_ratio'] is None else p['stance_ratio']}</td></tr>")
        c = p["counts"]
        cnt_rows += (f"<tr><td>{e(p['name'])}</td><td>{c['n_pressed'] or '-'}</td><td>{c['n_detected']}</td>"
                     f"<td>{'-' if p['trainer_total'] is None else p['trainer_total']}</td><td>{c['missed'] if c['n_pressed'] else '-'}</td>"
                     f"<td>{'-' if c['detected_without_press'] is None else c['detected_without_press']}</td>"
                     f"<td>{e(p['trainer_missing_note'])}</td></tr>")
    mm = ""
    for r in res["rows"]:
        if r["status"] not in ("false_alarm", "miss"):
            continue
        mm += (f"<tr><td>{e(r['player'])}</td><td>{r['rep_id']}</td><td>{e(STATUS_TH[r['status']])}</td>"
               f"<td>{e(', '.join(CATEGORY_NAMES[c] for c in r['program_flags']) or 'ผ่าน')}</td>"
               f"<td>{e(', '.join(KIND_TH.get(k, k) for k in r['trainer_kinds']) or r['verdict'] or '')}</td>"
               f"<td>เข่า(ข้อ5) {_fmt_val(r['v5'])}<br>ลึก(ข้อ9) {_fmt_val(r['v9'], ' ม.')}<br>ระยะเท้า(ข้อ11) {_fmt_val(r['v11'])}</td>"
               f"<td>{e(r['comment'])} {e(r.get('other_text', ''))}</td></tr>")
    cm = ""
    for r in res["cat_mismatch"]:
        cm += (f"<tr><td>{e(r['player'])}</td><td>{r['rep_id']}</td><td>{e(MISMATCH_TH[r['type']])}</td>"
               f"<td>{e(_names(r['program_flags']))}</td>"
               f"<td>{e(', '.join(CATEGORY_NAMES[c] for c in r['trainer_kinds']) or 'ไม่ผิด')}</td>"
               f"<td>เข่า(ข้อ5) {_fmt_val(r['v5'])}<br>ลึก(ข้อ9) {_fmt_val(r['v9'], ' ม.')}<br>ระยะเท้า(ข้อ11) {_fmt_val(r['v11'])}</td>"
               f"<td>{e(r['comment'])}</td></tr>")
    return f"""<!DOCTYPE html><html lang="th"><head><meta charset="utf-8"><title>รายงานเทียบเทรนเนอร์ vs โปรแกรม</title>
<style>body{{font-family:Tahoma,sans-serif;margin:20px;max-width:1100px}}table{{border-collapse:collapse;margin:10px 0}}
td,th{{border:1px solid #999;padding:5px 9px;vertical-align:top}}th{{background:#e8eef6}}.note{{color:#555}}</style></head><body>
<h1>รายงานเทียบเทรนเนอร์ vs โปรแกรม</h1>
<p>ผู้ตอบ: {e(str(res.get('trainer') or '-'))} | แพ็กเกจ: {e(str(res.get('pack_id') or '-'))}</p>
<p>ครั้งที่โปรแกรมตรวจเจอ {res['n_reps']} | เทียบได้ {n} | ไม่แน่ใจ (ไม่นับ) {res['unsure']} | ยังไม่ตอบ {res['unanswered']}</p>
<h2>รวม (ถูก/ผิด)</h2><p>ตรงกัน {o['agree']}/{n} ({_pct(o['agree'], n)}) | false alarm (โปรแกรมหัก เทรนเนอร์ว่าถูก) {o['false_alarm']} | miss (โปรแกรมปล่อย เทรนเนอร์ว่าผิด) {o['miss']}</p>
<h2>รายข้อที่นับโทษ</h2><table><tr><th>ข้อ</th><th>เทรนเนอร์ว่าผิดข้อนี้ (ครั้ง)</th><th>โปรแกรมจับได้ (ครั้ง)</th><th>ทั้งคู่</th><th>โปรแกรมหักเกิน</th><th>โปรแกรมพลาด</th></tr>{cat_rows}</table>
<p class="note">เทรนเนอร์ตอบ 'ผิด' แต่ไม่ระบุข้อ {res['unspecified']} ครั้ง (ไม่นับรายข้อ) | ไม่นับครั้งที่ทั้งสองฝ่ายว่าไม่ผิดข้อนี้</p>
<h2>ครั้งที่ไม่ตรงรายข้อ (รวมผิดทั้งคู่แต่คนละข้อ)</h2><table><tr><th>ผู้เล่น</th><th>ครั้งที่</th><th>ชนิด</th><th>โปรแกรมหัก</th><th>เทรนเนอร์ติ๊ก</th><th>ค่าที่วัดได้</th><th>ความเห็นเทรนเนอร์</th></tr>{cm or '<tr><td colspan=7>ไม่มี</td></tr>'}</table>
<h2>ต่อผู้เล่น</h2><table><tr><th>ผู้เล่น</th><th>จำนวนครั้ง</th><th>ตอบแล้ว</th><th>ไม่แน่ใจ</th><th>ตรงกัน</th><th>โปรแกรมหัก</th><th>เทรนเนอร์ว่าผิด</th><th>Calibrate</th><th>stance_ratio</th></tr>{pl_rows}</table>
<h2>จำนวนครั้ง (ตัวนับ)</h2><table><tr><th>ผู้เล่น</th><th>ผู้ดูแลกด Enter</th><th>โปรแกรมนับ</th><th>เทรนเนอร์นับ</th><th>โปรแกรมนับพลาด</th><th>ตรวจเจอแต่ไม่ได้กด</th><th>ครั้งนอกรายการ (เทรนเนอร์)</th></tr>{cnt_rows}</table>
<h2>ครั้งที่ ถูก/ผิด ไม่ตรงกัน (ใช้ปรับเกณฑ์)</h2><table><tr><th>ผู้เล่น</th><th>ครั้งที่</th><th>ผล</th><th>โปรแกรมหัก</th><th>เทรนเนอร์</th><th>ค่าที่วัดได้</th><th>ความเห็นเทรนเนอร์</th></tr>{mm or '<tr><td colspan=7>ไม่มี</td></tr>'}</table>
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


def find_manifest(pack_id: str | None, study_dir: str) -> dict | None:
    if not pack_id:
        return None
    base = Path(study_dir)
    for mf in sorted(base.glob("*.manifest.json")) if base.is_dir() else []:
        try:
            d = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if d.get("pack_id") == pack_id:
            return d
    return None


def sessions_from_manifest(mf: dict, study_dir: str) -> list[Path]:
    out = []
    for e_ in mf.get("sessions", []):
        cands = [Path(e_.get("folder", "")), Path(study_dir) / e_.get("key", ""), Path(study_dir) / PRACTICE_SUBDIR / e_.get("key", "")]
        for c in cands:
            if (c / RESULTS_NAME).is_file():
                out.append(c)
                break
        else:
            raise SystemExit(f"ผิดพลาด: แพ็กเกจ {mf.get('pack_id')} ใช้เซสชัน '{e_.get('key')}' แต่หาโฟลเดอร์ไม่เจอ (ย้าย/ลบไปแล้ว?)")
    return out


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
    mf = find_manifest(answers.get("pack_id"), a.study_dir)
    explicit = bool(a.sessions) or a.all
    if mf is not None and not explicit:
        folders = sessions_from_manifest(mf, a.study_dir)
        print(f"ใช้เซสชันตามแพ็กเกจ {mf['pack_id']} ({len(folders)} เซสชัน) — เลือกจาก pack_id ในไฟล์คำตอบ")
    else:
        if mf is None and answers.get("pack_id"):
            print(f"คำเตือน: ไม่พบ manifest ของแพ็กเกจ {answers.get('pack_id')} ใน {a.study_dir} — ใช้เซสชันที่ระบุเอง", file=sys.stderr)
        folders = find_sessions(a.sessions, a.all, a.study_dir, getattr(a, "include_practice", False))
        if mf is not None:
            want = {e_["key"] for e_ in mf["sessions"]}
            got = {f.name for f in folders}
            if want != got:
                print(f"คำเตือน: เซสชันที่ระบุไม่ตรงกับที่ใช้สร้างแพ็กเกจ {mf['pack_id']} (ขาด {sorted(want - got)} เกิน {sorted(got - want)})",
                      file=sys.stderr)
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
        epilog="ตัวอย่าง (หรือดับเบิลคลิก trainer_record.cmd / trainer_pack.cmd / trainer_compare.cmd):\n"
               "  .\\.venv\\Scripts\\python.exe trainer_session.py record --name สมชาย\n  .\\.venv\\Scripts\\python.exe trainer_session.py pack --all\n"
               "  .\\.venv\\Scripts\\python.exe trainer_session.py compare --answers trainer_answers.json",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", parser_class=ThaiArgumentParser, title="คำสั่ง", metavar="record|export|pack|compare")
    r = sub.add_parser("record", help="บันทึกวิดีโอ + ผลโปรแกรมทีละครั้ง", description="บันทึกเซสชันของผู้เล่น 1 คน: วิดีโอทั้งเซสชัน + ผลโปรแกรมทุกครั้ง "
                       "(กด q ที่หน้าต่างภาพ = จบ, Enter = นับ 1 ครั้งด้วยมือ, กด 0-5 = ท่าที่สั่งให้ทำ: 0=ถูก 1=ตื้น 2=ลึกเกิน 3=เข่าหุบ 4=เท้ากว้าง 5=เท้าแคบ — ไม่บังคับ)")
    r.add_argument("--name", required=False, help="ชื่อผู้เล่น (ใช้ตั้งชื่อโฟลเดอร์)")
    r.add_argument("--source", default=None, help="เลขกล้อง หรือพาธคลิป .mp4 เพื่อซ้อม/ทดสอบ (ไม่ระบุ = โปรแกรมหากล้องให้เลือก; ถ้าไม่มีหน้าต่างคอนโซล = กล้อง 0)")
    r.add_argument("--out-dir", default=STUDY_DIR, help="โฟลเดอร์เก็บเซสชัน (ค่าเริ่มต้น trainer_study/ ในโฟลเดอร์โปรเจกต์)")
    r.add_argument("--headless", action="store_true", help="ไม่เปิดหน้าต่าง (ใช้กับคลิป)")
    r.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help="หมุนภาพถ้ากล้องตะแคง")
    r.add_argument("--flip-source", action="store_true", help="กลับด้านภาพที่กล้องกลับมาให้")
    r.add_argument("--max-seconds", type=float, default=0, help="หยุดเองเมื่อครบกี่วินาที (0 = ไม่จำกัด)")
    r.add_argument("--auto-baseline", action="store_true", help="(เฉพาะคลิปซ้อม) ข้าม Calibrate สดโดยหาค่าฐานจากคลิป")
    r.add_argument("--show-result", action="store_true", help="แสดงผลโปรแกรม (PERFECT/BAD/คำแนะนำ) ให้ผู้เล่นเห็นระหว่างบันทึก (ค่าเริ่มต้น: ซ่อน)")
    r.add_argument("--reps", type=int, default=0, help="จบเซสชันเองเมื่อตรวจเจอครบกี่ครั้ง (0 = ไม่จำกัด; trainer_record.cmd ใช้ 10)")
    r.add_argument("--yes", action="store_true", help="ไม่ต้องรอกด Enter ก่อนเปิดกล้อง")
    r.add_argument("--list-labels", action="store_true", help=argparse.SUPPRESS)
    r.set_defaults(fn=cmd_record)
    x = sub.add_parser("export", help="ส่งเทรนเนอร์: คลิปต่อ 1 ครั้ง พร้อมข้อความที่โปรแกรมบอก + สรุป .txt (ทางหลัก)",
                       description="ตัดวิดีโอเซสชันเป็นคลิปต่อ 1 ครั้ง ใส่ข้อความของโปรแกรม (ถูก/ผิด/อธิบาย/ค่าที่วัด) ไว้ในแถบใต้ภาพ + สรุปคำอธิบาย.txt + อ่านก่อน.txt "
                                   "เป็นโฟลเดอร์ส่งเทรนเนอร์_วันเวลา และ zip (ไม่ระบุเซสชัน = ใช้ทุกเซสชันจริงใน trainer_study/ ไม่รวม _practice/)")
    x.add_argument("sessions", nargs="*", help="โฟลเดอร์เซสชัน (หลายอันได้) — ระบุเองก็ตัดเซสชันซ้ำชื่อให้เหลืออันเดียวเช่นกัน")
    x.add_argument("--sessions", dest="sessions_opt", nargs="+", default=None, metavar="โฟลเดอร์", help="เลือกเซสชันเอง (แทนการเลือกอัตโนมัติ: ต่อชื่อผู้เล่นเอาอันที่ได้ครั้งมากสุด)")
    x.add_argument("--all", action="store_true", help="ใช้ทุกเซสชันจริงใน trainer_study/ (ค่าเริ่มต้นเมื่อไม่ระบุเซสชัน)")
    x.add_argument("--include-practice", action="store_true", help="รวมเซสชันซ้อม (คลิป) ด้วย — ใช้ทดสอบระบบเท่านั้น")
    x.add_argument("--study-dir", default=STUDY_DIR)
    x.add_argument("--out", default=None, help="โฟลเดอร์ปลายทาง (ค่าเริ่มต้น trainer_study/ส่งเทรนเนอร์_วันเวลา)")
    x.add_argument("--no-zip", action="store_true", help="ไม่สร้างไฟล์ zip")
    x.set_defaults(fn=cmd_export)
    p = sub.add_parser("pack", help="สร้างแพ็กเกจให้เทรนเนอร์ (ไม่มีผลโปรแกรม)", description="รวมวิดีโอ + หน้าเว็บแบบประเมิน (เปิดไฟล์นี้.html) "
                       "เป็นโฟลเดอร์และ zip เดียว ไฟล์ที่ส่งไม่มีผลโปรแกรมใดๆ")
    p.add_argument("sessions", nargs="*", help="โฟลเดอร์เซสชัน (หลายอันได้)")
    p.add_argument("--all", action="store_true", help="ใช้ทุกเซสชันจริงใน trainer_study/ (ไม่รวมเซสชันซ้อมใน _practice/)")
    p.add_argument("--include-practice", action="store_true", help="รวมเซสชันซ้อม (คลิป) ด้วย — ใช้ทดสอบระบบเท่านั้น")
    p.add_argument("--study-dir", default=STUDY_DIR)
    p.add_argument("--out", default=None, help="โฟลเดอร์ปลายทาง (ค่าเริ่มต้น trainer_study/pack_วันเวลา)")
    p.add_argument("--no-zip", action="store_true", help="ไม่สร้างไฟล์ zip")
    p.set_defaults(fn=cmd_pack)
    c = sub.add_parser("compare", help="เทียบคำตอบเทรนเนอร์กับผลโปรแกรม", description="จับคู่ trainer_answers.json กับผลโปรแกรม (เลือกเซสชันตาม pack_id เอง) ออกรายงาน HTML/CSV + สรุปในคอนโซล")
    c.add_argument("sessions", nargs="*", help="โฟลเดอร์เซสชัน (หลายอันได้)")
    c.add_argument("--answers", required=True, help="ไฟล์ trainer_answers.json ที่เทรนเนอร์ส่งกลับมา")
    c.add_argument("--all", action="store_true", help="ใช้ทุกเซสชันจริงใน trainer_study/ (ปกติไม่ต้องระบุ: เลือกตาม pack_id ในไฟล์คำตอบเอง)")
    c.add_argument("--include-practice", action="store_true", help="รวมเซสชันซ้อม (คลิป) ด้วย")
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
