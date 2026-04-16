import mysql.connector
import face_recognition
import numpy as np
import os
import cv2
import time
import base64
import requests
import tensorflow as tf
import threading
import mediapipe as mp
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict

app = Flask(__name__)
CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# Konfigurasi path dan parameter sistem
DATASET_PATH   = "./dataset_vip_disabled"
EO_REPORT_PATH = "./eo_reports"
TFLITE_MODEL   = "./yolov8_face.tflite"
THRESHOLD      = 0.40
CONF_THRESHOLD = 0.5
YOLO_SIZE      = 640

if not os.path.exists(EO_REPORT_PATH):
    os.makedirs(EO_REPORT_PATH)

# Konfigurasi koneksi database MySQL
DB_CONFIG = {
    "host":     "127.0.0.1",
    "user":     "root",
    "password": "",
    "database": "vip_detection"
}

# State global untuk data VIP dan threading
known_encodings = []
known_names     = []
executor        = ThreadPoolExecutor(max_workers=4)
sync_lock       = threading.Lock()

# State global untuk kontrol webcam dari mobile
webcam_active    = False
webcam_thread    = None
last_report_wc   = {}
WEBCAM_THRESHOLD = 0.40
WEBCAM_DELAY     = 5

# Inisialisasi MediaPipe untuk deteksi wajah di webcam
mp_face_detection_wc = mp.solutions.face_detection
face_detector_wc = mp_face_detection_wc.FaceDetection(
    model_selection=1, min_detection_confidence=0.7
)

# Load model YOLOv8-face TFLite untuk deteksi wajah di mobile
print("Memuat model TFLite...")
interpreter = tf.lite.Interpreter(model_path=TFLITE_MODEL)
interpreter.allocate_tensors()
input_details  = interpreter.get_input_details()
output_details = interpreter.get_output_details()
print(f"  YOLOv8-face TFLite loaded")
print(f"  Input : {input_details[0]['shape']}")
print(f"  Output: {output_details[0]['shape']}")


def detect_faces_tflite(img_bgr):
    # Deteksi wajah menggunakan YOLOv8-face TFLite dengan NMS sederhana
    orig_h, orig_w = img_bgr.shape[:2]
    img_resized = cv2.resize(img_bgr, (YOLO_SIZE, YOLO_SIZE))
    img_rgb     = cv2.cvtColor(img_resized, cv2.COLOR_BGR2RGB)
    img_input   = img_rgb.astype(np.float32) / 255.0
    img_input   = np.expand_dims(img_input, axis=0)

    interpreter.set_tensor(input_details[0]['index'], img_input)
    interpreter.invoke()
    output = interpreter.get_tensor(output_details[0]['index'])
    output = output[0].T

    boxes_out = []
    for det in output:
        cx, cy, w, h, conf = det[0], det[1], det[2], det[3], det[4]
        if conf < CONF_THRESHOLD:
            continue
        x1 = max(0, int((cx - w / 2) * orig_w))
        y1 = max(0, int((cy - h / 2) * orig_h))
        x2 = min(orig_w, int((cx + w / 2) * orig_w))
        y2 = min(orig_h, int((cy + h / 2) * orig_h))
        if x2 > x1 and y2 > y1:
            boxes_out.append((x1, y1, x2, y2, float(conf)))

    # Non-Maximum Suppression untuk menghilangkan deteksi ganda
    boxes_out.sort(key=lambda x: x[4], reverse=True)
    final_boxes = []
    for box in boxes_out:
        x1, y1, x2, y2, conf = box
        overlap = False
        for fb in final_boxes:
            ix1 = max(x1, fb[0]); iy1 = max(y1, fb[1])
            ix2 = min(x2, fb[2]); iy2 = min(y2, fb[3])
            if ix2 > ix1 and iy2 > iy1:
                inter = (ix2 - ix1) * (iy2 - iy1)
                union = (x2-x1)*(y2-y1) + (fb[2]-fb[0])*(fb[3]-fb[1]) - inter
                if inter / union > 0.4:
                    overlap = True
                    break
        if not overlap:
            final_boxes.append((x1, y1, x2, y2, conf))

    return final_boxes


def initialize_engine():
    # Load dan encode dataset VIP dari folder lokal (fallback jika tidak ada sync QR)
    print("Memulai AI engine...")
    if not os.path.exists(DATASET_PATH):
        print("[INFO] Dataset lokal tidak ditemukan — menunggu sync dari QR Code.")
        return
    if not any(os.path.isdir(os.path.join(DATASET_PATH, d)) for d in os.listdir(DATASET_PATH)):
        print("[INFO] Dataset lokal kosong — menunggu sync dari QR Code.")
        return

    count_vip = 0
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
            for aug_img in [
                img_rgb,
                cv2.flip(img_rgb, 1),
                np.clip(img_rgb.astype(np.float32) * 1.2, 0, 255).astype(np.uint8),
                np.clip(img_rgb.astype(np.float32) * 0.8, 0, 255).astype(np.uint8),
            ]:
                e = face_recognition.face_encodings(aug_img, num_jitters=5)
                if e:
                    encs_per_person.append(e[0])
        if encs_per_person:
            known_encodings.append(np.mean(encs_per_person, axis=0))
            known_names.append(name)
            count_vip += 1
            print(f"  {name}: {len(encs_per_person)} variasi terdaftar")
        else:
            print(f"  {name}: wajah tidak terdeteksi")

    print(f"AI siap: {count_vip} VIP aktif\n")

initialize_engine()


def run_webcam():
    # Thread deteksi wajah via webcam — dijalankan headless tanpa tampilan layar
    global webcam_active
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    print("[WEBCAM] Mulai deteksi...")

    while webcam_active:
        ret, frame = cap.read()
        if not ret:
            break

        h, w = frame.shape[:2]
        img_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_res  = face_detector_wc.process(img_rgb)

        if mp_res.detections:
            for det in mp_res.detections:
                b  = det.location_data.relative_bounding_box
                x  = int(b.xmin * w); y = int(b.ymin * h)
                bw = int(b.width * w); bh = int(b.height * h)

                pad = 25
                y1, y2 = max(0, y-pad), min(h, y+bh+pad)
                x1, x2 = max(0, x-pad), min(w, x+bw+pad)
                face_crop = img_rgb[y1:y2, x1:x2]

                if face_crop.size == 0:
                    continue
                if face_crop.shape[0] < 160:
                    face_crop = cv2.resize(face_crop, (160, 160), interpolation=cv2.INTER_CUBIC)

                face_crop = np.ascontiguousarray(face_crop)
                encs = face_recognition.face_encodings(face_crop, num_jitters=1)

                name, conf, is_vip = "Tamu", 0.0, False
                if encs and known_encodings:
                    dists     = face_recognition.face_distance(known_encodings, encs[0])
                    idx       = np.argmin(dists)
                    best_dist = dists[idx]
                    conf      = round((1 - best_dist) * 100, 2)
                    if best_dist <= WEBCAM_THRESHOLD:
                        name, is_vip = known_names[idx], True

                # Kirim laporan ke server jika VIP terdeteksi (dengan cooldown)
                if is_vip:
                    now = time.time()
                    if name not in last_report_wc or (now - last_report_wc[name]) > WEBCAM_DELAY:
                        last_report_wc[name] = now
                        def send_task(n, c, f_rgb):
                            try:
                                f_bgr = cv2.cvtColor(f_rgb, cv2.COLOR_RGB2BGR)
                                _, buf = cv2.imencode('.jpg', f_bgr, [cv2.IMWRITE_JPEG_QUALITY, 70])
                                img_b64 = base64.b64encode(buf).decode()
                                requests.post("http://127.0.0.1:5001/report_to_eo",
                                    json={"name": n, "score": c, "image": img_b64, "source": "Webcam"},
                                    timeout=5)
                            except: pass
                        threading.Thread(target=send_task, args=(name, conf, img_rgb.copy())).start()

        time.sleep(0.05)

    cap.release()
    print("[WEBCAM] Berhenti.")


@app.route("/identify", methods=["POST"])
def identify():
    # Identifikasi wajah dari gambar yang dikirim aplikasi mobile
    try:
        data       = request.json
        image_data = base64.b64decode(data['image'])
        np_arr     = np.frombuffer(image_data, np.uint8)
        img        = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        if img is None:
            return jsonify({"face_detected": False, "predictions": [], "boxes": []}), 400

        orig_h, orig_w = img.shape[:2]
        face_boxes = detect_faces_tflite(img)

        if not face_boxes:
            return jsonify({"face_detected": False, "predictions": [], "boxes": [],
                            "img_w": orig_w, "img_h": orig_h})

        predictions = []
        boxes       = []
        img_rgb     = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

        for (x1, y1, x2, y2, yolo_conf) in face_boxes:
            if (x2 - x1) < 10 or (y2 - y1) < 10:
                continue
            face_loc = [(y1, x2, y2, x1)]
            encs     = face_recognition.face_encodings(
                            img_rgb, known_face_locations=face_loc, num_jitters=1)

            is_vip     = False
            name       = "Tamu Umum"
            confidence = 0.0

            if encs and known_encodings:
                distances     = face_recognition.face_distance(known_encodings, encs[0])
                best_idx      = int(np.argmin(distances))
                best_distance = float(distances[best_idx])
                confidence    = round((1 - best_distance) * 100, 2)
                if best_distance <= THRESHOLD:
                    is_vip = True
                    name   = known_names[best_idx]
                    predictions.append({"identity": name, "confidence": confidence})
                    print(f"VIP: {name} ({confidence}%)")

            boxes.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                          "name": name, "score": confidence, "is_vip": is_vip})

        return jsonify({"face_detected": True, "predictions": predictions,
                        "boxes": boxes, "img_w": orig_w, "img_h": orig_h})

    except Exception as e:
        print(f"[ERROR identify] {e}")
        return jsonify({"face_detected": False, "predictions": [], "boxes": []}), 500


@app.route("/report_to_eo", methods=["POST"])
def report_to_eo():
    # Terima hasil deteksi dari mobile/webcam, simpan foto dan data ke MySQL
    try:
        data      = request.json
        name      = data.get('name', 'Unknown')
        score     = data.get('score', 0)
        image_b64 = data.get('image')
        source    = data.get('source', 'Unknown_Source')

        if not image_b64:
            return jsonify({"status": "error", "message": "No image data"}), 400

        REPORTS_DIR = 'reports'
        if not os.path.exists(REPORTS_DIR):
            os.makedirs(REPORTS_DIR)

        now       = datetime.now()
        timestamp = now.strftime("%Y%m%d_%H%M%S")
        filename  = f"{timestamp}_{source}_{name}.jpg"
        filepath  = os.path.join(REPORTS_DIR, filename)

        img_data = base64.b64decode(image_b64)
        with open(filepath, "wb") as f:
            f.write(img_data)

        # Simpan ke folder legacy eo_reports (untuk kompatibilitas sistem lama)
        try:
            date_path = os.path.join(EO_REPORT_PATH, now.strftime("%d-%m-%Y"))
            vip_folder = os.path.join(date_path, name)
            os.makedirs(vip_folder, exist_ok=True)
            legacy_filename = f"{name}_{score}_{source}_{int(time.time())}.jpg"
            with open(os.path.join(vip_folder, legacy_filename), "wb") as f_legacy:
                f_legacy.write(img_data)
        except: pass

        # Simpan ke database MySQL
        try:
            conn   = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM vip_guests WHERE name = %s LIMIT 1", (name,))
            vip          = cursor.fetchone()
            vip_guest_id = vip[0] if vip else None
            cursor.execute("""
                INSERT INTO face_detections
                    (vip_guest_id, vip_name, confidence, source, image_capture_path)
                VALUES (%s, %s, %s, %s, %s)
            """, (vip_guest_id, name, score, source, filepath))
            conn.commit()
            cursor.close()
            conn.close()
            print(f"Tersimpan ke MySQL: {name} ({source})")
        except Exception as e_db:
            print(f"Gagal simpan ke MySQL: {e_db}")

        print(f"Report berhasil: {filename}")
        socketio.emit("new_vip_detected", {"name": name, "score": score, "source": source})
        return jsonify({"status": "success", "file": filename}), 200

    except Exception as e:
        print(f"[ERROR report_to_eo] {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/get_vip_encodings", methods=["GET"])
def get_vip_encodings():
    # Kirim encoding VIP ke webcam_app.py saat startup (sync data)
    try:
        vips = [{"name": name, "encoding": enc.tolist()}
                for name, enc in zip(known_names, known_encodings)]
        return jsonify({"status": "success", "vip_count": len(vips), "vips": vips})
    except Exception as e:
        print(f"[ERROR get_vip_encodings] {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/get_attendance", methods=["GET"])
def get_attendance():
    # Ambil riwayat deteksi dari MySQL, kelompokkan by tanggal dan nama VIP
    try:
        conn   = mysql.connector.connect(**DB_CONFIG)
        cursor = conn.cursor(dictionary=True)
        cursor.execute("""
            SELECT vip_name, confidence, source, image_capture_path, detected_at
            FROM face_detections
            ORDER BY detected_at DESC
        """)
        rows = cursor.fetchall()
        cursor.close()
        conn.close()

        grouped = defaultdict(lambda: defaultdict(list))
        for row in rows:
            tanggal = row["detected_at"].strftime("%d-%m-%Y")
            nama    = row["vip_name"]
            jam     = row["detected_at"].strftime("%H:%M:%S")
            grouped[tanggal][nama].append({
                "skor":     round(row["confidence"], 2) if row["confidence"] else "??",
                "jam":      jam,
                "source":   row["source"],
                "foto_url": f"/reports/{os.path.basename(row['image_capture_path'])}"
                            if row["image_capture_path"] else None
            })

        riwayat = []
        for tanggal, vips in grouped.items():
            vip_list = [{"nama": nama, "fotos": fotos,
                         "latest_foto": fotos[0]["foto_url"],
                         "jam_pertama": fotos[-1]["jam"]}
                        for nama, fotos in vips.items()]
            riwayat.append({"tanggal": tanggal, "vips": vip_list})

        return jsonify(riwayat)

    except Exception as e:
        print(f"[ERROR attendance] {e}")
        return jsonify([])


@app.route('/reports/<path:filepath>')
def serve_report_image(filepath):
    # Serve foto hasil deteksi untuk ditampilkan di aplikasi mobile
    return send_from_directory('reports', filepath)


@app.route('/eo_reports/<path:filepath>')
def serve_image(filepath):
    # Serve foto dari folder legacy eo_reports
    return send_from_directory(EO_REPORT_PATH, filepath)


@app.route("/reload", methods=["POST"])
def reload():
    # Reload ulang dataset VIP dari folder lokal
    global known_encodings, known_names
    known_encodings = []
    known_names     = []
    initialize_engine()
    return jsonify({"status": "reloaded", "vip_count": len(known_names)})


@app.route("/sync_vip", methods=["POST"])
def sync_vip():
    # Sync data VIP dari mobile via JWT embedding
    try:
        global known_encodings, known_names
        data = request.json
        vips = data.get('vips', [])
        if not vips:
            return jsonify({"status": "error", "message": "Data VIP kosong"}), 400

        known_encodings = []
        known_names     = []
        for vip in vips:
            name     = vip.get('name', '').strip()
            encoding = vip.get('encoding', [])
            if not name or len(encoding) != 128:
                continue
            known_names.append(name)
            known_encodings.append(np.array(encoding, dtype=np.float64))
            print(f"  Sync VIP: {name}")

        print(f"Sync selesai: {len(known_names)} VIP aktif")
        return jsonify({"status": "success", "vip_count": len(known_names), "vip_names": known_names})

    except Exception as e:
        print(f"[ERROR sync_vip] {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route("/sync_vip_from_namira", methods=["POST"])
def sync_vip_from_namira():
    # Sync data VIP dari website EO (Namira) via photo_url
    if not sync_lock.acquire(blocking=False):
        return jsonify({"status": "error", "message": "Sync sedang berjalan, harap tunggu"}), 429
    try:
        global known_encodings, known_names
        data = request.json
        vips = data.get('vips', [])
        if not vips:
            return jsonify({"status": "error", "message": "Data VIP kosong"}), 400

        new_encodings = []
        new_names     = []
        for vip in vips:
            name      = vip.get('name', '').strip()
            photo_url = vip.get('photo_url', '').strip()
            if not name or not photo_url:
                continue
            try:
                img_response = requests.get(photo_url, timeout=10)
                img_response.raise_for_status()
                np_arr  = np.frombuffer(img_response.content, np.uint8)
                img_cv  = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
                if img_cv is None:
                    continue
                img_rgb = cv2.cvtColor(img_cv, cv2.COLOR_BGR2RGB)
                enc     = face_recognition.face_encodings(img_rgb, num_jitters=5)
                if enc:
                    new_encodings.append(enc[0])
                    new_names.append(name)
                    print(f"  Sync Namira VIP: {name}")
            except Exception as e_vip:
                print(f"  Error VIP {name}: {e_vip}")
                continue

        if not new_encodings:
            return jsonify({"status": "error", "message": "Tidak ada VIP berhasil di-encode"}), 400

        known_encodings = new_encodings
        known_names     = new_names
        print(f"Sync Namira selesai: {len(known_names)} VIP aktif")
        return jsonify({"status": "success", "vip_count": len(known_names), "vip_names": known_names})

    except Exception as e:
        print(f"[ERROR sync_vip_from_namira] {e}")
        return jsonify({"status": "error", "message": str(e)}), 500
    finally:
        sync_lock.release()


@app.route("/webcam_status", methods=["GET"])
def get_webcam_status():
    # Cek status webcam (aktif/tidak)
    return jsonify({"active": webcam_active})


@socketio.on("connect")
def handle_connect():
    print(f"Client terkoneksi: {request.sid}")


@socketio.on("disconnect")
def handle_disconnect():
    print(f"Client disconnect: {request.sid}")


@socketio.on("start_webcam")
def handle_start_webcam():
    # Aktifkan webcam dari mobile via Socket.IO
    global webcam_active, webcam_thread
    if not webcam_active:
        webcam_active = True
        webcam_thread = threading.Thread(target=run_webcam, daemon=True)
        webcam_thread.start()
        print("[WEBCAM] Diaktifkan dari Mobile")
    emit("webcam_status", {"status": "active"}, broadcast=True)


@socketio.on("stop_webcam")
def handle_stop_webcam():
    # Nonaktifkan webcam dari mobile via Socket.IO
    global webcam_active
    webcam_active = False
    print("[WEBCAM] Dinonaktifkan dari Mobile")
    emit("webcam_status", {"status": "inactive"}, broadcast=True)


if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5001, debug=False, use_reloader=False)