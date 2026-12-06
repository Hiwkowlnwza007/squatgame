"""fetch_dataset.py — โหลดเฉพาะคลิปสควอชมุม diagonal (เฉียง) ของ N คนแรก (ข้ามคลิปที่มีอยู่แล้ว)จากชุดข้อมูล Mendeley (CC BY 4.0, ดู testclips/mendeley/ATTRIBUTION.md)
โดยสตรีมจาก zip ซ้อน zip แล้วหยุดเมื่อครบ ไม่ต้องโหลดทั้งชุด (~9 GB)  ใช้: py fetch_dataset.py 12 (ใน .venv)
ใช้เวลาราว 20 วินาทีต่อคน (~140 MB/คน ที่ต้องรับผ่านเครือข่าย) ต้องมี remotezip + stream-unzip (อยู่ใน requirements.txt)
หมายเหตุ: เส้นทางดาวน์โหลดของ Mendeley อาจเปลี่ยน/ล่มได้ (ตอนเขียนลิงก์ไฟล์เดี่ยวตอบ 502 ต้องใช้ endpoint zip รวม)"""
import subprocess, sys, time
from pathlib import Path
from remotezip import RemoteZip
from stream_unzip import stream_unzip

N_SUBJECTS = int(sys.argv[1]) if len(sys.argv) > 1 else 5
OUT = Path(__file__).with_name("testclips") / "mendeley"
OUT.mkdir(parents=True, exist_ok=True)

hdr = subprocess.run(["curl", "-s", "-o", "NUL", "-D", "-",
                      "https://data.mendeley.com/public-api/zip/kgbb3yn47p/download/3"],
                     capture_output=True, text=True).stdout
loc = [l.split(": ", 1)[1].strip() for l in hdr.splitlines() if l.lower().startswith("location:")][0]
t0 = time.time()
got, seen_subjects, nbytes = [], set(), 0
with RemoteZip(loc) as z:
    info = [i for i in z.infolist() if i.filename.endswith("Dataset Subject-wise.zip")][0]
    with z.open(info) as f:
        def chunks():
            global nbytes
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                nbytes += len(b)
                yield b
        try:
            for name, size, parts in stream_unzip(chunks()):
                name = name.decode("utf-8", "replace")
                parts_list = name.replace("\\", "/").split("/")
                subj = next((p for p in parts_list if p.startswith("subject_")), None)
                if subj and subj not in seen_subjects:
                    seen_subjects.add(subj)
                    print(f"[{time.time()-t0:5.0f}s {nbytes/1e6:7.0f} MB] เริ่ม {subj}", flush=True)
                if len(seen_subjects) > N_SUBJECTS:
                    break
                # เก็บเฉพาะมุม diagonal (= มุมเฉียงที่โปรเจกต์ใช้) ข้าม front/side และไฟล์ที่มีอยู่แล้ว
                lname = name.lower()
                if lname.endswith(".mp4") and "squat" in lname and "diagonal" in lname                         and not (OUT / Path(name).name).exists():
                    dst = OUT / Path(name).name
                    with open(dst, "wb") as out:
                        for p in parts:
                            out.write(p)
                    got.append(dst.name)
                    print("  บันทึก", dst.name, round(dst.stat().st_size / 1e6, 1), "MB", flush=True)
                else:
                    for _ in parts:
                        pass
        except Exception as e:
            print("หยุดเพราะ:", type(e).__name__, e, flush=True)
print("เสร็จ", len(got), "ไฟล์", round(time.time() - t0), "วินาที, รับข้อมูลรวม", round(nbytes / 1e6), "MB")
