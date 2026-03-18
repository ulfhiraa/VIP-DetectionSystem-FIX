import face_recognition
import numpy as np
import os
import cv2
import time
import base64
import tensorflow as tf
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

app = Flask(__name__)
CORS(app)

# ─── CONFIG ───────────────────────────────────────────────
DATASET_PATH   = "./dataset_vip"
EO_REPORT_PATH = "./eo_reports"
TFLITE_MODEL   = "./yolov8_face.tflite"
THRESHOLD      = 0.38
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
            encs = face_recognition.face_encodings(img_rgb, num_jitters=2)
            if encs:
                encs_per_person.append(encs[0])

        if encs_per_person:
            avg_enc = np.mean(encs_per_person, axis=0)
            known_encodings.append(avg_enc)
            known_names.append(name)
            count_vip  += 1
            total_faces += len(encs_per_person)
            print(f"  ✅ {name}: {len(encs_per_person)} foto → 1 embedding rata-rata")
        else:
            print(f"  ⚠️  {name}: tidak ada wajah terdeteksi")

    print(f"─── AI SIAP: {count_vip} VIP, dari {total_faces} foto ───\n")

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


# ─── ENDPOINT: REPORT TO EO ───────────────────────────────
@app.route("/report_to_eo", methods=["POST"])
def report_to_eo():
    try:
        data       = request.json
        name       = data.get('name', 'Unknown')
        score      = data.get('score', 0)
        image_data = base64.b64decode(data['image'])
        np_arr     = np.frombuffer(image_data, np.uint8)
        img_cv     = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        date_folder = datetime.now().strftime("%d-%m-%Y")
        date_path   = os.path.join(EO_REPORT_PATH, date_folder)
        os.makedirs(date_path, exist_ok=True)

        vip_folder = os.path.join(date_path, name)
        os.makedirs(vip_folder, exist_ok=True)

        filename = f"{name}_{score}_{int(time.time())}.jpg"
        cv2.imwrite(os.path.join(vip_folder, filename), img_cv)
        print(f"[REPORT] {name} ({score}%) masuk")

        return jsonify({"status": "success"})
    except Exception as e:
        print(f"[ERROR report] {e}")
        return jsonify({"status": "error"}), 500


# ─── ENDPOINT: GET ATTENDANCE ─────────────────────────────
@app.route("/get_attendance", methods=["GET"])
def get_attendance():
    try:
        riwayat = []
        if not os.path.exists(EO_REPORT_PATH):
            return jsonify(riwayat)

        date_folders = sorted(
            [d for d in os.listdir(EO_REPORT_PATH)
             if os.path.isdir(os.path.join(EO_REPORT_PATH, d))],
            reverse=True
        )

        for date_str in date_folders:
            date_path   = os.path.join(EO_REPORT_PATH, date_str)
            vip_folders = [v for v in os.listdir(date_path)
                           if os.path.isdir(os.path.join(date_path, v))]
            vip_list = []

            for vip_name in vip_folders:
                vip_path = os.path.join(date_path, vip_name)
                files    = sorted(
                    [f for f in os.listdir(vip_path)
                     if f.lower().endswith(('.png', '.jpg', '.jpeg'))],
                    reverse=True
                )
                if not files:
                    continue

                foto_data = []
                for f in files:
                    try:
                        parts = f.rsplit('_', 2)
                        skor  = parts[1] if len(parts) == 3 else "??"
                    except Exception:
                        skor = "??"
                    try:
                        ts  = int(parts[2].split('.')[0])
                        jam = datetime.fromtimestamp(ts).strftime("%H:%M:%S")
                    except Exception:
                        jam = "--:--:--"

                    foto_data.append({
                        "skor": skor, "jam": jam,
                        "foto_url": f"/eo_reports/{date_str}/{vip_name}/{f}"
                    })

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


# ─── ENDPOINT: RELOAD DATASET ─────────────────────────────
@app.route("/reload", methods=["POST"])
def reload():
    global known_encodings, known_names
    known_encodings = []
    known_names     = []
    initialize_engine()
    return jsonify({"status": "reloaded", "vip_count": len(known_names)})


# ─── RUN ──────────────────────────────────────────────────
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=False, threaded=True)


# LOG BELUM BERSIH
#  import face_recognition
# import numpy as np
# import os
# import cv2
# import time
# import base64
# import tensorflow as tf
# from flask import Flask, request, jsonify, send_from_directory
# from flask_cors import CORS
# from datetime import datetime
# from concurrent.futures import ThreadPoolExecutor

# app = Flask(__name__)
# CORS(app)

# # ─── CONFIG ───────────────────────────────────────────────
# DATASET_PATH   = "./dataset_vip"
# EO_REPORT_PATH = "./eo_reports"
# TFLITE_MODEL   = "./yolov8_face.tflite"
# THRESHOLD      = 0.38   # jarak max untuk VIP
# CONF_THRESHOLD = 0.5    # confidence minimum YOLOv8 deteksi wajah
# YOLO_SIZE      = 640    # input size YOLOv8

# if not os.path.exists(EO_REPORT_PATH):
#     os.makedirs(EO_REPORT_PATH)

# # ─── GLOBAL STATE ─────────────────────────────────────────
# known_encodings = []
# known_names     = []
# executor        = ThreadPoolExecutor(max_workers=4)

# # ─── LOAD TFLITE MODEL ────────────────────────────────────
# print("─── MEMUAT MODEL TFLITE ───")
# interpreter = tf.lite.Interpreter(model_path=TFLITE_MODEL)
# interpreter.allocate_tensors()
# input_details  = interpreter.get_input_details()
# output_details = interpreter.get_output_details()
# print(f"  ✅ YOLOv8-face TFLite loaded")
# print(f"  Input : {input_details[0]['shape']}")
# print(f"  Output: {output_details[0]['shape']}")


# # ─── YOLO FACE DETECTION (TFLite) ─────────────────────────
# def detect_faces_tflite(img_bgr):
#     orig_h, orig_w = img_bgr.shape[:2]

#     img_resized = cv2.resize(img_bgr, (YOLO_SIZE, YOLO_SIZE))
#     img_rgb     = cv2.cvtColor(img_resized, cv2.COLOR_BGR2RGB)
#     img_input   = img_rgb.astype(np.float32) / 255.0
#     img_input   = np.expand_dims(img_input, axis=0)

#     interpreter.set_tensor(input_details[0]['index'], img_input)
#     interpreter.invoke()
#     output = interpreter.get_tensor(output_details[0]['index'])

#     output    = output[0].T  # [8400, 5]

#     # Debug: cek 5 deteksi pertama dengan conf tertinggi
#     top5 = sorted(output, key=lambda x: x[4], reverse=True)[:5]
#     for i, d in enumerate(top5):
#         print(f"[RAW{i}] {d[0]:.3f} {d[1]:.3f} {d[2]:.3f} {d[3]:.3f} conf={d[4]:.3f}")
#     boxes_out = []

#     for det in output:
#         cx, cy, w, h, conf = det[0], det[1], det[2], det[3], det[4]
#         if conf < CONF_THRESHOLD:
#             continue

#         # Output model sudah dalam pixel 640x640, scale ke gambar asli
#         x1 = int((cx - w / 2) * orig_w)
#         y1 = int((cy - h / 2) * orig_h)
#         x2 = int((cx + w / 2) * orig_w)
#         y2 = int((cy + h / 2) * orig_h)

#         x1 = max(0, x1); y1 = max(0, y1)
#         x2 = min(orig_w, x2); y2 = min(orig_h, y2)

#         if x2 > x1 and y2 > y1:
#             boxes_out.append((x1, y1, x2, y2, float(conf)))

#     # NMS sederhana
#     boxes_out.sort(key=lambda x: x[4], reverse=True)
#     final_boxes = []
#     for box in boxes_out:
#         x1, y1, x2, y2, conf = box
#         overlap = False
#         for fb in final_boxes:
#             ix1 = max(x1, fb[0]); iy1 = max(y1, fb[1])
#             ix2 = min(x2, fb[2]); iy2 = min(y2, fb[3])
#             if ix2 > ix1 and iy2 > iy1:
#                 inter = (ix2 - ix1) * (iy2 - iy1)
#                 union = (x2-x1)*(y2-y1) + (fb[2]-fb[0])*(fb[3]-fb[1]) - inter
#                 if inter / union > 0.4:
#                     overlap = True
#                     break
#         if not overlap:
#             final_boxes.append((x1, y1, x2, y2, conf))

#     for b in final_boxes:
#         print(f"[BOX] x1={b[0]} y1={b[1]} x2={b[2]} y2={b[3]} w={b[2]-b[0]} h={b[3]-b[1]} conf={b[4]:.2f}")
#     return final_boxes


# # ─── INIT: LOAD & AVERAGE ENCODING PER VIP ───────────────
# def initialize_engine():
#     print("─── MEMULAI AI ENGINE ───")
#     if not os.path.exists(DATASET_PATH):
#         print("[WARN] Dataset folder tidak ditemukan!")
#         return

#     count_vip   = 0
#     total_faces = 0

#     for name in sorted(os.listdir(DATASET_PATH)):
#         person_dir = os.path.join(DATASET_PATH, name)
#         if not os.path.isdir(person_dir):
#             continue

#         files = [f for f in os.listdir(person_dir)
#                  if f.lower().endswith(('.png', '.jpg', '.jpeg'))]

#         encs_per_person = []
#         for file in files:
#             img_cv = cv2.imread(os.path.join(person_dir, file))
#             if img_cv is None:
#                 continue
#             img_rgb = cv2.cvtColor(img_cv, cv2.COLOR_BGR2RGB)
#             encs = face_recognition.face_encodings(img_rgb, num_jitters=2)
#             if encs:
#                 encs_per_person.append(encs[0])

#         if encs_per_person:
#             avg_enc = np.mean(encs_per_person, axis=0)
#             known_encodings.append(avg_enc)
#             known_names.append(name)
#             count_vip  += 1
#             total_faces += len(encs_per_person)
#             print(f"  ✅ {name}: {len(encs_per_person)} foto → 1 embedding rata-rata")
#         else:
#             print(f"  ⚠️  {name}: tidak ada wajah terdeteksi")

#     print(f"─── AI SIAP: {count_vip} VIP, dari {total_faces} foto ───\n")

# initialize_engine()


# # ─── ENDPOINT: IDENTIFY ───────────────────────────────────
# @app.route("/identify", methods=["POST"])
# def identify():
#     try:
#         data       = request.json
#         image_data = base64.b64decode(data['image'])
#         np_arr     = np.frombuffer(image_data, np.uint8)
#         img        = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

#         if img is None:
#             return jsonify({"face_detected": False, "predictions": [], "boxes": []}), 400

#         orig_h, orig_w = img.shape[:2]
#         print(f"[IMG] decoded: {orig_w}x{orig_h}")

#         # ── 1. DETEKSI WAJAH pakai YOLOv8-face TFLite ──
#         face_boxes = detect_faces_tflite(img)

#         if not face_boxes:
#             return jsonify({"face_detected": False, "predictions": [], "boxes": [],
#                             "img_w": orig_w, "img_h": orig_h})

#         print(f"[YOLO] {len(face_boxes)} wajah terdeteksi")

#         # ── 2. RECOGNITION tiap wajah ──
#         predictions = []
#         boxes       = []
#         img_rgb     = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

#         for (x1, y1, x2, y2, yolo_conf) in face_boxes:
#             # Validasi ukuran bbox minimal 40x40 pixel
#             if (x2 - x1) < 10 or (y2 - y1) < 10:
#                 continue

#             # Gunakan koordinat YOLO langsung sebagai face location
#             # Format face_recognition: (top, right, bottom, left)
#             face_loc = [(y1, x2, y2, x1)]
#             encs     = face_recognition.face_encodings(
#                             img_rgb,
#                             known_face_locations=face_loc,
#                             num_jitters=1
#                        )
#             print(f"[ENC] bbox=({x1},{y1},{x2},{y2}) size={x2-x1}x{y2-y1} encs={len(encs)}")

#             is_vip     = False
#             name       = "Tamu Umum"
#             confidence = 0.0

#             if encs and known_encodings:
#                 distances     = face_recognition.face_distance(known_encodings, encs[0])
#                 best_idx      = int(np.argmin(distances))
#                 best_distance = float(distances[best_idx])
#                 confidence    = round((1 - best_distance) * 100, 2)

#                 if best_distance <= THRESHOLD:
#                     is_vip = True
#                     name   = known_names[best_idx]
#                     predictions.append({"identity": name, "confidence": confidence})
#                     print(f"✅ VIP: {name} ({confidence}%)")
#                 else:
#                     print(f"❌ Tamu biasa (jarak={best_distance:.3f}, conf={confidence}%)")

#             boxes.append({
#                 "x1": x1, "y1": y1, "x2": x2, "y2": y2,
#                 "name": name, "score": confidence, "is_vip": is_vip
#             })

#         return jsonify({
#             "face_detected": True,
#             "predictions":   predictions,
#             "boxes":         boxes,
#             "img_w":         orig_w,
#             "img_h":         orig_h
#         })

#     except Exception as e:
#         print(f"[ERROR identify] {e}")
#         return jsonify({"face_detected": False, "predictions": [], "boxes": []}), 500


# # ─── ENDPOINT: REPORT TO EO ───────────────────────────────
# @app.route("/report_to_eo", methods=["POST"])
# def report_to_eo():
#     try:
#         data       = request.json
#         name       = data.get('name', 'Unknown')
#         score      = data.get('score', 0)
#         image_data = base64.b64decode(data['image'])
#         np_arr     = np.frombuffer(image_data, np.uint8)
#         img_cv     = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

#         date_folder = datetime.now().strftime("%d-%m-%Y")
#         date_path   = os.path.join(EO_REPORT_PATH, date_folder)
#         os.makedirs(date_path, exist_ok=True)

#         vip_folder = os.path.join(date_path, name)
#         os.makedirs(vip_folder, exist_ok=True)

#         filename = f"{name}_{score}_{int(time.time())}.jpg"
#         cv2.imwrite(os.path.join(vip_folder, filename), img_cv)
#         print(f"[REPORT] {name} ({score}%) → {filename}")

#         return jsonify({"status": "success"})
#     except Exception as e:
#         print(f"[ERROR report] {e}")
#         return jsonify({"status": "error"}), 500


# # ─── ENDPOINT: GET ATTENDANCE ─────────────────────────────
# @app.route("/get_attendance", methods=["GET"])
# def get_attendance():
#     try:
#         riwayat = []
#         if not os.path.exists(EO_REPORT_PATH):
#             return jsonify(riwayat)

#         date_folders = sorted(
#             [d for d in os.listdir(EO_REPORT_PATH)
#              if os.path.isdir(os.path.join(EO_REPORT_PATH, d))],
#             reverse=True
#         )

#         for date_str in date_folders:
#             date_path   = os.path.join(EO_REPORT_PATH, date_str)
#             vip_folders = [v for v in os.listdir(date_path)
#                            if os.path.isdir(os.path.join(date_path, v))]
#             vip_list = []

#             for vip_name in vip_folders:
#                 vip_path = os.path.join(date_path, vip_name)
#                 files    = sorted(
#                     [f for f in os.listdir(vip_path)
#                      if f.lower().endswith(('.png', '.jpg', '.jpeg'))],
#                     reverse=True
#                 )
#                 if not files:
#                     continue

#                 foto_data = []
#                 for f in files:
#                     try:
#                         parts = f.rsplit('_', 2)
#                         skor  = parts[1] if len(parts) == 3 else "??"
#                     except Exception:
#                         skor = "??"
#                     try:
#                         ts  = int(parts[2].split('.')[0])
#                         jam = datetime.fromtimestamp(ts).strftime("%H:%M:%S")
#                     except Exception:
#                         jam = "--:--:--"

#                     foto_data.append({
#                         "skor": skor, "jam": jam,
#                         "foto_url": f"/eo_reports/{date_str}/{vip_name}/{f}"
#                     })

#                 vip_list.append({
#                     "nama":        vip_name,
#                     "fotos":       foto_data,
#                     "latest_foto": foto_data[0]["foto_url"],
#                     "jam_pertama": foto_data[-1]["jam"]
#                 })

#             if vip_list:
#                 riwayat.append({"tanggal": date_str, "vips": vip_list})

#         return jsonify(riwayat)
#     except Exception as e:
#         print(f"[ERROR attendance] {e}")
#         return jsonify([])


# # ─── ENDPOINT: SERVE IMAGE ────────────────────────────────
# @app.route('/eo_reports/<path:filepath>')
# def serve_image(filepath):
#     return send_from_directory(EO_REPORT_PATH, filepath)


# # ─── ENDPOINT: RELOAD DATASET ─────────────────────────────
# @app.route("/reload", methods=["POST"])
# def reload():
#     global known_encodings, known_names
#     known_encodings = []
#     known_names     = []
#     initialize_engine()
#     return jsonify({"status": "reloaded", "vip_count": len(known_names)})


# # ─── RUN ──────────────────────────────────────────────────
# if __name__ == "__main__":
#     app.run(host="0.0.0.0", port=5001, debug=False, threaded=True)
