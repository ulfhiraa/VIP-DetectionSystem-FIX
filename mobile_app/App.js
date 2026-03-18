import React, { useState, useEffect, useRef } from 'react';
import {
  StyleSheet, Text, View, Dimensions, TouchableOpacity,
  Image, ScrollView, Modal, ImageBackground, Alert, Vibration
} from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { Ionicons } from '@expo/vector-icons';
import { Audio } from 'expo-av';

const { width, height } = Dimensions.get('window');
const BG_IMAGE = { uri: "https://images.unsplash.com/photo-1519741497674-611481863552?q=80&w=1000&auto=format&fit=crop" };

export default function App() {
  const [screen, setScreen]             = useState('login');
  const [permission, requestPermission] = useCameraPermissions();

  const [isScanning, setIsScanning] = useState(false);
  const [faceStatus, setFaceStatus] = useState('KOSONG');
  const [vips, setVips]             = useState([]);
  const [boxes, setBoxes]           = useState([]);
  const [camSize, setCamSize]       = useState({ w: 888, h: 1920 }); // iPhone XR portrait actual size

  const [facing, setFacing]       = useState('back');
  const [zoomLevel, setZoomLevel] = useState(0);

  const [attendanceData, setAttendanceData]   = useState([]);
  const [selectedDateObj, setSelectedDateObj] = useState(null);
  const [selectedVipObj, setSelectedVipObj]   = useState(null);
  const [viewPhoto, setViewPhoto]             = useState(null);

  const [jwtToken, setJwtToken]   = useState(null);
  const [qrScanned, setQrScanned] = useState(false);

  const cameraRef    = useRef(null);
  const isProcessing = useRef(false);
  const scanningRef  = useRef(false);
  const lastSound    = useRef(0);
  const vipCooldown  = useRef({});

  const API_URL = "http://172.20.10.3:5001";

  useEffect(() => {
    Audio.setAudioModeAsync({
      playsInSilentModeIOS:       true,
      allowsRecordingIOS:         false,
      shouldDuckAndroid:          true,
      playThroughEarpieceAndroid: false,
    }).catch(() => {});
  }, []);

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
    setViewPhoto(null);
  };

  const handleBarCodeScanned = ({ data }) => {
    setQrScanned(true);
    setJwtToken(data);
    Alert.alert("Login Berhasil", "Token akses VIP telah diverifikasi.", [
      { text: "MASUK", onPress: () => { setScreen('home'); setQrScanned(false); } }
    ]);
  };

  const sendToEO = (name, score, imageBase64) => {
    const now = Date.now();
    if (vipCooldown.current[name] && now - vipCooldown.current[name] < 10000) return;
    vipCooldown.current[name] = now;
    fetch(`${API_URL}/report_to_eo`, {
      method:  'POST',
      headers: { 'Content-Type': 'application/json' },
      body:    JSON.stringify({ name, score, image: imageBase64 })
    }).catch(() => {});
  };

  // ── CORE: Recursive scan loop ─────────────────────────
  const processFrame = async () => {
    if (!scanningRef.current || !cameraRef.current || isProcessing.current) {
      if (scanningRef.current) setTimeout(processFrame, 150);
      return;
    }
    isProcessing.current = true;

    try {
      const photo = await cameraRef.current.takePictureAsync({
        quality:        0.25,
        base64:         true,
        skipProcessing: true,
      });

      const res  = await fetch(`${API_URL}/identify`, {
        method:  'POST',
        headers: { 'Content-Type': 'application/json' },
        body:    JSON.stringify({ image: photo.base64 }),
      });
      const data = await res.json();

      if (data.face_detected) {
        // Simpan ukuran frame asli dari server
        if (data.img_w && data.img_h) {
          setCamSize({ w: data.img_w, h: data.img_h });
          console.log(`[CAM] foto=${data.img_w}x${data.img_h} layar=${width}x${height}`);
        }
        setBoxes(data.boxes || []);

        if (data.predictions && data.predictions.length > 0) {
          setFaceStatus('VIP');
          setVips(data.predictions);

          const now = Date.now();
          if (now - lastSound.current > 3000) {
            playAlertSound();
            lastSound.current = now;
          }

          data.predictions.forEach(vip => sendToEO(vip.identity, vip.confidence, photo.base64));

          await new Promise(r => setTimeout(r, 1500));
          setVips([]);
          setFaceStatus('KOSONG');
        } else {
          setFaceStatus('ASING');
          setVips([]);
          await new Promise(r => setTimeout(r, 400));
          setFaceStatus('KOSONG');
        }
      } else {
        setFaceStatus('KOSONG');
        setBoxes([]);
        setVips([]);
      }

    } catch (e) {
      console.log("[processFrame]", e?.message);
      setFaceStatus('KOSONG');
      setBoxes([]);
    }

    isProcessing.current = false;
    if (scanningRef.current) processFrame();
  };

  const toggleScan = () => {
    if (isScanning) {
      scanningRef.current = false;
      setIsScanning(false);
      setFaceStatus('KOSONG');
      setVips([]);
      setBoxes([]);
    } else {
      scanningRef.current = true;
      setIsScanning(true);
      processFrame();
    }
  };

  const fetchAttendance = async () => {
    try {
      const res  = await fetch(`${API_URL}/get_attendance`);
      const data = await res.json();
      setAttendanceData(data);
    } catch (_) {}
  };

  // ── Bbox overlay — simple scale, no rotation ─────────
  const renderBoxes = () => {
    if (!boxes.length) return null;

    // Scale koordinat server ke koordinat layar
    const scaleX = width  / camSize.w;
    const scaleY = height / camSize.h;

    return boxes.map((box, i) => {
      const rx1 = box.x1 * scaleX;
      const ry1 = box.y1 * scaleY;
      const bw  = (box.x2 - box.x1) * scaleX;
      const bh  = (box.y2 - box.y1) * scaleY;
      const color = box.is_vip ? '#00E676' : '#FF9100';

      return (
        <View key={i} style={{
          position: 'absolute',
          left:   rx1,
          top:    ry1,
          width:  bw,
          height: bh,
          borderWidth:  2.5,
          borderColor:  color,
          borderRadius: 6,
        }}>
          {/* Label di atas bbox */}
          <View style={{
            position:        'absolute',
            top:             -28,
            left:            0,
            backgroundColor: color,
            paddingHorizontal: 8,
            paddingVertical:   3,
            borderRadius:      6,
          }}>
            <Text style={{ color: '#000', fontSize: 11, fontWeight: 'bold' }}>
              {box.name}{box.score > 0 ? `  ${box.score}%` : ''}
            </Text>
          </View>
        </View>
      );
    });
  };

  if (!permission?.granted) {
    return (
      <View style={styles.center}>
        <TouchableOpacity style={styles.btnGold} onPress={requestPermission}>
          <Text style={styles.btnTextDark}>IZINKAN KAMERA</Text>
        </TouchableOpacity>
      </View>
    );
  }

  let badgeBg    = 'rgba(255, 23, 68, 0.9)';
  let statusText = 'MENCARI WAJAH...';
  let statusIcon = 'scan-outline';
  if (faceStatus === 'ASING') { badgeBg = 'rgba(255,145,0,0.9)';  statusText = 'BUKAN VIP [X]';      statusIcon = 'help-circle'; }
  if (faceStatus === 'VIP')   { badgeBg = 'rgba(0,230,118,0.9)';  statusText = 'VIP TERDETEKSI! [OK]'; statusIcon = 'happy'; }

  // ── SCREEN: LOGIN ─────────────────────────────────────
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
            <Text style={styles.qrSubtitle}>Arahkan kamera ke QR Code di Web EO</Text>
          </View>
          <View style={styles.qrTargetBox} />
          <TouchableOpacity style={styles.btnOutlineTebal} onPress={() => setScreen('home')}>
            <Text style={styles.btnTextGold}>BYPASS LOGIN (Testing)</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }

  // ── SCREEN: HOME ──────────────────────────────────────
  if (screen === 'home') {
    return (
      <ImageBackground source={BG_IMAGE} style={styles.bgImage}>
        <View style={styles.darkOverlay}>
          <View style={styles.tokenBadge}>
            <Ionicons name="key" size={12} color="#D4AF37" />
            <Text style={styles.tokenText}>{jwtToken ? " TERKONEKSI" : " OFFLINE MODE"}</Text>
          </View>
          <View style={styles.titleContainer}>
            <Ionicons name="diamond-outline" size={50} color="#D4AF37" />
            <Text style={styles.title}>VIP DETECTOR</Text>
            <Text style={styles.subtitle}>Premium Event Security</Text>
          </View>
          <TouchableOpacity style={styles.btnGold} onPress={() => setScreen('camera')}>
            <Ionicons name="scan-outline" size={24} color="#000" style={styles.iconSpaced} />
            <Text style={styles.btnTextDark}>MULAI DETEKSI</Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.btnOutline} onPress={() => { setScreen('attendance'); fetchAttendance(); }}>
            <Ionicons name="people-outline" size={24} color="#D4AF37" style={styles.iconSpaced} />
            <Text style={styles.btnTextGold}>KEHADIRAN VIP</Text>
          </TouchableOpacity>
          <TouchableOpacity style={styles.logoutBtn} onPress={() => { setJwtToken(null); setScreen('login'); }}>
            <Text style={styles.logoutText}>Keluar / Scan Ulang QR</Text>
          </TouchableOpacity>
        </View>
      </ImageBackground>
    );
  }

  // ── SCREEN: ATTENDANCE ────────────────────────────────
  if (screen === 'attendance') {
    return (
      <ImageBackground source={BG_IMAGE} style={styles.bgImage}>
        <View style={styles.darkOverlay}>
          <View style={styles.headerContainer}>
            <TouchableOpacity style={styles.backBtn} onPress={() => {
              if (selectedVipObj)       setSelectedVipObj(null);
              else if (selectedDateObj) setSelectedDateObj(null);
              else                      goBackHome();
            }}>
              <Ionicons name="chevron-back" size={24} color="#D4AF37" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>
              {selectedVipObj   ? `Log: ${selectedVipObj.nama}`
               : selectedDateObj ? `Tamu: ${selectedDateObj.tanggal}`
               : "Arsip Kehadiran"}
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
                <Image source={{ uri: `${API_URL}${vip.latest_foto}` }} style={styles.vipThumb} />
                <View style={styles.vipInfo}>
                  <Text style={styles.vipName}>{vip.nama}</Text>
                  <View style={{ flexDirection: 'row', alignItems: 'center', marginTop: 4 }}>
                    <Ionicons name="time-outline" size={14} color="#D4AF37" />
                    <Text style={styles.vipSub}> Hadir: {vip.jam_pertama}</Text>
                  </View>
                  <View style={{ flexDirection: 'row', alignItems: 'center', marginTop: 2 }}>
                    <Ionicons name="images" size={14} color="#D4AF37" />
                    <Text style={styles.vipSub}> {vip.fotos.length} Jepretan</Text>
                  </View>
                </View>
              </TouchableOpacity>
            ))}

            {selectedVipObj && selectedVipObj.fotos.map((foto, i) => (
              <TouchableOpacity key={i} style={styles.photoCard} onPress={() => setViewPhoto(foto)}>
                <Image source={{ uri: `${API_URL}${foto.foto_url}` }} style={styles.fullImage} />
                <View style={styles.infoContainer}>
                  <Text style={styles.tamuName}>Jepretan #{selectedVipObj.fotos.length - i}</Text>
                  <View style={styles.scoreRow}>
                    <Ionicons name="time-outline" size={16} color="#D4AF37" />
                    <Text style={styles.tamuScore}> {foto.jam}</Text>
                  </View>
                  <View style={styles.scoreRow}>
                    <Ionicons name="checkmark-circle" size={16} color="#D4AF37" />
                    <Text style={styles.tamuScore}> Akurasi: {foto.skor}%</Text>
                  </View>
                </View>
              </TouchableOpacity>
            ))}

            {attendanceData.length === 0 && (
              <View style={styles.emptyContainer}>
                <Ionicons name="server-outline" size={50} color="#666" />
                <Text style={styles.emptyText}>Arsip server masih kosong.</Text>
              </View>
            )}
          </ScrollView>

          <Modal transparent animationType="fade" visible={viewPhoto !== null} onRequestClose={() => setViewPhoto(null)}>
            <View style={styles.modalOverlay}>
              <View style={styles.modalBox}>
                {viewPhoto && (
                  <View style={{ width: '100%', alignItems: 'center' }}>
                    <Image source={{ uri: `${API_URL}${viewPhoto.foto_url}` }} style={styles.modalImageFull} />
                    <Text style={styles.modalScoreBig}>Akurasi: {viewPhoto.skor}%</Text>
                    <Text style={{ color: '#aaa', marginBottom: 20 }}>Jam: {viewPhoto.jam}</Text>
                  </View>
                )}
                <TouchableOpacity style={styles.closeModalBtn} onPress={() => setViewPhoto(null)}>
                  <Text style={styles.closeModalText}>TUTUP</Text>
                </TouchableOpacity>
              </View>
            </View>
          </Modal>
        </View>
      </ImageBackground>
    );
  }

  // ── SCREEN: KAMERA ────────────────────────────────────
  return (
    <View style={styles.container}>
      <CameraView
        style={StyleSheet.absoluteFill}
        ref={cameraRef}
        facing={facing}
        zoom={zoomLevel}
      />

      {/* Bbox overlay */}
      <View style={StyleSheet.absoluteFill} pointerEvents="none">
        {renderBoxes()}
      </View>

      {/* Top controls */}
      <View style={styles.topControls}>
        <TouchableOpacity style={styles.iconBtn} onPress={goBackHome}>
          <Ionicons name="arrow-back" size={28} color="#fff" />
        </TouchableOpacity>
        <TouchableOpacity style={styles.iconBtn} onPress={toggleCameraFacing}>
          <Ionicons name="camera-reverse" size={28} color="#fff" />
        </TouchableOpacity>
      </View>

      {/* Zoom panel */}
      <View style={styles.zoomPanel}>
        <TouchableOpacity style={styles.zoomBtn} onPress={zoomIn}>
          <Ionicons name="add" size={28} color="#fff" />
        </TouchableOpacity>
        <View style={styles.zoomIndicator}>
          <Text style={styles.zoomText}>{(zoomLevel * 10 + 1).toFixed(1)}x</Text>
        </View>
        <TouchableOpacity style={styles.zoomBtn} onPress={zoomOut}>
          <Ionicons name="remove" size={28} color="#fff" />
        </TouchableOpacity>
      </View>

      {/* Status badge */}
      <View style={styles.overlay}>
        <View style={[styles.statusBadge, { backgroundColor: badgeBg }]}>
          <Ionicons name={statusIcon} size={18} color="#fff" style={{ marginRight: 5 }} />
          <Text style={styles.status}>{statusText}</Text>
        </View>
      </View>

      {/* VIP card */}
      <View style={styles.listContainer}>
        {vips.map((v, i) => (
          <View key={i} style={styles.cardGold}>
            <Ionicons name="star" size={24} color="#D4AF37" style={{ marginRight: 15 }} />
            <View>
              <Text style={styles.cardNameGold}>{v.identity}</Text>
              <Text style={styles.cardConfGold}>Match Score: {v.confidence}%</Text>
            </View>
          </View>
        ))}
      </View>

      {/* Scan button */}
      <TouchableOpacity
        style={[styles.scanBtn, { backgroundColor: isScanning ? '#B71C1C' : '#1B5E20' }]}
        onPress={toggleScan}
      >
        <Ionicons name={isScanning ? "stop-circle" : "play-circle"} size={24} color="#fff" style={{ marginRight: 8 }} />
        <Text style={styles.btnTextWhite}>{isScanning ? "STOP SCAN" : "START SCAN"}</Text>
      </TouchableOpacity>
    </View>
  );
}

const styles = StyleSheet.create({
  container:       { flex: 1, backgroundColor: '#000' },
  center:          { flex: 1, justifyContent: 'center', alignItems: 'center', backgroundColor: '#121212' },
  bgImage:         { flex: 1, resizeMode: 'cover' },
  darkOverlay:     { flex: 1, backgroundColor: 'rgba(0,0,0,0.75)', justifyContent: 'center', alignItems: 'center' },
  qrOverlay:       { ...StyleSheet.absoluteFillObject, backgroundColor: 'rgba(0,0,0,0.6)', justifyContent: 'space-around', alignItems: 'center', paddingVertical: 50 },
  qrHeader:        { alignItems: 'center', marginTop: 40 },
  qrTitle:         { color: '#D4AF37', fontSize: 32, fontWeight: 'bold', marginTop: 10, letterSpacing: 2 },
  qrSubtitle:      { color: '#fff', fontSize: 14, marginTop: 5 },
  qrTargetBox:     { width: 250, height: 250, borderWidth: 4, borderColor: '#D4AF37', borderRadius: 20, backgroundColor: 'rgba(255,255,255,0.1)' },
  btnOutlineTebal: { padding: 15, borderWidth: 2, borderColor: '#D4AF37', borderRadius: 20 },
  titleContainer:  { alignItems: 'center', marginBottom: 60 },
  title:           { fontSize: 40, fontWeight: '900', color: '#fff', letterSpacing: 2, marginTop: 10 },
  subtitle:        { fontSize: 16, color: '#D4AF37', letterSpacing: 4, textTransform: 'uppercase', marginTop: 5 },
  btnGold:         { flexDirection: 'row', backgroundColor: '#D4AF37', paddingVertical: 18, paddingHorizontal: 40, borderRadius: 30, marginBottom: 20, width: 320, alignItems: 'center', justifyContent: 'center', shadowColor: '#D4AF37', shadowOpacity: 0.4, shadowRadius: 10, elevation: 5 },
  btnOutline:      { flexDirection: 'row', backgroundColor: 'transparent', borderWidth: 2, borderColor: '#D4AF37', paddingVertical: 18, paddingHorizontal: 40, borderRadius: 30, width: 320, alignItems: 'center', justifyContent: 'center' },
  btnTextDark:     { color: '#000', fontWeight: 'bold', fontSize: 16, letterSpacing: 1 },
  btnTextGold:     { color: '#D4AF37', fontWeight: 'bold', fontSize: 16, letterSpacing: 1 },
  btnTextWhite:    { color: '#fff', fontWeight: 'bold', fontSize: 16, letterSpacing: 1 },
  iconSpaced:      { marginRight: 10 },
  tokenBadge:      { position: 'absolute', top: 50, right: 20, flexDirection: 'row', alignItems: 'center', backgroundColor: 'rgba(0,0,0,0.5)', padding: 8, borderRadius: 15, borderWidth: 1, borderColor: '#D4AF37' },
  tokenText:       { color: '#D4AF37', fontSize: 10, fontWeight: 'bold' },
  logoutBtn:       { marginTop: 40 },
  logoutText:      { color: '#888', textDecorationLine: 'underline' },
  headerContainer: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', width: '100%', paddingHorizontal: 20, paddingTop: 60, marginBottom: 20 },
  backBtn:         { padding: 10, backgroundColor: 'rgba(212,175,55,0.15)', borderRadius: 12 },
  headerTitle:     { color: '#D4AF37', fontSize: 22, fontWeight: 'bold', letterSpacing: 1 },
  emptyContainer:  { alignItems: 'center', marginTop: 100 },
  emptyText:       { color: '#888', marginTop: 15, fontSize: 16 },
  scrollArea:      { paddingHorizontal: 20, paddingBottom: 50, width },
  folderCard:      { flexDirection: 'row', backgroundColor: 'rgba(20,20,20,0.8)', borderRadius: 15, padding: 20, marginBottom: 15, alignItems: 'center', borderWidth: 1, borderColor: '#333' },
  folderTitle:     { color: '#fff', fontSize: 20, fontWeight: 'bold' },
  folderSub:       { color: '#888', fontSize: 14, marginTop: 4 },
  vipFolderCard:   { flexDirection: 'row', backgroundColor: 'rgba(20,20,20,0.8)', borderRadius: 15, padding: 15, marginBottom: 15, alignItems: 'center', borderWidth: 1, borderColor: '#333' },
  vipThumb:        { width: 60, height: 60, borderRadius: 30, borderWidth: 2, borderColor: '#D4AF37' },
  vipInfo:         { marginLeft: 15, flex: 1 },
  vipName:         { color: '#fff', fontSize: 22, fontWeight: 'bold' },
  vipSub:          { color: '#aaa', fontSize: 13 },
  photoCard:       { flexDirection: 'column', backgroundColor: 'rgba(255,255,255,0.05)', borderRadius: 20, marginBottom: 25, overflow: 'hidden', borderWidth: 1, borderColor: 'rgba(212,175,55,0.3)' },
  fullImage:       { width: '100%', height: 350, resizeMode: 'cover' },
  infoContainer:   { padding: 20, backgroundColor: 'rgba(0,0,0,0.8)' },
  tamuName:        { color: '#fff', fontSize: 26, fontWeight: 'bold', letterSpacing: 0.5 },
  scoreRow:        { flexDirection: 'row', alignItems: 'center', marginTop: 6 },
  tamuScore:       { color: '#ccc', fontSize: 15 },
  modalOverlay:    { flex: 1, backgroundColor: 'rgba(0,0,0,0.9)', justifyContent: 'center', alignItems: 'center' },
  modalBox:        { width: width * 0.85, backgroundColor: '#1A1A1A', borderRadius: 25, padding: 20, alignItems: 'center', borderWidth: 1, borderColor: '#D4AF37' },
  modalImageFull:  { width: '100%', height: 300, borderRadius: 15, marginBottom: 20, resizeMode: 'cover' },
  modalScoreBig:   { color: '#D4AF37', fontSize: 16, fontWeight: 'bold', letterSpacing: 1 },
  closeModalBtn:   { backgroundColor: '#333', paddingVertical: 15, paddingHorizontal: 50, borderRadius: 30, marginTop: 10 },
  closeModalText:  { color: '#fff', fontWeight: 'bold', fontSize: 14, letterSpacing: 1 },
  topControls:     { position: 'absolute', top: 50, left: 20, right: 20, flexDirection: 'row', justifyContent: 'space-between', zIndex: 10 },
  iconBtn:         { backgroundColor: 'rgba(0,0,0,0.6)', padding: 12, borderRadius: 50 },
  overlay:         { ...StyleSheet.absoluteFillObject, justifyContent: 'center', alignItems: 'center' },
  statusBadge:     { flexDirection: 'row', marginTop: 20, paddingVertical: 10, paddingHorizontal: 20, borderRadius: 20, alignItems: 'center' },
  status:          { color: '#fff', fontWeight: 'bold', fontSize: 12, letterSpacing: 1 },
  scanBtn:         { position: 'absolute', bottom: 50, alignSelf: 'center', flexDirection: 'row', paddingVertical: 18, paddingHorizontal: 30, borderRadius: 30, alignItems: 'center', elevation: 5 },
  listContainer:   { position: 'absolute', top: 120, left: 20, right: 20 },
  cardGold:        { flexDirection: 'row', backgroundColor: 'rgba(20,20,20,0.9)', padding: 20, borderRadius: 20, alignItems: 'center', borderWidth: 1, borderColor: '#D4AF37', shadowColor: '#D4AF37', shadowOpacity: 0.3, shadowRadius: 10 },
  cardNameGold:    { color: '#fff', fontSize: 22, fontWeight: 'bold' },
  cardConfGold:    { color: '#D4AF37', fontSize: 14, marginTop: 3 },
  zoomPanel:       { position: 'absolute', right: 20, top: height * 0.35, backgroundColor: 'rgba(0,0,0,0.7)', borderRadius: 20, borderWidth: 1, borderColor: '#D4AF37', alignItems: 'center', paddingVertical: 10, zIndex: 10 },
  zoomBtn:         { padding: 15 },
  zoomIndicator:   { paddingVertical: 10, borderTopWidth: 1, borderBottomWidth: 1, borderColor: 'rgba(212,175,55,0.3)', width: '100%', alignItems: 'center' },
  zoomText:        { color: '#D4AF37', fontWeight: 'bold', fontSize: 16 },
});