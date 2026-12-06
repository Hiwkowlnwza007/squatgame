"""position_hint.py — เตือนตำแหน่งยืน: ผู้เล่นชิดขอบภาพ / เห็นไม่ครบทั้งตัว / ไกลเกิน / เท้าไม่ชัด
ใช้ภาพที่โมเดลเห็น (พิกัดภาพ 0-1 ของ MediaPipe) เท่านั้น ไม่ใช่ค่าตายตัวของท่าสควอช และ **ไม่หยุดเกม ไม่หักเลือด** — เป็นแค่คำแนะนำ

ทิศซ้าย-ขวาในข้อความคือทิศบน "หน้าจอแบบกระจก" ที่ผู้เล่นเห็น (เกมพลิกภาพเป็นกระจกตอนแสดง) ไม่ใช่ซ้าย-ขวาของกล้อง
คำแนะนำจะขึ้นเมื่อเงื่อนไขเกิดต่อเนื่องเกิน SHOW_AFTER_S และหายเมื่อปกติต่อเนื่องเกิน CLEAR_AFTER_S (กันกะพริบ)
ค่าเกณฑ์เป็นค่าตั้งต้นจากการทดลองกล้องเดียว ยังไม่ได้จูนกับกล้อง/ฉากอื่น"""
from __future__ import annotations

import numpy as np

# MediaPipe ids ของจุดที่ต้องอยู่ในภาพ
NOSE = 0
BODY = (0, 11, 12, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32)
FEET = (27, 28, 29, 30, 31, 32)

EDGE_X = 0.04            # จุดใดอยู่ห่างขอบซ้าย/ขวาไม่ถึงสัดส่วนนี้ของความกว้างภาพ = ชิดขอบ
EDGE_TOP = 0.03          # หัว (จมูก) สูงเกินนี้ = หัวชิดขอบบน
EDGE_BOTTOM = 0.03       # เท้าต่ำเกินนี้ (1 - ค่านี้) = เท้าชิดขอบล่าง (สอดคล้องกับ FOOT_EDGE_Y ในข้อ 7)
MIN_BODY_H = 0.40        # ความสูงหัว-เท้าในภาพเล็กกว่าสัดส่วนนี้ของความสูงภาพ = ไกลเกินไป
MIN_FEET_VIS = 0.5       # ความมั่นใจของเท้าต่ำกว่านี้ = เท้าไม่ชัด
SHOW_AFTER_S = 0.6       # เงื่อนไขต้องเกิดต่อเนื่องกี่วินาทีถึงเตือน
CLEAR_AFTER_S = 0.4      # ปกติต่อเนื่องกี่วินาทีถึงเลิกเตือน

MESSAGES = {
    "step_back": "ถอยหลังอีกนิด ให้เห็นทั้งตัว (หัวถึงเท้า)",
    "head_cut": "ถอยหลังอีกนิด ให้เห็นหัวครบ",
    "feet_cut": "ถอยหลังอีกนิด ให้เห็นเท้าครบ",
    "move_right": "ขยับไปทางขวาของจอ ตัวชิดขอบซ้ายภาพ",
    "move_left": "ขยับไปทางซ้ายของจอ ตัวชิดขอบขวาภาพ",
    "too_far": "เข้ามาใกล้กล้องอีกนิด ตัวเล็กเกินไป",
    "feet_unclear": "เท้าไม่ชัด: ขยับไปที่แสงสว่าง หรืออย่าให้เท้าถูกบัง/อยู่ในเงา",
}


def classify(lm, vis, check_size: bool = True, check_feet: bool = True) -> str | None:
    """คืนรหัสปัญหาของเฟรมนี้ (ยังไม่ผ่านตัวกรองเวลา) หรือ None ถ้าตำแหน่งปกติ
    lm = พิกัดภาพ (33,2) 0-1 ของเฟรมจากกล้อง (ยังไม่พลิกเป็นกระจก), vis = (33,)"""
    if lm is None or vis is None:
        return None
    xs_img = np.array([lm[i][0] for i in BODY], dtype=float)
    ys = np.array([lm[i][1] for i in BODY], dtype=float)
    if not (np.isfinite(xs_img).all() and np.isfinite(ys).all()):
        return None
    xs = 1.0 - xs_img                                   # พิกัดบนหน้าจอแบบกระจก
    head_cut = lm[NOSE][1] < EDGE_TOP
    feet_cut = max(lm[i][1] for i in FEET) > 1.0 - EDGE_BOTTOM
    left_cut = float(xs.min()) < EDGE_X                 # ชิดขอบซ้ายของจอ → ให้ขยับไปขวา
    right_cut = float(xs.max()) > 1.0 - EDGE_X
    if (head_cut and feet_cut) or (left_cut and right_cut):
        return "step_back"
    if head_cut:
        return "head_cut"
    if feet_cut:
        return "feet_cut"
    if left_cut:
        return "move_right"
    if right_cut:
        return "move_left"
    if check_size:
        top = float(lm[NOSE][1])
        bottom = max(float(lm[i][1]) for i in FEET)
        if bottom - top < MIN_BODY_H:
            return "too_far"
    if check_feet and min(float(vis[i]) for i in FEET) < MIN_FEET_VIS:
        return "feet_unclear"
    return None


class PositionHint:
    """ตัวกรองเวลาของ classify(): update() คืน (code, message) ที่ควรแสดงอยู่ตอนนี้ หรือ None"""

    def __init__(self):
        self.shown: str | None = None
        self._cand: str | None = None
        self._since: float | None = None
        self._ok_since: float | None = None

    def reset(self):
        self.__init__()

    def update(self, lm, vis, t: float, squatting: bool = False):
        """squatting=True (กำลังย่อ) → ไม่เตือนเรื่องตัวเล็ก/เท้าไม่ชัด (ตอนย่อสุดข้อนี้ผันผวนตามปกติ) เตือนเฉพาะชิดขอบ"""
        code = classify(lm, vis, check_size=not squatting, check_feet=not squatting)
        if code is None and squatting and self.shown in ("too_far", "feet_unclear"):
            return self.shown, MESSAGES[self.shown]        # ตอนย่อไม่ได้ตรวจสองข้อนี้ → คงข้อความเดิมไว้ ไม่ให้กะพริบทุกรอบ
        if code is None:
            self._cand, self._since = None, None
            if self.shown is not None:
                if self._ok_since is None:
                    self._ok_since = t
                if t - self._ok_since >= CLEAR_AFTER_S:
                    self.shown, self._ok_since = None, None
        else:
            self._ok_since = None
            if code != self._cand:
                self._cand, self._since = code, t
            if code == self.shown or (t - self._since) >= SHOW_AFTER_S:
                self.shown = code
        return None if self.shown is None else (self.shown, MESSAGES[self.shown])
