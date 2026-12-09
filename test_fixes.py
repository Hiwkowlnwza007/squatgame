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

    # 11) เหลือมุมกล้อง oblique มุมเดียว: front / front_side ใช้ไม่ได้ ส่วน oblique ยังใช้ได้
    import contextlib

    def mode_rejected(m):
        try:
            with contextlib.redirect_stderr(io.StringIO()):      # ไม่ต้องพิมพ์ข้อความ usage ของ argparse
                sd.build_parser().parse_args(["--mode", m])
            return False
        except SystemExit:
            return True
    ok &= check("--mode front / front_side ใช้ไม่ได้แล้ว, --mode oblique และค่าเริ่มต้นใช้ได้",
                mode_rejected("front") and mode_rejected("front_side") and not mode_rejected("oblique")
                and sd.build_parser().parse_args([]).mode == "oblique")
    def raises(fn, *a):
        try:
            fn(*a)
            return False
        except ValueError:
            return True
    keep = dict(sc.TH)
    try:
        sc.use_profile("xyz")
    except ValueError:
        pass
    ok &= check("use_profile มุมผิด → โยน ValueError แต่ TH ไม่ถูกล้างทิ้ง", sc.TH == keep and len(sc.TH) > 0)
    ok &= check("th_for / Calibrator: มุมที่ถูกเอาออกหรือพิมพ์ผิดโยน ValueError (ไม่ถอยไปเกณฑ์ผสมเงียบๆ), None = oblique",
                raises(sc.th_for, "front_side") and raises(sc.th_for, "xyz") and raises(sc.Calibrator, "front_side")
                and sc.th_for(None) == sc.th_for("oblique"))
    # ท่าย่อเร็วที่กล้องสุ่มเห็นแค่ 2 เฟรม (ช่วง <MIN_DOWN_S) ต้องไม่หายเงียบ
    def fd_at(t, rel):
        return sc.FrameData(t, np.zeros((33, 3)), np.ones(33), rel, None)
    trk = sc.RepTracker()
    seq = [(0.0, 1.0), (0.1, 1.0), (0.2, 0.95), (0.3, 0.8), (0.4, 0.5), (0.46, 0.5), (0.6, 0.75), (0.7, 0.9), (0.8, 1.0), (0.9, 1.0)]
    for t, r in seq:
        trk.update(fd_at(t, r), t)
    ok &= check("ย่อลึกที่กล้องสุ่มเห็นแค่ 2 เฟรม (ห่าง 0.06 วิ ต่ำกว่า 0.65) แต่รอบยาวพอ ยังนับเป็น 1 รอบ", trk.rep_count == 1, str(trk.rep_count))
    for fps in (30, 10):                                          # กระตุก 2 เฟรมแล้วกลับ ต้องไม่นับเป็นรอบ (reviewer ข้อ 1)
        trj = sc.RepTracker()
        dt = 1.0 / fps
        tt = 0.0
        rejected = []
        for i in range(int(2 * fps)):
            trj.update(fd_at(tt, 1.0), tt); tt += dt
        for r in (0.5, 0.5):
            trj.update(fd_at(tt, r), tt); tt += dt
        for i in range(int(2 * fps)):
            trj.update(fd_at(tt, 1.0), tt); tt += dt
            if trj.last_reject:
                rejected.append(trj.last_reject)
                trj.last_reject = None
        ok &= check(f"กระตุก 2 เฟรมที่ {fps} fps แล้วกลับ → ไม่นับรอบ (ถูกปฏิเสธ too_short)", trj.rep_count == 0 and "too_short" in rejected, f"{trj.rep_count} {rejected}")
    trk2 = sc.RepTracker()
    seq2 = [(0.0, 1.0), (0.1, 1.0), (0.2, 0.9), (0.3, 0.75), (0.36, 0.75), (0.5, 0.85), (0.6, 1.0), (0.7, 1.0)]
    for t, r in seq2:
        trk2.update(fd_at(t, r), t)
    ok &= check("ย่อตื้น (0.75 แค่ 2 เฟรมสั้นๆ) ไม่นับเป็นรอบ — กันสัญญาณรบกวน", trk2.rep_count == 0, str(trk2.rep_count))
    ok &= check("โปรไฟล์มีแค่ oblique (front / front_side ถูกเอาออก)",
                list(sc.TH_MODE) == ["oblique"] and list(sc.AXIS_QUALITY) == ["oblique"])

    # 12) ผลตรวจรอบ 2 (reviewer) — แต่ละเคสคือบั๊กที่ยืนยันแล้วก่อนแก้
    # 12.1 คลิปเก่าถูกล้างตอนเริ่มเซสชัน (ไม่เก็บภาพผู้เล่นข้ามเซสชัน) และไม่ลบไฟล์อื่น
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "rep001_1.mp4").write_bytes(b"x"); (Path(tmp) / "keep.txt").write_text("k")
        app = make_app(tmp)
        ok &= check("เริ่มเซสชันใหม่ → ลบ rep*.mp4 เก่า แต่ไม่ลบไฟล์อื่น และไม่ทิ้ง index.json.tmp",
                    not (Path(tmp) / "rep001_1.mp4").exists() and (Path(tmp) / "keep.txt").exists()
                    and not (Path(tmp) / "index.json.tmp").exists())

        # 12.2 recalibrate ตอน TURN_END ต้องขึ้นเทิร์นใหม่ (เดิมดาเมจเทิร์นเก่านับซ้ำ)
        app.set_state("TURN_END", 0.0); turn = app.turns.turn
        app.command("recalibrate", 1.0)
        ok &= check("recalibrate ตอน TURN_END → เทิร์นใหม่ + กลับไป PREP", app.turns.turn == turn + 1 and app.state == "PREP",
                    f"turn {turn}->{app.turns.turn} {app.state}")
        app.set_state("PLAY", 2.0); turn = app.turns.turn
        app.command("recalibrate", 3.0)
        ok &= check("recalibrate กลางเทิร์น → เทิร์นเดิม (ไม่เสียรอบที่เล่นไปแล้ว)", app.turns.turn == turn)

    # 12.3 เธรดตัดคลิปต้องไม่ตายเมื่อ on_done พัง และ wait() ต้องไม่ค้าง
    import clip_recorder as cr
    with tempfile.TemporaryDirectory() as tmp:
        ring = cr.FrameRing(store_images=False)
        rec = cr.ClipRecorder(ring, tmp)
        calls = []

        def bad_done(path, dur):
            calls.append("bad"); raise PermissionError("index.json ถูกเปิดค้าง")

        def good_done(path, dur):
            calls.append("good")
        rec._q.put((str(Path(tmp) / "a.mp4"), [], [], 1, bad_done, ring.size))
        rec._q.put((str(Path(tmp) / "b.mp4"), [], [], 2, good_done, ring.size))
        finished = rec.wait(timeout=10)
        ok &= check("on_done พัง → เธรดยังอยู่ คลิปถัดไปยังทำงาน wait() ไม่ค้าง",
                    finished and calls == ["bad", "good"] and rec._worker.is_alive(), f"{calls} finished={finished}")

    # 12.5 Calibrate: ท่าย่อครึ่งต้องไม่ถูกเก็บเป็นค่าฐาน; คนนิ่งไม่ถึง 3 ซม. ต้องมีทางออก
    def half_squat(t):
        r = standing_raw(t)
        r.W[sc.L_KNEE], r.W[sc.R_KNEE] = [.15, .25, -.3], [-.15, .25, -.3]
        return r
    c = sc.Calibrator("oblique"); got = None
    for i in range(30 * 8):
        got = c.add(half_squat(i / 30)) or got
    ok &= check("นิ่งในท่าย่อครึ่ง 8 วิ → ไม่ผ่าน Calibrate และบอกให้ยืนตรง", got is None and "ยืนตรง" in c.message, c.message)

    def jittery(t, amp):
        r = standing_raw(t)
        d = amp * np.sin(2 * np.pi * 1.5 * t)          # สองข้างขยับไปทางเดียวกัน (Calibrator วัดจากจุดกลางข้อเท้า)
        r.W[sc.L_ANK][0] += d; r.W[sc.R_ANK][0] += d
        return r
    c = sc.Calibrator("oblique"); t_ok = None
    for i in range(30 * 20):
        if c.add(jittery(i / 30, 0.03)) is not None:
            t_ok = i / 30; break
    ok &= check(f"ขยับข้อเท้า ~6 ซม. (เกิน {sc.CALIB_STILL_M:g} ม.) → ไม่ค้างตลอดไป: ผ่านหลังรอเกิน {sc.CALIB_RELAX_AFTER_S:g} วิ",
                t_ok is not None and t_ok > sc.CALIB_RELAX_AFTER_S, f"t={t_ok}")
    c = sc.Calibrator("oblique"); t_ok = None
    for i in range(30 * 20):
        if c.add(jittery(i / 30, 0.5)) is not None:
            t_ok = i / 30; break
    ok &= check("ขยับข้อเท้ามาก (≥ 0.5 ม.) → ผ่อนเกณฑ์แล้วก็ไม่ผ่าน (มีเพดาน ไม่ยอมทุกอย่าง)", t_ok is None, f"t={t_ok}")

    # 12.6 ย่อแล้ว (rep_start) แต่ถูกขัดจังหวะ → ต้องมี rep_rejected ปิดท้าย ไม่ใช่เงียบ
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp, ["--no-clips"])
        app.set_state("PLAY", 0.0); app.tracker.phase = "DOWN"
        app.command("pause", 1.0)
        ev = [e for e in app.out.log if e["type"] == "rep_rejected"]
        ok &= check("พักกลางรอบ → rep_rejected reason=interrupted", len(ev) == 1 and ev[0]["reason"] == "interrupted", str(ev))
        app.set_state("PLAY", 2.0); app.tracker.phase = "READY"
        app.command("pause", 3.0)
        ok &= check("พักตอนไม่ได้อยู่กลางรอบ → ไม่ส่ง rep_rejected เกิน",
                    len([e for e in app.out.log if e["type"] == "rep_rejected"]) == 1)

    # 13) งานต่อจากรีวิวรอบ 2
    # 13.1 คำแนะนำต้องตรงกับปัญหาที่ผิดจริง (เดิมข้อ 10 "ลุกเร็ว" ได้ tip เรื่องสะโพกขึ้นก่อนไหล่)
    t_fast = sc.tip_for({"id": 10, "issues": ["ลุกขึ้นเร็วเกินไป ควบคุมจังหวะ"]})
    t_hip = sc.tip_for({"id": 10, "issues": ["สะโพกขึ้นก่อนไหล่ ลำตัวโน้มไปข้างหน้าตอนลุก"]})
    t_both = sc.tip_for({"id": 10, "issues": ["ลุกขึ้นเร็วเกินไป ควบคุมจังหวะ", "สะโพกขึ้นก่อนไหล่ ลำตัวโน้มไปข้างหน้าตอนลุก"]})
    ok &= check("tip ข้อ 10: ผิดเพราะเร็ว ≠ ผิดเพราะสะโพกขึ้นก่อน และผิดทั้งคู่ได้ทั้งสอง",
                "สะโพก" not in t_fast and "สะโพก" in t_hip and "สะโพก" in t_both and "ช้าๆ" in t_both, f"{t_fast} | {t_hip}")
    ok &= check("tip ข้อ 4 แยกตามปัญหา (เอียง/เลื่อน)",
                sc.tip_for({"id": 4, "issues": ["สะโพกเลื่อนไปด้านข้าง"]}) != sc.tip_for({"id": 4, "issues": ["สะโพกสองข้างสูงไม่เท่ากัน"]}))
    ok &= check("ข้อที่ไม่มีแยกปัญหา → ใช้ tip เดิม", sc.tip_for({"id": 5, "issues": ["เข่าหุบเข้าด้านใน"]}) == sc.TIPS_TH[5])
    sc.use_profile("oblique")
    d = sc.detail_text_tech({"id": 6, "value": sc.TH["shin_deg"] + 0.2, "issues": ["x"]})
    ok &= check("ข้อความเชิงเทคนิคไม่ขึ้น '50° (ควรไม่เกิน 50°)' เมื่อปัดแล้วเท่ากัน", d is not None and "." in d, str(d))

    # 13.2 คลิปไม่ยาวเกินกำหนด แม้ช่วงที่ผิดยาวมาก
    import clip_recorder as cr2
    ring = cr2.FrameRing(store_images=False)
    rec = cr2.ClipRecorder(ring, tempfile.gettempdir())
    anns = [{"check_id": 8, "start_s": 10.0, "end_s": 16.0, "peak_s": 13.0},
            {"check_id": 9, "start_s": 10.5, "end_s": 15.5, "peak_s": 13.2}]
    p0, p1 = rec.plan_window(anns)          # ทางเก่า (ไม่ส่ง rep_span) ยังจำกัดช่วงจริง; ทางของเกมส่ง rep_span → ดู test_unity_clips.py
    ok &= check(f"ช่วงผิด 6 วิ → คลิปจริงไม่เกิน {cr2.CLIP_MAX_REAL_S:g} วิ และยังครอบจุดหยุดภาพ",
                (p1 - p0) <= cr2.CLIP_MAX_REAL_S + 1e-6 and p0 < 13.0 < p1 and p0 < 13.2 < p1, f"{p0:.1f}-{p1:.1f}")

    # 13.3 โหมด skeleton ต้องวาดหัว/คอ (ข้อ 1 ศีรษะเป็นหนึ่งใน 10 เกณฑ์)
    lm = np.zeros((33, 2), np.float32)
    lm[11], lm[12] = [.40, .40], [.60, .40]
    lm[7], lm[8], lm[0] = [.47, .22], [.53, .22], [.50, .24]
    img = np.zeros((400, 400, 3), np.uint8)
    cr2.draw_skeleton(img, lm, np.ones(33, np.float32), red_ids=())
    head_px = int((img[int(.22 * 400) - 30:int(.22 * 400) + 30, int(.5 * 400) - 30:int(.5 * 400) + 30] > 0).any(axis=2).sum())
    img2 = np.zeros((400, 400, 3), np.uint8)
    cr2.draw_skeleton(img2, lm, np.ones(33, np.float32), red_ids=(0, 7, 8))
    red_px = int(((img2[..., 2] > 200) & (img2[..., 1] < 100)).sum())
    ok &= check("skeleton วาดหัว+คอ และเป็นสีแดงเมื่อข้อ 1 ผิด", head_px > 50 and red_px > 50, f"(หัว {head_px} px, แดง {red_px} px)")

    # 13.4 พอร์ตคำสั่งถูกใช้อยู่ → ไม่ล้ม (เล่นต่อโดยไม่รับคำสั่ง)
    busy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); busy.bind(("127.0.0.1", 0))
    try:
        r = sd.open_cmd_socket(busy.getsockname()[1])
        ok &= check("--cmd-port ชนพอร์ตที่ถูกใช้ → คืน None ไม่ล้ม", r is None)
    except OSError as exc:
        ok &= check("--cmd-port ชนพอร์ตที่ถูกใช้ → คืน None ไม่ล้ม", False, repr(exc))
    finally:
        busy.close()

    # 13.5 --no-turns มีในตัวเลือก
    ok &= check("--no-turns ใช้ได้", sd.build_parser().parse_args(["--no-turns"]).no_turns is True)

    # 14) ผลตรวจรอบ 3 (reviewer) — แต่ละเคสคือบั๊กที่ยืนยันแล้วก่อนแก้
    # 15) ผลตรวจรอบ 4 (reviewer)
    # 15.1 aux (ค่าที่ใช้จูน) ต้องเป็นค่าที่ "ต่อเนื่องพอ" ตรงกับที่เกมตัดสิน ไม่ใช่ยอด noise เฟรมเดียว
    tt = np.arange(30) / 30
    x = np.zeros(30); x[10] = 50.0                       # สไปก์เฟรมเดียว
    ok &= check("aux: สไปก์เฟรมเดียวไม่ถูกนับเป็นค่าสูงสุด", (sc._sustained_max(tt, x, np.ones(30, bool)) or 0) < 1.0)
    x[15:19] = 20.0                                      # ค่าสูงติดกัน 4 เฟรม
    ok &= check("aux: ค่าที่ต่อเนื่อง 4 เฟรมถูกนับ (=20) และตรงกับ _sustained",
                abs(sc._sustained_max(tt, x, np.ones(30, bool)) - 20.0) < 1e-9 and sc._sustained(tt, x > 19).any())

    # 15.2 write_mp4 ล้มเหลว → ไม่ทิ้งไฟล์ .part / ไฟล์ครึ่งๆ และไม่มี rep*.mp4 ที่ไม่สมบูรณ์
    import clip_recorder as cr3
    with tempfile.TemporaryDirectory() as tmp:
        target = str(Path(tmp) / "rep001_1.mp4")

        def boom():
            yield np.zeros((64, 64, 3), np.uint8)
            raise RuntimeError("ตัวสร้างเฟรมพัง")
        n = cr3.write_mp4(target, boom(), 30, (64, 64))
        ok &= check("ตัวสร้างเฟรมพังกลางทาง → คืน 0 ไม่มี .mp4/.part ค้าง",
                    n == 0 and not list(Path(tmp).glob("*.part")) and not Path(target).exists(), str(list(Path(tmp).iterdir())))
        good = cr3.write_mp4(target, (np.zeros((64, 64, 3), np.uint8) for _ in range(10)), 30, (64, 64))
        ok &= check("เขียนสำเร็จ → ได้ .mp4 สมบูรณ์ ไม่เหลือ .part", good == 10 and Path(target).exists()
                    and not list(Path(tmp).glob("*.part")))

    # 15.3 ปิดโปรแกรมกลางรอบ → rep_start ถูกปิดด้วย rep_rejected (cause=quit)
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp, ["--no-clips"])
        app.set_state("PLAY", 0.0); app.tracker.phase = "DOWN"
        app._interrupt(1.0, "quit")
        ev = [e for e in app.out.log if e["type"] == "rep_rejected"]
        ok &= check("ปิดกลางรอบ → rep_rejected cause=quit", len(ev) == 1 and ev[0].get("cause") == "quit", str(ev))
        # fast_resume ต้องไม่ค้างข้ามรอบ
        app.fast_resume = True; app.set_state("PAUSED", 2.0); app.command("resume", 3.0)
        ok &= check("resume แล้ว fast_resume ถูกล้าง (ไม่ข้ามการรอของ LOST ครั้งถัดไป)", app.fast_resume is False)

    # 16) ผลตรวจรอบ 5 (reviewer)
    # 16.1 มุมศีรษะต้องอยู่ใน ±180° (เดิมจุดเพี้ยนได้ 318°)
    P0 = pose(0)[None]; v1 = np.ones((1, 33))
    f_base = sc.features(P0, v1)
    P1 = pose(0)[None].copy()
    for i in (sc.NOSE, sc.L_EAR, sc.R_EAR):
        P1[0, i] = [0.0, 0.05, -0.30]                    # หัวกลับด้านเทียบลำตัว → ผลต่างมุมเกิน 180° ถ้าไม่ห่อ
    f1 = sc.features(P1, v1)
    d_ear = float(f1["head_ear"][0] - f_base["head_ear"][0])
    ok &= check("มุมศีรษะ (หู) ห่อให้อยู่ใน ±180°", -180.0 <= float(f1["head_ear"][0]) <= 180.0 and abs(d_ear) < 360,
                f"(ได้ {float(f1['head_ear'][0]):.0f}°)")

    # 16.2 value ของข้อ = ค่าที่ต่อเนื่องพอ (ไม่ใช่ยอดเฟรมเดียว) → ok=True ต้องไม่โชว์ค่าเกินเกณฑ์
    tt = np.arange(30) / 30
    x = np.full(30, 10.0); x[12] = 99.0                  # สไปก์เฟรมเดียว
    ok &= check("value: สไปก์เฟรมเดียวไม่ทำให้ value พุ่ง (ตรงกับที่ตัดสิน)", sc._val(tt, x, np.ones(30, bool)) < 20.0,
                f"(ได้ {sc._val(tt, x, np.ones(30, bool)):.1f})")
    ok &= check("value: ไม่มีช่วงยาวพอ (เฟรมน้อยกว่า 2) → ยังคืนค่า ไม่ใช่ None",
                sc._val(np.array([0.0]), np.array([7.0]), np.array([True])) == 7.0)

    # 16.3 เวลาเท่าเกณฑ์พอดีต้องไม่ถูกนับว่าผิดเพราะทศนิยม และข้อความไม่ขึ้น "0.40 (ควร 0.40)"
    sc.use_profile("oblique")
    lim = sc.TH["descent_min_s"]
    a, b = sc._fmt_time(lim - 0.004, lim)
    ok &= check("ข้อความเวลา: ปัดแล้วเท่าเกณฑ์ → แสดง 3 ตำแหน่ง", a != b, f"({a} vs {b})")

    # 16.4 write_mp4 ล้มตอนมีไฟล์ชื่อเดิมอยู่แล้ว → ไม่ทิ้ง .part (เกิดจริงเมื่อ Unity เปิดคลิปเก่าค้างแล้วชื่อซ้ำ)
    import clip_recorder as cr4
    with tempfile.TemporaryDirectory() as tmp:
        target = str(Path(tmp) / "rep001_1.mp4")
        cr4.write_mp4(target, (np.zeros((64, 64, 3), np.uint8) for _ in range(10)), 30, (64, 64))

        def boom2():
            yield np.zeros((64, 64, 3), np.uint8)
            raise RuntimeError("พัง")
        n = cr4.write_mp4(target, boom2(), 30, (64, 64))
        ok &= check("เขียนชื่อซ้ำแล้วล้ม → ไม่มี .part ค้าง และไฟล์เดิมยังอยู่", n == 0 and not list(Path(tmp).glob("*.part"))
                    and Path(target).exists(), str(sorted(p.name for p in Path(tmp).iterdir())))

    # 16.5 index.json ถูกเปิดค้าง (Windows) → ลองซ้ำ/ไม่ล้ม และไม่ทิ้ง .tmp; event บอก index_ok
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp)
        app.clip_index = [{"rep_id": 1, "path": "x", "duration_s": 1.0, "annotations": []}]
        r = app._write_index_file()
        ok &= check("เขียน index.json ปกติ → True และไม่มี .tmp ค้าง", r is True and not (Path(tmp) / "index.json.tmp").exists())
        held = open(Path(tmp) / "index.json", "rb")        # จำลองเกมเปิดไฟล์ค้าง (บน Windows ทำให้ os.replace ล้ม)
        try:
            import contextlib
            with contextlib.redirect_stderr(io.StringIO()):
                r2 = app._write_index_file()
        finally:
            held.close()
        ok &= check("index.json ถูกเปิดค้าง → ไม่ล้ม และไม่ทิ้ง index.json.tmp", r2 in (True, False)
                    and not (Path(tmp) / "index.json.tmp").exists(), f"(ผล {r2})")

    # 14.1 ตัวกรองต้อง "ติดกัน" จริง ไม่ใช่ผลรวมเวลา และเฟรมเดียวไม่ผ่านแม้ fps ต่ำ
    for fps in (30, 15, 10):
        tt = np.arange(30) / fps
        one = np.zeros(30, bool); one[10] = True
        apart = np.zeros(30, bool); apart[[3, 25]] = True; apart[10] = True        # ห่างกัน ไม่ติดกัน
        run = np.zeros(30, bool); run[10:10 + max(2, round(0.12 * fps))] = True
        r1, r2, r3 = (bool(sc._sustained(tt, m).any()) for m in (one, apart, run))
        ok &= check(f"{fps} fps: เฟรมเดียว/เฟรมโดดห่างกัน → ไม่นับ, ช่วงติดกัน ≥0.12 วิ → นับ", (not r1) and (not r2) and r3,
                    f"(1 เฟรม={r1}, ห่างกัน={r2}, ติดกัน={r3})")
    m = np.zeros(30, bool); m[5:9] = True; m[20] = True
    out = sc._sustained(np.arange(30) / 30, m)
    ok &= check("ช่วงที่ผ่านคืน mask เฉพาะช่วงนั้น (span ไม่กินทั้งรอบ)", out[5:9].all() and not out[20] and out.sum() == 4)

    # 14.2 Calibrate: ด่านมุมเข่าใช้มัธยฐาน ไม่ล้างเพราะเฟรมเดียว และมีทางออกเมื่อรอนาน
    def noisy_knee(t, i):
        r = standing_raw(t)
        if i % 10 < 3:                                    # โมเดลคลาดมุมเข่า ~30% ของเฟรม (เหมือนที่เห็นในคลิปจริง)
            r.W[sc.L_KNEE], r.W[sc.R_KNEE] = [.15, .25, -.3], [-.15, .25, -.3]
        return r
    c = sc.Calibrator("oblique"); got = None
    for i in range(30 * 4):
        got = c.add(noisy_knee(i / 30, i)) or got
        if got: break
    ok &= check("ยืนเข่าตึงแต่เฟรมที่มุมเข่าคลาด 30% → ผ่าน Calibrate (ไม่ค้างเพราะเฟรมเดียว)", got is not None, c.message)

    def half_squat2(t):
        r = standing_raw(t)
        r.W[sc.L_KNEE], r.W[sc.R_KNEE] = [.15, .25, -.3], [-.15, .25, -.3]
        return r
    c = sc.Calibrator("oblique"); t_ok = None
    for i in range(int(30 * (sc.CALIB_KNEE_WAIT_S + 4))):
        if c.add(half_squat2(i / 30)) is not None:
            t_ok = i / 30; break
    ok &= check(f"ย่อครึ่งนิ่งนาน → ผ่านได้หลังรอเกิน {sc.CALIB_KNEE_WAIT_S:g} วิ (กันเกมค้าง; ไม่ผ่านก่อนหน้านั้น)",
                t_ok is not None and t_ok >= sc.CALIB_KNEE_WAIT_S - 0.5, f"t={t_ok}")

    # 14.3 ย่อค้างนาน (นั่งพัก/คุกเข่า) ต้องไม่ปล่อยรอบเปิดค้าง และไม่นับตอนลุกขึ้นเป็นสควอช
    tr, t, rejects, reps = sc.RepTracker(), 0.0, [], 0
    for _ in range(30):
        tr.update(fd(t, 1.0), t); t += 1 / 30
    for _ in range(int(30 * (sc.MAX_REP_S + 4))):
        reps += tr.update(fd(t, 0.55), t) is not None
        if tr.last_reject:
            rejects.append(tr.last_reject); tr.last_reject = None
        t += 1 / 30
    for x in np.linspace(0.55, 1.0, 30):
        reps += tr.update(fd(t, x), t) is not None
        if tr.last_reject:
            rejects.append(tr.last_reject); tr.last_reject = None
        t += 1 / 30
    ok &= check(f"ย่อค้างเกิน {sc.MAX_REP_S:g} วิ → rep_rejected too_long และไม่นับตอนลุกขึ้น", "too_long" in rejects and reps == 0,
                f"(ไม่นับ={rejects}, rep={reps})")

    # 14.4 recalibrate ระหว่างย่อ → ปิดด้วย rep_rejected (เดิมเงียบ ค้างเป็น DOWN)
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp, ["--no-clips"])
        app.set_state("PLAY", 0.0); app.tracker.phase = "DOWN"
        app.command("recalibrate", 1.0)
        ev = [e for e in app.out.log if e["type"] == "rep_rejected"]
        ok &= check("recalibrate กลางรอบ → rep_rejected interrupted (cause=recalibrate) และ tracker กลับ READY",
                    len(ev) == 1 and ev[0].get("cause") == "recalibrate" and app.tracker.phase == "READY", str(ev))
        app.set_state("PLAY", 2.0); app.calib_msg, app.calib_msg_t = "", -1e9
        app.calib.message = "ก"; app._emit_calib_status(10.0); app.calib.message = "ข"; app._emit_calib_status(10.1)
        n_status = len([e for e in app.out.log if e["type"] == "calib_status"])
        ok &= check("calib_status ไม่ส่งถี่กว่า 0.5 วิเมื่อข้อความสลับ (กันกะพริบ)", n_status == 1, f"(ได้ {n_status})")

    # 14.5 Coach card ใช้ tip ตรงกับปัญหา (โหมด Python คุมเทิร์น)
    import session as ss
    from collections import Counter
    tm = ss.TurnManager()
    tm.error_ids[10] = 5
    tm.error_text[10] = Counter({"สะโพกขึ้นก่อนไหล่ ลำตัวโน้มไปข้างหน้าตอนลุก": 5})
    card = tm.coach_card()
    ok &= check("Coach card ข้อ 10 ผิดเพราะสะโพกขึ้นก่อน → tip พูดเรื่องสะโพก", card and "สะโพก" in card["how_to_fix"], str(card))

    # 17) โหมดสอน (tutorial): เกมเลือกได้ว่าตรวจข้อไหน (1 → 1,2 → 1,2,3 ...)
    steps = sc.tutorial_steps()
    ok &= check("tutorial_steps: 11 ขั้น ขั้น N ตรวจข้อ 1..N สะสม และมีข้อความครบ",
                len(steps) == 11 and all(st["check_ids"] == list(range(1, st["step"] + 1)) and st["goal"] and st["how_to"]
                                         and st["name"] for st in steps))
    ok &= check("normalize_check_ids: รับเลข 1-11, ปฏิเสธค่าแปลก/ว่าง",
                sc.normalize_check_ids([3, 1, 1]) == [1, 3] and sc.normalize_check_ids([0]) is None
                and sc.normalize_check_ids([12]) is None and sc.normalize_check_ids([]) is None
                and sc.normalize_check_ids("x") is None and sc.normalize_check_ids(None) is None)
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp)
        app.command("tutorial_step", 1.0, {"step": 2})
        ev = [e for e in app.out.log if e["type"] == "tutorial_step"]
        ok &= check("tutorial_step 2 → active_checks=[1,2] และส่ง event tutorial_step พร้อมข้อความ",
                    app.active_checks == [1, 2] and len(ev) == 1 and ev[0]["check_ids"] == [1, 2] and ev[0]["goal"], str(ev))
        app.command("tutorial_step", 1.1, {"step": 99})
        app.command("set_checks", 1.2, {"ids": ["x"]})
        bad = [e for e in app.out.log if e["type"] == "command_ignored"]
        ok &= check("พารามิเตอร์ผิด → command_ignored และ active_checks ไม่เปลี่ยน", len(bad) == 2 and app.active_checks == [1, 2], str(bad))
        app.command("set_checks", 1.3, {"ids": [5, 3]})
        ok &= check("set_checks [5,3] → [3,5]", app.active_checks == [3, 5])
        app.command("get_tutorial", 1.4)
        ev = [e for e in app.out.log if e["type"] == "tutorial_steps"]
        ok &= check("get_tutorial ส่งครบ 11 ขั้น", len(ev) == 1 and len(ev[0]["steps"]) == 11)
        app.command("all_checks", 1.5)
        ok &= check("all_checks → กลับไปตรวจครบ (None)", app.active_checks is None)
        json.dumps(list(app.out.log), ensure_ascii=False, allow_nan=False)
    s2 = sd.open_cmd_socket(0)
    srv2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv2.bind(("127.0.0.1", 0)); srv2.setblocking(False)
    tx2 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx2.sendto(b'{"cmd": "tutorial_step", "step": 3}', srv2.getsockname()); tx2.sendto(b"tutorial_step", srv2.getsockname())
    tx2.sendto(b'{"cmd": "pause"}', srv2.getsockname())
    import time as _t; _t.sleep(0.05)
    got = sd.read_commands(srv2)
    ok &= check("อ่านคำสั่งมีพารามิเตอร์ทาง UDP ได้ (JSON) ส่วนข้อความเปล่าที่ต้องมี step ก็ถูกส่งต่อให้ตรวจเอง",
                got[0] == ("tutorial_step", {"step": 3}) and got[-1] == "pause", str(got))
    srv2.close(); tx2.close()

    # 18) ข้อความที่ผู้เล่นอ่าน: คำธรรมดา ไม่มีองศา บอกทิศ/มากน้อย/ต้องแก้อีกแค่ไหน
    sc.use_profile("oblique")
    TH_ = sc.TH
    samples = [
        {"id": 1, "value": TH_["head_down_deg"] + 1, "issues": ["ก้มหน้ามากเกินไป"]},
        {"id": 1, "value": TH_["head_down_deg"] * 2.2, "issues": ["ก้มหน้ามากเกินไป"]},
        {"id": 3, "value": TH_["torso_lean_deg"] + 8, "issues": ["โน้มลำตัวไปข้างหน้ามากเกินไป"]},
        {"id": 4, "value": 0.07, "issues": ["สะโพกสองข้างสูงไม่เท่ากัน"]},
        {"id": 6, "value": TH_["shin_deg"] + 24, "issues": ["x"]},
        {"id": 7, "value": 0.09, "issues": ["x"]},
        {"id": 8, "value": 0.2, "issues": ["x"]},
        {"id": 9, "value": TH_["depth_hip_above_knee_m"] + 0.05, "issues": ["x"]},
        {"id": 10, "value": 0.2, "issues": ["ลุกขึ้นเร็วเกินไป ควบคุมจังหวะ"]},
    ]
    texts = [sc.detail_text(r) for r in samples]
    ok &= check("detail_text: ทุกข้อมีข้อความ ไม่มีสัญลักษณ์องศา/คำว่า 'ควรไม่เกิน' และมีลูกศรบอกวิธีแก้",
                all(t and "°" not in t and "ควรไม่เกิน" not in t and "→" in t for t in texts), str(texts))
    ok &= check("detail_text: เกินนิดเดียว = 'เกินไปนิดหน่อย' (ไม่ใช่ 'ผิดเล็กน้อย') ส่วนเกินเท่าตัว = 'เกินไปมาก'",
                "เกินไปนิดหน่อย" in texts[0] and "เกินไปมาก" in texts[1] and "เล็กน้อย" not in texts[0], f"{texts[0]} | {texts[1]}")
    ok &= check("detail_text: ความลึกบอกเป็น ซม. ที่ต้องย่อเพิ่ม (0.05 ม. = 5 ซม.)", "5 ซม." in texts[7], texts[7])
    ok &= check("detail_text: ไม่มีค่า/ข้ออื่น → None (ไม่ล้ม)", sc.detail_text({"id": 5, "value": 0.3, "issues": ["เข่าหุบ"]}) is None
                and sc.detail_text({"id": 1, "value": None, "issues": []}) is None)
    _pen_saved, sc.PENALIZED_IDS = sc.PENALIZED_IDS, None          # ข้อ 1 ปกติไม่นับโทษแล้ว (เกณฑ์เทรนเนอร์) → ปิดตัวกรองชั่วคราวเพื่อทดสอบรูปแบบ payload
    pl = sc.rep_payload(1, sc.Rep([], 0.0), [sc._res(1, False, "medium", ["ก้มหน้ามากเกินไป"], [0.0, 1.0], TH_["head_down_deg"] + 20)])
    sc.PENALIZED_IDS = _pen_saved
    ann = pl["annotations"][0] if pl["annotations"] else {}
    ok &= check("payload: detail เป็นคำธรรมดา และเก็บข้อความเทคนิคไว้ที่ detail_tech (ไว้จูน)",
                ann.get("detail") and "°" not in ann["detail"] and "°" in (ann.get("detail_tech") or ""), str(ann))

    # 19) ผลตรวจ reviewer รอบ 6: คำสั่งแปลกต้องไม่ล้มโปรแกรม + ชนิดข้อมูลเข้ม + ข้อความไม่พังเมื่อเกณฑ์เป็น 0
    inf = float("inf")
    ok &= check("as_int/normalize: ปฏิเสธ bool, สตริง, dict, 1.9, Infinity, NaN; รับ 2.0",
                sc.as_int(True) is None and sc.as_int("2") is None and sc.as_int(1.9) is None and sc.as_int(inf) is None
                and sc.as_int(float("nan")) is None and sc.as_int(2.0) == 2 and sc.as_int(3) == 3
                and sc.normalize_check_ids([True]) is None and sc.normalize_check_ids("123") is None
                and sc.normalize_check_ids({"4": 1}) is None and sc.normalize_check_ids([1.9, 2]) is None
                and sc.normalize_check_ids([inf]) is None and sc.normalize_check_ids([2.0, 1]) == [1, 2])
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp)
        crashed = None
        for c, a in (("set_checks", {"ids": [inf]}), ("tutorial_step", {"step": inf}), ("tutorial_step", {"step": 1e400}),
                     ("tutorial_step", {"step": True}), ("set_checks", {"ids": "123"}), ("tutorial_step", {"step": "2"})):
            try:
                app.command(c, 1.0, a)
            except Exception as exc:                          # noqa: BLE001
                crashed = (c, a, repr(exc))
        bad = [e for e in app.out.log if e["type"] == "command_ignored"]
        ok &= check("คำสั่งโหมดสอนที่ค่าแปลก (Infinity/1e400/bool/สตริง) → command_ignored ไม่ล้ม และไม่เปลี่ยนค่า",
                    crashed is None and len(bad) == 6 and app.active_checks is None, str(crashed or len(bad)))
        app.last_rep = {"rep_id": 1}
        app.command("tutorial_step", 2.0, {"step": 1})
        ok &= check("เปลี่ยนข้อที่ตรวจ → ล้างผลรอบก่อนที่ค้างบนจอ", app.last_rep is None)
    sc.use_profile("oblique")
    old_lim = sc.TH["head_down_deg"]
    try:
        sc.TH["head_down_deg"] = 0.0
        t0 = sc.detail_text({"id": 1, "value": 5.0, "issues": ["x"]})
    except Exception as exc:                                  # noqa: BLE001
        t0 = f"พัง {exc!r}"
    finally:
        sc.TH["head_down_deg"] = old_lim
    ok &= check("detail_text: เกณฑ์เป็น 0 ไม่หารศูนย์", isinstance(t0, str) and "พัง" not in t0, str(t0))
    ok &= check("detail_text ข้อ 8: เวลาใกล้เกณฑ์ไม่ปัดจนขัดกัน (0.37 → '0.37' ไม่ใช่ '0.4')",
                "0.37" in (sc.detail_text({"id": 8, "value": 0.37, "issues": ["x"]}) or ""))

    # 20) ผลตรวจ reviewer รอบ 7
    srv3 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); srv3.bind(("127.0.0.1", 0)); srv3.setblocking(False)
    tx3 = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for payload in (b"[" * 4000, b'{"cmd":"pause"}\x00', b'{"cmd":["start"]}', b"\xff\xfe\x00", b'{"cmd":"set_checks","ids":' + b"[" * 3000):
        tx3.sendto(payload, srv3.getsockname())
    tx3.sendto(b"quit", srv3.getsockname())
    import time as _t3; _t3.sleep(0.05)
    try:
        got3 = sd.read_commands(srv3)
        err3 = None
    except Exception as exc:                              # noqa: BLE001
        got3, err3 = None, repr(exc)
    ok &= check("read_commands: JSON ซ้อนลึก/ไบนารี/ชนิดแปลก ไม่โยน exception และยังอ่านคำสั่งที่ถูกต้องที่ตามมาได้",
                err3 is None and got3 is not None and "quit" in got3, str(err3 or got3))
    srv3.close(); tx3.close()

    def R(i, ok_, conf="high"):
        return {"id": i, "ok": ok_, "confidence": conf}
    ok &= check("step_status: ทุกข้อวัดได้และไม่ผิด → passed",
                sc.step_status([R(1, True, "medium"), R(2, False, "low")], []) == ("passed", []))
    ok &= check("step_status: มีข้อถูกนับโทษ → failed",
                sc.step_status([R(1, False, "medium")], [1])[0] == "failed")
    ok &= check("step_status: วัดไม่ได้ (ok=None) หรือความเชื่อถือต่ำ (รวมผิดแต่ low) → unmeasured ไม่ใช่ passed",
                sc.step_status([R(1, None, "low")], []) == ("unmeasured", [1])
                and sc.step_status([R(1, True, "low")], []) == ("unmeasured", [1])
                and sc.step_status([R(1, False, "low")], []) == ("unmeasured", [1]))
    ok &= check("step_status: เลือกแต่ข้อ 2 (ประมาณค่า) → unmeasured ไม่ใช่ passed", sc.step_status([R(2, True, "low")], [])[0] == "unmeasured"
                and sc.step_status([], [])[0] == "unmeasured")
    ok &= check("step_status: มองไม่เห็นเท้า ข้อ 3/10 วัดได้ไม่ครบ → unmeasured",
                sc.step_status([R(3, True, "medium")], [], fwd_known=False) == ("unmeasured", [3])
                and sc.step_status([R(3, True, "medium")], [], fwd_known=True)[0] == "passed")
    with tempfile.TemporaryDirectory() as tmp:
        app2 = make_app(tmp)
        app2.command("tutorial_step", 1.0, {"step": 2})
        ev2 = [e for e in app2.out.log if e["type"] == "tutorial_step"]
        ok &= check("tutorial_step → ไม่มี warning (เหลือโหมด oblique โหมดเดียว)", ev2 and "warning" not in ev2[0])

    # 15) เตือนตำแหน่งยืน (position_hint)
    import position_hint as ph

    def body(**over):
        lm = np.full((33, 2), 0.5, dtype=np.float32)       # ตัวกลางภาพ สูง ~0.7 ของภาพ
        lm[0] = (0.5, 0.15)
        for i in (11, 12):
            lm[i] = (0.5, 0.30)
        for i in (23, 24):
            lm[i] = (0.5, 0.55)
        for i in (25, 26):
            lm[i] = (0.5, 0.72)
        for i in (27, 28, 29, 30, 31, 32):
            lm[i] = (0.5, 0.85)
        for k, v in over.items():
            lm[int(k[1:])] = v
        return lm
    vis_ok = np.ones(33)
    ok &= check("ตำแหน่งปกติ → ไม่เตือน", ph.classify(body(), vis_ok) is None)
    ok &= check("เท้าชิดขอบล่าง → ถอยหลังให้เห็นเท้า", ph.classify(body(_31=(0.5, 0.99)), vis_ok) == "feet_cut")
    ok &= check("หัวชิดขอบบน → ถอยหลังให้เห็นหัว", ph.classify(body(_0=(0.5, 0.01)), vis_ok) == "head_cut")
    ok &= check("หัวและเท้าชิดขอบพร้อมกัน → ถอยหลังให้เห็นทั้งตัว",
                ph.classify(body(_0=(0.5, 0.01), _31=(0.5, 0.99)), vis_ok) == "step_back")
    # ภาพจากกล้องที่ยังไม่พลิก: ตัวชิดขอบซ้ายของภาพกล้อง = ขอบขวาของจอแบบกระจก → ให้ขยับไปทางซ้ายของจอ
    ok &= check("ชิดขอบซ้ายของภาพกล้อง → ขยับไปทางซ้ายของจอ (กระจก)", ph.classify(body(_27=(0.02, 0.85)), vis_ok) == "move_left")
    ok &= check("ชิดขอบขวาของภาพกล้อง → ขยับไปทางขวาของจอ (กระจก)", ph.classify(body(_28=(0.98, 0.85)), vis_ok) == "move_right")
    small = body(_0=(0.5, 0.40), _31=(0.5, 0.65), _32=(0.5, 0.65), _27=(0.5, 0.64), _28=(0.5, 0.64),
                 _29=(0.5, 0.64), _30=(0.5, 0.64))
    ok &= check("ตัวเล็กเกินไป (ไกล) → เข้าใกล้กล้อง", ph.classify(small, vis_ok) == "too_far")
    vis_low = vis_ok.copy()
    vis_low[[27, 29, 31]] = 0.2
    ok &= check("เท้าข้างหนึ่งมั่นใจต่ำ → เท้าไม่ชัด", ph.classify(body(), vis_low) == "feet_unclear")
    ok &= check("ไม่มีข้อมูล → ไม่เตือน (ใช้ระบบ tracking_lost)", ph.classify(None, None) is None)
    h = ph.PositionHint()
    edge = body(_31=(0.5, 0.99))
    r0 = h.update(edge, vis_ok, 0.0)
    r1 = h.update(edge, vis_ok, 0.3)
    r2 = h.update(edge, vis_ok, 0.7)
    ok &= check("เตือนเมื่อเกิดต่อเนื่องเกิน SHOW_AFTER_S เท่านั้น (ไม่กะพริบ)", r0 is None and r1 is None and r2 and r2[0] == "feet_cut")
    r3 = h.update(body(), vis_ok, 0.8)
    r4 = h.update(body(), vis_ok, 1.3)
    ok &= check("กลับปกติแล้วเลิกเตือนหลัง CLEAR_AFTER_S", r3 is not None and r4 is None)
    h2 = ph.PositionHint()
    for t in (0.0, 0.3, 0.7):
        h2.update(body(), vis_low, t, squatting=True)
    ok &= check("ตอนกำลังย่อไม่เตือนเรื่องเท้าไม่ชัด/ตัวเล็ก", h2.shown is None)

    # 16) ข้อความรีเพลย์เป็นข้อมูล (captions.json) ตรงกับวิดีโอ และ --clip-text none ไม่ฝังข้อความ
    import time as _time
    import cv2 as _cv2
    ring3 = cr.FrameRing(store_images=True)
    for i in range(90):
        ring3.add(i / 30, np.full((640, 480, 3), 90, np.uint8), np.full((33, 2), 0.5, np.float32), np.ones(33, np.float32))
    ann3 = [{"check_id": 5, "name": "เข่าด้านหน้า", "what_wrong": "เข่าหุบ", "detail": "", "how_to_fix": "ดันเข่าออก",
             "start_s": 1.0, "end_s": 1.8, "peak_s": 1.4}]
    with tempfile.TemporaryDirectory() as d3:
        means = {}
        for burn in (True, False):
            rec3 = cr.ClipRecorder(ring3, d3, burn_text=burn)
            p3 = rec3.save_async(1, ann3, 30.0, tag="_b" if burn else "_n")
            while rec3.pending():
                _time.sleep(0.1)
            cap = json.loads(Path(p3).with_suffix(".captions.json").read_text(encoding="utf-8"))
            v3 = _cv2.VideoCapture(p3)
            nfr = int(v3.get(_cv2.CAP_PROP_FRAME_COUNT))
            v3h = v3.get(_cv2.CAP_PROP_FRAME_HEIGHT)
            v3.set(_cv2.CAP_PROP_POS_FRAMES, 5)
            fr5 = v3.read()[1]
            means[burn] = float(fr5[-90:-14].std())            # แถบข้อความใต้ภาพ (ข้อความ "ครั้งที่/ข้อ/แก้") — ไม่ฝัง = ภาพเรียบ std ≈ 0 (ข้อความไม่ทับภาพกล้องอีกแล้ว)
            v3.release()
            c0 = cap["captions"][0]
            ok &= check(f"captions.json (burn={burn}) ระยะเวลา/ขนาดตรงกับวิดีโอ",
                        abs(cap["duration_s"] - nfr / 30) < 0.04 and cap["width"] == 480 and cap["image_height"] == 640
                        and cap["height"] == 640 + cap["strip_height"] == int(v3h) and (cap["strip_height"] > 0) is burn
                        and cap["orientation"] == "portrait" and cap["text_burned_in"] is burn)
            ok &= check(f"captions มีข้อความและช่วงหยุดภาพอยู่ในคลิป (burn={burn})",
                        c0["how_to_fix"] == "ดันเข่าออก" and 0 <= c0["start_s"] < c0["freeze_start_s"] < c0["freeze_end_s"] <= cap["duration_s"] + 0.04)
        ok &= check("--clip-text none: ภาพไม่มีข้อความฝัง (แถบบนต่างจากแบบฝัง)", means[True] > means[False] + 1.0,
                    f"{means[True]:.1f} vs {means[False]:.1f}")

    # 17) ผลรีวิว: เฟรมเพี้ยนเฟรมเดียวต้องไม่กลายเป็นจุดต่ำสุด; ป้าย/captions ของข้อ 10
    rel_spike = np.array([1.0, 0.95, 1.008, 0.395, 0.679, 0.6, 0.5, 0.4, 0.5, 0.8, 1.0])
    ok &= check("_bottom ข้ามเฟรมเดียวที่เพี้ยน (ไม่ใช่ index 3)", sc._bottom(rel_spike) in (6, 7), f"got {sc._bottom(rel_spike)}")
    ok &= check("ป้ายข้อ 10 ตามสาเหตุจริง", cr.joint_label({"check_id": 10, "name": "x", "what_wrong": "สะโพกขึ้นก่อนไหล่"}) == "สะโพกขึ้นก่อน"
                and cr.joint_label({"check_id": 10, "name": "x", "what_wrong": "ขึ้นเร็ว"}) == "ขึ้นเร็ว")
    ann_two = [dict(ann3[0]), dict(ann3[0], check_id=8, name="จังหวะลง", start_s=0.5, end_s=1.2, peak_s=0.9)]
    cap2 = cr.build_captions(ring3.window(0, 3), ann_two, 1, (480, 640))
    c5 = [c for c in cap2["captions"] if c["check_id"] == 5][0]
    c8 = [c for c in cap2["captions"] if c["check_id"] == 8][0]
    ok &= check("captions: ช่วงหยุดภาพของข้อหนึ่งไม่ทับซ้อนช่วงของอีกข้อ",
                not (c8["start_s"] < c5["freeze_end_s"] and c5["freeze_start_s"] < c8["end_s"]) or c8["end_s"] <= c5["freeze_start_s"] or c8["start_s"] >= c5["freeze_end_s"],
                f"8:{c8['start_s']}-{c8['end_s']} 5 freeze:{c5['freeze_start_s']}-{c5['freeze_end_s']}")

    # 18) เกณฑ์เทรนเนอร์: นับโทษเฉพาะเข่า(5)/ความลึก(9)/ระยะเท้า(11); ความลึก ~0.05; ระยะเท้าเทียบไหล่
    res_t = [sc._res(1, False, "high", ["x"], [0, 1], 40.0), sc._res(9, False, "high", ["y"], [0, 1], 0.1),
             sc._res(5, False, "medium", ["z"], [0, 1], 0.2), sc._res(11, False, "low", ["w"], [0, 1], 1.5)]
    ok &= check("penalties(): เฉพาะข้อ 5/9/11 ที่ผิด+ความเชื่อถือ ≥ medium (ข้อ 1 ไม่นับ, ข้อ 11 low ไม่นับ)",
                sorted(r["id"] for r in sc.penalties(res_t)) == [5, 9] and sc.PENALIZED_IDS == (5, 9, 11))
    ok &= check("ข้อ 9 (oblique) เกณฑ์ 0.05: ท่าถูก 0.03 ผ่าน / ท่าตื้น 0.07 ไม่ผ่าน",
                sc.th_for("oblique")["depth_hip_above_knee_m"] == 0.05)

    def stance_rep(ratio):
        fr = []
        for k in range(20):
            P = np.zeros((33, 3)); P[sc.L_SH] = (-0.15, 1.4, 0); P[sc.R_SH] = (0.15, 1.4, 0)
            P[sc.L_ANK] = (-0.15 * ratio, 0, 0); P[sc.R_ANK] = (0.15 * ratio, 0, 0)
            fr.append(sc.FrameData(k / 30, P, np.ones(33), 1.0, None))
        return sc.Rep(fr, 0.0)
    sc.use_profile("oblique")
    r_ok, r_wide, r_narrow = (sc.check_11_stance(stance_rep(x), None, "oblique") for x in (0.9, 1.5, 0.3))
    ok &= check("ข้อ 11: เท้า 0.9 เท่าไหล่ผ่าน / 1.5 กว้างเกิน / 0.3 ชิดเกิน",
                r_ok["ok"] is True and r_wide["ok"] is False and r_narrow["ok"] is False, f"{r_ok['value']:.2f} {r_wide['value']:.2f} {r_narrow['value']:.2f}")

    # 19) ข้อ 9 ย่อลึกเกินไป (เทรนเนอร์: ลึกเกินก็ไม่ดี)
    def depth_rep(drop):                                   # drop = สะโพกสูงกว่าเข่ากี่เมตร (ติดลบ = สะโพกต่ำกว่าเข่า)
        fr = []
        for k in range(30):
            P = np.zeros((33, 3)); P[sc.L_HIP] = P[sc.R_HIP] = (0, 0.5, 0)
            P[sc.L_KNEE] = P[sc.R_KNEE] = (0, 0.5 - drop, 0)
            fr.append(sc.FrameData(k / 30, P, np.ones(33), float(1.0 - 0.7 * np.sin(np.pi * k / 29)), None))
        return sc.Rep(fr, 0.0)
    sc.use_profile("oblique")
    r_deep, r_fine, r_shallow = (sc.check_09_depth(depth_rep(d), None, "oblique") for d in (-0.12, -0.04, 0.08))
    ok &= check("ข้อ 9: ลึกเกิน (−0.12) ผิด / พอดี (−0.04) ผ่าน / ตื้น (+0.08) ผิด และข้อความต่างกัน",
                r_deep["ok"] is False and "ลึกเกิน" in r_deep["issues"][0] and r_fine["ok"] is True
                and r_shallow["ok"] is False and "ไม่ลึกพอ" in r_shallow["issues"][0],
                f"{r_deep['value']} {r_fine['value']} {r_shallow['value']}")
    ok &= check("ข้อ 9 ลึกเกิน: คำแนะนำ/รายละเอียดเป็นเรื่องลึกเกิน ไม่ใช่ 'ย่อลึกขึ้น'",
                "ไม่ต้องย่อลึกกว่า" in sc.tip_for(r_deep) and "ไม่ต้องลึกกว่านี้" in (sc.detail_text(r_deep) or "")
                and "ย่อให้ลึกขึ้น" not in sc.tip_for(r_deep))

    # 20) --external-menu: เมนูในตัวต้องไม่ออก/เล่นต่อ/เริ่มเอง (Unity คุมเมนู); ไม่ใส่ = ทำงานเหมือนเดิม
    class _FakeControl:
        def __init__(self, pointer, gesture):
            self.ret = {"pointer": pointer, "gesture": gesture}

        def update(self, *a, **k):
            return self.ret
    quit_btn = next(b for b in sd.bc.Menu([sd.bc.Button("QUIT", "ออก", 0.30, 0.60, 0.40, 0.14)]).buttons)
    ptr_on = {"active": True, "x": 0.5, "y": 0.65, "hand": "R"}
    ptr_off = {"active": False, "x": 0.0, "y": 0.0, "hand": None}
    with tempfile.TemporaryDirectory() as tmp:
        for ext in (False, True):
            app = make_app(tmp, ("--external-menu",) if ext else ())
            app.state = "PAUSED"
            app.pause_menu = sd.bc.Menu([sd.bc.Button("QUIT", "ออก", 0.30, 0.60, 0.40, 0.14)])
            app.control = _FakeControl(ptr_on, None)
            for k in range(40):                              # ชี้ปุ่ม QUIT ค้าง ~2 วินาที (เกิน DWELL)
                app.step(np.zeros((480, 640, 3), np.uint8), None, 1.0 + k * 0.05, 1.0 + k * 0.05)
            ok &= check(f"ชี้ปุ่ม Quit ในตัวค้าง (external_menu={ext}) → {'ไม่ออก' if ext else 'ออก (พฤติกรรมเดิม)'}",
                        app.quit is (not ext))
            app.quit, app.state = False, "PAUSED"
            app.control = _FakeControl(ptr_off, "start")
            app.step(np.zeros((480, 640, 3), np.uint8), None, 5.0, 5.0)
            ok &= check(f"ท่ามือ 'start' ตอนพัก (external_menu={ext}) → {'ยังพักอยู่' if ext else 'เล่นต่อ'}",
                        (app.state == "PAUSED") == ext, app.state)
            app.state = "PLAY"
            app._frame_for_ring = np.zeros((480, 640, 3), np.uint8)
            app.control = _FakeControl(ptr_off, "pause")
            app.step(np.zeros((480, 640, 3), np.uint8), None, 6.0, 6.0)
            ok &= check(f"ท่ามือ 'pause' ตอนเล่น (external_menu={ext}) → {'ไม่หยุดเอง' if ext else 'หยุดเอง'}",
                        (app.state == "PLAY") == ext, app.state)

    # 21) pointer มี state + camera_lost ส่ง pointer active=false 1 ครั้ง; set_rotate; clip_ready status/error
    class _FakeSock:
        def __init__(self):
            self.sent = []

        def sendto(self, data, addr):
            self.sent.append(json.loads(data.decode("utf-8")))
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp, ("--external-menu",))
        app.out.sock, app.out.addr = _FakeSock(), ("127.0.0.1", 1)
        app.state = "MENU"
        app.control = _FakeControl(ptr_off, None)
        app.step(np.zeros((480, 640, 3), np.uint8), None, 1.0, 1.0)
        ptrs = [e for e in app.out.sock.sent if e["type"] == "pointer"]
        ok &= check("pointer มีฟิลด์ state", bool(ptrs) and ptrs[-1].get("state") == "MENU", ptrs[-1:] )
        app.out.sock.sent.clear()
        app.on_camera_lost()
        app.on_camera_lost()                                 # เรียกซ้ำต้องไม่ส่งซ้ำ
        ptrs = [e for e in app.out.sock.sent if e["type"] == "pointer"]
        ok &= check("กล้องหลุด → pointer active=false reason=camera_lost state ส่ง 1 ครั้ง",
                    len(ptrs) == 1 and ptrs[0]["active"] is False and ptrs[0]["reason"] == "camera_lost"
                    and ptrs[0]["state"] == "MENU", ptrs)

        # set_rotate
        app = make_app(tmp)
        app.state = "PLAY"
        n0 = len(app.out.log)
        app.command("set_rotate", 3.0, {"deg": 90})
        ok &= check("set_rotate 90 → rotate=90 และ recalibrate (กลับ PREP)", app.rotate == 90 and app.state == "PREP", (app.rotate, app.state))
        evs = [e["type"] for e in list(app.out.log)[n0:]]
        ok &= check("set_rotate ตอบ command_ok", "command_ok" in evs, evs)
        for bad in (45, "90", True, 90.5, None, float("inf")):
            app.state = "PLAY"
            n0 = len(app.out.log)
            app.command("set_rotate", 4.0, {"deg": bad})
            e = list(app.out.log)[n0:]
            ok &= check(f"set_rotate deg={bad!r} → command_ignored มี reason ไม่เปลี่ยนค่า",
                        app.rotate == 90 and app.state == "PLAY" and e and e[-1]["type"] == "command_ignored" and e[-1].get("reason"), e)
        app.command("set_rotate", 5.0, {})
        ok &= check("set_rotate ไม่มี deg → command_ignored", list(app.out.log)[-1]["type"] == "command_ignored")
        rs, ss = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rs.bind(("127.0.0.1", 0))
        rs.setblocking(False)
        ss.sendto(b'{"cmd":"set_rotate","deg":180}', rs.getsockname())
        import time as _t
        _t.sleep(0.1)
        ok &= check("read_commands รับ set_rotate เป็นคำสั่งมีพารามิเตอร์", sd.read_commands(rs) == [("set_rotate", {"deg": 180})])
        rs.close(); ss.close()
        app.state = "MENU"
        app.command("set_rotate", 6.0, {"deg": 270})
        ok &= check("set_rotate ตอน MENU เปลี่ยนค่าแต่ไม่เริ่มเกิน (ยัง MENU)", app.rotate == 270 and app.state == "MENU", app.state)
        # calibrated มี rotate/flip_source
        app2 = make_app(tmp, ("--rotate", "90", "--flip-source"))
        app2.state = "CALIBRATE"
        for k in range(80):
            app2.step(np.zeros((480, 640, 3), np.uint8), standing_raw(k / 30), k / 30, k / 30)
            if app2.state == "PLAY":
                break
        cal = [e for e in app2.out.log if e["type"] == "calibrated"]
        ok &= check("calibrated มี rotate=90 flip_source=True", bool(cal) and cal[0].get("rotate") == 90 and cal[0].get("flip_source") is True, cal)

        # clip_ready failed
        import clip_recorder as _cr
        ring = _cr.FrameRing(store_images=False)
        rec = _cr.ClipRecorder(ring, str(Path(tmp) / "c"))
        got = []
        rec.save_async(1, [{"check_id": 1, "start_s": 0.0, "end_s": 1.0}], 30.0, on_done=lambda p, d: got.append((p, d, rec.errors.get(1))))
        rec.wait(5)
        ok &= check("ring ว่าง → on_done path=None + มีข้อความ error", got and got[0][0] is None and got[0][2], got)
        # abandon
        rec._q.put(("y.mp4", [], [], 8, lambda p, d: got.append(("abandoned", rec.errors.get(8))), (2, 2), True))
        # (ถ้าเธรดหยิบไปก่อน abandon ก็ยังได้ on_done(None, None) เหมือนกัน เพราะรายการนี้ไม่มีเฟรม)
        rec.abandon()
        rec.wait(5)
        ok &= check("abandon/ล้มเหลว → on_done ถูกเรียกครบ ไม่เงียบ", any(g[0] == "abandoned" for g in got), got)

    # 22) รอบ 2: orient_frame/auto-baseline ส่งต่อ rotate+flip, Calibrator ใช้เกณฑ์ข้อ 11, set_rotate ตอนพัก,
    #     คำเตือน external-menu, captions_path ใน index.json
    import clip_test as ct
    fr = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)
    ok &= check("orient_frame: flip ก่อน rotate",
                np.array_equal(ct.orient_frame(fr, 90, True), sd.cv2.rotate(sd.cv2.flip(fr, 1), sd.cv2.ROTATE_90_CLOCKWISE))
                and not np.array_equal(ct.orient_frame(fr, 90, True), sd.cv2.flip(sd.cv2.rotate(fr, sd.cv2.ROTATE_90_CLOCKWISE), 1))
                and np.array_equal(ct.orient_frame(fr), fr))
    seen = {}
    real_extract = ct.extract_raws
    if not Path("try_clip/It-1F.mp4").exists():
        print("[SKIP] --auto-baseline rotate/flip: ไม่พบ try_clip/It-1F.mp4 (คลิปไม่ได้อยู่ใน repo)")
    else:
        ct.extract_raws = lambda path, rotate=0, flip=False: (seen.update(rotate=rotate, flip=flip) or ([], 30.0))
        try:
            with tempfile.TemporaryDirectory() as tmp_ab:          # ห้ามแตะ clips\ ของผู้ใช้
                sd.main(["--source", "try_clip/It-1F.mp4", "--auto-baseline", "--headless", "--quiet", "--rotate", "90",
                         "--flip-source", "--clips-dir", tmp_ab, "--no-clips"])
        except RuntimeError:
            pass
        finally:
            ct.extract_raws = real_extract
        ok &= check("--auto-baseline ส่ง rotate/flip ให้ extract_raws", seen == {"rotate": 90, "flip": True}, seen)
    ct.extract_raws = real_extract

    def wide_raw(t, half_ank):
        r = standing_raw(t)
        r.W[sc.L_ANK][0], r.W[sc.R_ANK][0] = half_ank, -half_ank
        return r
    for half, expect_ok, label in ((0.28, False, "ratio 1.4 ถูกปฏิเสธ"), (0.17, True, "ratio 0.85 ผ่าน"), (0.08, False, "ratio 0.4 ต่ำไป")):
        c = sc.Calibrator("oblique")
        res = None
        for i in range(90):
            res = c.add(wide_raw(i / 30, half))
            if res is not None:
                break
        ok &= check(f"Calibrate (3 วิแรก): {label}", (res is not None) == expect_ok, c.message)
        if not expect_ok:
            ok &= check(f"  ข้อความตอน Calibrate ({label}) พูดถึงช่วงสะโพก/ไหล่", "สะโพก" in c.message, c.message)

    # ด่านระยะเท้า: มัธยฐานหน้าต่าง, บล็อกจนกว่าจะผ่าน (ไม่มีทางออกตามเวลา), ข้อความคงอยู่ตลอด
    def run_cal(frames, fps=30):
        """frames: ลิสต์ของ RawFrame หรือ None → (ผล Baseline หรือ None, ข้อความทุกเฟรมที่ยังไม่ผ่าน, calibrator)"""
        c, res, msgs = sc.Calibrator("oblique"), None, []
        for r in frames:
            res = c.add(r)
            if res is not None:
                break
            msgs.append(c.message)
        return res, msgs, c
    res, _, c = run_cal([wide_raw(i / 30, 0.40 if i % 10 == 5 else 0.17) for i in range(150)])
    ok &= check("Calibrate: ratio 0.85 + สไปก์ 2.0 สองข้างทุก 10 เฟรม → ผ่าน (ไม่ค้าง)", res is not None, c.message)
    ok &= check("  event calibrated มี stance_ratio ≈ 0.85", c.stance_ratio is not None and abs(c.stance_ratio - 0.85) < 0.02, c.stance_ratio)
    for half, label, word in ((0.28, "1.4", "กว้างเกิน"), (0.08, "0.4", "ชิดเกิน")):
        res, msgs, c = run_cal([wide_raw(i / 30, half) for i in range(30 * 30)])       # 30 วินาที
        stance_msgs = [m for m in msgs[sc.CALIB_MIN_FRAMES:] if "สะโพก" in m]
        ok &= check(f"Calibrate: ratio {label} คงที่ 30 วิ → ไม่ผ่านเลย ({word}) และข้อความเรื่องระยะเท้าอยู่ตลอด (ไม่ถูกทับ)",
                    res is None and len(stance_msgs) == len(msgs[sc.CALIB_MIN_FRAMES:]) and len(stance_msgs) > 800, (res, len(stance_msgs), len(msgs)))
    # เห็นตัว 0.5 วิ → หาย 6 วิ → กลับมาท่ากว้าง 1.4: ต้องไม่ผ่าน + ขึ้นข้อความระยะเท้า
    fr = [wide_raw(i / 30, 0.17) for i in range(15)] + [None] * 180 + [wide_raw(6.5 + i / 30, 0.28) for i in range(120)]
    res, msgs, c = run_cal(fr)
    ok &= check("Calibrate: เห็นตัว 0.5 วิ→หาย 6 วิ→กลับมากว้าง 1.4 → ไม่ผ่าน และขึ้นข้อความระยะเท้า", res is None and "สะโพก" in c.message, c.message)
    # เท้ามองไม่เห็น 7 วิในท่ากว้าง → ไม่ผ่าน
    def nofeet(r):
        r.vis[[sc.L_HEEL, sc.R_HEEL, sc.L_TOE, sc.R_TOE]] = 0.1
        return r
    res, msgs, c = run_cal([nofeet(wide_raw(i / 30, 0.28)) for i in range(30 * 9)])
    ok &= check("Calibrate: เท้าไม่เห็น 9 วิ ในท่ากว้าง 1.4 → ไม่ผ่านเพราะระยะเท้า", res is None and "สะโพก" in c.message, c.message)
    # ยืนกว้างแล้วแก้เป็น 0.9 → ผ่านได้ และ baseline ใช้ท่าที่แก้แล้ว (ตัวอย่างทั้งหมดใน baseline มาจากช่วงท่าที่แก้แล้ว)
    fr = [wide_raw(i / 30, 0.28) for i in range(60)] + [wide_raw((60 + i) / 30, 0.18) for i in range(90)]
    res, msgs, c = run_cal(fr)
    ok &= check("Calibrate: ยืนกว้างแล้วแก้เป็น ratio 0.9 → ผ่าน และ stance_ratio ที่รายงาน ≈ 0.9 (ไม่ปนท่ากว้าง)",
                res is not None and abs(c.stance_ratio - 0.9) < 0.03, (c.stance_ratio, c.message))
    ratios_in_base = [float(np.linalg.norm(s.W[sc.L_ANK] - s.W[sc.R_ANK]) / np.linalg.norm(s.W[sc.L_SH] - s.W[sc.R_SH])) for s in c.samples]
    ok &= check("  ตัวอย่างที่ใช้ทำ baseline ทุกเฟรมเป็นท่าที่แก้แล้ว (<1.25)", bool(ratios_in_base) and max(ratios_in_base) < 1.25, max(ratios_in_base))
    # สไปก์ข้างเดียว (ข้อเท้าข้างเดียวพุ่ง): ด่านระยะเท้าใช้มัธยฐานจึงไม่บล็อก แต่ด่านความนิ่ง (ข้อเท้าขยับ >3 ซม.) ยังทำงานตามออกแบบเดิม
    def one_side_spike(i):
        r = standing_raw(i / 30)
        if i % 10 == 5:
            r.W[sc.L_ANK][0] += 0.25
        return r
    res, msgs, c = run_cal([one_side_spike(i) for i in range(30 * 4)])
    ok &= check("Calibrate: สไปก์ข้อเท้าข้างเดียวทุก 10 เฟรม (4 วิ) → ไม่ผ่าน เพราะด่านความนิ่ง (ไม่ใช่ด่านระยะเท้า)",
                res is None and "สะโพก" not in c.message, c.message)
    res, msgs, c = run_cal([one_side_spike(i) if i == 5 else standing_raw(i / 30) for i in range(90)])
    ok &= check("Calibrate: สไปก์ข้างเดียวเฟรมเดียว → ผ่านเมื่อเฟรมนั้นออกจากหน้าต่าง", res is not None, c.message)

    # set_rotate ตอน PAUSED: ห้ามออกจากพัก, resume แล้วต้อง Calibrate ใหม่
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp, ("--external-menu",))
        app.state, app.base = "PAUSED", object()
        app.command("set_rotate", 2.0, {"deg": 90})
        ok &= check("set_rotate ตอน PAUSED: ยัง PAUSED, base ถูกล้าง", app.state == "PAUSED" and app.base is None and app.rotate == 90, app.state)
        app.command("resume", 3.0)
        ok &= check("resume หลังหมุนตอนพัก → PREP (Calibrate ใหม่) ไม่ใช่ PLAY", app.state == "PREP", app.state)
        app.state = "PAUSED"
        app.command("resume", 4.0)
        ok &= check("พักครั้งถัดไปไม่ติดธง → resume เข้า PLAY", app.state == "PLAY", app.state)

    # คำเตือน external-menu + state เริ่มต้น
    for argv, n_warn in (([], 2), (["--no-turns", "--start-now"], 0), (["--no-turns", "--cmd-port", "5999"], 0), (["--start-now"], 1)):
        a = sd.build_parser().parse_args(["--external-menu", *argv])
        buf, old = io.StringIO(), sys.stderr
        sys.stderr = buf
        try:
            w = sd.warn_external_menu(a)
        finally:
            sys.stderr = old
        ok &= check(f"warn_external_menu {argv} → {n_warn} คำเตือน (stderr)", len(w) == n_warn and buf.getvalue().count("คำเตือน") == n_warn, w)

    # captions_path ใน index.json มาจากผลจริงของ recorder
    with tempfile.TemporaryDirectory() as tmp:
        app = make_app(tmp)
        app._write_index(1, str(Path(tmp) / "rep001.mp4"), 2.0, [], str(Path(tmp) / "rep001.captions.json"), False)
        app._write_index(2, str(Path(tmp) / "rep002.mp4"), 2.0, [], None, True)
        idx = json.loads((Path(tmp) / "index.json").read_text(encoding="utf-8"))
        ok &= check("index.json มี captions_path/text_burned_in (null เมื่อเขียน captions ไม่ได้)",
                    idx[0]["captions_path"].endswith("rep001.captions.json") and idx[0]["text_burned_in"] is False
                    and idx[1]["captions_path"] is None and idx[1]["text_burned_in"] is True, idx)

    # 24) รอบ 6: ด่านเข่า/นิ่งนับเวลาใหม่หลังติดด่านระยะเท้า; pause ตอน PREP/CALIBRATE; dropped_frames None
    def bent(r, knee_drop=0.0):
        """ย่อเข่าเล็กน้อย: ลดมุมเข่าลงเหลือ ~113° โดยขยับข้อเท้าเข้าด้านหน้า (ทำให้ต้นขา-หน้าแข้งงอ)"""
        for k, a in ((sc.L_KNEE, sc.L_ANK), (sc.R_KNEE, sc.R_ANK)):
            r.W[k][2] -= 0.28
        return r
    ang = sc._knee_angle(bent(standing_raw(0)).W, sc.L_HIP, sc.L_KNEE, sc.L_ANK)
    ok &= check("(ตัวช่วยเทสต์) เข่างอ ~113° จริง", 110 < ang < 128, ang)
    fr = [wide_raw(i / 30, 0.28) for i in range(30 * 11)] + [bent(wide_raw((330 + i) / 30, 0.18)) for i in range(30 * 6)]
    res, msgs, c = run_cal(fr)
    ok &= check("กว้าง 11 วิ → แก้ ratio แต่เข่างอ ~113° → ไม่ผ่าน (ด่านเข่านับเวลาใหม่ ไม่หมดเวลาไปก่อน)", res is None, c.message)
    base_bent = [bent(wide_raw(i / 30, 0.18)) for i in range(30 * 6)]
    res, msgs, c = run_cal(base_bent)
    ok &= check("ไม่ติดด่านระยะเท้า: เข่างอ 6 วิ ยังไม่ผ่าน (ด่านเข่าเดิม)", res is None, c.message)
    res, msgs, c = run_cal(base_bent + [bent(wide_raw((180 + i) / 30, 0.18)) for i in range(30 * 6)])
    ok &= check("ไม่ติดด่านระยะเท้า: เข่างอเกิน 10 วิ ด่านเข่าเลิกเองตามเดิม (ผ่าน)", res is not None, c.message)

    def sway(i, amp):
        r = wide_raw(i / 30, 0.18)
        r.W[sc.L_ANK][0] += amp if (i // 3) % 2 else -amp                   # ข้อเท้าซ้ายส่าย
        return r
    fr = [wide_raw(i / 30, 0.28) for i in range(30 * 15)] + [sway(450 + i, 0.035) for i in range(30 * 4)]
    res, msgs, c = run_cal([wide_raw(i / 30, 0.28) for i in range(30 * 15)] + [sway(450 + i, 0.035) for i in range(30 * 4)])
    ok &= check("กว้าง 15 วิ → แก้ ratio แต่ข้อเท้าซ้ายส่าย ±3.5 ซม. (ข้อเท้าขยับ 7 ซม. จุดกึ่งกลางสองข้อเท้าขยับ ~3.5 ซม. เกินเกณฑ์นิ่ง 3 ซม.) → ไม่ผ่านด่านนิ่ง (ผ่อนนับจากหลังติดด่านระยะเท้า)", res is None, c.message)
    res, msgs, c = run_cal([sway(i, 0.035) for i in range(30 * 12)])
    ok &= check("ไม่ติดด่านระยะเท้า: ข้อเท้าซ้ายส่าย ±3.5 ซม. (กึ่งกลางขยับ ~3.5 ซม.) รอเกิน 10 วิ ผ่านด้วยการผ่อนความนิ่งเดิม", res is not None, c.message)

    with tempfile.TemporaryDirectory() as tmp:
        for st0 in ("PREP", "CALIBRATE"):
            app = make_app(tmp, ("--external-menu",))
            app.state, app.base = st0, None
            app.command("pause", 2.0)
            ok &= check(f"pause ตอน {st0} → PAUSED", app.state == "PAUSED", app.state)
            app.command("resume", 3.0)
            ok &= check(f"resume หลังพักตอน {st0} → PREP (ไม่เข้า PLAY ทั้งที่ไม่มี baseline)", app.state == "PREP", app.state)
            app.state = st0
            app.control = _FakeControl(ptr_off, "pause")
            app.step(np.zeros((480, 640, 3), np.uint8), None, 5.0, 5.0)
            ok &= check(f"ท่ามือ pause ใน external-menu ตอน {st0} ยังถูกเพิกเฉยเหมือนเดิม", app.state == st0, app.state)
        app = make_app(tmp)
        app.state = "PAUSED"
        app.need_recalib = True
        app.control = _FakeControl(ptr_off, "start")
        app.step(np.zeros((480, 640, 3), np.uint8), None, 6.0, 6.0)
        ok &= check("ท่ามือ start ตอน PAUSED (ธง need_recalib) → PREP", app.state == "PREP", app.state)

        class _NoCounterSource:
            fps, is_live = 30.0, False
            def read(self): return "end", None, 0.0, 0.0
            def close(self): pass
        app = sd.main(["--headless", "--quiet", "--no-clips", "--clips-dir", tmp], source=_NoCounterSource())
        summ = [e for e in app.out.log if e["type"] == "summary"][0]
        ok &= check("summary.dropped_frames เป็น None เมื่อแหล่งภาพไม่มีตัวนับ", "dropped_frames" in summ and summ["dropped_frames"] is None, summ)

    # 25) รอบ 7-9: ด่านระยะเท้าแบบมัธยฐาน (ไม่มี hysteresis), บล็อกสั้นไม่รีเซ็ตนาฬิกา, ตัวอย่างท่ากว้างไม่ปน baseline
    def noisy_stance(mean, seed, sway=0.0075, T=15, sig=0.1):
        rng = np.random.default_rng(seed)
        c = sc.Calibrator("oblique")
        for i in range(T * 30):
            r = standing_raw(i / 30)
            h = max(0.2, mean + rng.normal(0, sig)) * 0.4 / 2
            r.W[sc.L_ANK][0], r.W[sc.R_ANK][0] = h + rng.normal(0, sway), -h
            if c.add(r) is not None:
                return i / 30, c
        return None, c
    for sway in (0.0075, 0.015):
        times = [noisy_stance(1.225, sd_, sway)[0] for sd_ in range(8)]
        ok &= check(f"ratio จริง 1.225 + noise σ0.1 + ข้อเท้าแกว่ง σ{sway * 100:.2f} ซม. (8 seed) → ผ่านภายใน 15 วิ ทุก seed",
                    all(t_ is not None for t_ in times), times)
    # ratio สลับ 1.2/1.3 ทุก 3 วิ (เริ่มที่ 1.3): บล็อกช่วง 1.3 แล้วผ่านเมื่อมัธยฐานกลับต่ำกว่า 1.25 (ไม่มี hysteresis) → ผ่านภายใน ~8 วิ และ baseline ไม่ใช่ท่ากว้าง
    c = sc.Calibrator("oblique")
    rng = np.random.default_rng(0)
    done = None
    for i in range(30 * 30):
        r = standing_raw(i / 30)
        h = ((1.2 if (i // 90) % 2 else 1.3) + rng.normal(0, 0.03)) * 0.4 / 2
        r.W[sc.L_ANK][0], r.W[sc.R_ANK][0] = h, -h
        if c.add(r) is not None:
            done = i / 30
            break
    ok &= check("ratio สลับ 1.3/1.2 ทุก 3 วิ → ผ่านภายใน 8 วิ และ stance_ratio ที่รายงาน ≤1.25",
                done is not None and done <= 8 and c.stance_ratio <= 1.25, (done, c.stance_ratio))
    # รอบ 8-9: baseline ต้องไม่ปนเฟรมท่ากว้าง
    # ช่วงก่อนกางต้อง "ไม่นิ่ง" (ข้อเท้าแกว่งแกน z ±5 ซม. 3 วิ) เพื่อให้ Calibrate ยังไม่จบก่อนท่ากว้างมา;
    # ไม่งั้นเทสต์ผ่านเพราะ Calibrate จบที่เฟรม 20 ก่อนกาง (ไม่ได้ตรวจอะไร)
    def knee_ratio_of(frames):
        res, _, c = run_cal(frames)
        return res, c
    def wide_cases(fps, burst_n, half_wide):
        """ไม่นิ่ง 3 วิ (ratio 0.9) → กาง burst_n เฟรม → ยืนนิ่ง 0.9 อีก 5 วิ; คืนลิสต์เฟรม"""
        fr, k = [], 0
        for i in range(int(3 * fps)):
            r = wide_raw(k / fps, 0.18)
            dz = 0.05 if (i // max(1, fps // 10)) % 2 else -0.05
            r.W[sc.L_ANK][2] += dz
            r.W[sc.R_ANK][2] += dz
            fr.append(r); k += 1
        for i in range(burst_n):
            fr.append(wide_raw(k / fps, half_wide)); k += 1
        for i in range(int(5 * fps)):
            fr.append(wide_raw(k / fps, 0.18)); k += 1
        return fr
    def n_wide_in(c):
        return sum(float(np.linalg.norm(x.W[sc.L_ANK] - x.W[sc.R_ANK]) / np.linalg.norm(x.W[sc.L_SH] - x.W[sc.R_SH])) > 1.0 for x in c.samples)
    clean, c_clean = knee_ratio_of([wide_raw(i / 30, 0.18) for i in range(90)])
    k_clean = c_clean.baseline.feat["knee_ratio"]
    ok &= check("(ตัวช่วยเทสต์) ช่วงก่อนกางที่ไม่นิ่ง 3 วิ ทำให้ Calibrate ยังไม่จบก่อนท่ากว้าง",
                run_cal(wide_cases(30, 0, 0.28)[:90])[0] is None)
    for fps, secs, half, label in ((30, 0.3, 0.28, "1.4"), (30, 0.6, 0.28, "1.4"), (30, 2.0, 0.28, "1.4"),
                                   (30, 0.3, 0.32, "1.6"), (30, 0.6, 0.32, "1.6"), (30, 2.0, 0.32, "1.6"),
                                   (30, 0.1, 0.32, "1.6"), (30, 0.2, 0.32, "1.6"), (10, 0.3, 0.32, "1.6"), (10, 0.5, 0.32, "1.6")):
        res, c = knee_ratio_of(wide_cases(fps, max(1, int(round(secs * fps))), half))
        k = c.baseline.feat["knee_ratio"] if res is not None else None
        ok &= check(f"ไม่นิ่ง 3 วิ → กาง {label} {secs} วิ @{fps}fps → ยืน 0.9: ไม่มีเฟรมกว้าง (ratio>1.0) ใน samples ของ baseline",
                    res is not None and n_wide_in(c) == 0, (res is not None, n_wide_in(c)))
        ok &= check(f"  knee_ratio ฐาน ≈ {k_clean:.3f} (ค่าเผื่อ ≤0.02) และ stance_ratio ≈ 0.9",
                    res is not None and abs(k - k_clean) <= 0.02 and abs(c.stance_ratio - 0.9) < 0.03, (k, k_clean, c.stance_ratio))
    # (ข) กว้าง 0.5 วิ → แก้เท้า แต่เข่างอ ~113° → ต้องไม่ผ่านก่อน ~10 วิ
    fr = [wide_raw(i / 30, 0.28) for i in range(15)] + [bent(wide_raw((15 + i) / 30, 0.18)) for i in range(30 * 9)]
    res, c = knee_ratio_of(fr)
    ok &= check("กว้าง 0.5 วิ → แก้เท้าแต่เข่างอ ~113° → ไม่ผ่านใน 9 วิ (ด่านเข่ายังไม่หมดเวลา)", res is None, c.message)
    # นาฬิกา: บล็อกสั้นไม่รีเซ็ต _unblk, บล็อกยาวรีเซ็ต (ช่วงก่อนบล็อกไม่นิ่ง → Calibrate ยังไม่จบ จึงเป็นเทสต์ของ Calibrator ที่ยังทำงานอยู่)
    def unsteady_then(fps, blocked_n, half=0.28):
        c = sc.Calibrator("oblique")
        k = 0
        for i in range(int(3 * fps)):
            r = wide_raw(k / fps, 0.18)
            dz = 0.05 if (i // max(1, fps // 10)) % 2 else -0.05
            r.W[sc.L_ANK][2] += dz; r.W[sc.R_ANK][2] += dz
            assert c.add(r) is None
            k += 1
        t_before = c._unblk
        for i in range(blocked_n):
            c.add(wide_raw(k / fps, half)); k += 1
        return c, t_before
    c, t_before = unsteady_then(30, 9)                      # กว้าง 0.3 วิ
    ok &= check("บล็อกสั้น (0.3 วิ): ล้างตัวอย่าง แต่ _unblk ไม่ถูกรีเซ็ต", len(c.samples) == 0 and c._unblk >= t_before - 0.01 and c._unblk > 1.0, (len(c.samples), c._unblk, t_before))
    c, _ = unsteady_then(30, 90)                            # กว้าง 3 วิ
    ok &= check("บล็อกต่อเนื่องเกิน 1 วิ (และ ≥15 เฟรมบล็อก): _unblk ถูกรีเซ็ตเป็น 0 และล้างตัวอย่าง", c._unblk == 0.0 and len(c.samples) == 0, (c._unblk, len(c.samples)))
    c, _ = unsteady_then(10, 14)                            # @10fps 1.4 วิ แต่บล็อกจริงแค่ ~7 เฟรมหลังมัธยฐานข้าม (ยัง < 15 เฟรม)
    ok &= check("@10fps บล็อกเกิน 1 วิ แต่ยังไม่ถึง CALIB_STANCE_WIN เฟรมบล็อก: ไม่รีเซ็ต _unblk", c._unblk > 1.0, c._unblk)
    c, _ = unsteady_then(10, 40)                            # @10fps 4 วิ = 40 เฟรม
    ok &= check("@10fps บล็อกยาว (≥15 เฟรมและ ≥1 วิ): รีเซ็ต _unblk", c._unblk == 0.0, c._unblk)
    # (ค) ratio 1.225 + noise σ0.1 + ข้อเท้าแกว่งสองข้าง 3 แกน σ1.5 ซม. 40 seed × (30/15/10 fps) → ผ่านทุก seed ภายใน 25 วิ
    # (วัดรอบ 9: ช้าสุด 20.6 วิ@30fps, 23.8@15fps, 18.9@10fps; ก่อนแก้ @10fps ช้าสุด 30.7 วิ เพราะนาฬิกาถูกรีเซ็ตด้วยบล็อกสั้นๆ ตามเวลา)
    def noisy3(seed, fps, T=40):
        rng = np.random.default_rng(seed)
        c = sc.Calibrator("oblique")
        for i in range(int(T * fps)):
            r = standing_raw(i / fps)
            h = max(0.2, 1.225 + rng.normal(0, 0.1)) * 0.4 / 2
            r.W[sc.L_ANK][0], r.W[sc.R_ANK][0] = h, -h
            for a_ in (sc.L_ANK, sc.R_ANK):
                r.W[a_] += rng.normal(0, 0.015, 3)
            if c.add(r) is not None:
                return i / fps
        return None
    for fps_ in (30, 15, 10):
        times = [noisy3(sd_, fps_) for sd_ in range(40)]
        ok &= check(f"ratio จริง 1.225 + noise σ0.1 + ข้อเท้าแกว่งสองข้าง 3 แกน σ1.5 ซม. (40 seed @{fps_}fps) → ผ่านทุก seed ภายใน 25 วิ (ช้าสุด {max([t_ for t_ in times if t_ is not None] or [0]):.1f})",
                    all(t_ is not None and t_ <= 25 for t_ in times), times)
    # ratio 1.4 คงที่ 120 วิ → ไม่ผ่านตลอด (ไม่มีทางออกตามเวลา)
    res, msgs, c = run_cal([wide_raw(i / 30, 0.28) for i in range(120 * 30)])
    ok &= check("ratio 1.4 คงที่ 120 วิ → ไม่ผ่านตลอด", res is None, c.message)
    for fps_ in (15, 10):
        res, msgs, c = run_cal([wide_raw(i / fps_, 0.28) for i in range(120 * fps_)])
        ok &= check(f"ratio 1.4 คงที่ 120 วิ @{fps_}fps → ไม่ผ่านตลอด", res is None, c.message)
    for fps_ in (15, 10):
        res, msgs, c = run_cal([wide_raw(i / fps_, 0.28) for i in range(fps_ // 2)] + [bent(wide_raw((fps_ // 2 + i) / fps_, 0.18)) for i in range(fps_ * 9)])
        ok &= check(f"กว้าง 0.5 วิ → แก้เท้าแต่เข่างอ ~113° @{fps_}fps → ไม่ผ่านใน 9 วิ", res is None, c.message)
    # รอบ 10: fps ต่ำ (หน้าต่างตัวอย่างต้องรองรับ CALIB_MIN_FRAMES เฟรม)
    for fps_ in (4, 5, 6, 7):
        res, msgs, c = run_cal([wide_raw(i / fps_, 0.18) for i in range(int(8 * fps_))])
        t_ok = c.samples[-1].t if res is not None else None
        ok &= check(f"ยืนนิ่ง ratio 0.9 @{fps_}fps → ผ่าน Calibrate ภายใน 6 วิ", res is not None and t_ok <= 6.0, (t_ok, c.message))
    res, msgs, c = run_cal([wide_raw(i / 5, 0.28) for i in range(5 * 60)])
    ok &= check("ratio 1.4 คงที่ @5fps 60 วิ → ไม่ผ่าน", res is None, c.message)
    for fps_ in (5, 7):
        n_w = sc.CALIB_STANCE_WIN + 5                        # เฟรมกว้าง 20 เฟรม (≥ CALIB_STANCE_WIN) ให้ด่านระยะเท้าบล็อกจริง
        res, msgs, c = run_cal([wide_raw(i / fps_, 0.28) for i in range(n_w)] + [bent(wide_raw((n_w + i) / fps_, 0.18)) for i in range(fps_ * 9)])
        ok &= check(f"กว้างแล้วเข่างอ ~113° @{fps_}fps: เคยมีข้อความระยะเท้าก่อนเข่างอ และไม่ผ่านก่อนด่านเข่าหมดเวลา (9 วิ)",
                    res is None and any("สะโพก" in m for m in msgs[:n_w]), c.message)
    res, c = knee_ratio_of(wide_cases(5, 2, 0.32))
    ok &= check("ไม่นิ่ง 3 วิ → กาง 1.6 นาน 2 เฟรม @5fps → ยืน 0.9: ผ่าน และไม่มีเฟรมกว้างใน baseline (ตัวกรอง/ล้างตัวอย่างใช้ได้ที่ fps ต่ำ)",
                res is not None and n_wide_in(c) == 0 and abs(c.baseline.feat["knee_ratio"] - k_clean) <= 0.02, (res is not None, n_wide_in(c) if res is not None else None))
    for fps_ in (3, 3.5):
        res, msgs, c = run_cal([wide_raw(i / fps_, 0.18) for i in range(int(20 * fps_))])
        ok &= check(f"กล้อง {fps_} fps (<4) → ไม่ผ่าน และข้อความบอกว่ากล้องช้าเกินไป (ไม่ค้าง 'นิ่งไว้...')", res is None and "กล้องช้าเกินไป" in c.message, c.message)
    # 2 และ 3.7 fps ก็ไม่ผ่านพร้อมข้อความ; progress ต้องเป็น 0 ตอนกล้องช้า (UI ไม่ขึ้น 100% ทั้งที่ไม่ผ่าน)
    for fps_ in (2, 3.7):
        res, msgs, c = run_cal([wide_raw(i / fps_, 0.18) for i in range(int(25 * fps_))])
        ok &= check(f"กล้อง {fps_} fps (<~3.8) → ไม่ผ่าน, ข้อความกล้องช้า, progress = 0", res is None and "กล้องช้าเกินไป" in c.message and c.progress == 0.0, (c.message, c.progress))
    # progress ที่ fps ปกติ ไม่ถอย (ยืนนิ่ง) และขึ้นถึงเกือบ 1 ก่อนผ่าน
    for fps_ in (30, 10, 5):
        c, pr = sc.Calibrator("oblique"), []
        for i in range(int(3 * fps_)):
            r_ = c.add(wide_raw(i / fps_, 0.18))
            pr.append(c.progress)
            if r_ is not None:
                break
        ok &= check(f"progress @{fps_}fps ยืนนิ่ง: ไม่ลดลงระหว่างทาง", all(b_ >= a_ - 1e-9 for a_, b_ in zip(pr, pr[1:])), pr)
    # timestamp jitter ±20% @4fps (seed คงที่ 0-9): ยืนนิ่ง 0.9 ผ่านทุก seed ข้อความกล้องช้าวูบได้ช่วงเริ่ม (ไม่เกิน 15% ของเฟรม); ตอน 'ไม่นิ่ง' 40 วิ (ไม่ผ่าน) ขึ้นไม่เกิน 10% ของเฟรม (วัดได้ ~6%)
    # เกณฑ์ที่ยอมรับ: มัธยฐาน dt ของเฟรมล่าสุด 40 ค่า เทียบ 1/3.8 = 0.263 วิ (4 fps ปกติ = 0.25 ± jitter)
    tot_slow = tot_n_cal = 0
    for seed_ in range(10):
        rng = np.random.default_rng(seed_)
        c, t_, done = sc.Calibrator("oblique"), 0.0, None
        for i in range(40):
            t_ += 0.25 * (1 + rng.uniform(-0.2, 0.2))
            if c.add(wide_raw(t_, 0.18)) is not None:
                done = t_
                break
            tot_slow += "กล้องช้า" in c.message
            tot_n_cal += 1
        ok &= check(f"jitter ±20% @4fps (seed {seed_}) ยืนนิ่ง → ผ่านภายใน 6 วิ", done is not None and done <= 6.0, done)
    # ช่วงเริ่มต้นมี dt แค่ 6-7 ค่า มัธยฐานยังแกว่ง จึงอาจขึ้นข้อความวูบเดียวได้ (ไม่กระทบการผ่าน) → ยอมรับไม่เกิน 15% ของเฟรมช่วงยืนนิ่ง
    ok &= check("jitter ±20% @4fps ตอนยืนนิ่ง (10 seed): ข้อความกล้องช้าขึ้นไม่เกิน 15% ของเฟรม", tot_slow <= 0.15 * tot_n_cal, (tot_slow, tot_n_cal))
    slow_n = n_ = 0
    for seed_ in range(10):
        rng = np.random.default_rng(seed_)
        c, t_ = sc.Calibrator("oblique"), 0.0
        for i in range(160):                                  # ~40 วิ ข้อเท้าแกว่งแกน z ไม่ให้จบ
            t_ += 0.25 * (1 + rng.uniform(-0.2, 0.2))
            r_ = wide_raw(t_, 0.18)
            dz = 0.05 if i % 2 else -0.05
            r_.W[sc.L_ANK][2] += dz; r_.W[sc.R_ANK][2] += dz
            c.add(r_)
            n_ += 1; slow_n += "กล้องช้า" in c.message
    ok &= check("jitter ±20% @4fps ตอนไม่จบ 40 วิ: ข้อความกล้องช้าไม่เกิน 10% ของเฟรม (วัดได้ ~6%)", slow_n <= 0.10 * n_, (slow_n, n_))
    # รอบ 12/14 (ข): ถดถอยบั๊กรอบ 10 (วางก่อนเทสต์ _dts รอบ 14 เพื่อไม่ให้ AttributeError บังเมื่อรันกับโค้ดเก่า) (ข้อความกล้องช้าขึ้นผิดที่ 4-5 fps เพราะประมาณ fps จาก samples ที่ตัวกรองเฟรมกว้างลบเฟรมกลาง)
    for fps_ in (4, 5):
        bad_n = tot_n = 0
        n_seed = 40 if fps_ == 4 else 100
        for seed_ in range(n_seed):
            rng = np.random.default_rng(seed_)
            c = sc.Calibrator("oblique")
            for i in range(int(40 * fps_)):
                r_ = standing_raw(i / fps_)
                h_ = max(0.2, 1.225 + rng.normal(0, 0.1)) * 0.4 / 2
                r_.W[sc.L_ANK][0], r_.W[sc.R_ANK][0] = h_, -h_
                for a_ in (sc.L_ANK, sc.R_ANK):
                    r_.W[a_] += rng.normal(0, 0.015, 3)
                done_ = c.add(r_) is not None
                tot_n += 1
                bad_n += "กล้องช้า" in c.message
                if done_:
                    break
        # เกณฑ์: @4fps ≤1% ของเฟรม (โค้ดรอบ 10 ได้ 7.3%); @5fps ต้อง 0 เฟรม (โค้ดรอบ 10 ได้ ~0.2% ซึ่ง ≤1% จะจับไม่ได้)
        lim_ = 0.01 * tot_n if fps_ == 4 else 0
        ok &= check(f"ratio 1.225 + noise σ0.1 + ข้อเท้าแกว่ง σ1.5 ซม. @{fps_}fps ({n_seed} seed): ข้อความกล้องช้า {'≤1% ของเฟรม' if fps_ == 4 else '0 เฟรม'} (วัดได้ {bad_n}/{tot_n})", bad_n <= lim_, (bad_n, tot_n))
    # รอบ 12 (ก): _dts ต้องถูกล้างเมื่อตัวหาย (None) / ช่องว่าง > MAX_GAP_S / reset()
    def slow_cal():
        c_ = sc.Calibrator("oblique")
        for i in range(10):                                   # 3 fps ~10 เฟรม → มี dt ช้าสะสม
            c_.add(wide_raw(i / 3, 0.18))
        return c_
    def dts_of(c_):
        return getattr(c_, "_dts", None)                  # โค้ดเก่าไม่มี _dts → None (ล้มเป็น FAIL ไม่ใช่ AttributeError)
    c = slow_cal()
    ok &= check("(ตัวช่วย) กล้อง 3 fps 10 เฟรม มี _dts สะสม", dts_of(c) is not None and len(dts_of(c)) >= 6, dts_of(c))
    c.add(None)
    ok &= check("ล้าง _dts เมื่อตัวหาย (add(None))", dts_of(c) == [], dts_of(c))
    c = slow_cal()
    c.add(wide_raw(10 / 3 + sc.MAX_GAP_S + 1.0, 0.18))       # ช่องว่างเกิน MAX_GAP_S
    ok &= check("ล้าง _dts เมื่อมีช่องว่าง > MAX_GAP_S (และ dt ของช่องว่างไม่ถูกนับ)", dts_of(c) == [], dts_of(c))
    c = slow_cal()
    c.reset()
    ok &= check("ล้าง _dts และ _slow เมื่อ reset()", dts_of(c) == [] and getattr(c, "_slow", None) is False, (dts_of(c), getattr(c, "_slow", None)))
    # ข้อความไม่กะพริบ: ratio แกว่งรอบเกณฑ์ → ข้อความระยะเท้าคงอย่างน้อย CALIB_STANCE_MSG_HOLD_S หลังบล็อกครั้งล่าสุด
    c = sc.Calibrator("oblique")
    rng = np.random.default_rng(3)
    flips, prev = 0, None
    for i in range(30 * 20):
        r = standing_raw(i / 30)
        h = max(0.2, 1.25 + rng.normal(0, 0.05)) * 0.4 / 2
        r.W[sc.L_ANK][0], r.W[sc.R_ANK][0] = h, -h
        c.add(r)
        cur = "สะโพก" in c.message
        flips += prev is not None and cur != prev
        prev = cur
    ok &= check("ratio แกว่งรอบ 1.25: ข้อความระยะเท้าไม่สลับถี่ (เปลี่ยนไม่เกิน 1 ครั้งต่อ ~1 วิ โดยเฉลี่ย)", flips <= 20, flips)

    # 23) tutorial scored สะท้อน PENALIZED_IDS
    got = [s_["scored"] for s_ in sc.tutorial_steps()]
    ok &= check("scored ทั้ง 11 ขั้น = [False]*4 + [True]*7 (PENALIZED_IDS=(5,9,11))", got == [False] * 4 + [True] * 7, got)
    old_pen = sc.PENALIZED_IDS
    sc.PENALIZED_IDS = None
    try:
        got = [s_["scored"] for s_ in sc.tutorial_steps()]
        ok &= check("PENALIZED_IDS=None: scored false เฉพาะขั้น 2", [n + 1 for n, v in enumerate(got) if not v] == [2], got)
    finally:
        sc.PENALIZED_IDS = old_pen
    ok &= check("ขั้นที่ scored=false ไม่มีข้อที่นับโทษ (ไม่มีทาง failed)",
                all(not (set(st["check_ids"]) & set(sc.PENALIZED_IDS)) for st in sc.tutorial_steps() if not st["scored"]))

    print("\nผลรวม:", "ผ่านทั้งหมด" if ok else "มีข้อไม่ผ่าน")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
