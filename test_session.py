"""test_session.py — ทดสอบกติกาเทิร์นด้วย payload จำลอง"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import sys

import session as ss


def fake(rep_id, quality, penalty_ids=(), issues=None):
    dmg = {"PERFECT": 1.0, "GOOD": 0.5, "BAD": 0.0}[quality]
    checks = [{"id": i, "issues": [(issues or {}).get(i, f"ผิดข้อ {i}")]} for i in penalty_ids]
    return {"rep_id": rep_id, "quality": quality, "damage": dmg, "penalty_ids": list(penalty_ids), "checks": checks}


def check(name, cond, info=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {info}")
    return cond


def main():
    ok = True
    t = ss.TurnManager()
    ev = [t.on_rep(fake(i + 1, "PERFECT")) for i in range(3)]
    ok &= check("ถูก 3 ครั้ง → จบเทิร์น ดาเมจเต็ม 3", ev[2] and ev[2]["damage"] == 3.0 and ev[2]["coach_card"] is None and not ev[0] and not ev[1], str(ev[2]))

    t = ss.TurnManager()
    seq = [("BAD", [5, 9]), ("GOOD", [5]), ("BAD", [5]), ("PERFECT", []), ("GOOD", [9])]
    ev = [t.on_rep(fake(i + 1, q, p)) for i, (q, p) in enumerate(seq)]
    s = ev[-1]
    ok &= check("BAD ไม่นับ: ลอง 5 ครั้ง นับได้ 3 ดาเมจ 0.5+1+0.5=2.0",
                s is not None and s["attempts"] == 5 and s["counted"] == 3 and s["damage"] == 2.0
                and all(e is None for e in ev[:4]), str(s["damage"] if s else None))
    ok &= check("Coach card = ข้อที่ผิดบ่อยสุด (ข้อ 5, 3 ครั้ง)", s["coach_card"]["check_id"] == 5 and s["coach_card"]["count"] == 3, str(s["coach_card"]))
    ok &= check("ครบ 3 ครั้งที่นับได้ก่อนลองครบ → จบทันที", ev[4] is not None and ev[3] is None)

    t = ss.TurnManager()
    for i in range(5):
        e = t.on_rep(fake(i + 1, "BAD", [9]))
    ok &= check("BAD ล้วน 5 ครั้ง → จบเทิร์น ดาเมจ 0 ไม่มี game over", e and e["damage"] == 0 and e["counted"] == 0)

    t.new_turn()
    ok &= check("เทิร์นใหม่รีเซ็ตตัวนับ", t.turn == 2 and t.attempts == 0 and t.counted == 0 and not t.error_ids)
    print("\nผลรวม:", "ผ่านทั้งหมด" if ok else "มีข้อไม่ผ่าน")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
