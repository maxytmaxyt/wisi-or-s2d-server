"""
auto_timers.py – Keyword-/Serien-Auto-Timer über EPG-Suche
==========================================================
Sucht automatisch nach Sendungen anhand von Schlüsselwörtern oder regulären
Ausdrücken im gecachten EPG und programmiert konfliktfreie Aufnahme-Timer.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
from pathlib import Path
import re
import threading
import time
from typing import TYPE_CHECKING, Any
import uuid

from .channels_mgr import _parse_event_window
from .scheduler import RECORDINGS_DIR

if TYPE_CHECKING:
    from .streamer import DongleManager

log = logging.getLogger("wisi.auto_timers")

AUTO_TIMERS_FILE = RECORDINGS_DIR / "auto_timers.json"


@dataclass
class AutoTimerRule:
    """Eine Suchregel für automatische EPG-Serien-/Stichwort-Aufnahmen."""

    id: str
    query: str
    prog_idx: int | None = None
    use_regex: bool = False
    pad_before_min: int = 3
    pad_after_min: int = 5
    enabled: bool = True

    def matches(self, title: str) -> bool:
        if not self.enabled or not self.query.strip():
            return False
        if self.use_regex:
            try:
                return re.search(self.query, title, re.IGNORECASE) is not None
            except re.error:
                return False
        return self.query.strip().lower() in title.lower()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AutoTimerManager:
    """Verwaltet Auto-Timer-Regeln (auto_timers.json) und gleicht sie mit EPG ab."""

    def __init__(self, manager: DongleManager, rules_file: Path | None = None) -> None:
        self.manager = manager
        self.rules_file = rules_file or AUTO_TIMERS_FILE
        self._lock = threading.Lock()
        self.rules: list[AutoTimerRule] = []
        self.load()

    def load(self) -> None:
        if not self.rules_file.is_file():
            return
        try:
            raw = json.loads(self.rules_file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                with self._lock:
                    self.rules = [
                        AutoTimerRule(
                            id=str(item["id"]),
                            query=str(item["query"]),
                            prog_idx=int(item["prog_idx"]) if item.get("prog_idx") is not None else None,
                            use_regex=bool(item.get("use_regex", False)),
                            pad_before_min=max(0, int(item.get("pad_before_min", 3))),
                            pad_after_min=max(0, int(item.get("pad_after_min", 5))),
                            enabled=bool(item.get("enabled", True)),
                        )
                        for item in raw
                        if item.get("query")
                    ]
        except Exception as exc:
            log.warning("Konnte auto_timers.json nicht laden: %s", exc)

    def save(self) -> None:
        self.rules_file.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            data = [r.to_dict() for r in self.rules]
        tmp = self.rules_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.rules_file)

    def list_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            return [r.to_dict() for r in self.rules]

    def add_rule(
        self,
        query: str,
        prog_idx: int | None = None,
        use_regex: bool = False,
        pad_before_min: int = 3,
        pad_after_min: int = 5,
    ) -> tuple[bool, str, AutoTimerRule | None]:
        clean = query.strip()
        if not clean:
            return False, "Suchbegriff darf nicht leer sein", None
        if use_regex:
            try:
                re.compile(clean)
            except re.error as exc:
                return False, f"Ungültiger Regex: {exc}", None
        rule = AutoTimerRule(
            id=str(uuid.uuid4())[:8],
            query=clean,
            prog_idx=prog_idx,
            use_regex=use_regex,
            pad_before_min=max(0, min(60, pad_before_min)),
            pad_after_min=max(0, min(60, pad_after_min)),
            enabled=True,
        )
        with self._lock:
            self.rules.append(rule)
        self.save()
        return True, f"Auto-Timer Regel '{clean}' angelegt", rule

    def delete_rule(self, rule_id: str) -> tuple[bool, str]:
        with self._lock:
            for idx, r in enumerate(self.rules):
                if r.id == rule_id:
                    self.rules.pop(idx)
                    break
            else:
                return False, "Auto-Timer Regel nicht gefunden"
        self.save()
        return True, "Auto-Timer Regel gelöscht"

    def scan_epg_and_schedule(self, now: float | None = None) -> list[dict[str, Any]]:
        """Prüft gecachte EPG-Events gegen alle Regeln und plant neue Timer."""
        with self._lock:
            rules = [r for r in self.rules if r.enabled]
        if not rules:
            return []

        now_ts = time.time() if now is None else now
        svc_by_sid = {s.service_id: s for s in self.manager.services}
        existing_timers = self.manager.scheduler.timers
        created: list[dict[str, Any]] = []

        for sid, events in list(self.manager.epg_data.items()):
            svc = svc_by_sid.get(sid)
            if svc is None:
                continue
            for ev in events:
                title = str(ev.get("title", "")).strip()
                if not title:
                    continue
                win = _parse_event_window(ev)
                if win is None or win[1] <= now_ts:
                    continue
                for rule in rules:
                    if rule.prog_idx is not None and rule.prog_idx != svc.prog_idx:
                        continue
                    if not rule.matches(title):
                        continue
                    start_t = max(now_ts, win[0] - rule.pad_before_min * 60)
                    end_t = win[1] + rule.pad_after_min * 60
                    dur_min = max(1, round((end_t - start_t) / 60))

                    already = any(
                        t.prog_idx == svc.prog_idx
                        and t.title == title
                        and abs(t.start_time - start_t) <= max(180, rule.pad_before_min * 60 + 60)
                        for t in existing_timers
                    )
                    if already:
                        continue
                    ok, _, entry = self.manager.add_timer(
                        prog_idx=svc.prog_idx,
                        title=title,
                        start_time=start_t,
                        duration_minutes=dur_min,
                    )
                    if ok and entry is not None:
                        created.append(entry.to_dict())
                        break
        return created
