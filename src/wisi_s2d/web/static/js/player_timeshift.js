/**
 * player_timeshift.js – Timeshift-Steuerung (Seek, Pause, Live-Sprung, Sichern)
 */

function timeshiftSeek(secondsDelta) {
  const vid = document.getElementById('videoElement');
  if (!vid || vid.buffered.length === 0) return;
  const bufStart = vid.buffered.start(0);
  const bufEnd = vid.buffered.end(vid.buffered.length - 1);
  vid.currentTime = Math.min(bufEnd, Math.max(bufStart, vid.currentTime + secondsDelta));
  updateTimeshiftUI();
}

function timeshiftTogglePause() {
  const vid = document.getElementById('videoElement');
  if (!vid || !activeProgIdx) return;
  if (vid.paused) vid.play().catch(() => {});
  else vid.pause();
  updateTimeshiftUI();
}

function timeshiftJumpToLive() {
  const vid = document.getElementById('videoElement');
  if (!vid || vid.buffered.length === 0) return;
  const bufStart = vid.buffered.start(0);
  const liveEdge = vid.buffered.end(vid.buffered.length - 1);
  vid.currentTime = Math.max(bufStart, liveEdge - 0.5);
  if (vid.paused) vid.play().catch(() => {});
  updateTimeshiftUI();
  showToast('Zurück auf Live-Signal');
}

function onTimeshiftSliderChange(val) {
  const vid = document.getElementById('videoElement');
  if (!vid || vid.buffered.length === 0) return;
  const bufStart = vid.buffered.start(0);
  const duration = vid.buffered.end(vid.buffered.length - 1) - bufStart;
  if (duration <= 0) return;
  vid.currentTime = bufStart + (duration * (val / 100));
  updateTimeshiftUI();
}

function updateTimeshiftUI() {
  const vid = document.getElementById('videoElement');
  const badge = document.getElementById('timeshiftBadge');
  const slider = document.getElementById('timeshiftSlider');
  const delayText = document.getElementById('timeshiftDelayText');
  const btnPause = document.getElementById('btnTimeshiftPause');
  if (!vid || !badge) return;

  if (btnPause) btnPause.textContent = vid.paused ? 'Weiter' : 'Pause';

  if (activeProgIdx === 0) {
    badge.textContent = 'WIEDERGABE';
    badge.className = 'tag tv';
    if (delayText) delayText.textContent = 'Aufnahme';
    return;
  }

  if (!activeProgIdx || vid.buffered.length === 0) {
    badge.textContent = 'LIVE';
    badge.className = 'tag fta';
    if (delayText) delayText.textContent = activeProgIdx ? 'Live' : 'Bereit';
    if (slider) slider.value = 100;
    return;
  }

  const bufStart = vid.buffered.start(0);
  const bufEnd = vid.buffered.end(vid.buffered.length - 1);
  const cur = vid.currentTime;
  const delay = Math.max(0, bufEnd - cur);

  if (slider && !slider.matches(':active')) {
    const total = bufEnd - bufStart;
    if (total > 0) slider.value = Math.min(100, Math.max(0, Math.round(((cur - bufStart) / total) * 100)));
  }

  if (delay <= 3.0) {
    badge.textContent = 'LIVE';
    badge.className = 'tag fta';
    if (delayText) delayText.textContent = 'Live';
  } else {
    const m = String(Math.floor(delay / 60)).padStart(2, '0');
    const s = String(Math.floor(delay % 60)).padStart(2, '0');
    badge.textContent = `TIMESHIFT (-${m}:${s})`;
    badge.className = 'tag enc';
    if (delayText) delayText.textContent = `-${m}:${s} Min`;
  }
}

async function saveTimeshiftRecording() {
  showToast('Speichere Timeshift als Aufnahme…');
  try {
    const res = await fetch('/api/timeshift/save', { method: 'POST' });
    const data = await res.json();
    showToast(data.message, data.success ? 'success' : 'error');
  } catch (e) {
    showToast('Fehler beim Speichern: ' + e, 'error');
  }
}
