"""clip_recorder.py — เก็บภาพย้อนหลังแบบเบา แล้วตัดคลิป .mp4 ช่วงที่ท่าผิดพร้อมคำอธิบายฝังในคลิป

ลำดับงาน
1) ทุกเฟรมสด: FrameRing.add(...) ย่อภาพ + บีบ JPEG เก็บในหน่วยความจำ (ไม่ copy เฟรมเต็ม ไม่หน่วง)
2) จบรอบที่มีข้อผิด: ClipRecorder.save_async(...) สร้างคลิปในเธรดแยก
   - วาดโครงกระดูก จุดที่ผิดเป็นสีแดงเฉพาะช่วงเวลาที่ผิด
   - แถบข้อความ "ผิดอะไร / แก้ยังไง" ตามช่วงเวลาที่ผิดจริง + แถบเวลา (ช่วงแดง = ช่วงที่ผิด)
3) เข้ารหัส H.264 (yuv420p) ผ่าน ffmpeg ของ imageio-ffmpeg → Unity VideoPlayer เล่นได้ง่ายกว่า mp4v
"""
from __future__ import annotations

import os
import json
import queue
import sys
import unicodedata
import subprocess
import threading
from collections import deque
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import squat_criteria as sc

RING_SECONDS = 8.0       # เก็บย้อนหลังนานพอสำหรับ 1 รอบ + เผื่อ (ค่าตั้งต้น)
RING_SHORT_SIDE = 480    # ด้านสั้นของภาพที่เก็บ/ในคลิป (ภาพแนวตั้งหรือแนวนอนก็ได้)
JPEG_QUALITY = 75
CLIP_PAD_S = 0.7         # เผื่อก่อน/หลังช่วงที่ผิด
CLIP_MIN_S = 2.0         # คลิปสั้นสุด
CLIP_MAX_REAL_S = 4.0    # ช่วงจริงที่ตัดมาสูงสุดต่อคลิป (สโลว์ 0.4× + หยุดภาพ → คลิปยาวไม่เกิน ~13 วิ) เดิมไม่จำกัด เจอ 18.5 วิ
HILITE_PAD_S = 0.15      # ขยายช่วงไฮไลต์เล็กน้อยให้เห็นชัด
OUT_FPS = 30             # เฟรมเรตของไฟล์คลิป
SLOW = 0.4               # ความเร็วเล่น (0.4 = ช้าลง 2.5 เท่า) — ค่าตั้งต้น ปรับตามที่คนอ่านทัน
HOLD_S = 1.3             # หยุดภาพนิ่งที่จุดผิดชัดสุดกี่วินาที
MAX_FREEZES = 2          # จำนวนจุดหยุดภาพสูงสุดต่อคลิป (กันคลิปยาวเกิน)
FONT_PATHS = (r"C:\Windows\Fonts\tahoma.ttf", r"C:\Windows\Fonts\leelawad.ttf")

# ข้อไหน → ไฮไลต์จุดไหน (MediaPipe ids)
CHECK_JOINTS = {
    1: (0, 7, 8), 2: (11, 12, 23, 24), 3: (11, 12, 23, 24), 4: (23, 24),
    5: (25, 26), 6: (25, 26, 27, 28), 7: (29, 30, 31, 32), 8: (23, 24, 25, 26),
    9: (23, 24, 25, 26), 10: (11, 12, 23, 24), 11: (27, 28),
}
BODY_POINTS = (11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32)
BODY_LINKS = (
    (11, 12), (23, 24), (11, 23), (12, 24), (11, 13), (13, 15), (12, 14), (14, 16),
    (23, 25), (25, 27), (24, 26), (26, 28), (27, 29), (29, 31), (27, 31),
    (28, 30), (30, 32), (28, 32),
)
JOINT_LABEL = {1: "ก้มหน้า", 2: "อกยุบ?", 3: "ลำตัว", 4: "สะโพก", 5: "เข่าหุบ", 6: "หน้าแข้งเอียง",
               7: "ส้นเท้ายก", 8: "ลงเร็ว", 9: "ย่อไม่ลึก", 10: "ขึ้นเร็ว", 11: "เท้ากว้าง"}


def joint_label(a):
    """ป้ายสั้นที่จุดผิด: ข้อ 10 มีสองสาเหตุ (ขึ้นเร็ว / สะโพกขึ้นก่อนไหล่) → เลือกให้ตรงสาเหตุจริง ไม่ใช่ "ขึ้นเร็ว" เสมอ"""
    if a["check_id"] == 10 and "สะโพกขึ้นก่อน" in str(a.get("what_wrong", "")):
        return "สะโพกขึ้นก่อน"
    if a["check_id"] == 9 and "ลึกเกิน" in str(a.get("what_wrong", "")):
        return "ย่อลึกเกิน"
    return JOINT_LABEL.get(a["check_id"], a["name"])


GREEN, RED, WHITE, GREY = (80, 220, 80), (60, 60, 255), (255, 255, 255), (170, 170, 170)


_UPPER_VOWELS = set("ัิีึืํ็")   # ั ิ ี ึ ื ํ ็
_TONES = set("่้๊๋์")                         # ่ ้ ๊ ๋ ์
_RAISE = 0.26                                                              # ยกวรรณยุกต์ที่ซ้อนบนสระบน (สัดส่วนของขนาดฟอนต์)


def draw_thai(draw, xy, text, font, fill):
    """วาดข้อความไทยทีละตัว: PIL ที่ไม่มี libraqm วางวรรณยุกต์ซ้อนบนสระบนทับกัน (เช่น 'เริ่ม' กลายเป็น 'เรีม')
    จึงยกวรรณยุกต์ขึ้นเองเมื่อมันตามหลังสระบน"""
    x, y = xy
    prev = ""
    for ch in text:
        if ch in _TONES and prev in _UPPER_VOWELS:
            draw.text((x, y - _RAISE * font.size), ch, font=font, fill=fill)
        elif unicodedata.category(ch) == "Mn":
            draw.text((x, y), ch, font=font, fill=fill)           # สระ/วรรณยุกต์ปกติ: ไม่ขยับเคอร์เซอร์
        else:
            draw.text((x, y), ch, font=font, fill=fill)
            x += font.getlength(ch)
        prev = ch


def _font(size):
    for p in FONT_PATHS:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


SKELETON_BG = (28, 28, 28)   # สีพื้นหลังของคลิปแบบ "skeleton" (ไม่มีภาพจริงของผู้เล่น)


class FrameRing:
    """เก็บ (t, jpeg หรือ None, landmarks, vis) ย้อนหลัง RING_SECONDS วินาที
    store_images=False (คลิปแบบ skeleton): ไม่เก็บภาพจากกล้องเลย เก็บแค่จุดโครงกระดูก → คลิปไม่มีหน้าผู้เล่น"""

    def __init__(self, seconds: float = RING_SECONDS, short_side: int = RING_SHORT_SIDE, store_images: bool = True):
        self.seconds, self.short_side, self.store_images = seconds, short_side, store_images
        self.size: tuple[int, int] | None = None     # (w, h) ของภาพในคลิป
        self.buf: deque = deque()
        self._lock = threading.Lock()

    def add(self, t: float, frame_bgr: np.ndarray, lm_xy=None, vis=None):
        """lm_xy: (33,2) พิกัดภาพ 0-1 หรือ None; vis: (33,) หรือ None"""
        h, w = frame_bgr.shape[:2]
        scale = min(1.0, self.short_side / min(h, w))
        size = (int(w * scale) // 2 * 2, int(h * scale) // 2 * 2)
        self.size = size
        jpg_bytes = None
        if self.store_images:
            small = cv2.resize(frame_bgr, size, interpolation=cv2.INTER_AREA)
            ok, jpg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if not ok:
                return
            jpg_bytes = jpg.tobytes()
        item = (t, jpg_bytes,
                None if lm_xy is None else np.asarray(lm_xy, np.float32),
                None if vis is None else np.asarray(vis, np.float32))
        with self._lock:
            self.buf.append(item)
            while self.buf and t - self.buf[0][0] > self.seconds:
                self.buf.popleft()

    def window(self, t0: float, t1: float) -> list:
        with self._lock:
            return [it for it in self.buf if t0 <= it[0] <= t1]


def draw_skeleton(img, lm, vis, red_ids=()):
    if lm is None:
        return
    h, w = img.shape[:2]
    px = lambda i: (int(lm[i][0] * w), int(lm[i][1] * h))
    ok = lambda i: vis is None or vis[i] >= 0.5
    red = set(red_ids)
    for a, b in BODY_LINKS:
        if ok(a) and ok(b):
            col = RED if (a in red and b in red) else GREEN
            cv2.line(img, px(a), px(b), col, 4 if col == RED else 2, cv2.LINE_AA)
    # หัวและคอ: ข้อ 1 (ก้มหน้า) วัดจากหู/จมูกเทียบลำตัว — ถ้าไม่วาดหัว คลิปแบบ skeleton จะเห็นข้อ 1 เป็นวงแดงลอยๆ
    if ok(11) and ok(12) and ok(7) and ok(8):
        sh = ((lm[11][0] + lm[12][0]) / 2, (lm[11][1] + lm[12][1]) / 2)
        ear = ((lm[7][0] + lm[8][0]) / 2, (lm[7][1] + lm[8][1]) / 2)
        hp = lambda p: (int(p[0] * w), int(p[1] * h))
        head_red = bool(red & {0, 7, 8})
        col = RED if head_red else GREEN
        cv2.line(img, hp(sh), hp(ear), col, 4 if head_red else 2, cv2.LINE_AA)               # คอ
        r_head = max(8, int(0.5 * np.hypot((lm[11][0] - lm[12][0]) * w, (lm[11][1] - lm[12][1]) * h) * 0.55))
        cv2.circle(img, hp(ear), r_head, col, 3 if head_red else 2, cv2.LINE_AA)               # หัว
        if ok(0):
            cv2.line(img, hp(ear), hp((lm[0][0], lm[0][1])), col, 2, cv2.LINE_AA)             # ทิศที่หน้าชี้ (จมูก)
            cv2.circle(img, hp((lm[0][0], lm[0][1])), 4, (0, 180, 255), -1, cv2.LINE_AA)
    for i in BODY_POINTS:
        if ok(i):
            cv2.circle(img, px(i), 9 if i in red else 4, RED if i in red else (0, 180, 255), -1, cv2.LINE_AA)
    for i in red:                                    # จุดที่ไม่อยู่ใน BODY_POINTS (เช่น ศีรษะ) ก็วาดวงแดง
        if i not in BODY_POINTS and ok(i):
            cv2.circle(img, px(i), 10, RED, 2, cv2.LINE_AA)


def _put_text(img_bgr, lines, origin, font, colors):
    """วาดข้อความไทยด้วย PIL (cv2.putText วาดภาษาไทยไม่ได้)"""
    pil = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
    d = ImageDraw.Draw(pil)
    x, y = origin
    for line, col in zip(lines, colors):
        draw_thai(d, (x, y), line, font, (col[2], col[1], col[0]))
        y += int(font.size * 1.35)
    img_bgr[:] = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


def _wrap(text, font, max_w):
    """ตัดบรรทัดตามความกว้างจริง (ไทยไม่มีเว้นวรรคระหว่างคำ → ตัดทีละตัวอักษร ชอบตัดที่เว้นวรรคก่อน)"""
    lines, cur = [], ""
    for ch in text:
        if font.getlength(cur + ch) > max_w and cur:
            cut = cur.rfind(" ")
            if cut > len(cur) // 2:
                lines.append(cur[:cut]); cur = cur[cut + 1:] + ch
            else:
                lines.append(cur); cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def _lerp_lm(a, b, k):
    if a is None:
        return b
    if b is None:
        return a
    return a * (1 - k) + b * k


class _Texts:
    """เก็บงานวาดข้อความไว้แล้ววาดทีเดียวต่อเฟรม (แปลง PIL ครั้งเดียว ประหยัดเวลา)"""

    def __init__(self):
        self.jobs = []

    def add(self, text, xy, font, color):
        self.jobs.append((text, xy, font, color))

    def flush(self, img):
        if not self.jobs:
            return
        pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        d = ImageDraw.Draw(pil)
        for text, xy, font, c in self.jobs:
            draw_thai(d, xy, text, font, (c[2], c[1], c[0]))
        img[:] = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
        self.jobs.clear()


def _joint_center(lm, ids):
    if lm is None:
        return None
    return np.mean([lm[i] for i in ids], axis=0)


def _decode(jpg, size):
    """JPEG → ภาพ BGR หรือพื้นหลังเรียบ (คลิปแบบ skeleton ที่ไม่ได้เก็บภาพ)"""
    if jpg is None:
        w, h = size
        return np.full((h, w, 3), SKELETON_BG, np.uint8)
    return cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)


def _timeline(t_first, t_last, freezes):
    """ลำดับเฟรมของคลิป: yield (ts, frozen_ann) ต่อ 1 เฟรมที่เขียนจริง (frozen_ann=None = เล่นสโลว์ปกติ)
    ใช้ร่วมกันระหว่างตอนวาดคลิปกับตอนทำไฟล์ข้อความ (captions) เพื่อให้เวลาตรงกับเฟรมในวิดีโอเสมอ"""
    step = SLOW / OUT_FPS
    ts, done = t_first, set()
    while ts <= t_last + 1e-9:
        for k, (p, _cid, a) in enumerate(freezes):
            if k not in done and p <= ts:
                done.add(k)
                for _ in range(int(HOLD_S * OUT_FPS)):
                    yield p, a
        yield ts, None
        ts += step
    for k, (p, _cid, a) in enumerate(freezes):   # จุดหยุดที่ยังไม่ถึง (กันตกหล่น)
        if k not in done:
            for _ in range(int(HOLD_S * OUT_FPS)):
                yield p, a


def _freezes(annotations, t_first, t_last):
    return sorted(((float(np.clip(a.get("peak_s", (a["start_s"] + a["end_s"]) / 2), t_first, t_last)),
                    a["check_id"], a) for a in annotations), key=lambda x: (x[0], x[1]))[:MAX_FREEZES]


def build_captions(entries, annotations, rep_id, size, fps=None):
    """ข้อความที่คลิปต้องโชว์ เป็น "ข้อมูล" แยกจากภาพ (ให้ Unity วาดเองด้วยฟอนต์/ตำแหน่งของเกม ไม่ต้องใช้ข้อความที่ฝังในวิดีโอ)
    เวลาทั้งหมดเป็นวินาทีของ "ไฟล์วิดีโอ" (หลังสโลว์/หยุดภาพแล้ว) ไม่ใช่เวลาจริงตอนเล่น"""
    fps = fps or OUT_FPS
    if not entries:
        return None
    t_first, t_last = float(entries[0][0]), float(entries[-1][0])
    freezes = _freezes(annotations, t_first, t_last)
    n = 0
    first, last, fz = {}, {}, {}
    for ts, fa in _timeline(t_first, t_last, freezes):
        for i, a in enumerate(annotations):
            if fa is a:
                lo, hi = fz.get(i, (n, n))
                fz[i] = (lo, n)
            if fa is not None and fa is not a:
                continue                                    # ช่วงหยุดภาพของข้ออื่น: คลิปโชว์เฉพาะข้อที่หยุดภาพ ไม่นับเป็นช่วงของข้อนี้
            if a["start_s"] - HILITE_PAD_S <= ts <= a["end_s"] + HILITE_PAD_S:
                first.setdefault(i, n)
                last[i] = n
        n += 1
    caps = []
    for i, a in enumerate(annotations):
        if i not in first and i not in fz:
            continue
        s_i = first.get(i, fz.get(i, (0, 0))[0])
        e_i = last.get(i, fz.get(i, (0, 0))[1])
        c = {"check_id": a["check_id"], "name": a["name"], "label": joint_label(a),
             "what_wrong": a.get("what_wrong", ""), "detail": a.get("detail", ""), "how_to_fix": a.get("how_to_fix", ""),
             "joint_ids": list(CHECK_JOINTS.get(a["check_id"], ())),
             "start_s": round(s_i / fps, 3), "end_s": round((e_i + 1) / fps, 3)}
        if i in fz:
            c["freeze_start_s"] = round(fz[i][0] / fps, 3)
            c["freeze_end_s"] = round((fz[i][1] + 1) / fps, 3)
        caps.append(c)
    return {"rep_id": rep_id, "width": int(size[0]), "height": int(size[1]), "orientation":
            "portrait" if size[1] > size[0] else "landscape", "fps": fps, "duration_s": round(n / fps, 3),
            "slow_factor": SLOW, "captions": caps}


def iter_clip_frames(entries, annotations, rep_id, size=None, burn_text=True):
    """สร้างเฟรมของคลิป (generator) — ทำให้อ่านทันกว่าเล่นจริง:
    - สโลว์ SLOW เท่า (แสดงเฟรมจริงซ้ำ ไม่ผสมเฟรม เพื่อไม่ให้เกิดภาพซ้อน)
    - หยุดภาพ HOLD_S วินาทีที่จุดผิดชัดสุด (สูงสุด MAX_FREEZES จุด) พร้อมสปอตไลต์วงแดงเต้นๆ ที่จุดผิด
    - ป้ายสั้นๆ ที่จุดผิด + ข้อความ 3 บรรทัด: ผิดอะไร / ตัวเลข / แก้ยังไง"""
    if not entries:
        return
    times = np.array([e[0] for e in entries])
    lms, viss = [e[2] for e in entries], [e[3] for e in entries]
    jpgs = [e[1] for e in entries]
    cache: dict = {}                                  # ถอดรหัส JPEG เฉพาะเฟรมที่ใช้ แล้วเก็บแค่ไม่กี่เฟรมล่าสุด (เดิมถอดทุกเฟรมลงหน่วยความจำ ~260 MB/คลิป)

    def img_at(i):
        if i not in cache:
            if len(cache) >= 6:
                cache.pop(next(iter(cache)))
            cache[i] = _decode(jpgs[i], size)
        return cache[i]
    h, w = img_at(0).shape[:2]
    cap_size = int(min(30, max(18, w / 20)))
    f_cap, f_lab = _font(cap_size), _font(max(16, cap_size - 2))
    f_title = _font(cap_size + 2)
    t_first, t_last = float(times[0]), float(times[-1])
    span_total = max(t_last - t_first, 1e-6)

    def sample(ts):
        i1 = int(np.clip(np.searchsorted(times, ts, side="right"), 1, max(len(times) - 1, 1)))
        i0 = max(i1 - 1, 0)
        i1 = min(i1, len(times) - 1)
        k = float(np.clip((ts - times[i0]) / max(times[i1] - times[i0], 1e-6), 0, 1)) if i1 != i0 else 0.0
        # ใช้เฟรมจริงที่ใกล้ที่สุดเฟรมเดียว (ไม่ผสมสองเฟรม): การผสมที่สโลว์ 0.4 ทำให้ตัวคนเป็นภาพซ้อน "แยกร่าง"
        # เมื่อกล้องจับได้แค่ ~10-20 fps; ภาพจึงกระตุกเล็กน้อยแต่คมและโครงกระดูกตรงกับตัวคน
        j = i1 if k >= 0.5 else i0
        img = img_at(j).copy()
        lm = lms[j]
        vis = viss[j] if viss[j] is not None else viss[i0 if j == i1 else i1]
        return img, lm, vis

    # จุดหยุดภาพ: เรียงตามเวลา เอาไม่เกิน MAX_FREEZES จุด
    freezes = _freezes(annotations, t_first, t_last)

    def compose(ts, frozen_ann, anim):
        frozen = frozen_ann is not None
        img, lm, vis = sample(ts)
        act = [a for a in annotations if a["start_s"] - HILITE_PAD_S <= ts <= a["end_s"] + HILITE_PAD_S]
        focus = [frozen_ann] if frozen else []
        red = set()
        for a in act:
            red.update(CHECK_JOINTS.get(a["check_id"], ()))
        texts = _Texts()
        # สปอตไลต์ตอนหยุดภาพ: หรี่ทั้งภาพ เหลือวงสว่างรอบจุดที่ผิด
        if frozen and focus and lm is not None:
            ids = set()
            for a in focus:
                ids.update(CHECK_JOINTS.get(a["check_id"], ()))
            pts = np.array([lm[i] for i in ids]) * [w, h]
            c = pts.mean(axis=0)
            r = max(0.16 * w, float(np.linalg.norm(pts - c, axis=1).max()) + 0.07 * w)
            mask = np.zeros((h, w), np.float32)
            cv2.circle(mask, (int(c[0]), int(c[1])), int(r), 1.0, -1)
            mask = cv2.GaussianBlur(mask, (0, 0), r * 0.18 + 1)[..., None]
            img = (img * mask + (img * 0.35) * (1 - mask)).astype(np.uint8)
            pulse = 1.0 + 0.12 * np.sin(anim * 0.5)
            cv2.circle(img, (int(c[0]), int(c[1])), int(r * pulse), RED, 3, cv2.LINE_AA)
        draw_skeleton(img, lm, vis, red)
        # ป้ายสั้นที่จุดผิด
        if lm is not None and burn_text:
            for idx, a in enumerate(focus or act):
                c = _joint_center(lm, CHECK_JOINTS.get(a["check_id"], (0,)))
                label = joint_label(a)
                lw = int(f_lab.getlength(label))
                lx = int(np.clip(c[0] * w + 14, 4, max(w - lw - 14, 5)))
                ly = int(np.clip(c[1] * h - 34 + idx * f_lab.size * 1.7, 4, h - 40))
                cv2.rectangle(img, (lx - 5, ly - 2), (lx + lw + 7, ly + int(f_lab.size * 1.4)), (0, 0, 120), -1)
                texts.add(label, (lx, ly), f_lab, WHITE)
        # แถบเวลา
        bar_y = h - 8
        cv2.rectangle(img, (0, bar_y), (w, h), (40, 40, 40), -1)
        for a in annotations:
            x0 = int((a["start_s"] - t_first) / span_total * w)
            x1 = int((a["end_s"] - t_first) / span_total * w)
            cv2.rectangle(img, (max(x0, 0), bar_y), (min(max(x1, x0 + 3), w), h), RED, -1)
        xc = int((ts - t_first) / span_total * w)
        cv2.line(img, (xc, bar_y - 3), (xc, h), WHITE, 2)
        # ข้อความ 3 บรรทัด (ขึ้นบน/ลงล่าง เลือกฝั่งที่ไม่บังจุดผิด)
        shown = (focus or act or [None])[0] or min(
            annotations, key=lambda a: min(abs(ts - a["start_s"]), abs(ts - a["end_s"])), default=None)
        if shown is not None and burn_text:
            is_act = shown in act
            rows = [(f"ข้อ {shown['check_id']} {shown['name']}: {shown['what_wrong']}" if is_act
                     else f"(ข้อ {shown['check_id']} {shown['name']})", RED if is_act else GREY)]
            if is_act and shown.get("detail"):
                rows.append((shown["detail"], (0, 220, 255)))
            rows.append((f"แก้: {shown['how_to_fix']}", WHITE if is_act else GREY))
            lines = [(ln, col) for text, col in rows for ln in _wrap(text, f_cap, w - 24)]
            line_h = int(f_cap.size * 1.35)
            box_h = line_h * len(lines) + 10
            cy = _joint_center(lm, CHECK_JOINTS.get(shown["check_id"], (0,)))
            on_top = cy is not None and cy[1] > 0.5            # จุดผิดอยู่ครึ่งล่างของภาพ → ข้อความขึ้นข้างบน
            top = 46 if on_top else bar_y - 6 - box_h
            ov = img.copy()
            cv2.rectangle(ov, (0, top), (w, top + box_h), (0, 0, 0), -1)
            cv2.addWeighted(ov, 0.7, img, 0.3, 0, img)
            for j, (ln, col) in enumerate(lines):
                texts.add(ln, (12, top + 5 + j * line_h), f_cap, col)
        if burn_text:
            texts.add(f"ครั้งที่ {rep_id}", (12, 8), f_title, WHITE)
            badge = "หยุดภาพ" if frozen else f"สโลว์ x{SLOW:g}"
            texts.add(badge, (w - f_cap.getlength(badge) - 14, 8), f_lab, (0, 220, 255) if frozen else (200, 200, 200))
        texts.flush(img)
        return img

    for anim, (ts, fa) in enumerate(_timeline(t_first, t_last, freezes)):
        yield compose(ts, fa, anim)


def write_mp4(path: str, frames, fps: float, size) -> int:
    """เขียน H.264 yuv420p แบบทีละเฟรม (ไม่เก็บทั้งคลิปในหน่วยความจำ) คืนจำนวนเฟรม (0 = ล้มเหลว)
    ใช้ ffmpeg ของ imageio-ffmpeg"""
    w, h = size
    n = 0
    p = None
    done = False                                       # สลับ .part เป็นไฟล์จริงสำเร็จหรือยัง
    part = path + ".part"                              # เขียนไฟล์ชั่วคราวก่อน แล้วค่อยสลับชื่อเมื่อครบ → rep*.mp4 ที่เห็นต้องสมบูรณ์เสมอ
    try:
        import imageio_ffmpeg
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo",
               "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps:.3f}", "-i", "-", "-an",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", "-f", "mp4", part]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for f in frames:
            p.stdin.write(f.tobytes())
            n += 1
        p.stdin.close()
        err = p.stderr.read()
        if p.wait(timeout=60) == 0 and Path(part).exists():
            os.replace(part, path)
            done = True
            return n
        print(f"[clip] ffmpeg error: {err[:200]!r}", file=sys.stderr, flush=True)   # stderr: stdout ของโปรแกรมต้องเป็น JSON ล้วน
    except Exception as exc:                          # noqa: BLE001
        print(f"[clip] เขียนคลิปไม่ได้: {exc}", file=sys.stderr, flush=True)
    finally:
        if p is not None and p.poll() is None:        # ตัวสร้างเฟรมพังกลางทาง → อย่าทิ้ง ffmpeg ค้างอยู่
            p.kill()
            p.wait()
        if not done:                                   # ล้มเหลวทุกกรณี (แม้ชื่อไฟล์เดิมมีอยู่แล้ว) ต้องไม่ทิ้ง .part
            try:
                Path(part).unlink()
            except OSError:
                pass
    return 0


class ClipRecorder:
    """ตัดคลิปในเธรดแยก ไม่ให้ลูปกล้อง/เกมสะดุด"""

    def __init__(self, ring: FrameRing, out_dir: str = "clips", burn_text: bool = True):
        self.ring = ring
        self.burn_text = burn_text                      # False = ไม่ฝังข้อความในวิดีโอ (ให้ Unity วาดเองจากไฟล์ .captions.json)
        # พาธเต็ม: เกมอาจเปิด Python จากโฟลเดอร์อื่น พาธแบบ relative ("clips\rep001.mp4") จะหาไฟล์ไม่เจอ
        self.out_dir = Path(out_dir).resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._q: queue.Queue = queue.Queue()
        self.captions: dict = {}                        # rep_id -> พาธ .captions.json ที่เขียนสำเร็จจริง (เขียนไม่ได้ = ไม่มีคีย์)
        self.errors: dict = {}                          # rep_id -> ข้อความสั้นๆ ว่าคลิปล้มเพราะอะไร (App อ่านไปใส่ clip_ready.error)
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    def plan_window(self, annotations):
        """ช่วงเวลาของคลิป: จากต้นข้อผิดแรก-PAD ถึงท้ายข้อผิดสุดท้าย+PAD (ยาวไม่ต่ำกว่า CLIP_MIN_S)"""
        t0 = min(a["start_s"] for a in annotations) - CLIP_PAD_S
        t1 = max(a["end_s"] for a in annotations) + CLIP_PAD_S
        if t1 - t0 > CLIP_MAX_REAL_S:
            # ผิดยาวเกิน: เก็บเฉพาะรอบจุดหยุดภาพ (จุดผิดชัดสุดของ MAX_FREEZES ข้อแรกตามเวลา) ที่คลิปจะหยุดให้อ่านอยู่แล้ว
            peaks = sorted(a.get("peak_s", (a["start_s"] + a["end_s"]) / 2) for a in annotations)[:MAX_FREEZES]
            t0, t1 = min(peaks) - CLIP_PAD_S, max(peaks) + CLIP_PAD_S
            if t1 - t0 > CLIP_MAX_REAL_S:
                t0, t1 = peaks[0] - CLIP_MAX_REAL_S / 2, peaks[0] + CLIP_MAX_REAL_S / 2
        if t1 - t0 < CLIP_MIN_S:
            mid = (t0 + t1) / 2
            t0, t1 = mid - CLIP_MIN_S / 2, mid + CLIP_MIN_S / 2
        return t0, t1

    def save_async(self, rep_id: int, annotations: list, fps: float = 30.0, on_done=None, tag: str = "") -> str | None:
        """คืนพาธไฟล์ที่จะได้ (ไฟล์พร้อมเมื่อ on_done(path, duration_s) ถูกเรียก) หรือ None ถ้าไม่มีข้อผิด"""
        if not annotations:
            return None
        t0, t1 = self.plan_window(annotations)
        entries = self.ring.window(t0, t1)              # snapshot ทันที ก่อนที่ ring จะถูกทับ
        name = f"rep{rep_id:03d}_{'-'.join(str(a['check_id']) for a in annotations)}{tag}.mp4"
        path = str(self.out_dir / name)
        self._q.put((path, entries, annotations, rep_id, on_done, self.ring.size, self.burn_text))
        return path

    def _run(self):
        while True:
            path, entries, annotations, rep_id, on_done, size, *rest = self._q.get()
            burn_text = rest[0] if rest else True
            n = 0
            try:
                if entries:
                    h, w = _decode(entries[0][1], size).shape[:2]
                    n = write_mp4(path, iter_clip_frames(entries, annotations, rep_id, (w, h), burn_text), OUT_FPS, (w, h))
                    if n:                               # ไฟล์ข้อความคู่กับคลิป: <ชื่อคลิป>.captions.json (เขียนไม่ได้ต้องไม่ทำให้คลิปเสีย)
                        try:
                            cap = build_captions(entries, annotations, rep_id, (w, h))
                            cap["text_burned_in"] = bool(burn_text)
                            cap_path = Path(path).with_suffix(".captions.json")
                            cap_path.write_text(json.dumps(cap, ensure_ascii=False, indent=1), encoding="utf-8")
                            self.captions[rep_id] = str(cap_path)
                        except Exception as exc:        # noqa: BLE001
                            print(f"[clip] captions error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
            except Exception as exc:                    # noqa: BLE001
                print(f"[clip] error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
                self.errors[rep_id] = f"{type(exc).__name__}: {exc}"[:120]
            if not n and rep_id not in self.errors:
                self.errors[rep_id] = "ไม่มีเฟรมให้สร้างคลิป" if not entries else "เขียนไฟล์วิดีโอไม่สำเร็จ"
            try:
                if on_done:
                    on_done(path if n else None, round(n / OUT_FPS, 2) if n else None)
            except Exception as exc:                    # noqa: BLE001  — on_done พัง (เช่น เขียน index.json ไม่ได้) ต้องไม่ฆ่าเธรด
                print(f"[clip] on_done error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
            finally:
                self._q.task_done()                      # เรียกเสมอ ไม่งั้น wait() ค้างตอนปิดโปรแกรม

    def abandon(self, reason: str = "ปิดโปรแกรมก่อนสร้างคลิปเสร็จ") -> int:
        """ยกเลิกคลิปที่ยังไม่เริ่มสร้าง (ตอนปิดโปรแกรมเกินเวลารอ): เรียก on_done(None, None) ให้ทุกอัน เพื่อให้เกมได้ clip_ready status=failed
        ไม่ใช่เงียบ; คืนจำนวนที่ยกเลิก (อันที่กำลังสร้างอยู่ไม่แตะ)"""
        n = 0
        while True:
            try:
                path, entries, annotations, rep_id, on_done, *_ = self._q.get_nowait()
            except queue.Empty:
                return n
            n += 1
            self.errors[rep_id] = reason
            try:
                if on_done:
                    on_done(None, None)
            except Exception as exc:                    # noqa: BLE001
                print(f"[clip] on_done error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
            finally:
                self._q.task_done()

    def pending(self) -> int:
        """จำนวนคลิปที่ยังค้างคิว/กำลังสร้าง"""
        return self._q.unfinished_tasks

    def wait(self, timeout: float = 120.0):
        """รอคลิปที่ค้างคิวให้เสร็จ แต่ไม่เกิน timeout วินาที (กันโปรแกรมปิดไม่ลง) คืน True ถ้าเสร็จหมด"""
        import time
        end = time.monotonic() + timeout
        while self._q.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.05)
        return not self._q.unfinished_tasks
