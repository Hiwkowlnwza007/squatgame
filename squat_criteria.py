"""squat_criteria.py — เกณฑ์ตรวจท่าสควอช 11 ข้อ (10 ข้อจาก Myer et al. 2014 + ข้อ 11 ระยะเท้าตามเทรนเนอร์)

หลักการ
- ใช้ world landmarks (หน่วยเมตร) แปลงเป็นแกนของตัวผู้เล่นเอง: lat (ซ้าย-ขวา), up (ขึ้น), fwd (หน้า)
- ทุกค่าเทียบกับ "ท่ายืนของผู้เล่นคนนั้น" (Baseline จาก Calibrator) ไม่ใช้ค่าพิกัดภาพตายตัว
- 1 เกณฑ์ = 1 ฟังก์ชัน check_XX_ชื่อ(rep, base, mode) คืน dict:
    id, name, ok, confidence, issues, span_s, value
  ok: True=ผ่าน / False=ผิด / None=วัดไม่ได้ (ไม่ใช่ผิด)
- เกมลงโทษเฉพาะ ok=False และ confidence >= medium (ดู penalties())

ข้อควรจำ: ค่าใน TH ทั้งหมดเป็น "ค่าตั้งต้น" ที่ยังไม่ได้ปรับจากคลิปที่ผู้รู้ติดป้าย
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# ---------------------------------------------------------------------------
# ค่าคงที่ / เกณฑ์ (ทั้งหมดเป็นค่าตั้งต้น ต้องปรับจากคลิปจริง)
# ---------------------------------------------------------------------------
VIS_MIN = 0.5            # visibility ขั้นต่ำของจุดที่ใช้วัด
CALIB_FRAMES = 20        # (ใช้เฉพาะ calibrate_offline กับคลิป) จำนวนเฟรมที่ใช้เก็บค่าฐาน
CALIB_S = 0.7            # กล้องสด: ต้องยืนนิ่งต่อเนื่องกี่วินาที (≈20 เฟรมที่ 30 fps)
CALIB_MIN_FRAMES = 8     # และต้องมีอย่างน้อยกี่เฟรม (กัน fps ต่ำมากจนเหลือไม่กี่เฟรม)
CALIB_KEEP_FRAMES = CALIB_MIN_FRAMES + 2  # หน้าต่างตัวอย่างตัดตามเวลา (CALIB_S*1.5) แต่ไม่ตัดจนเหลือน้อยกว่านี้ (ไม่งั้นที่ fps ต่ำ ≤6 fps หน้าต่าง 1.05 วิ มี <8 เฟรม Calibrate ไม่มีวันผ่าน); ที่ ≥10 fps ไม่มีผล
CALIB_MIN_FPS = 4.0      # fps ต่ำกว่านี้ Calibrate ไม่ผ่านและบอกสาเหตุ (กล้องช้าเกินไป) ค่าตั้งต้น
CALIB_FPS_TOL = 0.95     # เกณฑ์จริง = CALIB_MIN_FPS*0.95 = 3.8 fps (เผื่อ timestamp jitter ไม่ให้ข้อความสลับที่ 4 fps พอดี)
CALIB_FPS_DTS = 40       # fps ประมาณจากมัธยฐานของ dt ระหว่างเฟรมที่เห็นตัวล่าสุดกี่ค่า (ไม่ใช้ samples เพราะตัวกรองเฟรมกว้างลบเฟรมกลางได้)
CALIB_STILL_M = 0.03     # ช่วงขยับสะโพกสูงสุดระหว่างเก็บค่าฐาน (เมตร)
# (เกณฑ์ระยะเท้าตอน Calibrate ใช้ TH["stance_ratio_min"/"stance_ratio_max"] ตัวเดียวกับข้อ 11 — ไม่มีสองค่า)
CALIB_KNEE_MIN_DEG = 130.0  # มุมเข่า "มัธยฐาน" ต่ำสุดตอน Calibrate กันเก็บค่าฐานจากท่าย่อครึ่ง (ย่อครึ่ง ~100-110°)
                            # เดิม 150° ทีละเฟรม → ทดลองกับคลิปท่าถูก 47% ของเฟรมที่ "ยืน" มีมุมเข่า <150° (โมเดล lite คลาดมุมเข่า) จึงค้าง
                            # ตอนนี้ใช้มัธยฐานทั้งหน้าต่าง + ค่า 130° — ค่าประมาณ ต้องวัดกับคนจริงที่ 2-3 ม.
CALIB_KNEE_WAIT_S = 10.0    # รอ Calibrate เกินเท่านี้ → เลิกใช้ด่านมุมเข่า (กันเกมค้างตลอดไป เหมือน CALIB_FEET_WAIT_S)
MAX_REP_S = 12.0            # รอบเดียว (ย่อ→ลุก) นานเกินนี้ถือว่าไม่ใช่สควอช (นั่งพัก/คุกเข่า) ไม่นับ — ค่าประมาณ (สควอชปกติ 1-3 วิ)
CALIB_RELAX_AFTER_S = 5.0  # รอ Calibrate เกินเท่านี้ → ผ่อนเกณฑ์ "นิ่ง" ทีละขั้น (เกณฑ์ 3 ซม. อาจเข้มเกินสำหรับคนจริง/กล้องสั่น) กันค้างไม่มีวันจบ
CALIB_RELAX_MAX = 3.0      # ผ่อนได้สูงสุดกี่เท่าของ CALIB_STILL_M (3 เท่า = 9 ซม.) ค่าประมาณ ต้องวัดความนิ่งกับคนจริงที่ 2-3 ม.
CALIB_STANCE_BLOCK_RESET_S = 1.0  # บล็อกต่อเนื่องนานเท่านี้ถึงถือว่า "ต้องแก้ท่า" → รีเซ็ตนาฬิกา "เวลาที่ไม่ถูกบล็อกสะสม" (_unblk) ของด่านเข่า/ผ่อนนิ่ง
                                  # (ล้างตัวอย่างทุกครั้งที่บล็อก ไม่ว่าสั้นหรือยาว; บล็อกสั้นไม่รีเซ็ตนาฬิกา) ค่าตั้งต้น
CALIB_STANCE_MSG_HOLD_S = 1.0     # ข้อความระยะเท้าคงอยู่อย่างน้อยเท่านี้หลังบล็อกครั้งล่าสุด (กันข้อความกะพริบตอนมัธยฐานแกว่งรอบเกณฑ์)
CALIB_STANCE_FRAME_MARGIN = 0.15  # ก่อนสร้าง baseline ทิ้งเฟรมใน samples ที่ ratio เกิน stance_ratio_max/min เกินค่านี้ (ท่ากางวูบสั้นๆ ที่มัธยฐานยังไม่ข้ามเกณฑ์) ค่าตั้งต้น
CALIB_STANCE_WIN = 15    # ด่านระยะเท้าตอน Calibrate: ตัดสินจากมัธยฐาน ratio ของกี่ "เฟรม" ล่าสุด (เฟรมกระตุกเฟรมเดียวไม่ทำให้ค้าง)
                         # ด่านนี้ "บล็อกจนกว่าจะผ่าน" ไม่มีทางออกตามเวลา (ท่ากว้างเป็น baseline ทำให้ข้อ 5/11 ผิดทั้งเซ็ต)
CALIB_FEET_WAIT_S = 6.0  # ไม่เห็นเท้า (ส้น/ปลายเท้า) นานเท่านี้ ยอม Calibrate ต่อแบบไม่มีแกน fwd (ข้อ 1, 6, ลำตัวโน้มจะวัดไม่ได้)
                         # ค่าตั้งต้น — กันเกมค้างถ้าตั้งกล้องแล้วเห็นเท้าไม่ได้จริงๆ

# ตัวตรวจนับรอบ (hip_h สัมพัทธ์ = 1.0 ตอนยืน)
DOWN_LEVEL = 0.80        # ต่ำกว่านี้ถือว่าเริ่มย่อจริง
UP_LEVEL = 0.93          # สูงกว่านี้ถือว่ายืนขึ้นแล้ว
DESCENT_START_LEVEL = 0.95   # จุดเริ่มการลง (ย้อนหาในช่วงก่อนย่อ)
MIN_DOWN_S = 0.10          # ต่ำกว่า DOWN_LEVEL ต่อเนื่องกี่วินาทีถึงนับว่าเริ่มย่อ (≈3 เฟรมที่ 30 fps)
FAST_DOWN_LEVEL = 0.65     # ต่ำกว่านี้ ≥2 เฟรมติด = ย่อลึกจริง นับเริ่มย่อได้ทันทีแม้ช่วงเวลาสั้นกว่า MIN_DOWN_S
                           # (กล้องสดทิ้งเฟรม → ท่าย่อเร็วถูกสุ่มเห็นแค่ 2 เฟรม ช่วง <0.1 วิ แล้วรอบหายเงียบ; ค่าตั้งต้น ยังไม่ได้จูนกับคนจริง)
MIN_REP_S = 0.45           # รอบ (เริ่มลง→ยืนสุด) สั้นกว่านี้ = ภาพกระตุก ไม่ใช่สควอช (ลงเร็วสุด 0.40 + ขึ้น 0.35 ตามเกณฑ์ข้อ 8/10) → ไม่นับ (rep_rejected too_short); ค่าตั้งต้น ยังไม่ได้จูนกับคนจริง
MIN_REP_GAP_S = 0.8
LOST_S = 0.5             # ตรวจจับตัวไม่ได้ต่อเนื่องเกินกี่วินาที = tracking_lost (≈15 เฟรมที่ 30 fps)
MAX_GAP_S = 1.0          # ช่องว่างระหว่างเฟรมเกินนี้ (กล้องหลุด/ค้าง) = ทิ้งรอบที่กำลังนับ
MAX_INVALID_FRAC = 0.35  # ถ้าเฟรมที่วัดไม่ได้ในรอบเกินนี้ จะไม่นับรอบ
DOWN_PHASE_REL = 0.90    # เฟรมที่ต่ำกว่านี้ = ช่วงย่อ (ใช้ตัดสินท่านั่ง)

TH = {
    # 1 ศีรษะ: มุมก้มศีรษะที่เพิ่มจากท่ายืน (องศา)
    "head_down_deg": 25.0,
    # 2 อก (proxy): ความยาวไหล่-สะโพกหดเทียบท่ายืน
    "chest_collapse_ratio": 0.88,
    # 3 ลำตัว: โน้มไปหน้าเพิ่มจากท่ายืน / เอียงข้าง (องศา)
    "torso_lean_deg": 55.0,
    "torso_side_deg": 15.0,   # oblique มี noise แกน lat ~±5° จึงตั้งหลวมไว้ก่อน
    # 4 สะโพก: สะโพกสองข้างสูงต่างกัน / เลื่อนข้างจากท่ายืน (เมตร)
    "hip_tilt_m": 0.05,
    "hip_shift_m": 0.10,      # ทดลองกับคลิปท่าดี: hip_shift แกว่ง ±0.06 m จาก noise ของแกน lat
    # 5 เข่าด้านหน้า: อัตราเข่า/ข้อเท้า (lat) ที่ลดลงจากท่ายืน และเข่าหุบเข้าด้านเดียว (เมตร)
    "knee_ratio_drop": 0.15,
    "knee_in_m": 0.05,
    "knee_min_bad_s": 0.10,   # ผิด "ติดกัน" กี่วินาทีถึงนับ (ใช้กับข้อ 1,3,4,5,6,7; ≈3 เฟรมที่ 30 fps, อย่างน้อย 2 เฟรม) ไม่ผูกกับ fps
    # 6 หน้าแข้ง: มุมหน้าแข้งจากแนวดิ่ง (องศา) มากสุดที่ยอมรับ
    "shin_deg": 50.0,
    # 7 เท้า: ส้นเท้ายกขึ้นเทียบท่ายืน (เมตร)
    # (ไม่ใช้ระยะเท้าที่เปลี่ยนตัดสิน: ในคลิปท่าดี ankle_gap แกว่งถึง 0.18 m จาก noise ของโมเดล → ค่า value เท่านั้น)
    "heel_lift_m": 0.04,
    # 8 จังหวะลง: เวลาลงสั้นสุดที่ยอมรับ (วินาที)
    "descent_min_s": 0.8,
    # 9 ความลึก: สะโพกสูงกว่าเข่าได้ไม่เกินนี้ (เมตร) ถึงถือว่าลงลึกพอ
    "depth_hip_above_knee_m": 0.04,
    # 10 จังหวะขึ้น: เวลาขึ้นสั้นสุด (วินาที) / ลำตัวโน้มเพิ่มช่วงต้นการขึ้น (องศา)
    "ascent_min_s": 0.5,
    "ascent_lean_gain_deg": 15.0,
    # 11 ระยะเท้า (เกณฑ์เทรนเนอร์): ระยะข้อเท้า÷ระยะไหล่ ตอนยืน — เทรนเนอร์ว่า "กางประมาณสะโพก ไม่เกินหัวไหล่"
    # (สะโพกกว้าง ~0.7 ของไหล่ → ต่ำสุด 0.5; เกินไหล่ 25% = เผื่อค่าวัดคลาด) ค่าตั้งต้น คลิปทดลอง 18 คลิปได้ 0.82-1.03 ทั้งหมด ยังไม่มีตัวอย่างผิดจริง
    # 9b ย่อลึกเกินไป (เทรนเนอร์ 2026-12-08: ลึกเกินก็ไม่ดี): สะโพกต่ำกว่าเข่ามากกว่านี้ (เมตร) = ลึกเกิน
    # ค่าตั้งต้นจากตัวอย่างเดียว: Mint-2F (เทรนเนอร์ว่าลึกไปนิดหน่อย) = 0.100, ท่าถูกของ Mint ลึกสุด 0.085 → ช่องว่างแคบมาก
    # และในชุดข้อมูล Mendeley ท่า "ถูก" 13.5% ลึกเกินค่านี้ (ป้ายชุดนั้นยังไม่ผ่านผู้รู้) → ต้องถามเทรนเนอร์/ใช้คลิปเพิ่มก่อนเชื่อ
    "depth_too_deep_m": 0.09,
    "stance_ratio_max": 1.25,
    "stance_ratio_min": 0.5,
}

# ข้อที่ "นับโทษ" ได้จริง = เกณฑ์ของเทรนเนอร์ (2026-12-08): เข่า(5) ความลึก(9) ระยะเท้า(11)
# ข้ออื่นของเปเปอร์ Myer ยังคำนวณและส่งในผล (checks) เป็นข้อมูลประกอบ แต่ไม่หักดาเมจ/ไม่ขึ้น Coach card/คลิปรีเพลย์
# ถ้าอยากกลับไปนับโทษทุกข้อ ให้ตั้งเป็น None
PENALIZED_IDS = (5, 9, 11)


# ค่า TH ข้างบนคือ "ค่าเข้ม" (TH_STRICT) ที่ประมาณเอง — ทดสอบกับชุดข้อมูล Mendeley (ท่าสควอชมือถือ 12 คน, ป้าย good/bad
# ของผู้สร้างชุดข้อมูล ยังไม่มีผู้รู้ยืนยัน) พบว่า "ท่าถูก" ถูกตัดสิน BAD เกือบทุกรอบ (ดู PROGRESS.md ข้อ G/H)
# จึงมีโปรไฟล์ "ผ่อนปรน" ต่อมุมกล้อง (TH_MODE) ที่ผ่อนเฉพาะเงื่อนไขที่ติดเพราะสัญญาณรบกวน และปรับเกณฑ์จังหวะ/ความลึก
# ให้พอดีกับท่าปกติ (ท่าถูกโดนจับผิดราว 10–20% ต่อเงื่อนไข) กฎ: ผ่อนเท่านั้น ไม่เข้มกว่า TH_STRICT
# ที่มา: tune_from_eval.py (เปอร์เซ็นไทล์ที่ 90 ของท่าถูก; ความลึก/จังหวะใช้ที่ใกล้ P80/P20 แล้วปัดเป็นเลขกลม)
# ยังเป็นค่าประมาณจากข้อมูลที่ตั้งกล้องไม่เหมือนเดโม → ต้องจูนใหม่ด้วยคลิปที่ตั้งกล้องแบบเดโม (TUNING.md)
TH_STRICT = dict(TH)
TH_MODE = {
    "oblique": {
        # head: วัดเทียบลำตัวแล้ว (เดิมเทียบแนวดิ่ง ลำตัวโน้มก็นับเป็นก้มหน้า จึงเคยต้องผ่อนถึง 60°) — P90 ท่าถูก = 34°
        "head_down_deg": 35.0, "torso_side_deg": 40.0, "hip_tilt_m": 0.06, "hip_shift_m": 0.185,
        # ปรับ 2026-12-06 จากข้อมูล 2 ชุด (ทั้งคู่ยังไม่มีผู้รู้ติดป้าย — ดู PROGRESS.md):
        #  - Mendeley diagonal 25 คน (259 รอบถูก/246 รอบผิด) และเล่นสดเว็บแคม 1 คน (5 รอบ/ป้าย)
        #  - knee_ratio_drop 0.19→0.10: ท่าถูกถูกจับ 5.8%→8.9% (ชุดข้อมูล), จับเข่าหุบที่ตั้งใจทำได้ 0/5→1/5 (เล่นสด)
        #  - depth_hip_above_knee_m 0.10→0.14: ท่าถูกโดนจับผิด 15.4%→6.2% (ชุดข้อมูล), ย่อตื้นที่ตั้งใจทำยังจับได้ 5/5
        #  - torso_lean_deg (TH ส่วนกลาง 55°) **ไม่ปรับ**: ท่าถูกในชุดข้อมูลมีมัธยฐาน 26° P95 52° กว้างกว่าคนในเล่นสด (13-15°)
        #    ลดเกณฑ์ให้จับท่าตั้งใจผิดของคนเดียว (36-47°) จะเตือนเท็จท่าถูก 13-24% ของคนอื่น
        "knee_ratio_drop": 0.10, "knee_in_m": 0.14, "heel_lift_m": 0.08,
        # ปรับ 2026-12-08 ตามเทรนเนอร์ "ลงให้อย่างน้อยต้นขาขนานพื้น": depth 0.14→0.05
        #  - คลิป try_clip (มุมเฉียง 18 คลิป): ท่าถูก ≤0.032 ท่าผิด 0.058-0.141 (ยกเว้น It-3F 0.00 เหตุผลที่ผิดไม่ทราบ) → แยกได้ 8/9 รอบที่วัดได้
        #  - ตัวอย่างน้อย (2 คน) ป้ายไม่ได้ระบุเหตุผลของ It/neen; ต้องยืนยันด้วยคลิปเพิ่ม
        "descent_min_s": 0.40, "ascent_min_s": 0.35, "depth_hip_above_knee_m": 0.05,
    },
}
_ACTIVE_PROFILE = {"mode": None}


def _check_mode(mode: str | None) -> str:
    """เหลือมุมกล้องเดียว (oblique): None → oblique, ชื่อมุมที่ถูกเอาออก/พิมพ์ผิด → ValueError (ไม่ถอยไปใช้เกณฑ์ผสมเงียบๆ)"""
    if mode is None:
        return "oblique"
    if mode not in TH_MODE:
        raise ValueError(f"ไม่รู้จักมุมกล้อง {mode!r} — ใช้ได้เฉพาะ {sorted(TH_MODE)}")
    return mode


def th_for(mode: str | None) -> dict:
    """ค่าเกณฑ์ที่ใช้จริงของโหมดกล้องนั้น (ไม่แตะ TH ส่วนกลาง)"""
    d = dict(TH_STRICT)
    d.update(TH_MODE[_check_mode(mode)])
    return d


def use_profile(mode: str | None) -> None:
    """สลับ TH ส่วนกลางเป็นโปรไฟล์ของโหมดกล้อง (เรียกจาก evaluate_rep/live_flags; ไม่ทำซ้ำถ้าโหมดเดิม)"""
    if _ACTIVE_PROFILE["mode"] != mode:
        new = th_for(mode)                                   # ตรวจมุมก่อน: ผิดแล้วโยน ValueError โดย TH ไม่ถูกล้างทิ้ง
        TH.clear()
        TH.update(new)
        _ACTIVE_PROFILE["mode"] = mode

# ความเชื่อถือของแต่ละแกน (ประเมินเบื้องต้น ต้องยืนยันด้วยการทดลองเทียบมุม)
# โปรเจกต์ใช้มุมเดียวคือ oblique (กล้องเฉียง 30-45° ตัวเดียว) — โหมด front / front_side ถูกเอาออกแล้ว
# (ตัดสินใจ 2026-12-02 และยืนยันอีกครั้ง 2026-12-06 หลังทดลองเทียบหน้าตรงกับเฉียง: ใช้เฉียงอย่างเดียว;
#  ถ้าจะเพิ่มมุมใหม่ ต้องมีคลิปทดลองก่อน)
# oblique: ทุกแกนปานกลาง ยกเว้น up
CONF_RANK = {"low": 0, "medium": 1, "high": 2}
AXIS_QUALITY = {
    "oblique":    {"lat": "medium", "up": "high", "fwd": "medium"},
}

FOOT_EDGE_Y = 0.97       # จุดเท้าอยู่ลึกกว่านี้ (สัดส่วนความสูงภาพ) = เท้าหลุด/ชิดขอบภาพ → ข้อ 7 เชื่อถือต่ำ
FOOT_EDGE_FRAC = 0.3     # สัดส่วนเฟรมช่วงย่อที่เท้าชิดขอบ ถึงจะลดความเชื่อถือ

# MediaPipe landmark ids
NOSE = 0
L_EAR, R_EAR = 7, 8
L_SH, R_SH = 11, 12
L_HIP, R_HIP = 23, 24
L_KNEE, R_KNEE = 25, 26
L_ANK, R_ANK = 27, 28
L_HEEL, R_HEEL = 29, 30
L_TOE, R_TOE = 31, 32
CORE = (L_SH, R_SH, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANK, R_ANK)

# ข้อความแนะนำ (ร่าง — ให้คนที่รู้เรื่องท่าตรวจก่อนใช้จริง)
TIPS_TH = {
    1: "เก็บคาง มองไปข้างหน้า อย่าก้มหน้ามองพื้น",
    2: "เปิดอก ยกอกขึ้น อย่าให้หลังค่อม",
    3: "ตั้งลำตัวให้ตรงขึ้น อย่าโน้มตัวไปข้างหน้าหรือเอียงข้าง",
    4: "ถ่ายน้ำหนักให้เท่ากันสองข้าง สะโพกอย่าเอียงหรือเลื่อนไปข้างใดข้างหนึ่ง",
    5: "ดันเข่าออกให้ตามแนวปลายเท้า อย่าให้เข่าหุบเข้าหากัน",
    6: "ส่งสะโพกไปด้านหลังมากขึ้น หน้าแข้งอย่าเอียงไปข้างหน้าเกินไป",
    7: "กดส้นเท้าติดพื้นตลอดการย่อ",
    8: "ย่อลงช้าๆ ควบคุมจังหวะ อย่าทิ้งตัวลง",
    9: "ย่อให้ลึกขึ้นอีกนิด ให้ต้นขาใกล้ขนานพื้น",
    10: "ดันตัวขึ้นช้าๆ อย่างควบคุม อย่าเด้งตัวขึ้น",
    11: "ยืนกางเท้าประมาณช่วงสะโพก ไม่กว้างเกินช่วงไหล่",
}
# คำแนะนำเฉพาะปัญหา (เลือกตามข้อความใน issues) — ข้อที่ผิดได้หลายแบบต้องบอกวิธีแก้ให้ตรงกับที่ผิดจริง
# (เดิมใช้ tip เดียวต่อข้อ เช่น ข้อ 10 ผิดเพราะ "ลุกเร็ว" แต่ tip พูดเรื่อง "สะโพกขึ้นก่อนไหล่")
TIPS_BY_ISSUE = {
    3: (("โน้ม", "ตั้งลำตัวให้ตรงขึ้น อย่าโน้มตัวไปข้างหน้ามากเกินไป"),
        ("เอียง", "ถ่ายน้ำหนักสองข้างให้เท่ากัน อย่าเอียงลำตัวไปด้านข้าง")),
    4: (("ไม่เท่ากัน", "ถ่ายน้ำหนักให้เท่ากัน อย่าให้สะโพกข้างใดข้างหนึ่งตกลง"),
        ("เลื่อน", "ย่อลงตรงๆ อย่าเลื่อนสะโพกไปด้านข้าง")),
    9: (("ลึกเกิน", "ลงแค่ให้ต้นขาขนานพื้นก็พอ ไม่ต้องย่อลึกกว่านั้น"),),
    10: (("เร็ว", "ดันตัวขึ้นช้าๆ อย่างควบคุม อย่าเด้งตัวขึ้น"),
         ("สะโพกขึ้นก่อน", "ดันตัวขึ้นให้สะโพกกับไหล่ขึ้นพร้อมกัน อย่าเอาสะโพกขึ้นก่อน")),
}


def tip_for(r: dict) -> str:
    """วิธีแก้ที่ตรงกับปัญหาที่ตรวจเจอจริง (ถ้าผิดหลายแบบในข้อเดียว ต่อกันด้วย ' / ')"""
    issues = " ".join(r.get("issues") or [])
    hits = [tip for key, tip in TIPS_BY_ISSUE.get(r["id"], ()) if key in issues]
    return " / ".join(hits) if hits else TIPS_TH[r["id"]]

NAMES_TH = {
    1: "ศีรษะ", 2: "อก", 3: "ลำตัว", 4: "สะโพก", 5: "เข่าด้านหน้า",
    6: "หน้าแข้ง", 7: "เท้า", 8: "จังหวะลง", 9: "ความลึก", 10: "จังหวะขึ้น",
    11: "ระยะเท้า",
}

# ---- โหมดสอน (tutorial) --------------------------------------------------------------------------
# เกมสอนทีละข้อ: ขั้น 1 = ตรวจข้อ 1, ขั้น 2 = ข้อ 1+2, ขั้น 3 = ข้อ 1+2+3 ... ขั้น 11 = ครบ 11 ข้อ
# Python ให้ "ข้อความ + ตัวเลือกว่าตรวจข้อไหน" ส่วนภาพสาธิต/แอนิเมชันท่าที่ถูก เกม (Unity) เป็นคนทำและแสดงเอง
# ข้อความ goal เป็นร่าง (ให้คนที่รู้เรื่องท่าสควอชตรวจก่อนใช้จริง เหมือน TIPS_TH)
TUTORIAL_GOALS = {
    1: "ศีรษะ: มองไปข้างหน้า คางเก็บ ไม่ก้มหน้าลงพื้นตอนย่อ",
    2: "อก: เปิดอกไว้ ไม่หลังค่อม (ข้อนี้กล้องตัวเดียววัดตรงไม่ได้ จึงเป็นค่าประมาณ ไม่หักคะแนน)",
    3: "ลำตัว: ตั้งลำตัวให้ตรงตามธรรมชาติ ไม่โน้มไปข้างหน้ามากหรือเอียงข้าง",
    4: "สะโพก: สะโพกสองข้างสูงเท่ากัน ไม่เอียงหรือเลื่อนไปด้านใดด้านหนึ่ง",
    5: "เข่าด้านหน้า: เข่าไปทางเดียวกับปลายเท้า ไม่หุบเข้าหากัน",
    6: "หน้าแข้ง: หน้าแข้งไม่เอียงไปข้างหน้ามากเกินไป ส่งสะโพกไปด้านหลัง",
    7: "เท้า: ส้นเท้าติดพื้นตลอดการย่อ",
    8: "จังหวะลง: ย่อลงอย่างควบคุม ไม่ทิ้งตัวลงเร็วเกินไป",
    9: "ความลึก: ย่อให้ลึกพอ ต้นขาใกล้ขนานพื้น",
    10: "จังหวะขึ้น: ดันตัวขึ้นอย่างควบคุม สะโพกกับไหล่ขึ้นพร้อมกัน",
    11: "ระยะเท้า: ยืนกางเท้าประมาณช่วงสะโพก ไม่กว้างเกินช่วงไหล่ (เกณฑ์เทรนเนอร์)",
}


def _step_scored(n: int) -> bool:
    """ขั้น n (ตรวจข้อ 1..n) "มีข้อที่หักคะแนนได้" ไหม: ถ้า PENALIZED_IDS ตั้งไว้ = มีข้อใน 1..n อยู่ใน PENALIZED_IDS
    (ขั้นที่ scored=False ไม่มีทาง failed); ถ้า None (นับโทษทุกข้อ) = เหมือนเดิม คือทุกขั้นยกเว้นขั้น 2 (อกวัดตรงไม่ได้)"""
    if PENALIZED_IDS is None:
        return n != 2
    return any(i in PENALIZED_IDS for i in range(1, n + 1))


def tutorial_steps() -> list:
    """รายการขั้นสอนทั้งหมด (ส่งให้เกมครั้งเดียวตอนเริ่ม): step N ตรวจข้อ 1..N สะสม"""
    return [{"step": n, "check_ids": list(range(1, n + 1)), "new_check_id": n, "name": NAMES_TH[n],
             "goal": TUTORIAL_GOALS[n], "how_to": TIPS_TH[n], "scored": _step_scored(n)}
            for n in range(1, len(NAMES_TH) + 1)]


def as_int(x) -> int | None:
    """แปลงเป็นจำนวนเต็มแบบเข้ม: รับ int หรือ float ที่เป็นจำนวนเต็มพอดี (2.0) เท่านั้น
    ไม่รับ bool / สตริง / 1.9 / NaN / Infinity (คำสั่ง UDP จาก Unity ที่ชนิดข้อมูลผิดต้องถูกปฏิเสธ ไม่ใช่ตีความเดาเอา)"""
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float) and math.isfinite(x) and x.is_integer():
        return int(x)
    return None


def step_status(results: list, penalty_ids: list, fwd_known: bool = True) -> tuple:
    """ผลขั้นสอน: ("passed" | "failed" | "unmeasured", unmeasured_ids)
    - failed = มีข้อที่ถูกนับโทษ
    - unmeasured = ไม่มีข้อถูกนับโทษ แต่มีข้อที่วัดไม่ได้/ความเชื่อถือต่ำ (รวมผิดแต่ความเชื่อถือต่ำ) หรือวัดได้ไม่ครบ
      (มองไม่เห็นเท้า → ข้อ 3 วัดได้แค่เอียงข้าง ข้อ 10 วัดได้แค่ความเร็ว) หรือไม่มีข้อให้ตัดสินเลย (ข้อ 2 อกเป็นค่าประมาณเสมอ ไม่นับ)
    - passed = ทุกข้อที่เลือกวัดได้จริงและไม่ผิด"""
    judged = [r for r in results if r["id"] != 2]
    unm = [r["id"] for r in judged
           if r["ok"] is None or r["confidence"] == "low" or (not fwd_known and r["id"] in (3, 10))]
    if penalty_ids:
        return "failed", unm
    return ("unmeasured" if (unm or not judged) else "passed"), unm


def normalize_check_ids(ids) -> list | None:
    """รับ list ของเลขข้อ (1-11) คืนรายการที่เรียงและไม่ซ้ำ หรือ None ถ้าไม่ถูกต้อง/ว่าง (ไม่รับสตริง/dict/ค่าที่ไม่ใช่จำนวนเต็ม)"""
    if not isinstance(ids, (list, tuple)):
        return None
    nums = [as_int(i) for i in ids]
    if not nums or any(n is None for n in nums):
        return None
    out = sorted(set(nums))
    if any(n < 1 or n > len(NAMES_TH) for n in out):
        return None
    return out


# ---------------------------------------------------------------------------
# โครงข้อมูล
# ---------------------------------------------------------------------------
@dataclass
class RawFrame:
    """เฟรมดิบจาก MediaPipe: W = world landmarks (33,3) เมตร, vis = (33,)"""
    t: float
    W: np.ndarray
    vis: np.ndarray
    lm: np.ndarray | None = None     # พิกัดภาพ (33,2) ช่วง 0-1 ใช้วาดโครงกระดูก/ทำคลิป


@dataclass
class FrameData:
    """เฟรมที่แปลงเป็นแกนผู้เล่นแล้ว: P[:, 0]=lat, [:, 1]=up, [:, 2]=fwd"""
    t: float
    P: np.ndarray
    vis: np.ndarray
    rel: float = float("nan")   # ความสูงสะโพก-ข้อเท้า / ค่าท่ายืน
    lm: np.ndarray | None = None   # พิกัดภาพ (33,2) 0-1 (ใช้เช็คว่าเท้าอยู่ในภาพไหม)


@dataclass
class Baseline:
    lat: np.ndarray
    up: np.ndarray
    fwd: np.ndarray
    fwd_known: bool
    feat: dict            # ค่าลักษณะท่ายืน (ชื่อเดียวกับ features())
    hip_h: float
    mode: str = "oblique"


@dataclass
class Rep:
    frames: list = field(default_factory=list)   # FrameData ทั้งรอบ (ก่อนย่อ → ยืนสุด)
    invalid_frac: float = 0.0

    def arrays(self):
        P = np.stack([f.P for f in self.frames])
        vis = np.stack([f.vis for f in self.frames])
        t = np.array([f.t for f in self.frames])
        rel = np.array([f.rel for f in self.frames])
        return P, vis, t, rel


def raw_from_landmarks(world_landmarks, t: float, image_landmarks=None) -> RawFrame:
    """แปลงผลของ MediaPipe (result.pose_world_landmarks[0], result.pose_landmarks[0]) เป็น RawFrame"""
    W = np.array([[p.x, p.y, p.z] for p in world_landmarks], dtype=float)
    vis = np.array([getattr(p, "visibility", 1.0) or 0.0 for p in world_landmarks], dtype=float)
    lm = None if image_landmarks is None else np.array([[p.x, p.y] for p in image_landmarks], dtype=np.float32)
    return RawFrame(t, W, vis, lm)


def core_visible(vis: np.ndarray, idxs=CORE) -> bool:
    return bool(np.all(vis[list(idxs)] >= VIS_MIN))


# ---------------------------------------------------------------------------
# ลักษณะท่า (features) — คำนวณแบบเวกเตอร์ ได้ NaN ถ้าจุดที่ใช้มองไม่เห็น
# ---------------------------------------------------------------------------
def _need(vis, idxs):
    return np.all(vis[:, list(idxs)] >= VIS_MIN, axis=1)


def _deg(a, b):
    return np.degrees(np.arctan2(a, b))


def features(P: np.ndarray, vis: np.ndarray) -> dict:
    """P: (n,33,3) แกนผู้เล่น, vis: (n,33) → dict ของอาร์เรย์ (n,)"""
    n = P.shape[0]
    nan = np.full(n, np.nan)

    def masked(values, idxs):
        return np.where(_need(vis, idxs), values, nan)

    hip_mid = (P[:, L_HIP] + P[:, R_HIP]) / 2
    ank_mid = (P[:, L_ANK] + P[:, R_ANK]) / 2
    knee_mid = (P[:, L_KNEE] + P[:, R_KNEE]) / 2
    sh_mid = (P[:, L_SH] + P[:, R_SH]) / 2

    out = {}
    out["hip_h"] = masked(hip_mid[:, 1] - ank_mid[:, 1], (L_HIP, R_HIP, L_ANK, R_ANK))
    out["hip_tilt"] = masked(P[:, R_HIP, 1] - P[:, L_HIP, 1], (L_HIP, R_HIP))
    out["hip_shift"] = masked(hip_mid[:, 0] - ank_mid[:, 0], (L_HIP, R_HIP, L_ANK, R_ANK))

    knee_gap = np.abs(P[:, R_KNEE, 0] - P[:, L_KNEE, 0])
    ank_gap = np.abs(P[:, R_ANK, 0] - P[:, L_ANK, 0])
    out["ankle_gap"] = masked(ank_gap, (L_ANK, R_ANK))
    out["knee_ratio"] = masked(knee_gap / np.maximum(ank_gap, 0.05), (L_KNEE, R_KNEE, L_ANK, R_ANK))
    out["knee_in_L"] = masked(P[:, L_KNEE, 0] - P[:, L_ANK, 0], (L_KNEE, L_ANK))
    out["knee_in_R"] = masked(-(P[:, R_KNEE, 0] - P[:, R_ANK, 0]), (R_KNEE, R_ANK))

    shinL = _deg(P[:, L_KNEE, 2] - P[:, L_ANK, 2], P[:, L_KNEE, 1] - P[:, L_ANK, 1])
    shinR = _deg(P[:, R_KNEE, 2] - P[:, R_ANK, 2], P[:, R_KNEE, 1] - P[:, R_ANK, 1])
    out["shin"] = masked((shinL + shinR) / 2, (L_KNEE, R_KNEE, L_ANK, R_ANK))

    trunk = sh_mid - hip_mid
    out["lean"] = masked(_deg(trunk[:, 2], trunk[:, 1]), (L_SH, R_SH, L_HIP, R_HIP))
    out["side"] = masked(_deg(trunk[:, 0], trunk[:, 1]), (L_SH, R_SH, L_HIP, R_HIP))
    out["trunk_len"] = masked(np.linalg.norm(trunk, axis=1), (L_SH, R_SH, L_HIP, R_HIP))
    out["shoulder_gap"] = masked(np.abs(P[:, R_SH, 0] - P[:, L_SH, 0]), (L_SH, R_SH))

    # ศีรษะ "เทียบลำตัว" (มุมคอ) ไม่ใช่เทียบแนวดิ่ง — ตอนย่อลำตัวต้องโน้ม หัวที่อยู่แนวเดียวกับลำตัวต้องไม่ถูกนับว่าก้มหน้า
    # แยกค่าที่ใช้หู กับที่ใช้จมูก (จุดอ้างอิงต่างกัน มุมต่างกันมาก) แล้วเทียบกับค่าฐานของจุดอ้างอิงเดียวกันเท่านั้น
    trunk_ang = _deg(trunk[:, 2], trunk[:, 1])
    ear_v = (P[:, L_EAR] + P[:, R_EAR]) / 2 - sh_mid
    nose_v = P[:, NOSE] - sh_mid
    # ผลต่างของมุมต้องห่อให้อยู่ใน ±180° (เดิมจุดที่โมเดลเดาเพี้ยนให้ค่าอย่าง 318° ซึ่งเป็นไปไม่ได้ และกระทบค่า value/คลิป)
    wrap = lambda a: (a + 180.0) % 360.0 - 180.0
    out["head_ear"] = masked(wrap(_deg(ear_v[:, 2], ear_v[:, 1]) - trunk_ang), (L_EAR, R_EAR, L_SH, R_SH, L_HIP, R_HIP))
    out["head_nose"] = masked(wrap(_deg(nose_v[:, 2], nose_v[:, 1]) - trunk_ang), (NOSE, L_SH, R_SH, L_HIP, R_HIP))

    out["heel_L"] = masked(P[:, L_HEEL, 1] - P[:, L_TOE, 1], (L_HEEL, L_TOE))
    out["heel_R"] = masked(P[:, R_HEEL, 1] - P[:, R_TOE, 1], (R_HEEL, R_TOE))
    out["thigh_drop"] = masked(hip_mid[:, 1] - knee_mid[:, 1], (L_HIP, R_HIP, L_KNEE, R_KNEE))
    return out


# ---------------------------------------------------------------------------
# แกนผู้เล่น + Calibrator
# ---------------------------------------------------------------------------
def _unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def build_axes(W_mean: np.ndarray, vis_mean: np.ndarray):
    """สร้างแกน lat/up/fwd จากท่ายืนเฉลี่ย (พิกัดดิบ) คืน (lat, up, fwd, fwd_known)"""
    hip = (W_mean[L_HIP] + W_mean[R_HIP]) / 2
    ank = (W_mean[L_ANK] + W_mean[R_ANK]) / 2
    up = _unit(hip - ank)                       # ยืนตรง: สะโพกอยู่เหนือข้อเท้า → ไม่ต้องเดาทิศ
    lat0 = W_mean[R_HIP] - W_mean[L_HIP]
    lat = _unit(lat0 - np.dot(lat0, up) * up)
    fwd = _unit(np.cross(lat, up))
    known = bool(np.all(vis_mean[[L_HEEL, R_HEEL, L_TOE, R_TOE]] >= VIS_MIN))
    if known:
        toe = (W_mean[L_TOE] + W_mean[R_TOE]) / 2
        heel = (W_mean[L_HEEL] + W_mean[R_HEEL]) / 2
        if np.dot(fwd, toe - heel) < 0:         # ให้ fwd ชี้จากส้นไปปลายเท้า
            fwd = -fwd
    return lat, up, fwd, known


def to_player(raw: RawFrame, base: Baseline) -> FrameData:
    M = np.stack([base.lat, base.up, base.fwd])           # (3,3)
    P = (raw.W - raw.W[[L_HIP, R_HIP]].mean(axis=0)) @ M.T
    fd = FrameData(raw.t, P, raw.vis, lm=raw.lm)
    h = features(P[None], raw.vis[None])["hip_h"][0]
    fd.rel = h / base.hip_h if base.hip_h > 1e-6 else float("nan")
    return fd


def _knee_angle(W, hip, knee, ank) -> float:
    """มุมเข่า (องศา) จาก world landmarks: 180 = เหยียดตรง"""
    a, b = W[hip] - W[knee], W[ank] - W[knee]
    c = float(np.dot(a, b) / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-9))
    return float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))


class Calibrator:
    """เก็บค่าฐาน: ยืนนิ่งในท่าเตรียมสควอช (ระยะเท้าปกติ) ต่อเนื่อง CALIB_FRAMES เฟรม
    ท่ากางแขนใช้เป็น "สัญญาณเริ่ม" ได้ (ดู body_control.py) แต่เท้าต้องอยู่ท่าเตรียมสควอช"""

    def __init__(self, mode: str = "oblique"):
        self.mode = _check_mode(mode)
        self.samples: list[RawFrame] = []
        self.message = "ยืนนิ่งในท่าเตรียมสควอช"
        self.baseline: Baseline | None = None
        self._nofeet_since: float | None = None
        self._unblk = 0.0                      # เวลาที่ "ไม่ถูกด่านระยะเท้าบล็อก" สะสม (ด่านเข่า/ผ่อนความนิ่งใช้แทนเวลาตั้งแต่เริ่ม); รีเซ็ตเมื่อบล็อกยาว
        self._stance_msg = ""                  # ข้อความระยะเท้าล่าสุดและเวลาที่เห็น (ไว้คงข้อความไม่ให้กะพริบ)
        self._stance_msg_t = -1e9
        self._dts: list[float] = []            # dt ระหว่างเฟรมที่เห็นตัวติดกัน (ไม่รวมช่องว่าง) ล่าสุด CALIB_FPS_DTS ค่า ไว้ประมาณ fps
        self._slow = False                     # กล้องช้าเกินไป (fps < เกณฑ์) → progress = 0
        self._last_t: float | None = None      # เวลาเฟรมก่อนหน้าที่ได้รับ (ตรวจช่องว่างภาพ; ใช้ samples[-1] ไม่ได้เพราะเฟรมที่โดนบล็อกถูกถอนออก)
        self._stance_since: float | None = None  # เวลาที่เริ่มบล็อกต่อเนื่องรอบนี้
        self._blk_n = 0                        # จำนวนเฟรมที่ถูกบล็อกต่อเนื่องรอบนี้ (รีเซ็ตนาฬิกาต้องครบทั้งเวลาและ ≥ CALIB_STANCE_WIN เฟรม)
        self.stance_ratio: float | None = None  # มัธยฐาน ratio ระยะเท้า ตอน Calibrate สำเร็จ (ส่งใน event calibrated)
        self._ratios: list[float] = []         # ratio ระยะเท้า÷ไหล่ ของเฟรมล่าสุด (หน้าต่างเลื่อน)

    def reset(self):
        self.samples.clear()
        self.baseline = None
        self._nofeet_since = None
        self._ratios = []
        self._stance_since = None
        self._blk_n = 0
        self._unblk, self._stance_msg, self._stance_msg_t = 0.0, "", -1e9
        self._last_t = None
        self._dts = []
        self._slow = False
        self.stance_ratio = None

    @staticmethod
    def _stance_check(med: float) -> str | None:
        """ข้อความเตือนถ้ามัธยฐาน ratio อยู่นอกช่วงข้อ 11 (stance_ratio_min..max) ไม่งั้น None"""
        if med > TH["stance_ratio_max"]:
            return "กางเท้ากว้างเกินไป ยืนกางเท้าประมาณช่วงสะโพก ไม่เกินช่วงไหล่"
        if med < TH["stance_ratio_min"]:
            return "เท้าชิดเกินไป กางเท้าให้ห่างอีกนิด ประมาณช่วงสะโพก (ไม่เกินช่วงไหล่)"
        return None

    def _stance_block(self, t: float, msg: str):
        """ติดด่านระยะเท้า: ล้างตัวอย่าง; ถ้าบล็อกต่อเนื่องเกิน CALIB_STANCE_BLOCK_RESET_S → รีเซ็ตนาฬิกา _unblk"""
        if self._stance_since is None:
            self._stance_since = t
        self._blk_n += 1
        # ต้องบล็อกนานพอทั้งเป็นวินาทีและเป็นจำนวนเฟรม (หน้าต่างตัดสินนับเป็นเฟรม: ที่ fps ต่ำ noise สั้นๆ ไม่ควรถูกนับเป็น "ต้องแก้ท่า")
        if t - self._stance_since >= CALIB_STANCE_BLOCK_RESET_S and self._blk_n >= CALIB_STANCE_WIN:
            self._unblk = 0.0
        self.samples.clear()
        self.message, self._stance_msg, self._stance_msg_t = msg, msg, t
        return None

    @property
    def progress(self) -> float:
        if len(self.samples) < 2 or self._slow:
            return 0.0
        return min(1.0, (self.samples[-1].t - self.samples[0].t) / CALIB_S)

    def add(self, raw: RawFrame | None) -> Baseline | None:
        if raw is None or not core_visible(raw.vis):
            self.samples.clear()
            self._ratios = []
            self._stance_since = None
            self._blk_n = 0
            self._last_t = None
            self._dts = []
            self._slow = False
            self.message = "มองไม่เห็นตัวครบ ถอยให้เห็นทั้งตัว"
            return None
        dt = 0.0 if self._last_t is None else raw.t - self._last_t
        gap = dt > MAX_GAP_S
        self._slow = False                           # ตั้งใหม่ทุกเฟรม (return ก่อนถึงด่านเช็ค fps จะไม่ค้างค่าเก่า)
        if dt > 0 and not gap:
            self._dts.append(dt)
            del self._dts[:-CALIB_FPS_DTS]
        dt = 0.0 if gap else dt                       # ช่องว่างภาพไม่นับเป็นเวลารอ
        self._last_t = raw.t
        if gap:
            self._dts = []
            self.samples.clear()                      # ภาพขาดช่วง → เริ่มเก็บใหม่ ไม่ต่อข้ามช่องว่าง (ratio เก่าก็ทิ้งด้วย)
            self._ratios = []
            self._stance_since = None
            self._blk_n = 0
        # (core_visible ข้างบนตรวจแล้วว่าไหล่/ข้อเท้าทั้งสองข้างเห็นพอ — เกณฑ์เดียวกับข้อ 11)
        sh = np.linalg.norm(raw.W[R_SH] - raw.W[L_SH])
        ank = np.linalg.norm(raw.W[R_ANK] - raw.W[L_ANK])
        ratio = ank / max(sh, 1e-6)
        self._ratios.append(float(ratio))             # เก็บไว้ตัดสินด้วยมัธยฐานทีหลัง (ไม่ตัดสินจากเฟรมเดียว)
        del self._ratios[:-CALIB_STANCE_WIN]
        # ต้องเห็นเท้า ไม่งั้นแกน fwd หาไม่ได้ → ข้อ 1, 6, ลำตัวโน้ม ถูกปิดทั้งเซสชันโดยผู้เล่นไม่รู้
        feet_ok = bool(np.all(raw.vis[[L_HEEL, R_HEEL, L_TOE, R_TOE]] >= VIS_MIN))
        if feet_ok:
            self._nofeet_since = None
        else:
            if self._nofeet_since is None:
                self._nofeet_since = raw.t
            if raw.t - self._nofeet_since < CALIB_FEET_WAIT_S:
                self.samples.clear()
                self._stance_since = None
                self._blk_n = 0
                self.message = "มองไม่เห็นเท้า ถอยหลังหรือปรับกล้องให้เห็นถึงปลายเท้า"
                return None
        self.samples.append(raw)
        self.message = "นิ่งไว้..." if feet_ok else "นิ่งไว้... (ไม่เห็นเท้า: บางข้อจะวัดไม่ได้)"
        while len(self.samples) > CALIB_KEEP_FRAMES and raw.t - self.samples[0].t > CALIB_S * 1.5:
            self.samples.pop(0)                       # เก็บแค่หน้าต่างล่าสุด
        # ด่านระยะเท้า (เกณฑ์เดียวกับข้อ 11): มัธยฐาน ratio ของหน้าต่างล่าสุด (ไม่ตัดสินจากเฟรมเดียว) ไม่มี hysteresis (ตรรกะเรียบ)
        # ไม่ผ่าน = บล็อกจนกว่าผู้เล่นจะปรับท่า (ไม่มีทางออกตามเวลา) และ "ล้างตัวอย่างทุกครั้ง" (สั้นหรือยาว) → baseline ไม่ปนท่ากว้าง
        # บล็อกต่อเนื่องเกิน CALIB_STANCE_BLOCK_RESET_S ถึงรีเซ็ตนาฬิกา _unblk; บล็อกสั้นไม่รีเซ็ต (ratio ต่อเฟรมแกว่ง ผู้เล่นที่ยืนถูกจะไม่ถูกรีเซ็ตซ้ำๆ)
        # ข้อความเรื่องระยะเท้าต้องไม่ถูกทับ จึงตั้งหลังข้อความ "นิ่งไว้..." แล้ว return ทันที
        stance_msg = self._stance_check(float(np.median(self._ratios))) if len(self._ratios) >= CALIB_MIN_FRAMES else None
        if stance_msg:
            return self._stance_block(raw.t, stance_msg)
        self._stance_since = None
        self._blk_n = 0
        self._unblk += dt
        if raw.t - self._stance_msg_t < CALIB_STANCE_MSG_HOLD_S:
            self.message = self._stance_msg           # คงข้อความระยะเท้าไว้อีกสักพัก ไม่กะพริบกลับเป็น "นิ่งไว้..."
        self._slow = False
        if len(self._dts) >= 6 and float(np.median(self._dts)) > 1.0 / (CALIB_MIN_FPS * CALIB_FPS_TOL):
            # กล้องช้าเกินไป (fps มัธยฐานจากเวลาเฟรมจริง < ~4) จะเก็บตัวอย่างพอไม่ได้ → ไม่ค้าง "นิ่งไว้..." เฉยๆ บอกสาเหตุ (ไม่ใช่ความผิดผู้เล่น)
            self._slow = True
            self.message = "กล้องช้าเกินไป (ต่ำกว่า 4 เฟรม/วินาที) เฟรมน้อยเกินไปที่จะ Calibrate ลดความละเอียดกล้องหรือปิดโปรแกรมอื่น"
            return None
        if len(self.samples) < CALIB_MIN_FRAMES or self.samples[-1].t - self.samples[0].t < CALIB_S * 0.95:
            return None
        # ต้องยืนเหยียดเข่า ไม่งั้นนิ่งในท่าย่อครึ่งก็ถูกเก็บเป็นค่าฐาน (นับรอบและทุกเกณฑ์จะผิดทั้งเซสชัน)
        # ตัดสินจากมัธยฐานทั้งหน้าต่าง (ไม่ล้างเพราะเฟรมเดียว) และเลิกด่านนี้เมื่อรอนานเกิน CALIB_KNEE_WAIT_S
        t_wait = self._unblk                              # เวลารอของด่านเข่า/ผ่อนความนิ่ง = เวลาที่ไม่ถูกด่านระยะเท้าบล็อกสะสม
        if t_wait < CALIB_KNEE_WAIT_S:
            knee = float(np.median([min(_knee_angle(s.W, L_HIP, L_KNEE, L_ANK), _knee_angle(s.W, R_HIP, R_KNEE, R_ANK))
                                    for s in self.samples]))
            if knee < CALIB_KNEE_MIN_DEG:
                self.samples.pop(0)
                self.message = "ยืนตรงก่อน เหยียดเข่าให้สุด"
                return None
        # world landmarks อิงสะโพกเป็นจุดกำเนิดทุกเฟรม → ดูความนิ่งจากตำแหน่งข้อเท้า (เทียบสะโพก)
        ank_pos = np.array([(s.W[L_ANK] + s.W[R_ANK]) / 2 for s in self.samples])
        relax = min(CALIB_RELAX_MAX, 1.0 + max(0.0, t_wait - CALIB_RELAX_AFTER_S) / CALIB_RELAX_AFTER_S)
        if np.ptp(ank_pos, axis=0).max() > CALIB_STILL_M * relax:
            self.samples.pop(0)           # ยังขยับอยู่ → เลื่อนหน้าต่างต่อ
            self.message = "ยืนนิ่งกว่านี้อีกนิด"
            return None
        # ตรวจซ้ำจากตัวอย่างที่จะใช้ทำ baseline เอง (กัน Calibrate จบระหว่างที่กำลังกางเท้า) และรายงาน stance_ratio จากชุดนี้
        # ทิ้งเฟรมท่ากว้าง/ชิดผิดปกติรายเฟรมออกก่อน (ท่ากางวูบสั้นๆ ที่มัธยฐานหน้าต่างยังไม่ข้ามเกณฑ์ จะทำ knee_ratio ฐานเพี้ยนเพราะ make_baseline ใช้ mean)
        # ถ้าเหลือไม่พอ (จำนวน/ช่วงเวลา) = ยังไม่ผ่าน เก็บต่อ ไม่ใช่ error
        def _fr(x):
            return float(np.linalg.norm(x.W[R_ANK] - x.W[L_ANK]) / max(np.linalg.norm(x.W[R_SH] - x.W[L_SH]), 1e-6))
        kept = [x for x in self.samples
                if TH["stance_ratio_min"] - CALIB_STANCE_FRAME_MARGIN <= _fr(x) <= TH["stance_ratio_max"] + CALIB_STANCE_FRAME_MARGIN]
        if len(kept) < len(self.samples):
            self.samples = kept
            if len(kept) < CALIB_MIN_FRAMES or kept[-1].t - kept[0].t < CALIB_S * 0.95:
                return None
        samp_ratio = float(np.median([_fr(x) for x in self.samples]))
        stance_msg = self._stance_check(samp_ratio)
        if stance_msg:
            return self._stance_block(raw.t, stance_msg)
        base = make_baseline(self.samples, self.mode)
        if base is None:
            self.samples.clear()
            self.message = "ค่าฐานผิดปกติ ลองใหม่"
            return None
        self.baseline = base
        self.stance_ratio = samp_ratio
        self.message = "Calibrate สำเร็จ"
        return base


def make_baseline(samples: list, mode: str = "oblique") -> Baseline | None:
    """สร้าง Baseline จาก RawFrame ท่ายืนหลายเฟรม (คืน None ถ้าค่าผิดปกติ)"""
    Wm = np.mean([s.W for s in samples], axis=0)
    vm = np.mean([s.vis for s in samples], axis=0)
    lat, up, fwd, known = build_axes(Wm, vm)
    base = Baseline(lat, up, fwd, known, {}, 1.0, mode)
    frames = [to_player(s, base) for s in samples]
    P = np.stack([f.P for f in frames])
    V = np.stack([f.vis for f in frames])
    feats = features(P, V)
    base.feat = {k: float(np.nanmean(v)) if np.isfinite(v).any() else float("nan")
                 for k, v in feats.items()}
    base.hip_h = base.feat["hip_h"]
    if not np.isfinite(base.hip_h) or base.hip_h <= 0.2:
        return None
    return base


def calibrate_offline(raws: list, mode: str = "oblique", n: int = CALIB_FRAMES) -> Baseline | None:
    """ใช้ทดสอบกับคลิปเท่านั้น: เลือกช่วง n เฟรมที่ยืนสูงสุดและนิ่งที่สุดในคลิปเป็นค่าฐาน"""
    _check_mode(mode)                                        # มุมผิดให้ล้มเร็ว ไม่ต้องรอประมวลผลทั้งคลิปก่อน
    ok = [r for r in raws if core_visible(r.vis)]
    if len(ok) < n:
        return None
    h = np.array([np.linalg.norm((r.W[L_HIP] + r.W[R_HIP]) / 2 - (r.W[L_ANK] + r.W[R_ANK]) / 2) for r in ok])
    best, best_score = 0, -1e9
    for i in range(len(ok) - n + 1):
        w = h[i:i + n]
        score = w.mean() - 5.0 * np.ptp(w)
        if score > best_score:
            best, best_score = i, score
    return make_baseline(ok[best:best + n], mode)


# ---------------------------------------------------------------------------
# RepTracker: นับรอบและตัดช่วงของแต่ละรอบ
# ---------------------------------------------------------------------------
class RepTracker:
    """ป้อนเฟรมทีละเฟรม (FrameData หรือ None ถ้าตรวจจับไม่ได้)
    update() คืน Rep เมื่อจบ 1 รอบ มิฉะนั้นคืน None"""

    def __init__(self, preroll_s: float = 2.0, accept_partial: bool = False):
        self.accept_partial = accept_partial      # ใช้ตอนประเมินคลิปทดลองที่ตัดไม่ครบรอบ (ไม่เคยใช้ในเกม): นับรอบที่เริ่มกลางรอบ/จบไม่ถึงท่ายืน เท่าที่มีเฟรม
        self.phase = "READY"
        self.rep_count = 0
        self.tracking_lost = False
        self.preroll_s = preroll_s
        self._pre: list[FrameData] = []
        self._rep: list[FrameData] = []
        self._invalid = 0
        self._lost_since = None
        self._down_since = None
        self._down_n = 0
        self._prev_t = None
        self._last_end_t = -100.0
        self._skip_rep = False
        self.last_reject: str | None = None   # เหตุผลที่รอบล่าสุดไม่ถูกนับ (ให้แอปส่ง event rep_rejected) แล้วล้างเป็น None

    def reset(self):
        """ล้างสถานะชั่วคราว (พัก/กล้องหลุด/เทิร์นใหม่) แต่ **ไม่รีเซ็ตจำนวนรอบ** — rep_id ต้องไม่ซ้ำตลอดเซสชัน
        (ไม่งั้นชื่อคลิป/ประวัติเทิร์นชนกัน)"""
        count = self.rep_count
        self.__init__(self.preroll_s, self.accept_partial)
        self.rep_count = count

    def update(self, fd: FrameData | None, t: float):
        valid = fd is not None and np.isfinite(fd.rel)
        if self._prev_t is not None and t - self._prev_t > MAX_GAP_S:
            # ภาพขาดช่วงนาน (กล้องหลุด/ค้าง): ทิ้งรอบที่กำลังนับและประวัติก่อนหน้า กันนับรอบข้ามช่องว่าง
            if self.phase == "DOWN":
                self.last_reject = "gap"
            self.phase, self._rep, self._pre = "READY", [], []
            self._down_since, self._down_n, self._invalid = None, 0, 0
        self._prev_t = t
        if valid:
            self._lost_since = None
        elif self._lost_since is None:
            self._lost_since = t
        self.tracking_lost = self._lost_since is not None and (t - self._lost_since) >= LOST_S
        if self.phase == "DOWN":
            if not valid:
                self._invalid += 1
                self._rep.append(FrameData(t, np.full((33, 3), np.nan), np.zeros(33), float("nan"), None))
                return None
            self._rep.append(fd)
            if fd.rel > UP_LEVEL:
                return self._finish(t)
            if t - self._rep[0].t > MAX_REP_S:
                # ย่อค้างนานเกิน (นั่งพัก/คุกเข่า/ผูกเชือก): ไม่ปล่อย rep_start เปิดค้างตลอดไป และไม่นับตอนลุกขึ้นเป็นสควอช
                self.last_reject = "too_long"
                self.phase, self._rep, self._pre = "READY", [], [fd]
                self._down_since, self._down_n, self._invalid, self._skip_rep = None, 0, 0, False
                self._last_end_t = t
            return None
        if not valid:
            self._down_since, self._down_n = None, 0
            return None
        self._pre.append(fd)
        while self._pre and t - self._pre[0].t > self.preroll_s:
            self._pre.pop(0)
        if t - self._last_end_t < MIN_REP_GAP_S:
            return None
        if fd.rel < DOWN_LEVEL:
            if self._down_since is None:
                self._down_since, self._down_n = t, 0
            self._down_n += 1
            if self._down_n >= 2 and (t - self._down_since >= MIN_DOWN_S or fd.rel < FAST_DOWN_LEVEL):
                self.phase = "DOWN"
                # ย้อนหาจุดเริ่มลง: เฟรมล่าสุดที่ยังสูงกว่า DESCENT_START_LEVEL
                # ถ้าไม่มี (สควอชต่อเนื่อง ยืนขึ้นไม่สุดระหว่างรอบ) ใช้เฟรมล่าสุดที่ "ยืนขึ้นแล้ว" (> UP_LEVEL) แทน
                # — เดิมรอบแบบนี้ถูกทิ้งเงียบๆ (ทดลอง: ยืนถึงแค่ 0.94 นับได้ 1/5)
                k = None
                for level in (DESCENT_START_LEVEL, UP_LEVEL):
                    for i in range(len(self._pre) - 1, -1, -1):
                        if self._pre[i].rel >= level:
                            k = i
                            break
                    if k is not None:
                        break
                if k is None:               # ไม่เคยเห็นท่ายืนก่อนลง (เช่นคลิปเริ่มกลางรอบ) → ไม่นับรอบนี้
                    self._skip_rep = True
                    k = 0
                else:
                    self._skip_rep = False
                self._rep = list(self._pre[k:])
                self._invalid = 0
        else:
            self._down_since, self._down_n = None, 0
        return None

    def flush(self):
        """ปลายคลิป: ถ้ายังย่ออยู่ (คลิปตัดก่อนยืนสุด) และเปิด accept_partial → ส่งรอบเท่าที่มี (ใช้กับคลิปทดลองเท่านั้น)"""
        if not (self.accept_partial and self.phase == "DOWN" and len(self._rep) >= 5):
            return None
        rep = Rep(self._rep, self._invalid / max(len(self._rep), 1))
        self.phase, self._rep, self._pre = "READY", [], []
        if rep.invalid_frac > MAX_INVALID_FRAC:
            return None
        self.rep_count += 1
        return rep

    def _finish(self, t):
        rep = Rep(self._rep, self._invalid / max(len(self._rep), 1))
        self.phase = "READY"
        # เก็บเฟรมจบรอบ (ยืนขึ้นแล้ว) ไว้เป็นจุดเริ่มของรอบถัดไป เผื่อผู้เล่นย่อต่อทันทีโดยไม่ยืนตรงสุด
        self._pre = [self._rep[-1]] if self._rep else []
        self._rep = []
        self._down_since, self._down_n = None, 0
        self._last_end_t = t
        if self._skip_rep and not self.accept_partial:
            self.last_reject = "started_mid_rep"      # ไม่เคยเห็นท่ายืนก่อนลง
            return None
        if rep.frames and rep.frames[-1].t - rep.frames[0].t < MIN_REP_S:
            self.last_reject = "too_short"            # กระตุก 1-2 เฟรมที่ rel ตก แล้วกลับ (กฎ FAST_DOWN_LEVEL ต้องไม่เปิดช่องให้นับเป็นรอบ)
            return None
        if rep.invalid_frac > MAX_INVALID_FRAC:
            self.last_reject = "missing_data"         # ข้อมูลขาดเยอะ ไม่นับรอบ
            return None
        self.rep_count += 1
        return rep


# ---------------------------------------------------------------------------
# ตัวช่วยของเกณฑ์
# ---------------------------------------------------------------------------
def _conf(mode: str, *axes: str) -> str:
    q = AXIS_QUALITY[_check_mode(mode)]
    return min((q[a] for a in axes), key=lambda c: CONF_RANK[c])


def _res(cid, ok, conf, issues=None, span=None, value=None):
    return {
        "id": cid, "name": NAMES_TH[cid], "ok": ok, "confidence": conf,
        "issues": issues or [], "span_s": span, "value": value,
    }


def _span(t, mask):
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return None
    return [float(t[idx[0]]), float(t[idx[-1]])]


def _prep(rep: Rep):
    P, vis, t, rel = rep.arrays()
    F = features(P, vis)
    down = np.isfinite(rel) & (rel < DOWN_PHASE_REL)
    return P, vis, t, rel, F, down


def _med3(x):
    """มัธยฐาน 3 เฟรม (ข้ามค่า NaN) กันเฟรมเดียวที่โมเดลกระโดด (เช่น rel 1.0→0.4→0.68) ถูกนับเป็นจุดต่ำสุด"""
    x = np.asarray(x, float)
    out = x.copy()
    for i in range(len(x)):
        w = x[max(i - 1, 0):i + 2]
        w = w[np.isfinite(w)]
        out[i] = np.median(w) if w.size else np.nan
    return out


MIN_PLAUSIBLE_PHASE_S = 0.15   # ค่าตั้งต้น: ลง/ขึ้นเร็วกว่านี้ทางร่างกายเป็นไปไม่ได้ที่กล้อง ~10-30 fps → ถือว่าวัดไม่ได้ ไม่ใช่ผิด


def _bottom(rel):
    if not np.isfinite(rel).any():
        return None
    sm = _med3(rel)
    return int(np.nanargmin(sm)) if np.isfinite(sm).any() else None


def _delta(F, base, key):
    return F[key] - base.feat.get(key, np.nan)


def _unknown(cid, conf="low", why="วัดไม่ได้ (จุดที่ใช้มองไม่เห็น)"):
    return _res(cid, None, conf, [why])


# ---------------------------------------------------------------------------
# 10 เกณฑ์
# ---------------------------------------------------------------------------
def _head_delta(F, base):
    """มุมก้มศีรษะเทียบลำตัวที่เพิ่มจากท่ายืน: ใช้หูถ้าเห็น ไม่งั้นใช้จมูก (เทียบค่าฐานของจุดเดียวกัน)"""
    d_ear = _delta(F, base, "head_ear")
    d_nose = _delta(F, base, "head_nose")
    return np.where(np.isfinite(d_ear), d_ear, d_nose)


def check_01_head(rep, base, mode):
    if not base.fwd_known:
        return _unknown(1)
    _, _, t, _, F, down = _prep(rep)
    d = _head_delta(F, base)
    valid = down & np.isfinite(d)
    if not valid.any():
        return _unknown(1)
    bad = _sustained(t, valid & (d > TH["head_down_deg"]))
    conf = _conf(mode, "fwd")
    if bad.any():
        return _res(1, False, conf, ["ก้มหน้ามากเกินไป"], _span(t, bad), _val(t, d, valid))
    return _res(1, True, conf, value=_val(t, d, valid))


def check_02_chest(rep, base, mode):
    """proxy: วัดอกตรงๆ ไม่ได้ด้วย 33 จุด → ความเชื่อถือต่ำเสมอ (ไม่ถูกลงโทษ)"""
    _, _, t, _, F, down = _prep(rep)
    ratio = F["trunk_len"] / base.feat["trunk_len"]
    valid = down & np.isfinite(ratio)
    if not valid.any():
        return _unknown(2)
    bad = valid & (ratio < TH["chest_collapse_ratio"])
    if bad.any():
        return _res(2, False, "low", ["อกอาจยุบ/หลังค่อม (ประมาณจากความยาวลำตัว)"],
                    _span(t, bad), float(np.nanmin(ratio[valid])))
    return _res(2, True, "low", value=float(np.nanmin(ratio[valid])))


def check_03_torso(rep, base, mode):
    _, _, t, _, F, down = _prep(rep)
    lean = _delta(F, base, "lean") if base.fwd_known else np.full(len(t), np.nan)
    side = np.abs(_delta(F, base, "side"))
    lv = down & np.isfinite(lean)
    sv = down & np.isfinite(side)
    if not lv.any() and not sv.any():
        return _unknown(3)
    issues, spans, confs = [], [], []
    bad_l = _sustained(t, lv & (lean > TH["torso_lean_deg"]))
    bad_s = _sustained(t, sv & (side > TH["torso_side_deg"]))
    if bad_l.any():
        issues.append("โน้มลำตัวไปข้างหน้ามากเกินไป"); spans.append(_span(t, bad_l)); confs.append(_conf(mode, "fwd"))
    if bad_s.any():
        issues.append("ลำตัวเอียงไปด้านข้าง"); spans.append(_span(t, bad_s)); confs.append(_conf(mode, "lat"))
    val = _val(t, lean, lv) if lv.any() else None
    if issues:
        span = [min(s[0] for s in spans), max(s[1] for s in spans)]
        conf = max(confs, key=lambda c: CONF_RANK[c])
        return _res(3, False, conf, issues, span, val)
    conf = min([_conf(mode, "fwd")] * bool(lv.any()) + [_conf(mode, "lat")] * bool(sv.any()),
               key=lambda c: CONF_RANK[c])
    return _res(3, True, conf, value=val)


def check_04_hips(rep, base, mode):
    _, _, t, _, F, down = _prep(rep)
    tilt = np.abs(_delta(F, base, "hip_tilt"))
    shift = np.abs(_delta(F, base, "hip_shift"))
    tv, sv = down & np.isfinite(tilt), down & np.isfinite(shift)
    if not tv.any() and not sv.any():
        return _unknown(4)
    issues, spans = [], []
    bad_t = _sustained(t, tv & (tilt > TH["hip_tilt_m"]))
    bad_s = _sustained(t, sv & (shift > TH["hip_shift_m"]))
    if bad_t.any():
        issues.append("สะโพกสองข้างสูงไม่เท่ากัน"); spans.append(_span(t, bad_t))
    if bad_s.any():
        issues.append("สะโพกเลื่อนไปด้านข้าง"); spans.append(_span(t, bad_s))
    conf = _conf(mode, "lat", "up")
    val = _val(t, tilt, tv) if tv.any() else None        # ค่าที่ต่อเนื่องพอ (ไม่ใช่ยอดเฟรมเดียว) เหมือนข้อ 1,3,6,7
    if issues:
        return _res(4, False, conf, issues, [min(s[0] for s in spans), max(s[1] for s in spans)], val)
    return _res(4, True, conf, value=val)


def _min_run_n(t) -> int:
    """จำนวนเฟรมติดกันขั้นต่ำที่นับว่าไม่ใช่สัญญาณรบกวน (≥2 เฟรม และ ≥ knee_min_bad_s ไม่ผูก fps)"""
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 1 / 30
    return max(2, int(np.ceil(TH["knee_min_bad_s"] * 0.95 / max(dt, 1e-6))))


def _sustained_max(t, x, mask):
    """ค่าสูงสุดที่ "ยังคงอยู่ต่อเนื่อง" ≥ _min_run_n เฟรม = ค่าที่เกมใช้ตัดสินจริง (เทียบ x > เกณฑ์ ผ่าน _sustained)
    ต่างจากค่าสูงสุดรายเฟรมที่ยอด noise เฟรมเดียวก็ทำให้สูง — ใช้ใน aux_metrics เพื่อให้ค่าจูนตรงกับที่เกมตัดสิน"""
    n = _min_run_n(t)
    v = np.where(mask & np.isfinite(x), x, -np.inf)
    if len(v) < n:
        return None
    w = np.lib.stride_tricks.sliding_window_view(v, n).min(axis=1).max()
    return float(w) if np.isfinite(w) else None


def _val(t, x, mask):
    """ค่า value ของข้อ = ค่าที่ต่อเนื่องพอ (ตรงกับที่ตัดสิน) ถ้าไม่มีช่วงยาวพอใช้ค่าสูงสุดรายเฟรมแทน
    (เดิม value เป็นยอดเฟรมเดียว → ข้อที่ ok=True ยังโชว์ค่าเกินเกณฑ์ และคลิปแสดงตัวเลขเกินจริง)"""
    v = _sustained_max(t, x, mask)
    if v is not None:
        return v
    m = mask & np.isfinite(x)
    return float(np.nanmax(x[m])) if m.any() else None


def _sustained(t, mask):
    """กรองสัญญาณรบกวนเฟรมเดียว: ผิดต้อง "ติดกัน" ≥ knee_min_bad_s และอย่างน้อย 2 เฟรม ไม่งั้นถือว่าไม่ผิด; คืน mask เฉพาะช่วงที่ผ่าน
    (MediaPipe lite มีจุดกระโดดเป็นเฟรมๆ ที่หัว/เท้า — เดิมเฟรมเดียวก็โดนหักดาเมจ และ span_s ยาว 0 วินาที)"""
    out = np.zeros_like(mask)
    if not mask.any():
        return out
    min_n = _min_run_n(t)
    n, i = len(mask), 0
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]:
                j += 1
            if j - i >= min_n:                       # เฉพาะช่วงที่ "ติดกัน" ยาวพอ (เดิมเป็นผลรวมเวลา เฟรมโดดห่างกันก็นับ)
                out[i:j] = True
            i = j
        else:
            i += 1
    return out


def check_05_knees_front(rep, base, mode):
    _, _, t, _, F, down = _prep(rep)
    ratio_drop = base.feat["knee_ratio"] - F["knee_ratio"]
    inL = _delta(F, base, "knee_in_L")
    inR = _delta(F, base, "knee_in_R")
    rv = down & np.isfinite(ratio_drop)
    if not rv.any():
        return _unknown(5)
    bad_ratio = rv & (ratio_drop > TH["knee_ratio_drop"])
    bad_L = down & np.isfinite(inL) & (inL > TH["knee_in_m"])
    bad_R = down & np.isfinite(inR) & (inR > TH["knee_in_m"])
    flagged = bad_ratio | bad_L | bad_R
    conf = _conf(mode, "lat")
    val = float(np.nanmax(ratio_drop[rv]))
    flagged = _sustained(t, flagged)                # ใช้ตัวกรองเดียวกับข้ออื่น (ผิดต้องติดกันยาวพอ)
    if flagged.any():
        sL, sR = _sustained(t, bad_L).any(), _sustained(t, bad_R).any()
        issues = ["เข่าหุบเข้าด้านใน"]
        if sL and not sR:
            issues = ["เข่าซ้ายหุบเข้าด้านใน"]
        elif sR and not sL:
            issues = ["เข่าขวาหุบเข้าด้านใน"]
        return _res(5, False, conf, issues, _span(t, flagged), val)
    return _res(5, True, conf, value=val)


def check_06_shins(rep, base, mode):
    """ตัดสินเฉพาะหน้าแข้งเอียงมากเกินไป — ห้ามตั้งกฎ 'เข่าห้ามเลยปลายเท้า'"""
    if not base.fwd_known:
        return _unknown(6)
    _, _, t, _, F, down = _prep(rep)
    shin = np.abs(F["shin"])
    valid = down & np.isfinite(shin)
    if not valid.any():
        return _unknown(6)
    bad = _sustained(t, valid & (shin > TH["shin_deg"]))
    conf = _conf(mode, "fwd", "up")
    if bad.any():
        return _res(6, False, conf, ["หน้าแข้งเอียงไปข้างหน้ามากเกินไป"], _span(t, bad), _val(t, shin, valid))
    return _res(6, True, conf, value=_val(t, shin, valid))


def _feet_near_edge(rep: Rep, down) -> bool:
    ys = []
    for f, d in zip(rep.frames, down):
        if d and f.lm is not None:
            ys.append(max(f.lm[i][1] for i in (L_HEEL, R_HEEL, L_TOE, R_TOE)))
    return bool(ys) and float(np.mean(np.array(ys) >= FOOT_EDGE_Y)) >= FOOT_EDGE_FRAC


def check_07_feet(rep, base, mode):
    _, _, t, _, F, down = _prep(rep)
    hl = _delta(F, base, "heel_L")
    hr = _delta(F, base, "heel_R")
    lv, rv = (down & np.isfinite(hl)), (down & np.isfinite(hr))
    if not (lv.any() or rv.any()):
        return _unknown(7)
    bad_h = _sustained(t, (lv & (hl > TH["heel_lift_m"])) | (rv & (hr > TH["heel_lift_m"])))
    conf = _conf(mode, "up")
    if _feet_near_edge(rep, down):                  # เท้าหลุด/ชิดขอบภาพ → จุดส้น/ปลายเท้าเป็นแค่การเดาของโมเดล
        conf = "low"
    val = max(_val(t, x, m) for x, m in ((hl, lv), (hr, rv)) if m.any())
    if bad_h.any():
        return _res(7, False, conf, ["ส้นเท้ายกขึ้นจากพื้น"], _span(t, bad_h), val)
    return _res(7, True, conf, value=val)


def check_08_descent(rep, base, mode):
    _, _, t, rel, F, down = _prep(rep)
    ib = _bottom(rel)
    if ib is None or ib == 0:
        return _unknown(8)
    dur = float(t[ib] - t[0])
    if dur < MIN_PLAUSIBLE_PHASE_S:            # เร็วจนเป็นไปไม่ได้ = สัญญาณเพี้ยน → วัดไม่ได้
        return _unknown(8)
    conf = _conf(mode, "up")
    if dur < TH["descent_min_s"] - 1e-6:       # -1e-6 กันทศนิยมของ float ทำให้เวลาเท่าเกณฑ์พอดีถูกนับว่าผิด
        return _res(8, False, conf, ["ลงเร็วเกินไป ควบคุมจังหวะ"], [float(t[0]), float(t[ib])], dur)
    return _res(8, True, conf, value=dur)


def check_09_depth(rep, base, mode):
    _, _, t, rel, F, down = _prep(rep)
    drop = F["thigh_drop"]
    valid = np.isfinite(drop)
    if not valid.any():
        return _unknown(9)
    sm = _med3(np.where(valid, drop, np.nan))           # มัธยฐาน 3 เฟรม กันเฟรมเดียวที่เพี้ยน (ทั้งตื้นเกินจริงและลึกเกินจริง)
    ib = int(np.nanargmin(sm))
    val = float(sm[ib])
    conf = _conf(mode, "up")
    span = [float(t[max(ib - 3, 0)]), float(t[min(ib + 3, len(t) - 1)])]
    if val > TH["depth_hip_above_knee_m"]:
        return _res(9, False, conf, ["ย่อไม่ลึกพอ สะโพกยังสูงกว่าเข่า"], span, val)
    if val < -TH["depth_too_deep_m"]:
        return _res(9, False, conf, ["ย่อลึกเกินไป สะโพกต่ำกว่าเข่าเกินเกณฑ์"], span, val)
    return _res(9, True, conf, value=val)


def check_10_ascent(rep, base, mode):
    _, _, t, rel, F, down = _prep(rep)
    ib = _bottom(rel)
    if ib is None or ib >= len(t) - 1:
        return _unknown(10)
    dur = float(t[-1] - t[ib])
    if dur < MIN_PLAUSIBLE_PHASE_S:
        return _unknown(10)
    issues, spans, confs = [], [], []
    if dur < TH["ascent_min_s"] - 1e-6:
        issues.append("ลุกขึ้นเร็วเกินไป ควบคุมจังหวะ")
        spans.append([float(t[ib]), float(t[-1])]); confs.append(_conf(mode, "up"))
    if base.fwd_known:
        lean = F["lean"]
        mid_rel = (rel[ib] + 1.0) / 2
        after = np.flatnonzero((np.arange(len(t)) > ib) & np.isfinite(rel) & (rel >= mid_rel))
        if after.size and np.isfinite(lean[ib]) and np.isfinite(lean[after[0]]):
            gain = float(lean[after[0]] - lean[ib])
            if gain > TH["ascent_lean_gain_deg"]:
                issues.append("สะโพกขึ้นก่อนไหล่ ลำตัวโน้มไปข้างหน้าตอนลุก")
                spans.append([float(t[ib]), float(t[after[0]])]); confs.append(_conf(mode, "fwd"))
    conf = _conf(mode, "up") if not issues else max(confs, key=lambda c: CONF_RANK[c])
    if issues:
        return _res(10, False, conf, issues, [min(s[0] for s in spans), max(s[1] for s in spans)], dur)
    return _res(10, True, conf, value=dur)


def check_11_stance(rep, base, mode):
    """ระยะเท้า (เกณฑ์เทรนเนอร์): ระยะข้อเท้า÷ระยะไหล่ ตอนยืน (เฟรมที่ตัวสูงสุด 25% ของรอบ) ต้องอยู่ช่วง stance_ratio_min..max
    วัดระยะ 3 มิติในแกนผู้เล่น (ไม่ขึ้นกับทิศกล้อง) เทียบกับไหล่ของคนเดียวกัน"""
    P, vis, t, rel = rep.arrays()
    ok_v = (np.isfinite(rel) & (vis[:, L_ANK] >= 0.5) & (vis[:, R_ANK] >= 0.5)
            & (vis[:, L_SH] >= 0.5) & (vis[:, R_SH] >= 0.5))
    if ok_v.sum() < 3:
        return _unknown(11)
    idx = np.flatnonzero(ok_v)
    top = idx[rel[idx] >= np.quantile(rel[idx], 0.75)]
    ank = np.linalg.norm(P[top, L_ANK] - P[top, R_ANK], axis=1)
    sh = np.linalg.norm(P[top, L_SH] - P[top, R_SH], axis=1)
    good = np.isfinite(ank) & np.isfinite(sh) & (sh > 0.05)
    if good.sum() < 3:
        return _unknown(11)
    ratio = float(np.median(ank[good] / sh[good]))
    span = [float(t[top[good][0]]), float(t[top[good][-1]])]
    conf = _conf(mode, "lat")
    if ratio > TH["stance_ratio_max"]:
        return _res(11, False, conf, ["เท้ากางกว้างเกินไหล่"], span, ratio)
    if ratio < TH["stance_ratio_min"]:
        return _res(11, False, conf, ["เท้าชิดกันเกินไป"], span, ratio)
    return _res(11, True, conf, value=ratio)


CHECKS = (
    check_01_head, check_02_chest, check_03_torso, check_04_hips, check_05_knees_front,
    check_06_shins, check_07_feet, check_08_descent, check_09_depth, check_10_ascent,
    check_11_stance,
)


# ---------------------------------------------------------------------------
# ประเมินทั้งรอบ / ลงโทษ / payload ส่งเกม
# ---------------------------------------------------------------------------
def evaluate_rep(rep: Rep, base: Baseline, mode: str | None = None) -> list:
    """ประเมินครบ 11 ข้อตอนจบรอบ ข้อหนึ่งพังไม่ล้มทั้งเกม"""
    mode = mode or base.mode
    use_profile(mode)
    out = []
    for i, fn in enumerate(CHECKS, start=1):
        try:
            out.append(fn(rep, base, mode))
        except Exception as exc:                      # noqa: BLE001
            r = _unknown(i, "low", f"ข้อผิดพลาดภายใน: {type(exc).__name__}")
            out.append(r)
    return out


def penalties(results: list) -> list:
    """เฉพาะข้อที่ผิดจริง (ok=False) ความเชื่อถือ >= medium และเป็นข้อที่นับโทษ (PENALIZED_IDS)"""
    return [r for r in results if r["ok"] is False and CONF_RANK[r["confidence"]] >= CONF_RANK["medium"]
            and (PENALIZED_IDS is None or r["id"] in PENALIZED_IDS)]


def rep_quality(results: list) -> tuple[str, float]:
    """PERFECT (ไม่มีข้อผิด)=ดาเมจเต็ม / GOOD (ผิด 1 ข้อ)=ลดครึ่ง / BAD (ผิด 2 ข้อขึ้นไป)=0"""
    n = len(penalties(results))
    if n == 0:
        return "PERFECT", 1.0
    if n == 1:
        return "GOOD", 0.5
    return "BAD", 0.0


def _py(x):
    if isinstance(x, (np.floating,)):
        return None if not np.isfinite(x) else float(x)
    if isinstance(x, float):
        return None if not math.isfinite(x) else x
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (list, tuple)):
        return [_py(i) for i in x]
    if isinstance(x, dict):
        return {k: _py(v) for k, v in x.items()}
    return x


def aux_metrics(rep: Rep, base: Baseline) -> dict:
    """ค่าที่วัดได้ของทุกเงื่อนไข (key = ชื่อใน TH ที่ใช้เทียบ) ไว้ใช้จูนค่า — ไม่ใช้ตัดสินในเกม
    (ข้อที่มีหลายเงื่อนไข เช่น ลำตัว/สะโพก/เข่า/จังหวะขึ้น ต้องดูค่าแยกถึงรู้ว่าเงื่อนไขไหนทำให้ติด)"""
    P, vis, t, rel, F, down = _prep(rep)

    def mx(x, mask=down):
        """ค่าสูงสุดที่ต่อเนื่องพอ (ตรงกับตัวกรอง _sustained ที่เกมใช้ตัดสิน)"""
        return _sustained_max(t, x, mask)

    def mn(x, mask=down):
        m = mask & np.isfinite(x)
        return float(np.nanmin(x[m])) if m.any() else None

    a = {}
    a["head_down_deg"] = mx(_head_delta(F, base)) if base.fwd_known else None
    a["chest_collapse_ratio"] = mn(F["trunk_len"] / base.feat["trunk_len"])
    a["torso_lean_deg"] = mx(_delta(F, base, "lean")) if base.fwd_known else None
    a["torso_side_deg"] = mx(np.abs(_delta(F, base, "side")))
    a["hip_tilt_m"] = mx(np.abs(_delta(F, base, "hip_tilt")))
    a["hip_shift_m"] = mx(np.abs(_delta(F, base, "hip_shift")))
    a["knee_ratio_drop"] = mx(base.feat["knee_ratio"] - F["knee_ratio"])
    kin = [v for v in (mx(_delta(F, base, "knee_in_L")), mx(_delta(F, base, "knee_in_R"))) if v is not None]
    a["knee_in_m"] = max(kin) if kin else None
    a["shin_deg"] = mx(np.abs(F["shin"])) if base.fwd_known else None
    hh = [v for v in (mx(_delta(F, base, "heel_L")), mx(_delta(F, base, "heel_R"))) if v is not None]
    a["heel_lift_m"] = max(hh) if hh else None
    ib = _bottom(rel)
    a["descent_min_s"] = float(t[ib] - t[0]) if ib is not None and ib > 0 else None
    drop = F["thigh_drop"]
    a["depth_hip_above_knee_m"] = float(np.nanmin(drop)) if np.isfinite(drop).any() else None
    a["ascent_min_s"] = float(t[-1] - t[ib]) if ib is not None and ib < len(t) - 1 else None
    a["ascent_lean_gain_deg"] = None
    if ib is not None and base.fwd_known and ib < len(t) - 1:
        mid_rel = (rel[ib] + 1.0) / 2
        after = np.flatnonzero((np.arange(len(t)) > ib) & np.isfinite(rel) & (rel >= mid_rel))
        lean = F["lean"]
        if after.size and np.isfinite(lean[ib]) and np.isfinite(lean[after[0]]):
            a["ascent_lean_gain_deg"] = float(lean[after[0]] - lean[ib])
    return a


def _fmt_pair(v, limit, scale=1.0):
    """แสดงค่าที่วัดได้กับเกณฑ์ ถ้าปัดแล้วเท่ากัน (เช่น 50° vs 50°) ให้ทศนิยม 1 ตำแหน่ง ไม่งั้นผู้เล่นเห็น "50° (ควรไม่เกิน 50°)" """
    a, b = v * scale, limit * scale
    return (f"{a:.1f}", f"{b:.1f}") if f"{a:.0f}" == f"{b:.0f}" else (f"{a:.0f}", f"{b:.0f}")


def _fmt_time(v, limit):
    """วินาที 2 ตำแหน่ง แต่ถ้าปัดแล้วเท่ากับเกณฑ์ใช้ 3 ตำแหน่ง (กัน "0.40 (ควรอย่างน้อย 0.40)")"""
    a, b = f"{v:.2f}", f"{limit:.2f}"
    return (f"{v:.3f}", f"{limit:.3f}") if a == b else (a, b)


def detail_text_tech(r: dict) -> str | None:
    """ข้อความเชิงเทคนิค (องศา/เกณฑ์) ไว้จูนและดีบั๊กเท่านั้น — ผู้เล่นไม่ควรเห็น (ใช้ detail_text แทน)"""
    v, i, cid = r.get("value"), " ".join(r.get("issues") or []), r["id"]
    if v is None:
        return None
    if cid == 1:
        a, b = _fmt_pair(v, TH["head_down_deg"])
        return f"ก้มหน้าเพิ่ม {a}° (ควรไม่เกิน {b}°)"
    if cid == 3 and "โน้ม" in i:
        a, b = _fmt_pair(v, TH["torso_lean_deg"])
        return f"โน้มลำตัวเพิ่ม {a}° (ควรไม่เกิน {b}°)"
    if cid == 4 and "ไม่เท่ากัน" in i:
        return f"สะโพกสองข้างสูงต่างกัน {v * 100:.0f} ซม."
    if cid == 6:
        a, b = _fmt_pair(v, TH["shin_deg"])
        return f"หน้าแข้งเอียง {a}° (ควรไม่เกิน {b}°)"
    if cid == 7:
        return f"ส้นเท้ายก {v * 100:.0f} ซม."
    if cid == 8:
        return "ลงใช้ %s วินาที (ควรอย่างน้อย %s)" % _fmt_time(v, TH["descent_min_s"])
    if cid == 9 and "ลึกเกิน" in i:
        return f"สะโพกต่ำกว่าเข่า {abs(v) * 100:.0f} ซม. (ควรไม่เกิน {TH['depth_too_deep_m'] * 100:.0f} ซม.)"
    if cid == 9:
        a, b = _fmt_pair(v, TH["depth_hip_above_knee_m"], 100)
        return f"สะโพกยังสูงกว่าเข่า {a} ซม. (ควรไม่เกิน {b})"
    if cid == 10 and "เร็ว" in i:
        return "ขึ้นใช้ %s วินาที (ควรอย่างน้อย %s)" % _fmt_time(v, TH["ascent_min_s"])
    return None

# ---- ข้อความที่ผู้เล่นอ่านเข้าใจ (ไม่ใช้องศา) -----------------------------------------------------------
# ทุกมุมในระบบวัดในแกนของ "ตัวผู้เล่นเอง" ไม่ใช่แกนของภาพ: up = ข้อเท้า→สะโพกตอนยืนตรง, fwd = ส้น→ปลายเท้า,
# lat = สะโพกซ้าย→ขวา; ข้อศีรษะ/ลำตัวโน้มวัดเป็น "ที่เพิ่มขึ้นจากท่ายืนของคนนั้น" ส่วนหน้าแข้งวัดจากแนวดิ่งของคนนั้น
# ตัวเลของศาแบบนี้ผู้เล่นเทียบกับร่างกายตัวเองไม่ได้ → แปลงเป็น "ทิศ + มากน้อย + ต้องแก้อีกแค่ไหน" ด้วยคำพูดธรรมดา
# (ระดับตัดจากสัดส่วนที่เกินเกณฑ์: ≤25% เล็กน้อย, ≤75% พอสมควร, เกินกว่านั้น มาก — เป็นค่าประมาณให้อ่านง่าย ไม่ใช่เกณฑ์ตัดสิน)
_LEVEL_ADJ = {1: "เกินไปนิดหน่อย", 2: "เกินไปพอสมควร", 3: "เกินไปมาก"}   # "เกินไป…" = เกินเกณฑ์เท่าไร ไม่ใช่บอกว่าท่าผิดน้อย
_LEVEL_ADV = {1: "อีกนิด", 2: "อีกพอสมควร", 3: "อีกมาก"}


def _level(ratio: float) -> int:
    return 1 if ratio <= 0.25 else (2 if ratio <= 0.75 else 3)


def detail_text(r: dict) -> str | None:
    """บอกผู้เล่นว่า "ผิดทางไหน มากน้อยแค่ไหน ต้องขยับอีกเท่าไร" เป็นคำธรรมดา (แสดงในคลิป) ไม่ใช้องศา"""
    v, i, cid = r.get("value"), " ".join(r.get("issues") or []), r["id"]
    if v is None:
        return None

    def over(limit):                                   # เกินเกณฑ์กี่ส่วน (สำหรับข้อที่ยิ่งมากยิ่งผิด)
        return _level(max(v - limit, 0.0) / max(abs(limit), 1e-6))

    def under(limit):                                  # ต่ำกว่าเกณฑ์กี่ส่วน (สำหรับเวลาที่ต้องไม่สั้นเกินไป)
        return _level(max(limit - v, 0.0) / max(abs(limit), 1e-6))

    if cid == 1:
        k = over(TH["head_down_deg"])
        return f"ก้มหน้า{_LEVEL_ADJ[k]} → เงยหน้ามองตรงไปข้างหน้า{_LEVEL_ADV[k]}"
    if cid == 3 and "โน้ม" in i:
        k = over(TH["torso_lean_deg"])
        return f"ตัวโน้มไปข้างหน้า{_LEVEL_ADJ[k]} → ยืดอกขึ้น ตั้งตัวให้ตรง{_LEVEL_ADV[k]}"
    if cid == 4 and "ไม่เท่ากัน" in i:
        k = over(TH["hip_tilt_m"])
        return f"สะโพกสองข้างสูงต่ำต่างกัน{_LEVEL_ADJ[k]} → ถ่ายน้ำหนักให้เท่ากันสองข้าง"
    if cid == 6:
        k = over(TH["shin_deg"])
        return f"หน้าแข้งเอียงไปข้างหน้า{_LEVEL_ADJ[k]} → ส่งสะโพกไปข้างหลัง{_LEVEL_ADV[k]}"
    if cid == 7:
        k = over(TH["heel_lift_m"])
        return f"ส้นเท้ายกจากพื้น{_LEVEL_ADJ[k]} → กดส้นเท้าลงให้ติดพื้น"
    if cid == 8:
        k = under(TH["descent_min_s"])
        return f"ลงเร็วไป (ใช้เวลาแค่ {v:.2f} วินาที) → ย่อลงให้ช้าลง{_LEVEL_ADV[k]}"
    if cid == 9 and "ลึกเกิน" in i:
        less = max(-v - TH["depth_too_deep_m"], 0.0) * 100
        return f"ย่อลึกไปหน่อย → ลงแค่ต้นขาขนานพื้นก็พอ ไม่ต้องลึกกว่านี้ (สะโพกต่ำกว่าเข่าเกินเกณฑ์ประมาณ {max(less, 1):.0f} ซม.)"
    if cid == 9:
        more = max(v - TH["depth_hip_above_knee_m"], 0.0) * 100
        return f"ย่อยังไม่ลึกพอ → ย่อลงไปอีกประมาณ {max(more, 1):.0f} ซม."
    if cid == 10 and "เร็ว" in i:
        k = under(TH["ascent_min_s"])
        return f"ลุกเร็วไป (ใช้เวลาแค่ {v:.2f} วินาที) → ดันตัวขึ้นให้ช้าลง{_LEVEL_ADV[k]}"
    return None


def _safe_text(fn, r):
    """ข้อความเสริมพังต้องไม่ทำให้ event rep หาย (ข้อความหลัก what_wrong/how_to_fix ยังอยู่)"""
    try:
        return fn(r)
    except Exception:                                 # noqa: BLE001
        return None


def _safe_aux(rep, base):
    """aux ไว้จูนเกณฑ์เท่านั้น — พังต้องไม่ทำให้ event rep หาย"""
    if base is None:
        return None
    try:
        return aux_metrics(rep, base)
    except Exception:                                 # noqa: BLE001
        return None


def rep_payload(rep_id: int, rep: Rep, results: list, clip_path: str | None = None, base: Baseline | None = None) -> dict:
    """dict ที่แปลงเป็น JSON ได้ ส่งให้เกม (annotations = ข้อความที่ใช้โชว์ตามช่วงเวลาในคลิป)"""
    quality, damage = rep_quality(results)
    pen = penalties(results)
    t0 = rep.frames[0].t if rep.frames else None
    t1 = rep.frames[-1].t if rep.frames else None
    annotations = []
    t_bottom = None
    if rep.frames:
        _, _, tt, rr = rep.arrays()
        if np.isfinite(rr).any():
            t_bottom = float(tt[int(np.nanargmin(rr))])
    for r in pen:
        if r["span_s"]:
            s0, s1 = r["span_s"]
            # จุดที่ผิดชัดสุด (ใช้หยุดภาพในคลิป): ส่วนใหญ่ผิดตอนอยู่ต่ำสุด ถ้าอยู่นอกช่วงให้ใช้กลางช่วง
            peak = t_bottom if (t_bottom is not None and s0 <= t_bottom <= s1) else (s0 + s1) / 2
            annotations.append({
                "check_id": r["id"], "name": r["name"],
                "start_s": s0, "end_s": s1, "peak_s": peak,
                "what_wrong": "; ".join(r["issues"]), "detail": _safe_text(detail_text, r), "detail_tech": _safe_text(detail_text_tech, r),
                "how_to_fix": tip_for(r),
            })
    # ข้อที่ "นับโทษ" (PENALIZED_IDS) แต่วัดไม่ได้ในรอบนี้ (ok=None): correct=true ในกรณีนี้แปลว่า "ไม่พบความผิด" ไม่ใช่ "ตรวจแล้วถูก"
    # → เกมที่อยากเข้มงวดดูฟิลด์นี้ได้ (ไม่เปลี่ยน ok/correct ใดๆ) — พบ 1/198 รอบในคลิปทดสอบ
    unmeasured_pen = [r["id"] for r in results if r.get("ok") is None and (PENALIZED_IDS is None or r["id"] in PENALIZED_IDS)]
    return _py({
        "rep_id": rep_id, "correct": not pen, "quality": quality, "damage": damage,
        "t_start_s": t0, "t_end_s": t1, "clip": clip_path,
        "penalty_ids": [r["id"] for r in pen],
        "unmeasured_penalized_ids": unmeasured_pen,
        "annotations": annotations, "checks": results, "aux": _safe_aux(rep, base),
    })


def live_flags(fd: FrameData, base: Baseline, mode: str | None = None) -> dict:
    """แจ้งเตือนสดรายเฟรมเฉพาะข้อที่ดูได้ทันที: คืน {ชื่อข้อ: [landmark ids ที่ควรวาดแดง]}"""
    if fd is None or not np.isfinite(fd.rel) or fd.rel >= DOWN_PHASE_REL:
        return {}
    mode = mode or base.mode
    use_profile(mode)
    F = features(fd.P[None], fd.vis[None])
    g = lambda k: F[k][0]
    flags = {}
    drop = base.feat["knee_ratio"] - g("knee_ratio")
    inL, inR = g("knee_in_L") - base.feat["knee_in_L"], g("knee_in_R") - base.feat["knee_in_R"]
    if np.isfinite(drop) and drop > TH["knee_ratio_drop"]:
        flags["เข่าหุบ"] = [L_KNEE, R_KNEE]
    elif np.isfinite(inL) and inL > TH["knee_in_m"]:
        flags["เข่าซ้ายหุบ"] = [L_KNEE]
    elif np.isfinite(inR) and inR > TH["knee_in_m"]:
        flags["เข่าขวาหุบ"] = [R_KNEE]
    if abs(g("hip_tilt") - base.feat["hip_tilt"]) > TH["hip_tilt_m"]:
        flags["สะโพกเอียง"] = [L_HIP, R_HIP]
    # แสดงเฉพาะข้อที่ตอนจบรอบจะถูกนับโทษได้จริง (confidence ≥ medium) ไม่งั้นผู้เล่นเห็นแดงแต่ไม่โดนหัก — สับสน
    feet_edge = fd.lm is not None and max(fd.lm[i][1] for i in (L_HEEL, R_HEEL, L_TOE, R_TOE)) >= FOOT_EDGE_Y
    if not feet_edge:
        if g("heel_L") - base.feat["heel_L"] > TH["heel_lift_m"]:
            flags["ส้นซ้ายยก"] = [L_HEEL]
        if g("heel_R") - base.feat["heel_R"] > TH["heel_lift_m"]:
            flags["ส้นขวายก"] = [R_HEEL]
    if (base.fwd_known and CONF_RANK[_conf(mode, "fwd")] >= CONF_RANK["medium"]
            and g("lean") - base.feat["lean"] > TH["torso_lean_deg"]):
        flags["ลำตัวโน้ม"] = [L_SH, R_SH]
    return flags


class LiveFlagFilter:
    """กันป้ายแจ้งเตือนสดกระพริบจาก noise รายเฟรม: แสดงข้อไหนเมื่อเจอต่อเนื่องอย่างน้อย min_s วินาที"""

    def __init__(self, min_s: float | None = None):
        self.min_s = TH_STRICT["knee_min_bad_s"] if min_s is None else min_s
        self._since: dict = {}

    def reset(self):
        self._since.clear()

    def update(self, flags: dict, t: float) -> dict:
        self._since = {k: self._since.get(k, t) for k in flags}
        return {k: v for k, v in flags.items() if t - self._since[k] >= self.min_s}
