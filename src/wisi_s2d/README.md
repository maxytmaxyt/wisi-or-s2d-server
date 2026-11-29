# src/wisi_s2d/ – Hauptpaket

Installierbares Python-Paket für den WISI OR S2D DVB-S2-Dongle (`pyproject.toml`).

## Sub-Pakete

- [`protocol/`](protocol/) – USBC-Command-Block-Wrapper, TCP-Port-8802-Client & Keep-Alive
- [`core/`](core/) – Kanallisten, Tuner/Scan, UDP-MPEG-TS-Empfang, AES-128-ECB-Entschlüsselung, PMT-Probe & SAC
- [`cli/`](cli/) – Kommandozeilen-Einstiegspunkte (`wisi`, `wisi-ui`)
- [`web/`](web/) – Web-Dashboard, REST-API, FFmpeg/VA-API-Transcoder & Virtueller Dongle-Proxy
- [`tools/`](tools/) – Interaktives Terminalmenü & PCAP-Analyse
