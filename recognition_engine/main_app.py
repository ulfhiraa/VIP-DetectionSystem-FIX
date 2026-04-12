import face_recognition
import numpy as np
import os
import cv2
import time
import base64
import tensorflow as tf
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from flask_socketio import SocketIO, emit
from datetime import datetime
import requests
from concurrent.futures import ThreadPoolExecutor

app = Flask(__name__)
CORS(app)
socketio = SocketIO(app, cors_allowed_origins="*")

# ─── CONFIG ───────────────────────────────────────────────
DATASET_PATH   = "./dataset_vip"
EO_REPORT_PATH = "./eo_reports"
TFLITE_MODEL   = "./yolov8_face.tflite"
THRESHOLD      = 0.40
CONF_THRESHOLD = 0.5
YOLO_SIZE      = 640

if not os.path.exists(EO_REPORT_PATH):
    os.makedirs(EO_REPORT_PATH)

# ─── GLOBAL STATE ─────────────────────────────────────────
known_encodings = []
known_names     = []
executor        = ThreadPoolExecutor(max_workers=4)

# ─── LOAD TFLITE MODEL ────────────────────────────────────
print("─── MEMUAT MODEL TFLITE ───")
interpreter = tf.lite.Interpreter(model_path=TFLITE_MODEL)
interpreter.allocate_tensors()
input_details  = interpreter.get_input_details()
output_details = interpreter.get_output_details()
print(f"  ✅ YOLOv8-face TFLite loaded")
print(f"  Input : {input_details[0]['shape']}")
print(f"  Output: {output_details[0]['shape']}")


# ─── YOLO FACE DETECTION (TFLite) ─────────────────────────
def detect_faces_tflite(img_bgr):
    orig_h, orig_w = img_bgr.shape[:2]

    img_resized = cv2.resize(img_bgr, (YOLO_SIZE, YOLO_SIZE))
    img_rgb     = cv2.cvtColor(img_resized, cv2.COLOR_BGR2RGB)
    img_input   = img_rgb.astype(np.float32) / 255.0
    img_input   = np.expand_dims(img_input, axis=0)

    interpreter.set_tensor(input_details[0]['index'], img_input)
    interpreter.invoke()
    output = interpreter.get_tensor(output_details[0]['index'])
    output = output[0].T  # [8400, 5]

    boxes_out = []
    for det in output:
        cx, cy, w, h, conf = det[0], det[1], det[2], det[3], det[4]
        if conf < CONF_THRESHOLD:
            continue

        x1 = int((cx - w / 2) * orig_w)
        y1 = int((cy - h / 2) * orig_h)
        x2 = int((cx + w / 2) * orig_w)
        y2 = int((cy + h / 2) * orig_h)

        x1 = max(0, x1); y1 = max(0, y1)
        x2 = min(orig_w, x2); y2 = min(orig_h, y2)

        if x2 > x1 and y2 > y1:
            boxes_out.append((x1, y1, x2, y2, float(conf)))

    # NMS sederhana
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


# ─── INIT: LOAD & AVERAGE ENCODING PER VIP ───────────────
def initialize_engine():
    print("─── MEMULAI AI ENGINE ───")
    if not os.path.exists(DATASET_PATH):
        print("[WARN] Dataset folder tidak ditemukan!")
        return

    count_vip   = 0
    total_faces = 0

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
            avg_enc = np.mean(encs_per_person, axis=0)
            known_encodings.append(avg_enc)
            known_names.append(name)
            count_vip  += 1
            total_faces += len(encs_per_person)
            print(f"  ✅ {name}: {len(encs_per_person)} variasi → 1 embedding rata-rata")
        else:
            print(f"  ⚠️  {name}: tidak ada wajah terdeteksi")

    print(f"─── AI SIAP: {count_vip} VIP, dari {total_faces} variasi foto ───\n")

initialize_engine()


# ─── ENDPOINT: IDENTIFY ───────────────────────────────────
@app.route("/identify", methods=["POST"])
def identify():
    try:
        data       = request.json
        image_data = base64.b64decode(data['image'])
        np_arr     = np.frombuffer(image_data, np.uint8)
        img        = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        if img is None:
            return jsonify({"face_detected": False, "predictions": [], "boxes": []}), 400

        orig_h, orig_w = img.shape[:2]

        # ── 1. Deteksi wajah ──
        face_boxes = detect_faces_tflite(img)

        if not face_boxes:
            return jsonify({"face_detected": False, "predictions": [], "boxes": [],
                            "img_w": orig_w, "img_h": orig_h})

        # ── 2. Recognition tiap wajah ──
        predictions = []
        boxes       = []
        img_rgb     = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

        for (x1, y1, x2, y2, yolo_conf) in face_boxes:
            if (x2 - x1) < 10 or (y2 - y1) < 10:
                continue

            face_loc = [(y1, x2, y2, x1)]
            encs     = face_recognition.face_encodings(
                            img_rgb,
                            known_face_locations=face_loc,
                            num_jitters=1
                       )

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
                    print(f"✅ VIP: {name} ({confidence}%)")

            boxes.append({
                "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                "name": name, "score": confidence, "is_vip": is_vip
            })

        return jsonify({
            "face_detected": True,
            "predictions":   predictions,
            "boxes":         boxes,
            "img_w":         orig_w,
            "img_h":         orig_h
        })

    except Exception as e:
        print(f"[ERROR identify] {e}")
        return jsonify({"face_detected": False, "predictions": [], "boxes": []}), 500


# ─── ENDPOINT: REPORT TO EO (VERSI RAPI & URUT) ───────────
@app.route("/report_to_eo", methods=["POST"])
def report_to_eo():
    try:
        data = request.json
        name = data.get('name', 'Unknown')
        score = data.get('score', 0)
        image_b64 = data.get('image')
        # Menangkap sumber: "Webcam" atau "Mobile"
        source = data.get('source', 'Unknown_Source') 

        if not image_b64:
            return jsonify({"status": "error", "message": "No image data"}), 400

        # Folder penyimpanan utama
        REPORTS_DIR = 'reports'
        if not os.path.exists(REPORTS_DIR):
            os.makedirs(REPORTS_DIR)

        # 1. Buat Timestamp agar urut otomatis di folder (Tahun-Bulan-Hari_Jam-Menit-Detik)
        now = datetime.now()
        timestamp = now.strftime("%Y%m%d_%H%M%S")

        # 2. Rakit nama file yang sangat informatif
        # Contoh: 20260407_210510_Webcam_Ulfah.jpg
        filename = f"{timestamp}_{source}_{name}.jpg"
        filepath = os.path.join(REPORTS_DIR, filename)

        # 3. Decode dan Simpan
        img_data = base64.b64decode(image_b64)
        with open(filepath, "wb") as f:
            f.write(img_data)

        # 4. (Tetap simpan ke sistem absensi lama agar fitur Log Kehadiran di HP gak rusak)
        try:
            date_folder = now.strftime("%d-%m-%Y")
            date_path = os.path.join(EO_REPORT_PATH, date_folder)
            os.makedirs(date_path, exist_ok=True)
            vip_folder = os.path.join(date_path, name)
            os.makedirs(vip_folder, exist_ok=True)
            legacy_filename = f"{name}_{score}_{source}_{int(time.time())}.jpg"
            with open(os.path.join(vip_folder, legacy_filename), "wb") as f_legacy:
                f_legacy.write(img_data)
        except: pass

        print(f"✅ Report Berhasil: {filename} (Source: {source})")
        return jsonify({"status": "success", "file": filename}), 200

    except Exception as e:
        print(f"❌ Error report_to_eo: {str(e)}")
        return jsonify({"status": "error", "message": str(e)}), 500


# ─── ENDPOINT: GET ATTENDANCE ─────────────────────────────
@app.route("/get_attendance", methods=["GET"])
def get_attendance():
    try:
        riwayat = []
        if not os.path.exists(EO_REPORT_PATH):
            return jsonify(riwayat)

        # Folder tanggal diurutkan terbaru dulu (Z→A karena format DD-MM-YYYY)
        date_folders = sorted(
            [d for d in os.listdir(EO_REPORT_PATH)
             if os.path.isdir(os.path.join(EO_REPORT_PATH, d))],
            reverse=True
        )

        for date_str in date_folders:
            date_path = os.path.join(EO_REPORT_PATH, date_str)

            # ✅ VIP folder diurutkan alphabetical A→Z berdasarkan nama
            vip_folders = sorted(
                [v for v in os.listdir(date_path)
                 if os.path.isdir(os.path.join(date_path, v))],
                key=lambda x: x.lower()
            )
            vip_list = []

            for vip_name in vip_folders:
                vip_path = os.path.join(date_path, vip_name)

                # ✅ Parse dulu semua file, lalu sort by unix timestamp (terbaru di atas)
                raw_files = [f for f in os.listdir(vip_path)
                             if f.lower().endswith(('.png', '.jpg', '.jpeg'))]
                if not raw_files:
                    continue

                def parse_foto(f):
                    """Parse nama file → dict. Format: {name}_{score}_{source}_{ts}.jpg"""
                    skor   = "??"
                    jam    = "--:--:--"
                    source = "?"
                    ts_int = 0
                    try:
                        name_no_ext = f.rsplit('.', 1)[0]
                        parts       = name_no_ext.split('_')
                        # parts[-1] selalu unix timestamp (integer)
                        ts_int = int(parts[-1])
                        jam    = datetime.fromtimestamp(ts_int).strftime("%H:%M:%S")
                        if len(parts) >= 4:
                            # format baru: name_score_source_timestamp
                            source = parts[-2]          # "Mobile" / "Webcam"
                            skor   = parts[-3]
                        elif len(parts) >= 3:
                            # format lama: name_score_timestamp
                            skor = parts[-2]
                    except Exception:
                        pass
                    return {
                        "skor":     skor,
                        "jam":      jam,
                        "source":   source,
                        "ts":       ts_int,
                        "foto_url": f"/eo_reports/{date_str}/{vip_name}/{f}"
                    }

                # Sort by timestamp terbaru dulu (bukan by nama file!)
                foto_data = sorted(
                    [parse_foto(f) for f in raw_files],
                    key=lambda x: x["ts"],
                    reverse=True  # terbaru di index 0
                )

                # foto_data[0]  = foto terbaru (sort by ts desc)
                # foto_data[-1] = foto pertama = jam kedatangan
                # Hapus field "ts" sebelum dikirim ke frontend
                for fd in foto_data:
                    fd.pop("ts", None)

                vip_list.append({
                    "nama":        vip_name,
                    "fotos":       foto_data,
                    "latest_foto": foto_data[0]["foto_url"],
                    "jam_pertama": foto_data[-1]["jam"]
                })

            if vip_list:
                riwayat.append({"tanggal": date_str, "vips": vip_list})

        return jsonify(riwayat)
    except Exception as e:
        print(f"[ERROR attendance] {e}")
        return jsonify([])


# ─── ENDPOINT: SERVE IMAGE ────────────────────────────────
@app.route('/eo_reports/<path:filepath>')
def serve_image(filepath):
    return send_from_directory(EO_REPORT_PATH, filepath)



# ─── GLOBAL: SIMPAN PUSH TOKEN & NOTIF QUEUE ─────────────
push_tokens = set()
pending_notifications = []  # Antrian notif dari webcam untuk di-poll HP

# ─── ENDPOINT: REGISTER EXPO PUSH TOKEN ───────────────────
@app.route("/register_token", methods=["POST"])
def register_token():
    try:
        token = request.json.get("token", "").strip()
        if token:
            push_tokens.add(token)
            print(f"✅ Push token terdaftar: {token}")
            return jsonify({"status": "ok", "total": len(push_tokens)})
        return jsonify({"status": "invalid token"}), 400
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


# ─── ENDPOINT: NOTIFY VIP (dipanggil webcam) ──────────────
@app.route("/notify_vip", methods=["POST"])
def notify_vip():
    try:
        data = request.json
        # Ambil data dari webcam_app.py
        name = data.get("name", "Unknown")
        score = data.get("score", 0)
        
        # Kirim secara instan ke HP via WebSocket
        socketio.emit('new_vip_detected', {
            'name': name,
            'score': score,
            'timestamp': datetime.now().strftime("%H:%M:%S")
        })
        
        print(f"  🚀 [WebSocket] Notifikasi instan dikirim: {name}")
        return jsonify({"status": "success", "message": "Notification broadcasted"})
    except Exception as e:
        print(f"[ERROR notify_vip] {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


# ─── ENDPOINT: POLL NOTIF (dipanggil HP setiap 3 detik) ───
@app.route("/poll_notifications", methods=["GET"])
def poll_notifications():
    # Ambil notif yang belum kadaluarsa (< 30 detik)
    now = time.time()
    fresh = [n for n in pending_notifications if now - n["time"] < 30]
    pending_notifications.clear()
    return jsonify({"notifications": fresh})

# ─── ENDPOINT: RELOAD DATASET ─────────────────────────────
@app.route("/reload", methods=["POST"])
def reload():
    global known_encodings, known_names
    known_encodings = []
    known_names     = []
    initialize_engine()
    return jsonify({"status": "reloaded", "vip_count": len(known_names)})

# ─── ENDPOINT: SYNC VIP FROM MOBILE (JWT embedding) ──────
@app.route("/sync_vip", methods=["POST"])
def sync_vip():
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
                print(f"[SYNC] Skip VIP tidak valid: {name}")
                continue

            known_names.append(name)
            known_encodings.append(np.array(encoding, dtype=np.float64))
            print(f"  ✅ Sync VIP: {name}")

        print(f"─── SYNC SELESAI: {len(known_names)} VIP aktif ───")
        return jsonify({
            "status":    "success",
            "vip_count": len(known_names),
            "vip_names": known_names
        })

    except Exception as e:
        print(f"[ERROR sync_vip] {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

# ─── RUN ──────────────────────────────────────────────────
if __name__ == "__main__":
    # app.run(host="0.0.0.0", port=5001, debug=False, threaded=True)
    socketio.run(app, host="0.0.0.0", port=5001, debug=False)