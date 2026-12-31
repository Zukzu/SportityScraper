# SportityScraper 0.1.2

[Deutsch / German documentation](README.de.md) | [Changelog](CHANGELOG.md)

A small, read-only archiver for publicly available Sportity web boards. It periodically checks channels, saves original documents and their folder hierarchy, preserves file versions, and can send notifications when new files are archived. It does not emulate the Android app or access private boards.

## Requirements

- Linux with Python 3.11 or newer (Ubuntu 24.04 tested with v0.1.1).
- systemd user services for optional background operation.
- Git for repository-based updates; a GitHub account is not needed for local Git.
- Optional: `python3-paho-mqtt` for MQTT. No third-party Python packages are needed for downloading.
- Write access to the selected archive, as a normal user (never run the scraper as root).

## Quick start

Extract a release ZIP or clone a repository you have access to. Recommended installation path: `/opt/SportityScraper`, owned by the service user. On a fresh machine, create that directory as root, then work without sudo:

```bash
sudo install -d -m 750 -o "$(id -un)" -g "$(id -gn)" /opt/SportityScraper
```

Copy the contents of the release's `SportityScraper/` directory into it (or clone the repository into the empty directory). Then:

```bash
cd /opt/SportityScraper
cp -n config.example.toml config.toml
chmod 600 config.toml
nano config.toml
python3 sportityscraper.py --dry-run
python3 sportityscraper.py --once
python3 sportityscraper.py --status
```

The example uses the public test channels DK27FIA (Dakar) and DRIVRK (artistic roller skating). Substitute the channels you need. The archive path can be absolute, e.g. `/srv/storage/SportityArchive`. Create the directory with write access for the service user. If using a separate mounted drive, verify it is mounted before creating or moving the archive.

### Commands

| Command | Effect |
|---|---|
| `--dry-run` | Read boards and show predicted paths, without writing the archive or downloading documents |
| `--once` | Perform one archival cycle, then exit |
| No options | Poll continuously until Ctrl+C or SIGTERM |
| `--status` | Display local archive statistics |
| `--migrate-years` | Explicit one-time migration of older flat archive paths into year folders |
| `--config PATH` | Load an alternative configuration |
| `--version` | Show the program version |

Do not run two archive processes with the same archive directory; the index has an exclusive writer lock. `--status` and `--dry-run` may be used while the service is running.

## Configuration

Copy `config.example.toml` to `config.toml`. Never commit the latter. The complete example includes notification settings.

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

| Key | Meaning |
|---|---|
| `channels` | Public channel codes, case-sensitive |
| `archive_dir` | Absolute path or relative to the configuration file |
| `year_folders` | Automatically create year folders for new documents |
| `archive_years` | Explicit channel-to-event-year overrides |
| `poll_seconds` | List polling interval (minimum 30 seconds) |
| `recheck_seconds` | Recheck unchanged known file URLs after this interval (at least the polling interval) |
| `timeout_seconds` | Network timeout (minimum 5 seconds) |
| `max_file_mb` | Maximum download size, 1–2048 MiB |

New links or changed visible metadata trigger a download immediately. Known unchanged URLs are skipped for the recheck interval; HTTP ETag/Last-Modified validators are used when available. Polling slows during errors. If an unchanged URL is overwritten and removed between checks, that version may be missed.

## Archive layout and integrity

```text
archive/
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

Year selection for new entries: (1) explicit channel override; (2) unambiguous four-digit event title year, or nearest dated category; (3) publication year; (4) server's current calendar year. For example, documents for Dakar 2027 published in December 2026 belong under 2027 by the explicit override. A rolling channel such as DRIVRK should not have a fixed year unless required. Two-digit channel abbreviations are not guessed; metadata inference is not guaranteed to match every event. Once assigned, an item and its subsequent versions keep their year. `year_folders = false` disables the year layout for new items while existing paths stay where they are. Empty channels do not create empty folders.

The archiver stores original bytes, strips observed UUID filename prefixes, sanitizes paths, and checks PDF signatures and available HTTP content lengths. Identical bytes with the same filename/category are reused; changed content with the same name receives a suffix such as `_v002`. Failed/incomplete files are not published. SQLite records sources, publication/archive dates, SHA-256, versions, sizes and paths. External links become `.url` files without fetching third-party pages; supported explicit text entries become `.txt`. The real-world Sportity text-entry layout has not yet been confirmed.

Documents are not deleted when they disappear from Sportity. Back up the entire archive, including the hidden index directory, with the service stopped (or use a consistent SQLite backup strategy). Do not publish archived personal data or documents indiscriminately.

### Migration from v0.1.0

Stop the service and back up the entire archive. Set `year_folders = true` and required channel overrides in the existing configuration, then run:

```bash
python3 sportityscraper.py --migrate-years
python3 sportityscraper.py --status
python3 sportityscraper.py --once
```

The migration verifies SHA-256, creates destination hard links without overwriting conflicting files, updates index and pending notification paths, then removes the original links. It performs no network downloads or new notifications. Unindexed files stay untouched. An interruption after committing the database can leave old additional links; inspect errors before moving anything manually. The usual archive run refuses an indexed flat archive while year folders are enabled. Migration from v0.1.0 was successfully tested on the user's Ubuntu server with two Dakar documents.

## systemd installation

The release contains executable scripts. If ZIP extraction does not preserve execution bits, run `chmod +x install.sh update.sh uninstall.sh`. Run commands as the intended normal service user.

First choose and edit `config.toml`, test a single cycle, and confirm any separate archive disk is mounted. For a drive mounted at `/srv/storage`:

```bash
mountpoint /srv/storage
./install.sh --mount-point /srv/storage --start
sudo loginctl enable-linger "$(id -un)"
systemctl --user status sportityscraper.service --no-pager
journalctl --user -u sportityscraper -f
```

Use the **actual mount point**, not the archive subfolder. If no special drive is used, omit `--mount-point` or use `--no-mount-check` explicitly. The generated systemd user service uses `UMask=0077`, restarts after failure with a 30-second delay, and refuses to start when the configured mount check fails. The check is at startup; it does not continuously monitor mount health. Linger enables start at boot without login. The installer does not run sudo automatically. If it creates a fresh config, it will not automatically start until you review the config.

`install.sh` preserves an existing config and a differing installed service unless `--replace-service` is requested. In that case it makes a backup of the existing unit. Explicitly repeat the mount option when replacing a unit with a pre-start check; this prevents silently removing the guard. If the service was already running, restart it after a changed unit is installed.

| Action | Command |
|---|---|
| Start | `systemctl --user start sportityscraper` |
| Stop | `systemctl --user stop sportityscraper` |
| Restart after config changes | `systemctl --user restart sportityscraper` |
| Logs | `journalctl --user -u sportityscraper -n 100 --no-pager` |
| Disable/remove user service | `./uninstall.sh` |

Uninstall removes only this checkout's user service, not the program, local config, secrets or archived documents. It leaves the user's linger setting in place because other services may need it.

## Git repository and updates

Only source, example configuration, documentation, scripts and tests belong in Git. `config.toml`, `secrets.env`, `.env`, the default archive and database files are ignored. Keep custom archive directories outside the checkout; inspect `git status` and never force-add secrets or user data.

### Existing ZIP-based installation (0.1.1)

1. Stop the running service; back up the entire existing program directory and archive.
2. Extract the 0.1.2 ZIP separately and copy its contents into the existing checkout directory; the ZIP has **no config.toml** and the old config must remain. Do not copy the archive.
3. Run `python3 sportityscraper.py --version` and `python3 sportityscraper.py --once`, then restart the existing service. If its paths were already correct, reinstalling the service is not required.
4. Initialize local Git only if the existing directory is not already a repository. Use a selective initial commit.

```bash
git init -b main
git config user.name "YOUR NAME"
git config user.email "YOUR EMAIL OR NOREPLY ADDRESS"
git add .gitignore .gitattributes README.md README.de.md CHANGELOG.md \
  config.example.toml sportityscraper.py install.sh update.sh uninstall.sh systemd tests
git status
git diff --cached --stat
git commit -m "Initial SportityScraper 0.1.2"
git tag v0.1.2
```

Replace the example identity before committing. Local Git works without an online account. To host remotely, create your own account at https://github.com/signup and an empty repository named SportityScraper. Start with **private** visibility until publication and licensing are decided; do not initialize it with another README, license or gitignore when pushing an existing local repository. Authenticate with GitHub CLI, SSH, or a supported secure credential mechanism; never put tokens in a URL or commit. After you have the actual remote URL:

```bash
git remote add origin https://github.com/YOUR-USERNAME/SportityScraper.git
git push -u origin main
git push origin v0.1.2
```

Official guide: https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github

For future installations, clone the actual repository into an empty installation directory. For updates, run `./update.sh` in the installed Git checkout. It requires a clean working tree and configured upstream, fetches the candidate, runs isolated offline Python tests and validates the existing config before stopping an active service, then applies a fast-forward-only update and starts it again. It refuses to overwrite a locally modified checkout or let a candidate track the main private settings files. The archive and installed unit remain unchanged. Review service-template changes and re-run the installer with the correct mount option when necessary. If a failure occurs after applying the update, check the printed previous commit and logs; no destructive automatic rollback is attempted.

The remote account, visibility and software license have not been selected. No open-source license is granted or implied by this preparation; decide on a license before public distribution.

## Optional notifications

Disabled by default, queued only when a file is actually saved (including a changed version), not for identical files or migration. Failed delivery is retried and does not stop archiving. Delivery can repeat after connection loss; exactly-once delivery is not guaranteed.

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

Configure the actual broker host and port; use TLS outside trusted local networks. The program sends QoS 1, non-retained JSON containing event, channel, event title, category array, title, filename, relative path, byte count, SHA-256, publication and archival timestamps. An ioBroker MQTT adapter can subscribe and trigger its notification logic; MQTT alone is not smartphone push.

### Telegram

Create your own bot with the official BotFather and determine your chat ID using a trustworthy method.

```toml
[notifications]
enabled = true
providers = ["telegram"]

[notifications.telegram]
chat_id = "YOUR_CHAT_ID"
token_env = "SPORTITY_TELEGRAM_TOKEN"
```

Use `providers = ["mqtt", "telegram"]` for both. The message includes document metadata, not file contents; this data is sent to Telegram. Set `enabled = false` to pause sending; files archived while disabled do not retroactively create notifications. Previously queued notifications remain pending.

For the user service, store only the required secret variables in private `secrets.env` next to the program and protect with `chmod 600 secrets.env`. Example names:

```text
SPORTITY_MQTT_PASSWORD=YOUR_PASSWORD
SPORTITY_TELEGRAM_TOKEN=YOUR_TOKEN
```

Never commit credentials. Live MQTT and Telegram delivery require testing with the actual broker/bot.

## Tests and limitations

```bash
python3 -m unittest discover -s tests -v
bash -n install.sh update.sh uninstall.sh
bash tests/test_scripts.sh
```

The Python tests simulate nested boards, archives, checksums, links, versioning, HTTP 304, notifications, year selection and migration. No live external service is contacted. The shell integration test uses a mock `systemctl` and an actual local Git remote to test installation, configuration preservation, fast-forward updates, refusal of unsafe updates and service removal. Live service operations still need a test on the target Ubuntu server. Real Dakar/DRIVRK boards and download/migration with 0.1.1 were tested. Series overview handling was tested with simulated HTML, not confirmed on a live populated series. Unknown page structures are logged as errors; downloads are restricted to known Sportity CDN hosts. It does not receive native FCM notifications, access password-protected channels or provide a web interface. Follow the service's conditions of use and archive only material you are allowed to keep.
