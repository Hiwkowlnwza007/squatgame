"""eval_dataset.py — รันเกณฑ์กับชุดคลิปที่ติดป้าย good/bad (ชื่อไฟล์ subject_XXX_squat_<good|bad>_<front|side|diagonal>.mp4)
แล้วสรุป "อัตราที่แต่ละข้อถูกจับว่าผิด" แยกท่าถูก/ท่าผิด ต่อมุมกล้อง

ใช้: .venv\\Scripts\\python.exe eval_dataset.py testclips\\mendeley diagonal [workers]
ผล: eval_results.json (เก็บรอบละบรรทัด ใช้ต่อกับ tune_report/วิเคราะห์เพิ่ม) + ตารางสรุปบนหน้าจอ

ข้อควรระวัง: ป้าย "bad" ของชุดข้อมูลหมายถึง "ท่าผิดโดยรวม" ไม่ได้ระบุว่าผิดข้อไหน → ใช้ดูว่ามีข้อไหนแยกสองกลุ่มได้บ้าง
ไม่ใช่ค่า accuracy ที่เชื่อถือได้ และผู้รู้ท่าสควอชยังไม่ได้ยืนยันป้าย
"""
import sys as _sys
try:  # Windows ภาษาไทยใช้ cp874 พิมพ์ "→" "°" ไม่ได้ตอนส่ง stdout ต่อ → บังคับ UTF-8
    _sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass
import json
import re
import sys
from collections import defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

MODE_FOR_VIEW = {"diagonal": "oblique"}   # เหลือมุมเฉียงมุมเดียว (หน้าตรง/ข้าง ถูกเอาออกจากโปรเจกต์แล้ว)


def work(args):
    path, mode = args
    import clip_test
    try:
        out = clip_test.run(str(path), mode, verbose=False)
    except Exception as exc:                                  # noqa: BLE001
        return {"file": Path(path).name, "error": f"{type(exc).__name__}: {exc}"}
    reps = []
    for r in out.get("reps", []):
        reps.append({"quality": r["quality"], "penalty_ids": r["penalty_ids"], "aux": r.get("aux"),
                     "checks": {c["id"]: [c["ok"], c["confidence"], c["value"]] for c in r["checks"]}})
    return {"file": Path(path).name, "mode": mode, "frames": out.get("frames"), "pose_found": out.get("pose_found"),
            "error": out.get("error"), "reps": reps}


def main():
    folder = Path(sys.argv[1])
    views = (sys.argv[2] if len(sys.argv) > 2 else "diagonal").split(",")
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    jobs = []
    import hashlib
    cand = []
    for f in sorted(folder.glob("subject_*_squat_*_*.mp4")):
        m = re.match(r"subject_(\d+)_squat_(good|bad)_(front|side|diagonal)\.mp4", f.name)
        if m and m.group(3) in views and m.group(3) in MODE_FOR_VIEW:       # กรองมุมก่อนค่อยคำนวณ md5
            cand.append((f, m.group(2), m.group(3)))
    groups = {}                                                   # md5 → [(ไฟล์, ป้าย)] : ไฟล์ไบต์เหมือนกันแต่ป้ายต่างกัน = ป้ายขัดกัน ไม่รู้ว่าอันไหนถูก
    for f, label, view in cand:
        groups.setdefault(hashlib.md5(f.read_bytes()).hexdigest(), []).append((f, label, view))
    for items in groups.values():
        if len({lb for _, lb, _ in items}) > 1:
            print("ข้าม " + ", ".join(f.name for f, _, _ in items) + ": ไฟล์เหมือนกันทุกไบต์แต่ป้ายขัดกัน (ข้ามทั้งกลุ่ม)", flush=True)
            continue
        for f, _, view in items[:1]:                              # ป้ายเดียวกันซ้ำ → เก็บไฟล์เดียว
            jobs.append((f, MODE_FOR_VIEW[view]))
    print(f"{len(jobs)} คลิป, {workers} โปรเซส", flush=True)
    results = []
    with Pool(workers) as pool:
        for i, r in enumerate(pool.imap_unordered(work, jobs), 1):
            results.append(r)
            print(f"[{i}/{len(jobs)}] {r['file']}: รอบ={len(r.get('reps', []))} {r.get('error') or ''}", flush=True)
    json.dump(results, open("eval_results.json", "w", encoding="utf-8"), ensure_ascii=False)
    summarize(results)


def summarize(results):
    # (มุม, good/bad) → เช็ค → [จำนวนรอบที่ผิดจริง(ok=False & conf≥medium), จำนวนรอบที่วัดได้]
    agg = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    nrep = defaultdict(int)
    qual = defaultdict(lambda: defaultdict(int))
    for r in results:
        m = re.match(r"subject_\d+_squat_(good|bad)_(\w+)\.mp4", r["file"])
        if not m:
            continue
        key = (m.group(2), m.group(1))
        for rep in r.get("reps", []):
            nrep[key] += 1
            qual[key][rep["quality"]] += 1
            for cid, (ok, conf, _v) in rep["checks"].items():
                if ok is None:
                    continue
                agg[key][int(cid)][1] += 1
                if ok is False and conf in ("medium", "high"):
                    agg[key][int(cid)][0] += 1
    names = {1: "ศีรษะ", 2: "อก", 3: "ลำตัว", 4: "สะโพก", 5: "เข่า", 6: "หน้าแข้ง", 7: "เท้า", 8: "ลงเร็ว", 9: "ความลึก", 10: "ขึ้นเร็ว"}
    for view in sorted({k[0] for k in agg}):
        g, b = ("%s" % view, "good"), ("%s" % view, "bad")
        print(f"\n=== มุม {view}: รอบท่าถูก {nrep[g]} / รอบท่าผิด {nrep[b]} ===")
        print("   คุณภาพที่ระบบให้  ถูก:", dict(qual[g]), " ผิด:", dict(qual[b]))
        print("   ข้อ            %รอบที่ถูกจับผิด(ท่าถูก)   %รอบที่ถูกจับผิด(ท่าผิด)   ผลต่าง")
        for cid in range(1, 11):
            pg = 100 * agg[g][cid][0] / max(agg[g][cid][1], 1)
            pb = 100 * agg[b][cid][0] / max(agg[b][cid][1], 1)
            print(f"   {cid:>2} {names[cid]:<8} {pg:>14.0f}%   {pb:>22.0f}%   {pb - pg:>+7.0f}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--summary":
        summarize(json.load(open("eval_results.json", encoding="utf-8")))
    else:
        main()
