import errno
import sys
from unittest import mock

from ecole import __main__ as program
from ecole import api, db
from tests.test_db import Case


class Start(Case):
    def run_main(self, **patches):
        """What the director is told, or None. No browser opens."""
        with mock.patch.multiple(program, tell=mock.DEFAULT, show=mock.DEFAULT, **patches) as mocks, \
                mock.patch.object(program.Server, "wait_until_unused"), \
                mock.patch.object(program.update, "start"), \
                mock.patch.multiple(sys, stdout=None, stderr=None):  # as with pythonw.exe
            code = program.main()
            sys.stderr.close()
        self.assertEqual(code, 1 if mocks["tell"].called else 0)
        self.assertNotEqual(mocks["tell"].called, mocks["show"].called)
        return mocks["tell"].call_args.args[0] if mocks["tell"].called else None

    def log(self):
        return db.path().with_name("log.txt").read_text(encoding="utf-8")

    def test_starts(self):
        self.assertIsNone(self.run_main())
        self.assertNotIn("Traceback", self.log())

    def test_file_of_a_newer_program(self):
        self.db.execute(f"PRAGMA user_version = {db.VERSION + 1}")
        self.assertEqual(self.run_main(), program.NEWER)
        self.assertIn("schema version", self.log())

    def test_disk_that_takes_nothing(self):
        for error, sentence in ((OSError(errno.ENOSPC, ""), api.DISK_FULL), (PermissionError(errno.EACCES, ""), api.READ_ONLY)):
            with mock.patch.object(program.copies, "start", side_effect=error):
                self.assertEqual(self.run_main(), sentence)

    def test_log_on_a_full_disk_is_lost_and_nothing_else(self):
        file = mock.Mock(**{"write.side_effect": OSError(errno.ENOSPC, ""), "flush.side_effect": OSError(errno.ENOSPC, "")})
        print("text", file=program.Log(file), flush=True)
        file.write.assert_called()

    def test_no_free_port(self):
        with mock.patch.object(program, "start", side_effect=OSError("no free port")):
            self.assertEqual(self.run_main(), program.FAILED)
        self.assertIn("no free port", self.log())

    def test_log_does_not_grow_for_ever(self):
        db.path().with_name("log.txt").write_text("x" * (program.MAX_LOG + 1), encoding="utf-8")
        self.run_main()
        self.assertLess(len(self.log()), 1000)

    def test_window_of_edge_else_the_usual_browser(self):
        url = "http://127.0.0.1:8020/"
        with mock.patch.object(program, "find_edge", return_value="/edge/msedge.exe"), \
                mock.patch.object(program.subprocess, "Popen") as popen, \
                mock.patch.object(program.webbrowser, "open", return_value=True) as usual, \
                mock.patch.object(program.traceback, "print_exc"):
            program.show(url)
            self.assertIn(f"--app={url}", popen.call_args.args[0])
            usual.assert_not_called()
            popen.side_effect = OSError  # Edge was removed
            program.show(url)
            usual.assert_called_once_with(url)
            usual.return_value = False
            self.assertRaises(OSError, program.show, url)
