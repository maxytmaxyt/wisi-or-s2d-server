/**
 * sys_priority.js – Tuner-Prioritäten, Webhooks, Telegram & MQTT-Einstellungen
 */
function applyTunerPrioPreset(val) {
  const inp = document.getElementById('cfgTunerPrio');
  if (inp && val) inp.value = val;
}

async function loadTunerAndNotifySettings() {
  try {
    const res = await fetch('/api/settings');
    const data = await res.json();
    const s = data.settings || {};
    const prio = Array.isArray(s.tuner_priority) ? s.tuner_priority.join(',') : 'timer,app_proxy,satip,web_ui';
    const prioInp = document.getElementById('cfgTunerPrio');
    if (prioInp) prioInp.value = prio;
    const preset = document.getElementById('cfgPrioPreset');
    if (preset && [...preset.options].some(o => o.value === prio)) preset.value = prio;

    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v ?? ''; };
    const setChk = (id, v) => { const el = document.getElementById(id); if (el) el.checked = !!v; };
    setVal('cfgWebhookUrl', s.notify_webhook_url);
    setVal('cfgTgChat', s.notify_telegram_chat_id);
    setVal('cfgMqttHost', s.mqtt_broker_host);
    setVal('cfgMqttPort', s.mqtt_broker_port || 1883);
    setVal('cfgMqttPrefix', s.mqtt_topic_prefix || 'wisi_s2d');
    setVal('cfgMqttUser', s.mqtt_username);
    setChk('cfgNotifyRec', s.notify_on_recording);
    setChk('cfgNotifyConflict', s.notify_on_conflict);
    setChk('cfgNotifyConn', s.notify_on_connection);
    setChk('cfgMqttHa', s.mqtt_ha_discovery);
  } catch (e) {}
}

async function saveTunerAndNotifySettings() {
  const payload = {
    tuner_priority: (document.getElementById('cfgTunerPrio')?.value || 'timer,app_proxy,satip,web_ui').split(',').map(x => x.trim()).filter(Boolean),
    notify_webhook_url: document.getElementById('cfgWebhookUrl')?.value.trim() || '',
    notify_telegram_chat_id: document.getElementById('cfgTgChat')?.value.trim() || '',
    notify_on_recording: !!document.getElementById('cfgNotifyRec')?.checked,
    notify_on_conflict: !!document.getElementById('cfgNotifyConflict')?.checked,
    notify_on_connection: !!document.getElementById('cfgNotifyConn')?.checked,
    mqtt_broker_host: document.getElementById('cfgMqttHost')?.value.trim() || '',
    mqtt_broker_port: parseInt(document.getElementById('cfgMqttPort')?.value || '1883', 10) || 1883,
    mqtt_topic_prefix: document.getElementById('cfgMqttPrefix')?.value.trim() || 'wisi_s2d',
    mqtt_username: document.getElementById('cfgMqttUser')?.value.trim() || '',
    mqtt_ha_discovery: !!document.getElementById('cfgMqttHa')?.checked,
  };
  const tgTok = document.getElementById('cfgTgToken')?.value.trim();
  if (tgTok) payload.notify_telegram_bot_token = tgTok;
  const mqttPw = document.getElementById('cfgMqttPass')?.value;
  if (mqttPw) payload.mqtt_password = mqttPw;

  const res = await fetch('/api/settings', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  showToast(data.success ? 'Prioritäten & Benachrichtigungen gespeichert' : (data.message || 'Fehler'), data.success ? 'success' : 'error');
  if (tgTok && document.getElementById('cfgTgToken')) document.getElementById('cfgTgToken').value = '';
  if (mqttPw && document.getElementById('cfgMqttPass')) document.getElementById('cfgMqttPass').value = '';
}

async function sendTestNotification() {
  try {
    const res = await fetch('/api/notifications/test', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
  } catch (err) {
    showToast('Test-Fehler: ' + err, 'error');
  }
}

window.addEventListener('DOMContentLoaded', () => loadTunerAndNotifySettings());
