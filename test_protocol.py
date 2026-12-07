"""test_protocol.py — เทสต์ "สัญญา" ระหว่าง Python กับ Unity: รันโปรแกรมจริงกับคลิป ส่ง UDP จริง แล้วตรวจทุก event ที่ออกไป
ว่าตรงกับ PROTOCOL.md (JSON ที่ถูกต้องตามมาตรฐาน, ฟิลด์ครบ/ชนิดถูก, ลำดับ event สมเหตุสมผล, ไฟล์คลิปมีจริงและเปิดได้)

ใช้: .venv\\Scripts\\python.exe test_protocol.py [คลิป]
(ค่าตั้งต้น: คลิป Mendeley ท่าผิดมุมเฉียง ถ้าไม่มีใช้ testclips/mixkit_52117.mp4 ซึ่งไม่มีคลิปรอบผิดให้ตรวจ)
ไม่แทนการทดสอบกับ Unity จริง — ตรวจได้แค่ว่าสิ่งที่ส่งออกไปถูกตามเอกสาร
"""
import json
import math
import squat_criteria as sc
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

import squat_detector as sd

KNOWN = {"state", "pointer", "gesture", "calib_status", "calibrated", "rep_start", "rep", "rep_rejected",
         "clip_ready", "turn_end", "tracking_lost", "camera_lost", "camera_ok", "error", "summary",
         "command_ok", "command_ignored", "position_hint"}
REP_FIELDS = {"rep_id": int, "correct": bool, "quality": str, "damage": (int, float), "t_start_s": (int, float),
              "t_end_s": (int, float), "penalty_ids": list, "annotations": list, "checks": list, "clip": (str, type(None)),
              "clip_status": str, "latency_ms": (int, float)}
ANN_FIELDS = {"check_id": int, "name": str, "start_s": (int, float), "end_s": (int, float), "peak_s": (int, float),
              "what_wrong": str, "how_to_fix": str}
CHECK_FIELDS = {"id": int, "name": str, "ok": (bool, type(None)), "confidence": str, "issues": list}
STATES = {"MENU", "PREP", "CALIBRATE", "PLAY", "PAUSED", "LOST", "TURN_END"}
DEFAULT = Path("testclips/mendeley/subject_003_squat_bad_diagonal.mp4")


def strict_loads(b: bytes):
    """JSON มาตรฐานเท่านั้น (NaN/Infinity ทำให้ parser เข้มงวดของ Unity อ่านไม่ผ่าน)"""
    def bad(x):
        raise ValueError(f"ค่าที่ไม่ใช่ JSON มาตรฐาน: {x}")
    return json.loads(b.decode("utf-8"), parse_constant=bad)


class Listener:
    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.raw, self.stop = [], False
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        while not self.stop:
            try:
                self.raw.append(self.sock.recvfrom(65535)[0])
            except socket.timeout:
                pass

    def close(self):
        time.sleep(0.5)
        self.stop = True
        self.th.join(2)
        self.sock.close()


INDEX_AT_EVENT = []     # (rep_id, index.json มีคลิปนี้แล้วตอนส่ง clip_ready หรือยัง)


def run_session(clip, extra, clips_dir):
    lis = Listener()
    INDEX_AT_EVENT.clear()
    orig = sd.Emitter.emit

    def spy(self, ev, stdout=True):
        if ev.get("type") == "clip_ready" and ev.get("path"):
            try:
                have = {c["rep_id"] for c in json.loads((Path(clips_dir) / "index.json").read_text(encoding="utf-8"))}
            except (OSError, ValueError):
                have = set()
            INDEX_AT_EVENT.append((ev["rep_id"], ev["rep_id"] in have))
        return orig(self, ev, stdout)
    sd.Emitter.emit = spy
    try:
        _run_main(clip, extra, clips_dir, lis)
    finally:
        sd.Emitter.emit = orig
    lis.close()
    return lis.raw


def _run_main(clip, extra, clips_dir, lis):
    sd.main(["--source", str(clip), "--auto-baseline", "--headless", "--quiet", "--udp", f"127.0.0.1:{lis.port}",
             "--clips-dir", str(clips_dir), *extra])


def validate(raw, clips_dir, no_turns):
    problems, events = [], []
    for b in raw:
        try:
            e = strict_loads(b)
        except ValueError as exc:
            problems.append(f"JSON ไม่ถูกต้อง: {exc} :: {b[:80]!r}")
            continue
        if not isinstance(e, dict) or "type" not in e:
            problems.append(f"ไม่มี type: {b[:80]!r}"); continue
        if e["type"] not in KNOWN:
            problems.append(f"event ไม่รู้จัก: {e['type']}")
        if len(b) > 60000:
            problems.append(f"ใหญ่เกินไปสำหรับ UDP: {len(b)} ไบต์ ({e['type']})")
        events.append(e)
    ev = [e for e in events if e["type"] != "pointer"]

    # ฟิลด์ของ rep
    reps = [e for e in ev if e["type"] == "rep"]
    for e in reps:
        for k, tp in REP_FIELDS.items():
            if k not in e or not isinstance(e[k], tp) or (tp is int and isinstance(e[k], bool)):
                problems.append(f"rep #{e.get('rep_id')}: ฟิลด์ {k} ผิด/หาย ({e.get(k)!r})")
        if e.get("quality") not in ("PERFECT", "GOOD", "BAD"):
            problems.append(f"rep #{e.get('rep_id')}: quality แปลก {e.get('quality')!r}")
        if e.get("correct") != (not e.get("penalty_ids")):
            problems.append(f"rep #{e.get('rep_id')}: correct ไม่ตรงกับ penalty_ids")
        if len(e.get("checks", [])) != len(sc.NAMES_TH):
            problems.append(f"rep #{e.get('rep_id')}: checks ไม่ครบ {len(sc.NAMES_TH)} ข้อ")
        for c in e.get("checks", []):
            for k, tp in CHECK_FIELDS.items():
                if k not in c or not isinstance(c[k], tp):
                    problems.append(f"rep #{e['rep_id']} check {c.get('id')}: ฟิลด์ {k} ผิด")
        for a in e.get("annotations", []):
            for k, tp in ANN_FIELDS.items():
                if k not in a or not isinstance(a[k], tp):
                    problems.append(f"rep #{e['rep_id']} annotation {a.get('check_id')}: ฟิลด์ {k} ผิด ({a.get(k)!r})")
            if a.get("end_s", 0) < a.get("start_s", 1):
                problems.append(f"rep #{e['rep_id']}: annotation ช่วงเวลากลับด้าน")
        ids = [a["check_id"] for a in e.get("annotations", [])]
        if sorted(ids) != sorted(e.get("penalty_ids", [])) and any(a.get("start_s") is not None for a in e.get("annotations", [])):
            # annotation สร้างเฉพาะข้อที่มี span — ต้องเป็นสับเซตของ penalty_ids
            if not set(ids) <= set(e.get("penalty_ids", [])):
                problems.append(f"rep #{e['rep_id']}: annotation มีข้อที่ไม่อยู่ใน penalty_ids")
    rep_ids = [e["rep_id"] for e in reps]
    if rep_ids != sorted(set(rep_ids)):
        problems.append(f"rep_id ซ้ำหรือไม่เรียง: {rep_ids}")

    # ลำดับ: rep_start ต้องถูกปิดด้วย rep หรือ rep_rejected ก่อน rep_start ถัดไป (ยกเว้นตัวสุดท้ายถ้าคลิปจบกลางรอบ)
    open_start = False
    for i, e in enumerate(ev):
        t = e["type"]
        if t == "rep_start":
            if open_start:
                problems.append("rep_start ซ้อนกัน (รอบก่อนไม่ถูกปิดด้วย rep/rep_rejected)")
            open_start = True
        elif t in ("rep", "rep_rejected"):
            if t == "rep" and not open_start:
                problems.append(f"rep #{e['rep_id']} มาโดยไม่มี rep_start นำหน้า")
            open_start = False
        elif t == "state" and e.get("state") not in STATES:
            problems.append(f"state แปลก: {e.get('state')}")
    if open_start:
        problems.append("rep_start ตัวสุดท้ายไม่ถูกปิดด้วย rep/rep_rejected (ปิดโปรแกรมกลางรอบต้องส่ง rep_rejected cause=quit)")
    # clip_ready ↔ ไฟล์ ↔ index.json
    ready = {e["rep_id"]: e for e in ev if e["type"] == "clip_ready"}
    for e in reps:
        if e["clip_status"] == "pending" and e["rep_id"] not in ready:
            problems.append(f"rep #{e['rep_id']} รอคลิป แต่ไม่มี clip_ready")
        if e["correct"] and e["clip"] is not None:
            problems.append(f"rep #{e['rep_id']} ท่าถูกแต่มีคลิป")
    for rid, c in ready.items():
        p = c.get("path")
        if not p or not Path(p).is_absolute() or not Path(p).exists():
            problems.append(f"clip_ready #{rid}: path ไม่ใช่พาธเต็มหรือไม่มีไฟล์ ({p!r})"); continue
        cap = cv2.VideoCapture(p)
        n, fps = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), cap.get(cv2.CAP_PROP_FPS)
        ok, fr = cap.read(); cap.release()
        if not ok or n < 30 or abs(fps - 30) > 1:
            problems.append(f"คลิป #{rid} เปิดไม่ได้/สั้นผิดปกติ (frames={n}, fps={fps})")
        elif abs(n / fps - c["duration_s"]) > 0.2:
            problems.append(f"คลิป #{rid}: duration_s {c['duration_s']} ไม่ตรงกับไฟล์ {n / fps:.2f}")
        elif n / fps > 20:
            problems.append(f"คลิป #{rid} ยาว {n / fps:.1f} วิ (เกินที่ควร)")
    late = [rid for rid, have in INDEX_AT_EVENT if not have]
    if late:
        problems.append(f"clip_ready ถูกส่งก่อนเขียน index.json (rep {late}) — เกมที่อ่าน index ทันทีจะไม่เจอคลิป")
    cr_events = [e for e in ev if e["type"] == "clip_ready"]
    if any(e.get("index_ok") is not True for e in cr_events):
        problems.append("clip_ready มี index_ok เป็น false/ไม่มี (เขียน index.json ไม่สำเร็จ)")
    if any(not isinstance(e.get("pending_clips"), int) for e in cr_events):
        problems.append("clip_ready ไม่มี pending_clips (int)")
    elif cr_events and cr_events[-1]["pending_clips"] != 0:
        problems.append(f"clip_ready สุดท้ายต้องมี pending_clips=0 (ได้ {cr_events[-1]['pending_clips']})")
    idx = json.loads((Path(clips_dir) / "index.json").read_text(encoding="utf-8"))
    if sorted(c["rep_id"] for c in idx) != sorted(ready):
        problems.append(f"index.json ไม่ตรงกับ clip_ready: {[c['rep_id'] for c in idx]} vs {sorted(ready)}")
    for c in idx:
        if not Path(c["path"]).is_absolute() or not Path(c["path"]).exists():
            problems.append(f"index.json #{c['rep_id']}: พาธใช้ไม่ได้")
    left = list(Path(clips_dir).glob("*.tmp")) + list(Path(clips_dir).glob("*.part"))
    if left:
        problems.append(f"มีไฟล์ชั่วคราวค้าง: {left}")

    types = {e["type"] for e in ev}
    if no_turns and ("turn_end" in types or any(e.get("state") == "TURN_END" for e in ev if e["type"] == "state")):
        problems.append("--no-turns แต่ยังมี turn_end/TURN_END")
    if not no_turns and "turn_end" in types:
        te = [e for e in ev if e["type"] == "turn_end"][0]
        for k in ("turn", "attempts", "counted", "damage", "total_damage", "coach_card", "reps"):
            if k not in te:
                problems.append(f"turn_end ขาดฟิลด์ {k}")
    for need in ("calibrated", "summary"):
        if need not in types:
            problems.append(f"ไม่มี event {need}")
    for c in (e for e in ev if e["type"] == "calibrated"):
        if "stance_ratio" not in c or not (c["stance_ratio"] is None or isinstance(c["stance_ratio"], (int, float))):
            problems.append("calibrated ต้องมี stance_ratio (ตัวเลข หรือ null ตอน --auto-baseline)")
    s = [e for e in ev if e["type"] == "summary"]
    if s and not all(v is None or isinstance(v, (int, float, dict)) for k, v in s[0].items() if k != "type"):
        problems.append("summary มีชนิดข้อมูลแปลก")
    lat = [e["latency_ms"] for e in reps]
    return problems, ev, reps, lat


def check(name, cond, info=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {info}")
    return bool(cond)


def main():
    clip = Path(sys.argv[1]) if len(sys.argv) > 1 else (DEFAULT if DEFAULT.exists() else Path("testclips/mixkit_52117.mp4"))
    if not clip.exists():
        sys.exit(f"ไม่พบคลิป {clip} — รัน fetch_dataset.py ก่อน หรือระบุคลิปเอง")
    ok = True
    for label, extra, no_turns in (("เกมคุมเทิร์น (--no-turns)", ["--no-turns"], True),
                                   ("Python คุมเทิร์น (ค่าตั้งต้น)", ["--turn-end-s", "0"], False)):
        with tempfile.TemporaryDirectory() as tmp:
            raw = run_session(clip, extra, tmp)
            problems, ev, reps, lat = validate(raw, tmp, no_turns)
            clips = sum(1 for e in ev if e["type"] == "clip_ready" and e.get("path"))
            print(f"\n--- {label}: {len(raw)} datagrams, {len(reps)} rep, {clips} คลิป, event ชนิด {sorted({e['type'] for e in ev})}")
            for p in problems[:15]:
                print("   ปัญหา:", p)
            ok &= check(f"{label}: ทุก event ตรงกับ PROTOCOL.md", not problems, f"({len(problems)} ปัญหา)")
            ok &= check(f"{label}: มี rep ให้ตรวจ", len(reps) >= 1, f"(rep={len(reps)})")
            if lat:
                print(f"   latency ของ rep (ms, perf_counter): min={min(lat):.1f} median={sorted(lat)[len(lat) // 2]:.1f} max={max(lat):.1f}")
                ok &= check(f"{label}: latency สูงสุด < 100 ms (เป้า CLAUDE.md ข้อ 6; วัดในโปรแกรมเท่านั้น)", max(lat) < 100, f"({max(lat):.1f})")
    print("\nผลรวม:", "ผ่านทั้งหมด" if ok else "มีข้อไม่ผ่าน")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
