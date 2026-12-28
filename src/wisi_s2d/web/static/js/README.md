# src/wisi_s2d/web/static/js/ – Modulare Client-Skripte

Aufgeteilt in gemeinsame Basismodule und seitenbezogene Skripte (`<= 120` Zeilen):

- **Basis (alle Seiten):** `core.js`, `ui_ux.js`, `nav_fast.js`, `connection.js`, `status_panels.js`, `status_poll.js`, `pwa_install.js`
- **Live TV (`/`):** `player_helpers.js`, `player_core.js`, `player_actions.js`, `player_handover.js`, `player_record.js`, `player_timeshift.js`, `player_events.js`, `channels_render.js`, `channels_list.js`
- **EPG (`/epg`):** `epg.js`, `epg_timeline.js`, `epg_schedule.js`, `epg_detail.js`
- **Tuner (`/tuner`):** `tuner.js`
- **Aufnahmen (`/recordings`):** `recordings.js`, `recordings_media.js`, `rec_storage.js`, `rec_usb.js`, `timers.js`, `auto_timers.js`
- **System (`/system`):** `system.js`, `system_admin.js`, `sys_security.js`, `sys_iptv.js`, `sys_priority.js`, `sys_power.js`, `sys_zip_upload.js`
