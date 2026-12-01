"""session.py — กติกาเทิร์น: 1 เทิร์น = สควอชที่นับได้ 3 ครั้ง, จำกัดจำนวนครั้งที่ลองต่อเทิร์น,
นับเฉพาะรอบที่ผ่าน (PERFECT เต็ม, GOOD ลดดาเมจ, BAD ไม่นับ), สรุป Coach card ท้ายเทิร์น

ไม่มี game over — ครบจำนวนครั้งที่ลองแล้วก็จบเทิร์นเฉยๆ (ดาเมจน้อยลง)
"""
from __future__ import annotations

from collections import Counter

import squat_criteria as sc

TURN_REPS = 3            # จำนวนครั้งที่ "นับได้" ต่อเทิร์น (ค่าตั้งต้นจาก CLAUDE.md)
TURN_MAX_ATTEMPTS = 5    # จำนวนครั้งที่ลองได้ต่อเทิร์น (ค่าตั้งต้น ต้องคุยกับคนทำเกม)


class TurnManager:
    def __init__(self, reps=TURN_REPS, max_attempts=TURN_MAX_ATTEMPTS):
        self.reps, self.max_attempts = reps, max_attempts
        self.turn = 0
        self.total_damage = 0.0
        self.new_turn()

    def new_turn(self):
        self.turn += 1
        self.attempts = 0
        self.counted = 0
        self.damage = 0.0
        self.error_ids: Counter = Counter()
        self.error_text: dict[int, Counter] = {}
        self.history: list[dict] = []

    def on_rep(self, payload: dict):
        """ป้อน payload ของรอบ (จาก rep_payload) คืน dict ของ event 'turn_end' เมื่อเทิร์นจบ มิฉะนั้น None"""
        self.attempts += 1
        q, dmg = payload["quality"], payload["damage"]
        if q in ("PERFECT", "GOOD"):
            self.counted += 1
            self.damage += dmg
        for c in payload["checks"]:
            if c["id"] in payload["penalty_ids"]:
                self.error_ids[c["id"]] += 1
                self.error_text.setdefault(c["id"], Counter()).update(c["issues"])
        self.history.append({"rep_id": payload["rep_id"], "quality": q, "damage": dmg})
        if self.counted >= self.reps or self.attempts >= self.max_attempts:
            self.total_damage += self.damage
            return self.summary()
        return None

    def coach_card(self):
        """ข้อผิดที่เจอบ่อยสุดในเทิร์น (เสมอกันเลือกข้อที่เลขน้อยกว่า) หรือ None ถ้าไม่มีข้อผิด"""
        if not self.error_ids:
            return None
        cid = sorted(self.error_ids.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        issue = self.error_text[cid].most_common(1)[0][0] if self.error_text.get(cid) else ""
        return {"check_id": cid, "name": sc.NAMES_TH[cid], "count": self.error_ids[cid],
                "what_wrong": issue, "how_to_fix": sc.tip_for({"id": cid, "issues": [issue]})}

    def summary(self) -> dict:
        return {"type": "turn_end", "turn": self.turn, "attempts": self.attempts, "counted": self.counted,
                "damage": round(self.damage, 2), "total_damage": round(self.total_damage, 2),
                "coach_card": self.coach_card(), "reps": self.history}
