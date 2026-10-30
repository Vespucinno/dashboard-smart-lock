# GateOS — Dashboard RFID ESP32

Dashboard satu gerbang dengan backend Python (Flask), MQTT, database SQLite, tabel riwayat akses, dan ekspor CSV.

## Fitur
- Visualisasi gerbang virtual yang terbuka/tertutup berdasarkan pesan status MQTT.
- Tombol **Buka** dan **Kunci** mengirim perintah `unlock` / `lock` ke ESP32.
- Riwayat menampilkan nama pemilik berdasarkan pemetaan UID, waktu diterima backend, status `granted`/`denied`, ID pintu, dan sumber. UID tetap disimpan di database untuk audit dan disertakan pada file CSV.
- Riwayat tersimpan di `access_logs.db` (SQLite), sehingga tidak hilang saat server restart.
- Tombol **Download CSV** mengunduh semua log.
- Dashboard refresh otomatis setiap 3 detik.

## 1. Persiapan
Disarankan Python 3.10 atau lebih baru.

### Windows PowerShell
```powershell
cd rfid_gate_dashboard
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Jika PowerShell menolak aktivasi environment, jalankan perintah ini dari Command Prompt:
```bat
.venv\Scripts\activate.bat
```

### Linux
```bash
cd rfid_gate_dashboard
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## 2. Konfigurasi broker
Buka `.env`, lalu isi `MQTT_USERNAME` dan `MQTT_PASSWORD` sesuai kredensial EMQX milikmu. Pastikan tiga topic sama dengan sketch ESP32:
- `rizky/accessdoor/af73/status`
- `rizky/accessdoor/af73/command`
- `rizky/accessdoor/af73/events`

Backend subscribe ke topic `status` dan `events`; backend publish perintah ke topic `command`.

Atur pemetaan UID ke nama di `.env` melalui `RFID_OWNERS_JSON`. Contoh:
```env
RFID_OWNERS_JSON={"A1:B2:C3:D4":"Nama Pemilik 1","11:22:33:44":"Nama Pemilik 2"}
```
Ganti UID contoh dan nama dengan data pemilik kartu sebenarnya. Gunakan UID sebagai kunci; MFRC522 tidak membaca nama pemilik secara langsung. Jika UID belum dipetakan, dashboard menampilkan `Pemilik tidak dikenal`. Nama yang ditampilkan pada tabel riwayat adalah nama hasil pemetaan ini.

**Penting:** sketch ESP32 harus memublikasikan event pemindaian sebagai JSON pada topic `.../events`, misalnya:
```json
{"uid":"A1:B2:C3:D4","result":"granted","door":1,"source":"rfid"}
```
Untuk kartu yang tidak terdaftar, kirim `result` bernilai `denied`. UID di atas hanya contoh.

Untuk tampilan gerbang yang akurat, ESP32 juga perlu mengirim status gerbang ke topic `.../status`. Backend menerima status JSON seperti `{"gate":"open"}` / `{"gate":"closed"}` atau teks sederhana `unlocked` / `locked`. Jika format status dari sketch berbeda, sesuaikan parsing `on_message()` di `app.py`.

## 3. Jalankan
```bash
python app.py
```
Buka http://127.0.0.1:5000 di browser.

## Catatan
- Timestamp log adalah waktu lokal server saat event diterima; sketch awal hanya mengirim `uptime_ms`, bukan waktu kalender.
- `MQTT_TLS_INSECURE=true` mempermudah pengujian Wokwi, tetapi menonaktifkan verifikasi sertifikat broker. Untuk penggunaan nyata, atur `MQTT_TLS_INSECURE=false`.
- Jika MQTT tidak tersambung, dashboard tetap terbuka dan log lokal yang sudah tersimpan masih bisa dilihat/diunduh.


## Catatan nama pemilik pada tabel
Frontend mengambil kolom `owner_name` dari endpoint `/api/logs`, bukan menampilkan `raw_payload`. Saat startup, backend memperbarui log lama: nama diambil dari pemetaan `RFID_OWNERS_JSON`; jika tidak ditemukan, backend mencoba membaca field `name`, `owner_name`, `nama`, atau `pemilik` dari payload JSON lama. Kolom `raw_payload` tidak dikirim ke frontend.
