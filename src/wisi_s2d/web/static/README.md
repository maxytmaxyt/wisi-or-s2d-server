# src/wisi_s2d/web/static/ – Modulares Web-Frontend

Alle eigenen HTML-, CSS- und JS-Dateien sind in kleine Module (~<= 115 Zeilen) aufgeteilt.

## Verzeichnisse & Dateien

| Pfad | Inhalt |
|---|---|
| [`pages/`](pages/) | Die 5 Unterseiten (`tv.html`, `epg.html`, `tuner.html`, `recordings.html`, `system.html`) |
| [`partials/`](partials/) | Gemeinsames Layout, Header, Navigation & TV-Teilansichten |
| [`css/`](css/) | 14 modulare Stylesheets nach UI-Bereich |
| [`js/`](js/) | 18 modulare ES-Skripte nach Verantwortlichkeit |
| `mpegts.min.js` | Lazy-geladenes MSE-Wiedergabe-Bundle (Drittanbieter) |
