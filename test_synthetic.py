"""test_synthetic.py — ทดสอบว่าเกณฑ์ "จับท่าผิดได้" โดยจำลองความผิดลงบนรอบที่ดี (ไม่ใช่คลิปจริง)

ใช้ท่าจากคลิป mixkit_52117 (ท่าดี) แล้วบิดพิกัดใน FrameData ให้เกิดความผิดที่รู้คำตอบ
ต้องรัน clip_test ได้ก่อน: .venv\\Scripts\\python.exe test_synthetic.py
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import copy
import sys

import numpy as np

import clip_test as ct
import squat_criteria as sc

CLIP = "testclips/mixkit_52117.mp4"


def good_rep():
    raws, fps = ct.extract_raws(CLIP)
    base = sc.calibrate_offline([r for r in raws if r is not None], "oblique")
    tr = sc.RepTracker()
    for i, r in enumerate(raws):
        fd = sc.to_player(r, base) if r is not None and sc.core_visible(r.vis) else None
        rep = tr.update(fd, i / fps)
        if rep is not None:
            return rep, base
    raise RuntimeError("ไม่เจอรอบที่นับได้")


def mutate(rep, fn):
    r2 = copy.deepcopy(rep)
    P, vis, t, rel = r2.arrays()
    n = len(r2.frames)
    ib = int(np.nanargmin(rel))
    for k, f in enumerate(r2.frames):
        w = max(0.0, 1.0 - abs(k - ib) / max(n / 2, 1))       # น้ำหนักสูงสุดที่จุดต่ำสุด
        fn(f.P, w)
    return r2


def set_stance(ratio):
    """ปรับตำแหน่งข้อเท้าทุกเฟรม (แกน lat) ให้ระยะข้อเท้า÷ระยะไหล่ = ratio (ข้อเท้าสองข้างอยู่ระดับเดียวกัน กึ่งกลางเดิม)"""
    def fn(P, w):
        sh = np.linalg.norm(P[sc.L_SH] - P[sc.R_SH])
        mid = (P[sc.L_ANK] + P[sc.R_ANK]) / 2
        left = mid.copy()
        left[0] = mid[0] + ratio * sh / 2
        right = mid.copy()
        right[0] = mid[0] - ratio * sh / 2
        P[sc.L_ANK], P[sc.R_ANK] = left, right
    return fn


def main():
    rep, base = good_rep()
    cases = {
        "ท่าดี (ควรไม่มีข้อผิดนอกจากจังหวะลงของคลิปนี้)": (None, []),
        "เข่าสองข้างหุบเข้า 0.20 m (ข้างละ)": (lambda P, w: (P[sc.L_KNEE].__setitem__(0, P[sc.L_KNEE][0] + 0.20 * w),
                                                   P[sc.R_KNEE].__setitem__(0, P[sc.R_KNEE][0] - 0.20 * w)), [5]),
        "ย่อตื้น (สะโพกยกขึ้น 0.20 m)": (lambda P, w: [P[i].__setitem__(1, P[i][1] + 0.20 * w)
                                                     for i in (sc.L_HIP, sc.R_HIP, sc.L_SH, sc.R_SH, sc.NOSE, sc.L_EAR, sc.R_EAR)], [9]),
        # หัวต้องเลื่อนตามไหล่ (คอปกติ) — เดิมเลื่อนแค่ไหล่ จึงไม่เห็นบั๊กที่ข้อ 1 นับ "ลำตัวโน้ม" เป็น "ก้มหน้า"
        "ลำตัวโน้มหน้าเพิ่ม ~45° (คอปกติ หัวตามลำตัว)": (lambda P, w: [P[i].__setitem__(2, P[i][2] + 0.55 * w)
                                                  for i in (sc.L_SH, sc.R_SH, sc.NOSE, sc.L_EAR, sc.R_EAR)], [3]),
        # 0.40 m ≈ ก้มคอเพิ่ม ~41° ที่จุดต่ำสุด (เกณฑ์มุมเฉียง 35°; 0.25 m ≈ 32° ยังไม่ติด)
        "ก้มหน้า (หัวเลื่อนไปหน้าเทียบไหล่ 0.40 m)": (lambda P, w: [P[i].__setitem__(2, P[i][2] + 0.40 * w)
                                                    for i in (sc.NOSE, sc.L_EAR, sc.R_EAR)], [1]),
        "ส้นเท้าซ้ายยก 0.15 m": (lambda P, w: [P[sc.L_HEEL].__setitem__(1, P[sc.L_HEEL][1] + 0.15 * w)], [7]),
        "สะโพกขวาตก 0.10 m": (lambda P, w: P[sc.R_HIP].__setitem__(1, P[sc.R_HIP][1] - 0.10 * w), [4]),
        # ข้อ 11: ปรับท่าดีของ mixkit ให้ ratio 0.9 ก่อน (ต้องไม่ผิดข้อ 11) แล้วบิดเป็นกว้าง/ชิด (ต้องผิดข้อ 11)
        "ระยะเท้า ratio 0.9 (ปกติ)": (set_stance(0.9), []),
        "ระยะเท้า ratio 1.6 (กางกว้างเกินไหล่)": (set_stance(1.6), [11]),
        "ระยะเท้า ratio 0.3 (เท้าชิด)": (set_stance(0.3), [11]),
    }
    stance_cases = {n for n in cases if n.startswith("ระยะเท้า")}
    ok_all = True
    # คลิป mixkit เท้ากางกว้าง (ratio ~1.56 > 1.25) ข้อ 11 จึงติดจริงตั้งแต่ก่อนบิด: ยกเว้นข้อ 11 เฉพาะเมื่อวัดจากรอบดีแล้วเกินเกณฑ์จริง
    # (ถ้าไม่เกิน ข้อ 11 ที่ติดในเคสบิดอื่นจะนับเป็น "เกิน" ตามปกติ ไม่ซ่อนผลเท็จ)
    r11 = next(x for x in sc.evaluate_rep(rep, base, "oblique") if x["id"] == 11)
    stance_excused = r11["ok"] is False
    print(f"ข้อ 11 ของรอบดี: ratio={r11['value']} ok={r11['ok']} → ยกเว้นข้อ 11 ในเคสบิด: {stance_excused}")
    for name, (fn, expect) in cases.items():
        r = rep if fn is None else mutate(rep, fn)
        res = sc.evaluate_rep(r, base, "oblique")
        failed = sorted(x["id"] for x in res if x["ok"] is False and x["confidence"] != "low")
        extra = [i for i in failed if i not in expect and i != 8 and not (i == 11 and stance_excused and name not in stance_cases)]     # ข้อ 8 ติดอยู่แล้วจากจังหวะของคลิป
        miss = [i for i in expect if i not in failed]
        status = "PASS" if not extra and not miss else "FAIL"
        ok_all &= status == "PASS"
        print(f"[{status}] {name}: ผิดที่ข้อ {failed}  คาดหวัง {expect}  ขาด {miss}  เกิน {extra}")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
