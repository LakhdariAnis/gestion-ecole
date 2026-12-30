import json
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from ecole import db, update
from tests.test_server import Web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import build_windows  # noqa: E402

LINK = "https://github.com/LakhdariAnis/gestion-ecole/releases/download/v{0}/gestion-ecole.zip"


def release(version, link=None):
    return {"tag_name": "v" + version,
            "assets": [{"name": "gestion-ecole.zip", "browser_download_url": link or LINK.format(version)}]}


class GitHub(BaseHTTPRequestHandler):
    """In place of api.github.com: says what the test put in server.answer."""

    def do_GET(self):
        self.server.asked.append(dict(self.headers))
        status, body, pause = self.server.answer
        try:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            for at in range(len(body)):  # in drops when it is slow: no single wait is long
                if pause:
                    time.sleep(pause)
                    self.wfile.write(body[at:at + 1])
                else:
                    self.wfile.write(body)
                    break
        except OSError:
            pass  # the program went away

    def log_message(self, *args):
        pass


class Update(Web):
    def setUp(self):
        super().setUp()
        self.github = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), GitHub))
        self.github.asked = []
        for name, value in (("URL", f"http://127.0.0.1:{self.github.server_port}/"), ("WAIT", 1)):
            patch = mock.patch.object(update, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(update, "version", return_value="0.9.0")
        patch.start()
        self.addCleanup(patch.stop)

    def new(self, data, status=200, pause=0):
        """What the home page shows after one question with this answer."""
        db.path().with_name("update.json").unlink(missing_ok=True)
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.github.answer = status, body, pause
        update.check()
        code, page = self.call("GET", "update")
        self.assertEqual((code, page["version"]), (200, "0.9.0"))
        return page["new"]

    def test_newer_same_older(self):
        self.assertEqual(self.new(release("0.10.0")), {"version": "0.10.0", "url": LINK.format("0.10.0")})
        self.assertIsNone(self.new(release("0.9.0")))
        self.assertIsNone(self.new(release("0.8.9")))

    def test_broken(self):
        for data in (b"<html>", b"[" * 100_000, {"message": "API rate limit exceeded"}, [], {"tag_name": 5, "assets": []},
                     release("new"), {"tag_name": "v1.0.0", "assets": []},
                     release("1.0.0", "https://example.com/gestion-ecole.zip"),
                     release("1.0.0", "https://github.com/other/repo/releases/download/v1/gestion-ecole.zip")):
            self.assertIsNone(self.new(data), data)
        self.assertIsNone(self.new(release("1.0.0"), status=403))

    def test_slow_and_no_answer(self):
        start = time.monotonic()
        self.assertIsNone(self.new(release("1.0.0"), pause=0.3))
        self.assertLess(time.monotonic() - start, 3)
        with mock.patch.object(update, "URL", "http://127.0.0.1:9/"):  # nobody listens there
            self.assertIsNone(self.new(release("1.0.0")))

    def test_nothing_waits_for_the_question(self):
        self.github.answer = 200, json.dumps(release("1.0.0")).encode(), 0.3
        start = time.monotonic()
        update.start()
        self.assertEqual(self.call("GET", "update")[1], {"version": "0.9.0", "new": None, "asking": True})
        self.assertLess(time.monotonic() - start, 0.5)
        update._thread.join()

    def test_once_a_day_without_anything_of_the_school(self):
        self.new(release("1.0.0"))
        update.check()
        self.assertEqual(len(self.github.asked), 1)
        sent = self.github.asked[0]
        self.assertEqual(sent["User-Agent"], "update-check")
        self.assertFalse({"Authorization", "Cookie"} & set(sent))
        with mock.patch.object(update.time, "time", return_value=time.time() + update.DAY + 1):
            update.check()
        self.assertEqual(len(self.github.asked), 2)

    def test_later_hides_this_version_for_a_week(self):
        self.new(release("1.0.0"))
        self.assertIsNone(self.call("POST", "update/later", {})[1]["new"])
        self.assertIsNone(self.call("GET", "update")[1]["new"])
        with mock.patch.object(update.time, "time", return_value=time.time() + update.WEEK + 1):
            self.assertEqual(self.call("GET", "update")[1]["new"]["version"], "1.0.0")
        update._write(release={"version": "1.0.1", "url": LINK.format("1.0.1")})
        self.assertEqual(self.call("GET", "update")[1]["new"]["version"], "1.0.1")


class Unpack(Web):
    def test_the_new_zip_over_the_old_folder_keeps_the_school(self):
        with tempfile.TemporaryDirectory() as name:
            temp = Path(name)
            folder = temp / "desktop" / build_windows.FOLDER
            build_windows.add_program(folder, "0.5.0")
            (folder / "data").mkdir()
            shutil.copyfile(db.path(), folder / "data" / "ecole.db")
            before = (folder / "data" / "ecole.db").read_bytes()
            new = temp / "new" / build_windows.FOLDER
            build_windows.add_program(new, "0.7.0")
            build_windows.pack(new, temp / "gestion-ecole.zip")
            with zipfile.ZipFile(temp / "gestion-ecole.zip") as file:
                self.assertFalse([name for name in file.namelist() if "/data/" in name or name.endswith(".db")])
                file.extractall(temp / "desktop")
            self.assertEqual((folder / "data" / "ecole.db").read_bytes(), before)
            self.assertEqual((folder / "ecole" / "version.txt").read_text(encoding="utf-8"), "0.7.0")
