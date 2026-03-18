import cv2
import numpy as np
import os
import time
import requests
import base64
import threading
import face_recognition
from retinaface import RetinaFace
from ultralytics import YOLO
from datetime import datetime

# ─── CONFIG ───────────────────────────────────────────────
DATASET_PATH  = "../recognition_engine/dataset_vip"
SERVER_URL    = "http://127.0.0.1:5001"
THRESHOLD     = 0.38   # jarak max untuk VIP (lebih ketat)
CONF_YOLO     = 0.3    # confidence minimum YOLO
COOLDOWN_SEC  = 10     # cooldown report per VIP
RESIZE_W      = 640    # resize untuk YOLO

# ─── LOAD MODEL ───────────────────────────────────────────
print("─── MEMUAT MODEL ───")
yolo = YOLO("yolo11n.pt")
print("  ✅ YOLOv11 loaded")
print("  ✅ RetinaFace akan load saat pertama deteksi\n")

# ─── LOAD DATASET ─────────────────────────────────────────
print("─── MEMUAT DATASET VIP ───")
known_encodings = []
known_names     = []

for name in sorted(os.listdir(DATASET_PATH)):
    person_dir = os.path.join(DATASET_PATH, name)
    if not os.path.isdir(person_dir):
        continue

    files = [f for f in os.listdir(person_dir)
             if f.lower().endswith(('.png', '.jpg', '.jpeg'))]

    encs_per_person = []
    for file in files:
        img_cv = cv2.imread(os.path.join(person_dir, file))
        if img_cv is None:
            continue
        img_rgb = cv2.cvtColor(img_cv, cv2.COLOR_BGR2RGB)
        encs = face_recognition.face_encodings(img_rgb, num_jitters=1)
        if encs:
            encs_per_person.append(encs[0])

    if encs_per_person:
        avg_enc = np.mean(encs_per_person, axis=0)
        known_encodings.append(avg_enc)
        known_names.append(name)
        print(f"  ✅ {name}: {len(encs_per_person)} foto → 1 embedding")
    else:
        print(f"  ⚠️  {name}: tidak ada wajah terdeteksi")

print(f"─── DATASET SIAP: {len(known_names)} VIP ───\n")


# ─── FUNGSI: IDENTIFY ─────────────────────────────────────
def identify_face(face_img_rgb):
    try:
        encs = face_recognition.face_encodings(face_img_rgb)
        if not encs or not known_encodings:
            return None, 0.0
        distances = face_recognition.face_distance(known_encodings, encs[0])
        best_idx  = int(np.argmin(distances))
        best_dist = float(distances[best_idx])
        conf      = round((1 - best_dist) * 100, 2)
        if best_dist <= THRESHOLD:
            return known_names[best_idx], conf
        return None, conf
    except:
        return None, 0.0


# ─── FUNGSI: REPORT ───────────────────────────────────────
last_report = {}

def report_to_server(name, conf, frame):
    now = time.time()
    if name in last_report and (now - last_report[name]) < COOLDOWN_SEC:
        return
    last_report[name] = now
    try:
        _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 60])
        img_b64   = base64.b64encode(buffer).decode('utf-8')
        requests.post(f"{SERVER_URL}/report_to_eo", json={
            "name": name, "score": conf, "image": img_b64
        }, timeout=3)
        print(f"[REPORT] {name} ({conf}%) → server")
    except Exception as e:
        print(f"[ERROR report] {e}")


# ─── THREADING STATE ──────────────────────────────────────
# Shared state antara main thread dan processing thread
lock         = threading.Lock()
latest_frame = None       # frame terbaru dari kamera
results      = []         # hasil deteksi terbaru
is_processing = False     # flag sedang diproses


# ─── PROCESSING THREAD ────────────────────────────────────
def processing_thread():
    global latest_frame, results, is_processing

    while True:
        # Ambil frame terbaru
        with lock:
            if latest_frame is None:
                time.sleep(0.01)
                continue
            frame = latest_frame.copy()
            latest_frame = None  # reset supaya tidak proses frame sama 2x

        is_processing = True
        new_results   = []

        # ── 1. Resize untuk YOLO ──
        h, w  = frame.shape[:2]
        scale = RESIZE_W / w
        small = cv2.resize(frame, (RESIZE_W, int(h * scale)))

        # ── 2. YOLO deteksi orang ──
        yolo_results = yolo(small, classes=[0], conf=CONF_YOLO, verbose=False)

        for result in yolo_results:
            for box in result.boxes:
                sx1, sy1, sx2, sy2 = map(int, box.xyxy[0])
                px1 = int(sx1 / scale); py1 = int(sy1 / scale)
                px2 = int(sx2 / scale); py2 = int(sy2 / scale)

                # Crop area kepala 45% atas
                head_h    = int((py2 - py1) * 0.45)
                head_y2   = py1 + head_h
                head_crop = frame[py1:head_y2, px1:px2]

                if head_crop.size == 0 or head_crop.shape[0] < 20 or head_crop.shape[1] < 20:
                    continue

                # ── 3. RetinaFace deteksi wajah ──
                try:
                    faces = RetinaFace.detect_faces(head_crop)
                except:
                    faces = {}

                if not isinstance(faces, dict) or len(faces) == 0:
                    new_results.append({
                        "box": (px1, py1, px2, py2),
                        "face_box": None,
                        "name": None, "conf": 0.0, "is_vip": False
                    })
                    continue

                print(f"[CAM] {len(faces)} wajah terdeteksi")

                for face_key, face_data in faces.items():
                    fx1, fy1, fx2, fy2 = face_data["facial_area"]

                    ax1 = max(0, px1 + fx1)
                    ay1 = max(0, py1 + fy1)
                    ax2 = min(frame.shape[1], px1 + fx2)
                    ay2 = min(frame.shape[0], py1 + fy2)

                    if ax2 <= ax1 or ay2 <= ay1:
                        continue

                    face_rgb = cv2.cvtColor(frame[ay1:ay2, ax1:ax2], cv2.COLOR_BGR2RGB)
                    if face_rgb.size == 0:
                        continue

                    # ── 4. Identify ──
                    vip_name, conf = identify_face(face_rgb)

                    new_results.append({
                        "box":      (px1, py1, px2, py2),
                        "face_box": (ax1, ay1, ax2, ay2),
                        "name":     vip_name,
                        "conf":     conf,
                        "is_vip":   vip_name is not None
                    })

                    if vip_name:
                        print(f"✅ VIP: {vip_name} ({conf}%)")
                        report_to_server(vip_name, conf, frame)
                    else:
                        print(f"❌ Tamu ({conf:.0f}%)")

        # Update hasil
        with lock:
            results = new_results

        is_processing = False


# ─── MAIN THREAD (display) ────────────────────────────────
print("─── MEMBUKA KAMERA ───")
print("Tekan 'q' untuk keluar\n")

cap = cv2.VideoCapture(1)
if not cap.isOpened():
    print("[WARN] Kamera 1 tidak ditemukan, coba kamera 0...")
    cap = cv2.VideoCapture(0)

cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
cap.set(cv2.CAP_PROP_FPS, 30)

# Start processing thread
t = threading.Thread(target=processing_thread, daemon=True)
t.start()

frame_count = 0
fps_time    = time.time()
fps         = 0

while True:
    ret, frame = cap.read()
    if not ret:
        print("[ERROR] Gagal baca frame")
        break

    frame_count += 1

    # Hitung FPS
    if frame_count % 10 == 0:
        fps = 10 / (time.time() - fps_time + 1e-6)
        fps_time = time.time()

    # Kirim frame ke processing thread setiap 3 frame
    if frame_count % 3 == 0 and not is_processing:
        with lock:
            latest_frame = frame.copy()

    # Ambil hasil terbaru
    with lock:
        current_results = list(results)

    # ── Gambar hasil di display ──
    display = frame.copy()
    for res in current_results:
        px1, py1, px2, py2 = res["box"]

        if res["face_box"]:
            ax1, ay1, ax2, ay2 = res["face_box"]
            if res["is_vip"]:
                color = (0, 230, 118)
                label = f"VIP: {res['name']} ({res['conf']}%)"
            else:
                color = (0, 145, 255)
                label = f"Tamu ({res['conf']:.0f}%)"

            cv2.rectangle(display, (ax1, ay1), (ax2, ay2), color, 2)
            cv2.rectangle(display, (ax1, ay1 - 28), (ax2, ay1), color, -1)
            cv2.putText(display, label, (ax1 + 4, ay1 - 7),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1)
        else:
            cv2.rectangle(display, (px1, py1), (px2, py2), (120, 120, 120), 1)

    # ── Info overlay ──
    status = "Memproses..." if is_processing else "Siap"
    cv2.putText(display, f"FPS: {fps:.1f} | {status}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    cv2.putText(display, datetime.now().strftime("%H:%M:%S"), (10, 60),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)
    cv2.putText(display, f"VIP: {len(known_names)} terdaftar | Threshold: {THRESHOLD}", (10, 90),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (200, 200, 200), 1)
    cv2.putText(display, "q = keluar", (10, display.shape[0] - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (150, 150, 150), 1)

    cv2.imshow("VIP Detection - Webcam", display)

    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()
print("─── SELESAI ───")
