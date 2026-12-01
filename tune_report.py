"""tune_report.py — ช่วยจูนค่า TH จากคลิปที่ติดป้ายแล้ว (อ่านวิธีใช้ใน TUNING.md)

ตั้งชื่อไฟล์คลิป (ในโฟลเดอร์เดียว ถ่ายมุมกล้องเดียวกัน กล้องตั้งนิ่ง):
    good_<อะไรก็ได้>.mp4        = ท่าถูกทุกข้อ
    bad<ID>_<อะไรก็ได้>.mp4     = ตั้งใจทำผิดข้อ <ID> (1-10) เช่น bad5_knee_p1.mp4 (เข่าหุบ)
ใช้: .venv\\Scripts\\python.exe tune_report.py <โฟลเดอร์คลิป> [front|oblique]
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import re
import sys
from pathlib import Path

import numpy as np

import clip_test as ct
import squat_criteria as sc

# ข้อ → เงื่อนไขทั้งหมดของข้อนั้น [(ชื่อ key ใน TH/aux, ทิศ: "high" = ค่ามากเกินคือผิด / "low" = ค่าน้อยเกินคือผิด, หน่วย)]
# (เดิมใช้ value ของข้อ ซึ่งข้อ 3, 4, 5, 10 บอกได้แค่เงื่อนไขเดียว → ตอนนี้ใช้ค่า aux ของทุกเงื่อนไข)
MAP = {
    1: [("head_down_deg", "high", "องศา")],
    2: [("chest_collapse_ratio", "low", "สัดส่วน")],
    3: [("torso_lean_deg", "high", "องศา"), ("torso_side_deg", "high", "องศา")],
    4: [("hip_tilt_m", "high", "เมตร"), ("hip_shift_m", "high", "เมตร")],
    5: [("knee_ratio_drop", "high", "สัดส่วน"), ("knee_in_m", "high", "เมตร")],
    6: [("shin_deg", "high", "องศา")],
    7: [("heel_lift_m", "high", "เมตร")],
    8: [("descent_min_s", "low", "วินาที")],
    9: [("depth_hip_above_knee_m", "high", "เมตร")],
    10: [("ascent_min_s", "low", "วินาที"), ("ascent_lean_gain_deg", "high", "องศา")],
}


def collect(folder: Path, mode: str):
    data = {key: {"good": [], "bad": []} for conds in MAP.values() for key, _, _ in conds}
    for f in sorted(folder.glob("*.mp4")):
        m = re.match(r"(good|bad(\d+))_", f.name, re.I)
        if not m:
            print(f"ข้าม {f.name} (ชื่อไม่ขึ้นต้นด้วย good_ หรือ bad<ID>_)")
            continue
        out = ct.run(str(f), mode, verbose=False)
        if not out.get("reps"):
            print(f"{f.name}: นับรอบไม่ได้ ({out.get('error', 'ไม่มีรอบที่สมบูรณ์')})")
            continue
        label = "good" if m.group(1).lower() == "good" else int(m.group(2))
        for rep in out["reps"]:
            aux = rep.get("aux") or {}
            ids = MAP.keys() if label == "good" else ([label] if label in MAP else [])
            for cid in ids:
                for key, _, _ in MAP[cid]:
                    if aux.get(key) is not None:
                        data[key]["good" if label == "good" else "bad"].append(aux[key])
        print(f"{f.name}: {len(out['reps'])} รอบ ({'ถูก' if label == 'good' else 'ผิดข้อ ' + str(label)})")
    return data


def best_threshold(good, bad, direction):
    """เลือกค่าที่ทำให้จัดผิดน้อยสุด (ถ้าเสมอ เลือกค่าที่ false alarm น้อยกว่า)"""
    vals = sorted(set(good + bad))
    cands = [(a + b) / 2 for a, b in zip(vals, vals[1:])] or vals
    best = None
    for th in cands:
        if direction == "high":
            fa = sum(v > th for v in good); miss = sum(v <= th for v in bad)
        else:
            fa = sum(v < th for v in good); miss = sum(v >= th for v in bad)
        score = (fa + miss, fa)
        if best is None or score < best[0]:
            best = (score, th, fa, miss)
    return best[1], best[2], best[3]


def main():
    folder = Path(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "oblique"
    data = collect(folder, mode)
    print("\n=== สรุปต่อข้อ (ค่า = aux ต่อเงื่อนไข: ค่าสูงสุดที่ต่อเนื่องพอ ตรงกับที่เกมตัดสินจริง) ===")
    for cid, key, direction, unit in [(c, *k) for c, conds in MAP.items() for k in conds]:
        g, b = data[key]["good"], data[key]["bad"]
        cur = sc.th_for(mode)[key]
        print(f"\nข้อ {cid} {sc.NAMES_TH[cid]}  [ค่าที่ใช้จริงของโหมด {mode}: {key} = {cur} {unit}, "
              f"ผิดเมื่อค่า{'มากกว่า' if direction == 'high' else 'น้อยกว่า'}]")
        if not g and not b:
            print("  ไม่มีข้อมูล"); continue
        fmt = lambda a: f"n={len(a)} min={min(a):.3f} median={np.median(a):.3f} max={max(a):.3f}" if a else "n=0"
        print(f"  ท่าถูก : {fmt(g)}\n  ท่าผิด : {fmt(b)}")
        if g:
            fa = sum((v > cur) if direction == "high" else (v < cur) for v in g)
            print(f"  ที่ค่าปัจจุบัน: ท่าถูกถูกแจ้งผิด {fa}/{len(g)}", end="")
            if b:
                hit = sum((v > cur) if direction == "high" else (v < cur) for v in b)
                print(f" | จับท่าผิดได้ {hit}/{len(b)}", end="")
            print()
        if g and b:
            th, fa, miss = best_threshold(g, b, direction)
            print(f"  เสนอ: {th:.3f}  (ที่ค่านี้ แจ้งผิดเกิน {fa}/{len(g)}, จับพลาด {miss}/{len(b)})")
            sep = (max(g) < min(b)) if direction == "high" else (min(g) > max(b))
            print("  สองกลุ่ม" + ("แยกกันชัด" if sep else "ซ้อนทับกัน → ข้อนี้วัดแยกยาก ลองลด confidence ของข้อนี้ในมุมกล้องนี้"))
        elif g:
            edge = max(g) if direction == "high" else min(g)
            print(f"  (ยังไม่มีคลิปผิดข้อนี้) ค่าต้องอยู่{'เหนือ' if direction == 'high' else 'ใต้'} {edge:.3f} เป็นอย่างน้อย (ขอบของท่าถูก)")
    print(f"\nเสร็จ — แก้ค่าใน TH_MODE[\"{mode}\"] ของ squat_criteria.py (ถ้าแก้ที่ TH ด้านบน ค่าที่ TH_MODE ทับไว้จะไม่เปลี่ยน)"
          " แล้วรัน test_synthetic.py กับ tune_report.py ซ้ำ")


if __name__ == "__main__":
    main()
