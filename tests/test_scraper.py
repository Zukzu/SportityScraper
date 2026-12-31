import io
from dataclasses import replace
import json
import sqlite3
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
import urllib.error
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sportityscraper as s

CHANNEL = "DRIVRK"
URL = "https://webapp.sportity.com/event/DRIVRK/event-1"
PDF = "https://app-cdn.sportity.com/channel/12345678-1234-1234-1234-123456789abc_Test%20PDF.pdf"

def item(ident, url, title="Ergebnis", date="15 Dec 2026 19:00 WET"):
    return f'<div class="list-group-item item" id="{ident}"><a class="pull-left item" href="{url}"><h3><i class="fa fa-file-pdf"></i>&nbsp;{title}</h3><small class="text-muted">{date}</small></a></div>'

def folder(ident, title, body):
    return f'<div class="list-group" id="{ident}"><div class="list-group-item item"><a href="#parent-{ident}" data-toggle="collapse"><h3><i class="fa fa-folder"></i>&nbsp;{title}</h3></a></div><div class="list-group collapse sortable" id="parent-{ident}">{body}</div></div>'

def page(body):
    return f'<html><div id="content"><nav><div class="sidebar-brand-text">DRIV Rollkunstlauf</div></nav>{body}</div></html>'

def doc(url=PDF, ident="doc1", title="Ergebnis", published="15 Dec 2026 19:00 WET", folders=("Wettbewerb", "Ergebnisse")):
    kind = "file" if s.allowed(url, s.CDN) else "link"
    return s.Document(CHANNEL, "event-1", "DRIV Rollkunstlauf", folders, ident, title, url, published, kind)

class Response(io.BytesIO):
    def __init__(self, data, mime="application/pdf", etag="v1", length=None):
        super().__init__(data)
        self.headers = Message()
        self.headers["Content-Type"] = mime
        self.headers["ETag"] = etag
        self.headers["Content-Length"] = str(len(data) if length is None else length)

class FakeHttp:
    def __init__(self):
        self.payload = b"%PDF-1.4\noriginal PDF bytes\n%%EOF"
        self.mime = "application/pdf"
        self.calls = []
        self.length = None
        self.not_modified = False
    def get(self, url, hosts, extra):
        self.calls.append((url, extra))
        if self.not_modified:
            raise urllib.error.HTTPError(url, 304, "Not modified", {}, io.BytesIO())
        return Response(self.payload, self.mime, length=self.length)

class ParserTests(unittest.TestCase):
    def test_real_layout_nested_hidden(self):
        html = page('<div id="root" class="list-group list-group-root">' +
                    folder("f1", "Wettbewerb", folder("f2", "Ergebnisse", item("d1", PDF)) +
                           item("d2", "https://example.org/a", "Hinweis")) + '</div>')
        board = s.parse_board(html, URL, CHANNEL)
        self.assertEqual(len(board.documents), 2)
        d = board.documents[0]
        self.assertEqual(d.folders, ("Wettbewerb", "Ergebnisse"))
        self.assertEqual(d.item_id, "d1")
        self.assertEqual(d.title, "Ergebnis")
        self.assertEqual(d.published, "15 Dec 2026 19:00 WET")
        self.assertEqual(board.documents[1].kind, "link")
    def test_empty_board(self):
        b = s.parse_board(page('<h6>No documents yet</h6>'), URL, CHANNEL)
        self.assertEqual(b.documents, [])
    def test_error_page_not_empty(self):
        with self.assertRaises(ValueError):
            s.parse_board(page("<h1>Server error</h1>"), URL, CHANNEL)
    def test_series_event_links(self):
        b = s.parse_board(page('<a href="/event/DRIVRK/event-2">Event 2</a>'), "https://webapp.sportity.com/channel/DRIVRK", CHANNEL)
        self.assertEqual(b.events, ["https://webapp.sportity.com/event/DRIVRK/event-2"])
    def test_safe_paths(self):
        self.assertNotIn("/", s.safe_name("../../x"))
        self.assertEqual(s.safe_name("CON.pdf"), "_CON.pdf")

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.http = FakeHttp()
        self.config = s.Config(self.root, (CHANNEL,), 60, 900, 45, 1024*1024,
                               {"enabled": True, "providers": ["mqtt", "telegram"]})
        self.a = s.Archive(self.config, self.http)
    def tearDown(self):
        self.a.close()
        self.temp.cleanup()
    def sql(self, query):
        return self.a.db.execute(query).fetchall()
    def test_archive_version_duplicate_and_notification(self):
        d = doc()
        self.assertEqual(self.a.archive(d), "new")
        path = self.root / "2026/DRIVRK/DRIV Rollkunstlauf/Wettbewerb/Ergebnisse/Test PDF.pdf"
        self.assertEqual(path.read_bytes(), self.http.payload)
        self.assertEqual(self.a.archive(d), "skip")
        self.assertEqual(len(self.http.calls), 1)
        self.a.db.execute("UPDATE items SET checked_at=0")
        self.a.db.commit()
        self.assertEqual(self.a.archive(d), "same")
        self.assertEqual(self.http.calls[-1][1]["If-None-Match"], "v1")
        self.http.payload = b"%PDF-1.4\nchanged\n%%EOF"
        self.a.db.execute("UPDATE items SET checked_at=0")
        self.a.db.commit()
        self.assertEqual(self.a.archive(d), "new")
        self.assertTrue(path.with_name("Test PDF_v002.pdf").is_file())
        self.assertNotEqual(path.read_bytes(), self.http.payload)
        self.assertEqual(len(self.sql("SELECT * FROM versions")), 2)
        self.assertEqual(len(self.sql("SELECT * FROM notification_queue")), 4)
        self.assertEqual(self.a.archive(doc(ident="another")), "same")
        self.assertEqual(len(self.sql("SELECT * FROM notification_queue")), 4)
    def test_year_assignment_priority(self):
        c = replace(self.config, archive_years={"DK27FIA": 2027})
        self.assertEqual(s.archive_year(c, "DK27FIA", ("DK27 FIA - OFFICIAL BOARD",), "15 Dec 2026"), 2027)
        self.assertEqual(s.archive_year(c, CHANNEL, ("DRIV Rollkunstlauf", "Meisterschaft 2027"), "15 Dec 2026"), 2027)
        self.assertEqual(s.archive_year(c, CHANNEL, ("Meisterschaft 2027", "Regeln 2026"), "15 Dec 2026"), 2027)
        self.assertEqual(s.archive_year(c, CHANNEL, ("DRIV Rollkunstlauf",), "15 Dec 2026"), 2026)
        self.assertEqual(s.archive_year(c, CHANNEL, ("DRIV Rollkunstlauf",), "", "2025-12-31T23:59:59+00:00"), 2025)

    def test_dakar_override_and_year_change(self):
        self.a.config = replace(self.config, archive_years={"DK27FIA": 2027})
        d = replace(doc(), channel="DK27FIA", event_title="DK27 FIA - OFFICIAL BOARD", folders=("Entry List",))
        self.assertEqual(self.a.archive(d), "new")
        path = self.root / "2027/DK27FIA/DK27 FIA - OFFICIAL BOARD/Entry List/Test PDF.pdf"
        self.assertTrue(path.is_file())
        # A later version of the same item (including changed date) stays
        # under the original year even if an override is later removed.
        self.a.config = replace(self.config, archive_years={})
        self.http.payload = b"%PDF-1.4\nnew version\n%%EOF"
        self.assertEqual(self.a.archive(replace(d, published="2 Jan 2028")), "new")
        self.assertTrue(path.with_name("Test PDF_v002.pdf").is_file())
        self.assertFalse((self.root / "2028").exists())

    def test_new_driv_documents_follow_publication_year(self):
        self.a.archive(doc())
        self.a.archive(doc(ident="doc2", published="2 Jan 2027"))
        self.assertTrue((self.root / "2026/DRIVRK").is_dir())
        self.assertTrue((self.root / "2027/DRIVRK").is_dir())
        self.assertEqual(len(self.sql("SELECT * FROM versions")), 2)

    def test_migrate_years_updates_index_and_pending_notifications(self):
        self.a.config = replace(self.config, year_folders=False)
        d = replace(doc(), channel="DK27FIA", folders=("Entry List",))
        self.assertEqual(self.a.archive(d), "new")
        old_path = self.root / "DK27FIA/DRIV Rollkunstlauf/Entry List/Test PDF.pdf"
        self.assertTrue(old_path.is_file())
        self.a.config = replace(self.config, archive_years={"DK27FIA": 2027})
        self.assertTrue(self.a.legacy_entries())
        self.assertEqual(self.a.migrate_years(), 1)
        self.assertFalse(self.a.legacy_entries())
        new_path = self.root / "2027/DK27FIA/DRIV Rollkunstlauf/Entry List/Test PDF.pdf"
        self.assertFalse(old_path.exists())
        self.assertEqual(new_path.read_bytes(), self.http.payload)
        for table in ("items", "versions"):
            self.assertEqual(self.sql("SELECT path FROM " + table)[0]["path"], str(new_path.relative_to(self.root)))
        self.assertEqual(json.loads(self.sql("SELECT payload FROM notification_queue")[0]["payload"])["relative_path"],
                         str(new_path.relative_to(self.root)))
        self.assertEqual(self.a.migrate_years(), 0)
        self.assertEqual(self.a.archive(d), "skip")
        self.assertEqual(len(self.http.calls), 1)
        self.a.db.execute("UPDATE items SET checked_at=0")
        self.a.db.commit()
        self.assertEqual(self.a.archive(d), "same")
        self.assertEqual(len(self.sql("SELECT * FROM versions")), 1)

    def test_migration_destination_collision_preserves_old_file(self):
        self.a.config = replace(self.config, year_folders=False)
        self.a.archive(doc())
        old_path = self.root / "DRIVRK/DRIV Rollkunstlauf/Wettbewerb/Ergebnisse/Test PDF.pdf"
        target = self.root / "2026" / old_path.relative_to(self.root)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"other bytes")
        self.a.config = self.config
        with self.assertRaises(ValueError):
            self.a.migrate_years()
        self.assertEqual(old_path.read_bytes(), self.http.payload)
        self.assertEqual(target.read_bytes(), b"other bytes")
        self.assertTrue(self.a.legacy_entries())

    def test_conditional_304(self):
        self.a.archive(doc())
        self.a.db.execute("UPDATE items SET checked_at=0")
        self.a.db.commit()
        self.http.not_modified = True
        self.assertEqual(self.a.archive(doc()), "skip")
        self.assertEqual(len(self.sql("SELECT * FROM versions")), 1)
    def test_download_errors_no_partial(self):
        self.http.payload = b"bad html rather than PDF"
        with self.assertRaises(ValueError):
            self.a.archive(doc())
        self.assertEqual(list(self.root.rglob("*.part")), [])
        self.assertEqual(len(self.sql("SELECT * FROM versions")), 0)
        self.http.payload = b"%PDF-1.4\nexample"
        self.http.length = len(self.http.payload)+100
        with self.assertRaises(ValueError):
            self.a.archive(doc())
        self.assertEqual(len(self.sql("SELECT * FROM versions")), 0)
    def test_external_link_not_fetched(self):
        d = doc(url="https://example.org/test", title="Hinweis")
        self.assertEqual(self.a.archive(d), "new")
        self.assertFalse(self.http.calls)
        self.assertIn("URL=https://example.org/test", next(self.root.rglob("*.url")).read_text())
    def test_disabled_notifications_and_retry(self):
        self.a.archive(doc())
        with patch("sportityscraper.send_notification", side_effect=RuntimeError("test")):
            s.flush_notifications(self.a)
        self.assertEqual(len(self.sql("SELECT * FROM notification_queue WHERE attempts=1")), 2)
        self.a.db.execute("UPDATE notification_queue SET next_attempt=0")
        self.a.db.commit()
        with patch("sportityscraper.send_notification") as sent:
            s.flush_notifications(self.a)
            self.assertEqual(sent.call_count, 2)
        self.assertEqual(len(self.sql("SELECT * FROM notification_queue WHERE sent_at IS NOT NULL")), 2)
        self.config.notifications["enabled"] = False
        self.a.archive(doc(ident="new", url=PDF.replace("Test%20PDF", "Second"), title="Neu"))
        self.assertEqual(len(self.sql("SELECT * FROM notification_queue")), 2)
    def test_empty_channel_never_deletes(self):
        self.a.archive(doc())
        class Empty:
            def board(self, url):
                return page("<h6>No documents yet</h6>"), URL
        self.assertEqual(s.cycle(self.config, Empty(), self.a), 0)
        self.assertEqual(len(list(self.root.rglob("*.pdf"))), 1)

if __name__ == "__main__":
    unittest.main()
