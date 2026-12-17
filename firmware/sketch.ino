#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <SPI.h>
#include <MFRC522.h>
#include <ESP32Servo.h>

// =====================================
// PIN: SATU PINTU, SATU RFID READER
// =====================================
#define RFID_SDA    5
#define RFID_SCK    18
#define RFID_MOSI   23
#define RFID_MISO   19
#define RFID_RST    22

#define BUZZER_PIN  25
#define LED_PIN      2
#define SERVO_PIN   13

// =====================================
// KONFIGURASI
// =====================================
const unsigned long WAKTU_NYALA = 8000;
const unsigned long MQTT_RETRY_INTERVAL = 5000;

const int LOCK_ANGLE = 0;
const int UNLOCK_ANGLE = 90;

// =====================================
// RFID DAN SERVO
// =====================================
MFRC522 rfid(RFID_SDA, RFID_RST);
Servo servoPintu;

// =====================================
// DATA TAG TERDAFTAR
// UID di bawah hanya contoh.
// Ganti dengan UID tag yang tampil di Serial Monitor.
// MFRC522 membaca UID, bukan warna fisik kartu.
// Warna di sini adalah label yang dipetakan ke UID.
// =====================================
struct TagTerdaftar {
  const char* uid;
  const char* nama;
  const char* warna;
};

const TagTerdaftar DAFTAR_TAG[] = {
  {"AA:BB:CC:DD", "Dimas Pratama", "Merah"},
  {"11:22:33:44", "Raka Mahendra", "Hijau"},
  {"55:66:77:88", "Salsa Maharani", "Kuning"}
};

const int JUMLAH_TAG = sizeof(DAFTAR_TAG) / sizeof(DAFTAR_TAG[0]);

// =====================================
// WIFI
// =====================================
const char* WIFI_SSID = "Wokwi-GUEST";
const char* WIFI_PASSWORD = "";

// =====================================
// EMQX CLOUD
// =====================================
const char* MQTT_HOST = "ob291f11.ala.asia-southeast1.emqxsl.com";
const int MQTT_PORT = 8883;

// Ganti dengan kredensial EMQX Cloud milikmu.
const char* MQTT_USER = "admin";
const char* MQTT_PASSWORD = "admin123";

// =====================================
// MQTT TOPICS
// =====================================
const char* TOPIC_STATUS =
  "rizky/accessdoor/af73/status";

const char* TOPIC_COMMAND =
  "rizky/accessdoor/af73/command";

const char* TOPIC_EVENT =
  "rizky/accessdoor/af73/events";

// =====================================
// MQTT CLIENT
// =====================================
WiFiClientSecure secureClient;
PubSubClient mqtt(secureClient);

// =====================================
// STATUS PINTU
// =====================================
bool pintuBuka = false;
bool remoteHoldOpen = false;

unsigned long waktuNyala = 0;
unsigned long percobaanMQTT = 0;

// =====================================
// BUZZER: DURASI TERBATAS, NON-BLOCKING
// =====================================
bool buzzerAktif = false;
unsigned long buzzerBerhentiPada = 0;

void bunyiBuzzer(unsigned int frekuensi, unsigned long durasi) {
  noTone(BUZZER_PIN);
  digitalWrite(BUZZER_PIN, LOW);

  if (durasi == 0) {
    buzzerAktif = false;
    return;
  }

  tone(BUZZER_PIN, frekuensi);
  buzzerAktif = true;
  buzzerBerhentiPada = millis() + durasi;
}

void updateBuzzer() {
  if (buzzerAktif && (long)(millis() - buzzerBerhentiPada) >= 0) {
    noTone(BUZZER_PIN);
    digitalWrite(BUZZER_PIN, LOW);
    buzzerAktif = false;
  }
}

// =====================================
// UTILITAS UID
// =====================================
String bacaUID() {
  String uid = "";

  for (byte i = 0; i < rfid.uid.size; i++) {
    if (rfid.uid.uidByte[i] < 0x10) {
      uid += "0";
    }

    if (i > 0) {
      uid += ":";
    }

    uid += String(rfid.uid.uidByte[i], HEX);
  }

  uid.toUpperCase();
  return uid;
}

int cariTag(const String& uid) {
  for (int i = 0; i < JUMLAH_TAG; i++) {
    if (uid.equalsIgnoreCase(DAFTAR_TAG[i].uid)) {
      return i;
    }
  }

  return -1;
}

String jsonEscape(const String& value) {
  String hasil;

  for (unsigned int i = 0; i < value.length(); i++) {
    char c = value[i];

    if (c == '"' || c == '\\') {
      hasil += '\\';
      hasil += c;
    } else if (c == '\n') {
      hasil += "\\n";
    } else if (c != '\r') {
      hasil += c;
    }
  }

  return hasil;
}

// =====================================
// KIRIM EVENT UNTUK DASHBOARD / HISTORY
// Backend sebaiknya menambahkan timestamp kalender
// saat menerima event.
// =====================================
void publishAccessEvent(
  const String& uid,
  const char* nama,
  const char* warna,
  bool diizinkan
) {
  if (!mqtt.connected()) {
    Serial.println("MQTT offline: event tidak dapat dikirim.");
    return;
  }

  String payload = "{";
  payload += "\"uid\":\"" + jsonEscape(uid) + "\",";
  payload += "\"name\":\"" + jsonEscape(nama) + "\",";
  payload += "\"color\":\"" + jsonEscape(warna) + "\",";
  payload += "\"door\":1,";
  payload += "\"result\":\"";
  payload += diizinkan ? "granted" : "denied";
  payload += "\",";
  payload += "\"source\":\"rfid\",";
  payload += "\"uptime_ms\":" + String(millis());
  payload += "}";

  bool berhasil = mqtt.publish(TOPIC_EVENT, payload.c_str(), false);

  Serial.println(berhasil
    ? "History event terkirim ke MQTT."
    : "Gagal mengirim event history.");
}

// =====================================
// PUBLIKASI STATUS PINTU
// =====================================
void publishDoorStatus(const char* status) {
  if (mqtt.connected()) {
    mqtt.publish(TOPIC_STATUS, status, true);
  }
}

// =====================================
// BUKA PINTU
// =====================================
void unlockDoor(bool manualControl = false) {
  servoPintu.write(UNLOCK_ANGLE);
  bunyiBuzzer(2000, 100);
  digitalWrite(LED_PIN, HIGH);

  pintuBuka = true;
  remoteHoldOpen = manualControl;

  if (!manualControl) {
    waktuNyala = millis();
  }

  publishDoorStatus("unlocked");

  Serial.println(manualControl
    ? "Pintu dibuka melalui website."
    : "Pintu dibuka melalui RFID.");
}

// =====================================
// KUNCI PINTU
// =====================================
void lockDoor() {
  servoPintu.write(LOCK_ANGLE);
  bunyiBuzzer(1000, 100);
  digitalWrite(LED_PIN, LOW);

  pintuBuka = false;
  remoteHoldOpen = false;

  publishDoorStatus("locked");
  Serial.println("Pintu dikunci.");
}

// =====================================
// CALLBACK MQTT: PERINTAH DARI WEBSITE
// =====================================
void mqttCallback(
  char* topic,
  byte* payload,
  unsigned int length
) {
  if (String(topic) != TOPIC_COMMAND) {
    return;
  }

  String command = "";

  for (unsigned int i = 0; i < length; i++) {
    command += (char)payload[i];
  }

  command.trim();
  command.toLowerCase();

  Serial.print("Perintah website: ");
  Serial.println(command);

  if (command == "unlock") {
    unlockDoor(true);
  } else if (command == "lock") {
    lockDoor();
  } else {
    Serial.println("Perintah tidak dikenal.");
  }
}

// =====================================
// KONEKSI MQTT
// =====================================
void connectMQTT() {
  Serial.println("Menghubungkan ke EMQX...");

  if (mqtt.connect("wokwi-door-af73", MQTT_USER, MQTT_PASSWORD)) {
    Serial.println("MQTT terhubung.");
    mqtt.subscribe(TOPIC_COMMAND);

    publishDoorStatus(pintuBuka ? "unlocked" : "locked");
  } else {
    Serial.print("MQTT gagal, state = ");
    Serial.println(mqtt.state());
  }
}

// =====================================
// SCAN RFID + VALIDASI UID
// =====================================
void scanRFID() {
  if (!rfid.PICC_IsNewCardPresent()) {
    return;
  }

  if (!rfid.PICC_ReadCardSerial()) {
    return;
  }

  String uid = bacaUID();
  int indeksTag = cariTag(uid);

  Serial.println("\n===== RIWAYAT AKSES RFID =====");
  Serial.print("UID: ");
  Serial.println(uid);

  if (indeksTag >= 0) {
    const TagTerdaftar& tag = DAFTAR_TAG[indeksTag];

    Serial.print("Nama: ");
    Serial.println(tag.nama);

    Serial.print("Label warna: ");
    Serial.println(tag.warna);

    Serial.println("Hasil: AKSES DITERIMA");

    publishAccessEvent(uid, tag.nama, tag.warna, true);

    if (!remoteHoldOpen) {
      unlockDoor(false);
    } else {
      Serial.println("Pintu sedang ditahan terbuka oleh website.");
    }
  } else {
    Serial.println("Nama: Tidak terdaftar");
    Serial.println("Label warna: Tidak diketahui");
    Serial.println("Hasil: AKSES DITOLAK");

    publishAccessEvent(uid, "Tidak terdaftar", "Tidak diketahui", false);
    bunyiBuzzer(500, 250);
  }

  Serial.println("==============================\n");

  rfid.PICC_HaltA();
  rfid.PCD_StopCrypto1();
}

// =====================================
// SETUP
// =====================================
void setup() {
  Serial.begin(115200);

  pinMode(BUZZER_PIN, OUTPUT);
  noTone(BUZZER_PIN);
  digitalWrite(BUZZER_PIN, LOW);

  pinMode(LED_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);

  servoPintu.setPeriodHertz(50);
  servoPintu.attach(SERVO_PIN);
  servoPintu.write(LOCK_ANGLE);

  SPI.begin(RFID_SCK, RFID_MISO, RFID_MOSI, RFID_SDA);
  rfid.PCD_Init();

  Serial.println("RFID reader siap.");

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Menghubungkan Wi-Fi");

  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }

  Serial.println("\nWi-Fi terhubung.");

  // Untuk pengujian Wokwi saja.
  // Pada produksi, gunakan verifikasi sertifikat CA.
  secureClient.setInsecure();

  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(mqttCallback);
  mqtt.setBufferSize(512);

  connectMQTT();
  percobaanMQTT = millis();

  Serial.println("Sistem siap. Tempelkan tag RFID.");
}

// =====================================
// LOOP
// =====================================
void loop() {
  if (!mqtt.connected()) {
    if (millis() - percobaanMQTT >= MQTT_RETRY_INTERVAL) {
      percobaanMQTT = millis();
      connectMQTT();
    }
  } else {
    mqtt.loop();
  }

  updateBuzzer();
  scanRFID();

  // Auto-lock setelah 8 detik hanya untuk akses RFID.
  // Perintah unlock dari website tetap terbuka sampai perintah lock.
  if (
    pintuBuka &&
    !remoteHoldOpen &&
    millis() - waktuNyala >= WAKTU_NYALA
  ) {
    lockDoor();
  }

  updateBuzzer();
}
