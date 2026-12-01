"""tune_from_eval.py — เสนอค่า TH จากผล eval_dataset.py (eval_results.json) แยกตามมุมกล้อง

หลักการ (ตามคู่มือ TUNING.md ข้อ 4): ลดการแจ้งผิดตอนทำถูกก่อน
  ค่าเสนอ = เปอร์เซ็นไทล์ที่ GOOD_PCT ของ "รอบท่าถูก" (ค่าตั้งต้น 90 → ท่าถูกโดนแจ้งผิดราว 10%)
  แล้วรายงานว่าที่ค่านั้นจับ "รอบท่าผิด" ได้กี่ % และแยกสองกลุ่มได้ดีแค่ไหน (AUC: 0.5 = แยกไม่ได้, 1.0 = แยกชัด)
ข้อควรระวัง: ป้าย good/bad เป็นของผู้สร้างชุดข้อมูล (แบบรวม ไม่บอกข้อ) ยังไม่ได้ผู้รู้ท่าสควอชยืนยัน
ใช้: .venv\\Scripts\\python.exe tune_from_eval.py [GOOD_PCT]
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import json
import re
import sys
from collections import defaultdict

import numpy as np

import squat_criteria as sc

GOOD_PCT = float(sys.argv[1]) if len(sys.argv) > 1 else 90.0
# TH key → ทิศ: "high" = ค่ามากเกินคือผิด / "low" = ค่าน้อยเกินคือผิด
DIRECTION = {
    "head_down_deg": "high", "chest_collapse_ratio": "low", "torso_lean_deg": "high", "torso_side_deg": "high",
    "hip_tilt_m": "high", "hip_shift_m": "high", "knee_ratio_drop": "high", "knee_in_m": "high",
    "shin_deg": "high", "heel_lift_m": "high", "descent_min_s": "low", "depth_hip_above_knee_m": "high",
    "ascent_min_s": "low", "ascent_lean_gain_deg": "high",
}


def auc(good, bad, direction):
    """P(ค่าของรอบผิด 'แย่กว่า' ค่าของรอบถูก) — เสมอนับครึ่ง"""
    g, b = np.array(good), np.array(bad)
    if direction == "low":
        g, b = -g, -b
    cmp = (b[:, None] > g[None, :]).mean() + 0.5 * (b[:, None] == g[None, :]).mean()
    return float(cmp)


def load():
    res = json.load(open("eval_results.json", encoding="utf-8"))
    data = defaultdict(lambda: defaultdict(lambda: {"good": [], "bad": []}))   # view → key → good/bad values
    for r in res:
        m = re.match(r"subject_\d+_squat_(good|bad)_(\w+)\.mp4", r["file"])
        if not m:
            continue
        for rep in r.get("reps", []):
            for k, v in (rep.get("aux") or {}).items():
                if v is not None:
                    data[m.group(2)][k][m.group(1)].append(v)
    return data


def main():
    data = load()
    suggestions = {}
    for view, keys in data.items():
        print(f"\n=== มุม {view} (เสนอที่เปอร์เซ็นไทล์ {GOOD_PCT:g} ของท่าถูก) ===")
        print(f"{'TH key':<26}{'ปัจจุบัน':>9}{'ถูก n':>7}{'ถูก P50':>9}{'เสนอ':>9}{'ถูกโดนจับ':>11}{'ผิดโดนจับ':>11}{'AUC':>6}")
        suggestions[view] = {}
        for k in DIRECTION:
            if k not in keys:
                continue
            g, b, d = keys[k]["good"], keys[k]["bad"], DIRECTION[k]
            if len(g) < 10:
                continue
            p = GOOD_PCT if d == "high" else 100 - GOOD_PCT
            sug = float(np.percentile(g, p))
            cur = sc.th_for({'front': 'front', 'diagonal': 'oblique'}.get(view, view))[k]
            hit = lambda arr, th: 100 * np.mean([(v > th) if d == "high" else (v < th) for v in arr]) if arr else float("nan")
            a = auc(g, b, d) if b else float("nan")
            suggestions[view][k] = {"suggest": round(sug, 4), "good_flag_pct": round(hit(g, sug), 1),
                                    "bad_flag_pct": round(hit(b, sug), 1), "auc": round(a, 2)}
            print(f"{k:<26}{cur:>9.3g}{len(g):>7}{np.median(g):>9.3g}{sug:>9.3g}{hit(g, sug):>10.0f}%{hit(b, sug):>10.0f}%{a:>6.2f}")
    json.dump(suggestions, open("tune_suggestions.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\nเขียน tune_suggestions.json แล้ว")


if __name__ == "__main__":
    main()
