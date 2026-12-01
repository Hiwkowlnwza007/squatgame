"""udp_listen.py — ตัวรับ event แทนเกม (ไว้ทดสอบว่าโปรแกรมตรวจท่าส่งอะไรออกมา ไม่ต้องเปิด Unity)

ใช้: .venv\\Scripts\\python.exe udp_listen.py [พอร์ต]      (ค่าตั้งต้น 5005)
รันตัวนี้ในหน้าต่างหนึ่ง แล้วรัน squat_detector.py ... --udp 127.0.0.1:5005 อีกหน้าต่างหนึ่ง
พิมพ์สรุปทีละบรรทัด (ไม่พิมพ์ pointer ทุกเฟรม) กด Ctrl+C เพื่อออก
"""
import json
import socket
import sys

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5005
try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)   # พิมพ์ทันทีทุกบรรทัด และไทยไม่เพี้ยน
except Exception:
    pass


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", PORT))
    print(f"รอรับ event ที่ 127.0.0.1:{PORT} (Ctrl+C เพื่อออก)", flush=True)
    n_pointer = 0
    try:
        while True:
            data, _ = sock.recvfrom(65535)
            try:
                e = json.loads(data.decode("utf-8"))
            except ValueError:
                print("ข้อมูลไม่ใช่ JSON:", data[:80]); continue
            t = e.get("type")
            if t == "pointer":
                n_pointer += 1
                if n_pointer % 30 == 1:   # พิมพ์แค่บางครั้ง ไม่ให้จอท่วม
                    print(f"pointer active={e.get('active')} x={e.get('x')} y={e.get('y')}")
            elif t == "rep":
                print(f"REP #{e['rep_id']}  correct={e['correct']}  {e['quality']}  damage={e['damage']}  "
                      f"ข้อที่ผิด={e['penalty_ids']}  latency={e.get('latency_ms')} ms")
                for a in e.get("annotations", []):
                    print(f"    - ข้อ {a['check_id']} {a['name']}: {a['what_wrong']} ({a['start_s']}-{a['end_s']} s)")
            elif t == "clip_ready":
                print(f"CLIP rep #{e['rep_id']}: {e['path']}  ({e['duration_s']} s)")
            elif t == "turn_end":
                print(f"TURN_END counted={e['counted']}/{e['attempts']}  coach={e.get('coach_card')}")
            else:
                print(t, {k: v for k, v in e.items() if k != "type"})
    except KeyboardInterrupt:
        print("\nออก")


if __name__ == "__main__":
    main()
