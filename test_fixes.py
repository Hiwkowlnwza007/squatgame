"""test_fixes.py — ทดสอบบั๊กที่เจอจากการตรวจโค้ด (ไม่ต้องใช้คลิป/กล้อง รันเร็ว)

แต่ละเคสคือบั๊กที่เคยเกิดจริง ถ้า FAIL แปลว่าบั๊กกลับมา
ใช้: .venv\\Scripts\\python.exe test_fixes.py
"""
import io
import json
import socket
import sys
import tempfile
from pathlib import Path

import numpy as np

try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

import squat_criteria as sc
import squat_detector as sd


def check(name, cond, info=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {info}")
    return bool(cond)


def fd(t, rel):
    f = sc.FrameData(t, np.zeros((33, 3)), np.ones(33))
    f.rel = rel
    return f


def continuous_reps(top, n=5, fps=30):
    """สควอชต่อเนื่อง n ครั้ง ยืนขึ้นถึงแค่ rel = top ระหว่างรอบ คืน (จำนวนที่นับ, เหตุผลที่ไม่นับ)"""
    tr, t, reps, rejects = sc.RepTracker(), 0.0, 0, []
    for _ in range(30):                                   # ยืนก่อนเริ่ม
        tr.update(fd(t, 1.0), t); t += 1 / fps
    for _ in range(n):
        for x in np.concatenate([np.linspace(top, 0.6, 30), np.linspace(0.6, top, 30)]):
            reps += tr.update(fd(t, x), t) is not None
            if tr.last_reject:
                rejects.append(tr.last_reject); tr.last_reject = None
            t += 1 / fps
    return reps, rejects


def pose(lean_deg, neck_deg=0.0):
    """ลำตัวโน้ม lean_deg จากแนวดิ่ง หัวก้มเพิ่ม neck_deg เทียบลำตัว (แกนผู้เล่น lat/up/fwd)"""
    P = np.zeros((33, 3))
    a, b = np.radians(lean_deg), np.radians(lean_deg + neck_deg)
    P[sc.L_HIP], P[sc.R_HIP] = [-.15, 0, 0], [.15, 0, 0]
    sh = np.array([0, .5 * np.cos(a), .5 * np.sin(a)])
    P[sc.L_SH], P[sc.R_SH] = sh + [-.2, 0, 0], sh + [.2, 0, 0]
    head = sh + [0, .25 * np.cos(b), .25 * np.sin(b)]
    for i in (sc.NOSE, sc.L_EAR, sc.R_EAR):
        P[i] = head
    return P


def head_delta(lean, neck):
    v = np.ones((1, 33))
    f0 = sc.features(pose(0)[None], v)
    f1 = sc.features(pose(lean, neck)[None], v)
    return float(f1["head_ear"][0] - f0["head_ear"][0])


def standing_raw(t, feet_visible=True):
    """ท่ายืนจำลองในพิกัด world ของ MediaPipe (y ชี้ลง) ระยะเท้า ≈ ระยะไหล่"""
    W = np.zeros((33, 3))
    W[sc.L_SH], W[sc.R_SH] = [.2, -.5, 0], [-.2, -.5, 0]
    W[sc.L_HIP], W[sc.R_HIP] = [.12, 0, 0], [-.12, 0, 0]
    W[sc.L_KNEE], W[sc.R_KNEE] = [.15, .45, 0], [-.15, .45, 0]
    W[sc.L_ANK], W[sc.R_ANK] = [.17, .85, 0], [-.17, .85, 0]
    W[sc.L_HEEL], W[sc.R_HEEL] = [.17, .9, .05], [-.17, .9, .05]
    W[sc.L_TOE], W[sc.R_TOE] = [.17, .9, -.15], [-.17, .9, -.15]
    W[sc.NOSE] = [0, -.75, -.1]
    W[sc.L_EAR], W[sc.R_EAR] = [.07, -.72, 0], [-.07, -.72, 0]
    vis = np.ones(33)
    if not feet_visible:
        vis[[sc.L_HEEL, sc.R_HEEL, sc.L_TOE, sc.R_TOE]] = 0.1
    return sc.RawFrame(t, W, vis)


def calibrate(feet_visible, seconds, fps=30):
    c = sc.Calibrator("oblique")
    for i in range(int(seconds * fps)):
        base = c.add(standing_raw(i / fps, feet_visible))
        if base is not None:
            return base, i / fps, c.message
    return None, None, c.message


def make_app(tmp, extra=()):
    args = sd.build_parser().parse_args(["--clips-dir", str(tmp), "--headless", "--quiet", *extra])
    return sd.App(args)


def main():
    ok = True

    # 1) รอบหายเมื่อไม่ยืนตรงสุดระหว่างรอบ
    for top in (1.0, 0.94):
        n, rej = continuous_reps(top)
        ok &= check(f"สควอชต่อเนื่อง 5 ครั้ง ยืนถึง rel={top} → นับครบ 5", n == 5, f"(ได้ {n}, ไม่นับ {rej})")

    # 2) รอบที่เริ่มกลางท่ายังไม่นับ แต่ต้องบอกเหตุผล
    tr, t = sc.RepTracker(), 0.0
    got = None
    for x in np.concatenate([np.full(10, 0.6), np.linspace(0.6, 1.0, 20)]):
        got = tr.update(fd(t, x), t) or got; t += 1 / 30
    ok &= check("รอบที่เริ่มกลางท่า → ไม่นับ + เหตุผล started_mid_rep", got is None and tr.last_reject == "started_mid_rep",
                str(tr.last_reject))

    # 3) ข้อ 1 ศีรษะเทียบลำตัว
    d_lean = head_delta(40, 0)
    d_neck = head_delta(40, 35)
    ok &= check("ลำตัวโน้ม 40° คอปกติ → มุมก้มหน้า ≈ 0°", abs(d_lean) < 1, f"(ได้ {d_lean:.1f}°)")
    ok &= check("ลำตัวโน้ม 40° ก้มคอเพิ่ม 35° → มุมก้มหน้า ≈ 35°", abs(d_neck - 35) < 1, f"(ได้ {d_neck:.1f}°)")

    # 4) Calibrate ต้องเห็นเท้า (มีทางออกถ้าเห็นไม่ได้จริง)
    base, t_ok, _ = calibrate(True, 3)
    ok &= check("เห็นเท้า → Calibrate สำเร็จ fwd_known=True", base is not None and base.fwd_known, f"t={t_ok}")
    base, _, msg = calibrate(False, 3)
    ok &= check("ไม่เห็นเท้า 3 วิ → ยังไม่ Calibrate และบอกให้ถอย", base is None and "เท้า" in msg, msg)
    base, t_ok, _ = calibrate(False, sc.CALIB_FEET_WAIT_S + 3)
    ok &= check(f"ไม่เห็นเท้านานเกิน {sc.CALIB_FEET_WAIT_S:g} วิ → Calibrate ได้ (fwd_known=False) ไม่ค้าง",
                base is not None and not base.fwd_known, f"t={t_ok}")

    # 5) ตัวกรองป้ายแจ้งเตือนสด
    lf = sc.LiveFlagFilter(0.1)
    a = lf.update({"เข่าหุบ": [25]}, 0.0)
    b = lf.update({"เข่าหุบ": [25]}, 0.12)
    c = lf.update({}, 0.15)
    ok &= check("ป้ายสดต้องเจอต่อเนื่อง ≥0.1 วิ ถึงแสดง แล้วหายทันทีเมื่อหาย", not a and "เข่าหุบ" in b and not c)

    # 6) ส่ง UDP ได้แม้ stdout พิมพ์ "°" ไม่ได้ (stdout ถูกส่งต่อบนเครื่องภาษาไทย)
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); rx.bind(("127.0.0.1", 0)); rx.settimeout(1)
    em = sd.Emitter(f"127.0.0.1:{rx.getsockname()[1]}")
    real = sys.stdout
    sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp874")
    try:
        em.emit({"type": "rep", "detail": "โน้มลำตัวเพิ่ม 62° (ควรไม่เกิน 55°)"})
        err = None
    except Exception as exc:                              # noqa: BLE001
        err = exc
    finally:
        sys.stdout = real
    try:
        received = json.loads(rx.recv(65535).decode("utf-8"))["type"] == "rep"
    except socket.timeout:
        received = False
    ok &= check("stdout พิมพ์ '°' ไม่ได้ → ไม่ล้ม และเกมยังได้ UDP", err is None and received, repr(err) if err else "")

    with tempfile.TemporaryDirectory() as tmp:
        # 7) index.json ต้องถูกล้างตอนเริ่มเซสชันใหม่
        (Path(tmp) / "index.json").write_text('[{"rep_id": 1, "path": "old.mp4"}]', encoding="utf-8")
        app = make_app(tmp)
        idx = json.loads((Path(tmp) / "index.json").read_text(encoding="utf-8"))
        ok &= check("เริ่มเซสชันใหม่ → index.json ว่าง (ไม่มีคลิปของคนก่อน)", idx == [], str(idx))
        ok &= check("พาธคลิปเป็นพาธเต็ม", app.recorder.out_dir.is_absolute(), str(app.recorder.out_dir))

        # 8) คำสั่งจากเกม
        app.command("start", 0.0)
        st1 = app.state
        app.command("resume", 0.1)                         # ทำไม่ได้ในสถานะ PREP → ไม่เปลี่ยน
        st2 = app.state
        app.set_state("PLAY", 0.2); app.command("pause", 0.3)
        st3 = app.state
        app.command("resume", 0.4)
        st4 = app.state
        app.set_state("TURN_END", 0.5); turn = app.turns.turn; app.command("next_turn", 0.6)
        ok &= check("คำสั่งเกม: start→PREP, resume ใน PREP ไม่มีผล, pause/resume, next_turn",
                    (st1, st2, st3, st4, app.state, app.turns.turn) == ("PREP", "PREP", "PAUSED", "PLAY", "PLAY", turn + 1),
                    str((st1, st2, st3, st4, app.state)))
        types = [e["type"] for e in app.out.log]
        ok &= check("คำสั่งที่ทำไม่ได้ → event command_ignored", "command_ignored" in types)

        # 9) --turn-end-s 0 = ไม่ข้ามเทิร์นเอง
        app0 = make_app(tmp, ["--turn-end-s", "0", "--no-clips"])
        app0.set_state("TURN_END", 0.0)
        app0.step(np.zeros((360, 640, 3), np.uint8), None, 60.0, 0.0)
        ok &= check("--turn-end-s 0 → ผ่านไป 60 วิ ยังอยู่ TURN_END", app0.state == "TURN_END", app0.state)

        # 10) คำสั่งทาง UDP จริง
        s = sd.open_cmd_socket(0)                                # 0 = ปิด → None
        srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv.bind(("127.0.0.1", 0)); srv.setblocking(False)
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.sendto(b'{"cmd": "pause"}', srv.getsockname()); tx.sendto(b"quit", srv.getsockname())
        tx.sendto(b"rm -rf", srv.getsockname())
        import time; time.sleep(0.05)
        cmds = sd.read_commands(srv)
        ok &= check("อ่านคำสั่ง UDP ได้ทั้ง JSON/ข้อความ และไม่รับคำสั่งแปลก", s is None and cmds == ["pause", "quit"], str(cmds))

    # 11) front_side ถูกเอาออกจากตัวเลือก
    import contextlib
    try:
        with contextlib.redirect_stderr(io.StringIO()):          # ไม่ต้องพิมพ์ข้อความ usage ของ argparse
            sd.build_parser().parse_args(["--mode", "front_side"])
        rejected = False
    except SystemExit:
        rejected = True
    ok &= check("--mode front_side ใช้ไม่ได้แล้ว (ยังไม่มีส่วนรวม 2 กล้อง)", rejected)

    print("\nผลรวม:", "ผ่านทั้งหมด" if ok else "มีข้อไม่ผ่าน")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
