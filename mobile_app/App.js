import React, { useState, useEffect, useRef } from 'react';
import {
  StyleSheet, Text, View, Dimensions, TouchableOpacity,
  Image, ScrollView, Modal, ImageBackground, Alert, Vibration
} from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { Ionicons } from '@expo/vector-icons';
import { Audio } from 'expo-av';
import * as Notifications from 'expo-notifications';

// Notifikasi tampil saat app di foreground juga
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowAlert: true,
    shouldPlaySound: true,
    shouldSetBadge:  false,
  }),
});

const { width, height } = Dimensions.get('window');
const BG_IMAGE = { uri: "https://images.unsplash.com/photo-1519741497674-611481863552?q=80&w=1000&auto=format&fit=crop" };

export default function App() {
  // STATE MANAGEMENT 
  const [screen, setScreen]             = useState('login');
  const [permission, requestPermission] = useCameraPermissions();

  const [isScanning, setIsScanning] = useState(false);
  const [faceStatus, setFaceStatus] = useState('KOSONG');
  const [vips, setVips]             = useState([]);
  const [boxes, setBoxes]           = useState([]);
  const [camSize, setCamSize]       = useState({ w: 1280, h: 720 }); 

  const [facing, setFacing]       = useState('back');
  const [zoomLevel, setZoomLevel] = useState(0);

  const [attendanceData, setAttendanceData]   = useState([]);
  const [selectedDateObj, setSelectedDateObj] = useState(null);
  const [selectedVipObj, setSelectedVipObj]   = useState(null);

  const [jwtToken, setJwtToken]   = useState(null);
  const [qrScanned, setQrScanned] = useState(false);

  //  REFS 
  const cameraRef    = useRef(null);
  const isProcessing = useRef(false);
  const scanningRef  = useRef(false);
  const lastSound    = useRef(0);
  const vipCooldown  = useRef({});
  const pollInterval  = useRef(null);

  // CONFIG IP ADDRESS (GANTI SESUAI JARINGAN, PASTIKAN LAPTOP & HP SATU WIFI)
  // kontrakan
  // const API_URL = "http://192.168.1.54:5001"; 
  // const NAMIRA_URL = "http://192.168.1.54:3000"; 

  // kos
  const API_URL = "http://192.168.110.102:5001"; 
  const NAMIRA_URL = "http://192.168.110.102:3000"; 

  // kampus
  // const API_URL = "http://10.69.1.228:5001"; 
  // const NAMIRA_URL = "http://10.69.1.228:3000"; 

  // Daftarkan Expo Push Token ke server agar webcam bisa kirim notif
  const registerPushToken = async (apiUrl) => {
    try {
      // Coba ExpoPushToken dulu (butuh projectId di app.json)
      // Fallback ke DevicePushToken jika gagal
      let token = null;
      try {
        const tokenData = await Notifications.getExpoPushTokenAsync();
        token = tokenData.data;
      } catch (_) {
        const tokenData = await Notifications.getDevicePushTokenAsync();
        token = tokenData.data;
      }
      console.log('[PushToken]', token);
      if (!token) return;
      await fetch(`${apiUrl}/register_token`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token }),
      });
      console.log('[PushToken] Token berhasil didaftarkan ke server');
      startPolling(apiUrl);
    } catch (e) {
      console.log('[PushToken] Gagal daftar:', e.message);
    }
  };

  useEffect(() => {
    Audio.setAudioModeAsync({
      playsInSilentModeIOS:       true,
      allowsRecordingIOS:         false,
      shouldDuckAndroid:          true,
      playThroughEarpieceAndroid: false,
    }).catch(() => {});

    // Minta izin notifikasi saat app pertama buka
    (async () => {
      const { status } = await Notifications.requestPermissionsAsync();
      if (status !== 'granted') {
        console.log('[Notif] Izin notifikasi ditolak');
      } else {
        registerPushToken(API_URL);
      }
    })();
  }, []);

  // Polling ke server setiap 3 detik untuk cek notif dari webcam
  const startPolling = (apiUrl) => {
    if (pollInterval.current) return; // jangan dobel
    pollInterval.current = setInterval(async () => {
      try {
        const res  = await fetch(`${apiUrl}/poll_notifications`);
        const data = await res.json();
        if (data.notifications?.length > 0) {
          for (const notif of data.notifications) {
            await Notifications.scheduleNotificationAsync({
              content: {
                title: 'VIP TERDETEKSI (Webcam)',
                body:  `${notif.name} terdeteksi dari Webcam (${notif.score}%)`,
                sound: true,
              },
              trigger: null,
            });
          }
        }
      } catch (_) {}
    }, 3000);
  };

  const stopPolling = () => {
    if (pollInterval.current) {
      clearInterval(pollInterval.current);
      pollInterval.current = null;
    }
  };

  // Kirim notifikasi lokal saat VIP terdeteksi
  const sendVipNotification = async (names) => {
    const label = names.length === 1
      ? `${names[0]} terdeteksi!`
      : `${names[0]} dan ${names.length - 1} VIP lainnya terdeteksi!`;
    await Notifications.scheduleNotificationAsync({
      content: {
        title: 'VIP TERDETEKSI',
        body:  label,
        sound: true,
      },
      trigger: null,
    });
  };

  // UTILS
  const playAlertSound = async () => {
    try {
      const { sound } = await Audio.Sound.createAsync(
        { uri: 'https://assets.mixkit.co/active_storage/sfx/2869/2869-preview.mp3' }
      );
      await sound.playAsync();
      Vibration.vibrate(500);
    } catch (_) {}
  };

  const toggleCameraFacing = () => setFacing(c => c === 'back' ? 'front' : 'back');
  const zoomIn  = () => setZoomLevel(p => Math.min(p + 0.05, 1));
  const zoomOut = () => setZoomLevel(p => Math.max(p - 0.05, 0));

  const goBackHome = () => {
    scanningRef.current = false;
    setIsScanning(false);
    setScreen('home');
    setFaceStatus('KOSONG');
    setVips([]);
    setBoxes([]);
    setZoomLevel(0);
    setSelectedDateObj(null);
    setSelectedVipObj(null);
  };

  const fetchAttendance = async () => {
    try {
      const res  = await fetch(`${API_URL}/get_attendance`);
      const data = await res.json();
      setAttendanceData(data);
    } catch (e) {
      console.log("[Attendance] Error:", e.message);
    }
  };

  // LOGIN & SYNC LOGIC (Hybrid Mode)
  const handleBarCodeScanned = async ({ data }) => {
    setQrScanned(true);
    let parsed = null;
    try { parsed = JSON.parse(data); } catch (_) {}

    // MODE 1: QR Website Namira
    if (parsed && parsed.type === 'namira_vip_login') {
      await handleNamiraQR(parsed);
      return;
    }

    // MODE 2: JWT Offline
    setJwtToken(data);
    try {
      const payload = data.split('.')[1];
      const decoded = JSON.parse(atob(payload));
      const vips    = decoded.vips;

      if (!vips || vips.length === 0) {
        Alert.alert("Login Berhasil", "Tidak ada data VIP.", [
          { text: "MASUK", onPress: () => { setScreen('home'); setQrScanned(false); } }
        ]);
        return;
      }

      const res = await fetch(`${API_URL}/sync_vip`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ vips }),
      });
      const result = await res.json();
      if (result.status === 'success') {
        Alert.alert("Login Berhasil", `${result.vip_count} VIP Tersinkron.`, 
          [{ text: "MASUK", onPress: () => { setScreen('home'); setQrScanned(false); } }]
        );
      }
    } catch (e) { 
      setScreen('home'); setQrScanned(false); 
    }
  };

  const handleNamiraQR = async (qrPayload) => {
    const { order_id, event_name } = qrPayload;
    try {
      const vipRes = await fetch(`${NAMIRA_URL}/vips/${order_id}/public`);
      const vipList = await vipRes.json();
      
      const syncRes = await fetch(`${API_URL}/sync_vip_from_namira`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({
          vips: vipList.map(v => ({
            name: v.name,
            photo_url: `${NAMIRA_URL}/${v.photo_path.replace(/\\/g, '/')}`,
          })),
        }),
      });

      const result = await syncRes.json();
      if (result.status === 'success') {
        setJwtToken(`namira:${order_id}`);
        Alert.alert("Login Berhasil âœ“", `Event: ${event_name} Berhasil Sync.`,
          [{ text: "MULAI", onPress: () => { setScreen('home'); setQrScanned(false); } }]
        );
      }
    } catch (e) { 
      Alert.alert("Sync Gagal", "Pastikan laptop & HP satu WiFi.");
      setQrScanned(false); 
    }
  };

  //  CORE DETECTION ENGINE 
  const processFrame = async () => {
    if (!scanningRef.current || !cameraRef.current || isProcessing.current) {
      if (scanningRef.current) setTimeout(processFrame, 100);
      return;
    }
    isProcessing.current = true;

    try {
      const photo = await cameraRef.current.takePictureAsync({
        quality: 0.5,
        base64: true,
        skipProcessing: true,
      });

      const res = await fetch(`${API_URL}/identify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ image: photo.base64 }),
      });
      const data = await res.json();

      if (data.face_detected) {
        if (data.img_w) setCamSize({ w: data.img_w, h: data.img_h });
        setBoxes(data.boxes || []);

        if (data.predictions?.length > 0) {
          setFaceStatus('VIP');
          setVips(data.predictions);
          const now = Date.now();
          if (now - lastSound.current > 3000) { playAlertSound(); lastSound.current = now; }
          
          // Kirim notifikasi push lokal
          sendVipNotification(data.predictions.map(v => v.identity));
          
          data.predictions.forEach(v => sendToEO(v.identity, v.confidence, photo.base64));
          
          await new Promise(r => setTimeout(r, 1500));
          setVips([]); setFaceStatus('KOSONG');
        } else {
          setFaceStatus('ASING');
          await new Promise(r => setTimeout(r, 400));
          setFaceStatus('KOSONG');
        }
      } else {
        setFaceStatus('KOSONG'); setBoxes([]); setVips([]);
      }
    } catch (e) {}

    isProcessing.current = false;
    if (scanningRef.current) processFrame();
  };

  const sendToEO = (name, score, imageBase64) => {
    const now = Date.now();
    if (vipCooldown.current[name] && now - vipCooldown.current[name] < 10000) return;
    vipCooldown.current[name] = now;

    fetch(`${API_URL}/report_to_eo`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ 
        name, 
        score, 
        image: imageBase64,
        source: "Mobile" // Identitas Mobile
      })
    }).catch(() => {});
  };

  const toggleScan = () => {
    scanningRef.current = !isScanning;
    setIsScanning(!isScanning);
    if (!isScanning) processFrame();
  };

  const renderBoxes = () => {
    if (!boxes.length) return null;
    const scaleX = width / camSize.w;
    const scaleY = height / camSize.h;
    return boxes.map((box, i) => {
      const bx = box.x1 * scaleX;
      const by = box.y1 * scaleY;
      const bw = (box.x2 - box.x1) * scaleX;
      const bh = (box.y2 - box.y1) * scaleY;
      const color = box.is_vip ? '#00E676' : '#FF9100';

      // Label ditaruh di ATAS bbox, kalau terlalu mepet atas taruh di bawah
      const labelTop = by > 26 ? by - 24 : by + bh + 4;
      // Label mulai dari kiri bbox, tapi tidak boleh melewati kanan layar
      const labelLeft = Math.min(bx, width - 120);

      return (
        <React.Fragment key={i}>
          {/* Kotak bbox */}
          <View style={[styles.bbox, { left: bx, top: by, width: bw, height: bh, borderColor: color }]} />
          {/* Label bebas lebar, tidak terpotong */}
          <View style={[styles.bboxLabel, {
            backgroundColor: color,
            left: labelLeft,
            top: labelTop,
          }]}>
            <Text style={styles.bboxText} numberOfLines={1}>
              {box.name} {box.score}%
            </Text>
          </View>
        </React.Fragment>
      );
    });
  };

  //SCREENS RENDERING 
  if (!permission?.granted) {
    return (
      <View style={styles.center}>
        <TouchableOpacity style={styles.btnGold} onPress={requestPermission}>
          <Text style={styles.btnTextDark}>IZINKAN KAMERA</Text>
        </TouchableOpacity>
      </View>
    );
  }

  // SCREEN: LOGIN
  if (screen === 'login') {
    return (
      <View style={styles.container}>
        <CameraView style={StyleSheet.absoluteFill} facing="back"
          onBarcodeScanned={qrScanned ? undefined : handleBarCodeScanned}
          barcodeScannerSettings={{ barcodeTypes: ["qr"] }} />
        <View style={styles.qrOverlay}>
          <View style={styles.qrHeader}>
            <Ionicons name="lock-closed-outline" size={40} color="#D4AF37" />
            <Text style={styles.qrTitle}>SYSTEM LOGIN</Text>
            <Text style={styles.qrSubtitle}>Arahkan kamera ke QR Code di website EO</Text>
          </View>
          <View style={styles.qrTargetBox} />
          <TouchableOpacity style={styles.btnBypass} onPress={() => setScreen('home')}>
            <Text style={styles.btnTextGold}>BYPASS LOGIN (TESTING)</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }

  // SCREEN: HOME
  if (screen === 'home') {
    return (
      <ImageBackground source={BG_IMAGE} style={styles.bgImage}>
        <View style={styles.darkOverlay}>
          
          <View style={styles.tokenBadge}>
            <Ionicons name="shield-checkmark" size={12} color="#D4AF37" />
            <Text style={styles.tokenText}>{jwtToken ? " SYNCED" : " OFFLINE"}</Text>
          </View>
          
          <View style={styles.titleContainer}>
            <Ionicons name="diamond-outline" size={50} color="#D4AF37" />
            <Text style={styles.title}>VIP DETECTOR</Text>
            <Text style={styles.subtitle}> Event Security</Text>
          </View>
          
          <TouchableOpacity style={styles.btnGold} onPress={() => setScreen('camera')}>
            <Ionicons name="scan-outline" size={24} color="#000" style={{marginRight:10}} />
            <Text style={styles.btnTextDark}>MULAI DETEKSI</Text>
          </TouchableOpacity>
          
          <TouchableOpacity style={styles.btnOutline} onPress={() => { setScreen('attendance'); fetchAttendance(); }}>
            <Ionicons name="people-outline" size={24} color="#D4AF37" style={{marginRight:10}} />
            <Text style={styles.btnTextGold}>ARSIP KEHADIRAN</Text>
          </TouchableOpacity>

          {/* --- TOMBOL LOGOUT (TANPA BORDER) --- */}
          <TouchableOpacity 
            style={{ 
              flexDirection: 'row', 
              alignItems: 'center', 
              marginTop: 50, // Jeda agak jauh ke bawah
              padding: 10 
            }} 
            onPress={() => {
              setScreen('login');
              setJwtToken(null);
            }} 
          >
            <Ionicons name="log-out-outline" size={20} color="#d0cec6" style={{marginRight:10}} />
            <Text style={{ color: '#d0cec6', fontWeight: 'medium', fontSize: 12 }}>KELUAR / LOGOUT</Text>
          </TouchableOpacity>

        </View>
      </ImageBackground>
    );
  }

  // SCREEN: ATTENDANCE (FULL UI)
  if (screen === 'attendance') {
    return (
      <ImageBackground source={BG_IMAGE} style={styles.bgImage}>
        <View style={styles.darkOverlay}>
          <View style={styles.headerContainer}>
            <TouchableOpacity style={styles.backBtn} onPress={() => {
              if (selectedVipObj) setSelectedVipObj(null);
              else if (selectedDateObj) setSelectedDateObj(null);
              else goBackHome();
            }}>
              <Ionicons name="chevron-back" size={24} color="#D4AF37" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>
              {selectedVipObj ? selectedVipObj.nama : selectedDateObj ? selectedDateObj.tanggal : "Arsip Kehadiran"}
            </Text>
            <View style={{ width: 24 }} />
          </View>

          <ScrollView contentContainerStyle={styles.scrollArea}>
            {!selectedDateObj && attendanceData.map((item, i) => (
              <TouchableOpacity key={i} style={styles.folderCard} onPress={() => setSelectedDateObj(item)}>
                <Ionicons name="folder-open" size={40} color="#D4AF37" />
                <View style={{ marginLeft: 15 }}>
                  <Text style={styles.folderTitle}>{item.tanggal}</Text>
                  <Text style={styles.folderSub}>{item.vips.length} VIP Terdeteksi</Text>
                </View>
              </TouchableOpacity>
            ))}

            {selectedDateObj && !selectedVipObj && selectedDateObj.vips.map((vip, i) => (
              <TouchableOpacity key={i} style={styles.vipFolderCard} onPress={() => setSelectedVipObj(vip)}>
                <View style={styles.vipInfo}>
                  <Text style={styles.vipName}>{vip.nama}</Text>
                  <View style={{ flexDirection: 'row', alignItems: 'center' }}>
                    <Ionicons name="time" size={14} color="#D4AF37" />
                    <Text style={styles.vipSub}> Hadir: {vip.jam_pertama}</Text>
                  </View>
                </View>
              </TouchableOpacity>
            ))}

            {selectedVipObj && selectedVipObj.fotos.map((foto, i) => (
              <View key={i} style={styles.photoCard}>
                <Image source={{ uri: `${API_URL}${foto.foto_url}` }} style={styles.fullImage} />
                <View style={styles.infoContainer}>
                  <View style={styles.photoHeader}>
                    <Text style={styles.tamuName}>Jepretan #{i + 1}</Text>
                    <View style={[styles.sourceBadge, { backgroundColor: foto.source === "Webcam" ? "#1565C0" : foto.source === "Mobile" ? "#2E7D32" : "#555" }]}>
                      <Ionicons name={foto.source === "Webcam" ? "desktop-outline" : "phone-portrait-outline"} size={12} color="#fff" />
                      <Text style={styles.sourceText}>{foto.source || "?"}</Text>
                    </View>
                  </View>
                  <Text style={styles.tamuScore}>Akurasi: {foto.skor}% | Jam: {foto.jam}</Text>
                </View>
              </View>
            ))}
          </ScrollView>
        </View>
      </ImageBackground>
    );
  }

  // SCREEN: CAMERA
  if (screen === 'camera') {
    return (
      <View style={styles.container}>
        <CameraView style={StyleSheet.absoluteFill} ref={cameraRef} facing={facing} zoom={zoomLevel} />
        <View style={StyleSheet.absoluteFill} pointerEvents="none">{renderBoxes()}</View>
        <View style={styles.topControls}>
          <TouchableOpacity style={styles.iconBtn} onPress={goBackHome}><Ionicons name="arrow-back" size={28} color="#fff" /></TouchableOpacity>
        </View>
        <View style={styles.overlay}>
           <View style={[styles.statusBadge, { backgroundColor: faceStatus === 'VIP' ? '#00E676' : faceStatus === 'ASING' ? '#FF9100' : 'rgba(0,0,0,0.5)' }]}>
             <Text style={styles.status}>{faceStatus === 'VIP' ? 'VIP TERDETEKSI' : faceStatus === 'ASING' ? 'BUKAN VIP' : 'MENCARI...'}</Text>
           </View>
        </View>
        <TouchableOpacity style={[styles.scanBtn, { backgroundColor: isScanning ? '#B71C1C' : '#1B5E20' }]} onPress={toggleScan}>
          <Ionicons name={isScanning ? "stop" : "play"} size={20} color="#fff" style={{marginRight:10}} />
          <Text style={styles.btnTextWhite}>{isScanning ? "STOP SCAN" : "START SCAN"}</Text>
        </TouchableOpacity>
      </View>
    );
  }

  return <View style={styles.center}><Text>Loading...</Text></View>;
}

//  STYLES CSS
const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#000' },
  center: { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: '#121212' },
  bgImage: { flex: 1, resizeMode: 'cover' },
  darkOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.75)', justifyContent: 'center', alignItems: 'center' },
  qrOverlay: { ...StyleSheet.absoluteFillObject, backgroundColor: 'rgba(0,0,0,0.85)', justifyContent: 'center', alignItems: 'center' },
  qrHeader: { alignItems: 'center', marginBottom: 40 },
  qrTitle: { color: '#D4AF37', fontSize: 32, fontWeight: 'bold', letterSpacing: 2 },
  qrSubtitle: { color: '#fff', fontSize: 14, marginTop: 5 },
  qrTargetBox: { width: 260, height: 260, borderWidth: 4, borderColor: '#D4AF37', borderRadius: 24, backgroundColor: 'rgba(255,255,255,0.05)' },
  btnBypass: { marginTop: 40, padding: 15, borderWidth: 1, borderColor: '#D4AF37', borderRadius: 12 },
  titleContainer: { alignItems: 'center', marginBottom: 60 },
  title: { fontSize: 38, fontWeight: '900', color: '#fff', letterSpacing: 2 },
  subtitle: { fontSize: 14, color: '#D4AF37', letterSpacing: 4, textTransform: 'uppercase' },
  btnGold: { flexDirection: 'row', backgroundColor: '#D4AF37', paddingVertical: 18, paddingHorizontal: 40, borderRadius: 30, marginBottom: 20, width: 320, justifyContent: 'center', alignItems: 'center' },
  btnOutline: { flexDirection: 'row', borderWidth: 2, borderColor: '#D4AF37', paddingVertical: 18, paddingHorizontal: 40, borderRadius: 30, width: 320, justifyContent: 'center', alignItems: 'center' },
  btnTextDark: { color: '#000', fontWeight: 'bold', fontSize: 16 },
  btnTextGold: { color: '#D4AF37', fontWeight: 'bold', fontSize: 16 },
  btnTextWhite: { color: '#fff', fontWeight: 'bold', fontSize: 16 },
  tokenBadge: { position: 'absolute', top: 60, right: 20, flexDirection: 'row', alignItems: 'center', backgroundColor: 'rgba(0,0,0,0.6)', padding: 10, borderRadius: 20, borderWidth: 1, borderColor: '#D4AF37' },
  tokenText: { color: '#D4AF37', fontSize: 10, fontWeight: 'bold' },
  bbox: { position: 'absolute', borderWidth: 2, borderRadius: 6 },
  bboxLabel: { position: 'absolute', paddingHorizontal: 6, paddingVertical: 2, borderRadius: 5 },
  bboxText: { color: '#000', fontWeight: 'bold' },
  topControls: { position: 'absolute', top: 55, left: 25 },
  iconBtn: { backgroundColor: 'rgba(0,0,0,0.7)', padding: 12, borderRadius: 50 },
  overlay: { ...StyleSheet.absoluteFillObject, justifyContent: 'center', alignItems: 'center', pointerEvents: 'none' },
  statusBadge: { paddingVertical: 12, paddingHorizontal: 25, borderRadius: 25, marginTop: height * 0.55 },
  status: { color: '#fff', fontWeight: 'bold', fontSize: 16, letterSpacing: 1 },
  scanBtn: { position: 'absolute', bottom: 60, alignSelf: 'center', flexDirection: 'row', paddingVertical: 18, paddingHorizontal: 45, borderRadius: 35, alignItems: 'center' },
  scrollArea: { paddingHorizontal: 25, paddingBottom: 60, width },
  folderCard: { flexDirection: 'row', backgroundColor: 'rgba(30,30,30,0.9)', borderRadius: 20, padding: 25, marginBottom: 18, alignItems: 'center', borderWidth: 1, borderColor: '#444' },
  folderTitle: { color: '#fff', fontSize: 22, fontWeight: 'bold' },
  folderSub: { color: '#D4AF37', fontSize: 14, marginTop: 4 },
  vipFolderCard: { backgroundColor: 'rgba(30,30,30,0.9)', borderRadius: 20, padding: 20, marginBottom: 15, borderWidth: 1, borderColor: '#D4AF37' },
  vipName: { color: '#fff', fontSize: 24, fontWeight: 'bold' },
  vipSub: { color: '#aaa', fontSize: 14, marginTop: 5 },
  photoCard: { backgroundColor: 'rgba(255,255,255,0.05)', borderRadius: 24, marginBottom: 30, overflow: 'hidden', borderWidth: 1, borderColor: '#D4AF37' },
  fullImage: { width: '100%', height: 380, resizeMode: 'cover' },
  infoContainer: { padding: 20, backgroundColor: 'rgba(0,0,0,0.85)' },
  tamuName: { color: '#fff', fontSize: 24, fontWeight: 'bold' },
  tamuScore: { color: '#D4AF37', fontSize: 15, marginTop: 5 },
  photoHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 2 },
  sourceBadge: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 10, paddingVertical: 4, borderRadius: 12, gap: 4 },
  sourceText: { color: '#fff', fontSize: 11, fontWeight: 'bold', marginLeft: 4 },
  headerContainer: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', width: '100%', paddingHorizontal: 25, paddingTop: 65, marginBottom: 15 },
  backBtn: { padding: 12, backgroundColor: 'rgba(212,175,55,0.2)', borderRadius: 15 },
  headerTitle: { color: '#D4AF37', fontSize: 24, fontWeight: 'bold' }
});