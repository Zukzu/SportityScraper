# Changelog / Änderungen

## 0.1.2
- Licensed under GNU GPL version 3 only (GPL-3.0-only) / Veröffentlichung unter der GNU GPL Version 3.
- Repository-ready source layout; separate `config.example.toml` and ignored local config, secrets and database files.
- Deutsch/English documentation; installation, safe fast-forward update and non-destructive service removal scripts.
- User-service template preferring `/opt/SportityScraper`; optional mount check.
- No changes to the archive database schema or document archival behavior.
- Git-fähige Struktur, zweisprachige Dokumentation, Installations-/Update-/Deinstallationsskripte; Benutzerkonfiguration bleibt erhalten.

## 0.1.1
- Automatic event-year folders and optional per-channel year overrides.
- Stable document year across calendar years and explicit migration of old archive paths and SQLite index.
- 16 automated Python tests.
- Automatische Jahresordner und Migration; auf dem Ubuntu-Server mit zwei Dakar-Dokumenten erfolgreich getestet.

## 0.1.0
- First working public Sportity archiver: nested folders, original files, SQLite version tracking, SHA-256, periodic polling and optional MQTT/Telegram queues.
- Erste funktionierende Version, mit PDF-Downloads auf Ubuntu getestet.
