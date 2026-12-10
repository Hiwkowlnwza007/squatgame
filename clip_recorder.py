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

RING_SECONDS = 15.0      # เก็บย้อนหลังต้อง >= MAX_REP_S (12 วิ ในเกณฑ์) + เผื่อก่อน/หลังรอบ — เดิม 8 วิ ตัดต้นรอบที่ยาวทิ้ง (ค่าตั้งต้น; JPEG 480px ~11 MB)
RING_SHORT_SIDE = 480    # ด้านสั้นของภาพที่เก็บ/ในคลิป (ภาพแนวตั้งหรือแนวนอนก็ได้)
JPEG_QUALITY = 75
CLIP_PAD_S = 0.7         # เผื่อก่อน/หลังช่วงที่ผิด (เฉพาะทางเก่าที่ไม่ได้ส่งช่วงของรอบมา)
CLIP_MIN_S = 2.0         # คลิปสั้นสุด
CLIP_MAX_REAL_S = 4.0    # (ทางเก่า: เรียก plan_window โดยไม่ส่ง rep_span) ช่วงจริงสูงสุดต่อคลิป — ทางปกติของเกมตัดทั้งรอบ ดู CLIP_MAX_OUT_S
CLIP_REP_PAD_S = 0.6     # คลิปทั้งรอบ: เผื่อก่อนเริ่มย่อ (ให้เห็นท่ายืนก่อนลง) (ค่าตั้งต้น)
SHUTDOWN_JOIN_S = 0.3     # หลังยกเลิก/ฆ่า ffmpeg รอเธรดตัดคลิปปิดงานไม่เกินเท่านี้ (เวลาปิดรวม = quit_wait + ค่านี้ ต้องน้อยกว่า WaitForExit 1.5 วิของ Unity)
CLIP_TAIL_S = 0.4        # คลิปทั้งรอบ: เผื่อหลังยืนสุด
CLIP_MAX_OUT_S = 15.0    # ความยาวไฟล์คลิปสูงสุด (วินาทีของวิดีโอ): เกินแล้วเร่งช่วงปกติ/ลดสโลว์/ลดเวลาหยุดภาพตามลำดับ
NORMAL_SPEED = 1.0       # ช่วงที่ไม่ผิดเล่นความเร็วจริง (สโลว์/หยุดภาพเฉพาะช่วงผิด)
NORMAL_SPEED_MAX = 3.0   # เร่งช่วงปกติได้สูงสุดเท่านี้ก่อนจะไปลดสโลว์ (ตอนรอบยาวมากจนเกิน CLIP_MAX_OUT_S)
HOLD_MIN_S = 0.6         # ลดเวลาหยุดภาพได้ถึงเท่านี้ (ถ้ายังเกิน)
BAR_H = 10               # แถบเวลาใต้ภาพ (px)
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


class _Plan:
    """ความเร็วเล่นของคลิป: ช่วงที่ไม่ผิด = normal (ความเร็วจริง), ช่วงผิด = slow, จุดหยุดภาพ hold วินาที
    คำนวณให้ความยาวไฟล์ไม่เกิน CLIP_MAX_OUT_S"""

    def __init__(self, spans, normal, slow, hold):
        self.spans, self.normal, self.slow, self.hold = spans, normal, slow, hold

    def speed(self, ts):
        return self.slow if self.in_slow(ts) else self.normal

    def in_slow(self, ts):
        return any(s0 <= ts <= s1 for s0, s1 in self.spans)


def _freezes(annotations, t_first, t_last):
    return sorted(((float(np.clip(a.get("peak_s", (a["start_s"] + a["end_s"]) / 2), t_first, t_last)),
                    a["check_id"], a) for a in annotations), key=lambda x: (x[0], x[1]))[:MAX_FREEZES]


def _make_plan(annotations, t_first, t_last, n_freeze):
    spans = []
    for a in sorted(annotations, key=lambda a: a["start_s"]):
        s0, s1 = max(t_first, a["start_s"] - HILITE_PAD_S), min(t_last, a["end_s"] + HILITE_PAD_S)
        if s1 <= s0:
            continue
        if spans and s0 <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], s1))
        else:
            spans.append((s0, s1))
    slow_real = sum(e - b for b, e in spans)
    norm_real = max(t_last - t_first - slow_real, 0.0)
    vn, vs, hold = NORMAL_SPEED, SLOW, HOLD_S

    def total():
        return norm_real / vn + slow_real / vs + n_freeze * hold
    if total() > CLIP_MAX_OUT_S:                         # 1) เร่งช่วงปกติ
        room = CLIP_MAX_OUT_S - slow_real / vs - n_freeze * hold
        vn = min(NORMAL_SPEED_MAX, norm_real / room) if room > 0.5 else NORMAL_SPEED_MAX
        vn = max(vn, NORMAL_SPEED)
    if total() > CLIP_MAX_OUT_S:                         # 2) ลดสโลว์ (เล่นเร็วขึ้นในช่วงผิด) ไม่เกินความเร็วจริง
        room = CLIP_MAX_OUT_S - norm_real / vn - n_freeze * hold
        vs = min(NORMAL_SPEED, slow_real / room) if room > 0.5 else NORMAL_SPEED
        vs = max(vs, SLOW)
    if total() > CLIP_MAX_OUT_S:                         # 3) ลดเวลาหยุดภาพ
        hold = max(HOLD_MIN_S, (CLIP_MAX_OUT_S - norm_real / vn - slow_real / vs) / max(n_freeze, 1))
    if total() > CLIP_MAX_OUT_S + 1e-6:                  # 4) ทางสุดท้าย: เร่งทั้งคลิปให้พอดี (รอบยาวผิดปกติ)
        k = total() / CLIP_MAX_OUT_S
        vn, vs = vn * k, vs * k
    return _Plan(spans, vn, vs, hold)


def _timeline(t_first, t_last, freezes, plan):
    """ลำดับเฟรมของคลิป: yield (ts, frozen_ann) ต่อ 1 เฟรมที่เขียนจริง (frozen_ann=None = เล่นต่อ)
    ช่วงที่ไม่ผิดเดินตามความเร็วจริง ช่วงผิดสโลว์ (plan) — ใช้ร่วมกันระหว่างตอนวาดคลิปกับตอนทำไฟล์ข้อความ (captions)
    เพื่อให้เวลาตรงกับเฟรมในวิดีโอเสมอ"""
    ts, done = t_first, set()
    hold_n = int(round(plan.hold * OUT_FPS))
    while ts <= t_last + 1e-9:
        for k, (p, _cid, a) in enumerate(freezes):
            if k not in done and p <= ts:
                done.add(k)
                for _ in range(hold_n):
                    yield p, a
        yield ts, None
        ts += plan.speed(ts) / OUT_FPS
    for k, (p, _cid, a) in enumerate(freezes):   # จุดหยุดที่ยังไม่ถึง (กันตกหล่น)
        if k not in done:
            for _ in range(hold_n):
                yield p, a


def _strip_layout(annotations, w, burn_text):
    """แถบข้อความ "ใต้ภาพกล้อง" (ไม่ทับตัวคน/เท้า): คืน (strip_h, fonts, max_lines) — burn_text=False → ไม่มีแถบข้อความ (0)"""
    if not burn_text:
        return 0, None, 0
    cap_size = int(min(30, max(18, w / 20)))
    f_cap, f_lab, f_title = _font(cap_size), _font(max(16, cap_size - 2)), _font(cap_size + 2)
    n_max = 1
    for a in annotations:
        for rows in _strip_rows(a, True):
            n_max = max(n_max, sum(len(_wrap(t, f_cap, w - 24)) for t, _c in rows))
    line_h = int(f_cap.size * 1.35)
    head_h = int(f_title.size * 1.5)
    return (BAR_H + head_h + line_h * n_max + 12 + 1) // 2 * 2, (f_cap, f_lab, f_title), n_max      # สูงเลขคู่ (yuv420p)


def _strip_rows(a, is_act):
    """ข้อความ 3 บรรทัดของข้อที่แสดง: [rows_when_active, rows_when_not]"""
    act = [(f"ข้อ {a['check_id']} {a['name']}: {a['what_wrong']}", RED)]
    if a.get("detail"):
        act.append((a["detail"], (0, 220, 255)))
    act.append((f"แก้: {a['how_to_fix']}", WHITE))
    idle = [(f"(ข้อ {a['check_id']} {a['name']})", GREY), (f"แก้: {a['how_to_fix']}", GREY)]
    return (act, idle)


def build_captions(entries, annotations, rep_id, size, fps=None, strip_h=0):
    """ข้อความที่คลิปต้องโชว์ เป็น "ข้อมูล" แยกจากภาพ (ให้ Unity วาดเองด้วยฟอนต์/ตำแหน่งของเกม ไม่ต้องใช้ข้อความที่ฝังในวิดีโอ)
    เวลาทั้งหมดเป็นวินาทีของ "ไฟล์วิดีโอ" (หลังสโลว์/หยุดภาพแล้ว) ไม่ใช่เวลาจริงตอนเล่น"""
    fps = fps or OUT_FPS
    if not entries:
        return None
    t_first, t_last = float(entries[0][0]), float(entries[-1][0])
    freezes = _freezes(annotations, t_first, t_last)
    plan = _make_plan(annotations, t_first, t_last, len(freezes))
    n = 0
    first, last, fz = {}, {}, {}
    for ts, fa in _timeline(t_first, t_last, freezes, plan):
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
    full_h = int(size[1]) + int(strip_h)                 # ความสูงไฟล์วิดีโอ = ภาพกล้อง + แถบข้อความใต้ภาพ (ถ้าฝังข้อความ)
    return {"rep_id": rep_id, "width": int(size[0]), "height": full_h, "image_height": int(size[1]), "strip_height": int(strip_h),
            "orientation": "portrait" if full_h > size[0] else "landscape", "fps": fps, "duration_s": round(n / fps, 3),
            "slow_factor": round(plan.slow, 3), "normal_speed": round(plan.normal, 3), "hold_s": round(plan.hold, 3),
            "captions": caps}


def _pick_source(times, ts):
    """เฟรมจริงที่ใช้ที่เวลา ts (ไม่ผสมสองเฟรม: การผสมที่สโลว์ 0.4 ทำให้ตัวคนเป็นภาพซ้อน "แยกร่าง" เมื่อกล้องจับได้แค่ ~10-20 fps;
    ภาพจึงกระตุกเล็กน้อยแต่คมและโครงกระดูกตรงกับตัวคน) คืน (j, i0, i1) — ใช้ร่วมกันระหว่างวาดคลิปกับ build_skeleton ให้ตรงกันเป๊ะ"""
    i1 = int(np.clip(np.searchsorted(times, ts, side="right"), 1, max(len(times) - 1, 1)))
    i0 = max(i1 - 1, 0)
    i1 = min(i1, len(times) - 1)
    k = float(np.clip((ts - times[i0]) / max(times[i1] - times[i0], 1e-6), 0, 1)) if i1 != i0 else 0.0
    return (i1 if k >= 0.5 else i0), i0, i1


def build_skeleton(entries, annotations, rep_id, size, strip_h=0, fps=None):
    """โครงกระดูก MediaPipe ของคลิปเป็น "ข้อมูล" (ให้ Unity วาดเองทับวิดีโอได้) — ใช้ไทม์ไลน์เดียวกับคลิปเป๊ะ
    frames = เฟรมจริงที่ไม่ซ้ำ (x,y = พิกัด 0-1 ของ "ภาพกล้อง" ไม่รวมแถบข้อความ, v = visibility 0-1; None = ไม่เห็นตัว)
    timeline[k] = ดัชนีใน frames ที่ต้องโชว์ที่เฟรมวิดีโอที่ k (เวลา = k/fps) — ช่วงสโลว์/หยุดภาพจึงชี้เฟรมเดิมซ้ำ"""
    fps = fps or OUT_FPS
    if not entries:
        return None
    times = np.array([e[0] for e in entries])
    t_first, t_last = float(times[0]), float(times[-1])
    freezes = _freezes(annotations, t_first, t_last)
    plan = _make_plan(annotations, t_first, t_last, len(freezes))
    used, other, timeline = {}, {}, []
    for ts, _fa in _timeline(t_first, t_last, freezes, plan):
        j, i0, i1 = _pick_source(times, ts)
        if j not in used:
            used[j] = len(used)
            other[j] = i0 if j == i1 else i1              # เฟรมข้างเคียง ใช้แทน visibility เมื่อเฟรมนี้ไม่มี (เหมือนตอนวาดคลิป)
        timeline.append(used[j])
    frames = []
    for j in sorted(used, key=used.get):
        lm, vis = entries[j][2], entries[j][3]
        if lm is None:                                    # คลิปไม่วาดโครงที่เฟรมนี้เช่นกัน
            frames.append(None)
            continue
        v = vis if vis is not None else entries[other[j]][3]
        frames.append([[round(float(lm[i][0]), 4), round(float(lm[i][1]), 4),
                        1.0 if v is None else round(float(v[i]), 3)] for i in range(len(lm))])   # ไม่มี visibility = ถือว่าเห็น (ตรงกับ draw_skeleton ที่วาดเมื่อ vis=None)
    return {"rep_id": rep_id, "fps": fps, "duration_s": round(len(timeline) / fps, 3),
            "width": int(size[0]), "image_height": int(size[1]), "strip_height": int(strip_h),
            "coords": "x,y = 0-1 ของภาพกล้อง (ซ้าย→ขวา, บน→ล่าง, ไม่รวมแถบข้อความใต้ภาพ); ภาพเดียวกับในวิดีโอ (หลังหมุน/พลิกแล้ว)",
            "landmark_set": "MediaPipe Pose 33 จุด (index 0-32)", "links": [list(p) for p in BODY_LINKS],
            "body_points": list(BODY_POINTS), "visible_min": 0.5,
            "frames": frames, "timeline": timeline}


def iter_clip_frames(entries, annotations, rep_id, size=None, burn_text=True, burn_skeleton=True):
    """สร้างเฟรมของคลิป (generator) — ทั้งรอบ (ก่อนย่อ → ยืนสุด):
    - ช่วงที่ไม่ผิดเล่นความเร็วจริง; ช่วงผิดสโลว์ (SLOW เท่า แสดงเฟรมจริงซ้ำ ไม่ผสมเฟรม ไม่ให้เกิดภาพซ้อน)
    - หยุดภาพ HOLD_S วินาทีที่จุดผิดชัดสุด (สูงสุด MAX_FREEZES จุด) พร้อมสปอตไลต์วงแดงเต้นๆ ที่จุดผิด
    - ข้อความ (ผิดอะไร / ตัวเลข / แก้ยังไง) อยู่ในแถบ "ใต้ภาพกล้อง" ไม่ทับตัวคน/เท้า (ไม่ฝังข้อความ = ไม่มีแถบ แถบเวลาวางทับขอบล่างบางๆ)
    ความสูงของเฟรมที่ได้ = ภาพกล้อง + แถบ (ดู strip_height)"""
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
    strip_h, fonts, _n = _strip_layout(annotations, w, burn_text)
    if fonts is None:
        cap_size = int(min(30, max(18, w / 20)))
        f_cap, f_lab, f_title = _font(cap_size), _font(max(16, cap_size - 2)), _font(cap_size + 2)
    else:
        f_cap, f_lab, f_title = fonts
    line_h = int(f_cap.size * 1.35)
    head_h = int(f_title.size * 1.5)
    t_first, t_last = float(times[0]), float(times[-1])
    span_total = max(t_last - t_first, 1e-6)
    strip_cache: dict = {}                            # ข้อความในแถบเปลี่ยนไม่บ่อย → วาดด้วย PIL แค่ตอนเปลี่ยน (เร็วขึ้นมาก)

    def text_strip(shown, is_act, frozen, badge_slow):
        key = (id(shown), is_act, frozen, badge_slow)
        if key not in strip_cache:
            if len(strip_cache) > 40:
                strip_cache.clear()
            st = np.full((strip_h - BAR_H, w, 3), (24, 24, 24), np.uint8)
            tx = _Texts()
            tx.add(f"ครั้งที่ {rep_id}", (12, 4), f_title, WHITE)
            badge = "หยุดภาพ" if frozen else (f"สโลว์ x{plan.slow:g}" if badge_slow else "ความเร็วปกติ")
            tx.add(badge, (w - f_cap.getlength(badge) - 14, 6), f_lab, (0, 220, 255) if frozen else (200, 200, 200))
            if shown is not None:
                rows = _strip_rows(shown, is_act)[0 if is_act else 1]
                lines = [(ln, col) for text, col in rows for ln in _wrap(text, f_cap, w - 24)]
                for j, (ln, col) in enumerate(lines):
                    tx.add(ln, (12, head_h + j * line_h), f_cap, col)
            tx.flush(st)
            strip_cache[key] = st
        return strip_cache[key]

    def sample(ts):
        j, i0, i1 = _pick_source(times, ts)
        img = img_at(j).copy()
        lm = lms[j]
        vis = viss[j] if viss[j] is not None else viss[i0 if j == i1 else i1]
        return img, lm, vis

    # จุดหยุดภาพ: เรียงตามเวลา เอาไม่เกิน MAX_FREEZES จุด
    freezes = _freezes(annotations, t_first, t_last)
    plan = _make_plan(annotations, t_first, t_last, len(freezes))

    def compose(ts, frozen_ann, anim):
        frozen = frozen_ann is not None
        img, lm, vis = sample(ts)
        act = [a for a in annotations if a["start_s"] - HILITE_PAD_S <= ts <= a["end_s"] + HILITE_PAD_S]
        focus = [frozen_ann] if frozen else []
        red = set()
        for a in act:
            red.update(CHECK_JOINTS.get(a["check_id"], ()))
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
        if burn_skeleton:                                 # False = Unity วาดเองจาก <คลิป>.skeleton.json (สปอตไลต์วงแดงยังอยู่)
            draw_skeleton(img, lm, vis, red)
        shown = (focus or act or [None])[0] or min(
            annotations, key=lambda a: min(abs(ts - a["start_s"]), abs(ts - a["end_s"])), default=None)
        # แถบเวลา (ช่วงแดง = ช่วงที่ผิด)
        if burn_text:
            canvas = np.empty((h + strip_h, w, 3), np.uint8)
            canvas[:h] = img
            bar = canvas[h:h + BAR_H]
            bar[:] = (40, 40, 40)
            by0, by1 = 0, BAR_H
        else:
            canvas, bar, by0, by1 = img, img, h - 8, h
        for a in annotations:
            x0 = int((a["start_s"] - t_first) / span_total * w)
            x1 = int((a["end_s"] - t_first) / span_total * w)
            cv2.rectangle(bar, (max(x0, 0), by0), (min(max(x1, x0 + 3), w), by1), RED, -1)
        xc = int((ts - t_first) / span_total * w)
        cv2.line(bar, (xc, by0), (xc, by1), WHITE, 2)
        if burn_text:
            canvas[h + BAR_H:] = text_strip(shown, bool(shown is not None and shown in act or frozen), frozen, plan.in_slow(ts))
        return canvas

    for anim, (ts, fa) in enumerate(_timeline(t_first, t_last, freezes, plan)):
        yield compose(ts, fa, anim)


def strip_height(annotations, w, burn_text=True):
    """ความสูงแถบข้อความใต้ภาพที่ iter_clip_frames จะต่อให้ (0 = ไม่ฝังข้อความ)"""
    return _strip_layout(annotations, w, burn_text)[0]


_ACTIVE: dict = {"proc": None, "stop": False}                          # ffmpeg ที่กำลังเขียนคลิปอยู่ (มีทีละตัว: เธรดตัดคลิปมีเธรดเดียว)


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
        if _ACTIVE.get("stop"):                          # กำลังปิดโปรแกรม (shutdown) — ห้ามเริ่ม ffmpeg ตัวใหม่ (กันค้างหลังถูกฆ่า)
            return 0
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        _ACTIVE["proc"] = p                              # ให้ ClipRecorder.shutdown() ฆ่าได้ตอนปิดโปรแกรม (Unity ฆ่าเราหลัง 3 วิ)
        for f in frames:
            if _ACTIVE.get("stop"):                      # shutdown สั่งหยุดระหว่างเขียน: ฆ่า ffmpeg ทิ้ง (ห้ามสลับ .part เป็นคลิปที่ขาดครึ่ง)
                p.kill()
                return 0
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
        if _ACTIVE.get("proc") is p:
            _ACTIVE["proc"] = None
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

    def __init__(self, ring: FrameRing, out_dir: str = "clips", burn_text: bool = True, burn_skeleton: bool = True):
        _ACTIVE["stop"] = False                          # recorder ใหม่ = เริ่มรอบใหม่ (shutdown ครั้งก่อนตั้งธงหยุดไว้)
        self.ring = ring
        self.burn_text = burn_text                      # False = ไม่ฝังข้อความในวิดีโอ (ให้ Unity วาดเองจากไฟล์ .captions.json)
        self.burn_skeleton = burn_skeleton              # False = ไม่วาดโครงกระดูกลงวิดีโอ (ให้ Unity วาดเองจากไฟล์ .skeleton.json) — ไฟล์ .skeleton.json เขียนเสมอทั้งสองโหมด
        # พาธเต็ม: เกมอาจเปิด Python จากโฟลเดอร์อื่น พาธแบบ relative ("clips\rep001.mp4") จะหาไฟล์ไม่เจอ
        self.out_dir = Path(out_dir).resolve()
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._q: queue.Queue = queue.Queue()
        self.shutting_down: str | None = None            # ตั้งตอน shutdown() ฆ่า ffmpeg: ใช้เป็นเหตุผลใน clip_ready.error ของคลิปที่ถูกตัด
        self.captions: dict = {}                        # rep_id -> พาธ .captions.json ที่เขียนสำเร็จจริง (เขียนไม่ได้ = ไม่มีคีย์)
        self.skeletons: dict = {}                       # rep_id -> พาธ .skeleton.json ที่เขียนสำเร็จจริง (เขียนไม่ได้ = ไม่มีคีย์)
        self.errors: dict = {}                          # rep_id -> ข้อความสั้นๆ ว่าคลิปล้มเพราะอะไร (App อ่านไปใส่ clip_ready.error)
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    def plan_window(self, annotations, rep_span=None):
        """ช่วงเวลา (จริง) ที่จะตัดมาทำคลิป
        - rep_span=(t_start, t_end) (ทางปกติของเกม): ทั้งรอบ = เริ่มย่อ-CLIP_REP_PAD_S ถึงยืนสุด+CLIP_TAIL_S (รวมช่วงที่ผิดด้วย)
          ความยาวไฟล์ถูกคุมที่ CLIP_MAX_OUT_S ตอนสร้างเฟรม (เร่งช่วงปกติ/ลดสโลว์) ไม่ใช่ตัดช่วงจริงทิ้ง
        - ไม่ส่ง rep_span (ทางเก่า): จากต้นข้อผิดแรก-PAD ถึงท้ายข้อผิดสุดท้าย+PAD ไม่เกิน CLIP_MAX_REAL_S"""
        if rep_span is not None:
            t0, t1 = float(rep_span[0]) - CLIP_REP_PAD_S, float(rep_span[1]) + CLIP_TAIL_S
            if annotations:
                t0 = min(t0, min(a["start_s"] for a in annotations) - HILITE_PAD_S)
                t1 = max(t1, max(a["end_s"] for a in annotations) + HILITE_PAD_S)
            return t0, t1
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

    def save_async(self, rep_id: int, annotations: list, fps: float = 30.0, on_done=None, tag: str = "", rep_span=None) -> str | None:
        """คืนพาธไฟล์ที่จะได้ (ไฟล์พร้อมเมื่อ on_done(path, duration_s) ถูกเรียก) หรือ None ถ้าไม่มีข้อผิด
        rep_span=(t_start_s, t_end_s) ของรอบ → คลิปคลุมทั้งรอบ (ไม่ส่ง = ทางเก่า เฉพาะช่วงที่ผิด)"""
        if not annotations:
            return None
        t0, t1 = self.plan_window(annotations, rep_span)
        entries = self.ring.window(t0, t1)              # snapshot ทันที ก่อนที่ ring จะถูกทับ
        name = f"rep{rep_id:03d}_{'-'.join(str(a['check_id']) for a in annotations)}{tag}.mp4"
        path = str(self.out_dir / name)
        self._q.put((path, entries, annotations, rep_id, on_done, self.ring.size, self.burn_text, self.burn_skeleton))
        return path

    def _run(self):
        while True:
            path, entries, annotations, rep_id, on_done, size, *rest = self._q.get()
            burn_text = rest[0] if rest else True
            burn_skel = rest[1] if len(rest) > 1 else True
            n = 0
            try:
                if entries:
                    h, w = _decode(entries[0][1], size).shape[:2]
                    sh = strip_height(annotations, w, burn_text)
                    n = write_mp4(path, iter_clip_frames(entries, annotations, rep_id, (w, h), burn_text, burn_skel), OUT_FPS, (w, h + sh))
                    if n:                               # ไฟล์ข้อความคู่กับคลิป: <ชื่อคลิป>.captions.json (เขียนไม่ได้ต้องไม่ทำให้คลิปเสีย)
                        try:
                            cap = build_captions(entries, annotations, rep_id, (w, h), strip_h=sh)
                            cap["text_burned_in"] = bool(burn_text)
                            cap_path = Path(path).with_suffix(".captions.json")
                            cap_path.write_text(json.dumps(cap, ensure_ascii=False, indent=1), encoding="utf-8")
                            self.captions[rep_id] = str(cap_path)
                        except Exception as exc:        # noqa: BLE001
                            print(f"[clip] captions error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
                        try:                            # โครงกระดูกเป็นข้อมูล: <ชื่อคลิป>.skeleton.json (เขียนไม่ได้ต้องไม่ทำให้คลิป/captions เสีย)
                            sk = build_skeleton(entries, annotations, rep_id, (w, h), strip_h=sh)
                            sk["skeleton_burned_in"] = bool(burn_skel)
                            sk_path = Path(path).with_suffix(".skeleton.json")
                            tmp_sk = sk_path.with_name(sk_path.name + ".part")          # เขียนไฟล์ชั่วคราวแล้ว replace: ปิดโปรแกรมกลางคันไม่เหลือ JSON ครึ่งไฟล์
                            tmp_sk.write_text(json.dumps(sk, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                            os.replace(tmp_sk, sk_path)
                            self.skeletons[rep_id] = str(sk_path)
                        except Exception as exc:        # noqa: BLE001
                            print(f"[clip] skeleton error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
            except Exception as exc:                    # noqa: BLE001
                print(f"[clip] error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
                self.errors[rep_id] = f"{type(exc).__name__}: {exc}"[:120]
            if not n and rep_id not in self.errors:
                self.errors[rep_id] = (self.shutting_down or "เขียนไฟล์วิดีโอไม่สำเร็จ") if entries else "ไม่มีเฟรมให้สร้างคลิป"
            try:
                if on_done:
                    on_done(path if n else None, round(n / OUT_FPS, 2) if n else None)
            except Exception as exc:                    # noqa: BLE001  — on_done พัง (เช่น เขียน index.json ไม่ได้) ต้องไม่ฆ่าเธรด
                print(f"[clip] on_done error rep {rep_id}: {exc}", file=sys.stderr, flush=True)
            finally:
                self._q.task_done()                      # เรียกเสมอ ไม่งั้น wait() ค้างตอนปิดโปรแกรม

    def abandon(self, reason: str = "ปิดโปรแกรมก่อนสร้างคลิปเสร็จ") -> int:
        """ยกเลิกคลิปที่ยังไม่เริ่มสร้าง (ตอนปิดโปรแกรมเกินเวลารอ): เรียก on_done(None, None) ให้ทุกอัน เพื่อให้เกมได้ clip_ready status=failed
        ไม่ใช่เงียบ; คืนจำนวนที่ยกเลิก (อันที่กำลังสร้างอยู่ไม่แตะ — ใช้ shutdown() ถ้าต้องการหยุดอันนั้นด้วย)"""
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

    def shutdown(self, wait_s: float = 2.0, reason: str = "ปิดโปรแกรมก่อนสร้างคลิปเสร็จ") -> dict:
        """ปิดโปรแกรมแบบมีเวลาจำกัด (Unity ฆ่าโปรเซสหลังปิดกล้อง ~3 วิ — ดู NOTES_FOR_UNITY N2):
        รอคลิปที่ค้างไม่เกิน wait_s → ที่เหลือยกเลิกทั้งคิว (clip_ready failed), ฆ่า ffmpeg ของคลิปที่กำลังเขียน
        (ไฟล์ .part ถูกลบโดย write_mp4) แล้วรอเธรดตัดคลิปปิดงานของมันอีกสั้นๆ; คืนสรุป {"finished","abandoned","killed"}"""
        import time
        if self.wait(wait_s):
            return {"finished": True, "abandoned": 0, "killed": False}
        self.shutting_down = reason                     # ตั้งก่อน abandon/kill: _run/write_mp4 เห็นแล้วไม่เริ่มงานใหม่ (กัน race)
        _ACTIVE["stop"] = True
        n = self.abandon(reason)
        proc = _ACTIVE.get("proc")
        killed = False
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                killed = True
            except OSError:
                pass
        end = time.monotonic() + SHUTDOWN_JOIN_S
        while self._q.unfinished_tasks and time.monotonic() < end:   # ให้เธรดตัดคลิปเรียก on_done ของอันที่ถูกฆ่าให้เสร็จ
            time.sleep(0.02)
        return {"finished": not self._q.unfinished_tasks, "abandoned": n, "killed": killed}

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
