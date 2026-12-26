"""حفظ PDF: Edge (on Linux Chromium) opens the page of the sheets without a window and makes the file."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from ecole import api

EDGE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe"
LIMIT = 60  # seconds
LISTS = ("groups", "teachers", "office")
RANGES = ("one", "level", "shared", "all")
SINCE = re.compile(r"since[0-9]{1,9}")  # the sheets that changed since this saved table
BUSY = "يتم الآن إعداد ملف آخر. انتظر قليلا ثم اضغط من جديد."

_one = threading.Lock()


def find_edge():
    if os.name != "nt":
        return None
    import winreg
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            return winreg.QueryValue(root, EDGE).strip('"')
        except OSError:
            pass
    for folder in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        file = Path(os.environ.get(folder, ""), "Microsoft", "Edge", "Application", "msedge.exe")
        if file.is_file():
            return str(file)
    return None


def find_browser():
    return find_edge() or shutil.which("chromium") or shutil.which("chromium-browser")


def answer(body, address):
    """The bytes of the PDF, or {"made": False} when it cannot be made: the page then opens the print window.

    body: {list, at, range}, see sheets.js. address: of this server.
    """
    name, at, of = (body.get(key) for key in ("list", "at", "range")) if isinstance(body, dict) else (None,) * 3
    if name not in LISTS or not (of in RANGES or SINCE.fullmatch(str(of))) or type(at) is not int or not 0 <= at < 10_000:
        raise api.Refused(400, api.INCOMPLETE)
    if not _one.acquire(blocking=False):
        raise api.Refused(409, BUSY)
    try:
        return _make(f"{address}/sheets.html#{name}-{at}-{of}") or {"made": False}
    finally:
        _one.release()


def _make(url):
    """None without a browser, or when it made no file."""
    browser = find_browser()
    if not browser:
        return None
    # Its own profile: the browser of the director is never touched, and may stay open.
    folder = Path(tempfile.mkdtemp(prefix="ecole-pdf-"))
    file = folder / "sheets.pdf"
    try:
        subprocess.run([
            browser, "--headless", f"--user-data-dir={folder / 'profile'}", f"--print-to-pdf={file}",
            "--no-pdf-header-footer", "--print-to-pdf-no-header",  # the new and the old name
            "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
            "--disable-background-networking", "--disable-gpu", url,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=Path(browser).parent, timeout=LIMIT)
        made = file.read_bytes()
        return made if made.startswith(b"%PDF-") and b"%%EOF" in made[-32:] else None
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"no PDF: {error!r}")
        return None
    finally:
        _remove(folder)


def _remove(folder):
    """On Windows the files of a browser that has just ended are still in use for a moment."""
    for _ in range(20):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.25)
