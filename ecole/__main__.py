"""Start the program: uv run python -m ecole"""
import http.client
import json
import os
import subprocess
import sys
import threading
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path

from ecole import api, copies, db, update
from ecole.pdf import find_edge
from ecole.server import HOST, Server, identity

PORTS = range(8020, 8040)
MAX_LOG = 1_000_000  # bytes
FAILED = ("تعذر فتح البرنامج.\nالحل: أعد تشغيل الحاسوب، ثم افتح البرنامج من جديد.\n"
          "إذا تكرر ذلك، أرسل الملف log.txt الموجود في المجلد data إلى من أعطاك البرنامج.")
NEWER = ("معلومات المدرسة محفوظة بنسخة أحدث من هذا البرنامج.\n"
         "الحل: افتح النسخة الأحدث، أو ضعها في مكان هذه النسخة.")


def is_ours(port):
    """Whether this program already runs on the port, with the same data."""
    try:
        con = http.client.HTTPConnection(HOST, port, timeout=3)
        con.request("GET", "/api/ping")
        return json.loads(con.getresponse().read()) == identity()
    except (OSError, ValueError, http.client.HTTPException):
        return False


def start(ports=PORTS):
    """Return (port, server). The server is None when the program already runs there."""
    # shortcut: a first program on 8021 is not found if 8020 became free since; remember its port if that ever happens.
    for port in ports:
        try:
            return port, Server(port)
        except OSError:
            if is_ours(port):
                return port, None
    raise OSError(f"no free port in {ports}")


class Log:
    """A file that may fail: a full disk must not stop the program because of what it writes about itself."""

    def __init__(self, file):
        self.file = file

    def __getattr__(self, name):
        return getattr(self.file, name)

    def write(self, text):
        try:
            self.file.write(text)
        except OSError:
            pass
        return len(text)

    def flush(self):
        try:
            self.file.flush()
        except OSError:
            pass


def open_log():
    """pythonw.exe has no window: what the program would print there goes to data/log.txt."""
    if sys.stderr is None:
        file = db.path().with_name("log.txt")
        file.parent.mkdir(parents=True, exist_ok=True)
        full = file.exists() and file.stat().st_size > MAX_LOG
        sys.stdout = sys.stderr = Log(open(file, "w" if full else "a", encoding="utf-8", buffering=1))
        print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} start")


def show(url):
    """Open the page: in a window of its own when Edge is there, else in the usual browser."""
    edge = find_edge()
    if edge:
        try:
            # Its own folder: Edge stays open, and Windows does not let anyone rename the folder it was started in.
            subprocess.Popen([edge, f"--app={url}", "--start-maximized"], cwd=Path(edge).parent)
            return
        except OSError:
            traceback.print_exc()
    if not webbrowser.open(url):
        raise OSError("no browser opened the page")


def tell(message):
    """The page cannot show it, because the program did not start."""
    if os.name == "nt":
        import ctypes
        # Error sign, in front of the other windows, to the right, right to left.
        ctypes.windll.user32.MessageBoxW(None, message, "التوقيت الأسبوعي", 0x10 | 0x10000 | 0x80000 | 0x100000)
    else:
        print(message, file=sys.stderr)


def main():
    try:
        open_log()
        try:
            copies.start()  # what is wrong with the file must be said now, not on the first page
        except db.Broken:
            traceback.print_exc()  # the first page leads to the copies, see app.js
        port, server = start()
        if server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            update.start()  # in its own thread: nothing waits for the internet
        show(f"http://{HOST}:{port}/")
    except Exception as error:
        traceback.print_exc()
        tell(NEWER if isinstance(error, db.Newer) else api.NOT_WRITTEN.get(db.not_written(error), FAILED))
        return 1
    if server:
        server.wait_until_unused()
    return 0


if __name__ == "__main__":
    sys.exit(main())
