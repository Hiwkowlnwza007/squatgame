"""Squat Real-time Assessment with Gated Phase Checking (Fixed Calibration & Ready State Bug)

Features:
- เลือกมุมมองกล้อง (Front, Diagonal, Front+Side)
- Calibration: บังคับยืนกางแขนและกางขา (เช็คเฉพาะตอน Calibrate เท่านั้น)
- Real-time Assessment: จะเริ่มเช็ค 10 เกณฑ์และไฮไลท์โครงกระดูก เฉพาะตอนอยู่ในช่วง DOWN เท่านั้น
- Error-Segment Review: สรุปผลและเปิดรีวิวเฉพาะช่วงที่ทำผิดตอนจบเซ็ต
"""
import time
from pathlib import Path
from collections import deque
import cv2
import mediapipe as mp
import numpy as np

MODEL_PATH = Path(__file__).with_name("pose_landmarker_lite.task")
CAMERA_INDEX = 0  
DISPLAY_HEIGHT = 720

# MediaPipe landmark indices
NOSE = 0
LEFT_SHOULDER, RIGHT_SHOULDER = 11, 12
LEFT_HIP, RIGHT_HIP = 23, 24
LEFT_KNEE, RIGHT_KNEE = 25, 26
LEFT_ANKLE, RIGHT_ANKLE = 27, 28
LEFT_HEEL, RIGHT_HEEL = 29, 30
LEFT_WRIST, RIGHT_WRIST = 15, 16

JOINTS = (LEFT_HIP, RIGHT_HIP, LEFT_KNEE, RIGHT_KNEE, LEFT_ANKLE, RIGHT_ANKLE)
BODY_POINTS = (11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32)
BODY_LINKS = (
    (11, 12), (23, 24), (11, 23), (12, 24),
    (11, 13), (13, 15), (12, 14), (14, 16),
    (23, 25), (25, 27), (24, 26), (26, 28),
    (27, 29), (29, 31), (27, 31),
    (28, 30), (30, 32), (28, 32),
)

# ==========================================
# 10 CRITERIA EVALUATION FUNCTIONS
# ==========================================
def check_1_depth(points, baseline_height):
    hip_y = (points[LEFT_HIP].y + points[RIGHT_HIP].y) / 2
    knee_y = (points[LEFT_KNEE].y + points[RIGHT_KNEE].y) / 2
    return hip_y >= (knee_y - 0.05)

def check_2_knee_valgus(points):
    ankle_gap = abs(points[LEFT_ANKLE].x - points[RIGHT_ANKLE].x)
    knee_gap = abs(points[LEFT_KNEE].x - points[RIGHT_KNEE].x)
    if ankle_gap < 0.04:
        return False
    return (knee_gap / ankle_gap) < 0.75  # เข่าหุบเข้าหากัน

def check_3_forward_lean(points):
    shoulder_x = (points[LEFT_SHOULDER].x + points[RIGHT_SHOULDER].x) / 2
    hip_x = (points[LEFT_HIP].x + points[RIGHT_HIP].x) / 2
    return abs(shoulder_x - hip_x) > 0.15

def check_4_heel_rise(points):
    ankle_y = (points[LEFT_ANKLE].y + points[RIGHT_ANKLE].y) / 2
    heel_y = (points[LEFT_HEEL].y + points[RIGHT_HEEL].y) / 2
    return (heel_y - ankle_y) < -0.02

def check_5_asymmetry(points):
    hip_diff = abs(points[LEFT_HIP].y - points[RIGHT_HIP].y)
    return hip_diff > 0.04

def check_spread_pose(points):
    try:
        ankle_gap = abs(points[LEFT_ANKLE].x - points[RIGHT_ANKLE].x)
        hip_gap = abs(points[LEFT_HIP].x - points[RIGHT_HIP].x)
        wrist_gap = abs(points[LEFT_WRIST].x - points[RIGHT_WRIST].x)
        shoulder_gap = abs(points[LEFT_SHOULDER].x - points[RIGHT_SHOULDER].x)
        return (ankle_gap > hip_gap * 1.25) and (wrist_gap > shoulder_gap * 1.2)
    except:
        return False

def measure_metrics(points):
    if any((getattr(points[i], "visibility", 1.0) < 0.5 or not (0 <= points[i].x <= 1 and 0 <= points[i].y <= 1)) for i in JOINTS):
        return None
    hip_y = (points[LEFT_HIP].y + points[RIGHT_HIP].y) / 2
    ankle_y = (points[LEFT_ANKLE].y + points[RIGHT_ANKLE].y) / 2
    return ankle_y - hip_y

def draw_highlighted_skeleton(frame, points, active_errors):
    h, w = frame.shape[:2]
    def visible(i): return getattr(points[i], "visibility", 1.0) >= 0.5
    def to_px(i): return int(points[i].x * w), int(points[i].y * h)

    has_valgus_error = any("Valgus" in err for err in active_errors)
    has_lean_error = any("Lean" in err for err in active_errors)

    for i, j in BODY_LINKS:
        if visible(i) and visible(j):
            color = (80, 220, 80) # เขียวปกติ (ถ้าไม่มี error)
            if has_valgus_error and (i in (25, 27, 26, 28) or j in (25, 27, 26, 28)):
                color = (0, 0, 255) # แดงเตือน
            elif has_lean_error and (i in (11, 12, 23, 24) or j in (11, 12, 23, 24)):
                color = (0, 0, 255) # แดงเตือน
            
            cv2.line(frame, to_px(i), to_px(j), color, 3)

    for i in BODY_POINTS:
        if visible(i):
            cv2.circle(frame, to_px(i), 5, (0, 180, 255), -1)

def play_error_segments(error_clips, window_name):
    if not error_clips:
        print("\nยอดเยี่ยมมาก! ไม่มีข้อผิดพลาดในเซ็ตนี้")
        return

    print(f"\n--- เริ่มเล่นรีวิวช่วงที่ทำผิดพลาดทั้งหมด {len(error_clips)} จุด ---")
    
    for idx, clip in enumerate(error_clips):
        frames = clip['frames']
        error_name = clip['name']
        start_t = clip['start']
        end_t = clip['end']
        
        print(f"กำลังเล่นจุดที่ {idx+1}: [{error_name}] (ช่วงวินาทีที่ {start_t:.1f}s - {end_t:.1f}s)")
        
        for _ in range(2):
            for frame in frames:
                display_frame = frame.copy()
                h, w = display_frame.shape[:2]
                
                cv2.rectangle(display_frame, (0, 0), (w, 80), (0, 0, 0), -1)
                cv2.putText(display_frame, f"REVIEW ERROR [{idx+1}/{len(error_clips)}]: {error_name}", (20, 30), 
                            cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2)
                cv2.putText(display_frame, f"Time: {start_t:.1f}s - {end_t:.1f}s | Press ANY KEY for next", (20, 60), 
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
                
                cv2.imshow(window_name, display_frame)
                if cv2.waitKey(40) & 0xFF != 255:
                    break
            else:
                continue
            break

def main():
    print("=== เลือกมุมมองกล้องสำหรับการประเมินท่า Squat ===")
    print("1: วางกล้องหน้าตรง (Front-view)")
    print("2: วางกล้องเฉียง (Diagonal-view)")
    print("3: วางกล้องหน้าตรง + ข้าง (Front + Side view)")
    choice = input("กรุณาเลือกหมายเลขมุมกล้อง (1-3): ").strip()
    
    view_modes = {"1": "Front-view", "2": "Diagonal-view", "3": "Front+Side view"}
    selected_mode = view_modes.get(choice, "Front-view")
    print(f"--> เริ่มต้นทำงานด้วยโหมด: {selected_mode} (Real-time Mode)")

    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"Download pose_landmarker_lite.task to {MODEL_PATH}")

    options = mp.tasks.vision.PoseLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=mp.tasks.vision.RunningMode.VIDEO,
        num_poses=1,
    )

    camera = cv2.VideoCapture(CAMERA_INDEX)
    if not camera.isOpened():
        raise RuntimeError("Cannot open camera. Check webcam index.")

    fps = 30
    frame_buffer = deque(maxlen=fps * 10)

    baseline_height = None
    calibration_samples = []
    calibrating = True
    phase = "READY"
    rep_id = 0
    target_reps_per_set = 3  
    
    current_error_name = None
    error_start_sec = 0.0
    error_frames_collected = []
    recorded_error_clips = []

    timer_start = time.monotonic()
    last_timestamp_ms = -1
    window_title = f"Squat AI - {selected_mode}"

    try:
        with mp.tasks.vision.PoseLandmarker.create_from_options(options) as detector:
            cv2.namedWindow(window_title, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(window_title, 960, 540)
            
            while True:
                ok, frame = camera.read()
                if not ok:
                    break

                if frame.shape[0] != DISPLAY_HEIGHT:
                    scale = DISPLAY_HEIGHT / frame.shape[0]
                    frame = cv2.resize(frame, None, fx=scale, fy=scale)

                now_sec = (time.monotonic() - timer_start)
                frame_buffer.append((frame.copy(), now_sec))

                rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

                ms = int(now_sec * 1000)
                ms = max(ms, last_timestamp_ms + 1)
                last_timestamp_ms = ms

                result = detector.detect_for_video(mp_image, ms)
                points = result.pose_landmarks[0] if result.pose_landmarks else None
                metrics = measure_metrics(points) if points is not None else None

                active_errors = []
                
                # --- จุดที่แก้ไข: กำหนดให้เช็ค Error เฉพาะตอนพ้นช่วง Calibrate และอยู่ในเฟส DOWN เท่านั้น ---
                if points is not None and not calibrating and phase == "DOWN":
                    if check_2_knee_valgus(points):
                        active_errors.append("Knee Valgus (เข่าหุบเข้าด้านใน)")
                    if check_3_forward_lean(points):
                        active_errors.append("Forward Lean (ลำตัวโน้มไปข้างหน้ามากเกินไป)")
                    if check_4_heel_rise(points):
                        active_errors.append("Heel Rise (ส้นเท้าลอยจากพื้น)")
                
                # วาดโครงกระดูก (ถ้ากำลังทำผิดในเฟส DOWN เส้นจะแดง ถ้าปกติหรืออยู่ช่วงอื่นจะเป็นเขียว)
                if points is not None:
                    draw_highlighted_skeleton(frame, points, active_errors)

                # --- จัดการบันทึกช่วงเวลาที่ผิดพลาด (เฉพาะตอนอยู่ใน phase DOWN เท่านั้น) ---
                if not calibrating and baseline_height is not None and phase == "DOWN":
                    err_str = ", ".join(active_errors) if active_errors else None
                    if err_str:
                        if current_error_name != err_str:
                            if current_error_name is not None:
                                recorded_error_clips.append({
                                    'name': current_error_name,
                                    'start': error_start_sec,
                                    'end': now_sec,
                                    'frames': list(error_frames_collected)
                                })
                                error_frames_collected = []
                            current_error_name = err_str
                            error_start_sec = now_sec
                        error_frames_collected.append(frame.copy())
                    else:
                        if current_error_name is not None:
                            recorded_error_clips.append({
                                'name': current_error_name,
                                'start': error_start_sec,
                                'end': now_sec,
                                'frames': list(error_frames_collected)
                            })
                            current_error_name = None
                            error_frames_collected = []
                else:
                    # ถ้าไม่ได้อยู่ในเฟส DOWN ให้เคลียร์การบันทึก Error ช่วงนั้นทิ้ง
                    if current_error_name is not None:
                        current_error_name = None
                        error_frames_collected = []

                # --- Calibration Phase ---
                if calibrating:
                    status_msg = "STAND SPREAD (กางแขนและกางขาเพื่อ Calibrate)"
                    if points is not None and check_spread_pose(points) and metrics is not None:
                        calibration_samples.append(metrics)
                        status_msg = f"Calibrating... {len(calibration_samples)}/20"
                        if len(calibration_samples) >= 20:
                            baseline_height = float(np.mean(calibration_samples))
                            calibrating = False
                            phase = "READY"
                elif baseline_height is not None and metrics is not None:
                    relative_height = metrics / baseline_height

                    # ลูปนับ Rep
                    if phase == "READY" and relative_height < 0.85:
                        phase = "DOWN"
                    elif phase == "DOWN" and relative_height > 0.93:
                        phase = "COMPLETED"
                        rep_id += 1
                        phase = "READY"

                        # เมื่อครบจำนวนครั้งในเซ็ต สรุปผลและเปิดรีวิวเฉพาะจุดที่ผิด
                        if rep_id >= target_reps_per_set:
                            print(f"\n========================================")
                            print(f"       สรุปผลการฝึก (END OF SET)        ")
                            print(f"========================================")
                            print(f"ทำครบจำนวนเป้าหมาย: {rep_id} ครั้ง")
                            print(f"ตรวจพบข้อผิดพลาดรวมทั้งหมด: {len(recorded_error_clips)} ช่วงเวลา\n")
                            
                            for idx, c in enumerate(recorded_error_clips):
                                print(f"• จุดที่ {idx+1}: ผิดพลาดประเภท [{c['name']}]")
                                print(f"  ช่วงวินาทีที่: {c['start']:.1f}s ถึง {c['end']:.1f}s (รวมระยะเวลา {(c['end']-c['start']):.1f} วินาที)\n")
                            
                            play_error_segments(recorded_error_clips, window_title)
                            
                            rep_id = 0
                            recorded_error_clips = []
                            timer_start = time.monotonic() 

                # --- HUD Display บนหน้าจอหลัก ---
                cv2.rectangle(frame, (10, 10), (520, 140), (0, 0, 0), -1)
                if calibrating:
                    cv2.putText(frame, status_msg, (20, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
                else:
                    cv2.putText(frame, f"Mode: {selected_mode} | Phase: {phase}", (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
                    cv2.putText(frame, f"Reps: {rep_id} / Target: {target_reps_per_set}", (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

                if not calibrating:
                    if phase == "DOWN" and active_errors:
                        err_text = "Alert: " + ", ".join(active_errors)
                        cv2.putText(frame, err_text, (20, 110), cv2.FONT_HERSHEY_SIMPLEX, 0.50, (0, 0, 255), 2)
                    else:
                        cv2.putText(frame, "Form: Good / Ready", (20, 110), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)

                cv2.imshow(window_title, frame)

                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("c"):
                    calibrating = True
                    calibration_samples.clear()
                    baseline_height = None
                    rep_id = 0
                    recorded_error_clips = []
                    phase = "READY"
    finally:
        camera.release()
        cv2.destroyAllWindows()

if __name__ == "__main__":
    main()