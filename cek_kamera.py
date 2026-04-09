import cv2

for i in range(4):
    cap = cv2.VideoCapture(i, cv2.CAP_AVFOUNDATION)
    if cap.isOpened():
        ret, frame = cap.read()
        if ret and frame is not None:
            cv2.imshow(f"Kamera {i} - tekan spasi untuk lanjut", frame)
            cv2.waitKey(0)
            cv2.destroyAllWindows()
        else:
            print(f"Kamera {i} - tidak bisa baca frame")
        cap.release()