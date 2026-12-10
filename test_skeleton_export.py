"""test_skeleton_export.py — ทดสอบเฉพาะส่วนที่เพิ่ม: <คลิป>.skeleton.json (โครงกระดูกเป็นข้อมูล) + --clip-skeleton burn|none
รัน: .\\.venv\\Scripts\\python.exe test_skeleton_export.py   (ใช้โฟลเดอร์ชั่วคราว ไม่แตะ clips\\ ของผู้ใช้)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)
import cv2                       # noqa: E402
import numpy as np               # noqa: E402
import clip_recorder as cr       # noqa: E402
import squat_detector as sd      # noqa: E402

for _s in (sys.stdout, sys.stderr):
    _s.reconfigure(encoding="utf-8", errors="replace")
ok_all = True


def check(name, cond, extra=""):
    global ok_all
    ok_all &= bool(cond)
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra if not cond else ''}", flush=True)


def figure(i):
    """โครงตัวคนสมมติที่เลื่อนตามเฟรม (ให้แยกว่าเฟรมไหนคือเฟรมไหน); เฟรมที่ i%17==5 ไม่เห็นตัว (lm=None)"""
    if i % 17 == 5:
        return None, None
    lm = np.zeros((33, 2), np.float32)
    for k in range(33):
        lm[k] = (0.25 + 0.5 * (k % 11) / 11 + 0.0005 * i, 0.15 + 0.7 * (k // 11) / 3)
    vis = np.full(33, 0.9, np.float32)
    vis[3] = 0.2
    return lm, vis


def mk_ring(seconds, fps=30, size=(480, 640)):
    ring = cr.FrameRing(store_images=True)
    for i in range(int(seconds * fps)):
        lm, vis = figure(i)
        ring.add(i / fps, np.full((size[1], size[0], 3), 90, np.uint8), lm, vis)
    return ring


def wait_idle(rec, limit=120):
    t0 = time.time()
    while rec.pending() and time.time() - t0 < limit:
        time.sleep(0.1)


def ann(cid, s, e):
    return {"check_id": cid, "name": "x", "what_wrong": "ผิด", "detail": "", "how_to_fix": "แก้", "start_s": s, "end_s": e, "peak_s": (s + e) / 2}


def green_px(path, k):
    v = cv2.VideoCapture(path)
    v.set(cv2.CAP_PROP_POS_FRAMES, k)
    ok, f = v.read()
    v.release()
    g = np.array(cr.GREEN, np.int16)
    return int((np.abs(f[:640].astype(np.int16) - g).sum(axis=2) < 60).sum()) if ok else -1


with tempfile.TemporaryDirectory() as d:
    anns = [ann(9, 4.0, 5.0)]
    res = {}
    for burn in (True, False):
        ring = mk_ring(10)
        rec = cr.ClipRecorder(ring, str(Path(d) / ("b" if burn else "n")), burn_skeleton=burn)
        entries_snapshot = rec.ring.window(*rec.plan_window(anns, (2.0, 6.0)))
        path = rec.save_async(1, anns, 30.0, rep_span=(2.0, 6.0))
        wait_idle(rec)
        res[burn] = (rec, path, entries_snapshot)

    rec, path, entries = res[True]
    sk_path = rec.skeletons.get(1)
    check("เขียน .skeleton.json คู่คลิป และ recorder.skeletons มีพาธ", sk_path and Path(sk_path).suffixes[-2:] == [".skeleton", ".json"] and Path(sk_path).exists())
    sk = json.loads(Path(sk_path).read_text(encoding="utf-8"))
    v = cv2.VideoCapture(path)
    nvid = int(v.get(cv2.CAP_PROP_FRAME_COUNT))
    v.release()
    cap = json.loads(Path(path).with_suffix(".captions.json").read_text(encoding="utf-8"))
    check("timeline ยาว = จำนวนเฟรมวิดีโอ = captions.duration_s*fps", len(sk["timeline"]) == nvid and abs(sk["duration_s"] - cap["duration_s"]) < 1e-6,
          f"timeline={len(sk['timeline'])} video={nvid} sk={sk['duration_s']} cap={cap['duration_s']}")
    check("ขนาด/แถบตรง captions", sk["width"] == cap["width"] and sk["image_height"] == cap["image_height"] and sk["strip_height"] == cap["strip_height"])
    nf = len(sk["frames"])
    check("ดัชนีใน timeline อยู่ในช่วง frames และ frames ไม่ซ้ำเยอะเท่าเฟรมวิดีโอ (สโลว์/หยุดภาพชี้เฟรมเดิมซ้ำ)",
          min(sk["timeline"]) == 0 and max(sk["timeline"]) == nf - 1 and nf < len(sk["timeline"]), f"nf={nf} n={len(sk['timeline'])}")
    # เฟรมที่โชว์ตรงกับเฟรมที่คลิปใช้จริง (ใช้ _timeline/_pick_source เดียวกัน เทียบกับ ring ต้นทาง)
    times = np.array([e[0] for e in entries])
    t_first, t_last = float(times[0]), float(times[-1])
    fr = cr._freezes(anns, t_first, t_last)
    plan = cr._make_plan(anns, t_first, t_last, len(fr))
    bad = 0
    n_none = 0
    for k, (ts, _fa) in enumerate(cr._timeline(t_first, t_last, fr, plan)):
        j, _i0, _i1 = cr._pick_source(times, ts)
        got = sk["frames"][sk["timeline"][k]]
        lm = entries[j][2]
        if lm is None:
            n_none += got is None
            bad += got is not None
        else:
            bad += (got is None) or max(abs(got[i][0] - float(lm[i][0])) + abs(got[i][1] - float(lm[i][1])) for i in range(33)) > 2e-4
    check("ทุกเฟรมวิดีโอ: จุดใน skeleton.json = จุดของเฟรมจริงที่คลิปใช้", bad == 0, f"ผิด {bad} เฟรม")
    check("เฟรมที่ไม่เห็นตัวเป็น null (ไม่ใช่จุดมั่ว)", n_none > 0 and any(f is None for f in sk["frames"]), f"n_none={n_none}")
    f0 = next(f for f in sk["frames"] if f is not None)
    check("แต่ละจุด [x,y,v] 33 จุด ค่าอยู่ 0-1 และ visibility คงที่ตรงต้นทาง", len(f0) == 33 and all(0 <= p[0] <= 1 and 0 <= p[1] <= 1 for p in f0) and f0[3][2] == 0.2 and f0[0][2] == 0.9)
    check("มี links/body_points/visible_min ให้ Unity วาดเส้น", len(sk["links"]) == len(cr.BODY_LINKS) and sk["visible_min"] == 0.5 and sk["body_points"] == list(cr.BODY_POINTS))
    check("skeleton_burned_in = true ในโหมดปกติ", sk["skeleton_burned_in"] is True)

    rec_n, path_n, _ = res[False]
    sk_n = json.loads(Path(rec_n.skeletons[1]).read_text(encoding="utf-8"))
    check("--clip-skeleton none: ยังเขียน skeleton.json และ skeleton_burned_in=false", sk_n["skeleton_burned_in"] is False and sk_n["timeline"] == sk["timeline"])
    k = next(k for k in range(len(sk["timeline"])) if sk["frames"][sk["timeline"][k]] is not None)
    gb, gn = green_px(path, k), green_px(path_n, k)
    check("โหมด burn วาดเส้นเขียวลงวิดีโอ / โหมด none ไม่วาด (ภาพไม่มีเส้นเขียวเลย)", gb > 300 and gn < 30, f"burn={gb} none={gn}")

# ซ้อมเส้นทาง Unity จริง (event clip_ready + clips/index.json) กับคลิป try_clip (ตัวตรวจจับใช้ MediaPipe จริง; --no-pose = ข้ามแค่การตรวจ MP4 ภายหลัง)
# เป็นแบบเวลาจริง: ถ้าเครื่องโหลดหนัก/ตรวจไม่เจอรอบที่ผิด อาจไม่ได้คลิปเลย → ลองซ้ำสูงสุด 3 ครั้ง ถ้ายังไม่ได้ = SKIP พร้อมแสดงเหตุผล (ไม่ใช่ PASS เงียบ)
if not (Path("try_clip/It-2F.mp4").exists() and Path("try_clip/It-3F.mp4").exists()):
    print("[SKIP] rehearsal: ไม่พบ try_clip/It-2F.mp4 / It-3F.mp4")
else:
    import contextlib
    import io
    import unity_rehearsal as ur
    for mode in ("burn", "none"):
        os.environ["FORMQUEST_CLIP_SKELETON"] = mode
        for attempt in range(3):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                ur.main(["--no-pose", "try_clip/It-2F.mp4", "try_clip/It-3F.mp4"])
            ces = [e for e in ur.LAST["events"] if e["type"] == "clip_ready" and e["status"] == "ok"]
            if ces:
                break
        if not ces:
            print(f"[SKIP] [{mode}] rehearsal ไม่ได้คลิปเลยใน 3 ครั้ง (เครื่องโหลดหนัก/ไม่เจอรอบที่ผิด) — ไม่ได้ทดสอบเส้นทาง clip_ready/index ของโหมดนี้\n{buf.getvalue()[-600:]}", flush=True)
            continue
        check(f"[{mode}] clip_ready มี skeleton_path (ไฟล์มีจริง) และ skeleton_burned_in={mode == 'burn'}",
              ces and all(e.get("skeleton_path") and Path(e["skeleton_path"]).exists() and e["skeleton_burned_in"] is (mode == "burn") for e in ces))
        ent = ur.LAST["index"]
        ent = ent["clips"] if isinstance(ent, dict) and "clips" in ent else ent
        check(f"[{mode}] index.json: ทุกคลิปมี skeleton_path/skeleton_burned_in ตรงกับ event",
              ent and all(c.get("skeleton_path") and c["skeleton_burned_in"] is (mode == "burn") for c in ent), str(ent)[:200])
    os.environ.pop("FORMQUEST_CLIP_SKELETON", None)

print("\nALL PASS" if ok_all else "\nFAILED", flush=True)
sys.exit(0 if ok_all else 1)
