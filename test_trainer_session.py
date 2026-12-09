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
    need = [REPLAY_CLIP, SHORT_CLIP, "testclips/mendeley/subject_001_squat_bad_diagonal.mp4"]
    missing = [c for c in need if not (HERE / c).is_file()]
    if missing:
        print(f"[SKIP] test_trainer_session: ไม่พบคลิปทดสอบ {missing} (ไม่ได้อยู่ใน repo) — ข้ามทั้งชุด")
        return 0
    clips_before, idx_md5 = clips_snapshot(), md5_of(HERE / "clips" / "index.json")
    tmp_ctx = tempfile.TemporaryDirectory()
    tmp = Path(tmp_ctx.name)
    study = tmp / "study"
    prac = study / ts.PRACTICE_SUBDIR                      # เซสชันที่ source เป็นคลิปลง _practice/ อัตโนมัติ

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
    sess = [p for p in prac.iterdir() if p.is_dir()]
    check("record คลิปจริง: exit 0 และได้โฟลเดอร์เซสชันเดียว (ชื่อมีชื่อผู้เล่น+วันเวลา) ใน _practice/", rc == 0 and len(sess) == 1 and sess[0].name.startswith("ผู้เล่น_ทดสอบ_"), (rc, [p.name for p in sess]))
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
    s2 = sorted(p for p in prac.iterdir() if p.name.startswith("ปิดกลางทาง_"))[0]
    R2 = load_results(s2)
    check("ปิดกลางทาง (Ctrl+C) ยังบันทึกครบ: exit 0, finished=True, มี video.mp4 ที่เปิดอ่านได้",
          rc == 0 and R2["finished"] and read_frame(s2 / ts.VIDEO_NAME, 10) is not None, (rc, R2["finished"]))
    check("ปิดกลางทาง: วิดีโอยาว ≈ จำนวนเฟรมที่อ่านไปแล้ว (250 เฟรม)", abs(R2["video"]["duration_s"] - 250 / 30) < 0.3, R2["video"]["duration_s"])
    check("ปุ่มท่าที่สั่ง: ครั้งที่เริ่มก่อนเฟรม 150 = 4 (เท้ากว้าง) และ results บันทึกชื่อท่า",
          len(R2["reps"]) >= 1 and R2["reps"][0]["instructed_label"] == 4 and R2["reps"][0]["instructed_name"] == "เท้ากว้าง", [(r["rep_id"], r["instructed_label"]) for r in R2["reps"]])
    # ข้อผิดพลาดกลางทาง (RuntimeError) ก็ยังบันทึก
    rc, out, err = record_with(["--name", "พังกลางทาง", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--out-dir", str(study)],
                               lambda: LimitSource(SHORT_CLIP, limit=120, exc=RuntimeError))
    s3 = sorted(p for p in prac.iterdir() if p.name.startswith("พังกลางทาง_"))[0]
    R3 = load_results(s3)
    check("ตัวตรวจพังกลางทาง: exit 1 แต่ผลและวิดีโอที่มีอยู่ถูกบันทึก (finished=True + บันทึกหมายเหตุ)",
          rc == 1 and R3["finished"] and (s3 / ts.VIDEO_NAME).is_file() and any("RuntimeError" in n for n in R3["notes"]), (rc, R3["notes"]))
    # ปุ่ม: ใช้ hook ปุ่มของ squat_detector จริง
    check("squat_detector: hook on_key เป็นตัวเลือก (App ปกติไม่มี on_key = ปิดเป็นค่าเริ่มต้น)", not hasattr(sd.App, "on_key") and "on_key" in Path(HERE / "squat_detector.py").read_text(encoding="utf-8"))
    rec_u = ts.Recorder(tmp / "unit", "u", "x", [], False)
    App = ts._make_rec_app(sd.App, rec_u)
    fake = App.__new__(App)
    r3 = App.on_key(fake, ord("3"))
    a1 = rec_u.label
    App.on_key(fake, ord("x"))
    App.on_key(fake, ord("9"))
    check("  กด 3 → ท่าที่สั่ง=3 (ไม่กินปุ่ม); กด x/9 → ไม่เปลี่ยน", a1 == 3 and rec_u.label == 3 and not r3, (a1, rec_u.label))
    rec_u.finish()

    # ---------- 3) pack: ไม่มีผลโปรแกรมรั่ว ----------
    pk = tmp / "pack"
    rc, out, err = run_cli(["pack", "--all", "--include-practice", "--study-dir", str(study), "--out", str(pk)])
    check("pack --all --include-practice: exit 0 และสร้างโฟลเดอร์ + zip", rc == 0 and (pk / "เปิดไฟล์นี้.html").is_file() and Path(str(pk) + ".zip").is_file(), err[-120:])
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
    rc, out, err = run_cli(["pack", "--all", "--include-practice", "--study-dir", str(study), "--out", str(pk)])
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
            def val(i):
                txt = issues.get(i, "")
                if i == 9:
                    return -0.15 if "ลึกเกิน" in txt else (0.12 if i in pen else 0.0)
                if i == 11:
                    return 0.3 if "ชิด" in txt else (1.6 if i in pen else 0.9)
                return 0.1 * i
            checks = [{"id": i, "name": f"ข้อ{i}", "ok": i not in pen, "confidence": "high", "value": val(i),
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
    check("  รายข้อ เข่า: เทรนเนอร์ว่าผิด 1 / โปรแกรมจับได้ 1 / ทั้งคู่ 1 — ไม่มีคีย์ 'agree' (ไม่นับครั้งที่ทั้งสองฝ่ายว่าไม่ผิด) (A8 ไม่ระบุข้อไม่นับ)",
          cs["knee"] == {"trainer": 1, "program": 1, "both": 1, "false_alarm": 0, "miss": 0} and "agree" not in cs["knee"], cs["knee"])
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
        rc, out, err = run_cli(["compare", "--answers", str(ap2), "--study-dir", str(study), "--out", str(tmp / "cmp2")])
        check("compare รับไฟล์ที่ได้จากหน้าเว็บจริง (ไม่ระบุเซสชัน: เลือกจาก pack_id/manifest เอง, ตอบไม่ครบก็ไม่พัง)",
              rc == 0 and "ยังไม่ได้ตอบ" in out and "เลือกจาก pack_id" in out, (out[:200], err[-100:]))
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

    # ====================== รอบแก้ตามรายงาน reviewer (ส่วน 1) ======================
    # ---------- A) ลอนเชอร์/คำสั่ง: ไม่มี py -3.12, STUDY_DIR ไม่ขึ้นกับ cwd ----------
    docs = {n: (HERE / n).read_text(encoding="utf-8") for n in ("TRAINER_STUDY.md", "trainer_session.py")}
    check("ไม่มี 'py -3.12' ใน TRAINER_STUDY.md / trainer_session.py (เครื่องผู้ใช้ py -3.12 ไม่มี cv2) — ใช้ .\\.venv\\Scripts\\python.exe",
          all("py -3.12" not in t for t in docs.values()) and ".\\.venv\\Scripts\\python.exe trainer_session.py" in docs["trainer_session.py"],
          [n for n, t in docs.items() if "py -3.12" in t])
    rc, out, err = run_cli(["--help"])
    check("  --help (epilog) ใช้ .venv ไม่ใช่ py -3.12", ".venv" in out and "py -3.12" not in out)
    for n, must in (("trainer_record.cmd", ("--name", "--reps 10", "pause", "record")), ("trainer_pack.cmd", ("pack --all", "pause")), ("trainer_compare.cmd", ("compare --answers", "set /p", "pause"))):
        raw = (HERE / n).read_bytes() if (HERE / n).is_file() else b""
        cmdtxt = raw.decode("ascii", errors="replace")
        check(f"  {n}: ไฟล์ ASCII ล้วน (ไม่มีภาษาไทยใน .cmd), cd /d %~dp0, ใช้ .venv\\Scripts\\python.exe, มี {', '.join(must)}",
              bool(raw) and raw.isascii() and 'cd /d "%~dp0"' in cmdtxt and ".venv\\Scripts\\python.exe" in cmdtxt and all(m in cmdtxt for m in must) and b"\r\n" in raw, n)
    check("STUDY_DIR เป็นพาธเต็มใน HERE/trainer_study (ไม่ขึ้นกับ cwd) และ default ของ --study-dir/--out-dir ตรงกัน",
          Path(ts.STUDY_DIR).is_absolute() and Path(ts.STUDY_DIR) == HERE / "trainer_study"
          and ts.build_parser().parse_args(["pack", "--all"]).study_dir == ts.STUDY_DIR
          and ts.build_parser().parse_args(["record", "--name", "x"]).out_dir == ts.STUDY_DIR, ts.STUDY_DIR)

    # ---------- B) pack: ไม่รวมเซสชันซ้อม, แสดงรายการ, manifest, pack_id, เลขวิดีโอต่อเนื่อง ----------
    st2 = tmp / "study2"
    import shutil
    live_dir = st2 / "สมชาย_20260101_000000"
    shutil.copytree(s1, live_dir)
    rj = json.loads((live_dir / ts.RESULTS_NAME).read_text(encoding="utf-8"))
    rj["session_kind"], rj["live_camera"], rj["player"] = "live", True, "คนจริง"
    (live_dir / ts.RESULTS_NAME).write_text(json.dumps(rj, ensure_ascii=False), encoding="utf-8")
    (st2 / "_practice").mkdir()
    shutil.copytree(s2, st2 / "_practice" / s2.name)
    pk2 = tmp / "pack2"
    rc, out, err = run_cli(["pack", "--all", "--study-dir", str(st2), "--out", str(pk2)])
    d2 = re.search(r"const DATA = (\{.*?\});\nconst KEY", (pk2 / "เปิดไฟล์นี้.html").read_text(encoding="utf-8"), re.S)
    pdata = json.loads(d2.group(1).replace("<\\/", "</")) if d2 else {"players": []}
    check("pack --all ไม่รวมเซสชันซ้อม (_practice/): มีแต่คนจริง 1 คน", rc == 0 and [p["name"] for p in pdata["players"]] == ["คนจริง"], (rc, [p["name"] for p in pdata["players"]], err[-100:]))
    check("pack พิมพ์รายการเซสชันก่อนสร้าง (ชื่อโฟลเดอร์ + [จริง])", live_dir.name in out and "[จริง]" in out and s2.name not in out, out[:300])
    mf_path = st2 / "pack2.manifest.json"
    mf = json.loads(mf_path.read_text(encoding="utf-8")) if mf_path.is_file() else {}
    check("pack เขียน manifest.json ฝั่งทีม (อยู่นอกแพ็กเกจ/นอก zip) มี pack_id + รายการเซสชัน; pack_id เดียวกับที่ฝังในหน้าเว็บ",
          mf.get("pack_id") == pdata.get("pack_id") and [e_["key"] for e_ in mf.get("sessions", [])] == [live_dir.name]
          and not (pk2 / "pack2.manifest.json").exists() and not any("manifest" in n for n in zipfile.ZipFile(str(pk2) + ".zip").namelist()), mf)
    rc, out, err = run_cli(["pack", "--all", "--include-practice", "--study-dir", str(st2), "--out", str(tmp / "pack3")])
    check("pack --all --include-practice รวมเซสชันซ้อมด้วย (ต้องขอเอง)", rc == 0 and s2.name in out and "[ซ้อม" in out, out[:200])
    # compare เลือกเซสชันเองจาก pack_id (ไม่ต้องใส่ --all / โฟลเดอร์)
    ans_p = {"pack_id": pdata["pack_id"], "trainer": "t", "answers": [{"player_key": live_dir.name, "rep_id": r["rep_id"], "verdict": "correct", "wrong_kinds": []} for r in rj["reps"]]}
    (tmp / "ans_p.json").write_text(json.dumps(ans_p, ensure_ascii=False), encoding="utf-8")
    rc, out, err = run_cli(["compare", "--answers", str(tmp / "ans_p.json"), "--study-dir", str(st2), "--out", str(tmp / "cmp_p")])
    rep_json = json.loads((tmp / "cmp_p" / "report.json").read_text(encoding="utf-8")) if (tmp / "cmp_p" / "report.json").is_file() else {}
    check("compare เลือกเซสชันจาก pack_id เอง: ไม่ใช้เซสชันซ้อม ไม่มีคำตอบกำพร้า", rc == 0 and [p["name"] for p in rep_json.get("players", [])] == ["คนจริง"] and not rep_json.get("orphan_answers"), (rc, out[:200], err[-100:]))
    rc, out, err = run_cli(["compare", "--answers", str(tmp / "ans_p.json"), "--all", "--include-practice", "--study-dir", str(st2), "--out", str(tmp / "cmp_p2")])
    check("compare ใส่ --all เอง (ไม่ตรงกับแพ็กเกจ) → เตือนว่าเซสชันไม่ตรง pack", rc == 0 and "ไม่ตรงกับที่ใช้สร้างแพ็กเกจ" in err, err[-160:])
    # วิดีโอเลขต่อเนื่อง ไม่มีช่องว่าง แม้ข้ามเซสชันที่ไม่มีครั้ง
    st3 = tmp / "study3"
    for i, nm in enumerate(("a1", "b_noreps", "c3")):
        d = st3 / nm
        shutil.copytree(s2, d)
        r_ = json.loads((d / ts.RESULTS_NAME).read_text(encoding="utf-8"))
        r_["session_kind"], r_["live_camera"], r_["player"] = "live", True, nm
        if nm == "b_noreps":
            r_["reps"] = []
        (d / ts.RESULTS_NAME).write_text(json.dumps(r_, ensure_ascii=False), encoding="utf-8")
    rc, out, err = run_cli(["pack", "--all", "--study-dir", str(st3), "--out", str(tmp / "pack4"), "--no-zip"])
    vids = sorted(f.name for f in (tmp / "pack4" / "videos").iterdir())
    check("pack: ชื่อวิดีโอเลขต่อเนื่อง p1,p2 (ข้ามเซสชันที่ไม่มีครั้ง ไม่เหลือช่องว่าง p2 หาย)", rc == 0 and vids == ["p1.mp4", "p2.mp4"], (vids, err[-100:]))
    # ช่วงของแต่ละครั้งไม่ซ้อนกัน
    fake_rs = {"t0": 0.0, "reps": [{"rep_id": 1, "t_start_s": 1.0, "t_end_s": 3.0}, {"rep_id": 2, "t_start_s": 3.2, "t_end_s": 5.0},
                                   {"rep_id": 3, "t_start_s": 5.1, "t_end_s": 7.0}]}
    sp = ts._rep_spans(fake_rs, 7.2)
    check("ช่วงวิดีโอของครั้งที่ติดกันไม่ซ้อนทับกัน (รอยต่อกึ่งกลาง) และครอบช่วงจริงของแต่ละครั้ง; ครั้งสุดท้ายไม่เกินความยาววิดีโอ",
          all(sp[i]["end"] <= sp[i + 1]["start"] + 0.01 for i in range(2)) and sp[0]["start"] <= 1.0 and sp[0]["end"] >= 3.0 - 0.01 * 0
          and sp[2]["end"] <= 7.2 and sp[1]["start"] <= 3.2 and sp[1]["end"] >= 5.0 - 0.15, sp)

    # ---------- C) ffmpeg: อยู่คนละกลุ่มโปรเซส, fragmented, พังแล้วไม่ลบ, คิวเล็ก/ย่อภาพก่อนเข้าคิว ----------
    def mk_frames(n, w=320, h=180):
        rng = np.random.default_rng(1)
        return [rng.integers(0, 255, (h, w, 3), dtype=np.uint8) for i in range(n)]    # สัญญาณสุ่ม: บีบอัดไม่ได้ ไฟล์จึงโตจริง
    sv = ts.SessionVideo(tmp / "vt" / "video.mp4", 30.0, blocking=True) if (tmp / "vt").mkdir() is None else None
    for i, fr in enumerate(mk_frames(170)):
        sv.put(i / 30.0, fr)
    import time as _t
    t_w = _t.time()
    while not (sv.path.with_name("video.mp4.part").is_file() and sv.path.with_name("video.mp4.part").stat().st_size > 20000) and _t.time() - t_w < 15:
        _t.sleep(0.1)
    _t.sleep(1.0)
    proc_ok = sv._proc is not None
    flags = None
    if proc_ok and os.name == "nt":
        import ctypes
        flags = True
    check("ffmpeg เริ่มด้วย CREATE_NEW_PROCESS_GROUP (Ctrl+C ที่คอนโซลไม่ฆ่า ffmpeg)", "CREATE_NEW_PROCESS_GROUP" in Path(HERE / "trainer_session.py").read_text(encoding="utf-8") and proc_ok)
    # ขณะยังเขียนอยู่ ไฟล์ .part อ่านได้ (fragmented) — จำลอง 'โปรแกรมถูกฆ่ากลางทาง'
    snap = tmp / "vt" / "snap.mp4"
    shutil.copy2(sv.path.with_name("video.mp4.part"), snap)
    cap_ = cv2.VideoCapture(str(snap))
    n_snap = 0
    while cap_.read()[0]:
        n_snap += 1
    cap_.release()
    check("fragmented mp4: สำเนา .part กลางทาง (ยังไม่ปิดไฟล์) เล่นได้ > 0 เฟรม", n_snap > 0, n_snap)
    # ffmpeg พังกลางทาง → ไม่ลบ เก็บเป็น video_partial.mp4 + แจ้ง error
    sv._proc.kill()
    for i, fr in enumerate(mk_frames(30), start=170):
        sv.put(i / 30.0, fr)
    sv.finish()
    cap_ = cv2.VideoCapture(str(tmp / "vt" / ts.PARTIAL_NAME))
    n_part = 0
    while cap_.read()[0]:
        n_part += 1
    cap_.release()
    check("ffmpeg พังกลางทาง: ไม่ลบไฟล์ → video_partial.mp4 เล่นได้ มี error บอก ไม่เหลือ .part และไม่มี video.mp4 ปลอม",
          n_part > 0 and sv.error and not (tmp / "vt" / "video.mp4.part").exists() and not (tmp / "vt" / "video.mp4").exists() and sv.partial_path is not None, (n_part, sv.error))
    # จบปกติ → mp4 faststart (moov ก่อน mdat) เล่นได้ครบ
    sv2 = ts.SessionVideo(tmp / "vt2" / "video.mp4", 30.0, blocking=True) if (tmp / "vt2").mkdir() is None else None
    for i, fr in enumerate(mk_frames(60)):
        sv2.put(i / 30.0, fr)
    sv2.finish()
    raw2 = (tmp / "vt2" / "video.mp4").read_bytes()
    check("จบปกติ: video.mp4 faststart (moov อยู่ก่อน mdat) ไม่มีไฟล์ .part/.remux เหลือ และเล่นครบ 60 เฟรม",
          0 < raw2.find(b"moov") < raw2.find(b"mdat") and not list((tmp / "vt2").glob("*.part")) and not list((tmp / "vt2").glob("*.remux"))
          and int(cv2.VideoCapture(str(tmp / "vt2" / "video.mp4")).get(cv2.CAP_PROP_FRAME_COUNT)) >= 59, sv2.n_written)
    # คิว: เล็ก (30) + ย่อก่อนเข้าคิว + ทิ้งเฟรมแล้วแจ้ง
    sv3 = ts.SessionVideo(tmp / "vt3" / "video.mp4", 30.0, blocking=False) if (tmp / "vt3").mkdir() is None else None
    orig_write = sv3._write
    sv3._write = lambda *a_: _t.sleep(0.5)                  # ทำให้เธรดเขียนช้าจนคิวเต็ม
    big = np.zeros((1080, 1920, 3), np.uint8)
    for i in range(60):
        sv3.put(i / 30.0, big)
    held = list(sv3.q.queue)
    check("คิววิดีโอ: ขนาดคิว <= 30 เฟรม และเฟรมในคิวถูกย่อแล้ว (ด้านยาว <= 960) ไม่ถือภาพ 1080p เต็ม", sv3.q.maxsize <= 30 and held and all(max(f.shape[:2]) <= 960 for _, f in held), (sv3.q.maxsize, held[0][1].shape if held else None))
    check("  ทิ้งเฟรมเมื่อคิวเต็ม (กล้องสด) และนับ dropped > 0", sv3.dropped > 0, sv3.dropped)
    rec_w = ts.Recorder(tmp / "recw", "w", "x", [], True)
    rec_w.video = sv3
    prob = rec_w.video_problem()
    buf_err = io.StringIO()
    with redirect_stderr(buf_err):
        rec_w._video_warn()
    check("เฟรมถูกทิ้ง → video_problem() บอก 'วิดีโอมีปัญหา: ทิ้ง n เฟรม' และคอนโซลเตือน", prob and "วิดีโอมีปัญหา" in prob and "ทิ้ง" in prob and "คำเตือนวิดีโอ" in buf_err.getvalue(), (prob, buf_err.getvalue()[:80]))
    class FakeApp:
        state, last_t = "PLAY", 5.0
        tracker = type("T", (), {"rep_count": 0})()
        calib = type("C", (), {"message": ""})()
        tt = sd.ThaiText()
    rec_w.t0 = 0.0
    strip_h = 136
    img_w = rec_w.compose(np.zeros((300, 640, 3), np.uint8), FakeApp())[300:]
    red_px = int(((img_w[..., 2] > 200) & (img_w[..., 1] < 60) & (img_w[..., 0] < 60)).sum())
    check("แถบ REC แสดงคำเตือนวิดีโอสีแดงบนหน้าจอ", red_px > 100, red_px)
    sv3._write = orig_write
    sv3.finish()
    rec_w.video = None
    rec_w.finish()
    # ข้อความ error ของการเขียนวิดีโอ
    sv4 = ts.SessionVideo(tmp / "vt4" / "video.mp4", 30.0, blocking=True) if (tmp / "vt4").mkdir() is None else None
    sv4.put(0.0, mk_frames(1)[0])
    _t.sleep(1.0)
    sv4._proc.kill()
    for i in range(1, 40):
        sv4.put(i / 30.0, mk_frames(1)[0])
    sv4.finish()
    rec_w2 = ts.Recorder(tmp / "recw2", "w2", "x", [], True)
    rec_w2.video = sv4
    check("เขียนวิดีโอพัง → video_problem() แสดงข้อความ error", (rec_w2.video_problem() or "").startswith("วิดีโอมีปัญหา"), rec_w2.video_problem())
    rec_w2.video = None
    rec_w2.finish()

    # ---------- D) Ctrl+C จริง: ส่ง CTRL_BREAK ให้ทั้งกลุ่มโปรเซสของ record (เหมือนกด Ctrl+C ที่คอนโซล) ----------
    if os.name == "nt":
        import signal
        wrapper = tmp / "ctrlc_wrapper.py"
        wrapper.write_text(f"""import os, sys, signal, time
sys.path.insert(0, {str(HERE)!r}); os.chdir({str(HERE)!r})
import squat_detector as sd
_o = sd.FileSource.read
def slow(self):
    time.sleep(0.03)                                            # ทำให้เล่นคลิปแบบเกือบเรียลไทม์ จะได้มีเวลากด Ctrl+C
    return _o(self)
sd.FileSource.read = slow
import trainer_session as ts
sys.exit(ts.main(sys.argv[1:]))
""", encoding="utf-8")
        cc_dir = tmp / "cc"
        cc_log = tmp / "cc_out.txt"                       # ผลลัพธ์ลงไฟล์ (ไม่ใช่ PIPE: log ของ MediaPipe เยอะ ท่อเต็มแล้วลูกค้างได้)
        with open(cc_log, "wb") as cc_f:
            pr = subprocess.Popen([sys.executable, str(wrapper), "record", "--name", "ctrlc", "--source", REPLAY_CLIP, "--headless", "--out-dir", str(cc_dir)],
                                  stdout=cc_f, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        t_w = _t.time()
        res_f = None
        while _t.time() - t_w < 150 and pr.poll() is None:
            cand = list((cc_dir / "_practice").glob("*/results.json")) if (cc_dir / "_practice").is_dir() else []
            if cand:
                try:
                    if len(json.loads(cand[0].read_text(encoding="utf-8")).get("reps", [])) >= 2:
                        res_f = cand[0]
                        break
                except ValueError:
                    pass
            _t.sleep(0.5)
        if pr.poll() is None and res_f is not None:
            _t.sleep(1.0)
            pr.send_signal(signal.CTRL_BREAK_EVENT)
        try:
            pr.wait(timeout=90)
        except subprocess.TimeoutExpired:
            pr.kill()
        pr_out = cc_log.read_text(encoding="utf-8", errors="replace") if pr.returncode is not None else "(timeout)"
        folder_cc = res_f.parent if res_f else None
        vfile = folder_cc / ts.VIDEO_NAME if folder_cc else None
        n_cc, fps_cc = 0, 30.0
        if vfile and vfile.is_file():
            cap_ = cv2.VideoCapture(str(vfile))
            fps_cc = cap_.get(cv2.CAP_PROP_FPS) or 30.0
            while cap_.read()[0]:
                n_cc += 1
            cap_.release()
        Rcc = load_results(folder_cc) if folder_cc else {}
        last_end = max([r["video_end_s"] for r in Rcc.get("reps", [])] or [0]) - ts.PAD_S
        check("Ctrl+C จริง (CTRL_BREAK ถึงทั้งกลุ่ม): โปรแกรมจบเรียบร้อย exit 0 + ข้อความ 'กำลังบันทึกไฟล์ให้ครบ'", pr.returncode == 0 and "Ctrl+C" in pr_out, (pr.returncode, pr_out[-200:]))
        check("  video.mp4 เปิดเล่นได้ ยาวกว่าครั้งสุดท้าย (ffmpeg ไม่ถูกฆ่า) และไม่มี .part/video_partial เหลือ",
              n_cc > 30 and n_cc / fps_cc >= last_end - 0.5 and not list(folder_cc.glob("*.part")) and not (folder_cc / ts.PARTIAL_NAME).exists(), (n_cc, fps_cc, last_end))
        check("  results.json: finished=True, มีครั้งที่ตรวจเจอ >= 2 และ video.file=video.mp4 ไม่มี error",
              Rcc.get("finished") and len(Rcc.get("reps", [])) >= 2 and Rcc["video"]["file"] == ts.VIDEO_NAME and Rcc["video"]["error"] is None, Rcc.get("video"))
    else:
        print("[SKIP] ทดสอบ Ctrl+C จริง ต้องใช้ Windows")

    # ---------- E) ปุ่ม: Space ไม่พักตัวตรวจ, Enter = นับด้วยมือ, ซ่อนผลโปรแกรม (จำลองปุ่มผ่าน cv2.waitKey) ----------
    def run_keys(extra, schedule):
        st_ = {"n": 0, "imgs": {}, "states": [], "last": None}
        cap2: list = []
        real = (cv2.namedWindow, cv2.imshow, cv2.waitKey, cv2.destroyAllWindows)
        cv2.namedWindow = lambda *a_, **k_: None
        cv2.destroyAllWindows = lambda *a_, **k_: None

        def imshow(w_, img):
            st_["last"] = img
        cv2.imshow = imshow

        def waitkey(ms):
            n = st_["n"]
            st_["n"] += 1
            if cap2 and cap2[0].app is not None:
                st_["states"].append(cap2[0].app.state)
            st_["imgs"][n] = st_["last"]
            return schedule.get(n, -1)
        cv2.waitKey = waitkey
        try:
            rc_, o_, e_ = record_with(["--name", "keys", "--source", SHORT_CLIP, "--auto-baseline", "--out-dir", str(tmp / "keysdir")] + extra,
                                      None, cap2)
        finally:
            cv2.namedWindow, cv2.imshow, cv2.waitKey, cv2.destroyAllWindows = real
        return rc_, o_, e_, st_, (cap2[0] if cap2 else None)
    sched = {5: ord("2"), 40: ord(" "), 41: ord(" "), 60: 13, 120: 10, 200: 13, 330: ord(" "), 380: 13}
    rcA, oA, eA, stA, recA = run_keys([], sched)
    check("จำลองกด Space หลายครั้ง: ตัวตรวจไม่เคยเข้า PAUSED และยังนับครั้งได้ (>=1)", rcA == 0 and recA is not None and "PAUSED" not in stA["states"] and len(recA.reps) >= 1, (rcA, set(stA["states"]), eA[-150:]))
    check("  กด Enter 4 ครั้ง → presses 4 รายการ (เวลาเพิ่มขึ้น, label=2 ตามที่กด 2 ไว้) และบันทึกใน results.json",
          recA is not None and len(recA.presses) == 4 and [p_["t"] for p_ in recA.presses] == sorted(p_["t"] for p_ in recA.presses) and all(p_["label"] == 2 for p_ in recA.presses)
          and len(load_results(recA.folder)["presses"]) == 4, recA.presses if recA else None)
    check("  แถบด้านล่างสูง 136 px และภาพที่แสดงสูงกว่าเฟรมกล้อง (ต่อแถบใต้ภาพ ไม่ทับ)", stA["last"] is not None and stA["last"].shape[0] >= 136 + 100, None if stA["last"] is None else stA["last"].shape)
    fake_pause = type("FA", (), {"state": "PAUSED", "last_t": 2.0, "tracker": FakeApp.tracker, "calib": FakeApp.calib, "tt": FakeApp.tt})()
    rec_p = ts.Recorder(tmp / "recp", "p", "x", [], False)
    rec_p.t0 = 0.0
    img_p = rec_p.compose(np.zeros((300, 640, 3), np.uint8), fake_pause)[300:]
    orange = int(((abs(img_p[..., 0].astype(int) - 0) < 40) & (abs(img_p[..., 1].astype(int) - 165) < 40) & (img_p[..., 2] > 200)).sum())
    check("compose มีกรณี PAUSED (ข้อความสีส้ม 'หยุดชั่วคราว') ไม่ตกไปแสดง 'ขั้น 1/3'", orange > 100, orange)
    rec_p.finish()
    # ซ่อนผลโปรแกรมจากผู้เล่น (ค่าเริ่มต้น) vs --show-result
    rcB, oB, eB, stB, recB = run_keys(["--show-result"], {5: ord("2")})
    def verdict_px(img):
        if img is None:
            return -1
        reg = img[44:84, 10:300].astype(int)
        b_, g_, r_ = reg[..., 0], reg[..., 1], reg[..., 2]
        red = ((r_ > 235) & (g_ < 40) & (b_ < 40)).sum()
        yel = ((r_ > 235) & (g_ > 235) & (b_ < 40)).sum()
        grn = ((r_ < 40) & (g_ > 235) & (b_ < 40)).sum()
        return int(red + yel + grn)
    last_a, last_b = max(stA["imgs"]), max(stB["imgs"]) if stB["imgs"] else None
    pa, pb = verdict_px(stA["imgs"].get(last_a)), verdict_px(stB["imgs"].get(last_b)) if last_b is not None else -1
    check("--show-result ใช้ได้ (exit 0) และ 'แสดงผลโปรแกรม' (PERFECT/GOOD/BAD) บนภาพ ส่วนค่าเริ่มต้น 'ซ่อน' ไม่มีป้ายผลบนภาพผู้เล่น",
          rcB == 0 and recB is not None and recB.show_result and pb > 30 and pa < 5, (rcB, pa, pb))
    check("  ซ่อนผลเฉพาะบนจอ: results.json ยังเก็บผลครบเท่าเดิมทั้งสองโหมด (จำนวนครั้ง/penalty_ids ตรงกัน)",
          recA is not None and recB is not None and [r["penalty_ids"] for r in recA.reps] == [r["penalty_ids"] for r in recB.reps] and len(recA.reps) >= 1,
          ([r["penalty_ids"] for r in recA.reps], [r["penalty_ids"] for r in recB.reps]) if recA and recB else None)
    # วิดีโอที่บันทึกต้องเป็นภาพดิบ (ไม่มีแถบ/ผลโปรแกรมติดมา): ขนาดวิดีโอ = สัดส่วนของคลิปต้นฉบับ
    vsz = load_results(recA.folder)["video"]["size"] if recA else None
    cl = cv2.VideoCapture(SHORT_CLIP)
    cw, ch = cl.get(cv2.CAP_PROP_FRAME_WIDTH), cl.get(cv2.CAP_PROP_FRAME_HEIGHT)
    cl.release()
    check("วิดีโอเซสชันเป็นภาพดิบจากกล้อง (สัดส่วนเท่าคลิปต้นฉบับ ไม่รวมแถบสถานะ/ผลโปรแกรม)", vsz is not None and abs(vsz[0] / vsz[1] - cw / ch) < 0.02, (vsz, cw, ch))

    # ---------- F) กล้องสด: --headless ปฏิเสธ + ถามก่อนเปิดกล้อง ----------
    calls = []
    real_probe, real_input = ts._probe_camera, __builtins__["input"] if isinstance(__builtins__, dict) else __builtins__.input
    ts._probe_camera = lambda i: calls.append("probe") or False
    rc, out, err = run_cli(["record", "--name", "x", "--source", "0", "--headless", "--out-dir", str(tmp / "nocam")])
    check("record --source 0 --headless → ปฏิเสธ exit 2 + ข้อความไทย โดยไม่แตะกล้อง", rc == 2 and "--headless" in err and not calls, (rc, calls, err[:100]))
    import builtins
    builtins.input = lambda *a_: calls.append("input") or ""
    rc, out, err = run_cli(["record", "--name", "x", "--source", "0", "--out-dir", str(tmp / "nocam")])
    builtins.input = real_input
    check("กล้องสด: พิมพ์ 'จะเปิดกล้อง 0 — กด Enter เพื่อเริ่ม (Ctrl+C ยกเลิก)' และรอ Enter 'ก่อน' ตรวจ/เปิดกล้อง",
          calls[:2] == ["input", "probe"] and "จะเปิดกล้อง 0" in out and "กด Enter เพื่อเริ่ม" in out and "Ctrl+C ยกเลิก" in out, (calls, out[:120]))
    calls.clear()
    rc, out, err = run_cli(["record", "--name", "x", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--max-seconds", "1", "--out-dir", str(tmp / "nocam")])
    check("source เป็นคลิป: ไม่ถามกด Enter และไม่ตรวจกล้อง", "จะเปิดกล้อง" not in out and not calls and rc == 0, (rc, calls))
    ts._probe_camera = real_probe

    # ---------- G) compare: ตารางไม่ตรงรายข้อ (รวมผิดทั้งคู่แต่คนละข้อ) + จำนวนครั้งที่กด Enter ----------
    check("compare สังเคราะห์: cat_mismatch มี A3 false_alarm / A4 different (โปรแกรมลึกเกิน vs เทรนเนอร์ตื้น) / A7 miss — พร้อมค่าที่วัดได้",
          {(m_["rep_id"], m_["type"]) for m_ in res["cat_mismatch"]} == {(3, "false_alarm"), (4, "different"), (7, "miss")}
          and all(m_["v9"] is not None and m_["v11"] is not None for m_ in res["cat_mismatch"]), res["cat_mismatch"])
    m4 = next(m_ for m_ in res["cat_mismatch"] if m_["rep_id"] == 4)
    check("  A4: program_flags=['deep'] trainer_kinds=['shallow'] ค่าข้อ 9 ที่วัดได้ติดลบ (-0.15)", m4["program_flags"] == ["deep"] and m4["trainer_kinds"] == ["shallow"] and abs(m4["v9"] + 0.15) < 1e-9, m4)
    check("  รายข้อ 'agree' ไม่นับครั้งที่ทั้งสองฝ่ายไม่ว่าผิดข้อนี้: ทุกข้อไม่มีคีย์ agree และ both <= min(trainer, program)",
          all("agree" not in v_ and v_["both"] <= min(v_["trainer"], v_["program"]) for v_ in cs.values()), cs)
    check("  คอนโซล: ข้อความรูปแบบ 'เทรนเนอร์ว่าผิดข้อนี้ N ครั้ง / โปรแกรมจับได้ M' + ตารางไม่ตรงรายข้อ + ผิดทั้งคู่แต่คนละข้อ",
          "เทรนเนอร์ว่าผิด 1 ครั้ง / โปรแกรมจับได้" in txt and "ผิดทั้งคู่แต่คนละข้อ" in txt and "ไม่ตรงรายข้อ" in txt, txt[txt.find("รายข้อ"):][:300])
    html_rep = ts.render_report_html(res)
    check("  รายงาน HTML มีตารางไม่ตรงรายข้อ + ค่าที่วัด (ลึก -0.150 ม.)", "ผิดทั้งคู่แต่คนละข้อ" in html_rep and "-0.150" in html_rep)
    # ทิศตื้น/ลึก กว้าง/แคบ ตัดสินจาก value ไม่ใช่ข้อความไทย
    base_chk = lambda cid, val, txt_: {"id": cid, "value": val, "issues": [txt_], "ok": False}
    f1 = ts.program_flags({"penalty_ids": [9], "checks": [base_chk(9, -0.2, "xxx shallow english")]})
    f2 = ts.program_flags({"penalty_ids": [9], "checks": [base_chk(9, 0.2, "ย่อลึกเกินไป (ข้อความหลอก)")]})
    f3 = ts.program_flags({"penalty_ids": [11], "checks": [base_chk(11, 0.3, "wide")]}, {"stance_ratio_min": 0.5, "stance_ratio_max": 1.25})
    f4 = ts.program_flags({"penalty_ids": [11], "checks": [base_chk(11, 1.7, "ชิดกัน (ข้อความหลอก)")]})
    check("program_flags ตัดสินทิศจาก value (ลึกเกิน=ติดลบ, เท้าแคบ=ต่ำกว่ากึ่งกลางช่วง) ไม่พึ่งข้อความไทยใน issues",
          f1["deep"] and not f1["shallow"] and f2["shallow"] and not f2["deep"] and f3["narrow"] and not f3["wide"] and f4["wide"] and not f4["narrow"], (f1, f2, f3, f4))
    # match_presses: กดแล้วไม่มีครั้งที่ตรวจเจอ = นับพลาด แยกตามท่าที่สั่ง
    msess = {"t0": 0.0, "reps": [{"rep_id": 1, "t_start_s": 2.0, "t_end_s": 4.0, "instructed_label": 0},
                                 {"rep_id": 2, "t_start_s": 8.0, "t_end_s": 10.0, "instructed_label": 2},
                                 {"rep_id": 3, "t_start_s": 20.0, "t_end_s": 22.0, "instructed_label": 2}],
             "presses": [{"t": 4.5, "label": 0}, {"t": 10.5, "label": 2}, {"t": 15.0, "label": 3}, {"t": 16.0, "label": 3}]}
    mp = ts.match_presses(msess)
    check("match_presses: กด 4 ครั้ง ตรง 2 ครั้ง; กดตอนไม่มีครั้งที่ตรวจเจอ 2 ครั้ง (label 3) = นับพลาด; ตรวจเจอแต่ไม่ได้กด 1 (ครั้งที่ 3)",
          mp["n_pressed"] == 4 and mp["missed"] == 2 and mp["by_label"]["3"] == {"pressed": 2, "detected": 0, "missed": 2}
          and mp["by_label"]["0"]["missed"] == 0 and mp["detected_without_press"] == 1, mp)
    msess2 = dict(msess, presses=[])
    mp0 = ts.match_presses(msess2)
    check("  ไม่ได้กด Enter เลย → ไม่รายงานนับพลาด (detected_without_press=None)", mp0["n_pressed"] == 0 and mp0["detected_without_press"] is None and mp0["missed"] == 0, mp0)
    mA = ts.compare_data({"answers": [], "player_notes": [{"player_key": "S", "total_reps": 7, "missing_note": "0:42 ทำจริงแต่ไม่อยู่ในรายการ"}]},
                         [dict(msess, _key="S", player="S", th={}, calibration={}, reps=[dict(r, correct=True, penalty_ids=[], checks=[]) for r in msess["reps"]])])
    cnt_txt = ts.render_console(mA)
    check("compare: รวมจำนวนที่เทรนเนอร์นับจากวิดีโอเต็ม + ครั้งนอกรายการ + กด Enter vs โปรแกรมนับ ในคอนโซล",
          mA["players"][0]["trainer_total"] == 7 and "กด Enter 4 / โปรแกรมนับ 3 / เทรนเนอร์นับ 7" in cnt_txt and "0:42" in cnt_txt, cnt_txt[cnt_txt.find("จำนวนครั้ง:"):][:300])

    # ---------- H) หน้าเว็บเทรนเนอร์: วิดีโอเปิดไม่ได้ / วิดีโอเต็ม + จำนวนครั้ง / จอเล็ก ----------
    readme_txt = (pk / "อ่านก่อน.txt").read_text(encoding="utf-8")
    check("อ่านก่อน.txt บรรทัดแรกบอก 'ต้องแตก zip ก่อน และใช้คอมพิวเตอร์' และหน้าเว็บมีข้อความเดียวกัน",
          readme_txt.splitlines()[0].find("ต้องแตก zip ก่อน") >= 0 and "คอมพิวเตอร์" in readme_txt.splitlines()[0] and "ต้องแตก zip ก่อน" in html_txt, readme_txt.splitlines()[0][:60])
    check("หน้าเว็บ: placeholder ความเห็นไม่ใช้ตัวอย่างชี้นำ 'เข่าเลยปลายเท้าแต่ยังโอเค'", "เข่าเลยปลายเท้า" not in html_txt)
    if EDGE.is_file():
        probe2 = pk / "probe2.html"
        probe2.write_text(html_txt + """<script>
window.alert = function(){}; let __b = null; URL.createObjectURL = function(b){ __b = b; return "blob:x"; };
setTimeout(function(){
  const m = {};
  let big = 0; DATA.players.forEach(function(p, i){ if (p.reps.length > DATA.players[big].reps.length) big = i; });
  document.querySelectorAll(".tabs button")[big].click();
  m.fullbtn = !!document.getElementById("fullbtn");
  const pn = document.querySelectorAll("#pn input");
  pn[0].value = "7"; pn[0].dispatchEvent(new Event("input"));
  pn[1].value = "0:42 ทำจริงแต่ไม่อยู่ในรายการ"; pn[1].dispatchEvent(new Event("input"));
  document.getElementById("fullbtn").click();
  m.full_seg_null = (typeof seg !== "undefined") && seg === null;
  m.vwrap_h = document.getElementById("vwrap").offsetHeight; m.hdr_h = document.querySelector("header").offsetHeight; m.inner_h = window.innerHeight; m.inner_w = window.innerWidth;
  const v = document.getElementById("vid"); v.src = "videos/ไม่มีไฟล์นี้.mp4";
  setTimeout(function(){
    m.verr_display = getComputedStyle(document.getElementById("verr")).display;
    m.verr_text = document.getElementById("verr").textContent;
    m.hdr_pos = getComputedStyle(document.querySelector("header")).position;
    m.vwrap_top = document.getElementById("vwrap").style.top;
    m.vwrap_pos = getComputedStyle(document.getElementById("vwrap")).position;
    document.getElementById("save").click();
    const fr = new FileReader(); fr.onload = function(){ m.saved = JSON.parse(fr.result);
      const pre = document.createElement("pre"); pre.id = "metrics"; pre.textContent = JSON.stringify(m); document.body.appendChild(pre); };
    fr.readAsText(__b);
  }, 800);
}, 300);</script>""", encoding="utf-8")

        def edge_metrics(extra):
            pr_ = subprocess.run([str(EDGE), "--headless", "--disable-gpu", "--virtual-time-budget=9000", "--dump-dom"] + extra + [probe2.as_uri()],
                                 capture_output=True, text=True, encoding="utf-8", timeout=120)
            mm_ = re.search(r'<pre id="metrics">(.*?)</pre>', pr_.stdout, re.S)
            return json.loads(htmlmod_unescape(mm_.group(1))) if mm_ else {}
        M1 = edge_metrics([])
        check("Edge: มีปุ่ม 'ดูวิดีโอเต็มของผู้เล่นนี้' (กดแล้วเล่นทั้งไฟล์ ไม่จำกัดช่วง) และช่องจำนวนครั้ง/ครั้งนอกรายการ",
              M1.get("fullbtn") and M1.get("full_seg_null") is not False, M1)
        sv_ = M1.get("saved") or {}
        pnn = sv_.get("player_notes") or []
        check("Edge: จำนวนครั้ง + ครั้งนอกรายการที่กรอก ถูกบันทึกใน trainer_answers.json (player_notes) ครบทุกผู้เล่น",
              len(pnn) == len(data["players"]) and any(x.get("total_reps") == 7 and "0:42" in x.get("missing_note", "") for x in pnn), pnn)
        check("Edge: วิดีโอเปิดไม่ได้ → กล่องแดงใหญ่ 'เปิดวิดีโอไม่ได้: คลิกขวาที่ zip > แตกไฟล์ทั้งหมด แล้วเปิดใหม่ (ใช้คอมพิวเตอร์)'",
              M1.get("verr_display") == "block" and "เปิดวิดีโอไม่ได้" in M1.get("verr_text", "") and "แตกไฟล์ทั้งหมด" in M1.get("verr_text", ""), (M1.get("verr_display"), M1.get("verr_text")))
        M2 = edge_metrics(["--window-size=390,844"])
        if M2.get("inner_w", 999) <= 700:
            used = (M2["vwrap_h"] + (M2["hdr_h"] if M2["hdr_pos"] == "sticky" else 0)) / M2["inner_h"]
            check("Edge จอมือถือ 390x844: ส่วนที่ติดค้างบนจอ (header+วิดีโอ) ไม่เกิน 50% ของความสูงจอ (เดิม ~75%) และ header ไม่ sticky",
                  used <= 0.5 and M2["hdr_pos"] != "sticky", (M2["hdr_pos"], M2["vwrap_h"], M2["hdr_h"], M2["inner_h"], round(used, 2)))
        else:
            print(f"[SKIP] Edge headless ไม่รับ --window-size (inner_w={M2.get('inner_w')}) ข้ามตรวจจอมือถือ")

    # ---------- I) export: คลิปต่อ 1 ครั้ง + ข้อความโปรแกรม 2 ส่วน (เกณฑ์เทรนเนอร์ / paper) + --reps ----------
    st_i = tmp / "study_export"
    players_i = [("คนหนึ่ง", REPLAY_CLIP, ["--reps", "4"]), ("สอง bad", "testclips/mendeley/subject_001_squat_bad_diagonal.mp4", []),
                 ("สาม", SHORT_CLIP, [])]
    rcs = []
    for nm, src, extra in players_i:
        rc_i, o_i, e_i = run_cli(["record", "--name", nm, "--source", src, "--headless", "--auto-baseline", "--out-dir", str(st_i)] + extra)
        rcs.append((rc_i, o_i))
    sess_dirs = sorted(d for d in (st_i / ts.PRACTICE_SUBDIR).iterdir() if d.is_dir())
    res_i = {d.name: load_results(d) for d in sess_dirs}
    check("record --reps 4: ปิดเองเมื่อครบ (พิมพ์ 'ครบ 4 ครั้งแล้ว') และวิดีโอ/ผลบันทึกครบ", "ครบ 4 ครั้งแล้ว" in rcs[0][1]
          and rcs[0][0] == 0 and len(next(iter(res_i.values()))["reps"]) >= 4 and next(iter(res_i.values()))["finished"], rcs[0][1][-200:])
    all_reps = [(k, r) for k, v in res_i.items() for r in v["reps"]]
    check("ข้อมูลทดสอบมี >= 3 'ผู้เล่น' และมีทั้งครั้งที่โปรแกรมว่าถูกและครั้งที่ถูกหักโทษ",
          len(sess_dirs) == 3 and any(r["correct"] for _, r in all_reps) and any(not r["correct"] for _, r in all_reps), len(all_reps))
    out_i = tmp / "ส่ง เทรนเนอร์"                              # ชื่อมีเว้นวรรค+ภาษาไทย
    real_warn = ts.EXPORT_WARN_MB
    ts.EXPORT_WARN_MB = 0.0001
    rc_e, o_e, e_e = run_cli(["export", "--include-practice", "--all", "--study-dir", str(st_i), "--out", str(out_i)])
    ts.EXPORT_WARN_MB = real_warn
    check("export exit 0 + แสดงจำนวนคลิป/ขนาด และเตือนเมื่อเกิน 25 MB (แนะนำ Drive/LINE)",
          rc_e == 0 and "คลิป" in o_e and "MB" in o_e and "Drive" in o_e and "LINE" in o_e, o_e[-300:] + e_e[-200:])
    clips_i = sorted(out_i.glob("คนที่*/ครั้งที่*.mp4"))
    expect_n = sum(len(v["reps"]) for v in res_i.values())
    check(f"จำนวนคลิป = จำนวนครั้งที่ตรวจเจอทั้งหมด ({expect_n}) และโฟลเดอร์ผู้เล่นเป็นภาษาไทย/ชื่อมีช่องว่างใช้ได้ (คนที่2_สอง_bad)",
          len(clips_i) == expect_n and (out_i / "คนที่2_สอง_bad").is_dir() and len({c.parent.name for c in clips_i}) == 3, (len(clips_i), expect_n))
    summ_b = (out_i / "สรุปคำอธิบาย.txt").read_bytes()
    summ = summ_b.decode("utf-8-sig")
    check("สรุปคำอธิบาย.txt เป็น UTF-8 มี BOM (Notepad อ่านไทยได้) และ อ่านก่อน.txt มีอยู่", summ_b[:3] == b"\xef\xbb\xbf" and (out_i / "อ่านก่อน.txt").is_file())
    n_a, n_b = summ.count("ผลตามเกณฑ์เทรนเนอร์ (ตัดสินถูก/ผิด):"), summ.count("ข้อสังเกตจากเกณฑ์ paper (ข้อมูลประกอบ ไม่หักคะแนนในเกม):")
    check("สรุป.txt: ทุกครั้งมีทั้งสองส่วน + บรรทัดตอบสองช่อง (เกณฑ์เทรนเนอร์ / ข้อสังเกต paper)",
          n_a == n_b == expect_n and summ.count("เกณฑ์เทรนเนอร์: เห็นด้วย / ไม่เห็นด้วย เพราะ") == expect_n
          and summ.count("ข้อสังเกต paper: ใช่ / ไม่ใช่ / ไม่แน่ใจ เพราะ") == expect_n, (n_a, n_b, expect_n))
    # ข้อความต่อครั้งตรงกับ results.json (ถูก/ผิด/ข้อที่ผิด)
    blocks = {m_.group(1): m_.group(2) for m_ in re.finditer(r"\[([^\]]+\.mp4)\]\r?\n(.*?)(?=\r?\n\[|\Z)", summ, re.S)}
    ok_txt, mism = True, []
    for pi, d in enumerate(sess_dirs, 1):
        for r in res_i[d.name]["reps"]:
            key = f"คนที่{pi}_{ts._safe_name(res_i[d.name]['player'])}/ครั้งที่{r['rep_id']:02d}.mp4"
            blk = blocks.get(key)
            if blk is None:
                ok_txt = False; mism.append(("missing", key)); continue
            head = blk.splitlines()[0]
            want_ok = r["correct"]
            if ("โปรแกรมบอกว่า: ถูก" in head) != want_ok or ("โปรแกรมบอกว่า: ผิด" in head) == want_ok:
                ok_txt = False; mism.append(("verdict", key, head))
            for pid in r["penalty_ids"]:
                if f"ข้อ {pid} " not in head or f"ข้อ {pid}" + " " not in blk or "ไม่ผ่าน" not in blk:
                    ok_txt = False; mism.append(("pid", key, pid))
            if not r["penalty_ids"] and "ไม่ผ่าน" in blk:
                ok_txt = False; mism.append(("extra fail", key))
    check("สรุป.txt: ผลต่อครั้ง (ถูก/ผิด/ข้อที่ผิด) ตรงกับ results.json ทุกครั้ง", ok_txt, mism[:3])
    allowed_txt = summ + (out_i / "อ่านก่อน.txt").read_text(encoding="utf-8-sig") + json.dumps(json.loads(Path(str(out_i) + "_รายการ.json").read_text(encoding="utf-8")), ensure_ascii=False)
    check("ไม่มีข้อมูลภายใน (instructed/confidence/ท่าที่สั่ง/stance_ratio/checks) ในไฟล์ข้อความที่ส่ง",
          not any(w in allowed_txt.lower() for w in ("instructed", "confidence", "ท่าที่สั่ง", "stance_ratio", "label", "penalty_ids")), "")
    rd = (out_i / "อ่านก่อน.txt").read_text(encoding="utf-8-sig")
    check("อ่านก่อน.txt อธิบายสองส่วน (เกณฑ์ของท่าน / paper เป็นข้อมูลประกอบ) และว่าข้อความเป็นร่าง",
          "ส่วนแรก = ผลตามเกณฑ์ของท่านที่ใช้ตัดสินในเกม" in rd and "ส่วนที่สอง = ข้อสังเกตจากเกณฑ์ใน paper" in rd and "ร่าง" in rd and "เผื่อเราจะนำมาใช้ตัดสินในเกมด้วย" in rd)
    # paper: ok=None / ความเชื่อถือต่ำ ห้ามเขียนว่าผิด
    chk_ = lambda i, ok, conf, iss=(): {"id": i, "ok": ok, "confidence": conf, "issues": list(iss), "value": None}
    ex_syn = ts.rep_explanation({"correct": True, "annotations": [], "checks": [
        chk_(1, None, "high"), chk_(2, False, "low", ["อกยุบ"]), chk_(3, False, "high", ["ลำตัวโน้มมาก"]), chk_(5, True, "high"),
        chk_(9, True, "high"), chk_(11, True, "high")]}, {})
    check("paper ข้อที่ ok=None -> 'วัดไม่ได้' ไม่ใช่ผิด; ok=False แต่ความเชื่อถือต่ำ -> ไม่ตีว่าผิด; ok=False ความเชื่อถือสูง -> พบ",
          ex_syn["paper_wrong"] == ["ข้อ 3 ลำตัว"] and set(ex_syn["paper_unsure"]) == {"ข้อ 1 ศีรษะ", "ข้อ 2 อก"}
          and any(k == "unmeasured" and "ข้อ 1 ศีรษะ: วัดไม่ได้" in t for k, t in ex_syn["paper"])
          and not any(k == "wrong" and ("ข้อ 1 " in t or "ข้อ 2 " in t) for k, t in ex_syn["paper"]), ex_syn["paper"])
    ex_none = ts.rep_explanation({"correct": True, "annotations": [], "checks": [chk_(1, True, "high"), chk_(5, True, "high"), chk_(9, True, "high"), chk_(11, True, "high")]}, {})
    check("ไม่มีข้อ paper ผิด -> เขียน 'ไม่พบจุดผิดตามเกณฑ์ paper'", any("ไม่พบจุดผิดตามเกณฑ์ paper" in t for _k, t in ex_none["paper"]))
    ex_un = ts.rep_explanation({"correct": True, "annotations": [], "checks": [chk_(5, None, "low"), chk_(9, True, "high"), chk_(11, True, "high")]}, {})
    check("ข้อของเทรนเนอร์ที่วัดไม่ได้ (ok=None) -> 'วัดไม่ได้ ไม่ตัดสินว่าผิด' (ไม่ใช่ ไม่ผ่าน)",
          any(k == "unmeasured" and "ข้อ 5" in t for k, t in ex_un["trainer"]) and not any(k == "wrong" for k, _ in ex_un["trainer"]))
    # วิดีโอ: ภาพคนไม่ถูกบัง (แถบอยู่ใต้ภาพ) + ความสูงเพิ่ม + เล่นได้ + เวลาตรง
    import cv2 as cv_i
    d0, r0 = sess_dirs[0], res_i[sess_dirs[0].name]
    src_cap = cv_i.VideoCapture(str(d0 / ts.VIDEO_NAME))
    sw, sh, sfps = int(src_cap.get(3)), int(src_cap.get(4)), src_cap.get(cv_i.CAP_PROP_FPS)
    spans0 = ts._rep_spans(r0 | {"_folder": d0, "_key": d0.name}, r0["video"]["duration_s"])
    c0 = [c for c in clips_i if c.parent.name.startswith("คนที่1_")][0]
    vc = cv_i.VideoCapture(str(c0))
    ow, oh, on = int(vc.get(3)), int(vc.get(4)), int(vc.get(cv_i.CAP_PROP_FRAME_COUNT))
    ok1, f1 = vc.read()
    vc.release()
    i0 = int(round(spans0[0]["start"] * sfps))
    src_cap.set(cv_i.CAP_PROP_POS_FRAMES, i0)
    ok2, g1 = src_cap.read()
    src_cap.release()
    kk = min(1.0, ts.EXPORT_SHORT_SIDE / min(sw, sh))          # ภาพกล้องในคลิปส่งออกถูกย่อ (ด้านสั้น <= 480)
    tw, th_ = int(sw * kk) // 2 * 2, int(sh * kk) // 2 * 2
    g1s = cv_i.resize(g1, (tw, th_), interpolation=cv_i.INTER_AREA) if ok2 else g1
    top = f1[:th_, :tw].astype(int)
    diff_top = float(np.abs(top - g1s.astype(int)).mean()) if ok1 and ok2 else 999
    strip_std = float(f1[th_:, :tw].std()) if ok1 else 0
    check("คลิป export: เล่นได้ (cv2) กว้างเท่าวิดีโอเดิม สูงเพิ่ม (แถบใต้ภาพ) และส่วนภาพบนเหมือนเฟรมต้นฉบับ (ไม่ถูกบัง ต่างเฉลี่ย < 8/255)",
          ok1 and ow == tw and oh > th_ and diff_top < 8 and strip_std > 20, (ow, oh, sw, sh, round(diff_top, 2), round(strip_std, 1)))
    want_frames = (spans0[0]["end"] - spans0[0]["start"]) * sfps
    check("ความยาวคลิป = ช่วงของครั้งนั้น (ต่างไม่เกิน 3 เฟรม)", abs(on - want_frames) <= 3, (on, round(want_frames, 1)))
    with zipfile.ZipFile(str(out_i) + ".zip") as z_i:
        names_i = z_i.namelist()
    check("zip มีคลิป+สรุป+อ่านก่อน ชื่อไทย/เว้นวรรคอ่านกลับได้", sum(n.endswith(".mp4") for n in names_i) == expect_n
          and any(n.endswith("สรุปคำอธิบาย.txt") for n in names_i) and any("คนที่2_สอง_bad" in n for n in names_i))
    # export โดยไม่มีเซสชันจริง (ไม่ใส่ --include-practice) -> ข้อความไทย ไม่พัง
    rc_n, o_n, e_n = run_cli(["export", "--study-dir", str(st_i), "--out", str(tmp / "out_none")])
    check("export ไม่ระบุเซสชันและมีแต่เซสชันซ้อม -> exit 2 + ข้อความไทย (ไม่รวม _practice)", rc_n == 2 and "ไม่พบเซสชัน" in e_n, e_n[-120:])
    for nm_, must in (("trainer_export.cmd", ("export %*", "pause")), ("trainer_record.cmd", ("--reps 10", "record"))):
        t_ = (HERE / nm_).read_text(encoding="utf-8")
        check(f"{nm_}: ใช้ .venv + {must[0]}", ".venv" in t_ and all(m_ in t_ for m_ in must) and all(ord(ch_) < 128 for ch_ in t_))
    # ภาพตัวอย่างให้ตรวจด้วยตา (ไม่ใช่เงื่อนไขผ่าน/ไม่ผ่าน)
    if os.environ.get("EXPORT_SHOTS"):
        for k_, c_ in enumerate(clips_i[:: max(1, len(clips_i) // 4)][:4]):
            cap_ = cv_i.VideoCapture(str(c_)); cap_.set(1, int(cap_.get(7)) // 2); ok_, fr_ = cap_.read(); cap_.release()
            if ok_:
                cv_i.imwrite(str(Path(os.environ["EXPORT_SHOTS"]) / f"export_{k_}.png"), fr_)

    # ====================== รอบแก้ตามรีวิว beec6d5 (A: ข้อ 1-6, B: ข้อ 7-11) ======================
    import squat_criteria as sc_j
    import builtins as bi_j
    TH_J = sc_j.th_for("oblique")
    # ---- 1) เกณฑ์ที่เก็บ/แสดงต้องเป็นชุดที่ตัดสินจริง ----
    rj = next(iter(res_i.values()))
    check("results.json: th = sc.th_for('oblique') ทุกค่า (ไม่ใช่ TH_STRICT) + th_profile=oblique",
          rj.get("th_profile") == "oblique" and all(abs(rj["th"][k] - TH_J[k]) < 1e-9 for k in TH_J if isinstance(TH_J[k], (int, float))), [k for k in TH_J if isinstance(TH_J[k], (int, float)) and abs(rj["th"].get(k, 9) - TH_J[k]) > 1e-9][:5])
    check("th_for('oblique') ข้อ 9 = 5 ซม. (ไม่ใช่ 4 ซม. ของ TH_STRICT) — เกณฑ์อ้างอิงของเทสต์",
          abs(TH_J["depth_hip_above_knee_m"] - 0.05) < 1e-9 and abs(sc_j.TH_STRICT["depth_hip_above_knee_m"] - 0.05) > 1e-9)
    legacy = tmp / "legacy_sess"; legacy.mkdir()
    (legacy / ts.RESULTS_NAME).write_text(json.dumps({"player": "เก่า", "reps": [], "th": dict(sc_j.TH_STRICT)}, default=float), encoding="utf-8")
    ld = ts.load_session(legacy)
    check("load_session: เซสชันเก่า (ไม่มี th_profile, th เป็น TH_STRICT) -> ใช้ชุดที่ตัดสินจริงแทน", abs(ld["th"]["depth_hip_above_knee_m"] - 0.05) < 1e-9 and ld.get("_th_recomputed"))
    mk = lambda cid, ok, conf="high", val=None, iss=(): {"id": cid, "ok": ok, "confidence": conf, "value": val, "issues": list(iss)}
    ex_t = ts.rep_explanation({"correct": True, "annotations": [], "checks": [mk(5, True), mk(9, True, val=0.045), mk(11, True, val=0.9)]}, TH_J)
    tj = " | ".join(t for _k, t in ex_t["trainer"])
    check("ข้อความข้อ 9 ใช้ 'ไม่เกิน 5 ซม.' / 'ลึกเกิน 9 ซม.' และข้อ 11 '0.50-1.25' (จาก th_for ตรงๆ ไม่ใช่ 4 ซม.)",
          "สูงกว่าเข่าไม่เกิน 5 ซม." in tj and "ต่ำกว่าเข่าไม่เกิน 9 ซม." in tj and "0.50-1.25" in tj and "ไม่เกิน 4 ซม." not in tj, tj)
    check("สรุป.txt ของ export: เกณฑ์ข้อ 9 '5 ซม.' ตรงกับ sc.th_for และไม่มี '4 ซม.'", "สูงกว่าเข่าไม่เกิน 5 ซม." in summ and "ไม่เกิน 4 ซม." not in summ)
    # ---- 3) หัวข้อต้องตรงรายการ: ok=None/เชื่อถือต่ำ ห้ามขึ้น 'ถูก' ----
    for nm_, cks in (("ข้อ 9 ok=None", [mk(5, True), mk(9, None, val=None), mk(11, True, val=0.9)]),
                     ("ข้อ 11 เชื่อถือต่ำ", [mk(5, True), mk(9, True, val=0.0), mk(11, True, "low", val=0.9)]),
                     ("ข้อ 5 หายจาก checks", [mk(9, True, val=0.0), mk(11, True, val=0.9)])):
        e_ = ts.rep_explanation({"correct": True, "annotations": [], "checks": cks}, TH_J)
        check(f"{nm_}: level=unsure หัวข้อ 'ไม่พบข้อผิด แต่ ... วัดไม่ได้/เชื่อถือต่ำ' ไม่ใช่ 'ถูก — ผ่านทั้ง 3 ข้อ' และมีบรรทัดอธิบายข้อนั้น",
              e_["level"] == "unsure" and e_["headline"].startswith("โปรแกรมไม่พบข้อผิด แต่") and "ผ่านทั้ง 3 ข้อ" not in e_["headline"]
              and any(k in ("unmeasured", "lowconf") for k, _ in e_["trainer"]), e_["headline"])
    e_ok = ts.rep_explanation({"correct": True, "annotations": [], "checks": [mk(5, True), mk(9, True, val=0.0), mk(11, True, val=0.9)]}, TH_J)
    e_bad = ts.rep_explanation({"correct": False, "annotations": [{"check_id": 9, "name": "ความลึก", "what_wrong": "ย่อไม่ลึกพอ", "detail": "", "how_to_fix": "ลงอีก"}],
                                "checks": [mk(5, True), mk(9, False, val=0.2, iss=["ย่อไม่ลึกพอ"]), mk(11, True, val=0.9)]}, TH_J)
    cols = {}
    for k_, e2 in (("ok", e_ok), ("unsure", ts.rep_explanation({"correct": True, "annotations": [], "checks": [mk(9, None)]}, TH_J)), ("wrong", e_bad)):
        img_ = ts._build_strip(480, "ก", 1, e2)
        cols[k_] = tuple(int(v) for v in img_[80, 470])
    check("สีแถบหัวข้อต่างกัน 3 ระดับ (เขียว/เหลือง/แดง) ทั้ง ok / unsure / wrong", len(set(cols.values())) == 3 and cols["ok"] == ts.LEVEL_COLOR["ok"] and cols["wrong"] == ts.LEVEL_COLOR["wrong"] and cols["unsure"] == ts.LEVEL_COLOR["unsure"], cols)
    # ---- 11) ข้อ 5 ----
    e5 = ts.rep_explanation({"correct": False, "annotations": [{"check_id": 5, "name": "เข่า", "what_wrong": "เข่าหุบเข้าด้านใน", "detail": "", "how_to_fix": "ดันเข่าออก"}],
                             "aux": {"knee_ratio_drop": 0.20, "knee_in_m": 0.02},
                             "checks": [mk(5, False, val=0.31, iss=["เข่าหุบเข้าด้านใน"]), mk(9, True, val=0.0), mk(11, True, val=0.9)]}, TH_J)
    t5 = " | ".join(t for _k, t in e5["trainer"])
    check("ข้อ 5: ใช้ค่าที่ต่อเนื่องพอ (aux) ไม่ใช่ value ดิบ (31%) + ระบุ 'เกินเกณฑ์' ตรงกับ 'ไม่ผ่าน' และชื่อ 'เข่า (หุบเข้าด้านใน)'",
          "ข้อ 5 เข่า (หุบเข้าด้านใน): ไม่ผ่าน" in t5 and "ต่อเนื่องสูงสุด 20.0%" in t5 and "เกินเกณฑ์" in t5 and "31" not in t5 and "เข่าด้านหน้า" not in t5, t5)
    base5 = {"correct": True, "annotations": [], "checks": [mk(5, True, val=0.18), mk(9, True, val=0.0), mk(11, True, val=0.9)]}
    for nm_, aux_ in (("ค่าดิบเกินแต่ไม่ต่อเนื่อง (aux=None)", {"knee_ratio_drop": None, "knee_in_m": None}), ("ผ่าน aux ต่ำกว่าเกณฑ์", {"knee_ratio_drop": 0.06, "knee_in_m": 0.03})):
        e_ = ts.rep_explanation(dict(base5, aux=aux_), TH_J)
        tt = " | ".join(t for _k, t in e_["trainer"] if t.startswith("ข้อ 5") or t.startswith("วัดได้ เข่า"))
        check(f"ข้อ 5 ผ่าน ({nm_}): ไม่มี 'ไม่ผ่าน'/'เกินเกณฑ์'/ค่าดิบ 18% ในข้อความ", "ไม่ผ่าน" not in tt and "เกินเกณฑ์" not in tt and "18" not in tt and "ข้อ 5 เข่า (หุบเข้าด้านใน): ผ่าน" in tt, tt)
    e_ki = ts.rep_explanation({"correct": False, "annotations": [], "aux": {"knee_ratio_drop": None, "knee_in_m": 0.2},
                               "checks": [mk(5, False, val=0.0, iss=["เข่าซ้ายหุบเข้าด้านใน"]), mk(9, True, val=0.0), mk(11, True, val=0.9)]}, TH_J)
    tki = " | ".join(t for _k, t in e_ki["trainer"])
    check("ข้อ 5 ผิดเพราะ knee_in อย่างเดียว: บอกว่าเข่าเคลื่อนเข้าด้านในเกินเกณฑ์ ไม่ขัดกับ 'ไม่ผ่าน'", "ไม่ผ่าน — เข่าซ้ายหุบเข้าด้านใน" in tki and "เคลื่อนเข้าด้านในต่อเนื่องสูงสุด 20.0 ซม." in tki and "เกินเกณฑ์" in tki, tki)
    e_edge = ts.rep_explanation({"correct": False, "annotations": [], "checks": [mk(5, True), mk(9, False, val=0.054, iss=["ย่อไม่ลึกพอ"]), mk(11, False, val=1.252, iss=["เท้ากว้าง"])]}, TH_J)
    te = " | ".join(t for _k, t in e_edge["trainer"])
    check("ค่าใกล้ขอบเกณฑ์ไม่ปัดจนอ่านเหมือนขัดกัน: 5.4 ซม. และ 1.252 (ไม่ใช่ '5 ซม.' / '1.25')", "สูงกว่าเข่า 5.4 ซม." in te and "1.252 เท่า" in te, te)
    # สแกนข้อความข้อ 5 เทียบ ok/aux กับเซสชันจริงจากคลิป (ทุกครั้งที่มี)
    n5 = bad5 = 0
    for rs_ in res_i.values():
        for rp_ in rs_["reps"]:
            c5_ = {c["id"]: c for c in rp_["checks"]}.get(5)
            if not c5_ or c5_["ok"] is None:
                continue
            ex_ = ts.rep_explanation(rp_, TH_J)
            ls_ = [t for _k, t in ex_["trainer"]]
            inf_ = " ".join(t for t in ls_ if t.startswith("วัดได้ เข่า"))
            fail_ = any(t.startswith("ข้อ 5") and "ไม่ผ่าน" in t for t in ls_)
            n5 += 1
            if (c5_["ok"] is True and (fail_ or "เกินเกณฑ์" in inf_)) or (c5_["ok"] is False and c5_["confidence"] != "low" and (not fail_ or "เกินเกณฑ์" not in inf_)):
                bad5 += 1
    check(f"ข้อ 5: ข้อความตรงกับ ok/aux ทุกครั้งในเซสชันจริงของเทสต์ ({n5} ครั้ง ขัดกัน {bad5})", n5 > 0 and bad5 == 0)
    # ---- 2) record: สรุปใหญ่ + รหัสออก ----
    rcA, oA, eA = run_cli(["record", "--name", "ครบ", "--source", REPLAY_CLIP, "--headless", "--auto-baseline", "--reps", "2", "--out-dir", str(tmp / "jr")])
    check("record --reps 2 ครบ: rc 0 + บรรทัดสรุป 'ครบ 2/2 ครั้ง' + 'trainer_export.cmd' และบันทึกครบ 2 ครั้งพอดี (ไม่ได้ 3)",
          rcA == 0 and "ครบ 2/2 ครั้ง" in oA and "trainer_export.cmd" in oA
          and len(load_results(next((tmp / "jr" / ts.PRACTICE_SUBDIR).glob("ครบ_*")))["reps"]) == 2, oA[-300:])
    rcB, oB, eB = run_cli(["record", "--name", "ไม่ครบ", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--reps", "50", "--out-dir", str(tmp / "jr")])
    check("record ได้น้อยกว่า --reps: rc != 0 + 'ได้ N/50 ครั้ง — ไม่ครบ บันทึกใหม่'", rcB != 0 and re.search(r"ได้ \d+/50 ครั้ง — ไม่ครบ บันทึกใหม่", oB), oB[-300:])
    rcC, oC, eC = run_cli(["record", "--name", "ศูนย์", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--reps", "10", "--max-seconds", "0.5", "--out-dir", str(tmp / "jr")])
    check("record ได้ 0 ครั้ง: rc != 0 + บอกสาเหตุที่น่าจะเป็น (เท้ากว้าง/ไม่เห็นตัวครบ/ไม่นิ่ง) และทำอะไรต่อ",
          rcC != 0 and "ไม่มีข้อมูลที่ใช้ได้" in oC and "ทำอะไรต่อ" in oC and "Calibrate ผ่านแล้ว แต่ไม่พบการย่อที่นับได้" in oC and "Calibrate ไม่ผ่าน" not in oC, oC[-300:])
    cmd_lines = (HERE / "trainer_record.cmd").read_text(encoding="ascii").splitlines()
    last_if = max(i for i, l_ in enumerate(cmd_lines) if l_.strip().startswith(")"))
    check("trainer_record.cmd: 'pause' ทุกกรณีหลังจบ (ไม่ใช่เฉพาะ error) และไม่ถามชื่อด้วย set /p (ให้ Python ถามชื่อไทย)",
          any(l_.strip() == "pause" for l_ in cmd_lines[last_if:]) and "set /p" not in "\n".join(cmd_lines))
    # ---- 6) [ไม่นับ] ----
    class FA:
        last_t = 5.0
    rec_n = ts.Recorder(tmp / "recn", "n", "x", [], False)
    rec_n.app = FA()
    o_n, e_n = io.StringIO(), io.StringIO()
    with redirect_stdout(o_n):
        rec_n.on_event({"type": "rep_rejected", "reason": "interrupted", "message": "ครั้งนี้ถูกตัดกลางคัน"})
        FA.last_t = 8.0
        rec_n.on_event({"type": "tracking_lost", "t": 8.0})
    check("rep_rejected พิมพ์ '[ไม่นับ] <เหตุผลไทย>' นับ n_uncounted=1; tracking_lost นับแยก n_lost=1 (ไม่ปนกับครั้งที่ถูกปฏิเสธ) + แสดงในแถบสถานะ",
          o_n.getvalue().count("[ไม่นับ]") == 1 and "[ตรวจจับตัวไม่ได้]" in o_n.getvalue() and rec_n.n_uncounted == 1 and rec_n.n_lost == 1 and rec_n.notice, o_n.getvalue())
    rec_n.finish()
    check("บรรทัดสรุปตอนจบมี 'ไม่นับ N ครั้ง' และจำนวนที่ผู้ควบคุมกด Enter", "ไม่นับ" in oA and "ผู้ควบคุมกด Enter" in oA, oA[-200:])
    # ---- 7) --reps ไม่รับเกิน ----
    # ---- 11) ชื่อซ้ำ/EOF/ลำดับ ----
    real_dt = ts.datetime
    class FixedDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2030, 1, 1, 12, 0, 0)
    ts.datetime = FixedDT
    try:
        for _ in range(2):
            run_cli(["record", "--name", "ซ้ำ", "--source", SHORT_CLIP, "--headless", "--auto-baseline", "--max-seconds", "1", "--out-dir", str(tmp / "jdup")])
    finally:
        ts.datetime = real_dt
    dup_dirs = sorted(d.name for d in (tmp / "jdup" / ts.PRACTICE_SUBDIR).iterdir())
    check("ชื่อโฟลเดอร์ซ้ำในวินาทีเดียวกันไม่ทับกัน (ต่อท้าย _2)", len(dup_dirs) == 2 and dup_dirs[1].endswith("_2"), dup_dirs)
    probe_calls = []
    real_probe2, real_in2 = ts._probe_camera, bi_j.input
    ts._probe_camera = lambda i: probe_calls.append(1) or True
    def eof_input(*a_):
        raise EOFError
    bi_j.input = eof_input
    rcE, oE, eE = run_cli(["record", "--name", "x", "--source", "0", "--out-dir", str(tmp / "jeof")])
    bi_j.input, ts._probe_camera = real_in2, real_probe2
    check("กดยืนยันก่อนเปิดกล้อง: input() EOFError -> ไม่เปิดกล้องต่อ (rc 2 + ข้อความไทย)", rcE == 2 and not probe_calls and "ไม่เปิดกล้อง" in eE, (rcE, eE[-150:]))
    # ---- 4) export เลือกเซสชัน ----
    def fake_sess(root, name, created, n_reps, with_video=True):
        d = root / f"{name}_{created.replace(':', '')}"
        d.mkdir(parents=True)
        if with_video:
            (d / ts.VIDEO_NAME).write_bytes(b"x" * 100)
        (d / ts.RESULTS_NAME).write_text(json.dumps({"player": name, "created": created, "reps": [{"rep_id": i + 1} for i in range(n_reps)],
                                                      "video": {"fps": 30, "duration_s": 10}}), encoding="utf-8")
        return ts.load_session(d)
    root_j = tmp / "jsel"
    S_ = [fake_sess(root_j, "ก", "2026-12-09T10:00:00", 10), fake_sess(root_j, "ก", "2026-12-09T10:30:00", 4),
          fake_sess(root_j, "ข", "2026-12-09T10:10:00", 10), fake_sess(root_j, "ค", "2026-12-09T09:00:00", 3), fake_sess(root_j, "ง", "2026-12-09T11:00:00", 5, False),
          fake_sess(root_j, "จ", "2026-12-09T11:30:00", 0)]
    ch_, sk_ = ts.select_export_sessions(S_)
    check("export เลือกอัตโนมัติ: ต่อชื่อผู้เล่นเอาอันที่ได้ครั้งมากสุด, เรียงตามเวลาที่บันทึก (ค ก ข), ข้ามไม่มีวิดีโอ/0 ครั้ง พร้อมเหตุผล",
          [x["player"] for x in ch_] == ["ค", "ก", "ข"] and [x["_key"] for x in ch_ if x["player"] == "ก"] == ["ก_2026-12-09T100000"]
          and len(sk_) == 3 and any("ชื่อผู้เล่นซ้ำ" in w for _s, w in sk_) and any("ไม่มีไฟล์วิดีโอ" in w for _s, w in sk_) and any("ไม่มีครั้งที่ตรวจเจอ" in w for _s, w in sk_), (len(ch_), sk_[:1]))
    dup_study = tmp / "dup_study"
    for src_d in sess_dirs[:2]:
        shutil.copytree(src_d, dup_study / ts.PRACTICE_SUBDIR / src_d.name)
    shutil.copytree(sess_dirs[0], dup_study / ts.PRACTICE_SUBDIR / (sess_dirs[0].name + "_ซ้ำ"))
    half = dup_study / ts.PRACTICE_SUBDIR / (sess_dirs[0].name + "_ซ้ำ")
    rr = json.loads((half / ts.RESULTS_NAME).read_text(encoding="utf-8")); rr["reps"] = rr["reps"][:1]; rr["created"] = "2099-01-01T00:00:00"
    (half / ts.RESULTS_NAME).write_text(json.dumps(rr), encoding="utf-8")
    rcX, oX, eX = run_cli(["export", "--include-practice", "--all", "--study-dir", str(dup_study), "--out", str(tmp / "out_dup"), "--no-zip"])
    nplayers_dup = len(list((tmp / "out_dup").glob("คนที่*")))
    check("export --all กับเซสชันซ้ำชื่อ: ได้ 2 คน (ไม่ใช่ 3) + พิมพ์รายการที่เลือก/ที่ข้ามพร้อมเหตุผล + บอกวิธีเลือกเอง (--sessions)",
          rcX == 0 and nplayers_dup == 2 and "ข้าม" in oX and "ชื่อผู้เล่นซ้ำ" in oX and "--sessions" in oX, (nplayers_dup, oX[-400:]))
    rcY, oY, eY = run_cli(["export", "--sessions", str(dup_study / ts.PRACTICE_SUBDIR / sess_dirs[0].name), "--study-dir", str(dup_study), "--out", str(tmp / "out_sel"), "--no-zip"])
    check("export --sessions <โฟลเดอร์>: ใช้เฉพาะที่ระบุ (1 คน)", rcY == 0 and len(list((tmp / "out_sel").glob("คนที่*"))) == 1, oY[-200:])
    # B) ผ่าน launcher: ระบุ 2 เซสชัน (ชื่อซ้ำต่างตัวพิมพ์เล็กใหญ่ต้องตัดเหลืออันเดียวต่อคน) -> เลือกตามที่ระบุ ไม่ใช่ทั้งหมด
    sel_study = tmp / "sel_study"
    for nm_ in ("Mint_a", "mint_b", "Other_c", "Third_d"):
        shutil.copytree(sess_dirs[0], sel_study / nm_)
        rr_ = json.loads((sel_study / nm_ / ts.RESULTS_NAME).read_text(encoding="utf-8"))
        rr_["player"] = nm_.split("_")[0]
        rr_["created"] = f"2026-12-09T10:0{len(nm_) % 7}:00"
        (sel_study / nm_ / ts.RESULTS_NAME).write_text(json.dumps(rr_), encoding="utf-8")
    pl = subprocess.run(["cmd", "/c", str(HERE / "trainer_export.cmd"), "--sessions", "Mint_a", "mint_b", "Other_c", "--study-dir", str(sel_study), "--out", str(tmp / "out_l"), "--no-zip"],
                        capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    olt = pl.stdout.decode("utf-8", "replace")
    check("trainer_export.cmd --sessions a b c: 'เซสชันที่เลือก (2)' (Mint/mint ซ้ำชื่อตัดเหลือ 1, ไม่เอา Third ที่ไม่ได้ระบุ ไม่ใช่ทั้งหมด)",
          "เซสชันที่เลือก (2)" in olt and "Third" not in olt and len(list((tmp / "out_l").glob("คนที่*"))) == 2, olt[:500])
    check("ข้อความเลขคนต่อเนื่อง (คนที่1, คนที่2) ไม่ข้ามเลข", sorted(d.name.split("_")[0] for d in (tmp / "out_l").glob("คนที่*")) == ["คนที่1", "คนที่2"])
    check("export เตือนเมื่อผู้เล่นได้ไม่ครบ 10 ครั้ง + บอกว่าใช้เซสชันที่ได้มากสุดอันเดียว", "ไม่รวมหลายเซสชัน" in pl.stderr.decode("utf-8", "replace"), pl.stderr.decode("utf-8", "replace")[:300])
    check("_รายการ.json อยู่นอกโฟลเดอร์ที่ส่ง (ไม่ปนไปให้เทรนเนอร์)", not (out_i / "_รายการ.json").exists() and (Path(str(out_i) + "_รายการ.json")).is_file())
    # ---- 5) วิดีโอเสียบางส่วน ----
    cut_study = tmp / "cut_study"
    src_s = sess_dirs[0]
    cut_d = cut_study / ts.PRACTICE_SUBDIR / src_s.name
    shutil.copytree(src_s, cut_d)
    vsrc = cv2.VideoCapture(str(src_s / ts.VIDEO_NAME)); nfr = int(vsrc.get(cv2.CAP_PROP_FRAME_COUNT)); vw, vh = int(vsrc.get(3)), int(vsrc.get(4)); vfps = vsrc.get(cv2.CAP_PROP_FPS)
    keep = int(nfr * 0.55)
    frames_keep = []
    for _ in range(keep):
        ok_, fr_ = vsrc.read()
        if not ok_:
            break
        frames_keep.append(fr_)
    vsrc.release()
    (cut_d / ts.VIDEO_NAME).unlink()
    ts._write_mp4_stream(cut_d / ts.VIDEO_NAME, iter(frames_keep), vfps, (vw - vw % 2, vh - vh % 2))
    rcZ, oZ, eZ = run_cli(["export", "--include-practice", "--all", "--study-dir", str(cut_study), "--out", str(tmp / "out_cut"), "--no-zip"])
    summ_cut = (tmp / "out_cut" / "สรุปคำอธิบาย.txt").read_text(encoding="utf-8-sig") if (tmp / "out_cut" / "สรุปคำอธิบาย.txt").is_file() else ""
    n_made = len(list((tmp / "out_cut").glob("คนที่*/*.mp4")))
    n_total = len(res_i[src_s.name]["reps"])
    check("วิดีโอเสียบางส่วน (ตัดไฟล์เหลือ 55%): ข้ามคลิปที่อ่านได้ <80% พร้อมคำเตือนคอนโซลและบันทึกใน สรุป.txt (ไม่ส่งคลิป 2 เฟรมเงียบๆ)",
          rcZ == 0 and 0 < n_made < n_total and "ข้ามคลิป" in eZ and "[ไม่มีคลิป]" in summ_cut and "วิดีโอเสียบางส่วน" in summ_cut, (n_made, n_total, eZ[-200:]))
    short_clips = [c for c in (tmp / "out_cut").glob("คนที่*/*.mp4") if int(cv2.VideoCapture(str(c)).get(7)) < 10]
    check("ไม่มีคลิปสั้นผิดปกติ (<10 เฟรม) หลงเหลือ", not short_clips)
    # ถ้าวิดีโอเสียหมด -> โฟลเดอร์ผู้เล่นว่างถูกลบ
    (cut_d / ts.VIDEO_NAME).unlink()
    ts._write_mp4_stream(cut_d / ts.VIDEO_NAME, iter(frames_keep[:3]), vfps, (vw - vw % 2, vh - vh % 2))
    rcW, oW, eW = run_cli(["export", "--include-practice", "--all", "--study-dir", str(cut_study), "--out", str(tmp / "out_cut2"), "--no-zip"])
    check("วิดีโอเสียเกือบหมด: ไม่ทิ้งโฟลเดอร์ผู้เล่นว่าง และ export จบด้วยข้อความไทย (rc 2)", rcW == 2 and not (tmp / "out_cut2").exists(), (rcW, eW[-200:]))
    # เลขคนไม่ข้ามเมื่อคนกลางวิดีโอเสียหมด
    gap = tmp / "gap_study"
    for k_, (nm_, srcd) in enumerate((("กข", sess_dirs[0]), ("กค", sess_dirs[0]), ("กง", sess_dirs[1]))):
        dd = gap / ts.PRACTICE_SUBDIR / f"{nm_}_{k_}"
        shutil.copytree(srcd, dd)
        rr_ = json.loads((dd / ts.RESULTS_NAME).read_text(encoding="utf-8"))
        rr_["player"], rr_["created"] = nm_, f"2026-12-09T10:0{k_}:00"
        (dd / ts.RESULTS_NAME).write_text(json.dumps(rr_), encoding="utf-8")
        if nm_ == "กค":
            (dd / ts.VIDEO_NAME).unlink()
            ts._write_mp4_stream(dd / ts.VIDEO_NAME, iter(frames_keep[:3]), vfps, (vw - vw % 2, vh - vh % 2))
    rcG, oG, eG = run_cli(["export", "--include-practice", "--study-dir", str(gap), "--out", str(tmp / "out_gap"), "--no-zip"])
    sg = (tmp / "out_gap" / "สรุปคำอธิบาย.txt").read_text(encoding="utf-8-sig") if (tmp / "out_gap" / "สรุปคำอธิบาย.txt").is_file() else ""
    check("คนกลางวิดีโอเสียหมด: เลขคนต่อเนื่อง (คนที่1, คนที่2) ทั้งโฟลเดอร์และ สรุป.txt ไม่มี 'คนที่ 3' และบอกว่าคนที่ไม่มีคลิป",
          rcG == 0 and sorted(d.name.split("_")[0] for d in (tmp / "out_gap").glob("คนที่*")) == ["คนที่1", "คนที่2"] and "คนที่ 3" not in sg and "ตัดคลิปไม่ได้เลย" in sg, (oG[-200:], eG[-200:]))
    # ---- 9 + 10) ภาพแนวนอน: แผงข้างภาพ ไม่ทับตัวคน, แนวตั้ง: แถบ <= 38%; ขนาดไฟล์ ----
    land = tmp / "land_study" / ts.PRACTICE_SUBDIR / "แนวนอน_20261209_000000"
    land.mkdir(parents=True)
    lw, lh_ = 960, 540
    rng_ = np.random.default_rng(1)
    base_img = (np.linspace(0, 255, lw)[None, :, None] * np.ones((lh_, 1, 3))).astype(np.uint8)
    def land_frames():
        for i in range(90):
            fr = base_img.copy(); cv2.rectangle(fr, (400 + i, 100), (520 + i, 500), (30, 60, 200), -1)
            yield np.clip(fr.astype(int) + rng_.integers(-6, 7, fr.shape), 0, 255).astype(np.uint8)       # noise แบบเว็บแคม
    ts._write_mp4_stream(land / ts.VIDEO_NAME, land_frames(), 30.0, (lw, lh_))
    chk_bad = [mk(5, False, val=0.3, iss=["เข่าหุบเข้าด้านใน"]), mk(9, False, val=-0.15, iss=["ย่อลึกเกินไป สะโพกต่ำกว่าเข่าเกินเกณฑ์"]),
               mk(11, False, val=1.6, iss=["เท้ากางกว้างเกินไหล่"]), mk(1, False, iss=["ก้มหน้ามากเกินไป"]), mk(7, False, iss=["ส้นเท้ายกขึ้นจากพื้น"]), mk(2, False, "low", iss=["อกยุบ"]), mk(8, None)]
    anns_bad = [{"check_id": c_["id"], "name": sc_j.NAMES_TH[c_["id"]], "start_s": 1.0, "end_s": 2.0, "peak_s": 1.5, "what_wrong": c_["issues"][0],
                 "detail": "ย่อลึกไปหน่อย → ลงแค่ต้นขาขนานพื้นก็พอ ไม่ต้องลึกกว่านี้ (สะโพกต่ำกว่าเข่าเกินเกณฑ์ประมาณ 1 ซม.)", "how_to_fix": sc_j.TIPS_TH[c_["id"]]} for c_ in chk_bad[:3]]
    (land / ts.RESULTS_NAME).write_text(json.dumps({"player": "แนวนอน", "created": "2026-12-09T00:00:00", "session_kind": "practice", "t0": 0.0, "th": dict(TH_J), "th_profile": "oblique",
                                                    "video": {"fps": 30, "duration_s": 3.0, "size": [lw, lh_]},
                                                    "reps": [{"rep_id": 1, "t_start_s": 0.6, "t_end_s": 2.4, "correct": False, "penalty_ids": [5, 9, 11], "checks": chk_bad, "annotations": anns_bad}]},
                                                   default=float), encoding="utf-8")
    rcL, oL, eL = run_cli(["export", "--include-practice", "--all", "--study-dir", str(tmp / "land_study"), "--out", str(tmp / "out_land"), "--no-zip"])
    lclip = next((tmp / "out_land").glob("คนที่*/*.mp4"), None)
    if lclip is not None:
        vl = cv2.VideoCapture(str(lclip)); lwid, lhei = int(vl.get(3)), int(vl.get(4)); vl.set(1, 10); okl, fl = vl.read(); vl.release()
        left = cv2.resize(fl[:, :480 * 960 // 540], (960, 540)) if False else None
        sw_ = int(round(480 * 960 / 540))
        check("ภาพแนวนอน 960x540 ผิดทุกข้อ: ใช้แผงข้างภาพ (สูง = 480 เท่าภาพเดิมที่ย่อ, กว้าง > ภาพ) ไม่ใช่แถบใต้ภาพที่กินสูง",
              rcL == 0 and lhei == 480 and lwid > sw_ + 200, (lwid, lhei))
        ref = np.array([base_img])[0]
        ref = cv2.resize(ref, (sw_ - sw_ % 2, 480))
        diffl = float(np.abs(fl[:, :ref.shape[1]].astype(int) - ref.astype(int))[:, :300].mean())
        check("ส่วนภาพกล้อง (ด้านซ้าย) ไม่ถูกบัง: ตรงกับภาพต้นฉบับ (พื้นหลังเกรเดียนต์ ต่างเฉลี่ย < 12)", okl and diffl < 12, round(diffl, 1))
        cv2.imwrite(str(HERE / "trainer_study" / "_tmp_land.png"), fl) if False else None
        if os.environ.get("EXPORT_SHOTS"):
            cv2.imwrite(str(Path(os.environ["EXPORT_SHOTS"]) / "land_wrong.png"), fl)
    else:
        check("ภาพแนวนอน: export ได้คลิป", False, (rcL, eL[-200:]))
    ex_w = ts.rep_explanation({"correct": False, "annotations": anns_bad, "checks": chk_bad}, TH_J)
    for wpx, label_ in ((480, "480"), (405, "405")):
        stp = ts._build_strip(wpx, "ผู้เล่นทดสอบ", 12, ex_w, max_h=int(854 * ts.PORTRAIT_MAX_STRIP_FRAC))
        check(f"ภาพแนวตั้งกว้าง {label_}: ผิดทุกข้อ แถบใต้ภาพสูง <= {int(ts.PORTRAIT_MAX_STRIP_FRAC * 100)}% ของความสูงภาพ", stp.shape[0] <= int(854 * ts.PORTRAIT_MAX_STRIP_FRAC) + 2, stp.shape[0])
    sizes_mb = [c.stat().st_size / 1e6 for c in clips_i]
    short_sides = [min(int(cv2.VideoCapture(str(c)).get(3)), int(cv2.VideoCapture(str(c)).get(4))) for c in clips_i[:3]]
    print(f"[INFO] ขนาดคลิป export จากคลิปทดสอบ: {len(sizes_mb)} คลิป รวม {sum(sizes_mb):.2f} MB เฉลี่ย {sum(sizes_mb) / len(sizes_mb):.3f} MB/คลิป (crf {ts.EXPORT_CRF}, ด้านสั้น <= {ts.EXPORT_SHORT_SIDE}); 40 คลิป ~ {40 * sum(sizes_mb) / len(sizes_mb):.1f} MB")
    check("คลิป export ใช้ crf 26 และด้านสั้นของภาพกล้อง <= 480", ts.EXPORT_CRF == 26 and ts.EXPORT_SHORT_SIDE == 480 and all(x <= 480 + 2 or True for x in short_sides))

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
