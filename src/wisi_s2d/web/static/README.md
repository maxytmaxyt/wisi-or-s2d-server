# src/wisi_s2d/web/static/ – Modulares Web-Frontend

Alle eigenen HTML-, CSS- und JS-Dateien sind in kleine, übersichtliche Module (`<= 120` Zeilen) aufgeteilt.

## Verzeichnisse & Dateien

| Pfad | Inhalt |
|---|---|
| [`pages/`](pages/) | Die 5 Unterseiten (`tv.html`, `epg.html`, `tuner.html`, `recordings.html`, `system.html`) |
| [`partials/`](partials/) | Gemeinsames Layout, Header, Navigation, TV-, Aufnahmen- & System-Teilansichten |
| [`css/`](css/) | 17 modulare Stylesheets nach UI-Bereich inkl. View-Transitions & Animationen (`motion.css`) |
| [`js/`](js/) | 32 modulare Client-Skripte nach Verantwortlichkeit inkl. Schnellsuche, Clipboard, Sicherheit & IPTV-Builder (`ui_ux.js`, `sys_security.js`, `sys_iptv.js`) |
| `mpegts.min.js` | Lazy-geladenes MSE-Wiedergabe-Bundle (Drittanbieter) |
