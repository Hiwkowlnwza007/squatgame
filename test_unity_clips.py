"""test_unity_clips.py — ชุดทดสอบที่ 8: คลิปรีเพลย์ทั้งรอบ / ปิดโปรแกรมระหว่างสร้างคลิป / clip_ready / timing.jsonl / unmeasured_penalized_ids
รัน: .\\.venv\\Scripts\\python.exe test_unity_clips.py   (ใช้โฟลเดอร์ชั่วคราวเสมอ ไม่แตะ clips\\ ของผู้ใช้)
ส่วนที่ใช้คลิป try_clip\\ จะ SKIP (บอกชัดๆ) ถ้าไม่มีไฟล์
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
import cv2                       # noqa: E402
import numpy as np               # noqa: E402

HERE_DIR = Path(__file__).resolve().parent
import clip_recorder as cr       # noqa: E402
import squat_criteria as sc      # noqa: E402
import squat_detector as sd_mod   # noqa: E402

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")
ok_all = True


def check(name, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra if not cond else ''}", flush=True)
    return bool(cond)


def mk_ring(seconds, fps=30, size=(480, 640)):
    ring = cr.FrameRing(store_images=True)
    for i in range(int(seconds * fps)):
        ring.add(i / fps, np.full((size[1], size[0], 3), 90, np.uint8), np.full((33, 2), 0.5, np.float32), np.ones(33, np.float32))
    return ring


def wait_idle(rec, limit=120):
    t0 = time.time()
    while rec.pending() and time.time() - t0 < limit:
        time.sleep(0.1)


def ann(cid, s, e, peak=None):
    return {"check_id": cid, "name": "x", "what_wrong": "ผิด", "detail": "", "how_to_fix": "แก้", "start_s": s, "end_s": e,
            "peak_s": peak if peak is not None else (s + e) / 2}


# ---------- A1: คลุมทั้งรอบ ----------
check("RING_SECONDS >= MAX_REP_S + pad (ring ไม่ตัดต้นรอบยาว)", cr.RING_SECONDS >= sc.MAX_REP_S + cr.CLIP_REP_PAD_S + cr.CLIP_TAIL_S,
      f"{cr.RING_SECONDS} vs {sc.MAX_REP_S}")
with tempfile.TemporaryDirectory() as d:
    for dur in (3.5, 6.0, 10.0, 12.0):                     # รอบปกติ ... รอบยาวสุดที่เกณฑ์ยอมรับ (MAX_REP_S)
        ring = mk_ring(2.0 + dur + 0.4)               # เรียก save_async ทันทีหลังจบรอบ (ring ยาวถึงแค่จบรอบ+เล็กน้อย)
        t0, t1 = 2.0, 2.0 + dur
        rec = cr.ClipRecorder(ring, d)
        win = rec.ring.window(*rec.plan_window([ann(9, t0 + dur * 0.4, t0 + dur * 0.6)], (t0, t1)))
        check(f"รอบ {dur:g} วิ: เฟรมแรก <= เริ่มรอบ และเฟรมสุดท้าย >= จบรอบ-1 เฟรม",
              win and win[0][0] <= t0 and win[-1][0] >= t1 - 1 / 30, f"{win[0][0]:.2f}-{win[-1][0]:.2f} vs {t0}-{t1}")
    ring = mk_ring(20)
    rec = cr.ClipRecorder(ring, d)
    # ข้อผิดอยู่นอกขอบรอบนิดหน่อย → ช่วงขยายให้ครอบข้อผิดด้วย
    a0, a1 = rec.plan_window([ann(9, 1.0, 3.0)], (2.0, 6.0))
    check("ช่วงที่ผิดไม่หลุดจากคลิป", a0 <= 1.0 - cr.HILITE_PAD_S + 1e-6 and a1 >= 6.0)

    # ความยาวไฟล์ <= 15 วิ ทั้งรอบ 3.5 / 10 / 12 วิ + ผิดยาว และ duration_s ตรงไฟล์
    for dur, anns in ((3.5, [ann(9, 4.0, 5.0)]), (10.0, [ann(9, 5.0, 8.0), ann(5, 6.0, 7.0)]), (12.0, [ann(9, 3.0, 13.0)])):
        ring = mk_ring(dur + 5)
        rec = cr.ClipRecorder(ring, d)
        got = {}
        path = rec.save_async(int(dur * 10), anns, 30.0, on_done=lambda p, du, g=got: g.update(p=p, du=du), rep_span=(2.0, 2.0 + dur))
        wait_idle(rec)
        v = cv2.VideoCapture(path)
        n, w, h = int(v.get(7)), int(v.get(3)), int(v.get(4))
        v.release()
        cap = json.loads(Path(path).with_suffix(".captions.json").read_text(encoding="utf-8"))
        check(f"รอบ {dur:g} วิ: MP4 {n / 30:.1f} วิ <= {cr.CLIP_MAX_OUT_S:g} และ duration_s ตรงไฟล์",
              0 < n / 30 <= cr.CLIP_MAX_OUT_S + 0.05 and abs(got["du"] - n / 30) < 0.1 and abs(cap["duration_s"] - n / 30) < 0.05,
              f"mp4={n / 30:.2f} on_done={got.get('du')} cap={cap['duration_s']}")
        check(f"รอบ {dur:g} วิ: ขนาดไฟล์ตรง captions และข้อความอยู่ใต้ภาพ (ภาพกล้อง 480x640 + แถบ)",
              (w, h) == (cap["width"], cap["height"]) and cap["image_height"] == 640 and h == 640 + cap["strip_height"] and w == 480)

    # ช่วงปกติเล่นความเร็วจริง ช่วงผิดสโลว์ (รอบสั้นไม่ต้องเร่ง)
    ring = mk_ring(10)
    rec = cr.ClipRecorder(ring, d)
    es = rec.ring.window(*rec.plan_window([ann(9, 4.0, 5.0)], (2.0, 6.0)))
    plan = cr._make_plan([ann(9, 4.0, 5.0)], es[0][0], es[-1][0], 1)
    check("รอบสั้น: นอกช่วงผิดความเร็วจริง (1x) ในช่วงผิดสโลว์ SLOW", plan.normal == 1.0 and plan.slow == cr.SLOW and plan.speed(2.5) == 1.0 and plan.speed(4.5) == cr.SLOW)

    # ไม่ฝังข้อความ → ความสูงไฟล์ = ภาพกล้อง (ไม่มีแถบ)
    ring = mk_ring(8)
    rec = cr.ClipRecorder(ring, d, burn_text=False)
    path = rec.save_async(77, [ann(9, 3.0, 4.0)], 30.0, rep_span=(2.0, 5.0))
    wait_idle(rec)
    v = cv2.VideoCapture(path)
    check("--clip-text none: ไฟล์สูงเท่าภาพกล้องเป๊ะ", int(v.get(4)) == 640 and int(v.get(3)) == 480)
    v.release()

# ---------- A3: ปิดโปรแกรมระหว่างสร้างคลิป ----------
with tempfile.TemporaryDirectory() as d:
    ring = mk_ring(14)
    rec = cr.ClipRecorder(ring, d)
    real_iter = cr.iter_clip_frames

    def slow_iter(*a, **k):                       # ทำให้การสร้างคลิปช้าจนปิดโปรแกรมก่อนเสร็จ
        for f in real_iter(*a, **k):
            time.sleep(0.15)
            yield f
    cr.iter_clip_frames = slow_iter
    done = {}
    try:
        for rid in (1, 2, 3):
            rec.save_async(rid, [ann(9, 5.0, 6.0)], 30.0, on_done=lambda p, du, r=rid: done.setdefault(r, (p, du, time.time())), rep_span=(3.0, 8.0))
        time.sleep(1.0)                           # คลิป 1 กำลังเขียน ffmpeg อยู่
        t0 = time.time()
        res = rec.shutdown(sd_mod.QUIT_WAIT_GAME_S)
        took = time.time() - t0
    finally:
        cr.iter_clip_frames = real_iter
    time.sleep(0.3)
    check(f"ปิดโปรแกรมระหว่างสร้างคลิป: เวลาปิดจริง <= 1.5 วิ (Unity WaitForExit 1.5 วิแล้ว Kill; วัดได้ {took:.2f} วิ)", took <= 1.5, f"{took:.2f}")
    check("QUIT_WAIT_GAME_S + SHUTDOWN_JOIN_S <= 1.2 (เวลาปิดรวมตามออกแบบ)", sd_mod.QUIT_WAIT_GAME_S + cr.SHUTDOWN_JOIN_S <= 1.2 + 1e-9)
    check("shutdown ตั้งธงหยุดก่อน kill (shutting_down + _ACTIVE.stop)", bool(rec.shutting_down) and cr._ACTIVE["stop"])
    t_nf = time.time()
    n_after = cr.write_mp4(os.path.join(d, "after_stop.mp4"), iter([np.zeros((64, 64, 3), np.uint8)] * 50), 30.0, (64, 64))
    check("หลัง shutdown: write_mp4 ไม่เริ่ม ffmpeg ใหม่ (คืน 0 ทันที ไม่มีไฟล์/.part)",
          n_after == 0 and time.time() - t_nf < 0.3 and not os.path.exists(os.path.join(d, "after_stop.mp4"))
          and not os.path.exists(os.path.join(d, "after_stop.mp4.part")))
    cr.ClipRecorder(mk_ring(2), d)                  # recorder ใหม่ล้างธงหยุด
    n_ok = cr.write_mp4(os.path.join(d, "ok_after.mp4"), iter([np.zeros((64, 64, 3), np.uint8)] * 5), 30.0, (64, 64))
    check("recorder ใหม่หลัง shutdown เขียนคลิปได้ปกติ", n_ok == 5 and os.path.exists(os.path.join(d, "ok_after.mp4")))
    check("คลิปที่ค้างทุกอันได้ on_done(None, None) (-> clip_ready failed)",
          set(done) == {1, 2, 3} and all(v[0] is None and v[1] is None for v in done.values()), str(done))
    check("ทุก rep ที่ล้มเหลวมีเหตุผลใน errors", all(rec.errors.get(r) for r in (1, 2, 3)), str(rec.errors))
    check("ไม่มีไฟล์ .part ค้าง และไม่มี mp4 ครึ่งๆ กลางๆ", not list(Path(d).glob("*.part")) and not list(Path(d).glob("rep*.mp4")),
          str(os.listdir(d)))
    check("ไม่มี ffmpeg ค้างอยู่ (_ACTIVE ว่าง)", cr._ACTIVE.get("proc") is None and res["killed"] is True and res["abandoned"] >= 1, str(res))

    # ทางปกติ: คลิปเสร็จทันเวลา → ไม่ฆ่า
    rec2 = cr.ClipRecorder(mk_ring(8), d)
    got = {}
    rec2.save_async(5, [ann(9, 3.0, 4.0)], 30.0, on_done=lambda p, du: got.update(p=p), rep_span=(2.0, 5.0))
    r2 = rec2.shutdown(60.0)
    check("shutdown: คลิปเสร็จทันเวลา → สำเร็จปกติ ไม่ฆ่า", r2["finished"] and not r2["killed"] and got.get("p") and Path(got["p"]).is_file(), str(r2))

# ---------- A6: unmeasured_penalized_ids ----------
res = [{"id": i, "name": "x", "ok": True, "confidence": "high", "issues": [], "span_s": None, "value": 0} for i in range(1, 12)]
res[4]["ok"] = None                                                     # ข้อ 5 วัดไม่ได้
pl = sc.rep_payload(1, sc.Rep(), res)
check("unmeasured_penalized_ids = [5] เมื่อข้อ 5 วัดไม่ได้ (ok/correct ไม่เปลี่ยน)", pl["unmeasured_penalized_ids"] == [5] and pl["correct"] is True and pl["penalty_ids"] == [])
res[4]["ok"] = True
res[5]["ok"] = None                                                     # ข้อ 6 ไม่ใช่ข้อที่นับโทษ
pl = sc.rep_payload(1, sc.Rep(), res)
check("ข้อที่ไม่นับโทษวัดไม่ได้ → ไม่อยู่ใน unmeasured_penalized_ids", pl["unmeasured_penalized_ids"] == [])
res[8]["ok"], res[10]["ok"] = None, None
pl = sc.rep_payload(1, sc.Rep(), res)
check("หลายข้อ: [9, 11]", pl["unmeasured_penalized_ids"] == [9, 11])

# ---------- A1/A3/A4: ซ้อมเส้นทาง Unity จริงกับคลิป (clip_ready schema, timing.jsonl, wait_s, คลุมทั้งรอบ) ----------
if not (Path("try_clip/It-2F.mp4").exists() and Path("try_clip/It-3F.mp4").exists()):
    print("[SKIP] unity_rehearsal: ไม่พบ try_clip/It-2F.mp4 / It-3F.mp4")
else:
    import unity_rehearsal as ur
    import io
    import contextlib
    for sx in (1, 2):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = ur.main(["--no-pose", "--slowx", str(sx), "try_clip/It-2F.mp4", "try_clip/It-3F.mp4", "try_clip/It-2F.mp4"])
        rows, evs, timing = ur.LAST["rows"], ur.LAST["events"], ur.LAST["timing"]
        check(f"rehearsal x{sx}: มีคลิป >= 1 และทุกคลิปผ่านเกณฑ์คลุมทั้งรอบ/ชื่อ/index/ความยาว (exit 0)", code == 0 and len(rows) >= 1, buf.getvalue()[-600:])
        check(f"rehearsal x{sx}: เฟรมแรก <= เริ่มรอบ และท้าย >= จบรอบ-1 เฟรม ทุกรอบที่มีคลิป",
              all(r["covers_start_margin_s"] >= 0 and r["covers_end_margin_s"] >= -1 / 30 - 1e-6 for r in rows))
        ces = [e for e in evs if e["type"] == "clip_ready"]
        schema_ok = all({"rep_id", "status", "path", "error", "duration_s", "wait_s", "pending_clips", "index_ok"} <= set(e) for e in ces)
        check(f"rehearsal x{sx}: clip_ready ครบฟิลด์ (rep_id/status/path/error/duration_s/wait_s)", schema_ok and ces)
        check(f"rehearsal x{sx}: status=ok → path เป็นพาธเต็มที่มีไฟล์จริง, error=None",
              all(Path(e["path"]).is_absolute() and e["error"] is None for e in ces if e["status"] == "ok"))
        check(f"rehearsal x{sx}: timing.jsonl 1 บรรทัดต่อรอบที่มีคลิป และ wait_s ตรงกับ event ±0.01",
              len(timing) == len(ces) and all(abs(t["wait_s"] - e["wait_s"]) < 0.011 for t, e in zip(sorted(timing, key=lambda t: t["rep_id"]), sorted(ces, key=lambda e: e["rep_id"]))))
        check(f"rehearsal x{sx}: wait_s ของผู้ฟัง UDP ตรง wait_s ใน event ±0.2 วิ", all(abs(r["wait_s"] - r["listener_wait_s"]) <= 0.2 for r in rows))
        check(f"rehearsal x{sx}: wait_s <= 20 วิ", all(r["wait_s"] <= 20 for r in rows))
        summ = [e for e in evs if e["type"] == "summary"][0]
        check(f"rehearsal x{sx}: summary มี clip_wait_s p50/max", summ["clip_wait_s"]["n"] == len(rows) and summ["clip_wait_s"]["max"] is not None)
    # คลิปล้มเหลว: schema ของ failed
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = ur.main(["--no-pose", "--fail-rep", "1", "try_clip/It-2F.mp4", "try_clip/It-3F.mp4"])
    fe = [e for e in ur.LAST["events"] if e["type"] == "clip_ready" and e["rep_id"] == 1]
    check("clip_ready failed: path=null, error เป็นข้อความ, status=failed, rep_id ถูก, wait_s มี",
          fe and fe[0]["status"] == "failed" and fe[0]["path"] is None and isinstance(fe[0]["error"], str) and fe[0]["error"] and fe[0]["wait_s"] is not None, str(fe))
    check("clip_ready failed: ลงใน timing.jsonl เป็น status failed", any(t["rep_id"] == 1 and t["status"] == "failed" for t in ur.LAST["timing"]))

# ---------- วัดเวลา quit -> โปรเซสจบ จริง (subprocess: squat_detector.py กับคลิป + --cmd-port + ส่ง quit ทาง UDP ตอนมีคลิปกำลังสร้าง) ----------
import socket
import threading
BAD_CLIP = HERE_DIR / "testclips" / "mendeley" / "subject_001_squat_bad_diagonal.mp4"
if not BAD_CLIP.is_file():
    print("[SKIP] วัดเวลาปิดทั้งโปรเซส: ไม่พบคลิป", BAD_CLIP)
else:
    times = []
    for trial in range(2):
        with tempfile.TemporaryDirectory() as cd_:
            tmp_s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            tmp_s.bind(("127.0.0.1", 0))
            port_ = tmp_s.getsockname()[1]
            tmp_s.close()
            proc = subprocess.Popen([sys.executable, "-u", str(HERE_DIR / "squat_detector.py"), "--source", str(BAD_CLIP), "--headless", "--start-now", "--auto-baseline",
                                     "--no-turns", "--clip-style", "video", "--external-menu", "--clips-dir", cd_, "--cmd-port", str(port_)],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, cwd=str(HERE_DIR))
            seen = {"t": None}

            def reader():
                for raw in proc.stdout:
                    if seen["t"] is None and b'"rep_id"' in raw and b'"annotations": [{' in raw:
                        seen["t"] = time.perf_counter()
                        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        u.sendto(b'{"cmd":"quit"}', ("127.0.0.1", port_))
                        u.close()
            th = threading.Thread(target=reader, daemon=True)
            th.start()
            try:
                proc.wait(timeout=90)
                t_end = time.perf_counter()
            except subprocess.TimeoutExpired:
                proc.kill()
                t_end = None
            th.join(timeout=2)
            if seen["t"] is not None and t_end is not None:
                times.append(t_end - seen["t"])
            leftovers = list(Path(cd_).glob("*.part"))
            check(f"quit ระหว่างสร้างคลิป (รอบ {trial + 1}): ไม่มี .part ค้าง และโปรเซสจบเอง", not leftovers and t_end is not None, str(leftovers))
    print(f"[INFO] เวลา quit -> โปรเซสจบ (แหล่งภาพ=ไฟล์คลิป, ไม่รวมกล้องสด): {', '.join(f'{x:.2f}' for x in times)} วินาที")
    check("วัดเวลาปิดทั้งโปรเซสได้ครบ 2 รอบ และ <= 3 วิ (ค่ามั่นคงพอ; เป้าจริง ~1.5 วิ ดูค่า INFO ด้านบน)", len(times) == 2 and max(times) <= 3.0, str(times))

print("\nผลรวม:", "ผ่านทั้งหมด" if ok_all else "มีข้อไม่ผ่าน")
sys.exit(0 if ok_all else 1)
