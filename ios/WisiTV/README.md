# WISI TV – Native iOS App (SwiftUI)

Native iPhone-/iPad-App für den **WISI OR S2D** Server (iOS 16.0+), inklusive:

- **Live-TV-Player** (`AVPlayerViewController`) mit **Bild-in-Bild (PiP)**, **AirPlay** (`AVRoutePickerView`), Hintergrund-Audio & Sperrbildschirm-/Control-Center-Steuerung (inkl. Zapping über Kopfhörer/Sperrbildschirm)
- **HLS TS & fMP4 (HEVC)** + **Tonspur-Auswahl**
- **Senderliste** mit Suche, Filtern (*Alle / Favoriten / TV / Radio / Frei*), Favoriten-Stern & Live-EPG-Fortschritt
- **EPG-Programmguide** mit Detailansicht & 1-Klick-Timer-Programmierung (inkl. Ausweichvorschlägen bei Tuner-Konflikt)
- **Aufnahmen & Timer** (Wiedergabe direkt im nativen Player, Thumbnails, tägliche/wöchentliche Timer)
- **Server-Erkennung** (Bonjour `_http._tcp` + LAN-Probe), optionaler Passwort-Login, Dongle-Verbindungsstatus, **Energie sparen** und **Wake-on-LAN** (Unicast-MagicPacket direkt vom iPhone zum Wyse-Server)

---

## Option A: Ohne Mac – `.ipa` via GitHub Actions & Windows aufs iPhone laden

Da Apple iOS-Apps nur auf macOS/Xcode kompilieren lässt, baut der Workflow [`.github/workflows/build-ios.yml`](../../.github/workflows/build-ios.yml) die fertige App automatisch in der Cloud:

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
