"""sources.py — แหล่งภาพสำหรับ squat_detector: คลิป / กล้องสด (มีเธรดอ่านล่าสุด + ต่อกล้องใหม่เอง) / กล้องสดจำลอง

ทุกแหล่งมี read() -> (status, frame, t, t_grab)
  status: "ok" มีเฟรมใหม่ | "lost" ตอนนี้ไม่มีภาพ (กล้องหลุด/ช่วงขาดหาย) ให้เรียก read() ต่อ | "end" จบ (เฉพาะคลิป)
  t     : เวลาของเฟรม (วินาที เพิ่มขึ้นเสมอ) — คลิป = frame_idx/fps, กล้อง = time.perf_counter() นับจากเปิด
  t_grab: time.perf_counter() ตอนได้ภาพ ใช้วัด latency
"""
from __future__ import annotations

import random
import threading
import time

import cv2
import numpy as np

DETECT_WIDTH = 640    # ย่อภาพให้กว้างไม่เกินนี้ก่อนส่งโมเดล — ใช้ค่าเดียวกันทั้งเกมจริงและเครื่องมือจูน/ประเมิน
                      # (เดิมเครื่องมือจูนใช้ภาพเต็ม แต่เกมใช้ 640 → ผลข้อ 5/7 ต่างกัน ค่าที่จูนจึงไม่ตรงกับที่ใช้จริง)


def to_model_rgb(frame):
    """เฟรม BGR → RGB (ย่อกว้างไม่เกิน DETECT_WIDTH) พร้อมส่งให้ MediaPipe"""
    small = frame if frame.shape[1] <= DETECT_WIDTH else cv2.resize(
        frame, (DETECT_WIDTH, int(frame.shape[0] * DETECT_WIDTH / frame.shape[1])), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))


class FileSource:
    is_live = False

    def __init__(self, path: str, loop: bool = False):
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise RuntimeError(f"เปิดคลิปไม่ได้: {path}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.n = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))
        self.loop, self.idx, self.loop_off = loop, 0, 0.0
        self.dropped = 0

    def read(self):
        ok, frame = self.cap.read()
        if not ok and self.loop:
            self.loop_off += self.idx / self.fps              # วนซ้ำ: ไม่รีเซ็ตเวลา (MediaPipe ต้องการเวลาที่เพิ่มขึ้นเสมอ)
            self.idx = 0
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()                     # อ่านเฟรมแรกต่อทันที (เดิมคืน "lost" → เกมเห็นกล้องหลุดปลอมทุกรอบคลิป)
        if not ok:
            return "end", None, None, None
        t = self.loop_off + self.idx / self.fps
        self.idx += 1
        return "ok", frame, t, time.perf_counter()

    def close(self):
        self.cap.release()


class CameraSource:
    """กล้องสด: เธรดอ่านภาพต่อเนื่องและเก็บเฉพาะ "ล่าสุด" → ถ้าประมวลผลช้ากว่ากล้อง ภาพเก่าถูกทิ้ง (ไม่หน่วงสะสม)
    ถ้ากล้องหลุด/อ่านไม่ได้ จะพยายามเปิดใหม่เองทุก reconnect_s วินาที ไม่ปิดโปรแกรม"""
    is_live = True

    def __init__(self, index: int, width=1280, height=720, fps=30, reconnect_s=1.0, wait_s=1.0):
        self.index, self.w, self.h, self.fps_req = index, width, height, fps
        self.fps = float(fps)
        self.reconnect_s, self.wait_s = reconnect_s, wait_s
        self._cond = threading.Condition()
        self._latest = None
        self._seq = 0
        self._last_seq_read = 0
        self._stop = False
        self.lost = True
        self.dropped = 0
        self.t0 = time.perf_counter()
        self.reconnects = 0
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _open(self):
        cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
        # MJPG: กล้อง USB หลายรุ่นที่ 720p ในรูปแบบดิบ (YUY2) ได้แค่ ~10 fps; MJPG ได้ 30 fps
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.w)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.h)
        cap.set(cv2.CAP_PROP_FPS, self.fps_req)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _run(self):
        cap = None
        while not self._stop:
            if cap is None or not cap.isOpened():
                if cap is not None:
                    cap.release()
                cap = self._open()
                if not cap.isOpened():
                    with self._cond:
                        self.lost = True
                    time.sleep(self.reconnect_s)
                    continue
                self.reconnects += 1
            ok, frame = cap.read()
            tg = time.perf_counter()
            if not ok:
                cap.release()
                cap = None
                with self._cond:
                    self.lost = True
                    self._cond.notify_all()
                time.sleep(0.2)
                continue
            with self._cond:
                self._latest = (frame, tg)
                self._seq += 1
                self.lost = False
                self._cond.notify_all()
        if cap is not None:
            cap.release()

    def read(self):
        with self._cond:
            if self._seq == self._last_seq_read:
                self._cond.wait(self.wait_s)               # รอภาพใหม่ (แม้กล้องหลุดก็รอ ไม่วนถี่จน CPU เต็ม)
            if self._seq == self._last_seq_read:
                return "lost", None, None, None              # หลุดหรือไม่มีภาพใหม่นานเกิน wait_s
            self.dropped += max(0, self._seq - self._last_seq_read - 1)   # เฟรมที่ถูกทิ้งเพราะประมวลผลไม่ทัน
            self._last_seq_read = self._seq
            frame, tg = self._latest
        return "ok", frame, tg - self.t0, tg

    def close(self, join_timeout: float = 2.0):
        self._stop = True
        self._thread.join(timeout=join_timeout)      # เธรดเป็น daemon: ตอนเกมคุมอยู่ (ปิดไว) ให้รอแค่สั้นๆ ไม่ค้างเวลาปิดโปรแกรม


class SimLiveSource:
    """จำลองกล้องสดจากคลิป (ไม่มีกล้องจริงก็ทดสอบได้): ลด fps, สุ่มทิ้งเฟรม, เวลาเฟรมสั่น (jitter), กล้องหลุดเป็นช่วง
    ใช้เวลาเสมือน (ไม่ต้องรอจริง) — ไม่แทนการทดสอบกับกล้องจริง"""
    is_live = True

    def __init__(self, path: str, fps_out: float | None = None, drop: float = 0.0, jitter_s: float = 0.0,
                 outages: list[tuple[float, float]] | None = None, seed: int = 0):
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise RuntimeError(f"เปิดคลิปไม่ได้: {path}")
        self.src_fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.fps = fps_out or self.src_fps
        self.fps_out, self.drop, self.jitter_s = fps_out, drop, jitter_s
        self.outages = outages or []
        self.rng = random.Random(seed)
        self.idx, self.next_emit, self.prev_t = 0, 0.0, -1.0
        self.dropped = 0
        self.outage_frames = 0

    def read(self):
        while True:
            ok, frame = self.cap.read()
            if not ok:
                return "end", None, None, None
            ts = self.idx / self.src_fps
            self.idx += 1
            if any(a <= ts < a + d for a, d in self.outages):
                self.outage_frames += 1
                return "lost", None, None, None
            if self.fps_out and ts + 1e-9 < self.next_emit:
                continue
            if self.fps_out:
                self.next_emit = ts + 1.0 / self.fps_out
            if self.rng.random() < self.drop:
                self.dropped += 1
                continue
            t = max(ts + self.rng.uniform(0, self.jitter_s), self.prev_t + 1e-3)
            self.prev_t = t
            return "ok", frame, t, time.perf_counter()

    def close(self):
        self.cap.release()
