#!/usr/bin/env python3
"""SportityScraper – read-only archival of public Sportity web boards."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import email.message
import hashlib
import json
import logging
import mimetypes
import os
import re
import signal
import sqlite3
import tempfile
import threading
import time
import tomllib
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

VERSION = "0.1.2"
BOARD = "webapp.sportity.com"
CDN = {"app-cdn.sportity.com", "cdn.sportity.com"}
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_", re.I)
LOG = logging.getLogger("sportityscraper")
MAX_HTML = 20 * 1024 * 1024
STOP = threading.Event()


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def clean(s: str) -> str:
    return " ".join(s.split())


def safe_name(s: str, fallback: str = "Unbenannt", limit: int = 170) -> str:
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", s).strip(" .")
    if not s:
        s = fallback
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", s, re.I):
        s = "_" + s
    if len(s.encode("utf-8")) > limit:
        stem, suffix = os.path.splitext(s)
        if len(suffix.encode("utf-8")) > 25:
            stem, suffix = s, ""
        marker = "_" + hashlib.sha256(s.encode()).hexdigest()[:8]
        n = limit - len((marker + suffix).encode())
        s = stem.encode()[:n].decode("utf-8", "ignore") + marker + suffix
    return s


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def allowed(url: str, hosts: set[str]) -> bool:
    try:
        p = urllib.parse.urlsplit(url)
        return p.scheme == "https" and p.hostname in hosts and p.port in (None, 443) and not p.username and not p.password
    except ValueError:
        return False


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts: set[str]):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl, self.hosts):
            raise ValueError(f"Unerwartete Weiterleitung: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Http:
    def __init__(self, timeout: int):
        self.timeout = timeout

    def get(self, url: str, hosts: set[str], extra=None):
        if not allowed(url, hosts):
            raise ValueError(f"Nicht erlaubtes Ziel: {url}")
        headers = {"User-Agent": f"SportityScraper/{VERSION} (personal archive)", "Accept-Encoding": "identity"}
        headers.update(extra or {})
        request = urllib.request.Request(url, headers=headers)
        return urllib.request.build_opener(SafeRedirect(hosts)).open(request, timeout=self.timeout)

    def board(self, url: str) -> tuple[str, str]:
        with self.get(url, {BOARD}, {"Accept": "text/html"}) as response:
            data = response.read(MAX_HTML + 1)
            if len(data) > MAX_HTML:
                raise ValueError("HTML-Seite zu groß")
            return data.decode(response.headers.get_content_charset() or "utf-8", errors="replace"), response.geturl()


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)

    def has(self, cls: str) -> bool:
        return cls in self.attrs.get("class", "").split()

    def elements(self):
        return (n for n in self.children if isinstance(n, Node))

    def text(self) -> str:
        return clean("".join(n.text() if isinstance(n, Node) else n for n in self.children))

    def walk(self):
        yield self
        for n in self.elements():
            yield from n.walk()

    def first(self, predicate):
        return next((n for n in self.walk() if predicate(n)), None)


class Tree(HTMLParser):
    VOID = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.root = Node("document")
        self.stack = [self.root]
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: v or "" for k, v in attrs})
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, {k: v or "" for k, v in attrs}))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


@dataclass(frozen=True)
class Document:
    channel: str
    event_id: str
    event_title: str
    folders: tuple[str, ...]
    item_id: str
    title: str
    url: str
    published: str
    kind: str  # file, link, text
    content: str = ""

    @property
    def key(self):
        return (self.channel, self.event_id, self.item_id)

    @property
    def category(self):
        return json.dumps([self.event_title, *self.folders], ensure_ascii=False)


@dataclass
class Board:
    title: str
    documents: list[Document]
    events: list[str]
    warnings: list[str]


def parse_board(html: str, final_url: str, channel: str) -> Board:
    tree = Tree(html).root
    area = tree.first(lambda n: n.attrs.get("id") == "content")
    if not area:
        raise ValueError("Sportity-Inhaltsbereich fehlt (Login, Fehlerseite oder Layoutänderung)")
    title_node = area.first(lambda n: n.has("sidebar-brand-text"))
    title = title_node.text() if title_node else channel
    root = area.first(lambda n: n.attrs.get("id") == "root")
    parts = urllib.parse.urlsplit(final_url).path.strip("/").split("/")
    event_id = parts[2] if len(parts) >= 3 and parts[0] == "event" else "channel"
    documents: list[Document] = []
    warnings: list[str] = []
    events: list[str] = []
    # Public series/channel overview can link to individual event boards.
    for a in area.walk():
        if a.tag != "a":
            continue
        url = urllib.parse.urljoin(final_url, a.attrs.get("href", ""))
        path = urllib.parse.urlsplit(url).path.strip("/").split("/")
        if allowed(url, {BOARD}) and len(path) == 3 and path[0] == "event" and path[1] == channel and path[2] != event_id:
            candidate = urllib.parse.urlunsplit(urllib.parse.urlsplit(url)._replace(fragment="", query=""))
            if candidate not in events:
                events.append(candidate)

    def walk(node: Node, folders: tuple[str, ...]):
        if node.has("list-group") and node is not root:
            direct = [c for c in node.elements() if c.has("list-group-item")]
            folder_a = next((a for c in direct for a in c.walk() if a.tag == "a" and a.attrs.get("href", "").startswith("#parent-")), None)
            if folder_a:
                heading = folder_a.first(lambda n: n.tag == "h3")
                folder = (heading or folder_a).text()
                target = folder_a.attrs["href"][1:]
                inside = node.first(lambda n: n.attrs.get("id") == target)
                if inside is None:
                    warnings.append(f"Ordnerinhalt nicht gefunden: {folder}")
                    return
                walk(inside, (*folders, folder))
                return
        if node.has("list-group-item"):
            a = node.first(lambda n: n.tag == "a")
            if a and a.attrs.get("href", "").startswith("#parent-"):
                return
            heading = node.first(lambda n: n.tag == "h3")
            small = node.first(lambda n: n.tag == "small")
            name = heading.text() if heading else (a.text() if a else "")
            raw_url = a.attrs.get("href", "") if a else ""
            url = urllib.parse.urljoin(final_url, raw_url) if raw_url else ""
            published = small.text() if small else ""
            if raw_url and not raw_url.startswith("#") and urllib.parse.urlsplit(url).scheme in {"https", "http"}:
                kind = "file" if allowed(url, CDN) else "link"
                content = ""
            else:
                # A non-link text entry can still be archived. Only explicit text
                # markup is accepted; unknown interactive items are reported.
                text_node = node.first(lambda n: n.has("document-text") or n.has("text-document"))
                if not text_node or not text_node.text():
                    warnings.append(f"Nicht unterstützter Eintrag: {name or node.attrs.get('id', '?')}")
                    return
                kind, content, url = "text", text_node.text(), ""
            ident = node.attrs.get("id") or hashlib.sha256((str(folders) + name + url).encode()).hexdigest()
            documents.append(Document(channel, event_id, title, folders, ident, name or "Dokument", url, published, kind, content))
            return
        for child in node.elements():
            walk(child, folders)

    if root:
        walk(root, ())
    elif not events and not area.first(lambda n: n.tag in ("h5", "h6", "p") and n.text().lower() == "no documents yet"):
        raise ValueError("Unbekannte Sportity-Seitenstruktur (kein Dokumentbereich, keine Leer-Meldung)")
    return Board(title, documents, events, warnings)


@dataclass(frozen=True)
class Config:
    root: Path
    channels: tuple[str, ...]
    interval: int
    recheck: int
    timeout: int
    max_bytes: int
    notifications: dict = field(default_factory=dict)
    year_folders: bool = True
    archive_years: dict[str, int] = field(default_factory=dict)


YEAR = re.compile(r"(?<!\d)(?:19|20|21)\d{2}(?!\d)")


def single_year(text: str) -> int | None:
    years = set(YEAR.findall(text))
    return int(years.pop()) if len(years) == 1 else None


def archive_year(config: Config, channel: str, categories, published: str, fallback: str = "") -> int:
    if channel in config.archive_years:
        return config.archive_years[channel]
    # The explicit event year wins over a dated subcategory; if the event
    # heading has no unique year, prefer its nearest dated category.
    # Never guess a two-digit year from a channel abbreviation.
    for category in (*categories[:1], *reversed(categories[1:])):
        year = single_year(category)
        if year is not None:
            return year
    return single_year(published) or single_year(fallback) or dt.date.today().year


def stored_year(path: str, channel: str) -> int | None:
    parts = Path(path).parts
    if len(parts) >= 4 and YEAR.fullmatch(parts[0]) and parts[1] == safe_name(channel):
        return int(parts[0])
    return None


def load_config(path: Path) -> Config:
    with path.open("rb") as f:
        c = tomllib.load(f)
    channels = tuple(dict.fromkeys(c["channels"]))
    if not channels or any(not isinstance(ch, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ch) for ch in channels):
        raise ValueError("channels muss eine Liste gültiger Kanalnamen sein")
    p = Path(c.get("archive_dir", "archive")).expanduser()
    if not p.is_absolute():
        p = path.resolve().parent / p
    interval = int(c.get("poll_seconds", 60))
    recheck = int(c.get("recheck_seconds", 900))
    timeout = int(c.get("timeout_seconds", 45))
    max_mb = int(c.get("max_file_mb", 200))
    if interval < 30 or recheck < interval or timeout < 5 or not 1 <= max_mb <= 2048:
        raise ValueError("poll_seconds >= 30, recheck_seconds >= poll_seconds, timeout_seconds >= 5, max_file_mb 1–2048")
    notifications = c.get("notifications", {})
    if not isinstance(notifications, dict):
        raise ValueError("notifications muss eine TOML-Tabelle sein")
    if notifications.get("enabled", False):
        providers = notifications.get("providers", [])
        if not isinstance(providers, list) or not providers or any(v not in ("mqtt", "telegram") for v in providers):
            raise ValueError("notifications.providers: mqtt und/oder telegram")
    year_folders = c.get("year_folders", True)
    archive_years = c.get("archive_years", {})
    if type(year_folders) is not bool:
        raise ValueError("year_folders muss true oder false sein")
    if not isinstance(archive_years, dict) or any(
        not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", channel) or type(year) is not int
        or not 1900 <= year <= 2199 for channel, year in archive_years.items()
    ):
        raise ValueError("archive_years: Kanalcode = vierstellige Jahreszahl (1900–2199)")
    return Config(p.resolve(), channels, interval, recheck, timeout, max_mb * 1024 * 1024,
                  notifications, year_folders, archive_years)


SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
 channel TEXT NOT NULL, event_id TEXT NOT NULL, item_id TEXT NOT NULL,
 title TEXT NOT NULL, category TEXT NOT NULL, url TEXT NOT NULL, published TEXT NOT NULL,
 kind TEXT NOT NULL, first_seen TEXT NOT NULL, checked_at REAL NOT NULL,
 etag TEXT NOT NULL, last_modified TEXT NOT NULL, sha256 TEXT NOT NULL, path TEXT NOT NULL,
 PRIMARY KEY(channel,event_id,item_id)
);
CREATE TABLE IF NOT EXISTS versions(
 id INTEGER PRIMARY KEY, channel TEXT NOT NULL, event_id TEXT NOT NULL, item_id TEXT NOT NULL,
 title TEXT NOT NULL, category TEXT NOT NULL, url TEXT NOT NULL, published TEXT NOT NULL,
 saved_at TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
 path TEXT NOT NULL, mime TEXT NOT NULL, source_filename TEXT NOT NULL,
 UNIQUE(channel,event_id,item_id,path,sha256)
);
CREATE TABLE IF NOT EXISTS notification_queue(
 id INTEGER PRIMARY KEY, provider TEXT NOT NULL, payload TEXT NOT NULL,
 created_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt REAL NOT NULL DEFAULT 0, sent_at TEXT
);
"""


class Archive:
    def __init__(self, config: Config, http: Http):
        self.config, self.http = config, http
        self.root = config.root
        self.state = self.root / ".sportityscraper"
        self.state.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.state / "state.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def folder(self, doc: Document, old=None) -> Path:
        # Keep the first assigned year for all subsequent versions of an item.
        year = stored_year(old["path"], doc.channel) if old else None
        if year is None and self.config.year_folders:
            year = archive_year(self.config, doc.channel, (doc.event_title, *doc.folders),
                                doc.published, old["first_seen"] if old else "")
        prefix = (str(year),) if year is not None else ()
        p = self.root.joinpath(*prefix, *(safe_name(n) for n in (doc.channel, doc.event_title, *doc.folders)))
        if not p.resolve().is_relative_to(self.root):
            raise ValueError("Archivpfad außerhalb des Zielverzeichnisses")
        p.mkdir(parents=True, exist_ok=True)
        return p

    def legacy_entries(self) -> bool:
        return any(stored_year(row["path"], row["channel"]) is None
                   for row in self.db.execute("SELECT DISTINCT channel,path FROM versions UNION SELECT channel,path FROM items"))

    def migrate_years(self) -> int:
        """Explicit offline migration: link verified bytes first, commit paths,
        then remove the legacy links. Never overwrite another file."""
        if not self.config.year_folders:
            raise ValueError("Migration benötigt year_folders = true")
        plan = {}
        # All versions of an item should keep the year of its first archived
        # version, using its initial metadata rather than today's date.
        first = {}
        for row in self.db.execute("SELECT * FROM versions ORDER BY id"):
            key = (row["channel"], row["event_id"], row["item_id"])
            first.setdefault(key, stored_year(row["path"], row["channel"]) or
                             archive_year(self.config, row["channel"], json.loads(row["category"]),
                                          row["published"], row["saved_at"]))
        rows = self.db.execute("""SELECT channel,event_id,item_id,category,published,
             saved_at AS fallback,sha256,path FROM versions
             UNION ALL SELECT channel,event_id,item_id,category,published,
             first_seen AS fallback,sha256,path FROM items""")
        for row in rows:
            channel, path = row["channel"], row["path"]
            if stored_year(path, channel) is not None:
                continue
            key = (channel, row["event_id"], row["item_id"])
            year = first[key] if key in first else archive_year(
                self.config, channel, json.loads(row["category"]), row["published"], row["fallback"])
            relative = Path(path)
            if (relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 3
                    or relative.parts[0] != safe_name(channel)):
                raise ValueError(f"Ungültiger alter Archivpfad: {path}")
            target = str(Path(str(year)) / relative)
            entry = (target, row["sha256"])
            if path in plan and plan[path] != entry:
                raise ValueError(f"Mehrdeutige Jahreszuordnung für {path}; Migration nicht gestartet")
            plan[path] = entry
        # Validate before creating any new links. Existing identical targets
        # may be from an interrupted migration and are safe to reuse.
        for path, (target, digest) in plan.items():
            src, dst = self.root / path, self.root / target
            for candidate in (src, dst):
                if not candidate.resolve().is_relative_to(self.root) or candidate.resolve() != candidate:
                    raise ValueError(f"Unsicherer Archivpfad: {candidate}")
            if not src.is_file() or sha_file(src) != digest:
                raise ValueError(f"Alte Archivdatei fehlt oder wurde verändert: {src}")
            if dst.exists() and (not dst.is_file() or sha_file(dst) != digest):
                raise ValueError(f"Zieldatei existiert mit abweichendem Inhalt: {dst}")
        for path, (target, digest) in plan.items():
            src, dst = self.root / path, self.root / target
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.exists():
                os.link(src, dst)
            if sha_file(dst) != digest:
                raise ValueError(f"Prüfsumme der Zieldatei stimmt nicht: {dst}")
        with self.db:
            for path, (target, _digest) in plan.items():
                self.db.execute("UPDATE versions SET path=? WHERE path=?", (target, path))
                self.db.execute("UPDATE items SET path=? WHERE path=?", (target, path))
            for row in self.db.execute("SELECT id,payload FROM notification_queue WHERE sent_at IS NULL").fetchall():
                payload = json.loads(row["payload"])
                path = payload.get("relative_path")
                if path in plan:
                    payload["relative_path"] = plan[path][0]
                    self.db.execute("UPDATE notification_queue SET payload=? WHERE id=?",
                                    (json.dumps(payload, ensure_ascii=False), row["id"]))
        # An interrupted cleanup can leave an old extra link but never loses
        # indexed documents. Only unlink files whose destination is verified.
        for path, (target, digest) in plan.items():
            src, dst = self.root / path, self.root / target
            if sha_file(dst) == digest and sha_file(src) == digest:
                src.unlink()
                LOG.info("VERSCHOBEN: %s -> %s", path, target)
                for parent in src.parents:
                    if parent == self.root:
                        break
                    try:
                        parent.rmdir()
                    except OSError:
                        break
        return len(plan)

    def record(self, doc, old, relative, digest, size, mime, original, etag, lastmod, new=False):
        with self.db:
            self.db.execute("""INSERT OR IGNORE INTO versions
                (channel,event_id,item_id,title,category,url,published,saved_at,sha256,bytes,path,mime,source_filename)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (*doc.key, doc.title, doc.category, doc.url, doc.published, now(), digest, size, relative, mime, original))
            self.db.execute("""INSERT INTO items
                (channel,event_id,item_id,title,category,url,published,kind,first_seen,checked_at,etag,last_modified,sha256,path)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(channel,event_id,item_id) DO UPDATE SET
                title=excluded.title,category=excluded.category,url=excluded.url,published=excluded.published,
                kind=excluded.kind,checked_at=excluded.checked_at,etag=excluded.etag,
                last_modified=excluded.last_modified,sha256=excluded.sha256,path=excluded.path""",
                (*doc.key, doc.title, doc.category, doc.url, doc.published, doc.kind,
                 old["first_seen"] if old else now(), time.time(), etag, lastmod, digest, relative))
            settings = self.config.notifications
            if new and settings.get("enabled", False):
                payload = json.dumps({
                    "event": "archived", "channel": doc.channel, "event_title": doc.event_title,
                    "category": list(doc.folders), "title": doc.title, "filename": Path(relative).name,
                    "relative_path": relative, "size_bytes": size, "sha256": digest,
                    "published": doc.published, "archived_at": now(),
                }, ensure_ascii=False)
                for provider in dict.fromkeys(settings.get("providers", [])):
                    self.db.execute("INSERT INTO notification_queue(provider,payload,created_at) VALUES (?,?,?)", (provider, payload, now()))

    def choose_path(self, tmp: Path, folder: Path, filename: str, digest: str) -> tuple[Path, bool]:
        stem, ext = os.path.splitext(filename)
        for i in range(1, 100000):
            name = filename if i == 1 else f"{stem}_v{i:03d}{ext}"
            dest = folder / name
            if dest.is_symlink():
                continue
            if dest.exists():
                if dest.is_file() and sha_file(dest) == digest:
                    return dest, False
                continue
            try:
                # Atomic, no-overwrite publication; the temp file is in this folder.
                os.link(tmp, dest)
                return dest, True
            except FileExistsError:
                continue
        raise RuntimeError("Zu viele gleichnamige Dateiversionen")

    def archive(self, doc: Document) -> str:
        old = self.db.execute("SELECT * FROM items WHERE channel=? AND event_id=? AND item_id=?", doc.key).fetchone()
        same = old and all(old[k] == v for k, v in (("url", doc.url), ("category", doc.category), ("title", doc.title),
                                                   ("published", doc.published), ("kind", doc.kind)))
        old_path = self.root / old["path"] if old else None
        existing = bool(old_path and old_path.is_file())
        if same and existing and doc.kind != "text" and time.time() - old["checked_at"] < self.config.recheck:
            return "skip"
        folder = self.folder(doc, old)
        extra = {}
        if same and existing and doc.kind == "file":
            if old["etag"]:
                extra["If-None-Match"] = old["etag"]
            if old["last_modified"]:
                extra["If-Modified-Since"] = old["last_modified"]
        etag = lastmod = ""
        response = None
        if doc.kind == "file":
            try:
                response = self.http.get(doc.url, CDN, extra)
            except urllib.error.HTTPError as error:
                if error.code == 304 and existing and extra:
                    error.close()
                    with self.db:
                        self.db.execute("UPDATE items SET checked_at=? WHERE channel=? AND event_id=? AND item_id=?", (time.time(), *doc.key))
                    return "skip"
                raise
            headers = response.headers
            mime = headers.get_content_type()
            etag, lastmod = headers.get("ETag", ""), headers.get("Last-Modified", "")
            message = email.message.Message()
            message["Content-Disposition"] = headers.get("Content-Disposition", "")
            original = message.get_filename() or urllib.parse.unquote(urllib.parse.urlsplit(doc.url).path.rsplit("/", 1)[-1])
            original = UUID.sub("", original) or doc.title
            filename = safe_name(original)
            if not Path(filename).suffix:
                filename = safe_name(filename + (mimetypes.guess_extension(mime) or ".bin"))
            if mime == "text/html" and Path(filename).suffix.lower() not in (".html", ".htm"):
                response.close()
                raise ValueError("HTML statt erwarteter Datei erhalten")
            source = response
        else:
            import io
            if doc.kind == "link":
                filename = safe_name(doc.title + ".url")
                payload = ("[InternetShortcut]\nURL=" + doc.url.replace("\r", "").replace("\n", "") + "\n").encode()
            else:
                filename = safe_name(doc.title + ".txt")
                payload = doc.content.encode("utf-8")
            original, mime = filename, "text/plain"
            source = io.BytesIO(payload)
        tmp = None
        try:
            with contextlib.closing(source):
                with tempfile.NamedTemporaryFile(prefix=".sportity-", suffix=".part", dir=folder, delete=False) as out:
                    tmp = Path(out.name)
                    h = hashlib.sha256()
                    size = 0
                    head = b""
                    while chunk := source.read(1024 * 1024):
                        size += len(chunk)
                        if size > self.config.max_bytes:
                            raise ValueError("Datei überschreitet max_file_mb")
                        if len(head) < 1024:
                            head += chunk[:1024 - len(head)]
                        h.update(chunk)
                        out.write(chunk)
                    if response is not None:
                        length = response.headers.get("Content-Length")
                        if length and length.isdecimal() and size != int(length):
                            raise ValueError("Unvollständiger Download")
                    if Path(filename).suffix.lower() == ".pdf" and b"%PDF-" not in head:
                        raise ValueError("PDF-Signatur fehlt")
                    out.flush()
                    os.fsync(out.fileno())
            digest = h.hexdigest()
            dest, new = self.choose_path(tmp, folder, filename, digest)
            self.record(doc, old, str(dest.relative_to(self.root)), digest, size, mime, original, etag, lastmod, new)
            if new:
                LOG.info("ARCHIVIERT: %s (%d Bytes)", dest.relative_to(self.root), size)
                return "new"
            return "same"
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)



def send_notification(provider: str, payload: str, settings: dict, timeout: int):
    options = settings.get(provider, {})
    if provider == "mqtt":
        try:
            from paho.mqtt import client as mqtt
        except ImportError:
            raise RuntimeError("MQTT benötigt python3-paho-mqtt") from None
        client = (mqtt.Client(mqtt.CallbackAPIVersion.VERSION2) if hasattr(mqtt, "CallbackAPIVersion")
                  else mqtt.Client())
        connected = threading.Event()
        result = []
        def on_connect(_client, _userdata, flags, reason, *args):
            result.append(reason == 0)
            connected.set()
        client.on_connect = on_connect
        client.on_connect_fail = lambda *_: connected.set()
        if options.get("username"):
            password_env = options.get("password_env", "SPORTITY_MQTT_PASSWORD")
            password = os.environ.get(password_env)
            if password is None:
                raise RuntimeError(f"MQTT: Umgebungsvariable {password_env} fehlt")
            client.username_pw_set(options["username"], password)
        if options.get("tls", False):
            client.tls_set()
        client.connect_async(options.get("host", "localhost"), int(options.get("port", 1883)), keepalive=30)
        client.loop_start()
        try:
            if not connected.wait(timeout) or not result or not result[0]:
                raise RuntimeError("MQTT-Broker nicht erreichbar oder Anmeldung abgelehnt")
            info = client.publish(options.get("topic", "sportityscraper/archived"), payload, qos=1, retain=False)
            info.wait_for_publish(timeout=timeout)
            if not info.is_published():
                raise RuntimeError("MQTT-Versand nicht bestätigt")
        finally:
            client.disconnect()
            client.loop_stop()
    elif provider == "telegram":
        token_env = options.get("token_env", "SPORTITY_TELEGRAM_TOKEN")
        token = os.environ.get(token_env, "")
        if not token or not options.get("chat_id"):
            raise RuntimeError("Telegram: Bot-Token (Umgebung) oder chat_id fehlt")
        # No token in logs or in SQLite, and do not follow redirects with it.
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise RuntimeError("Telegram: Bot-Token hat ein ungültiges Format")
        event = json.loads(payload)
        category = " / ".join(event["category"])
        text = f"SportityScraper – neues Dokument\nKanal: {event['channel']}\n{event['event_title']}\n{category}\n{event['filename']} ({event['size_bytes']} Bytes)"
        body = json.dumps({"chat_id": str(options["chat_id"]), "text": text[:3900]}, ensure_ascii=False).encode()
        request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                                         headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.build_opener(SafeRedirect(set())).open(request, timeout=timeout) as response:
                result = json.loads(response.read(65536))
                if not result.get("ok"):
                    raise RuntimeError("Telegram hat Nachricht nicht bestätigt")
        except Exception:
            raise RuntimeError("Telegram-Verbindung oder Versand fehlgeschlagen") from None


def flush_notifications(archive: Archive):
    settings = archive.config.notifications
    if not settings.get("enabled", False):
        return
    providers = set(settings.get("providers", []))
    if not providers:
        return
    marks = ",".join("?" for _ in providers)
    rows = archive.db.execute(f"SELECT * FROM notification_queue WHERE sent_at IS NULL AND next_attempt<=? AND provider IN ({marks}) ORDER BY id LIMIT 100",
                              (time.time(), *providers)).fetchall()
    unavailable = set()
    for row in rows:
        provider = row["provider"]
        if provider not in providers or provider in unavailable:
            continue
        try:
            send_notification(provider, row["payload"], settings, archive.config.timeout)
            with archive.db:
                archive.db.execute("UPDATE notification_queue SET sent_at=? WHERE id=?", (now(), row["id"]))
            LOG.info("Benachrichtigung gesendet: %s (#%d)", provider, row["id"])
        except Exception as exc:
            unavailable.add(provider)
            attempts = row["attempts"] + 1
            delay = min(3600, 60 * 2 ** min(attempts - 1, 6))
            with archive.db:
                archive.db.execute("UPDATE notification_queue SET attempts=?,next_attempt=? WHERE id=?",
                                   (attempts, time.time() + delay, row["id"]))
            # Never log connection details or credentials from provider libraries.
            LOG.warning("Benachrichtigung %s (#%d) nicht gesendet (%s), neuer Versuch in %d s",
                        provider, row["id"], type(exc).__name__, delay)


def collect(config: Config, http: Http, channel: str):
    todo = [f"https://{BOARD}/channel/{urllib.parse.quote(channel, safe='')}"]
    seen = set()
    while todo:
        url = todo.pop(0)
        if url in seen:
            continue
        seen.add(url)
        if len(seen) > 200:
            raise ValueError("Zu viele Eventseiten für einen Kanal")
        html, final_url = http.board(url)
        seen.add(final_url)
        board = parse_board(html, final_url, channel)
        yield board
        todo.extend(u for u in board.events if u not in seen)


def cycle(config: Config, http: Http, archive: Archive | None) -> int:
    errors = 0
    for channel in config.channels:
        counts = {"new": 0, "same": 0, "skip": 0, "found": 0}
        try:
            for board in collect(config, http, channel):
                for warning in board.warnings:
                    LOG.warning("%s: %s", channel, warning)
                    errors += 1
                LOG.info("%s: %s – %d Dokumente/Links", channel, board.title, len(board.documents))
                for doc in board.documents:
                    counts["found"] += 1
                    if archive is None:
                        year = archive_year(config, doc.channel, (doc.event_title, *doc.folders), doc.published)
                        prefix = f"{year} / " if config.year_folders else ""
                        LOG.info("VORSCHAU: %s%s / %s / %s (%s)", prefix, doc.channel, " / ".join([doc.event_title, *doc.folders]), doc.title, doc.kind)
                        continue
                    try:
                        result = archive.archive(doc)
                        counts[result] += 1
                    except Exception as exc:
                        errors += 1
                        LOG.error("%s / %s: %s", channel, doc.title, exc)
            LOG.info("%s: gefunden=%d, neu=%d, identisch=%d, übersprungen=%d", channel, counts["found"], counts["new"], counts["same"], counts["skip"])
        except Exception as exc:
            errors += 1
            LOG.error("%s: %s – vorhandenes Archiv bleibt unverändert", channel, exc)
    return errors


def status(config: Config):
    path = config.root / ".sportityscraper" / "state.sqlite3"
    if not path.is_file():
        print("Noch kein Archivindex vorhanden.")
        return
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        for channel, count, size in db.execute("SELECT channel, COUNT(*), SUM(bytes) FROM versions GROUP BY channel"):
            print(f"{channel}: {count} archivierte Einträge/Versionen, {size / 1024 / 1024:.2f} MiB (logisch)")
        queued = db.execute("SELECT COUNT(*) FROM notification_queue WHERE sent_at IS NULL").fetchone()[0]
        print(f"Offene Benachrichtigungen: {queued}")
        print("Archiv:", config.root)


def main(argv=None):
    parser = argparse.ArgumentParser(description="SportityScraper – öffentliches Sportity-Langzeitarchiv")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.toml"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Einmal prüfen und archivieren")
    mode.add_argument("--dry-run", action="store_true", help="Einmal auflisten, ohne Dateien zu speichern")
    mode.add_argument("--status", action="store_true", help="Archivstatistik anzeigen")
    mode.add_argument("--migrate-years", action="store_true", help="Vorhandenes Archiv ohne Jahresordner in Jahresstruktur verschieben")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_config(args.config)
        if args.status:
            status(config)
            return 0
        http = Http(config.timeout)
        if args.dry_run:
            return int(bool(cycle(config, http, None)))
        import fcntl
        state = config.root / ".sportityscraper"
        state.mkdir(parents=True, exist_ok=True)
        with (state / "run.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("SportityScraper läuft bereits für dieses Archiv")
            archive = Archive(config, http)
            try:
                if args.migrate_years:
                    LOG.info("Jahresmigration: %d Datei(en) verschoben", archive.migrate_years())
                    return 0
                if config.year_folders and archive.legacy_entries():
                    raise RuntimeError("Archiv aus 0.1.0 erkannt. Dienst stoppen, Archiv sichern und einmal --migrate-years ausführen.")
                signal.signal(signal.SIGTERM, lambda *_: STOP.set())
                signal.signal(signal.SIGINT, lambda *_: STOP.set())
                LOG.info("SportityScraper %s | Archiv: %s", VERSION, config.root)
                delay = config.interval
                while not STOP.is_set():
                    errors = cycle(config, http, archive)
                    flush_notifications(archive)
                    if args.once:
                        return int(bool(errors))
                    delay = min(max(delay * 2, config.interval), max(config.interval, 900)) if errors else config.interval
                    STOP.wait(delay)
            finally:
                archive.close()
        return 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as exc:
        LOG.error("%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
