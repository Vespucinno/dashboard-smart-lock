const $ = (id) => document.getElementById(id);
const state = { logs: [], status: null, lastEventKey: null };

function updateClock() {
  const now = new Date();
  $('clock').textContent = now.toLocaleTimeString('id-ID', { hour12: false });
  $('date-label').textContent = now.toLocaleDateString('id-ID', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' });
}
setInterval(updateClock, 1000); updateClock();

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}
function formatTime(value) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString('id-ID', { day:'2-digit', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false });
}
function setGateState(gate) {
  const normalized = ['open', 'closed'].includes(gate) ? gate : 'unknown';
  $('gate-scene').dataset.state = normalized;
  const text = normalized === 'open' ? 'OPEN' : normalized === 'closed' ? 'CLOSED' : 'UNKNOWN';
  $('gate-state-text').textContent = text;
  $('gate-state-text').className = `stat-value state-value ${normalized}`;
  $('scene-state-label').textContent = `STATUS ${text}`;
  if (normalized === 'open') {
    $('gate-state-foot').innerHTML = '<span class="mini-dot green"></span> Gerbang terbuka';
    $('gate-action-title').textContent = 'Gerbang sedang terbuka';
    $('gate-action-desc').textContent = 'Akses terbuka. Kunci kembali jika sudah selesai.';
  } else if (normalized === 'closed') {
    $('gate-state-foot').innerHTML = '<span class="mini-dot"></span> Gerbang terkunci';
    $('gate-action-title').textContent = 'Gerbang terkunci';
    $('gate-action-desc').textContent = 'Sistem siap membaca kartu RFID.';
  } else {
    $('gate-state-foot').innerHTML = '<span class="mini-dot"></span> Menunggu status ESP32';
    $('gate-action-title').textContent = 'Menunggu koneksi';
    $('gate-action-desc').textContent = 'Status gerbang akan diperbarui dari ESP32 melalui MQTT.';
  }
}
function renderLatest(event) {
  if (!event) return;
  const key = `${event.timestamp}|${event.uid}|${event.status}`;
  if (state.lastEventKey === key) return;
  state.lastEventKey = key;
  const status = ['granted', 'denied'].includes(event.status) ? event.status : 'unknown';
  $('latest-event').innerHTML = `
    <div class="empty-orb">${status === 'granted' ? '✓' : status === 'denied' ? '×' : '⌁'}</div>
    <p>${status === 'granted' ? 'Akses diberikan' : status === 'denied' ? 'Akses ditolak' : 'Event RFID diterima'}</p>
    <div class="latest-event-uid">${escapeHtml(event.uid || 'UID tidak tersedia')}</div>
    <span class="event-status ${status}">${status.toUpperCase()}</span>
    <div class="latest-meta">${escapeHtml(formatTime(event.timestamp))}<br>DOOR ${escapeHtml(event.door_id || '1')} · ${escapeHtml((event.source || 'rfid').toUpperCase())}</div>`;
}
function renderLogs(logs) {
  state.logs = logs;
  const body = $('logs-body');
  if (!logs.length) {
    body.innerHTML = '<tr><td colspan="6" class="table-empty">Belum ada log. Pindai kartu RFID untuk memulai.</td></tr>';
  } else {
    body.innerHTML = logs.map((log) => {
      const status = ['granted', 'denied'].includes(log.status) ? log.status : 'unknown';
      return `<tr>
        <td class="id-cell">#${escapeHtml(log.id)}</td>
        <td>${escapeHtml(formatTime(log.timestamp))}</td>
        <td class="uid-cell">${escapeHtml(log.owner_name || 'Pemilik tidak dikenal')}</td>
        <td><span class="status-pill ${status}">${status.toUpperCase()}</span></td>
        <td>DOOR ${escapeHtml(log.door_id)}</td>
        <td>${escapeHtml((log.source || 'rfid').toUpperCase())}</td>
      </tr>`;
    }).join('');
  }
  $('records-count').textContent = `${logs.length} RECORD${logs.length === 1 ? '' : 'S'}`;
  $('total-scans').textContent = logs.length;
  $('granted-count').textContent = logs.filter(x => x.status === 'granted').length;
  $('denied-count').textContent = logs.filter(x => x.status === 'denied').length;
}
async function refreshStatus() {
  try {
    const response = await fetch('/api/status', { cache: 'no-store' });
    const data = await response.json();
    state.status = data;
    const pill = $('mqtt-pill');
    pill.classList.toggle('connected', !!data.connected);
    pill.classList.toggle('disconnected', !data.connected);
    $('mqtt-label').textContent = data.connected ? 'MQTT Connected' : 'MQTT Offline';
    if (data.gate) setGateState(data.gate);
    renderLatest(data.last_event);
    if (data.mqtt_error) pill.title = data.mqtt_error;
    else pill.title = '';
  } catch (error) {
    $('mqtt-label').textContent = 'Backend Offline';
    $('mqtt-pill').classList.add('disconnected');
  }
}
async function refreshLogs() {
  try {
    const response = await fetch('/api/logs?limit=100', { cache: 'no-store' });
    renderLogs(await response.json());
  } catch (error) {
    $('logs-body').innerHTML = '<tr><td colspan="6" class="table-empty">Tidak dapat mengambil data dari backend.</td></tr>';
  }
}
async function sendCommand(command) {
  const button = command === 'unlock' ? $('unlock-btn') : $('lock-btn');
  button.disabled = true;
  showNotice('Mengirim perintah ke ESP32…', false);
  try {
    const response = await fetch(`/api/${command}`, { method: 'POST' });
    const result = await response.json();
    showNotice(result.message || (result.ok ? 'Perintah terkirim.' : 'Perintah gagal.'), !response.ok || !result.ok);
  } catch (error) {
    showNotice('Tidak dapat menghubungi backend Python.', true);
  } finally {
    button.disabled = false;
  }
}
function showNotice(message, isError) {
  const notice = $('notice');
  notice.textContent = message;
  notice.classList.toggle('error', !!isError);
  notice.classList.add('show');
  clearTimeout(showNotice.timer);
  showNotice.timer = setTimeout(() => notice.classList.remove('show'), 4500);
}
$('unlock-btn').addEventListener('click', () => sendCommand('unlock'));
$('lock-btn').addEventListener('click', () => sendCommand('lock'));

async function refreshAll() {
  await Promise.all([refreshStatus(), refreshLogs()]);
}
refreshAll();
setInterval(refreshAll, 3000);
