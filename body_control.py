"""body_control.py — ใช้ร่างกายแทนเมาส์/จอยตอนอยู่หน้าเมนู (ไม่ต้องแตะจอ ไม่ติดอุปกรณ์)

ดีไซน์ (เลือกแบบ "เมาส์" เพราะเมนูเกมเป็นปุ่มบนจอ):
- ยกมือข้างใดข้างหนึ่งเหนือไหล่ → นิ้วชี้ (ถ้าไม่เห็นใช้ข้อมือ) กลายเป็นเคอร์เซอร์
  ตำแหน่งคิดเทียบ "ไหล่ของผู้เล่น" และหน่วยเป็น "ความกว้างไหล่" → ใช้ได้ทุกระยะยืน ไม่ผูกกับพิกัดภาพ
- กดปุ่ม = ชี้ค้างบนปุ่ม DWELL_S วินาที (มีวงแหวนความคืบหน้า) ไม่ต้องใช้ท่ากำมือ/จีบนิ้วที่โมเดลท่าทางมองไม่เห็น
- ท่าสัญญาณ (ค้าง GESTURE_HOLD_S): กางแขนสองข้าง (T) = "start" (เริ่ม/Calibrate), ยกสองมือเหนือศีรษะชิดกัน = "pause"
- ใช้งานเฉพาะในหน้าเมนู/ก่อนเริ่ม ระหว่างสควอชแอปไม่ต้องเรียก pointer (กันมือขึ้นลงตอนย่อไปโดนปุ่ม)

ค่าตั้งต้นทั้งหมดต้องปรับกับคนจริง/กล้องจริง
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# --- ค่าตั้งต้น (ปรับจากการทดลองจริง) ---
MIRROR = True            # ภาพเหมือนกระจก: ยกมือขวา เคอร์เซอร์ไปทางขวาของจอ
ACTIVATE_ABOVE_SH = 0.20  # ข้อมือต้องสูงกว่าไหล่เท่านี้ (หน่วยความกว้างไหล่) ถึงเริ่มใช้เป็นเคอร์เซอร์
RELEASE_BELOW_SH = -0.60  # ลดมือต่ำกว่านี้ (เทียบไหล่) ถึงเลิกใช้ (hysteresis ให้เอื้อมไปปุ่มล่างได้)
REACH_X = 1.6            # ครึ่งความกว้างของพื้นที่ขยับมือ (ความกว้างไหล่) ซ้าย/ขวาจากกลางไหล่
REACH_UP = 1.8           # ขอบบนของพื้นที่ (ความกว้างไหล่เหนือไหล่)
REACH_DOWN = -0.6        # ขอบล่าง
SMOOTH_TAU_S = 0.08      # ค่าคงที่เวลาของตัวกรองกันสั่น (ยิ่งมากยิ่งนิ่งแต่หน่วง; ≈ alpha 0.35 ที่ 30 fps) ไม่ผูกกับ fps
LOST_S = 0.2             # ไม่เห็นตัวนานกี่วินาทีถึงถือว่าเคอร์เซอร์หาย
DWELL_S = 1.2            # ชี้ค้างบนปุ่มกี่วินาทีถึงกด
DWELL_MARGIN = 0.02      # ขอบเผื่อรอบปุ่ม (สัดส่วนจอ) กันเคอร์เซอร์สั่นหลุดปุ่ม
GESTURE_HOLD_S = 1.0     # ค้างท่าสัญญาณนานเท่านี้ถึงนับ
VIS_MIN = 0.5

NOSE = 0
L_SH, R_SH = 11, 12
L_WR, R_WR = 15, 16
L_IDX, R_IDX = 19, 20


@dataclass
class Pointer:
    active: bool = False
    x: float = 0.5       # 0-1 บนจอ (ซ้าย→ขวา)
    y: float = 0.5       # 0-1 บนจอ (บน→ล่าง)
    hand: str = ""       # "L" / "R" (มือของผู้เล่น)


class BodyControl:
    def __init__(self, mirror: bool = MIRROR):
        self.mirror = mirror
        self.pointer = Pointer()
        self._hand = None            # "L"/"R" ที่ใช้อยู่ (ล็อกจนกว่าจะปล่อย)
        self._lost_since = None
        self._t = 0.0
        self._prev_t = None
        self._sx = self._sy = None
        self._hold = {"start": None, "pause": None}   # เวลาที่เริ่มค้าง
        self._fired = {"start": False, "pause": False}
        self.gesture_progress = {"start": 0.0, "pause": 0.0}

    # ----- ตัวช่วย -----
    @staticmethod
    def _ok(vis, *ids):
        return all(vis[i] >= VIS_MIN for i in ids)

    def _scale_center(self, lm, vis, aspect):
        if not self._ok(vis, L_SH, R_SH):
            return None
        a = np.array([lm[L_SH][0] * aspect, lm[L_SH][1]])
        b = np.array([lm[R_SH][0] * aspect, lm[R_SH][1]])
        sw = float(np.linalg.norm(a - b))
        if sw < 1e-3:
            return None
        return sw, (a + b) / 2

    def _hand_point(self, lm, vis, side, aspect):
        wr, idx = (L_WR, L_IDX) if side == "L" else (R_WR, R_IDX)
        i = idx if vis[idx] >= VIS_MIN else (wr if vis[wr] >= VIS_MIN else None)
        if i is None:
            return None
        return np.array([lm[i][0] * aspect, lm[i][1]])

    # ----- เคอร์เซอร์ -----
    def _update_pointer(self, lm, vis, aspect):
        sc = self._scale_center(lm, vis, aspect)
        if sc is None:
            return self._lose()
        sw, center = sc
        up = {}
        pts = {}
        for side in ("L", "R"):
            p = self._hand_point(lm, vis, side, aspect)
            if p is not None:
                pts[side] = p
                up[side] = (center[1] - p[1]) / sw      # สูงกว่าไหลกี่ความกว้างไหล่
        if self._hand and self._hand in up and up[self._hand] > RELEASE_BELOW_SH:
            side = self._hand                              # ใช้มือเดิมต่อ (sticky)
        else:
            self._hand = None
            cands = {s: u for s, u in up.items() if u >= ACTIVATE_ABOVE_SH}
            if not cands:
                return self._lose()
            side = max(cands, key=cands.get)               # เลือกมือที่ยกสูงสุด
            self._hand = side
        p = pts[side]
        dx = (p[0] - center[0]) / sw
        dx = -dx if self.mirror else dx
        x = 0.5 + dx / (2 * REACH_X)
        y = 1.0 - (up[side] - REACH_DOWN) / (REACH_UP - REACH_DOWN)
        x, y = float(np.clip(x, 0, 1)), float(np.clip(y, 0, 1))
        if self._sx is None:
            self._sx, self._sy = x, y
        else:
            dt = 0.033 if self._prev_t is None else max(0.0, min(self._t - self._prev_t, 0.25))
            a = 1.0 - math.exp(-dt / SMOOTH_TAU_S)
            self._sx += a * (x - self._sx)
            self._sy += a * (y - self._sy)
        self._lost_since = None
        # "L"/"R" หมายถึงมือของผู้เล่นเอง
        self.pointer = Pointer(True, self._sx, self._sy, side)

    def _lose(self):
        if self._lost_since is None:
            self._lost_since = self._t
        if self._t - self._lost_since >= LOST_S or self._hand is None:
            self.pointer = Pointer(False, self.pointer.x, self.pointer.y, "")
            self._hand, self._sx, self._sy = None, None, None

    # ----- ท่าสัญญาณ -----
    def _pose_flags(self, lm, vis, aspect):
        flags = {"start": False, "pause": False}
        sc = self._scale_center(lm, vis, aspect)
        if sc is None or not self._ok(vis, L_WR, R_WR):
            return flags
        sw, c = sc
        lw = np.array([lm[L_WR][0] * aspect, lm[L_WR][1]])
        rw = np.array([lm[R_WR][0] * aspect, lm[R_WR][1]])
        lsh = np.array([lm[L_SH][0] * aspect, lm[L_SH][1]])
        rsh = np.array([lm[R_SH][0] * aspect, lm[R_SH][1]])
        # T: ข้อมือสองข้างอยู่ระดับไหล่ และห่างกลางตัวเกิน 1.4 ความกว้างไหล่ คนละฝั่งกัน
        level = abs(lw[1] - lsh[1]) < 0.35 * sw and abs(rw[1] - rsh[1]) < 0.35 * sw
        wide = abs(lw[0] - c[0]) > 1.4 * sw and abs(rw[0] - c[0]) > 1.4 * sw and (lw[0] - c[0]) * (rw[0] - c[0]) < 0
        flags["start"] = bool(level and wide)
        # ยกสองมือเหนือศีรษะชิดกัน: ข้อมืออยู่สูงกว่าไหล่ > 1.0 ความกว้างไหล่ และห่างกัน < 0.9
        high = (c[1] - lw[1]) > 1.0 * sw and (c[1] - rw[1]) > 1.0 * sw
        close = abs(lw[0] - rw[0]) < 0.9 * sw
        flags["pause"] = bool(high and close)
        return flags

    def _update_gestures(self, flags, t):
        fired = None
        for g, on in flags.items():
            if on:
                if self._hold[g] is None:
                    self._hold[g] = t
                prog = min(1.0, (t - self._hold[g]) / GESTURE_HOLD_S)
                self.gesture_progress[g] = prog
                if prog >= 1.0 and not self._fired[g]:
                    self._fired[g] = True              # ยิงครั้งเดียว ต้องปล่อยท่าก่อนถึงจะยิงใหม่
                    fired = fired or g
            else:
                self._hold[g], self._fired[g] = None, False
                self.gesture_progress[g] = 0.0
        return fired

    # ----- เรียกทุกเฟรม -----
    def update(self, lm, vis, t: float, aspect: float = 16 / 9) -> dict:
        """lm: (33,2) พิกัดภาพ 0-1 หรือ None, vis: (33,) หรือ None, aspect = กว้าง/สูงของภาพ"""
        self._t = t
        if lm is None or vis is None:
            self._lose()
            flags = {"start": False, "pause": False}
        else:
            self._update_pointer(lm, vis, aspect)
            flags = self._pose_flags(lm, vis, aspect)
        gesture = self._update_gestures(flags, t)
        self._prev_t = t
        p = self.pointer
        return {"pointer": {"active": p.active, "x": round(p.x, 4), "y": round(p.y, 4), "hand": p.hand},
                "gesture": gesture, "gesture_progress": dict(self.gesture_progress)}


# ---------------------------------------------------------------------------
# เมนู: ปุ่ม + ชี้ค้างเพื่อกด
# ---------------------------------------------------------------------------
@dataclass
class Button:
    id: str
    label: str
    x: float      # มุมซ้ายบน (สัดส่วนจอ 0-1)
    y: float
    w: float
    h: float

    def contains(self, px, py, margin=0.0):
        return (self.x - margin) <= px <= (self.x + self.w + margin) and \
               (self.y - margin) <= py <= (self.y + self.h + margin)


class Menu:
    def __init__(self, buttons: list[Button]):
        self.buttons = buttons
        self.hover: str | None = None
        self._since = 0.0
        self.progress = 0.0
        self._locked = False      # คลิกแล้วต้องออกจากปุ่มก่อนถึงกดซ้ำได้

    def update(self, pointer: dict, t: float):
        """คืน id ของปุ่มที่ถูกกด (ครั้งเดียว) หรือ None"""
        if not pointer["active"]:
            self.hover, self.progress, self._locked = None, 0.0, False
            return None
        px, py = pointer["x"], pointer["y"]
        hit = next((b for b in self.buttons
                    if b.contains(px, py, DWELL_MARGIN if b.id == self.hover else 0.0)), None)
        hid = hit.id if hit else None
        if hid != self.hover:
            self.hover, self._since, self.progress, self._locked = hid, t, 0.0, False
            return None
        if hid is None or self._locked:
            return None
        self.progress = min(1.0, (t - self._since) / DWELL_S)
        if self.progress >= 1.0:
            self._locked = True
            return hid
        return None


def draw_overlay(frame, ctrl_out: dict, menu: Menu | None = None):
    """วาดเมนู + เคอร์เซอร์ลงภาพ (สำหรับเดโม/ทดสอบ; เกมจริงให้ Unity วาดเอง)"""
    import cv2
    h, w = frame.shape[:2]
    if menu:
        for b in menu.buttons:
            x0, y0, x1, y1 = int(b.x * w), int(b.y * h), int((b.x + b.w) * w), int((b.y + b.h) * h)
            hot = menu.hover == b.id
            cv2.rectangle(frame, (x0, y0), (x1, y1), (0, 200, 255) if hot else (200, 200, 200), 3 if hot else 2)
            if hot:
                cv2.rectangle(frame, (x0, y1 - 8), (x0 + int((x1 - x0) * menu.progress), y1), (0, 255, 0), -1)
            cv2.putText(frame, b.id, (x0 + 10, (y0 + y1) // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    p = ctrl_out["pointer"]
    if p["active"]:
        cv2.circle(frame, (int(p["x"] * w), int(p["y"] * h)), 14, (0, 0, 255), -1)
        cv2.circle(frame, (int(p["x"] * w), int(p["y"] * h)), 18, (255, 255, 255), 2)
    for g, v in ctrl_out["gesture_progress"].items():
        if v > 0:
            cv2.putText(frame, f"{g}: {int(v * 100)}%", (10, 30 if g == "start" else 60),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
    return frame
