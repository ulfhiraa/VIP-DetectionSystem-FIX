import cv2
import numpy as np
import face_recognition
from PIL import Image, ImageEnhance
import os

class ImageProcessor:
    def __init__(self):
        pass

    def create_rgba_face(self, image_rgb):
        """Membuat layer Alpha (transparansi) berdasarkan landmark wajah."""
        bgra = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGRA)
        landmarks = face_recognition.face_landmarks(image_rgb)
        
        if not landmarks:
            return None

        # Masking area wajah menggunakan landmarks (rahang & alis)
        mask = np.zeros(bgra.shape[:2], dtype=np.uint8)
        for face in landmarks:
            # Menggabungkan titik chin dan eyebrows untuk potongan yang rapi
            points = np.array(face['chin'] + face['right_eyebrow'][::-1] + face['left_eyebrow'][::-1], np.int32)
            cv2.fillPoly(mask, [points], 255)
        
        bgra[:, :, 3] = mask # Masukkan masker ke layer Alpha
        x, y, w, h = cv2.boundingRect(mask)
        return bgra[y:y+h, x:x+w]

    def process_and_augment(self, input_path, output_dir, person_name):
        img_pil = Image.open(input_path).convert("RGBA")
        face_rgba = self.create_rgba_face(np.array(img_pil.convert("RGB")))
        
        if face_rgba is None: return

        os.makedirs(os.path.join(output_dir, person_name), exist_ok=True)
        face_pil = Image.fromarray(cv2.cvtColor(face_rgba, cv2.COLOR_BGRA2RGBA))
        w, h = face_pil.size

        for i in range(10):
            temp_face = face_pil.copy()
            
            # 1. Simulasi Nunduk (Menyempitkan wajah secara vertikal)
            if i < 3: 
                temp_face = temp_face.resize((w, int(h * 0.9)), Image.Resampling.LANCZOS)
            
            # 2. Simulasi Menoleh (Menyempitkan wajah secara horizontal)
            elif i < 6:
                temp_face = temp_face.resize((int(w * 0.9), h), Image.Resampling.LANCZOS)
            
            # 3. Tetap tambahkan Rotasi 2D & Cahaya agar variatif
            miring = np.random.uniform(-15, 15)
            cahaya = np.random.uniform(0.7, 1.3)
            
            temp_face = temp_face.rotate(miring, expand=True, resample=Image.BICUBIC)
            temp_face = ImageEnhance.Brightness(temp_face).enhance(cahaya)
            
            save_path = os.path.join(output_dir, person_name, f"aug_{i}.png")
            temp_face.save(save_path)
        
        print(f"Sukses: 10 variasi (Nunduk/Samping/Miring) dibuat untuk {person_name}")

# --- BAGIAN EKSEKUSI OTOMATIS ---
if __name__ == "__main__":
    proc = ImageProcessor()
    base_dataset = "./dataset_vip"
    
    # Scan semua sub-folder (Anies, Bahlil, dll)
    for folder_name in os.listdir(base_dataset):
        folder_path = os.path.join(base_dataset, folder_name)
        
        if os.path.isdir(folder_path):
            # Cari file gambar asli di dalam folder tersebut
            files = [f for f in os.listdir(folder_path) if f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))]
            if files:
                foto_asli = os.path.join(folder_path, files[0])
                proc.process_and_augment(foto_asli, base_dataset, folder_name)

    print("\n[SELESAI] Semua folder VIP sudah terisi 10 variasi wajah transparan.")