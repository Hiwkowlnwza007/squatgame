"""squat_detector.py — โปรแกรมหลัก: ตรวจท่าสควอชจากกล้องตัวเดียว ส่งผลให้เกม และตัดคลิปช่วงที่ผิด

ลำดับ: MENU (ยกมือชี้ค้าง/กางแขน) → PREP → CALIBRATE → PLAY → TURN_END → PLAY ...
         (พัก PAUSED ด้วยท่ายกสองมือเหนือหัว / ตรวจจับตัวไม่ได้ LOST หยุดเกมและเตือน ไม่หักเลือด)

รัน:
  กล้องสด : .venv\\Scripts\\python.exe squat_detector.py --source 0 --mode oblique --udp 127.0.0.1:5005
  ทดสอบคลิป: .venv\\Scripts\\python.exe squat_detector.py --source testclips/mendeley/subject_002_squat_good_diagonal.mp4 --auto-baseline --headless
ปุ่มลัดตอนพัฒนา: Q ออก, C Calibrate ใหม่, S เริ่มเลย, SPACE พัก/เล่นต่อ

ผลที่ส่งเกม: JSON 1 บรรทัดต่อ 1 event ทาง stdout (และ UDP ถ้าใส่ --udp) — ดูรูปแบบใน PROTOCOL.md
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from collections import deque
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import body_control as bc
import position_hint as ph
import clip_recorder as cr
import session as ss
import squat_criteria as sc
from sources import CameraSource, FileSource, SimLiveSource, to_model_rgb

MODEL_PATH = Path(__file__).with_name("pose_landmarker_lite.task")
CAM_WIDTH, CAM_HEIGHT, CAM_FPS = 1280, 720, 30   # ความละเอียดกล้อง (ลดได้ถ้าเครื่องช้า)
PREP_S = 3.0                 # เวลาให้เข้าท่าเตรียมก่อนเริ่ม Calibrate
LOST_RESUME_S = 0.35         # เห็นตัวครบต่อเนื่องกี่วินาทีถึงเล่นต่อหลัง LOST
QUIT_SRC_JOIN_S = 0.2        # ตอนเกมคุมอยู่: รอเธรดกล้องปิดไม่เกินเท่านี้
QUIT_WAIT_GAME_S = 0.8       # ตอนปิดโปรแกรมที่เกมคุมอยู่ (--cmd-port): รอคลิปที่ค้างไม่เกินเท่านี้ (Unity ฆ่าโปรเซสหลังปิดกล้อง ~3 วิ, ปิดแอป 1.5 วิ) ค่าตั้งต้น
TURN_END_S = 8.0             # แสดง Coach card กี่วินาทีก่อนเริ่มเทิร์นใหม่อัตโนมัติ (ค่าตั้งต้นของ --turn-end-s; 0 = รอเกมสั่ง)
WINDOW = "Form Quest"
REJECT_TH = {   # ข้อความบอกผู้เล่นเมื่อรอบไม่ถูกนับ (event rep_rejected)
    "started_mid_rep": "ไม่เห็นท่ายืนก่อนย่อ ยืนตรงก่อนแล้วค่อยย่อใหม่",
    "missing_data": "มองไม่เห็นตัวช่วงย่อ รอบนี้ไม่นับ ยืนให้เห็นทั้งตัว",
    "gap": "ภาพขาดช่วงระหว่างย่อ รอบนี้ไม่นับ",
    "too_short": "ย่อสั้น/เร็วเกินไปหรือภาพกระตุก รอบนี้ไม่นับ ย่อลงแล้วยืนขึ้นให้สุด",
    "too_long": "ย่อค้างนานเกินไป รอบนี้ไม่นับ ยืนขึ้นแล้วเริ่มใหม่",
    "interrupted": "รอบนี้ถูกขัดจังหวะ (พัก/มองไม่เห็นตัว/กล้องหลุด) ไม่นับ",
}
FONT_PATHS = cr.FONT_PATHS


# ---------------------------------------------------------------------------
# ส่ง event ให้เกม
# ---------------------------------------------------------------------------
class Emitter:
    def __init__(self, udp: str | None = None, quiet: bool = False):
        self.quiet, self.lock = quiet, threading.Lock()
        self.addr, self.sock = None, None
        if udp:
            host, port = udp.rsplit(":", 1)
            self.addr, self.sock = (host, int(port)), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.log: deque = deque(maxlen=1000)     # เก็บล่าสุดไว้ให้ทดสอบ (จำกัดขนาด กันหน่วยความจำโต)

    @staticmethod
    def _clean(o):
        """NaN/Infinity ไม่ใช่ JSON มาตรฐาน (parser เข้มงวดของ Unity อ่านไม่ผ่าน) → แทนด้วย null"""
        if isinstance(o, float):
            return o if np.isfinite(o) else None
        if isinstance(o, dict):
            return {k: Emitter._clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [Emitter._clean(v) for v in o]
        return o

    def emit(self, ev: dict, stdout: bool = True):
        line = json.dumps(self._clean(ev), ensure_ascii=False, allow_nan=False)
        with self.lock:
            # ส่ง UDP ก่อน แล้วค่อยพิมพ์: เดิมพิมพ์ก่อน ถ้า stdout ถูกส่งต่อ (Unity เปิด Python / > log.txt) บนเครื่องภาษาไทย
            # ตัว "°" พิมพ์ไม่ได้ → exception → UDP ไม่ถูกส่ง และ rep นั้นหายจากเกม
            if self.sock:
                try:
                    self.sock.sendto(line.encode("utf-8"), self.addr)
                except OSError:
                    pass
            if ev.get("type") != "pointer":
                self.log.append(ev)
            if stdout and not self.quiet:
                try:
                    print(line, flush=True)
                except (UnicodeEncodeError, OSError, ValueError):
                    pass                                   # พิมพ์ไม่ได้ต้องไม่ทำให้เกมเสียผล


# ---------------------------------------------------------------------------
# วาดข้อความไทย (แคชบิตแมปไว้ ไม่ต้องเรนเดอร์ใหม่ทุกเฟรม)
# ---------------------------------------------------------------------------
class ThaiText:
    def __init__(self):
        self.cache, self.fonts = {}, {}

    def _font(self, size):
        if size not in self.fonts:
            for p in FONT_PATHS:
                if Path(p).exists():
                    self.fonts[size] = ImageFont.truetype(p, size)
                    break
            else:
                self.fonts[size] = ImageFont.load_default()
        return self.fonts[size]

    def draw(self, img, text, org, size=26, color=(255, 255, 255)):
        key = (text, size, color)
        if key not in self.cache:
            f = self._font(size)
            w, h = int(f.getlength(text)) + 4, int(size * 1.5)
            m = Image.new("L", (w, h), 0)
            cr.draw_thai(ImageDraw.Draw(m), (2, 0), text, f, 255)
            self.cache[key] = (np.asarray(m, np.float32)[..., None] / 255.0, np.array(color, np.float32))   # ผู้เรียกส่งสีเป็น BGR (แบบ OpenCV) อยู่แล้ว — เดิมกลับลำดับซ้ำ ทำให้ BAD(แดง) ขึ้นเป็นน้ำเงิน
            if len(self.cache) > 400:
                self.cache.pop(next(iter(self.cache)))
        a, col = self.cache[key]
        x, y = int(org[0]), int(org[1])
        h, w = a.shape[:2]
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, img.shape[1]), min(y + h, img.shape[0])
        if x0 >= x1 or y0 >= y1:
            return
        sub = a[y0 - y:y1 - y, x0 - x:x1 - x]
        roi = img[y0:y1, x0:x1].astype(np.float32)
        img[y0:y1, x0:x1] = (roi * (1 - sub) + col * sub).astype(np.uint8)


def wrap(text, font_size, max_w, tt: ThaiText):
    f = tt._font(font_size)
    return cr._wrap(text, f, max_w)


# ---------------------------------------------------------------------------
# แอป
# ---------------------------------------------------------------------------
class App:
    def __init__(self, args):
        self.args = args
        self.mode = args.mode
        self.rotate = args.rotate                       # องศาหมุนภาพ (เปลี่ยนสดได้ด้วยคำสั่ง set_rotate)
        self.flip_source = bool(args.flip_source)
        self.need_recalib = False                       # หมุนภาพตอนพัก: baseline เดิมใช้ไม่ได้ → ตอนเล่นต่อให้ Calibrate ใหม่
        self.out = Emitter(args.udp, args.quiet)
        self.tt = ThaiText()
        self.external_menu = bool(getattr(args, "external_menu", False))   # True = เมนูอยู่ที่เกม (Unity): ไม่ทำตามปุ่ม/ท่าของเมนูในตัว แค่ส่ง pointer/gesture ให้เกม
        self.pos_hint = ph.PositionHint()               # เตือนตำแหน่งยืน (ชิดขอบ/ไกล/เท้าไม่ชัด) ไม่หยุดเกม
        self.pos_code: str | None = None
        self.pos_msg = ""
        self.control = bc.BodyControl()
        self.menu = bc.Menu([bc.Button("START", "เริ่มเล่น", 0.30, 0.38, 0.40, 0.14),
                             bc.Button("QUIT", "ออก", 0.30, 0.60, 0.40, 0.14)])
        self.pause_menu = bc.Menu([bc.Button("RESUME", "เล่นต่อ", 0.30, 0.38, 0.40, 0.14),
                                   bc.Button("QUIT", "ออก", 0.30, 0.60, 0.40, 0.14)])
        self.next_menu = bc.Menu([bc.Button("NEXT", "เทิร์นต่อไป", 0.30, 0.74, 0.40, 0.13)])
        self.ring = cr.FrameRing(store_images=(args.clip_style == "video"))
        self.recorder = None if args.no_clips else cr.ClipRecorder(self.ring, args.clips_dir, burn_text=(args.clip_text == "burn"), burn_skeleton=(args.clip_skeleton == "burn"))
        self.live_filter = sc.LiveFlagFilter()
        self.turn_end_s = args.turn_end_s
        self.calib = sc.Calibrator(self.mode)
        self.tracker = sc.RepTracker()
        self.turns = ss.TurnManager()
        self.base: sc.Baseline | None = None
        self.state = "MENU"
        self.state_t = 0.0
        self.last_rep = None
        self._rep_active, self._rep_active_set = None, False   # ชุดข้อที่ตรวจ ณ ตอนเริ่มย่อ (เปลี่ยนข้อกลางรอบไม่กระทบรอบนั้น)
        self.active_checks = None                      # None = ตรวจครบ 11 ข้อ; รายการเลขข้อ = โหมดสอน (เกมสั่งทาง set_checks/tutorial_step)
        self.live = {}
        self.lost_since = None
        self.fast_resume = False
        self.camera_lost = False
        self.camera_outages = 0
        self.last_t = 0.0
        self.turn_end_ev = None
        self.fps = 30.0
        self.proc_ms: deque = deque(maxlen=3000)         # จำกัดขนาด กันหน่วยความจำโตตอนเล่นนาน
        self.recent_ms: deque = deque(maxlen=30)
        self.rep_latency_ms: deque = deque(maxlen=500)
        self.quit = False
        self.clip_index: list[dict] = []
        self.index_lock = threading.Lock()
        self.rep_sent_at: dict = {}                      # rep_id -> time.monotonic() ตอนส่ง event rep (ใช้วัด wait_s ของคลิป)
        self.clip_waits: list = []                       # wait_s ของคลิปที่เสร็จจริง (status ok) ใช้สรุป p50/max ตอนจบ
        self.timing_lock = threading.Lock()
        self.calib_msg = ""
        self.calib_msg_t = -1e9
        if self.recorder is not None:
            # เริ่มเซสชันใหม่ = ล้างคลิปและ index.json ที่ค้างจากเซสชันก่อน
            # (ไม่งั้นเกมอาจเปิดคลิปของผู้เล่นคนก่อน และไฟล์ที่มีภาพหน้าผู้เล่นสะสมอยู่ในเครื่องไม่มีกำหนด)
            self._clear_old_clips()
            self._write_index_file()

    def _clear_old_clips(self):
        """ลบเฉพาะไฟล์ที่โปรแกรมนี้สร้าง (rep*.mp4 ในโฟลเดอร์คลิป) ไม่ลบอย่างอื่น"""
        d = Path(self.args.clips_dir)
        if not d.is_dir():
            return
        for f in list(d.glob("rep*.mp4")) + list(d.glob("rep*.mp4.part")) + list(d.glob("rep*.captions.json")) + list(d.glob("rep*.skeleton.json")) + list(d.glob("rep*.skeleton.json.part")) + list(d.glob("timing.jsonl")):
            try:
                f.unlink()
            except OSError as exc:                       # เช่น Unity เปิดไฟล์ค้างอยู่ — ข้ามได้ ไม่ให้เกมล้ม
                print(f"[clips] ลบไฟล์เก่าไม่ได้ {f.name}: {exc}", file=sys.stderr, flush=True)

    def _write_index_file(self):
        """เขียน index.json แบบ atomic (เขียนไฟล์ชั่วคราวแล้วสลับชื่อ) เกมจะไม่เจอไฟล์ที่เขียนไม่เสร็จ
        ถ้าสลับไม่ได้ (เช่น Unity เปิดไฟล์ค้าง) จะไม่ throw — ลองใหม่ตอนคลิปถัดไป"""
        d = Path(self.args.clips_dir)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "index.json.tmp"
        exc = None
        for _ in range(6):                          # ลองซ้ำ: Windows สลับชื่อไม่ได้ชั่วคราวถ้าเกม (Unity) กำลังเปิดอ่านไฟล์อยู่
            try:
                tmp.write_text(json.dumps(self.clip_index, ensure_ascii=False, indent=1), encoding="utf-8")
                os.replace(tmp, d / "index.json")
                return True
            except OSError as e:
                exc = e
                time.sleep(0.05)
        print(f"[clips] เขียน index.json ไม่สำเร็จ: {exc}", file=sys.stderr, flush=True)
        try:
            tmp.unlink()
        except OSError:
            pass
        return False

    def _log_timing(self, rep_id, status, wait_s):
        """timing.jsonl ในโฟลเดอร์คลิป: 1 บรรทัด/รอบที่มีคลิป — ไว้วัดว่าคลิปใช้เวลาสร้างเท่าไรบนเครื่องจริง (ไม่ส่งภาพ/ข้อมูลส่วนตัว)"""
        row = {"rep_id": rep_id, "rep_sent_at": round(self.rep_sent_at.get(rep_id, 0.0), 3),
               "clip_ready_sent_at": round(self.rep_sent_at.get(rep_id, 0.0) + wait_s, 3), "wait_s": wait_s, "status": status,
               "wall_time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        try:
            with self.timing_lock:
                with open(Path(self.args.clips_dir) / "timing.jsonl", "a", encoding="utf-8") as f:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            print(f"[clips] เขียน timing.jsonl ไม่ได้: {exc}", file=sys.stderr, flush=True)

    def _write_index(self, rep_id, path, dur, annotations, captions_path=None, text_burned_in=True, skeleton_path=None, skeleton_burned_in=True):
        """clips/index.json = รายการคลิปทั้งเซสชัน ให้เกมอ่านตอนจบเกม (กันพลาด UDP/เกมเปิดทีหลัง)"""
        if not path:
            return True
        with self.index_lock:
            self.clip_index = [c for c in self.clip_index if c["rep_id"] != rep_id]
            self.clip_index.append({"rep_id": rep_id, "path": path, "duration_s": dur, "annotations": annotations,
                                    "captions_path": captions_path, "text_burned_in": text_burned_in,
                                    "skeleton_path": skeleton_path, "skeleton_burned_in": skeleton_burned_in})
            self.clip_index.sort(key=lambda c: c["rep_id"])
            return self._write_index_file()

    def _interrupt(self, t, why=""):
        """ผู้เล่นย่อไปแล้ว (rep_start ส่งไปแล้ว) แต่รอบถูกตัดกลางคัน (พัก/มองไม่เห็น/กล้องหลุด)
        → ส่ง rep_rejected เพื่อให้เกมที่รอผลหลัง rep_start ไม่ค้าง (เดิมเงียบ ไม่มี event ปิดท้าย)"""
        if self.state == "PLAY" and self.tracker.phase == "DOWN":
            self.out.emit({"type": "rep_rejected", "reason": "interrupted", "t": round(t, 3),
                           "message": REJECT_TH["interrupted"], "cause": why})
        self.tracker.reset()

    def on_camera_lost(self):
        """กล้องหลุด/ไม่มีภาพ: เล่นต่อไม่ได้ → หยุดเกม (ไม่หักเลือด) รอภาพกลับมา"""
        if self.camera_lost:
            return
        self.camera_lost = True
        self.camera_outages += 1
        self.out.emit({"type": "camera_lost", "t": round(self.last_t, 3), "note": "หยุดเกม ไม่หักเลือด"})
        self._interrupt(self.last_t, "camera_lost")
        if self.out.sock:                              # บอกเกมว่าเคอร์เซอร์หายเพราะกล้องหลุด (ส่ง 1 ครั้ง ไม่เข้า stdout)
            self.out.emit({"type": "pointer", "active": False, "reason": "camera_lost", "state": self.state,
                           "t": round(self.last_t, 3)}, stdout=False)
        if self.state == "PLAY":
            self.set_state("LOST", self.last_t)

    def on_camera_back(self, t):
        self.camera_lost = False
        self.lost_since = None
        self.fast_resume = self.state == "LOST"          # (ค้างเมื่อกล้องหลุดตอน PAUSED ไม่ได้ ไม่งั้น LOST ครั้งถัดไปข้ามการรอ) หลุดเพราะกล้อง (ไม่ใช่ตรวจจับตัวไม่ได้): เห็นตัวเมื่อไรเล่นต่อทันที ไม่ต้องรอ
        self.tracker.reset()
        self.out.emit({"type": "camera_ok", "t": round(t, 3)})

    # ----- สถานะ -----
    def set_state(self, s, t):
        if s != self.state:
            self.state, self.state_t = s, t
            self.out.emit({"type": "state", "state": s, "t": round(t, 3)})

    def start_game(self, t):
        self.set_state("PREP", t)

    def begin_play(self, t):
        self.fast_resume = False                       # ไม่ให้ค้างข้ามไปรอบ LOST ครั้งถัดไป
        self.tracker.reset()
        self.live_filter.reset()
        self.last_rep = None
        self.set_state("PLAY", t)

    def resume_from_pause(self, t):
        """เล่นต่อจากพัก; ถ้าหมุนภาพระหว่างพัก (need_recalib) ต้องเตรียมตัว/Calibrate ใหม่แทนเข้า PLAY ด้วย baseline เก่า"""
        if self.need_recalib:
            self.need_recalib = False
            self.calib.reset()
            self.set_state("PREP", t)
            self.state_t = t
        else:
            self.begin_play(t)

    def _emit_calib_status(self, t):
        """บอกเกมว่า Calibrate ติดอะไรอยู่ (เปลี่ยนข้อความ หรือทุก 1 วิ) — ไม่งั้นฝั่งเกมเห็นแค่ state=CALIBRATE ไม่รู้ว่าต้องให้ผู้เล่นทำอะไร"""
        msg = self.calib.message
        # ข้อความเปลี่ยนแล้วส่ง แต่ไม่ถี่กว่า 0.5 วิ (กันข้อความในเกมกะพริบเมื่อสลับไปมาเร็ว) และส่งซ้ำทุก 1 วิ
        if (msg != self.calib_msg and t - self.calib_msg_t >= 0.5) or t - self.calib_msg_t >= 1.0:
            self.calib_msg, self.calib_msg_t = msg, t
            self.out.emit({"type": "calib_status", "message": msg, "progress": round(self.calib.progress, 2),
                           "t": round(t, 3)})

    def recalibrate(self, t):
        """Calibrate ใหม่ ถ้าอยู่ตอนจบเทิร์น (TURN_END) ต้องขึ้นเทิร์นใหม่ด้วย ไม่งั้นกลับไป PLAY ด้วยเทิร์นเดิมที่ครบแล้ว
        รอบถัดไปจะจบเทิร์นเดิมซ้ำและบวกดาเมจซ้ำ"""
        self.fast_resume = False
        self.need_recalib = False
        self._interrupt(t, "recalibrate")             # ย่อค้างอยู่ → ปิด rep_start ด้วย rep_rejected ไม่ให้เกมรอเก้อ
        if self.state == "TURN_END":
            self.turns.new_turn()
        self.calib.reset()
        self.set_state("PREP", t)
        self.state_t = t                              # สั่งซ้ำตอนอยู่ PREP ก็เริ่มนับเวลาเตรียมตัวใหม่

    # ----- คำสั่งจากเกม (Unity → Python ทาง UDP --cmd-port) -----
    def tutorial_command(self, cmd: str, args: dict, t: float) -> bool:
        """โหมดสอน: get_tutorial / tutorial_step(step) / set_checks(ids) / all_checks — คืน True ถ้าทำสำเร็จ"""
        if cmd == "get_tutorial":
            self.out.emit({"type": "tutorial_steps", "steps": sc.tutorial_steps(), "t": round(t, 3)})
            return True
        if cmd == "all_checks":
            self.active_checks, self.last_rep = None, None
            self.out.emit({"type": "checks_set", "check_ids": sorted(sc.NAMES_TH), "t": round(t, 3)})
            return True
        if cmd == "tutorial_step":
            steps = sc.tutorial_steps()
            n = sc.as_int(args.get("step")) or 0                  # ไม่รับ bool/สตริง/1.9/Infinity
            if not 1 <= n <= len(steps):
                return False
            self.active_checks, self.last_rep = steps[n - 1]["check_ids"], None
            self.out.emit({"type": "tutorial_step", **steps[n - 1], "t": round(t, 3)})
            return True
        if cmd == "set_checks":
            ids = sc.normalize_check_ids(args.get("ids"))
            if ids is None:
                return False
            self.active_checks, self.last_rep = ids, None
            self.out.emit({"type": "checks_set", "check_ids": ids, "t": round(t, 3)})
            return True
        return False

    def command(self, cmd: str, t: float, args: dict | None = None):
        """start / pause / resume / next_turn / recalibrate / quit — ทำได้เฉพาะสถานะที่สมเหตุสมผล ไม่งั้นไม่ทำอะไร
        บวกคำสั่งโหมดสอน (ARG_COMMANDS) ที่ใช้ได้ทุกสถานะ"""
        st = self.state
        n_checks = len(sc.NAMES_TH)
        if cmd == "set_rotate":                          # {"cmd":"set_rotate","deg":0|90|180|270}
            deg = sc.as_int((args or {}).get("deg"))
            if deg not in (0, 90, 180, 270):
                self.out.emit({"type": "command_ignored", "cmd": cmd, "state": st, "t": round(t, 3),
                               "reason": "deg ต้องเป็นเลขจำนวนเต็ม 0, 90, 180 หรือ 270"})
                return
            if deg != self.rotate:
                self.rotate = deg
                with self.ring._lock:                    # ภาพเก่าขนาดคนละแบบ ห้ามปนในคลิป
                    self.ring.buf.clear()
                if st == "PAUSED":                       # ห้ามออกจากพักเอง: ค้าง PAUSED ไว้ แล้วให้ Calibrate ใหม่ตอน resume
                    self.base, self.need_recalib = None, True
                    self.calib.reset()
                elif st != "MENU":                       # baseline เดิมใช้ไม่ได้เมื่อภาพหมุน → Calibrate ใหม่ (ตอน MENU ยังไม่มี baseline)
                    self.recalibrate(t)
            self.out.emit({"type": "command_ok", "cmd": cmd, "t": round(t, 3), "rotate": self.rotate})
            return
        if cmd in ARG_COMMANDS:
            if self.tutorial_command(cmd, args or {}, t):
                self.out.emit({"type": "command_ok", "cmd": cmd, "t": round(t, 3)})
            else:
                self.out.emit({"type": "command_ignored", "cmd": cmd, "state": st, "t": round(t, 3),
                               "reason": f"พารามิเตอร์ไม่ถูกต้อง (ต้องมี step 1-{n_checks} หรือ ids ที่เป็นเลข 1-{n_checks})"})
            return
        if cmd == "start" and st == "MENU":
            self.start_game(t)
        elif cmd == "pause" and st in ("PLAY", "LOST", "PREP", "CALIBRATE"):
            self._interrupt(t, "pause")
            if st in ("PREP", "CALIBRATE"):              # ยังไม่มี baseline: พักได้ แต่ resume ต้องไป PREP ใหม่ ไม่ใช่ PLAY
                self.need_recalib = True
                self.calib.reset()
            self.set_state("PAUSED", t)
        elif cmd == "resume" and st == "PAUSED":
            self.resume_from_pause(t)
        elif cmd == "next_turn" and st == "TURN_END":
            self.turns.new_turn()
            self.begin_play(t)
        elif cmd == "recalibrate" and st != "MENU":
            self.recalibrate(t)
        elif cmd == "quit":
            self.quit = True
        else:
            self.out.emit({"type": "command_ignored", "cmd": cmd, "state": st, "t": round(t, 3)})
            return
        self.out.emit({"type": "command_ok", "cmd": cmd, "t": round(t, 3)})

    # ----- ต่อเฟรม -----
    def _update_position_hint(self, raw, t):
        """เตือนตำแหน่งยืนเฉพาะตอนเตรียม/Calibrate/เล่น/มองไม่เห็นตัว; ส่ง event position_hint เมื่อเปลี่ยน (code=None = ปกติแล้ว)"""
        if self.state not in ("PREP", "CALIBRATE", "PLAY", "LOST"):
            self.pos_hint.reset()
            res = None
        elif raw is None or raw.lm is None:
            return                                           # ไม่เห็นตัว: ใช้ระบบ tracking_lost เดิม คงข้อความเดิมไว้
        else:
            res = self.pos_hint.update(raw.lm, raw.vis, t, squatting=(self.tracker.phase == "DOWN"))
        code = None if res is None else res[0]
        if code != self.pos_code:
            self.pos_code, self.pos_msg = code, "" if res is None else res[1]
            self.out.emit({"type": "position_hint", "code": code, "message": self.pos_msg, "t": round(t, 3)})

    def step(self, frame, raw: sc.RawFrame | None, t: float, t_grab: float):
        h, w = frame.shape[:2]
        aspect = w / h
        valid = raw is not None and sc.core_visible(raw.vis)
        self._update_position_hint(raw, t)
        ctrl = self.control.update(None if raw is None else raw.lm, None if raw is None else raw.vis, t, aspect)
        gesture = ctrl["gesture"]
        if (self.state in ("MENU", "PAUSED", "TURN_END") or self.external_menu) and (self.out.sock):
            ptr = {"type": "pointer", **ctrl["pointer"], "state": self.state, "t": round(t, 3)}
            if self.external_menu and not ptr["active"]:
                ptr["reason"] = "no_pose" if raw is None else "no_hand"      # ทำไมไม่มีเคอร์เซอร์: ไม่เห็นตัวคน / เห็นตัวแต่ไม่มีมือยก
            self.out.emit(ptr, stdout=False)
        if gesture:
            self.out.emit({"type": "gesture", "name": gesture, "t": round(t, 3)})

        st = self.state
        if self.external_menu and st in ("MENU", "PAUSED", "TURN_END"):
            return ctrl                                     # เกมคุมเมนูเอง (สั่งผ่าน cmd-port) — ไม่กดปุ่ม/ไม่ออก/ไม่เริ่มจากท่ามือ
        if st == "MENU":
            clicked = self.menu.update(ctrl["pointer"], t)
            if clicked == "START" or gesture == "start":
                self.start_game(t)
            elif clicked == "QUIT":
                self.quit = True
        elif st == "PREP":
            if t - self.state_t >= PREP_S:
                self.calib.reset()
                self.set_state("CALIBRATE", t)
        elif st == "CALIBRATE":
            base = self.calib.add(raw if valid else None)
            self._emit_calib_status(t)
            if base is not None:
                self.base = base
                self.out.emit({"type": "calibrated", "fwd_known": base.fwd_known, "mode": self.mode,
                               "hip_height_m": round(base.hip_h, 3),
                               "stance_ratio": None if self.calib.stance_ratio is None else round(self.calib.stance_ratio, 2),
                               "rotate": self.rotate,
                               "flip_source": self.flip_source})
                self.begin_play(t)
        elif st == "PLAY":
            self._play(raw, valid, gesture, t, t_grab)
        elif st == "LOST":
            if valid:
                if self.lost_since is None:
                    self.lost_since = t
                if self.fast_resume or t - self.lost_since >= LOST_RESUME_S:
                    self.lost_since, self.fast_resume = None, False
                    self.begin_play(t)
            else:
                self.lost_since = None
        elif st == "PAUSED":
            clicked = self.pause_menu.update(ctrl["pointer"], t)
            if clicked == "RESUME" or gesture == "start":
                self.resume_from_pause(t)
            elif clicked == "QUIT":
                self.quit = True
        elif st == "TURN_END":
            clicked = self.next_menu.update(ctrl["pointer"], t)
            auto = self.turn_end_s > 0 and t - self.state_t >= self.turn_end_s   # 0 = รอเกมสั่ง/ผู้เล่นกด ไม่ไปต่อเอง
            if clicked == "NEXT" or gesture == "start" or auto:
                self.turns.new_turn()
                self.begin_play(t)
        return ctrl

    def _play(self, raw, valid, gesture, t, t_grab):
        if gesture == "pause" and not self.external_menu:
            self._interrupt(t, "pause")
            self.set_state("PAUSED", t)
            return
        self.ring.add(t, self._frame_for_ring, None if raw is None else raw.lm, None if raw is None else raw.vis)
        fd = sc.to_player(raw, self.base) if valid else None
        raw_flags = sc.live_flags(fd, self.base, self.mode) if fd is not None else {}
        self.live = self.live_filter.update(raw_flags, t)        # ต้องเจอต่อเนื่อง ≥0.1 วิ กันกระพริบ
        phase_before = self.tracker.phase
        rep = self.tracker.update(fd, t)
        if phase_before == "READY" and self.tracker.phase == "DOWN":      # เริ่มย่อ → บอกเกมทันที
            self.out.emit({"type": "rep_start", "t": round(t, 3)})
            self._rep_active = None if self.active_checks is None else list(self.active_checks)
            self._rep_active_set = True
        rejected_now = bool(self.tracker.last_reject)
        if self.tracker.last_reject:                                       # รอบที่ไม่นับ → บอกเหตุผล (เดิมเงียบ)
            self.out.emit({"type": "rep_rejected", "reason": self.tracker.last_reject, "t": round(t, 3),
                           "message": REJECT_TH.get(self.tracker.last_reject, "")})
            self.tracker.last_reject = None
        if self.tracker.tracking_lost:
            if phase_before == "DOWN" and not rejected_now:                 # หายไปกลางรอบ → ปิดรอบที่เปิดไว้ด้วย rep_start
                self.out.emit({"type": "rep_rejected", "reason": "interrupted", "t": round(t, 3),
                               "message": REJECT_TH["interrupted"], "cause": "tracking_lost"})
            self.lost_since = None
            self.out.emit({"type": "tracking_lost", "t": round(t, 3), "note": "หยุดเกม ไม่หักเลือด"})
            self.set_state("LOST", t)
            return
        if rep is None:
            return
        results = sc.evaluate_rep(rep, self.base, self.mode)
        active = self._rep_active if self._rep_active_set else self.active_checks
        self._rep_active_set = False
        if active is not None:                          # โหมดสอน: นับเฉพาะข้อที่เกมเลือก (ข้อที่เหลือไม่โทษ ไม่เข้าคลิป)
            results = [r for r in results if r["id"] in active]
        payload = sc.rep_payload(self.tracker.rep_count, rep, results, base=self.base)
        payload["type"] = "rep"
        payload["active_checks"] = list(active) if active is not None else None
        if active is not None:
            # "ผ่านขั้นสอน" ต้องวัดได้จริง: ข้อที่วัดไม่ได้/ความเชื่อถือต่ำ (ไม่ถูกนับโทษ) ไม่ใช่ "ผ่าน" → แยกเป็น unmeasured
            # (ข้อ 2 อกเป็น proxy ความเชื่อถือต่ำเสมอ ไม่นับ)
            status, unm = sc.step_status(results, payload["penalty_ids"], bool(self.base.fwd_known))
            payload["unmeasured_ids"] = unm
            payload["step_status"] = status
        path = None
        if self.recorder is not None:
            rid = payload["rep_id"]

            ann = payload["annotations"]

            def done(p, dur, rid=rid, ann=ann):
                # เขียน index.json "ก่อน" ส่ง event เสมอ: เกมที่เห็น clip_ready (หรือ pending_clips=0) แล้วอ่าน index ทันที ต้องเจอคลิปนี้
                # (เดิมส่ง event ก่อน → ทดลอง 11/11 ครั้ง index ยังไม่มีคลิปที่เพิ่งประกาศ)
                err = self.recorder.errors.pop(rid, None)
                cap = self.recorder.captions.pop(rid, None) if p else None      # จากผลจริงของ recorder (เขียนไม่ได้ = None)
                burned = bool(self.recorder.burn_text)
                skel = self.recorder.skeletons.pop(rid, None) if p else None   # เหมือน captions: เขียนไม่ได้ = None
                skel_burned = bool(self.recorder.burn_skeleton)
                index_ok = self._write_index(rid, p, dur, ann, cap, burned, skel, skel_burned)
                wait_s = round(time.monotonic() - self.rep_sent_at.get(rid, time.monotonic()), 2)
                if p:
                    self.clip_waits.append(wait_s)
                self._log_timing(rid, "ok" if p else "failed", wait_s)
                # pending_clips = คลิปที่ยังสร้างไม่เสร็จ (ไม่นับอันนี้) → เป็น 0 แปลว่าครบแล้ว
                self.out.emit({"type": "clip_ready", "rep_id": rid, "path": p, "duration_s": dur,
                               "status": "ok" if p else "failed",
                               "error": None if p else (err or "สร้างคลิปไม่สำเร็จ"),
                               "captions_path": cap,
                               "text_burned_in": burned,
                               "skeleton_path": skel,
                               "skeleton_burned_in": skel_burned,
                               "pending_clips": max(self.recorder.pending() - 1, 0),
                               "wait_s": wait_s,         # วินาทีตั้งแต่ส่ง rep จนส่ง clip_ready (เวลาสร้างคลิปรวมคิว) — เพิ่มเข้ามา ไม่กระทบฟิลด์เดิม
                               "index_ok": bool(index_ok)})     # false = เขียน index.json ไม่ได้ (ไฟล์ถูกเปิดค้าง) ให้ใช้ path ใน event นี้แทน
            self.rep_sent_at[rid] = time.monotonic()
            path = self.recorder.save_async(rid, payload["annotations"], self.fps, on_done=done,
                                            rep_span=(payload["t_start_s"], payload["t_end_s"]))   # คลิปคลุมทั้งรอบ (ก่อนย่อ → ยืนสุด)
        payload["clip"] = path
        payload["clip_status"] = "pending" if path else "none"
        lat = (time.perf_counter() - t_grab) * 1000
        payload["latency_ms"] = round(lat, 1)
        self.rep_latency_ms.append(lat)
        self.last_rep = payload
        self.out.emit(payload)
        ev = None if self.args.no_turns else self.turns.on_rep(payload)    # --no-turns: เกมนับเทิร์นเอง
        if ev:
            self.turn_end_ev = ev
            self.out.emit(ev)
            self.set_state("TURN_END", t)

    # ----- วาด -----
    def draw(self, frame, raw, ctrl, t):
        disp = cv2.flip(frame, 1)                       # แสดงเหมือนกระจก
        h, w = disp.shape[:2]
        lm = None
        if raw is not None and raw.lm is not None:
            lm = raw.lm.copy()
            lm[:, 0] = 1.0 - lm[:, 0]
        red = {i for ids in self.live.values() for i in ids}
        cr.draw_skeleton(disp, lm, None if raw is None else raw.vis, red)
        T, st = self.tt.draw, self.state
        panel = disp.copy()
        cv2.rectangle(panel, (0, 0), (w, 92), (0, 0, 0), -1)
        cv2.addWeighted(panel, 0.55, disp, 0.45, 0, disp)
        if st == "MENU":
            T(disp, "Form Quest", (16, 8), 34)
            T(disp, "ยกมือชี้ปุ่มค้าง 1 วินาที หรือกางแขน (T) ค้างเพื่อเริ่ม", (16, 52), 24, (0, 255, 255))
            self._draw_menu(disp, self.menu)
        elif st == "PREP":
            left = max(0, PREP_S - (t - self.state_t))
            T(disp, f"ยืนท่าเตรียมสควอช เท้าห่างประมาณช่วงสะโพก (ไม่เกินหัวไหล่) และเห็นทั้งตัว ({left:.0f})", (16, 20), 28, (0, 255, 255))
        elif st == "CALIBRATE":
            T(disp, f"กำลัง Calibrate: {self.calib.message}", (16, 20), 28, (0, 255, 255))
            cv2.rectangle(disp, (16, 64), (16 + int(300 * self.calib.progress), 78), (0, 255, 0), -1)
            cv2.rectangle(disp, (16, 64), (316, 78), (255, 255, 255), 1)
        elif st == "PLAY":
            tm = self.turns
            if self.args.no_turns:                         # เกมนับเทิร์นเอง — ไม่โชว์นับเทิร์นของ Python
                T(disp, f"ทำแล้ว {self.tracker.rep_count} ครั้ง", (16, 8), 28)
            else:
                T(disp, f"เทิร์น {tm.turn}   นับได้ {tm.counted}/{tm.reps}   ลอง {tm.attempts}/{tm.max_attempts}", (16, 8), 28)
            if self.last_rep:
                lr = self.last_rep
                col = {"PERFECT": (0, 255, 0), "GOOD": (0, 255, 255), "BAD": (0, 0, 255)}[lr["quality"]]
                T(disp, f"ครั้งที่ {lr['rep_id']}: {lr['quality']}", (16, 50), 26, col)
                # บอกว่าผิดข้อไหน/ต้องแก้ยังไง เป็นคำธรรมดา (ล่างซ้าย กันชนกับป้ายเตือนสดด้านบน) แสดงค้างจนจบรอบถัดไป
                key = (lr.get("rep_id"), w)
                if getattr(self, "_hud_key", None) != key:        # ตัดบรรทัดครั้งเดียวต่อรอบ/ขนาดจอ (ทุกเฟรมช้า ~12 ms)
                    font, rows = self.tt._font(22), []
                    for a in (lr.get("annotations") or []):
                        for ln in cr._wrap(f"{a.get('name', '')}: {a.get('what_wrong', '')}", font, w - 40):
                            rows.append((ln, (80, 80, 255)))
                        if a.get("detail"):
                            for ln in cr._wrap("   " + a["detail"], font, w - 40):
                                rows.append((ln, (255, 255, 255)))
                    self._hud_key, self._hud_rows = key, rows[:6]
                rows = self._hud_rows
                if rows:
                    y0 = h - 40 - 30 * len(rows)
                    ov = disp.copy()
                    cv2.rectangle(ov, (0, y0 - 8), (w, h - 36), (0, 0, 0), -1)
                    disp[:] = cv2.addWeighted(ov, 0.6, disp, 0.4, 0)
                    for k, (txt, col2) in enumerate(rows):
                        T(disp, txt, (16, y0 + 30 * k), 22, col2)
            else:
                T(disp, "ย่อสควอชได้เลย  (ยกสองมือเหนือหัวเพื่อพัก)", (16, 50), 24, (200, 200, 200))
            for i, name in enumerate(self.live):
                T(disp, name, (16, 100 + 32 * i), 26, (60, 60, 255))
        elif st == "LOST":
            T(disp, "ตรวจจับตัวไม่ได้ — เกมหยุดชั่วคราว (ไม่หักเลือด)", (16, 12), 28, (0, 0, 255))
            T(disp, "ถอยให้เห็นทั้งตัวและยืนในกรอบ", (16, 52), 24)
        elif st == "PAUSED":
            T(disp, "พักเกม", (16, 12), 32)
            T(disp, "ชี้ 'เล่นต่อ' ค้างไว้ หรือกางแขน (T)", (16, 52), 24, (0, 255, 255))
            self._draw_menu(disp, self.pause_menu)
        elif st == "TURN_END":
            self._draw_turn_end(disp)
        if self.pos_msg and st in ("PREP", "CALIBRATE", "PLAY", "LOST"):      # คำแนะนำตำแหน่งยืน (ไม่หยุดเกม)
            band = disp.copy()
            cv2.rectangle(band, (0, h - 64), (w, h - 20), (0, 0, 0), -1)
            cv2.addWeighted(band, 0.6, disp, 0.4, 0, disp)
            T(disp, self.pos_msg, (16, h - 60), 26, (0, 200, 255))
        # เคอร์เซอร์
        if st in ("MENU", "PAUSED", "TURN_END") and ctrl["pointer"]["active"]:
            p = ctrl["pointer"]
            cv2.circle(disp, (int(p["x"] * w), int(p["y"] * h)), 14, (0, 0, 255), -1)
            cv2.circle(disp, (int(p["x"] * w), int(p["y"] * h)), 18, (255, 255, 255), 2)
        for g, v in ctrl["gesture_progress"].items():
            if v > 0:
                cv2.rectangle(disp, (w - 210, 12 if g == "start" else 40), (w - 210 + int(190 * v), 28 if g == "start" else 56), (0, 255, 255), -1)
                T(disp, g, (w - 290, 6 if g == "start" else 34), 20)
        pm = float(np.mean(self.recent_ms)) if self.recent_ms else 0
        cv2.putText(disp, f"{1000 / pm:4.1f} fps  {pm:4.0f} ms/frame" if pm else "", (w - 260, h - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)
        return disp

    def _draw_menu(self, img, menu):
        h, w = img.shape[:2]
        for b in menu.buttons:
            x0, y0, x1, y1 = int(b.x * w), int(b.y * h), int((b.x + b.w) * w), int((b.y + b.h) * h)
            hot = menu.hover == b.id
            cv2.rectangle(img, (x0, y0), (x1, y1), (0, 200, 255) if hot else (230, 230, 230), 4 if hot else 2)
            if hot:
                cv2.rectangle(img, (x0, y1 - 10), (x0 + int((x1 - x0) * menu.progress), y1), (0, 255, 0), -1)
            self.tt.draw(img, b.label, (x0 + 20, y0 + (y1 - y0) // 2 - 20), 34)

    def _draw_turn_end(self, img):
        h, w = img.shape[:2]
        ev = self.turn_end_ev or {}
        ov = img.copy()
        cv2.rectangle(ov, (int(0.06 * w), int(0.12 * h)), (int(0.94 * w), int(0.70 * h)), (0, 0, 0), -1)
        cv2.addWeighted(ov, 0.7, img, 0.3, 0, img)
        T = self.tt.draw
        x, y = int(0.09 * w), int(0.15 * h)
        T(img, f"จบเทิร์น {ev.get('turn')}: นับได้ {ev.get('counted')} ครั้ง  ดาเมจ {ev.get('damage')}", (x, y), 32)
        card = ev.get("coach_card")
        y += 56
        if card:
            T(img, f"Coach: ข้อที่พลาดบ่อยสุด — {card['name']} ({card['count']} ครั้ง)", (x, y), 28, (0, 200, 255))
            y += 44
            for ln in wrap(card["what_wrong"], 26, int(0.8 * w), self.tt):
                T(img, ln, (x, y), 26, (60, 60, 255)); y += 38
            for ln in wrap("แก้: " + card["how_to_fix"], 26, int(0.8 * w), self.tt):
                T(img, ln, (x, y), 26); y += 38
        else:
            T(img, "ท่าสวยทุกครั้ง ไม่มีข้อผิดให้แก้", (x, y), 28, (0, 255, 0))
        self._draw_menu(img, self.next_menu)


# ---------------------------------------------------------------------------
# เปิดแหล่งภาพ + ลูปหลัก
# ---------------------------------------------------------------------------
def pct(a, p):
    a = list(a)
    return float(np.percentile(a, p)) if len(a) else float("nan")


ROTATE_CODES = {90: cv2.ROTATE_90_CLOCKWISE, 180: cv2.ROTATE_180, 270: cv2.ROTATE_90_COUNTERCLOCKWISE}
COMMANDS = ("start", "pause", "resume", "next_turn", "recalibrate", "quit")
# คำสั่งที่มีพารามิเตอร์ (ส่งเป็น JSON เท่านั้น เช่น {"cmd": "tutorial_step", "step": 2}) — ใช้ได้ทุกสถานะ
ARG_COMMANDS = ("get_tutorial", "tutorial_step", "set_checks", "all_checks", "set_rotate")


def open_cmd_socket(port: int):
    """เปิดพอร์ตรับคำสั่งจากเกม (ไม่บล็อก) หรือ None ถ้า port = 0"""
    if not port:
        return None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", port))
    except OSError as exc:                      # พอร์ตถูกใช้อยู่ → เล่นต่อได้โดยไม่มีคำสั่งจากเกม ไม่ล้มตอนเริ่ม
        print(f"[cmd] เปิดพอร์ตคำสั่ง {port} ไม่ได้: {exc} — ทำงานต่อโดยไม่รับคำสั่งจากเกม", file=sys.stderr, flush=True)
        s.close()
        return None
    s.setblocking(False)
    return s


def read_commands(sock) -> list:
    """อ่านคำสั่งที่ค้างอยู่ทั้งหมด รับได้ทั้ง JSON {"cmd": "pause"} และข้อความเปล่า "pause" """
    out = []
    while sock is not None:
        try:
            data, _ = sock.recvfrom(4096)
        except (BlockingIOError, ConnectionResetError, OSError):
            break
        text = data.decode("utf-8", "replace").strip()
        args = {}
        try:
            obj = json.loads(text)
            cmd = obj.get("cmd", "")
            args = {k: v for k, v in obj.items() if k != "cmd"}
        except (ValueError, AttributeError, RecursionError):      # JSON เสีย/ซ้อนลึกเกิน → ถือเป็นข้อความเปล่า (ไม่รู้จัก = ถูกทิ้ง)
            cmd = text
        if cmd in COMMANDS:
            out.append(cmd)
        elif cmd in ARG_COMMANDS:
            out.append((cmd, args))                # คำสั่งที่มีพารามิเตอร์ → คืนเป็น (ชื่อ, dict)
    return out


def warn_external_menu(args):
    """--external-menu ต้องมีคำสั่งจากเกมเสมอ: เตือนทาง stderr ถ้าตั้งค่าแล้วจะค้าง (stdout ต้องเป็น JSON ล้วน)"""
    msgs = []
    if not args.no_turns:
        msgs.append("ไม่ได้ใส่ --no-turns: ถึง TURN_END แล้วจะไม่ไปต่อเอง (เมนูอยู่ที่เกม) ให้ใส่ --no-turns")
    if not args.start_now and not args.cmd_port:
        msgs.append("ไม่มี --start-now และ --cmd-port: จะค้างที่ MENU ไม่มีใครสั่ง start ได้")
    for m in msgs:
        print(f"[external-menu] คำเตือน: {m}", file=sys.stderr, flush=True)
    return msgs


def make_source(args):
    if args.sim_fps or args.sim_drop or args.sim_jitter or args.sim_outage:
        outages = []
        for part in filter(None, (args.sim_outage or "").split(",")):
            a, d = part.split(":")
            outages.append((float(a), float(d)))
        return SimLiveSource(args.source, args.sim_fps, args.sim_drop, args.sim_jitter, outages)
    if args.source.isdigit():
        return CameraSource(int(args.source), CAM_WIDTH, CAM_HEIGHT, CAM_FPS)
    return FileSource(args.source, args.loop)


def build_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="0", help="เลขกล้อง หรือพาธคลิป")
    # เหลือมุมเดียวคือ oblique (กล้องเฉียง 30-45°) — เก็บ --mode ไว้ให้สคริปต์เดิมที่ส่ง --mode oblique ยังรันได้
    ap.add_argument("--mode", default="oblique", choices=["oblique"], help="มีมุมเดียว: oblique")
    ap.add_argument("--udp", default=None, help="host:port ที่ส่ง event ให้เกม (เช่น 127.0.0.1:5005)")
    ap.add_argument("--flip-source", action="store_true",
                    help="พลิกภาพจากกล้องซ้าย-ขวาก่อนใช้ — ใช้เมื่อกล้อง/ไดรเวอร์ทำภาพกลับด้านมาให้แล้ว "
                         "(อาการ: ยกมือขวาแล้วภาพในหน้าต่างเกมยกด้านซ้าย) เกมสมมติว่ากล้องส่งภาพปกติแล้วพลิกเป็นกระจกเอง")
    ap.add_argument("--headless", action="store_true", help="ไม่เปิดหน้าต่าง (ทดสอบกับคลิป)")
    ap.add_argument("--auto-baseline", action="store_true", help="(เฉพาะคลิป) หาค่าฐานจากคลิปเอง ข้ามเมนู/Calibrate")
    ap.add_argument("--start-now", action="store_true", help="ข้ามเมนู ไป PREP เลย")
    ap.add_argument("--loop", action="store_true", help="(เฉพาะคลิป) เล่นวนซ้ำ")
    ap.add_argument("--clips-dir", default="clips")
    ap.add_argument("--no-clips", action="store_true")
    ap.add_argument("--clip-style", default="video", choices=["video", "skeleton"],
                    help="video = ภาพจริง+โครงกระดูก (เห็นหน้าผู้เล่น) / skeleton = โครงกระดูกบนพื้นเรียบ ไม่เก็บภาพกล้องเลย")
    ap.add_argument("--clip-text", default=os.environ.get("FORMQUEST_CLIP_TEXT", "burn") if os.environ.get("FORMQUEST_CLIP_TEXT") in ("burn", "none") else "burn", choices=["burn", "none"],
                    help="burn = ฝังข้อความในวิดีโอรีเพลย์ (ค่าเดิม) / none = ไม่ฝัง ให้ Unity วาดเองจากไฟล์ <คลิป>.captions.json")
    ap.add_argument("--clip-skeleton", default=os.environ.get("FORMQUEST_CLIP_SKELETON", "burn") if os.environ.get("FORMQUEST_CLIP_SKELETON") in ("burn", "none") else "burn", choices=["burn", "none"],
                    help="burn = วาดโครงกระดูกลงวิดีโอรีเพลย์ (ค่าเดิม) / none = ไม่วาด ให้ Unity วาดเองจาก <คลิป>.skeleton.json (ไฟล์นี้เขียนทุกคลิปทั้งสองโหมด)")
    ap.add_argument("--external-menu", action="store_true",
                    help="เมนูอยู่ที่เกม (Unity): ไม่ทำตามปุ่ม Resume/Quit/Start และท่ามือ (pause/start) ของเมนูในตัว; ส่ง pointer ทุกสถานะ (พร้อม reason เมื่อไม่มีเคอร์เซอร์) และ gesture ให้เกมตัดสินเอง")
    ap.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270],
                    help="หมุนภาพจากกล้องตามเข็มนาฬิกา (กล้องตั้งแนวนอนแล้วคนดูนอน → ใช้ 90 หรือ 270) มีผลกับทั้งการตรวจ หน้าต่าง และคลิป")
    ap.add_argument("--quit-wait-s", type=float, default=None,
                    help="ตอนปิดโปรแกรม รอคลิปที่ค้างไม่เกินกี่วินาทีแล้วยกเลิก (ส่ง clip_ready failed + ฆ่า ffmpeg + ลบ .part) "
                         "ค่าเริ่มต้น: มี --cmd-port (เกมคุมอยู่) = 0.8 วิ (รวมเวลาปิดคลิปแล้ว <= ~1.2 วิ) เพราะ Unity ฆ่าโปรเซสหลังปิดกล้อง ~3 วิ; ไม่มี = รอจนครบ")
    ap.add_argument("--cmd-port", type=int, default=0,
                    help="พอร์ต UDP รับคำสั่งจากเกม (start/pause/resume/next_turn/recalibrate/quit) 0 = ปิด")
    ap.add_argument("--no-turns", action="store_true",
                    help="เกมคุมเทิร์น/ดาเมจเอง: Python แค่จับแต่ละรอบแล้วส่ง rep (ไม่มี turn_end/TURN_END ไม่ข้ามเทิร์นเอง) — แนะนำสำหรับ Unity")
    ap.add_argument("--turn-end-s", type=float, default=TURN_END_S,
                    help="จบเทิร์นแล้วเริ่มเทิร์นใหม่เองหลังกี่วินาที (0 = รอเกมส่ง next_turn หรือผู้เล่นกด)")
    ap.add_argument("--quiet", action="store_true", help="ไม่พิมพ์ event ทาง stdout")
    ap.add_argument("--max-seconds", type=float, default=0)
    ap.add_argument("--sim-fps", type=float, default=0, help="จำลองกล้องสด: ลด fps (เช่น 12)")
    ap.add_argument("--sim-drop", type=float, default=0, help="จำลองกล้องสด: สุ่มทิ้งเฟรม 0-1")
    ap.add_argument("--sim-jitter", type=float, default=0, help="จำลองกล้องสด: เวลาเฟรมสั่น (วินาที)")
    ap.add_argument("--sim-outage", default="", help="จำลองกล้องหลุด 'เริ่ม:นาน,เริ่ม:นาน' (วินาทีของคลิป)")
    return ap


def use_utf8_stdout():
    """ให้ stdout เป็น UTF-8 เสมอ (Windows ภาษาไทยใช้ cp874 ซึ่งพิมพ์ "°" "→" ไม่ได้ตอน stdout ถูกส่งต่อ)"""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv=None, source=None):
    use_utf8_stdout()
    args = build_parser().parse_args(argv)
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"ต้องมีโมเดล pose_landmarker_lite.task ที่ {MODEL_PATH}")
    app = App(args)
    src = source or make_source(args)
    app.fps = src.fps

    if args.auto_baseline:
        import clip_test
        raws, _ = clip_test.extract_raws(args.source, args.rotate, args.flip_source)
        base = sc.calibrate_offline([r for r in raws if r is not None], args.mode)
        if base is None:
            raise RuntimeError("หาค่าฐานจากคลิปไม่ได้ (เห็นตัวครบไม่พอ)")
        app.base = base
        app.out.emit({"type": "calibrated", "fwd_known": base.fwd_known, "mode": args.mode,
                      "hip_height_m": round(base.hip_h, 3), "auto_baseline": True, "stance_ratio": None,
                      "rotate": app.rotate, "flip_source": app.flip_source})
        app.begin_play(0.0)
    elif args.start_now:
        app.start_game(0.0)
    if args.external_menu:
        warn_external_menu(args)
        if app.state == "MENU":                       # บอกเกมว่า Python อยู่ MENU และรอคำสั่ง (ไม่งั้นเกมไม่เห็น event state จนกว่าจะเปลี่ยน)
            app.out.emit({"type": "state", "state": "MENU", "t": 0.0})

    options = mp.tasks.vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=mp.tasks.vision.RunningMode.VIDEO, num_poses=1)
    last_ms, prev_t, errors_in_row = -1, None, 0
    cmd_sock = open_cmd_socket(args.cmd_port)
    try:
        with mp.tasks.vision.PoseLandmarker.create_from_options(options) as det:
            if not args.headless:
                cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
            while not app.quit:
                try:
                    cmds = read_commands(cmd_sock)
                except Exception:                                 # noqa: BLE001  อ่านคำสั่งพังต้องไม่ทำให้โปรแกรมล่ม
                    cmds = []
                for cmd in cmds:
                    try:                                          # คำสั่งแปลกจากเกมต้องไม่ทำให้โปรแกรมล่ม
                        if isinstance(cmd, tuple):
                            app.command(cmd[0], app.last_t, cmd[1])
                        else:
                            app.command(cmd, app.last_t)
                    except Exception as exc:                      # noqa: BLE001
                        app.out.emit({"type": "command_ignored", "cmd": cmd[0] if isinstance(cmd, tuple) else cmd,
                                      "state": app.state, "t": round(app.last_t, 3),
                                      "reason": f"คำสั่งทำงานไม่ได้: {type(exc).__name__}"})
                if app.quit:
                    break
                status, frame, t, t_grab = src.read()
                if status == "end":
                    break
                if status == "lost":                          # กล้องหลุด/ไม่มีภาพ: รอ ไม่ปิดโปรแกรม
                    app.on_camera_lost()
                    if not args.headless and (cv2.waitKey(30) & 0xFF) == ord("q"):
                        break
                    if not src.is_live:
                        continue
                    time.sleep(0.005)                          # กันวนถี่เมื่อไม่มีภาพ
                    continue
                if app.camera_lost:
                    app.on_camera_back(t)
                if args.max_seconds and t > args.max_seconds:
                    break
                if prev_t is not None and t > prev_t and src.is_live:
                    app.fps = 0.9 * app.fps + 0.1 * float(np.clip(1.0 / (t - prev_t), 5, 60))
                prev_t = t
                app.last_t = t
                if app.flip_source:
                    frame = cv2.flip(frame, 1)               # ยกเลิกการกลับด้านที่กล้อง/ไดรเวอร์ทำมา (ก่อนตรวจท่า/แสดงผล/ตัดคลิป)
                if app.rotate:                               # หมุนภาพให้คนตั้งตรง (ก่อนตรวจท่า/แสดงผล/ตัดคลิป เช่นกัน)
                    frame = cv2.rotate(frame, ROTATE_CODES[app.rotate])
                try:
                    app._frame_for_ring = frame
                    rgb = to_model_rgb(frame)              # ฟังก์ชันเดียวกับเครื่องมือจูน (ความละเอียดเท่ากัน)
                    ms = max(int(t * 1000), last_ms + 1)          # timestamp ที่ส่งให้ MediaPipe ต้องเพิ่มขึ้นเสมอ
                    last_ms = ms
                    res = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ms)
                    raw = None
                    if res.pose_world_landmarks and res.pose_landmarks:
                        raw = sc.raw_from_landmarks(res.pose_world_landmarks[0], t, res.pose_landmarks[0])
                    ctrl = app.step(frame, raw, t, t_grab)
                    errors_in_row = 0
                except Exception as exc:                          # noqa: BLE001  ข้อผิดพลาดเฟรมเดียวต้องไม่ล้มทั้งเกม
                    errors_in_row += 1
                    if errors_in_row <= 3 or errors_in_row % 100 == 0:
                        app.out.emit({"type": "error", "where": "frame", "msg": f"{type(exc).__name__}: {exc}"[:200]})
                    if errors_in_row > 300:
                        raise
                    continue
                ms_proc = (time.perf_counter() - t_grab) * 1000
                app.proc_ms.append(ms_proc)
                app.recent_ms.append(ms_proc)
                if not args.headless:
                    cv2.imshow(WINDOW, app.draw(frame, raw, ctrl, t))
                    key = cv2.waitKey(1) & 0xFF
                    on_key = getattr(app, "on_key", None)     # hook เสริม (ปิดเป็นค่าเริ่มต้น: App เองไม่มี on_key) — trainer_session.py ใช้รับปุ่มตัวเลข
                    if on_key is not None and key != 255 and on_key(key):
                        key = 255                              # hook คืน True = ปุ่มนี้ถูกใช้แล้ว ไม่ส่งต่อ (เช่น Space ตอนบันทึกให้เทรนเนอร์)
                    if key == ord("q"):
                        break
                    if key == ord("c") and app.state not in ("MENU",):
                        app.recalibrate(t)
                    if key == ord("s") and app.state == "MENU":
                        app.start_game(t)
                    if key == ord(" ") and app.state in ("PLAY", "PAUSED", "PREP", "CALIBRATE"):
                        app.command("resume" if app.state == "PAUSED" else "pause", t)      # ใช้ทางเดียวกับคำสั่งจากเกม
    finally:
        app._interrupt(app.last_t, "quit")             # ปิดโปรแกรมกลางรอบ → ปิด rep_start ที่เปิดค้างด้วย rep_rejected
        if cmd_sock is not None:
            cmd_sock.close()
        game_controlled = cmd_sock is not None or bool(args.cmd_port)
        try:
            if game_controlled and isinstance(src, CameraSource):
                src.close(join_timeout=QUIT_SRC_JOIN_S)   # เกมคุมอยู่: Unity ฆ่าเราภายใน ~1.5 วิ ห้ามรอเธรดกล้อง 2 วิ (เธรด daemon ปล่อยกล้องเอง)
            else:
                src.close()
        except Exception:                              # noqa: BLE001  ปิดแหล่งภาพพังต้องไม่ขวางการปิดคลิป/เขียน index
            pass
        cv2.destroyAllWindows()
        if app.recorder:
            qw = getattr(args, "quit_wait_s", None)
            if qw is None:
                qw = QUIT_WAIT_GAME_S if (cmd_sock is not None or args.cmd_port) else None    # เกมคุมอยู่ (มี --cmd-port): Unity ฆ่าเราหลังปิดกล้อง ~3 วิ → รอสั้น; รันเองกับคลิป: รอให้ครบ
            if qw is None:
                if not app.recorder.wait(min(600.0, 30.0 * max(1, app.recorder.pending()))):   # รอคลิปที่ค้างให้ครบ แต่ไม่ค้างเกิน 10 นาที
                    app.recorder.abandon()             # เกินเวลา: คลิปที่เหลือส่ง clip_ready status=failed แทนเงียบ
            else:
                app.recorder.shutdown(qw)              # รอไม่เกิน qw วิ แล้วยกเลิกคิว + ฆ่า ffmpeg ของคลิปที่กำลังเขียน (ลบ .part) ทุกรอบที่ค้างได้ clip_ready failed
            with app.index_lock:                      # เขียน index.json ซ้ำตอนปิด (ถ้าเขียนครั้งก่อนล้มเพราะไฟล์ถูกเปิดค้าง)
                app._write_index_file()
    pm = app.proc_ms
    summary = {"type": "summary", "frames": len(pm),
               "frame_ms": {"mean": round(float(np.mean(pm)), 1) if len(pm) else None, "p50": round(pct(pm, 50), 1),
                            "p95": round(pct(pm, 95), 1), "max": round(max(pm), 1) if len(pm) else None},
               "rep_event_latency_ms": {"n": len(app.rep_latency_ms), "p50": round(pct(app.rep_latency_ms, 50), 1),
                                        "max": round(max(app.rep_latency_ms), 1) if app.rep_latency_ms else None},
               "clip_wait_s": {"n": len(app.clip_waits), "p50": round(pct(app.clip_waits, 50), 2) if app.clip_waits else None,
                               "max": round(max(app.clip_waits), 2) if app.clip_waits else None},
               "dropped_frames": getattr(src, "dropped", None),   # None = แหล่งภาพนี้ไม่นับ (เช่น พรีวิวของ Unity)
               "camera_outages": app.camera_outages,
               "reps": app.tracker.rep_count, "turn": app.turns.turn}
    app.out.emit(summary)
    return app


if __name__ == "__main__":
    main()
