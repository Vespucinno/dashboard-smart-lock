import csv
import io
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from functools import wraps

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, Response
import paho.mqtt.client as mqtt

load_dotenv()

app = Flask(__name__)
DB_PATH = os.getenv("DB_PATH", "access_logs.db")

MQTT_HOST = os.getenv("MQTT_HOST", "ob291f11.ala.asia-southeast1.emqxsl.com")
MQTT_PORT = int(os.getenv("MQTT_PORT", "8883"))
MQTT_USERNAME = os.getenv("MQTT_USERNAME", "")
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD", "")
MQTT_CLIENT_ID = os.getenv("MQTT_CLIENT_ID", "rfid-gate-dashboard")
MQTT_TLS_INSECURE = os.getenv("MQTT_TLS_INSECURE", "true").lower() == "true"

TOPIC_STATUS = os.getenv("MQTT_TOPIC_STATUS", "rizky/accessdoor/af73/status")
TOPIC_COMMAND = os.getenv("MQTT_TOPIC_COMMAND", "rizky/accessdoor/af73/command")
TOPIC_EVENTS = os.getenv("MQTT_TOPIC_EVENTS", "rizky/accessdoor/af73/events")

# Map each real RFID UID to its owner's name. Configure RFID_OWNERS_JSON in .env.
# Example: {"A1:B2:C3:D4":"Nama Pemilik","11:22:33:44":"Pemilik Kedua"}
try:
    RFID_OWNERS = json.loads(os.getenv("RFID_OWNERS_JSON", "{}"))
    if not isinstance(RFID_OWNERS, dict):
        RFID_OWNERS = {}
except json.JSONDecodeError:
    RFID_OWNERS = {}


def owner_name_for_uid(uid):
    # Normalize UID matching so letter case and surrounding spaces do not matter.
    normalized_uid = str(uid).strip().upper().replace("-", ":").replace(" ", "")
    for registered_uid, owner_name in RFID_OWNERS.items():
        candidate = str(registered_uid).strip().upper().replace("-", ":").replace(" ", "")
        if candidate == normalized_uid:
            return str(owner_name).strip() or "Nama belum diatur"
    return "Pemilik tidak dikenal"

state_lock = threading.Lock()
gate_state = {
    "connected": False,
    "gate": "unknown",
    "last_event": None,
    "last_message": None,
    "updated_at": None,
    "mqtt_error": None,
}
mqtt_client = None


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS access_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                uid TEXT NOT NULL,
                owner_name TEXT NOT NULL DEFAULT 'Pemilik tidak dikenal',
                status TEXT NOT NULL,
                door_id TEXT NOT NULL,
                source TEXT DEFAULT 'rfid',
                raw_payload TEXT
            )
        """)
        # Migrate databases created by the previous version.
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(access_logs)").fetchall()}
        if "owner_name" not in columns:
            conn.execute("ALTER TABLE access_logs ADD COLUMN owner_name TEXT NOT NULL DEFAULT 'Pemilik tidak dikenal'")
        # Backfill existing records: prefer configured UID mapping, then any name already
        # present in the raw MQTT JSON payload. This lets older logs display names too.
        old_rows = conn.execute(
            "SELECT id, uid, raw_payload FROM access_logs ORDER BY id"
        ).fetchall()
        for row in old_rows:
            mapped_name = owner_name_for_uid(row["uid"])
            payload_name = owner_name_from_payload(row["raw_payload"])
            if mapped_name != "Pemilik tidak dikenal":
                resolved_name = mapped_name
            elif payload_name:
                resolved_name = payload_name
            else:
                resolved_name = "Pemilik tidak dikenal"
            conn.execute(
                "UPDATE access_logs SET owner_name = ? WHERE id = ?",
                (resolved_name, row["id"]),
            )
        conn.commit()


def parse_payload(payload):
    try:
        decoded = payload.decode("utf-8", errors="replace").strip()
    except AttributeError:
        decoded = str(payload).strip()
    try:
        return json.loads(decoded)
    except (json.JSONDecodeError, TypeError):
        return decoded


def owner_name_from_payload(raw_payload):
    """Extract the card owner's name directly from the stored MQTT payload."""
    try:
        payload_data = json.loads(raw_payload or "{}")
        # Also handle payloads that were JSON-encoded twice.
        if isinstance(payload_data, str):
            payload_data = json.loads(payload_data)
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(payload_data, dict):
        return None

    # Match field names without depending on capitalization or underscores.
    accepted_keys = {"name", "ownername", "nama", "namapemilik", "pemilik", "owner"}
    for key, value in payload_data.items():
        normalized_key = str(key).strip().lower().replace("_", "").replace("-", "")
        if normalized_key in accepted_keys and isinstance(value, str) and value.strip():
            return value.strip()
    return None


def normalize_gate_state(value):
    text = str(value).strip().lower()
    if text in ("open", "opened", "unlock", "unlocked", "1", "true"):
        return "open"
    if text in ("closed", "close", "lock", "locked", "0", "false"):
        return "closed"
    return "unknown"


def save_event(data, raw_payload):
    if not isinstance(data, dict):
        return
    uid = str(data.get("uid", "")).strip()
    result = str(data.get("result", data.get("status", "unknown"))).strip().lower()
    if result in ("allowed", "access_granted", "success"):
        result = "granted"
    elif result in ("rejected", "access_denied", "failure", "failed"):
        result = "denied"
    if not uid:
        # Ignore non-access event messages without a UID.
        return
    if result not in ("granted", "denied"):
        result = "unknown"
    door_id = str(data.get("door", data.get("door_id", "1")))
    source = str(data.get("source", "rfid"))
    timestamp = now_iso()
    owner_name = owner_name_for_uid(uid)
    if owner_name == "Pemilik tidak dikenal":
        payload_name = owner_name_from_payload(raw_payload)
        if payload_name:
            owner_name = payload_name

    with db_connection() as conn:
        conn.execute(
            """INSERT INTO access_logs (timestamp, uid, owner_name, status, door_id, source, raw_payload)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (timestamp, uid, owner_name, result, door_id, source, raw_payload),
        )
        conn.commit()

    with state_lock:
        state_lock  # keep updates in the same lock scope
        gate_state["last_event"] = {
            "timestamp": timestamp,
            "uid": uid,
            "owner_name": owner_name,
            "status": result,
            "door_id": door_id,
            "source": source,
        }
        gate_state["updated_at"] = timestamp


def on_connect(client, userdata, flags, reason_code, properties=None):
    connected = getattr(reason_code, "value", reason_code) == 0
    with state_lock:
        gate_state["connected"] = bool(connected)
        gate_state["mqtt_error"] = None if connected else f"MQTT connection failed: {reason_code}"
    if connected:
        client.subscribe([(TOPIC_STATUS, 0), (TOPIC_EVENTS, 0)])
        print(f"[MQTT] Connected; subscribed to {TOPIC_STATUS} and {TOPIC_EVENTS}")
    else:
        print(f"[MQTT] Connect failed: {reason_code}")


def on_disconnect(client, userdata, disconnect_flags, reason_code, properties=None):
    with state_lock:
        gate_state["connected"] = False
        if getattr(reason_code, "value", reason_code) != 0:
            gate_state["mqtt_error"] = f"MQTT disconnected: {reason_code}"


def on_message(client, userdata, msg):
    data = parse_payload(msg.payload)
    raw = msg.payload.decode("utf-8", errors="replace")

    if msg.topic == TOPIC_EVENTS:
        save_event(data, raw)
        return

    # Accept status as JSON (e.g. {"gate":"open"}) or plain text ("locked"/"unlocked").
    status_value = data
    if isinstance(data, dict):
        status_value = data.get("gate", data.get("state", data.get("status", data.get("door", ""))))
    normalized = normalize_gate_state(status_value)
    with state_lock:
        if normalized != "unknown":
            gate_state["gate"] = normalized
        gate_state["last_message"] = data
        gate_state["updated_at"] = now_iso()


def setup_mqtt():
    global mqtt_client
    if not MQTT_HOST:
        return
    try:
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=MQTT_CLIENT_ID,
            protocol=mqtt.MQTTv311,
        )
        if MQTT_USERNAME:
            client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
        client.tls_set()
        if MQTT_TLS_INSECURE:
            # For local simulation only. Disable this and use valid certificates in production.
            client.tls_insecure_set(True)
        client.on_connect = on_connect
        client.on_disconnect = on_disconnect
        client.on_message = on_message
        mqtt_client = client
        client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=60)
        client.loop_start()
    except Exception as exc:
        with state_lock:
            gate_state["mqtt_error"] = str(exc)
        print(f"[MQTT] Setup error: {exc}")


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/status")
def api_status():
    with state_lock:
        data = dict(gate_state)
        data["last_event"] = dict(gate_state["last_event"]) if gate_state["last_event"] else None
    return jsonify(data)


@app.get("/api/logs")
def api_logs():
    try:
        limit = max(1, min(int(request.args.get("limit", "100")), 1000))
    except ValueError:
        limit = 100
    with db_connection() as conn:
        rows = conn.execute(
            "SELECT id, timestamp, uid, owner_name, status, door_id, source, raw_payload FROM access_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    output = []
    for row in rows:
        item = dict(row)
        mapped_name = owner_name_for_uid(item.get("uid", ""))
        payload_name = owner_name_from_payload(item.get("raw_payload"))
        # Always provide a useful display value to the frontend.
        if mapped_name != "Pemilik tidak dikenal":
            item["owner_name"] = mapped_name
        elif payload_name:
            item["owner_name"] = payload_name
        elif not item.get("owner_name") or item["owner_name"] == "Pemilik tidak dikenal":
            item["owner_name"] = "Pemilik tidak dikenal"
        item.pop("raw_payload", None)
        output.append(item)
    return jsonify(output)


def publish_command(command):
    if mqtt_client is None:
        return False, "MQTT client has not been initialized."
    with state_lock:
        connected = gate_state["connected"]
    if not connected:
        return False, "MQTT is not connected. Check broker credentials and network."
    info = mqtt_client.publish(TOPIC_COMMAND, command, qos=1, retain=False)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        return False, f"MQTT publish failed with code {info.rc}."
    return True, f"Command '{command}' sent."


@app.post("/api/unlock")
def api_unlock():
    ok, message = publish_command("unlock")
    if not ok:
        return jsonify({"ok": False, "message": message}), 503
    return jsonify({"ok": True, "message": message})


@app.post("/api/lock")
def api_lock():
    ok, message = publish_command("lock")
    if not ok:
        return jsonify({"ok": False, "message": message}), 503
    return jsonify({"ok": True, "message": message})


@app.get("/api/export.csv")
def export_csv():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Waktu", "Nama Pemilik", "UID Kartu", "Status Akses", "ID Pintu", "Sumber"])
    with db_connection() as conn:
        rows = conn.execute(
            "SELECT id, timestamp, owner_name, uid, status, door_id, source FROM access_logs ORDER BY id DESC"
        ).fetchall()
    for row in rows:
        writer.writerow([row["id"], row["timestamp"], row["owner_name"], row["uid"], row["status"], row["door_id"], row["source"]])
    csv_data = "\ufeff" + output.getvalue()
    filename = f"rfid-access-logs-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(
        csv_data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


if __name__ == "__main__":
    init_db()
    setup_mqtt()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=False)
