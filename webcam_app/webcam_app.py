import cv2
import numpy as np
import os
import time
import requests
import base64
import threading
import face_recognition
import mediapipe as mp

# ─── 1. CONFIG (Optimasi JETE W7 & Akurasi Jarak Jauh) ─────
DATASET_PATH  = "../recognition_engine/dataset_vip"
SERVER_URL    = "http://127.0.0.1:5001"
WIDTH, HEIGHT = 1280, 720

# THRESHOLD: 0.40 
THRESHOLD     = 0.40   
CONF_DETECT   = 0.7    # MediaPipe lebih selektif nyari muka
REPORT_DELAY  = 10     # Cooldown 10 detik (biar orang lewat cepet ketangkep)

# ─── 2. INIT MODEL ────────────────────────────────────────
mp_face_detection = mp.solutions.face_detection
# model_selection=1 khusus buat deteksi jarak jauh (2-5 meter)
face_detector = mp_face_detection.FaceDetection(model_selection=1, min_detection_confidence=CONF_DETECT)

# ─── 3. LOAD DATASET (Single Sample Per Person) ───────────
known_encodings, known_names = [], []
print("─── [STEP 1] LOADING DATASET VIP ───")
for name in sorted(os.listdir(DATASET_PATH)):
    person_dir = os.path.join(DATASET_PATH, name)
    if not os.path.isdir(person_dir): continue
    files = [f for f in os.listdir(person_dir) if f.lower().endswith(('.png', '.jpg', '.jpeg'))]
    if not files: continue
    
    img = cv2.imread(os.path.join(person_dir, files[0]))
    if img is None: continue
    img_rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    
    # num_jitters=10 pas loading biar AI 'hafalan'-nya kuat banget
    enc = face_recognition.face_encodings(img_rgb, num_jitters=10)
    if enc:
        known_encodings.append(enc[0])
        known_names.append(name)
        print(f"  ✅ {name} Terdaftar")

# ─── 4. STATE MANAGEMENT ──────────────────────────────────
lock = threading.Lock()
latest_frame = None
results = []
is_processing = False
last_report = {}

# ─── 5. AI PROCESSING THREAD (The Brain) ──────────────────
def ai_thread():
    global latest_frame, results, is_processing
    while True:
        frame_to_proc = None
        with lock:
            if latest_frame is not None:
                frame_to_proc = latest_frame.copy()
                latest_frame = None # Kosongkan biar gak numpuk
        
        if frame_to_proc is not None:
            is_processing = True
            h, w = frame_to_proc.shape[:2]
            img_rgb = cv2.cvtColor(frame_to_proc, cv2.COLOR_BGR2RGB)
            mp_res = face_detector.process(img_rgb)
            
            new_results = []
            if mp_res.detections:
                for det in mp_res.detections:
                    b = det.location_data.relative_bounding_box
                    x, y, bw, bh = int(b.xmin * w), int(b.ymin * h), int(b.width * w), int(b.height * h)
                    
                    # CROP dengan Padding (Ambil area sedikit lebih luas)
                    pad = 25
                    y1, y2 = max(0, y-pad), min(h, y+bh+pad)
                    x1, x2 = max(0, x-pad), min(w, x+bw+pad)
                    face_crop = img_rgb[y1:y2, x1:x2]
                    
                    if face_crop.size > 0:
                        # UPSCALING: Jika wajah jauh (kecil), perbesar biar detail kacamata tajam
                        if face_crop.shape[0] < 160:
                            face_crop = cv2.resize(face_crop, (160, 160), interpolation=cv2.INTER_CUBIC)
                        
                        face_crop = np.ascontiguousarray(face_crop)
                        encs = face_recognition.face_encodings(face_crop, num_jitters=1)
                        
                        name, conf, is_vip = "Tamu", 0.0, False
                        if encs and known_encodings:
                            dists = face_recognition.face_distance(known_encodings, encs[0])
                            idx = np.argmin(dists)
                            best_dist = dists[idx]
                            
                            if best_dist <= THRESHOLD:
                                name, is_vip = known_names[idx], True
                            conf = round((1 - best_dist) * 100, 2)
                        
                        new_results.append({"box": (x, y, bw, bh), "name": name, "conf": conf, "is_vip": is_vip})
                        
                        # SISTEM SNAPSHOT (Non-Blocking)
                        # Di dalam ai_thread, bagian sistem snapshot
                        if is_vip:
                            now = time.time()
                            if name not in last_report or (now - last_report[name]) > REPORT_DELAY:
                                last_report[name] = now
                                def send_task(n, c, f_rgb):
                                    try:
                                        f_bgr = cv2.cvtColor(f_rgb, cv2.COLOR_RGB2BGR)
                                        _, buf = cv2.imencode('.jpg', f_bgr, [cv2.IMWRITE_JPEG_QUALITY, 70])
                                        img_b64 = base64.b64encode(buf).decode()
                                        
                                        # Kirim data LENGKAP ke server
                                        requests.post(f"{SERVER_URL}/report_to_eo", 
                                                    json={
                                                        "name": n, 
                                                        "score": c, 
                                                        "image": img_b64,
                                                        "source": "Webcam"
                                                    }, timeout=5)
                                        # Kirim push notif ke HP lewat server
                                        requests.post(f"{SERVER_URL}/notify_vip",
                                                    json={"name": n, "score": round(c, 2)},
                                                    timeout=5)
                                    except: pass
                                threading.Thread(target=send_task, args=(name, conf, img_rgb)).start()
            with lock:
                results = new_results
            is_processing = False
        else:
            time.sleep(0.01)

# ─── 6. MAIN LOOP (VERSI FINAL ULFAH) ───────────────────────────
cap = cv2.VideoCapture(0) 
cap.set(cv2.CAP_PROP_FRAME_WIDTH, WIDTH)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT)
cap.set(cv2.CAP_PROP_BUFFERSIZE, 1) 

# Cukup panggil thread SATU kali
threading.Thread(target=ai_thread, daemon=True).start()

print("─── [STEP 2] MONITORING JALAN ───")
p_time = 0

while True:
    ret, frame = cap.read()
    if not ret: break

    # Hitung FPS Layar
    c_time = time.time()
    fps = 1 / (c_time - p_time) if (c_time - p_time) > 0 else 0
    p_time = c_time

    if not is_processing:
        with lock:
            latest_frame = frame.copy()

    with lock:
        current_res = list(results)

    # Gambar kotak deteksi
    for res in current_res:
        x, y, w_box, h_box = res["box"]
        color = (0, 255, 0) if res["is_vip"] else (0, 165, 255)
        cv2.rectangle(frame, (x, y), (x+w_box, y+h_box), color, 2)
        cv2.putText(frame, f"{res['name']} ({res['conf']}%)", (x, y-10), 0, 0.7, color, 2)

    # ─── UI OVERLAY (Tampilan Estetik Kiri Atas) ───
    
    # 1. Kiri Atas: FPS (Tebal)
    cv2.putText(frame, f"FPS: {int(fps)}", (20, 40), 
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
    
    # 2. Kiri Atas (DI BAWAH FPS): Jam (Tipis)
    t_now = time.strftime("%H:%M:%S") 
    cv2.putText(frame, f"{t_now} WIB", (20, 70), 
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
    
    # 3. Kiri Bawah: Instruksi Keluar (Tipis)
    cv2.putText(frame, "Tekan 'q' untuk Berhenti", (20, HEIGHT - 20), 
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)

    # Tampilkan Hasil
    cv2.imshow("VIP Monitoring - JETE W7 1080p", frame)
    
    # Keluar pakai q kecil
    if cv2.waitKey(15) & 0xFF == ord('q'): 
        break

cap.release()
cv2.destroyAllWindows()
threading.Thread(target=ai_thread, daemon=True).start()