# WISI TV – Native iOS App (Direkt-Protokoll & Lokale Entschlüsselung)

Native iPhone-/iPad-App für den **WISI OR S2D** Receiver (iOS 16.0+), die **nicht** auf die Web-Oberfläche oder Server-HLS angewiesen ist, sondern **direkt das binäre WISI APIX-Protokoll spricht und den MPEG-TS-Stream lokal auf dem iPhone entschlüsselt**:

- **Direktes Binärprotokoll (`TCP :8802` / `UDP :8800`)**:
  - Verbindet sich direkt mit einem WISI OR S2D Dongle im WLAN **oder** transparent über den Raw-Proxy (`DongleProxyServer` auf dem Server).
  - Lädt Senderliste (`0xF6/0x20+21+22`), Hardware-Infos (`0xFA/0x00,0x07,0x08`), Signalwerte (`0xF6/0x02`), EPG + Sendungsdetails (`0xF6/0x30+31`, `0x35+36`) und schaltet direkt per `0xF6/0x03`.
- **Lokale AES-128-ECB Entschlüsselung (`CommonCrypto`)**:
  - Synchronisiert 188-Byte-TS-Pakete (`0x47`, `EXTRACSW`) und entschlüsselt geschützte Pakete in Echtzeit lokal auf dem iPhone/iPad (0 % Crypto-/Transcode-Last auf dem Server).
- **Lokale Wiedergabe (`MobileVLCKit` + Loopback `127.0.0.1`)**:
  - Spielt entschlüsselte Streams (H.264, MPEG-2, HEVC, MP2, AC3, AAC) inklusive Tonspur-Auswahl und wählbarem WLAN-Puffer (250 / 450 / 900 ms) nativ ab.
- **Lokale iPhone-Aufnahmen (`.ts`)**:
  - Speichert laufende Sendungen direkt lokal entschlüsselt auf dem iPhone inklusive Teilen/Export über das iOS Share-Sheet.
- **Optionaler Dell Server Companion (`HTTP :8888`)**:
  - Optional aktivierbar für geplante Server-Timer, Server-Aufnahmen, Wake-on-LAN und den optionalen HLS-Modus (AirPlay / PiP).

---

## Option A: Ohne Mac – `.ipa` via GitHub Actions & Windows aufs iPhone laden

Da Apple iOS-Apps nur auf macOS/Xcode kompilieren lässt, baut der Workflow [`.github/workflows/build-ios.yml`](../../.github/workflows/build-ios.yml) die fertige App automatisch in der Cloud (inklusive `MobileVLCKit`):

1. Öffne dein GitHub-Repository im Browser → Tab **Actions** → **Build iOS App (Unsigned IPA)**.
2. Den neuesten erfolgreichen Lauf öffnen (oder rechts auf **Run workflow** klicken) und das Artifact **`WisiTV-unsigned-ipa`** herunterladen + entpacken (`WisiTV-unsigned.ipa`).
3. Unter Windows mit deiner normalen (kostenlosen) Apple-ID aufs iPhone installieren:
   - **Sideloadly (Windows USB/WLAN):** iPhone anstecken, `WisiTV-unsigned.ipa` hineinziehen, Apple-ID eingeben, auf *Start* klicken.
   - **AltStore / SideStore:** `.ipa` aufs iPhone laden und in AltStore / SideStore über **Meine Apps → +** installieren (automatische 7-Tage-Aktualisierung ohne PC-Kabel bei SideStore).
4. Auf dem iPhone unter **Einstellungen → Allgemein → VPN & Geräteverwaltung** einmal dem eigenen Apple-ID-Zertifikat vertrauen.

---

## Option B: Mit eigenem Mac & Xcode

```bash
brew install xcodegen
cd ios/WisiTV
xcodegen generate
open WisiTV.xcodeproj
```

In Xcode unter *Signing & Capabilities* dein **Team** auswählen, iPhone per Kabel verbinden und **Run (⌘R)** drücken.
