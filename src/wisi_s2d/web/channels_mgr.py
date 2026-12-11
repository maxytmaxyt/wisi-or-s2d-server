"""
channels_mgr.py – Senderlisten-, Favoriten- und EPG-Verwaltung für den WISI Dongle
==================================================================================
Lädt Kanallisten per TCP, verwaltet Favoriten (favorites.json), führt EPG-XML-Abfragen
durch (inkl. Live-Now/Next-Auswertung) und cacht die Ergebnisse in epg.json.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
import json
import logging
from pathlib import Path
import threading
import time
from typing import TYPE_CHECKING, Any

from ..cli import epg as epg_module
from ..core.channels import channels_to_services, fetch_bouquets, fetch_channel_list, set_channel_lcn
from ..core.models import FALLBACK_SERVICE, Channel, ServiceEntry
from .scheduler import RECORDINGS_DIR

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.ui.channels")

FAVORITES_FILE = RECORDINGS_DIR / "favorites.json"


def _parse_event_window(ev: dict[str, Any]) -> tuple[float, float] | None:
    """Berechnet (start_ts, end_ts) als lokale Unix-Timestamps für ein EPG-Event."""
    raw_date = str(ev.get("date", "")).strip()
    raw_time = str(ev.get("time", "")).strip()
    raw_dur = str(ev.get("duration", "")).strip()
    if not raw_date or ":" not in raw_time:
        return None
    norm_date = epg_module.normalize_epg_date(raw_date)
    dt_date = None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y"):
        try:
            dt_date = datetime.strptime(norm_date, fmt)
            break
        except ValueError:
            continue
    if dt_date is None:
        return None
    try:
        t_parts = raw_time.split(":")
        hh, mm = int(t_parts[0]), int(t_parts[1])
        start_dt = dt_date.replace(hour=hh, minute=mm, second=0, microsecond=0)
        start_ts = start_dt.timestamp()
    except (ValueError, IndexError):
        return None

    dur_sec = 3600
    if ":" in raw_dur:
        try:
            d_parts = raw_dur.split(":")
            dur_sec = max(60, (int(d_parts[0]) * 60 + int(d_parts[1])) * 60)
        except (ValueError, IndexError):
            pass
    return start_ts, start_ts + dur_sec


def prune_and_sort_events(
    events: list[dict[str, Any]],
    *,
    now: float | None = None,
    include_past: bool = False,
) -> list[dict[str, Any]]:
    """Sortiert EPG-Events chronologisch und entfernt längst beendete Sendungen."""
    now_ts = time.time() if now is None else float(now)
    cutoff = now_ts - 900.0
    parsed: list[tuple[float, int, dict[str, Any]]] = []
    fallback: list[dict[str, Any]] = []
    for ev in events:
        win = _parse_event_window(ev)
        if win is None:
            if include_past:
                fallback.append(ev)
            continue
        start_ts, end_ts = win
        if not include_past and end_ts <= cutoff:
            continue
        ev_id = 0
        try:
            ev_id = int(ev.get("event_id", 0) or 0)
        except (TypeError, ValueError):
            ev_id = 0
        parsed.append((start_ts, ev_id, ev))
    parsed.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in parsed] + fallback


class ChannelManager:
    """Verwaltet Kanäle, Dienste, Favoriten und EPG-Daten."""

    def __init__(self, manager: DongleManager) -> None:
        self.manager = manager
        self.channels: list[Channel] = []
        self.services: list[ServiceEntry] = []
        self.epg_data: dict[int, list[dict]] = {}
        self.bouquets: list[dict[str, object]] = []
        self.favorites: set[int] = set()
        self._epg_attempted: dict[int, float] = {}
        self._epg_desc_cache: dict[tuple[int, int], str] = {}
        self._epg_lock = threading.Lock()
        self._fav_lock = threading.Lock()
        self._crawler_stop = threading.Event()
        self._crawler_thread: threading.Thread | None = None
        self.on_epg_updated: Callable[[], Any] | None = None
        self._load_cached_epg()
        self._load_favorites()

    def _resolve_epg_path(self) -> Path:
        epg_file = Path("epg.json")
        if epg_file.is_file():
            return epg_file
        fallback_epg = Path(__file__).resolve().parents[3] / "epg.json"
        if fallback_epg.is_file():
            return fallback_epg
        return epg_file

    def _load_cached_epg(self) -> None:
        epg_file = self._resolve_epg_path()
        if not epg_file.is_file():
            return
        try:
            data = json.loads(epg_file.read_text(encoding="utf-8"))
            for ch in data.get("channels", []):
                sid = ch.get("service_id")
                events = ch.get("events", [])
                if sid is not None and events:
                    normalized_events = []
                    for ev in events:
                        ev_copy = dict(ev)
                        if ev_copy.get("tz") != "local":
                            ldate, ltime = epg_module.convert_utc_to_local_epg(
                                str(ev_copy.get("date", "")),
                                str(ev_copy.get("time", "")),
                            )
                            ev_copy["date"] = ldate
                            ev_copy["time"] = ltime
                            ev_copy["tz"] = "local"
                        elif "date" in ev_copy:
                            ev_copy["date"] = epg_module.normalize_epg_date(str(ev_copy["date"]))
                        normalized_events.append(ev_copy)
                    self.epg_data[sid] = normalized_events
            if not self.channels:
                cached_channels: list[Channel] = []
                for ch in data.get("channels", []):
                    cached_channels.append(Channel(
                        prog_idx=ch.get("prog_idx", 0),
                        service_id=ch.get("service_id", 0),
                        ts_id=1,
                        freq=11362,
                        pol="H",
                        sym=22000,
                        lcn=ch.get("pat_index", 0),
                        name=ch.get("name", "Unbekannt"),
                        fta=True,
                        ch_type="TV",
                    ))
                if cached_channels:
                    self.channels = cached_channels
                    self.services = channels_to_services(cached_channels)
        except Exception as e:
            log.debug("Konnte epg.json nicht laden: %s", e)

    def _load_favorites(self) -> None:
        if not FAVORITES_FILE.is_file():
            return
        try:
            data = json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                with self._fav_lock:
                    self.favorites = {int(x) for x in data}
        except Exception as e:
            log.debug("Konnte favorites.json nicht laden: %s", e)

    def _save_favorites_locked(self) -> None:
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            tmp = FAVORITES_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(self.favorites)) + "\n", encoding="utf-8")
            tmp.replace(FAVORITES_FILE)
        except OSError as e:
            log.warning("Konnte Favoriten nicht speichern: %s", e)

    def toggle_favorite(self, prog_idx: int) -> bool:
        with self._fav_lock:
            if prog_idx in self.favorites:
                self.favorites.remove(prog_idx)
                is_fav = False
            else:
                self.favorites.add(prog_idx)
                is_fav = True
            self._save_favorites_locked()
            return is_fav

    def is_favorite(self, prog_idx: int) -> bool:
        with self._fav_lock:
            return prog_idx in self.favorites

    def list_favorites(self) -> list[int]:
        with self._fav_lock:
            return sorted(self.favorites)

    def _save_epg_locked(self) -> None:
        if not self.services:
            return
        try:
            epg_file = self._resolve_epg_path()
            payload = {
                "device_ip": self.manager.ip,
                "service_count": len(self.services),
                "services_with_epg": len(self.epg_data),
                "channels": [
                    {
                        "pat_index": svc.pat_index,
                        "service_id": svc.service_id,
                        "prog_idx": svc.prog_idx,
                        "name": svc.name,
                        "events": self.epg_data.get(svc.service_id, []),
                    }
                    for svc in self.services
                ],
            }
            tmp = epg_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(epg_file)
        except Exception as e:
            log.debug("EPG-Speichern fehlgeschlagen: %s", e)

    def get_current_and_next_epg(
        self, service_id: int, now: float | None = None
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, int, int]:
        """Liefert (current_event, next_event, progress_pct, remaining_min) für die aktuelle Uhrzeit."""
        events = self.epg_data.get(service_id, [])
        if not events:
            return None, None, 0, 0
        now_ts = time.time() if now is None else now
        timed: list[tuple[float, float, dict[str, Any]]] = []
        for ev in events:
            win = _parse_event_window(ev)
            if win is not None:
                timed.append((win[0], win[1], ev))

        if not timed:
            return None, None, 0, 0

        timed.sort(key=lambda item: item[0])
        cur_ev: dict[str, Any] | None = None
        next_ev: dict[str, Any] | None = None
        progress_pct = 0
        remaining_min = 0

        for start_ts, end_ts, ev in timed:
            if start_ts <= now_ts < end_ts:
                cur_ev = ev
                span = max(1.0, end_ts - start_ts)
                progress_pct = min(100, max(0, round(((now_ts - start_ts) / span) * 100)))
                remaining_min = max(1, round((end_ts - now_ts) / 60))
            elif start_ts >= now_ts and next_ev is None:
                if cur_ev is None or ev is not cur_ev:
                    next_ev = ev
                    if cur_ev is not None:
                        break

        return cur_ev, next_ev, progress_pct, remaining_min

    def refresh_channels(self) -> list[Channel]:
        if not self.manager.tcp_sock:
            if not self.services:
                self.services = [FALLBACK_SERVICE]
            return self.channels

        try:
            with self.manager.lock:
                channels = fetch_channel_list(self.manager.tcp_sock, self.manager.lock)
            if channels:
                self.channels = channels
                self.services = channels_to_services(channels)
                self.manager.engine.codec_cache.clear()
                log.info("%d Kanäle geladen", len(channels))
        except Exception as e:
            log.warning("Fehler beim Laden der Kanalliste: %s", e)
        return self.channels

    def get_clean_epg_events(
        self,
        *,
        now: float | None = None,
        include_past: bool = False,
    ) -> dict[int, list[dict[str, Any]]]:
        """Liefert chronologisch sortierte EPG-Events ohne abgelaufene Altlasten."""
        now_ts = time.time() if now is None else float(now)
        with self._epg_lock:
            snapshot = list(self.epg_data.items())
        cleaned: dict[int, list[dict[str, Any]]] = {}
        for sid, evs in snapshot:
            filtered = prune_and_sort_events(evs, now=now_ts, include_past=include_past)
            if filtered:
                cleaned[sid] = filtered
        return cleaned

    def _prioritized_services(self) -> list[ServiceEntry]:
        """Sortiert Dienste nach Relevanz: Favoriten -> TV -> Radio."""
        with self._fav_lock:
            favs = set(self.favorites)
        return sorted(
            self.services,
            key=lambda s: (0 if s.prog_idx in favs else 1, 1 if s.is_radio else 0, s.pat_index),
        )

    def _same_transponder_services(self, svc: ServiceEntry, limit: int = 24) -> list[ServiceEntry]:
        """Findet weitere TV-Dienste auf demselben Satelliten-Transponder."""
        ch_by_prog = {c.prog_idx: c for c in self.channels}
        cur_ch = ch_by_prog.get(svc.prog_idx)
        if cur_ch is None or cur_ch.freq <= 0:
            return []
        tp_key = (cur_ch.freq, cur_ch.pol, cur_ch.sym)
        svc_by_prog = {s.prog_idx: s for s in self.services}
        siblings: list[ServiceEntry] = []
        for c in self.channels:
            if c.prog_idx == svc.prog_idx or c.is_radio:
                continue
            if (c.freq, c.pol, c.sym) == tp_key:
                sib = svc_by_prog.get(c.prog_idx)
                if sib is not None and sib.service_id > 0:
                    siblings.append(sib)
                    if len(siblings) >= limit:
                        break
        return siblings

    def refresh_epg(
        self,
        limit: int | None = None,
        *,
        prog_idxs: list[int] | None = None,
        query: str | None = None,
    ) -> dict[int, list[dict]]:
        if not self.manager.tcp_sock or not self.services:
            return self.epg_data

        prioritized = self._prioritized_services()
        if prog_idxs:
            wanted = set(prog_idxs)
            target_services = [s for s in prioritized if s.prog_idx in wanted]
        elif query:
            q_low = query.strip().lower()
            target_services = [s for s in prioritized if q_low in s.name.lower()]
        else:
            target_services = prioritized
        if limit is not None and limit > 0:
            target_services = target_services[:limit]
        if not target_services:
            return self.epg_data

        stop_evt = threading.Event()
        try:
            epg_results = epg_module.enrich_with_epg(
                self.manager.tcp_sock, self.manager.lock, target_services, stop_evt
            )
            now_wall = time.time()
            with self._epg_lock:
                for sid, evs in epg_results.items():
                    sorted_evs = prune_and_sort_events(evs, now=now_wall, include_past=True)
                    self.epg_data[sid] = sorted_evs
                    self._epg_attempted[sid] = time.monotonic()
                self._save_epg_locked()
            if epg_results and self.on_epg_updated is not None:
                try:
                    self.on_epg_updated()
                except Exception as exc:
                    log.debug("Auto-Timer EPG-Callback Fehler: %s", exc)
        except Exception as e:
            log.warning("EPG-Aktualisierung fehlgeschlagen: %s", e)
        return self.epg_data

    def get_event_description(self, prog_idx: int, event_id: int = 0) -> str:
        """Lädt und cacht die EPG-Langbeschreibung (0xF6/0x35 + 0x36) für ein Event."""
        key = (prog_idx, event_id)
        with self._epg_lock:
            cached = self._epg_desc_cache.get(key)
        if cached:
            return cached
        sock = self.manager.tcp_sock
        if not sock:
            return ""
        try:
            desc = epg_module.fetch_event_description(sock, self.manager.lock, prog_idx, event_id)
            if desc:
                with self._epg_lock:
                    self._epg_desc_cache[key] = desc
            return desc
        except Exception as exc:
            log.debug("EPG-Detailabruf fehlgeschlagen (%s/%s): %s", prog_idx, event_id, exc)
            return ""

    def refresh_bouquets(self) -> list[dict[str, object]]:
        """Lädt Bouquet-/Favoritengruppen vom Dongle (0xF6/0x22+0x23)."""
        sock = self.manager.tcp_sock
        if not sock:
            return self.bouquets
        try:
            items = fetch_bouquets(sock, self.manager.lock)
            if items:
                self.bouquets = items
        except Exception as exc:
            log.debug("Bouquet-Abruf fehlgeschlagen: %s", exc)
        return self.bouquets

    def set_lcn(self, prog_idx: int, lcn_num: int) -> tuple[bool, str]:
        """Aktualisiert die LCN-Nummer eines Senders auf dem Dongle (0xF6/0x37)."""
        sock = self.manager.tcp_sock
        if not sock:
            return False, "Nicht mit dem Dongle verbunden"
        try:
            ok = set_channel_lcn(sock, self.manager.lock, prog_idx, lcn_num)
            if ok:
                for ch in self.channels:
                    if ch.prog_idx == prog_idx:
                        ch.lcn = lcn_num
                return True, f"LCN für Kanal {prog_idx} auf {lcn_num} gesetzt"
            return False, "Dongle hat LCN-Änderung abgelehnt"
        except Exception as exc:
            return False, f"Fehler beim Setzen der LCN: {exc}"

    def _is_idle_for_epg_crawl(self) -> bool:
        if not self.manager.tcp_sock or not self.services or not self.manager.signal_locked:
            return False
        if self.manager.recording_active or self.manager.scanner.scan_in_progress:
            return False
        if self.manager.engine.active_service is not None:
            return False
        if self.manager.get_dongle_proxy_status().get("streaming"):
            return False
        is_satip = getattr(self.manager, "is_satip_streaming", None)
        if callable(is_satip) and is_satip():
            return False
        return True

    def _has_fresh_events_locked(self, service_id: int, now_wall: float) -> bool:
        for ev in self.epg_data.get(service_id, []):
            win = _parse_event_window(ev)
            if win is not None and win[1] > now_wall:
                return True
        return False

    def crawl_next_idle_epg(self) -> bool:
        """Lädt genau einen unvollständigen/veralteten Sender im Idle-Betrieb nach."""
        if not self._is_idle_for_epg_crawl():
            return False
        now = time.monotonic()
        now_wall = time.time()
        target: ServiceEntry | None = None
        ordered = self._prioritized_services()
        with self._epg_lock:
            for svc in ordered:
                if svc.service_id <= 0:
                    continue
                last_try = self._epg_attempted.get(svc.service_id, 0.0)
                has_fresh = self._has_fresh_events_locked(svc.service_id, now_wall)
                if not has_fresh and (last_try == 0.0 or (now - last_try) >= 900.0):
                    target = svc
                    self._epg_attempted[svc.service_id] = now
                    break
                if has_fresh and (now - last_try) >= 7200.0:
                    target = svc
                    self._epg_attempted[svc.service_id] = now
                    break
        if target is None:
            return False
        sock = self.manager.tcp_sock
        if not sock:
            return False
        try:
            events = epg_module._fetch_epg_for_service(sock, self.manager.lock, target)
            if events:
                sorted_evs = prune_and_sort_events(events, now=now_wall, include_past=True)
                with self._epg_lock:
                    self.epg_data[target.service_id] = sorted_evs
                    self._save_epg_locked()
                if self.on_epg_updated is not None:
                    self.on_epg_updated()
                log.debug("Idle-EPG aktualisiert: %s (%d Events)", target.name, len(sorted_evs))
                return True
        except Exception as exc:
            log.debug("Idle-EPG-Crawler Fehler (%s): %s", target.name, exc)
        return False

    def start_idle_epg_crawler(self, interval_sec: float = 3.0) -> None:
        if self._crawler_thread and self._crawler_thread.is_alive():
            return
        self._crawler_stop.clear()

        def _loop() -> None:
            while not self._crawler_stop.wait(interval_sec):
                self.crawl_next_idle_epg()

        self._crawler_thread = threading.Thread(target=_loop, name="wisi-idle-epg", daemon=True)
        self._crawler_thread.start()

    def stop_idle_epg_crawler(self) -> None:
        self._crawler_stop.set()
        if self._crawler_thread and threading.current_thread() is not self._crawler_thread:
            self._crawler_thread.join(timeout=1.5)
            self._crawler_thread = None

    def ensure_epg_for_service_async(self, svc: ServiceEntry) -> None:
        """Lädt EPG für den laufenden Sender + Transponder-Nachbarn im Hintergrund nach."""
        if not self.manager.tcp_sock or svc.service_id <= 0:
            return
        cur, nxt, _, _ = self.get_current_and_next_epg(svc.service_id)
        now = time.monotonic()
        with self._epg_lock:
            last_try = self._epg_attempted.get(svc.service_id, 0.0)
            is_stale = last_try == 0.0 or (now - last_try) >= 900.0
            if cur is not None and nxt is not None and not is_stale:
                return
            if last_try > 0.0 and (now - last_try) < 120.0:
                return
            self._epg_attempted[svc.service_id] = now

        def _fetch_one() -> None:
            # Warten, bis der Dongle die EIT-Tabelle des Transponders empfangen hat
            time.sleep(2.2)
            sock = self.manager.tcp_sock
            if not sock:
                return
            try:
                events = epg_module._fetch_epg_for_service(sock, self.manager.lock, svc)
                if not events:
                    time.sleep(2.0)
                    sock = self.manager.tcp_sock
                    if not sock:
                        return
                    events = epg_module._fetch_epg_for_service(sock, self.manager.lock, svc)
                now_wall = time.time()
                updated = False
                if events:
                    sorted_evs = prune_and_sort_events(events, now=now_wall, include_past=True)
                    with self._epg_lock:
                        self.epg_data[svc.service_id] = sorted_evs
                    updated = True
                    log.debug("Auto-EPG für %s (%d Events) geladen", svc.name, len(sorted_evs))

                for sib in self._same_transponder_services(svc, limit=24):
                    if not self.manager.tcp_sock:
                        break
                    with self._epg_lock:
                        sib_fresh = self._has_fresh_events_locked(sib.service_id, now_wall)
                    if sib_fresh:
                        continue
                    sib_evs = epg_module._fetch_epg_for_service(sock, self.manager.lock, sib)
                    if sib_evs:
                        sorted_sib = prune_and_sort_events(sib_evs, now=now_wall, include_past=True)
                        with self._epg_lock:
                            self.epg_data[sib.service_id] = sorted_sib
                            self._epg_attempted[sib.service_id] = time.monotonic()
                        updated = True

                if updated:
                    with self._epg_lock:
                        self._save_epg_locked()
            except Exception as exc:
                log.debug("Auto-EPG für %s fehlgeschlagen: %s", svc.name, exc)

        threading.Thread(target=_fetch_one, daemon=True).start()
