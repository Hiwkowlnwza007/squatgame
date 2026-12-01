"""test_body_control.py — ทดสอบการควบคุมเมนูด้วยร่างกายด้วยท่าจำลอง (+ ตรวจการทำงานผิดพลาดบนคลิปสควอช)

ใช้: .venv\\Scripts\\python.exe test_body_control.py [--clips]
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import sys

import numpy as np

import body_control as bc

FPS, ASPECT = 30, 16 / 9


def pose(r_wrist=None, l_wrist=None, r_index=None, l_index=None):
    """คนยืนหันหน้าเข้ากล้อง (ไม่กลับภาพ): ไหล่ซ้ายของคนอยู่ขวาของภาพ
    พิกัดมือกำหนดเป็น (ภาพ x, ภาพ y) ในหน่วยสัดส่วนภาพ"""
    lm = np.zeros((33, 2)); vis = np.ones(33)
    lm[bc.L_SH] = (0.55, 0.40); lm[bc.R_SH] = (0.45, 0.40)
    lm[bc.L_WR] = l_wrist or (0.58, 0.70); lm[bc.R_WR] = r_wrist or (0.42, 0.70)
    lm[bc.L_IDX] = l_index or lm[bc.L_WR]; lm[bc.R_IDX] = r_index or lm[bc.R_WR]
    lm[bc.NOSE] = (0.5, 0.30)
    return lm, vis


def run(frames, ctrl=None, menu=None, t0=0.0):
    ctrl = ctrl or bc.BodyControl()
    outs, clicks, gestures = [], [], []
    for i, (lm, v) in enumerate(frames):
        t = t0 + i / FPS
        o = ctrl.update(lm, v, t, ASPECT)
        outs.append(o)
        if o["gesture"]:
            gestures.append((round(t, 2), o["gesture"]))
        if menu:
            c = menu.update(o["pointer"], t)
            if c:
                clicks.append((round(t, 2), c))
    return outs, clicks, gestures


def check(name, cond, info=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {info}")
    return cond


def main():
    ok = True
    # sw (ความกว้างไหล่ในหน่วย x*aspect) = 0.10*16/9 = 0.178 → ยกมือสูง 0.2*0.178 ≈ 0.036 ของความสูงภาพ
    down = [pose()] * 10
    o, _, _ = run(down)
    ok &= check("มือลง → ไม่ใช้เคอร์เซอร์", not o[-1]["pointer"]["active"])

    up = [pose(r_wrist=(0.45, 0.20))] * 20            # มือขวาขึ้นเหนือไหล่ ตรงกลางไหล่ขวา
    o, _, _ = run(up)
    p = o[-1]["pointer"]
    ok &= check("ยกมือขวา → เคอร์เซอร์ active มือ R", p["active"] and p["hand"] == "R", str(p))

    left_img = [pose(r_wrist=(0.30, 0.20))] * 40      # มือขวาไปทางซ้ายของภาพ = ขวาของคนในโหมดกระจก
    right_img = [pose(r_wrist=(0.45, 0.20))] * 40
    xs = run(left_img)[0][-1]["pointer"]["x"], run(right_img)[0][-1]["pointer"]["x"]
    ok &= check("โหมดกระจก: มือไปขวาของผู้เล่น → x มากขึ้น", xs[0] > xs[1], f"x={xs}")

    top = run([pose(r_wrist=(0.45, 0.02))] * 40)[0][-1]["pointer"]["y"]
    mid = run([pose(r_wrist=(0.45, 0.30))] * 40)[0][-1]["pointer"]["y"]
    ok &= check("ยกมือสูงขึ้น → y น้อยลง (ขึ้นบนจอ)", top < mid, f"y={top:.2f}<{mid:.2f}")

    # hysteresis: ยกขึ้นก่อนแล้วลดมือลงเล็กน้อย ยังใช้งานต่อ แต่ลดมากเลิกใช้
    seq = [pose(r_wrist=(0.45, 0.25))] * 10 + [pose(r_wrist=(0.45, 0.43))] * 10   # ต่ำกว่าไหล่ 0.03 (~0.8 sw*?)
    o, _, _ = run(seq)
    ok &= check("ลดมือเล็กน้อยแล้วยังใช้ต่อ (hysteresis)", o[-1]["pointer"]["active"])
    seq = [pose(r_wrist=(0.45, 0.25))] * 10 + [pose()] * 15
    o, _, _ = run(seq)
    ok &= check("ลดมือลงสุด → เลิกใช้", not o[-1]["pointer"]["active"])

    # ไม่เห็นตัว → หาย
    seq = [pose(r_wrist=(0.45, 0.25))] * 10 + [(None, None)] * 8
    o, _, _ = run(seq)
    ok &= check("ตรวจจับตัวไม่ได้ → เคอร์เซอร์หาย", not o[-1]["pointer"]["active"])

    # เมนู: ปุ่มกลางจอ ชี้ค้าง
    def menu():
        return bc.Menu([bc.Button("START", "เริ่ม", 0.35, 0.35, 0.3, 0.3)])
    hold = [pose(r_wrist=(0.50, 0.27))] * int(FPS * 2.0)
    o, cl, _ = run(hold, menu=menu())
    p = o[-1]["pointer"]
    ok &= check("ชี้ค้างบนปุ่ม → กดครั้งเดียว", len(cl) == 1 and 1.1 <= cl[0][0] <= 1.9, f"pointer=({p['x']},{p['y']}) clicks={cl}")
    # ชี้แล้วหลุดก่อนครบ
    seq = [pose(r_wrist=(0.50, 0.27))] * int(FPS * 0.8) + [pose(r_wrist=(0.10, 0.22))] * 30
    _, cl, _ = run(seq, menu=menu())
    ok &= check("ชี้ไม่ครบเวลา → ไม่กด", len(cl) == 0, str(cl))
    # ออกแล้วเข้าใหม่ กดได้อีก
    seq = hold + [pose(r_wrist=(0.10, 0.22))] * 40 + hold
    _, cl, _ = run(seq, menu=menu())
    ok &= check("ออกจากปุ่มแล้วกลับมา → กดได้อีกครั้ง", len(cl) == 2, str(cl))

    # ท่า T = start
    T = pose(r_wrist=(0.20, 0.40), l_wrist=(0.80, 0.40))
    o, _, g = run([T] * int(FPS * 0.5))
    ok &= check("กางแขนไม่ถึง 1 วิ → ยังไม่ยิง", not g, str(g))
    o, _, g = run([T] * int(FPS * 2.0))
    ok &= check("กางแขน (T) ค้าง ≥1 วิ → 'start' ครั้งเดียว", g and g[0][1] == "start" and len(g) == 1, str(g))
    # ยกสองมือเหนือศีรษะ = pause
    P = pose(r_wrist=(0.48, 0.05), l_wrist=(0.52, 0.05))
    o, _, g = run([P] * int(FPS * 1.5))
    ok &= check("ยกสองมือชิดเหนือหัว → 'pause'", g and g[0][1] == "pause", str(g))

    # ท่ายืนปกติ/ท่ามือประสานหน้าอกตอนสควอช ต้องไม่ทำอะไร
    clasp = pose(r_wrist=(0.48, 0.52), l_wrist=(0.52, 0.52))
    o, _, g = run([clasp] * 60)
    ok &= check("มือประสานหน้าอก → ไม่ active / ไม่ยิงท่า", not o[-1]["pointer"]["active"] and not g)

    if "--clips" in sys.argv:
        import clip_test as ct
        for path in ("testclips/mixkit_52117.mp4", "testclips/mixkit_52116.mp4"):
            raws, fps = ct.extract_raws(path)
            ctrl = bc.BodyControl(); act = 0; gs = []
            asp = 9 / 16 if "squat" in path else 16 / 9
            for i, r in enumerate(raws):
                o = ctrl.update(None if r is None else r.lm, None if r is None else r.vis, i / fps, asp)
                act += o["pointer"]["active"]
                if o["gesture"]:
                    gs.append((round(i / fps, 1), o["gesture"]))
            print(f"  {path}: เคอร์เซอร์ active {act}/{len(raws)} เฟรม, ท่าสัญญาณที่ยิง = {gs}  (ควรเป็น 0/[] ถ้าไม่ได้ยกมือจริง)")
    print("\nผลรวม:", "ผ่านทั้งหมด" if ok else "มีข้อไม่ผ่าน")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
