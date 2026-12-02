"""test_live_sim.py — จำลองสภาพกล้องสดด้วยคลิป (fps ต่ำ, เฟรมตก, เวลาเฟรมสั่น, กล้องหลุดกลางทาง)

ไม่แทนการทดสอบกับกล้องจริง แต่ตรวจว่าตรรกะที่ขึ้นกับเวลา/การหายของภาพไม่พังและผลไม่เพี้ยนมาก
ใช้: .venv\\Scripts\\python.exe test_live_sim.py [คลิป]   (ค่าตั้งต้น: คลิป Mendeley ที่ดึงด้วย fetch_dataset.py)
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import sys
from pathlib import Path

import squat_detector as sd

_DEFAULT = Path("testclips/mendeley/subject_003_squat_good_diagonal.mp4")   # มุมเฉียง = มุมเดียวที่ใช้จริง (อ้างอิง 22 รอบ)
CLIP = sys.argv[1] if len(sys.argv) > 1 else str(_DEFAULT)
if not Path(CLIP).exists():
    sys.exit(f"ไม่พบคลิป {CLIP} — รัน fetch_dataset.py ก่อน หรือระบุคลิปเอง: test_live_sim.py <คลิป>")
# --no-turns: ตัดกติกาเทิร์นออก (เดิมนับรอบได้เท่าไรขึ้นกับช่วงหยุด 8 วิของเทิร์น ซึ่งเลื่อนตามคุณภาพรอบ PERFECT/GOOD/BAD
# ทำให้จำนวนรอบเปลี่ยนทั้งที่การนับไม่ผิด) — เทสต์นี้ตรวจความทนของกล้องสด ไม่ใช่กติกาเทิร์น
BASE = ["--source", CLIP, "--auto-baseline", "--headless", "--quiet", "--no-clips", "--no-turns"]


def run(extra):
    app = sd.main(BASE + extra)
    ev = list(app.out.log)
    types = [e["type"] for e in ev]
    return app, ev, types


def main():
    ok_all = True
    ref_app, ref_ev, _ = run([])
    ref = ref_app.tracker.rep_count
    print(f"อ้างอิง (30 fps ปกติ): {ref} รอบ\n")
    cases = [
        ("fps ลดเหลือ 12", ["--sim-fps", "12"], dict(min_reps=ref - 1, outage=False)),   # คลิปนี้จบพอดีตอนรอบสุดท้ายเพิ่งเสร็จ → fps ต่ำอาจไม่ทันเห็นจบรอบ ยอมให้ขาด 1
        ("fps ลดเหลือ 10", ["--sim-fps", "10"], dict(min_reps=ref - 1, outage=False)),
        # ทิ้งเฟรม 20% บนคลิปเฉียง: โมเดลหาตัวไม่เจอต่อเนื่อง >0.5 วิ ในบางช่วง (→ tracking_lost หยุดเกมชั่วคราว) จึงเสียได้หลายรอบ
        # ข้อจำกัดของโมเดล/ภาพ ไม่ใช่บั๊กตัวนับ (PROGRESS ข้อ Z) → ยอมเสียได้ 5 รอบ แต่ยังต้องไม่ล้ม/ไม่นับซ้ำ
        ("สุ่มทิ้งเฟรม 20% + เวลาเฟรมสั่น", ["--sim-drop", "0.2", "--sim-jitter", "0.02"], dict(min_reps=ref - 5, outage=False)),
        ("กล้องหลุด 0.4 วิกลางรอบ (2.5–2.9 วิ) ต้องทิ้งรอบที่ถูกตัด ไม่ทิ้งรอบอื่น", ["--sim-outage", "2.5:0.4"], dict(min_reps=ref - 1, outage=True)),   # รอบที่ถูกตัดกลางคันไม่นับ (ตามออกแบบ) เสียได้ 1
        ("กล้องหลุดกลางรอบ (1.7–3.2 วิ) ต้องไม่นับรอบที่ขาด", ["--sim-outage", "1.7:1.5"], dict(min_reps=ref - 2, outage=True)),
        ("หลุดสองครั้ง + fps 15", ["--sim-fps", "15", "--sim-outage", "0.6:0.5,4.2:0.6"], dict(min_reps=ref - 2, outage=True)),
    ]
    for name, extra, exp in cases:
        try:
            app, ev, types = run(extra)
        except Exception as exc:                                  # noqa: BLE001
            print(f"[FAIL] {name}: เกิด exception {type(exc).__name__}: {exc}")
            ok_all = False
            continue
        reps = app.tracker.rep_count
        errs = [e for e in ev if e["type"] == "error"]
        summ = next((e for e in ev if e["type"] == "summary"), None)
        lost, back = types.count("camera_lost"), types.count("camera_ok")
        ids = [e["rep_id"] for e in ev if e["type"] == "rep"]
        # รอบที่ถูกนับต้องไม่คร่อมช่วงกล้องหลุด (เดิมเช็คแค่จำนวนรอบขั้นต่ำ จึงไม่ได้พิสูจน์ว่ารอบที่ขาดไม่ถูกนับ)
        outages = [tuple(map(float, p.split(":"))) for p in (extra[extra.index("--sim-outage") + 1].split(",")
                                                               if "--sim-outage" in extra else [])]
        straddle = [e["rep_id"] for e in ev if e["type"] == "rep"
                    for a, d in outages if e["t_start_s"] < a and e["t_end_s"] > a + d]
        checks = [
            ("ไม่มีรอบที่คร่อมช่วงกล้องหลุด" + (f" (คร่อม: {straddle})" if straddle else ""), not straddle),
            ("rep_id ไม่ซ้ำและเพิ่มขึ้นเสมอ", ids == sorted(set(ids))),
            ("จบโปรแกรมปกติ (มี summary)", summ is not None),
            ("ไม่มี error ต่อเฟรม", not errs),
            (f"นับรอบได้ ≥ {exp['min_reps']} (ได้ {reps}, อ้างอิง {ref})", reps >= exp["min_reps"]),
            (f"ไม่นับรอบเกินอ้างอิง{' +1 (กล้องหลุดอาจแบ่งรอบ)' if exp['outage'] else ''} (กันนับซ้ำ/นับจากภาพกระตุก; ได้ {reps}, อ้างอิง {ref})",
             reps <= ref + (1 if exp["outage"] else 0)),
            ("camera_lost/camera_ok ครบคู่" if exp["outage"] else "ไม่มี camera_lost", (lost >= 1 and lost == back) if exp["outage"] else lost == 0),
        ]
        bad = [c for c, v in checks if not v]
        ok_all &= not bad
        print(f"[{'PASS' if not bad else 'FAIL'}] {name}: รอบ={reps} หลุด={lost} ทิ้งเฟรม={summ['dropped_frames'] if summ else '-'} "
              f"{'| ไม่ผ่าน: ' + '; '.join(bad) if bad else ''}")
    print("\nผลรวม:", "ผ่านทั้งหมด" if ok_all else "มีข้อไม่ผ่าน")
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
