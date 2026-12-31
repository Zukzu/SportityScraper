# SportityScraper 0.1.2 – Deutsche Dokumentation

[English documentation](README.md) | [Änderungsverlauf / Changelog](CHANGELOG.md)

Ein kleines, lesendes Langzeitarchiv für öffentlich erreichbare Sportity-Webkanäle. Es fragt Kanäle regelmäßig ab, speichert Originaldokumente in ihrer Ordnerhierarchie, erhält Dateiversionen und kann bei neuen Dateien Benachrichtigungen verschicken. Es ist kein nachgebauter Android-Client und öffnet keine privaten Kanäle.

## Voraussetzungen

- Linux mit Python ab 3.11 (Ubuntu 24.04 mit Version 0.1.1 erfolgreich getestet).
- systemd-Benutzerdienste für den optionalen Dauerbetrieb.
- Git für Updates aus einem Repository. Ein GitHub-Konto ist für lokales Git nicht erforderlich.
- Optional: `python3-paho-mqtt` für MQTT. Der Dokumentabruf benötigt keine zusätzlichen Python-Pakete.
- Schreibrechte auf das Archiv für den normalen Benutzer. Den Scraper nicht als Root ausführen.

## Schnellstart

Ein Release-ZIP entpacken oder ein Repository klonen, auf das du Zugriff hast. Empfohlener Installationspfad: `/opt/SportityScraper`, im Eigentum des ausführenden Benutzers. Bei einer Neuinstallation einmalig das Verzeichnis anlegen, danach ohne sudo arbeiten:

```bash
sudo install -d -m 750 -o "$(id -un)" -g "$(id -gn)" /opt/SportityScraper
```

Den Inhalt des Release-Ordners `SportityScraper/` dorthin kopieren (oder das Repository in das leere Verzeichnis klonen). Anschließend:

```bash
cd /opt/SportityScraper
cp -n config.example.toml config.toml
chmod 600 config.toml
nano config.toml
python3 sportityscraper.py --dry-run
python3 sportityscraper.py --once
python3 sportityscraper.py --status
```

Die Beispielkonfiguration enthält die öffentlichen Testkanäle DK27FIA (Dakar) und DRIVRK (Rollkunstlauf). Die gewünschten Kanalcodes eintragen. Das Archivverzeichnis darf ein absoluter Pfad sein, z. B. `/srv/storage/SportityArchiv`. Der ausführende Benutzer benötigt Schreibrechte. Bei einem separaten Datenträger sicherstellen, dass dieser eingebunden ist, bevor das Archiv erstellt oder verschoben wird.

### Kommandozeilenoptionen

| Option | Funktion |
|---|---|
| `--dry-run` | Kanäle abfragen; voraussichtliche Pfade anzeigen, ohne Archiv oder Dokumente zu schreiben |
| `--once` | Ein Durchlauf mit Archivierung, danach beenden |
| Ohne Option | Dauerbetrieb bis Strg+C oder SIGTERM |
| `--status` | Archivstatistik |
| `--migrate-years` | Altes flaches Archiv ausdrücklich einmalig in Jahresordner verschieben |
| `--config PFAD` | Alternative Konfigurationsdatei laden |
| `--version` | Versionsnummer |

Nicht zwei Archivierungsprozesse für dasselbe Verzeichnis gleichzeitig starten. Eine Dateisperre schützt den Index vor konkurrierenden Schreibern. `--status` und `--dry-run` sind auch während des Dienstbetriebs möglich.

## Konfiguration

`config.example.toml` nach `config.toml` kopieren. Die persönliche Konfiguration darf nicht in Git gelangen. Die vollständige Beispieldatei enthält die Einstellungen für Benachrichtigungen.

```toml
channels = ["DK27FIA", "DRIVRK"]
archive_dir = "archive"
year_folders = true
archive_years = { DK27FIA = 2027 }
poll_seconds = 60
recheck_seconds = 900
timeout_seconds = 45
max_file_mb = 200
```

| Einstellung | Bedeutung |
|---|---|
| `channels` | Öffentliche Kanalcodes, Groß-/Kleinschreibung beachten |
| `archive_dir` | Absoluter oder relativ zur Konfiguration aufgelöster Archivpfad |
| `year_folders` | Automatische Jahresordner für neue Einträge |
| `archive_years` | Feste Zuordnung einzelner Kanalcodes zu Veranstaltungsjahren |
| `poll_seconds` | Intervall zwischen Listenabfragen (mindestens 30 Sekunden) |
| `recheck_seconds` | Bekannte unveränderte Datei-URLs erneut prüfen (mindestens Pollingintervall) |
| `timeout_seconds` | Netzwerk-Timeout (mindestens 5 Sekunden) |
| `max_file_mb` | Maximale Downloadgröße (1–2048 MiB) |

Neue Links und geänderte sichtbare Metadaten lösen sofort einen Abruf aus. Bekannte unveränderte URLs werden bis zur erneuten Prüfung übersprungen; ETag/Last-Modified werden verwendet, sofern der Server sie liefert. Bei Fehlern steigt das Pollingintervall vorübergehend. Wird eine Datei unter derselben URL zwischen zwei Prüfungen ersetzt und gleich wieder gelöscht, kann eine Version verpasst werden.

## Archivstruktur und Datenintegrität

```text
/srv/storage/SportityArchiv/
├── 2027/
│   ├── DK27FIA/
│   │   └── DK27 FIA - OFFICIAL BOARD/
│   │       └── 1. Supplementary Regulations & Bulletins/
│   │           └── DAKAR_2027_FIA_Supplementary_Regulations.pdf
│   └── DRIVRK/
│       └── DRIV Rollkunstlauf/
│           └── ...
└── .sportityscraper/
    ├── state.sqlite3
    └── run.lock
```

Reihenfolge der Jahreszuordnung für neue Einträge:

1. Feste Kanalzuordnung aus `archive_years`.
2. Eindeutige vierstellige Jahreszahl im Eventtitel, sonst in der nächsten eindeutig datierten Kategorie.
3. Veröffentlichungsjahr.
4. Aktuelles Kalenderjahr des Servers.

Dakar 2027 wird also auch bei Veröffentlichung im Dezember 2026 unter 2027 archiviert. Für den laufenden Kanal DRIVRK keine feste Jahreszahl setzen, sofern nicht benötigt. Zweistellige Kanalabkürzungen werden nicht erraten; die Metadatenerkennung ist keine Garantie für das tatsächliche Veranstaltungsjahr. Bereits zugeordnete Dokumente und spätere Dateiversionen behalten ihr Jahr. `year_folders = false` deaktiviert Jahresordner für neue Einträge, bereits gespeicherte Dateien behalten ihren Pfad. Leere Kanäle erzeugen keine leeren Ordner.

Originalbytes bleiben unverändert. Erkannte UUID-Präfixe werden aus Dateinamen entfernt; Pfade und Dateinamen werden sicher aufbereitet. PDF-Signatur und verfügbare HTTP-Dateilänge werden geprüft. Gleiche Bytes mit gleichem Dateinamen und gleicher Kategorie werden wiederverwendet; abweichende Inhalte erhalten Suffixe wie `_v002`. Unvollständige Dateien werden nicht veröffentlicht. SQLite verwaltet Quelle, Publikations-/Archivzeit, SHA-256, Dateiversionen, Größe und Pfad. Externe Links werden als `.url` abgelegt, ohne die fremde Webseite abzurufen; unterstützte explizite Textnachrichten als `.txt`. Die echte Sportity-Darstellung von reinen Textnachrichten ist noch nicht bestätigt.

Dokumente werden nicht gelöscht, wenn sie bei Sportity verschwinden. Regelmäßig das gesamte Archiv einschließlich des versteckten Indexordners sichern. Für eine konsistente Kopie den Dienst vorher stoppen bzw. SQLite-konsistent sichern. Personenbezogene Wettkampfdaten nicht ungeprüft öffentlich weitergeben.

### Migration von Version 0.1.0

Dienst beenden und gesamtes Archiv sichern. In der bisherigen Konfiguration `year_folders = true` und erforderliche feste Kanalzuordnungen einstellen. Dann:

```bash
python3 sportityscraper.py --migrate-years
python3 sportityscraper.py --status
python3 sportityscraper.py --once
```

Die Migration prüft SHA-256, erstellt die Zieldateien zunächst als Hardlinks ohne Überschreiben, aktualisiert den SQLite-Index sowie offene Benachrichtigungen und entfernt danach die alten Links. Keine erneuten Downloads und keine neuen Benachrichtigungen. Nicht indexierte Dateien bleiben unverändert. Bei Abbruch nach dem Datenbank-Commit können alte zusätzliche Links übrig bleiben; im Fehlerfall zuerst das Log prüfen. Der normale Archivbetrieb verweigert bei aktiver Jahresstruktur ein noch nicht migriertes flaches Archiv. Die Migration wurde auf Ubuntu erfolgreich mit zwei Dakar-Dokumenten getestet.

## Automatischer Dauerbetrieb mit systemd

Die Release-Skripte sind ausführbar. Falls das ZIP-Programm die Dateirechte nicht übernommen hat: `chmod +x install.sh update.sh uninstall.sh`. Als normaler Benutzer ausführen.

Zuerst `config.toml` prüfen, einmal manuell testen und sicherstellen, dass die Archivplatte eingebunden ist. Für das Beispiel `/srv/storage`:

```bash
mountpoint /srv/storage
./install.sh --mount-point /srv/storage --start
sudo loginctl enable-linger "$(id -un)"
systemctl --user status sportityscraper.service --no-pager
journalctl --user -u sportityscraper -f
```

Den **tatsächlichen Einhängepunkt** angeben, nicht das Unterverzeichnis des Archivs. Falls kein separates Laufwerk genutzt wird, die Mount-Option weglassen oder ausdrücklich `--no-mount-check` verwenden. Der systemd-Benutzerdienst setzt `UMask=0077`, startet bei einem Programmfehler nach 30 Sekunden erneut und verweigert den Start, wenn der gewählte Einhängepunkt fehlt. Die Prüfung erfolgt beim Start, nicht laufend. Linger ermöglicht den Start beim Booten ohne Anmeldung. Das Installationsskript führt selbst kein sudo aus. Wenn eine neue Konfiguration erzeugt wurde, wird der Dienst erst nach ihrer Prüfung ausdrücklich gestartet.

`install.sh` überschreibt keine bestehende Konfiguration. Eine abweichende installierte Dienstdatei muss mit `--replace-service` ausdrücklich zum Ersetzen freigegeben werden; die vorhandene Datei wird gesichert. Bei einer bereits installierten Startprüfung die Mount-Option erneut ausdrücklich angeben, damit diese nicht versehentlich verloren geht. Einen schon laufenden Dienst nach Änderung der Unit neu starten.

| Aufgabe | Befehl |
|---|---|
| Starten | `systemctl --user start sportityscraper` |
| Stoppen | `systemctl --user stop sportityscraper` |
| Nach Konfigurationsänderung neu starten | `systemctl --user restart sportityscraper` |
| Letzte Logeinträge | `journalctl --user -u sportityscraper -n 100 --no-pager` |
| Benutzerdienst deinstallieren | `./uninstall.sh` |

Das Deinstallationsskript stoppt, deaktiviert und entfernt nur den Benutzerdienst dieses Programmverzeichnisses. Programm, Konfiguration, Zugangsdaten, Archiv und Linger-Einstellung bleiben erhalten. Andere Benutzerdienste könnten Linger weiterhin benötigen.

## Git-Repository und Updates

In Git gehören nur Quelltext, Beispielkonfiguration, Dokumentation, Skripte und Tests. `config.toml`, `secrets.env`, `.env`, das Standardarchiv und Datenbankdateien werden ignoriert. Individuelle Archivverzeichnisse außerhalb des Git-Verzeichnisses ablegen; vor dem Commit `git status` prüfen und keine Zugangsdaten oder privaten Dateien erzwungen hinzufügen.

### Bestehende ZIP-Installation (0.1.1) übernehmen

1. Laufenden Dienst stoppen; bisheriges Programmverzeichnis sowie gesamtes Archiv sichern.
2. ZIP 0.1.2 separat entpacken und den Inhalt in das bestehende Programmverzeichnis kopieren. Das ZIP enthält **keine config.toml**; die bisherige Datei muss erhalten bleiben. Das Archiv nicht mitkopieren.
3. `python3 sportityscraper.py --version` und `python3 sportityscraper.py --once` ausführen und danach den bisherigen Dienst wieder starten. Bei schon passenden Dienstpfaden ist keine erneute Installation des Dienstes nötig.
4. Nur wenn noch kein Repository vorhanden ist, Git initialisieren. Für den ersten Commit eine ausdrücklich ausgewählte Dateiliste verwenden.

```bash
git init -b main
git config user.name "DEIN NAME"
git config user.email "DEINE E-MAIL ODER NOREPLY-ADRESSE"
git add .gitignore .gitattributes README.md README.de.md CHANGELOG.md \
  config.example.toml sportityscraper.py install.sh update.sh uninstall.sh systemd tests
git status
git diff --cached --stat
git commit -m "Initial SportityScraper 0.1.2"
git tag v0.1.2
```

Die Beispiel-Identität vor dem Commit durch die eigenen Daten ersetzen. Lokales Git benötigt kein Online-Konto. Für GitHub ein eigenes Konto auf https://github.com/signup erstellen und ein leeres Repository namens SportityScraper anlegen. Bis die Veröffentlichung und Lizenz geklärt sind, empfiehlt sich **Private**. Beim Import eines lokalen Repositorys kein zusätzliches README, keine Lizenz und keine weitere Gitignore erzeugen. Zur Anmeldung GitHub CLI, SSH oder ein unterstütztes sicheres Verfahren verwenden; niemals Zugangstokens in URLs oder Commits schreiben. Nach Erhalt der tatsächlichen Repository-URL:

```bash
git remote add origin https://github.com/DEIN-BENUTZERNAME/SportityScraper.git
git push -u origin main
git push origin v0.1.2
```

Offizielle Anleitung: https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github

Neuinstallationen sind später durch Klonen des echten Repositorys in das leere Programmverzeichnis möglich. Für Updates `./update.sh` in der installierten Git-Arbeitskopie ausführen. Voraussetzung sind eine unveränderte, saubere Arbeitskopie und ein eingerichteter Upstream. Das Skript ruft den neuen Stand ab, führt isoliert die Python-Tests und eine Validierung der bestehenden Konfiguration durch, stoppt bei Erfolg einen aktiven Dienst, übernimmt nur einen Fast-Forward und startet den Dienst erneut. Es verweigert Updates bei lokalen Änderungen oder einer Kandidatenversion, die die wichtigsten privaten Konfigurationsdateien verfolgt. Archiv und installierte systemd-Unit bleiben unverändert. Änderungen an der Dienstvorlage prüfen und ggf. mit korrektem Mount-Parameter neu installieren. Bei einem Fehler nach dem Update den ausgegebenen vorherigen Commit und das Journal prüfen; kein destruktiver automatischer Rollback.

Das Online-Konto, die Sichtbarkeit und Softwarelizenz sind noch nicht festgelegt. Durch diese Vorbereitung wird keine Open-Source-Lizenz gewährt; vor öffentlicher Verteilung bitte eine Lizenz auswählen.

## Optionale Benachrichtigungen

Standardmäßig deaktiviert. Nur tatsächlich neu gespeicherte Dokumente bzw. Versionen erzeugen eine Nachricht, nicht Duplikate oder Migration. Fehlerhafte Sendungen werden erneut versucht und blockieren die Archivierung nicht. Bei Verbindungsverlust kann eine Nachricht doppelt ankommen, keine Exactly-once-Garantie.

### MQTT / ioBroker

```bash
sudo apt install python3-paho-mqtt
```

```toml
[notifications]
enabled = true
providers = ["mqtt"]

[notifications.mqtt]
host = "localhost"
port = 1883
topic = "sportityscraper/archived"
username = ""
password_env = "SPORTITY_MQTT_PASSWORD"
tls = false
```

Broker-Host und Port anpassen; außerhalb vertrauenswürdiger lokaler Netze TLS verwenden. MQTT sendet JSON mit QoS 1 ohne Retain. Enthalten sind Ereignis, Kanal, Eventtitel, Kategorien, Titel, Dateiname, relativer Pfad, Dateigröße, SHA-256, Publikations- und Archivzeit. Der ioBroker-MQTT-Adapter kann das Topic abonnieren und eine eigene Benachrichtigungslogik auslösen. MQTT allein ist kein Smartphone-Push.

### Telegram

Eigenen Bot über den offiziellen BotFather erstellen und die Chat-ID auf vertrauenswürdigem Weg ermitteln.

```toml
[notifications]
enabled = true
providers = ["telegram"]

[notifications.telegram]
chat_id = "DEINE_CHAT_ID"
token_env = "SPORTITY_TELEGRAM_TOKEN"
```

Beide Wege gleichzeitig: `providers = ["mqtt", "telegram"]`. Die Telegram-Nachricht enthält Metadaten, keine Dokumentbytes; diese Metadaten werden an Telegram übertragen. Mit `enabled = false` werden Benachrichtigungen pausiert. Währenddessen archivierte Dateien erzeugen keine nachträglichen Nachrichten. Schon erzeugte offene Nachrichten bleiben in der Warteschlange.

Benötigte Zugangsdaten für den Benutzerdienst in `secrets.env` im Programmverzeichnis speichern, mit `chmod 600 secrets.env` schützen. Nur tatsächlich benötigte Variablen anlegen:

```text
SPORTITY_MQTT_PASSWORD=DEIN_PASSWORT
SPORTITY_TELEGRAM_TOKEN=DEIN_TOKEN
```

Zugangsdaten niemals ins Repository übernehmen. Der tatsächliche Test von MQTT und Telegram mit eigenem Broker/Bot steht noch aus.

## Tests und Grenzen

```bash
python3 -m unittest discover -s tests -v
bash -n install.sh update.sh uninstall.sh
bash tests/test_scripts.sh
```

Die Python-Tests simulieren verschachtelte Boards, Archive, Prüfsummen, Links, Versionierung, HTTP 304, Benachrichtigungen, Jahreszuordnung und Migration ohne Zugriff auf externe Server. Der Shell-Integrationstest verwendet ein simuliertes systemctl sowie ein echtes lokales Git-Repository, um Installation, unveränderte Konfiguration, Fast-Forward-Update, Ablehnung unsicherer Updates und Dienstentfernung zu prüfen. Den echten Dienstablauf noch auf dem Zielserver testen. Dakar-/DRIVRK-Abruf und Download sowie Migration mit 0.1.1 wurden auf Ubuntu getestet. Serienübersichten wurden bisher mit simuliertem HTML, noch nicht live mit einer befüllten Serie getestet. Unbekannte Seitenstrukturen werden als Fehler gemeldet. Downloads sind auf bekannte Sportity-CDN-Hosts begrenzt. Es gibt keine nativen FCM-Push-Nachrichten, keinen Zugriff auf private Kanäle und kein Webinterface. Nutzungsbedingungen beachten und nur entsprechend freigegebene Materialien archivieren.
