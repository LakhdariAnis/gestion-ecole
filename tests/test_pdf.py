import json
import re
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ecole import api, pdf
from tests.test_check import Tiny
from tests.test_server import Web

ALL = {"list": "groups", "at": 0, "range": "all"}


class Pdf(Tiny, Web):
    def setUp(self):
        super().setUp()
        self.by_hand()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name)
        used = mock.patch.object(pdf.tempfile, "tempdir", folder.name)
        used.start()
        self.addCleanup(used.stop)

    def browser(self, run):
        """run: what the browser does, instead of a real one."""
        for patch in (mock.patch.object(pdf, "find_browser", return_value=str(self.temp / "edge")),
                      mock.patch.object(pdf.subprocess, "run", run), mock.patch("builtins.print")):
            patch.start()
            self.addCleanup(patch.stop)

    @unittest.skipUnless(pdf.find_browser(), "no Edge or Chromium here")
    def test_real_browser(self):
        for body, pages in ((ALL, 3), ({"list": "groups", "at": 1, "range": "level"}, 2),
                            ({"list": "office", "at": 0, "range": "one"}, 1)):
            answer, raw = self.raw("POST", "/api/pdf", json.dumps(body), {"Content-Type": "application/json"})
            self.assertEqual((answer.status, answer.headers["Content-Type"]), (200, "application/pdf"))
            self.assertEqual(len(re.findall(rb"/Type /Page\b", raw)), pages)
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_no_file(self):
        def nothing(command, **options):
            pass

        def half(command, **options):
            file_of(command).write_bytes(b"%PDF-1.4 and no end")

        def slow(command, **options):
            self.assertEqual(options["timeout"], 60)
            raise subprocess.TimeoutExpired("edge", 60)

        for run in (nothing, half, slow, mock.Mock(side_effect=OSError)):
            self.browser(run)
            self.assertEqual(self.call("POST", "pdf", ALL), (200, {"made": False}))
            self.assertEqual(list(self.temp.iterdir()), [])
        with mock.patch.object(pdf, "find_browser", return_value=None):
            self.assertEqual(self.call("POST", "pdf", ALL), (200, {"made": False}))

    def test_one_at_a_time(self):
        started, end = threading.Event(), threading.Event()

        def run(command, **options):
            started.set()
            end.wait(10)

        self.browser(run)
        first = threading.Thread(target=self.call, args=("POST", "pdf", ALL))
        first.start()
        started.wait(10)
        self.refuses(409, pdf.BUSY, "POST", "pdf", ALL)
        end.set()
        first.join()
        self.assertEqual(self.call("POST", "pdf", ALL)[0], 200)

    def test_only_known_sheets(self):
        for change in ({"list": "rooms"}, {"range": "x --flag"}, {"at": "0"}, {"at": -1}, {"at": True}, {"range": None}):
            self.refuses(400, api.INCOMPLETE, "POST", "pdf", {**ALL, **change})
        self.refuses(400, api.INCOMPLETE, "POST", "pdf", [1])


def file_of(command):
    return Path(next(part for part in command if part.startswith("--print-to-pdf=")).split("=", 1)[1])

