"""ทดสอบ trainer_session.py (record / pack / compare) — ใช้โฟลเดอร์ชั่วคราวเท่านั้น ไม่แตะ clips\\ ของผู้ใช้
ผ่าน = exit 0 และไม่มีบรรทัด [FAIL]; ส่วนที่ต้องมี Edge (ทดสอบหน้า HTML) จะข้ามถ้าไม่พบ Edge"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(HERE)

import squat_detector as sd          # noqa: E402
import trainer_session as ts         # noqa: E402
sd.use_utf8_stdout()

FAILS = []
REPLAY_CLIP = "testclips/mendeley/subject_024_squat_good_diagonal.mp4"   # Calibrate ผ่านเองในคลิป แล้วมี 6 ครั้ง (ทั้งถูกและโดนหัก)
SHORT_CLIP = "try_clip/neen-1F.mp4"                                     # ใช้คู่ --auto-baseline (ข้าม Calibrate)
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


def check(name, cond, info=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {info}")
    if not cond:
        FAILS.append(name)
    return bool(cond)


def md5_of(p: Path):
    return hashlib.md5(p.read_bytes()).hexdigest() if p.is_file() else None


def clips_snapshot():
    d = HERE / "clips"
    if not d.is_dir():
        return None
    return sorted((f.name, f.stat().st_size) for f in d.iterdir() if f.is_file())


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            rc = ts.main(argv)
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 2
    return rc, out.getvalue(), err.getvalue()


def load_results(folder: Path):
    return json.loads((folder / ts.RESULTS_NAME).read_text(encoding="utf-8"))


def gray_small(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, (48, 80), interpolation=cv2.INTER_AREA).astype(np.float32)


def read_frame(path, idx):
    cap = cv2.VideoCapture(str(path))
    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    ok, fr = cap.read()
    cap.release()
    return fr if ok else None


class LimitSource:
    """ครอบ FileSource: ทำ callback ก่อนอ่านเฟรมที่ n และ (ถ้าต้องการ) โยน exception ที่เฟรม limit — จำลอง Ctrl+C/ปิดกลางทาง"""

    is_live = False

    def __init__(self, path, limit=None, exc=KeyboardInterrupt, on_read=None):
        self.src = sd.FileSource(path)
        self.fps, self.dropped = self.src.fps, 0
        self.limit, self.exc, self.on_read, self.n = limit, exc, on_read, 0

    def read(self):
        if self.on_read:
            self.on_read(self.n)
        if self.limit is not None and self.n >= self.limit:
            raise self.exc("จำลองปิดกลางทาง")
        self.n += 1
        return self.src.read()

    def close(self):
        self.src.close()


def record_with(argv_tail, source_factory=None, capture=None):
    """รัน `record` โดยเลือกแหล่งภาพเอง (จำลองสถานการณ์); capture = list เก็บ Recorder ที่ถูกสร้าง"""
    real_main, real_rec = sd.main, ts.Recorder
    if capture is not None:
        ts.Recorder = lambda *a, **k: (capture.append(real_rec(*a, **k)) or capture[-1])
    if source_factory is not None:
        sd.main = lambda argv: real_main(argv, source=source_factory())
    try:
        return run_cli(["record"] + argv_tail)
    finally:
        sd.main, ts.Recorder = real_main, real_rec


def main() -> int:
    clips_before, idx_md5 = clips_snapshot(), md5_of(HERE / "clips" / "index.json")
    tmp_ctx = tempfile.TemporaryDirectory()
    tmp = Path(tmp_ctx.name)
    study = tmp / "study"

    # ---------- 0) --help / error ภาษาไทย ----------
    rc, out, err = run_cli(["--help"])
    check("--help เป็นภาษาไทย (มีคำว่า 'คำสั่ง' และตัวอย่าง)", "คำสั่ง" in out and "record" in out and "pack" in out and "compare" in out, f"rc={rc}")
    rc, out, err = run_cli(["record", "--help"])
    check("record --help บอกปุ่ม 0-5 และวิธีจบ (q)", "0-5" in out and "q" in out)
    rc, out, err = run_cli(["record"])
    check("record ไม่ใส่ชื่อ → exit 2 + ข้อความไทย", rc == 2 and "ชื่อผู้เล่น" in err, err.strip()[:80])
    rc, out, err = run_cli(["record", "--name", "x", "--source", str(tmp / "nope.mp4"), "--out-dir", str(study)])
    check("record กับไฟล์คลิปที่ไม่มี → exit 2 + ข้อความไทย", rc == 2 and "ไม่พบไฟล์คลิป" in err, err.strip()[:80])
    rc, out, err = run_cli(["compare"])
    check("compare ไม่ใส่ --answers → exit 2 + ข้อความไทย", rc == 2 and "ผิดพลาด" in err, err.strip()[:80])
    rc, out, err = run_cli(["compare", "--answers", str(tmp / "no.json"), "--all", "--study-dir", str(study)])
    check("compare ไฟล์คำตอบไม่มี → exit 2 + ข้อความไทย", rc == 2 and "ไม่พบไฟล์คำตอบ" in err, err.strip()[:80])
    rc, out, err = run_cli(["pack", "--all", "--study-dir", str(tmp / "empty")])
    check("pack ไม่มีเซสชัน → exit 2 + ข้อความไทย", rc == 2 and "ไม่พบเซสชัน" in err, err.strip()[:80])

    # ---------- 1) record กับคลิป (Calibrate ปกติ ไม่มี game turns) ----------
    rc, out, err = run_cli(["record", "--name", "ผู้เล่น ทดสอบ", "--source", REPLAY_CLIP, "--headless", "--out-dir", str(study)])
    sess = [p for p in study.iterdir() if p.is_dir()]
    check("record คลิปจริง: exit 0 และได้โฟลเดอร์เซสชันเดียว (ชื่อมีชื่อผู้เล่น+วันเวลา)", rc == 0 and len(sess) == 1 and sess[0].name.startswith("ผู้เล่น_ทดสอบ_"), (rc, [p.name for p in sess]))
    s1 = sess[0]
    for f in (ts.VIDEO_NAME, ts.RESULTS_NAME, "squat_criteria_snapshot.py"):
        check(f"เซสชันมีไฟล์ {f}", (s1 / f).is_file())
    R = load_results(s1)
    reps = R["reps"]
    check("results.json: finished=True, มี commit/argv/source/th/penalized_ids", R["finished"] and "commit" in R and R["source"] == REPLAY_CLIP and "stance_ratio_max" in R["th"] and R["penalized_ids"] == [5, 9, 11],
          (R["finished"], R["penalized_ids"]))
    check("results.json: ใช้ --no-turns/--external-menu/--no-clips (ไม่มี game turns, ไม่เขียน clips)", all(x in R["argv"] for x in ("--no-turns", "--no-clips", "--external-menu")))
    check("Calibrate สำเร็จและมี stance_ratio", R["calibration"]["calibrated"] and R["calibration"].get("stance_ratio") is not None, R["calibration"])
    check("ได้ครบทุกครั้ง (6 ครั้งตามคลิป) และ rep_id ต่อเนื่อง 1..N", [r["rep_id"] for r in reps] == list(range(1, len(reps) + 1)) and len(reps) == 6, [r["rep_id"] for r in reps])
    check("ทุกครั้งมีครบ 11 ข้อ + ok/confidence/value + correct/penalty_ids สอดคล้องกัน",
          all(len(r["checks"]) == 11 and all({"ok", "confidence", "value"} <= set(c) for c in r["checks"])
              and (r["correct"] == (len(r["penalty_ids"]) == 0)) for r in reps))
    check("มีทั้งครั้งที่ถูกและครั้งที่โปรแกรมหัก (ข้อมูลทดสอบหลากหลาย)", any(r["correct"] for r in reps) and any(not r["correct"] for r in reps))
    check("frame_ms (เวลาประมวลผลต่อเฟรม) ถูกบันทึกในผล", R["frame_ms"] and R["frame_ms"]["n"] > 100, R["frame_ms"])
    # วิดีโอ
    v = R["video"]
    head = (s1 / ts.VIDEO_NAME).read_bytes()[:4096]
    check("วิดีโอเป็น mp4 H.264 (avc1) เล่นในเบราว์เซอร์ได้ และไม่มีข้อผิดพลาด", v["codec"] == "h264" and b"ftyp" in head and v["error"] is None and v["dropped_frames"] == 0, v)
    cap = cv2.VideoCapture(str(s1 / ts.VIDEO_NAME))
    n_fr, fps_v = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    clip_cap = cv2.VideoCapture(REPLAY_CLIP)
    clip_fps, clip_n = clip_cap.get(cv2.CAP_PROP_FPS), int(clip_cap.get(cv2.CAP_PROP_FRAME_COUNT))
    clip_cap.release()
    check("ความยาววิดีโอ ≈ ความยาวคลิปต้นฉบับ (บันทึกทั้งเซสชัน)", abs(n_fr / fps_v - clip_n / clip_fps) < 0.25, (n_fr / fps_v, clip_n / clip_fps))
    # เวลาในวิดีโอตรงกับครั้ง: เทียบภาพกลางครั้งในวิดีโอกับภาพคลิปต้นฉบับเวลาเดียวกัน (ต้องใกล้กว่าภาพที่เลื่อนไป 1 วิ)
    good, details = 0, []
    for r in reps:
        tm = (r["t_start_s"] + r["t_end_s"]) / 2
        vi = int(round((tm - R["t0"]) * fps_v))
        ci = int(round(tm * clip_fps))
        fv, fc = read_frame(s1 / ts.VIDEO_NAME, vi), read_frame(REPLAY_CLIP, ci)
        fc_shift = read_frame(REPLAY_CLIP, min(clip_n - 1, ci + int(clip_fps)))
        if fv is None or fc is None or fc_shift is None:
            continue
        d_match = float(np.abs(gray_small(fv) - gray_small(fc)).mean())
        d_shift = float(np.abs(gray_small(fv) - gray_small(fc_shift)).mean())
        details.append((r["rep_id"], round(d_match, 1), round(d_shift, 1)))
        good += d_match < d_shift and d_match < 12
    check("เวลาในวิดีโอตรงกับครั้ง: ภาพกลางครั้งตรงกับเฟรมคลิปที่เวลาเดียวกัน (ทุกครั้ง)", good == len(reps) and len(details) == len(reps), details)
    check("video_start_s/video_end_s ของแต่ละครั้งครอบช่วงครั้ง (t_start/t_end) และไม่เกินความยาววิดีโอ",
          all(r["video_start_s"] <= r["t_start_s"] - R["t0"] <= r["t_end_s"] - R["t0"] <= r["video_end_s"] <= v["duration_s"] + ts.PAD_S + 0.1 for r in reps),
          [(r["video_start_s"], r["video_end_s"]) for r in reps][:3])

    # ---------- 2) เซสชันปิดกลางทาง + ปุ่มตัวเลขท่าที่สั่ง ----------
    cap_rec: list = []

    def labels(rec_list):
        def on_read(n):
            if n == 5 and rec_list:
                rec_list[0].set_label(4)
            if n == 150 and rec_list:
                rec_list[0].set_label(1)
        return on_read
    rc, out, err = record_with(["--name", "ปิดกลางทาง", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--out-dir", str(study)],
                               lambda: LimitSource(SHORT_CLIP, limit=250, exc=KeyboardInterrupt, on_read=labels(cap_rec)), cap_rec)
    s2 = sorted(p for p in study.iterdir() if p.name.startswith("ปิดกลางทาง_"))[0]
    R2 = load_results(s2)
    check("ปิดกลางทาง (Ctrl+C) ยังบันทึกครบ: exit 0, finished=True, มี video.mp4 ที่เปิดอ่านได้",
          rc == 0 and R2["finished"] and read_frame(s2 / ts.VIDEO_NAME, 10) is not None, (rc, R2["finished"]))
    check("ปิดกลางทาง: วิดีโอยาว ≈ จำนวนเฟรมที่อ่านไปแล้ว (250 เฟรม)", abs(R2["video"]["duration_s"] - 250 / 30) < 0.3, R2["video"]["duration_s"])
    check("ปุ่มท่าที่สั่ง: ครั้งที่เริ่มก่อนเฟรม 150 = 4 (เท้ากว้าง) และ results บันทึกชื่อท่า",
          len(R2["reps"]) >= 1 and R2["reps"][0]["instructed_label"] == 4 and R2["reps"][0]["instructed_name"] == "เท้ากว้าง", [(r["rep_id"], r["instructed_label"]) for r in R2["reps"]])
    # ข้อผิดพลาดกลางทาง (RuntimeError) ก็ยังบันทึก
    rc, out, err = record_with(["--name", "พังกลางทาง", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--out-dir", str(study)],
                               lambda: LimitSource(SHORT_CLIP, limit=120, exc=RuntimeError))
    s3 = sorted(p for p in study.iterdir() if p.name.startswith("พังกลางทาง_"))[0]
    R3 = load_results(s3)
    check("ตัวตรวจพังกลางทาง: exit 1 แต่ผลและวิดีโอที่มีอยู่ถูกบันทึก (finished=True + บันทึกหมายเหตุ)",
          rc == 1 and R3["finished"] and (s3 / ts.VIDEO_NAME).is_file() and any("RuntimeError" in n for n in R3["notes"]), (rc, R3["notes"]))
    # ปุ่ม: ใช้ hook ปุ่มของ squat_detector จริง
    check("squat_detector: hook on_key เป็นตัวเลือก (App ปกติไม่มี on_key = ปิดเป็นค่าเริ่มต้น)", not hasattr(sd.App, "on_key") and "on_key" in Path(HERE / "squat_detector.py").read_text(encoding="utf-8"))
    rec_u = ts.Recorder(tmp / "unit", "u", "x", [], False)
    App = ts._make_rec_app(sd.App, rec_u)
    fake = App.__new__(App)
    App.on_key(fake, ord("3"))
    a1 = rec_u.label
    App.on_key(fake, ord("x"))
    App.on_key(fake, ord("9"))
    check("  กด 3 → ท่าที่สั่ง=3; กด x/9 → ไม่เปลี่ยน", a1 == 3 and rec_u.label == 3, (a1, rec_u.label))
    rec_u.finish()

    # ---------- 3) pack: ไม่มีผลโปรแกรมรั่ว ----------
    pk = tmp / "pack"
    rc, out, err = run_cli(["pack", "--all", "--study-dir", str(study), "--out", str(pk)])
    check("pack --all: exit 0 และสร้างโฟลเดอร์ + zip", rc == 0 and (pk / "เปิดไฟล์นี้.html").is_file() and Path(str(pk) + ".zip").is_file(), err[-120:])
    check("pack: มีวิดีโอ + อ่านก่อน.txt (คำอธิบาย 3 ขั้น)", (pk / "videos").is_dir() and "ทำ 3 ขั้น" in (pk / "อ่านก่อน.txt").read_text(encoding="utf-8"))
    html_txt = (pk / "เปิดไฟล์นี้.html").read_text(encoding="utf-8")
    m = re.search(r"const DATA = (\{.*?\});\nconst KEY", html_txt, re.S)
    data = json.loads(m.group(1).replace("<\\/", "</")) if m else {}
    check("pack: ฝัง DATA ในหน้าเว็บ แยกอ่านได้ มี 3 เซสชันที่มีครั้ง (ผู้เล่น/ปิดกลางทาง/พังกลางทาง) เรียงครบ", len(data.get("players", [])) == 3, [p["name"] for p in data.get("players", [])])
    check("pack: แต่ละครั้งมีแค่ rep_id/start/end", all(set(r) == set(ts.PACK_ALLOWED_REP_KEYS) for p in data["players"] for r in p["reps"]))
    check("pack: ผู้เล่นมีแค่ key/name/video/duration/reps", all(set(p) == {"key", "name", "video", "duration", "reps"} for p in data["players"]))
    forbidden = ["penalty", "instructed", "confidence", "quality", "annotations", "\"checks\"", "stance_ratio", "latency", "damage",
                 "what_wrong", "how_to_fix", "program", "correct\":", "ท่าที่สั่ง", "โปรแกรมหัก", "span_s", "hip_height"]
    texts = {str(f): f.read_text(encoding="utf-8", errors="ignore") for f in pk.rglob("*") if f.is_file() and f.suffix in (".html", ".txt", ".json")}
    leaks = [(Path(f).name, w) for f, t in texts.items() for w in forbidden if w in t]
    check("pack: grep ไฟล์ข้อความทั้งแพ็กเกจ ไม่พบคำ/คีย์ของผลโปรแกรม (ตาบอดจริง)", not leaks, leaks)
    allr = [r for s_ in (R, R2, R3) for r in s_["reps"]]
    nums = {f"{c['value']:.3f}" for r in allr for c in r["checks"] if isinstance(c.get("value"), float)}
    num_leak = [n for n in nums if n in html_txt and len(n) > 4]
    check("pack: ค่าที่โปรแกรมวัดได้ (value ของเกณฑ์) ไม่ปรากฏในหน้าเว็บ", not num_leak, num_leak[:5])
    with zipfile.ZipFile(str(pk) + ".zip") as z:
        names = z.namelist()
    check("zip มีหน้าเว็บ + อ่านก่อน + วิดีโอ และไม่มี results.json/ไฟล์เกณฑ์", any(n.endswith("เปิดไฟล์นี้.html") for n in names) and any(n.endswith(".mp4") for n in names)
          and not any("results" in n or "snapshot" in n for n in names), names)
    check("pack: ไม่มี CDN/ลิงก์ภายนอกในหน้าเว็บ (ออฟไลน์ได้)", not re.search(r"https?://", html_txt))
    rc, out, err = run_cli(["pack", "--all", "--study-dir", str(study), "--out", str(pk)])
    check("pack ลงโฟลเดอร์ที่มีไฟล์อยู่แล้ว → ปฏิเสธ (ไม่ทับ)", rc == 2 and "มีไฟล์อยู่แล้ว" in err)

    # ---------- 4) compare กับคำตอบสังเคราะห์ ----------
    ans_player = {"player_key": s1.name}
    # คลิปจริง: ใช้ผลโปรแกรมจริงของ 6 ครั้ง สร้างคำตอบที่ "เห็นด้วยทุกครั้ง" ก่อน (ต้องตรงกัน 6/6) แล้วค่อยทดสอบเคสมีขัดแย้งด้วยข้อมูลสังเคราะห์
    kinds_map = {5: "knee", 11: "wide"}
    answers = {"pack_id": "t", "trainer": "ทดสอบ", "answers": []}
    for r in reps:
        pen = r["penalty_ids"]
        k = []
        for pid in pen:
            if pid == 5:
                k.append("knee")
            elif pid == 9:
                k.append("deep" if "ลึกเกิน" in " ".join(next(c for c in r["checks"] if c["id"] == 9)["issues"]) else "shallow")
            elif pid == 11:
                k.append("narrow" if "ชิด" in " ".join(next(c for c in r["checks"] if c["id"] == 11)["issues"]) else "wide")
        answers["answers"].append({"player_key": s1.name, "rep_id": r["rep_id"], "verdict": "wrong" if pen else "correct",
                                   "wrong_kinds": k, "other_text": "", "comment": ""})
    ap_ = tmp / "answers_agree.json"
    ap_.write_text(json.dumps(answers, ensure_ascii=False), encoding="utf-8")
    rc, out, err = run_cli(["compare", "--answers", str(ap_), str(s1), "--out", str(tmp / "cmp1")])
    res_agree = json.loads((tmp / "cmp1" / "report.json").read_text(encoding="utf-8"))
    check("compare คลิปจริง คำตอบเห็นด้วยทั้งหมด: ตรงกัน 6/6, false alarm 0, miss 0",
          rc == 0 and res_agree["overall"] == {"agree": 6, "false_alarm": 0, "miss": 0}, res_agree["overall"])
    check("compare: มี report.html / report.csv / สรุปไทยในคอนโซล", (tmp / "cmp1" / "report.html").is_file() and (tmp / "cmp1" / "report.csv").is_file() and "สรุปผลเทียบ" in out)

    def fake_session(key, reps_spec, calibrated=True, stance_blocked=False):
        """reps_spec: [(rep_id, penalty_ids, {9: issues-text, 11: ...})] สร้างเซสชันสังเคราะห์"""
        reps_ = []
        for rid, pen, issues in reps_spec:
            checks = [{"id": i, "name": f"ข้อ{i}", "ok": i not in pen, "confidence": "high", "value": 0.1 * i,
                       "issues": [issues[i]] if i in issues else [], "span_s": None} for i in range(1, 12)]
            reps_.append({"rep_id": rid, "correct": not pen, "penalty_ids": pen, "checks": checks, "instructed_name": None})
        return {"_key": key, "_folder": tmp, "player": key, "reps": reps_,
                "calibration": {"calibrated": calibrated, "stance_ratio": 0.9 if calibrated else None, "stance_blocked": stance_blocked}}
    # ผู้เล่น A: 8 ครั้ง
    A = fake_session("A", [
        (1, [], {}),                                   # โปรแกรมผ่าน
        (2, [5], {}),                                  # หักเข่า
        (3, [9], {9: "ย่อไม่ลึกพอ สะโพกยังสูงกว่าเข่า"}),   # หักตื้น
        (4, [9], {9: "ย่อลึกเกินไป สะโพกต่ำกว่าเข่าเกินเกณฑ์"}),  # หักลึกเกิน
        (5, [11], {11: "เท้ากางกว้างเกินไหล่"}),         # หักเท้ากว้าง
        (6, [11], {11: "เท้าชิดกันเกินไป"}),            # หักเท้าแคบ
        (7, [], {}),                                   # โปรแกรมผ่าน
        (8, [5], {}),                                  # หักเข่า
    ])
    B = fake_session("B", [(1, [], {}), (2, [], {})], calibrated=False, stance_blocked=True)
    ans = {"pack_id": "p", "trainer": "ครู", "answers": [
        {"player_key": "A", "rep_id": 1, "verdict": "correct", "wrong_kinds": []},                       # ตรงกัน (ถูก/ถูก)
        {"player_key": "A", "rep_id": 2, "verdict": "wrong", "wrong_kinds": ["knee"], "comment": "เข่าหุบ"},  # ตรงกัน (เข่า)
        {"player_key": "A", "rep_id": 3, "verdict": "correct", "wrong_kinds": [], "comment": "ตื้นแต่ยอมรับได้"},   # false alarm (โปรแกรมหักตื้น)
        {"player_key": "A", "rep_id": 4, "verdict": "wrong", "wrong_kinds": ["shallow"]},               # ทั้งคู่ว่าผิด แต่ชนิดไม่ตรง: โปรแกรมลึกเกิน/เทรนเนอร์ตื้น
        {"player_key": "A", "rep_id": 5, "verdict": "unsure", "wrong_kinds": []},                       # ไม่แน่ใจ
        # rep 6 ไม่มีคำตอบ
        {"player_key": "A", "rep_id": 7, "verdict": "wrong", "wrong_kinds": ["wide"], "comment": "เท้ากว้าง"},  # miss (โปรแกรมผ่าน)
        {"player_key": "A", "rep_id": 8, "verdict": "wrong", "wrong_kinds": []},                        # ผิดไม่ระบุข้อ: รวมตรงกัน แต่ไม่นับรายข้อ
        {"player_key": "A", "rep_id": 99, "verdict": "correct", "wrong_kinds": []},                     # คำตอบที่ไม่มีครั้งจริง
        {"player_key": "ZZ", "rep_id": 1, "verdict": "wrong", "wrong_kinds": ["knee"]},                 # เซสชันที่ไม่ได้ส่งมา
    ]}
    res = ts.compare_data(ans, [A, B])
    o, cs = res["overall"], res["cat_stats"]
    check("compare สังเคราะห์: รวม ตรงกัน 3 (ครั้ง 1,2,8) / false alarm 1 (ครั้ง 3) / miss 1 (ครั้ง 7) / ชนิดไม่ตรงแต่รวมตรง (ครั้ง 4) → agree 4",
          o == {"agree": 4, "false_alarm": 1, "miss": 1}, o)
    check("  ไม่แน่ใจ 1 แยกไว้ไม่นับ, ยังไม่ตอบ = A6 + B ทั้ง 2 ครั้ง = 3", res["unsure"] == 1 and res["unanswered"] == 3, (res["unsure"], res["unanswered"]))
    check("  รายข้อ เข่า: ตรงกัน (A1 ทั้งคู่ไม่, A2 ทั้งคู่ใช่, A3,A4,A7 ไม่) → agree 5 miss 0 false alarm 0 (A8 ไม่ระบุข้อไม่นับ)",
          cs["knee"] == {"agree": 5, "false_alarm": 0, "miss": 0}, cs["knee"])
    check("  รายข้อ ตื้น: A3 โปรแกรมหัก เทรนเนอร์ไม่ติ๊ก = false alarm; A4 เทรนเนอร์ติ๊กตื้น โปรแกรมไม่ใช่ = miss",
          cs["shallow"]["false_alarm"] == 1 and cs["shallow"]["miss"] == 1, cs["shallow"])
    check("  รายข้อ ลึกเกิน: A4 โปรแกรมหักลึกเกิน เทรนเนอร์ไม่ติ๊ก = false alarm", cs["deep"]["false_alarm"] == 1 and cs["deep"]["miss"] == 0, cs["deep"])
    check("  รายข้อ เท้ากว้าง: A7 miss (เทรนเนอร์ติ๊ก โปรแกรมผ่าน)", cs["wide"]["miss"] == 1 and cs["wide"]["false_alarm"] == 0, cs["wide"])
    check("  ผิดแต่ไม่ระบุข้อ นับ 1 (A8)", res["unspecified"] == 1, res["unspecified"])
    check("  คำตอบที่หาครั้งไม่เจอ (A99, ZZ1) ถูกรายงานเป็น orphan 2 รายการ (ไม่พัง)", len(res["orphan_answers"]) == 2, res["orphan_answers"])
    pa = {p["key"]: p for p in res["players"]}
    check("  สรุปต่อผู้เล่น: B ไม่ผ่าน Calibrate เพราะด่านระยะเท้า และไม่มีคำตอบของ B เลย", bool(pa["B"]["stance_blocked"] and not pa["B"]["calibrated"] and not pa["B"]["in_answers"]), pa["B"])
    txt = ts.render_console(res)
    check("  คอนโซลภาษาไทย: มี false alarm/miss/ไม่แน่ใจ/ค้างด่านระยะเท้า/หมายเหตุตัวอย่างน้อย/คำเตือนยังไม่ตอบ",
          all(w in txt for w in ("false alarm", "miss", "ไม่แน่ใจ", "ค้างที่ด่านระยะเท้า", "ตัวอย่างน้อย", "ยังไม่ได้ตอบ", "หาครั้งในเซสชันไม่เจอ")), "")
    # ตอบไม่ครบ/ว่างเปล่า ต้องไม่พัง
    res0 = ts.compare_data({"answers": []}, [A])
    check("คำตอบว่างเปล่า: ไม่พัง ทุกครั้ง = ยังไม่ตอบ", res0["unanswered"] == 8 and sum(res0["overall"].values()) == 0, res0["unanswered"])
    res1 = ts.compare_data({"answers": [{"player_key": "A", "rep_id": 1, "verdict": None, "wrong_kinds": []}, {"player_key": "A", "rep_id": 1, "verdict": "correct"}]}, [A])
    check("คำตอบซ้ำ: ใช้รายการหลังสุดและแจ้ง duplicate", res1["duplicate_answers"] == 1 and sum(res1["overall"].values()) == 1, res1["duplicate_answers"])
    for text, label in (("{ไม่ใช่ json", "ไม่ใช่ JSON"), ('{"x": 1}', "ไม่ใช่ไฟล์คำตอบ")):
        bad = tmp / "bad.json"
        bad.write_text(text, encoding="utf-8")
        rc, out, err = run_cli(["compare", "--answers", str(bad), str(s1)])
        check(f"compare กับไฟล์คำตอบ{label} → exit 2 + ข้อความไทย", rc == 2 and "ผิดพลาด" in err, err.strip()[:70])
    # CSV
    import csv
    rows = list(csv.reader(open(tmp / "cmp1" / "report.csv", encoding="utf-8-sig")))
    check("CSV: หัวตารางไทย + 6 แถวข้อมูล + มีค่าข้อ 5/9/11", rows[0][0] == "ผู้เล่น" and len(rows) == 7 and "ค่าข้อ11(ระยะเท้า)" in rows[0], rows[0][:3])

    # ---------- 5) หน้า HTML ด้วย Edge headless ----------
    if EDGE.is_file():
        probe = pk / "probe.html"
        probe.write_text(html_txt + """<script>
window.alert = function(){}; let __b = null; URL.createObjectURL = function(b){ __b = b; return "blob:x"; };
setTimeout(function(){
  let big = 0; DATA.players.forEach(function(p, i){ if (p.reps.length > DATA.players[big].reps.length) big = i; });
  document.querySelectorAll(".tabs button")[big].click();           // เลือกผู้เล่นที่มีหลายครั้ง
  const c0 = function(){ return document.querySelectorAll(".card")[0]; };
  c0().querySelectorAll("button")[2].click();
  c0().querySelectorAll(".kinds input")[2].click();
  const ta = c0().querySelector("textarea"); ta.value = "เข่าหุบชัด"; ta.dispatchEvent(new Event("input"));
  document.querySelectorAll(".card")[1].querySelectorAll("button")[1].click();
  document.getElementById("save").click();
  const fr = new FileReader(); fr.onload = function(){ const pre = document.createElement("pre"); pre.id = "outjson"; pre.textContent = fr.result; document.body.appendChild(pre); };
  fr.readAsText(__b);
}, 300);</script>""", encoding="utf-8")
        proc = subprocess.run([str(EDGE), "--headless", "--disable-gpu", "--virtual-time-budget=8000", "--dump-dom", probe.as_uri()],
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        dom = proc.stdout
        mm = re.search(r'<pre id="outjson">(.*?)</pre>', dom, re.S)
        out_json = json.loads(htmlmod_unescape(mm.group(1))) if mm else {}
        n_total = sum(len(p["reps"]) for p in data["players"])
        check("Edge: หน้าเว็บโหลดได้ แสดงการ์ดครั้งของผู้เล่นคนแรก + ความคืบหน้า 'ตอบแล้ว 2/N'", f"2/{n_total}" in dom and 'class="card' in dom, (proc.returncode, len(dom), dom[dom.find("id=\"cnt\""):][:60], dom[dom.find("<body"):][:40], dom.count("class=\"card"), n_total))
        big = max(range(len(data["players"])), key=lambda i: len(data["players"][i]["reps"]))
        big_key, big_first = data["players"][big]["key"], data["players"][big]["reps"][0]["rep_id"]
        lst = out_json.get("answers") or []
        k0 = next((i for i, x in enumerate(lst) if x["player_key"] == big_key and x["rep_id"] == big_first), 0)
        a0 = lst[k0] if lst else {}
        check("Edge: กดตอบ/ติ๊ก/เขียนเหตุผล/กดบันทึก → ได้ trainer_answers.json ถูกต้อง (ผิด+เข่าหุบ+ความเห็น, ครั้งที่ 2 ถูก, ที่เหลือ null)",
              a0.get("verdict") == "wrong" and a0.get("wrong_kinds") == ["knee"] and a0.get("comment") == "เข่าหุบชัด"
              and lst[k0 + 1]["verdict"] == "correct" and len(lst) == n_total
              and sum(1 for x in lst if x["verdict"] is None) == n_total - 2, a0)
        # ส่งไฟล์ที่ได้จากหน้าเว็บจริงเข้า compare ได้
        ap2 = tmp / "from_html.json"
        ap2.write_text(json.dumps(out_json, ensure_ascii=False), encoding="utf-8")
        rc, out, err = run_cli(["compare", "--answers", str(ap2), "--all", "--study-dir", str(study), "--out", str(tmp / "cmp2")])
        check("compare รับไฟล์ที่ได้จากหน้าเว็บจริง (ตอบไม่ครบก็ไม่พัง, บอกจำนวนที่ยังไม่ตอบ)", rc == 0 and "ยังไม่ได้ตอบ" in out, err[-100:])
        shot = tmp / "shot.png"
        subprocess.run([str(EDGE), "--headless", "--disable-gpu", "--window-size=900,1300", "--virtual-time-budget=6000", f"--screenshot={shot}", probe.as_uri()],
                       capture_output=True, timeout=120)
        check("Edge: ถ่าย screenshot หน้าเว็บได้", shot.is_file() and shot.stat().st_size > 5000, shot.stat().st_size if shot.is_file() else 0)
        keep = os.environ.get("FQ_SHOT_DIR")
        if keep and shot.is_file():
            import shutil
            Path(keep).mkdir(parents=True, exist_ok=True)
            shutil.copy2(shot, Path(keep) / "trainer_page.png")
    else:
        print("[SKIP] ไม่พบ Edge — ข้ามการทดสอบหน้า HTML ด้วยเบราว์เซอร์")

    # ---------- 6) ไม่แตะ clips\ ของผู้ใช้ ----------
    check("ไม่ลบ/แก้ clips\\ ของผู้ใช้ (รายการไฟล์ + md5 index.json เท่าเดิม)", clips_snapshot() == clips_before and md5_of(HERE / "clips" / "index.json") == idx_md5)
    tmp_ctx.cleanup()
    print("\nสรุป:", "ผ่านทั้งหมด" if not FAILS else f"ล้ม {len(FAILS)} ข้อ: {FAILS}")
    return 1 if FAILS else 0


def htmlmod_unescape(s: str) -> str:
    import html
    return html.unescape(s)


if __name__ == "__main__":
    sys.exit(main())
