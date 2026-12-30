"""Is there a newer version on GitHub? One question a day; its answer is kept in data/update.json."""
import json
import re
import threading
import time
import tomllib
import urllib.request
from pathlib import Path

from ecole import api, db

REPOSITORY = "LakhdariAnis/gestion-ecole"
URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
# The only links that the page may open.
DOWNLOAD = re.compile(rf"https://github\.com/{REPOSITORY}/releases/download/[\w.-]+/gestion-ecole\.zip")
DAY = 86400
WEEK = 7 * DAY
WAIT = 5  # seconds for the whole question
MAX_ANSWER = 1_000_000  # bytes

_lock = threading.Lock()  # around every change of the file
_thread = None


def version():
    """The version of this program."""
    here = Path(__file__).resolve().parent
    try:
        return (here / "version.txt").read_text(encoding="utf-8").strip()  # written by tools/build_windows.py
    except FileNotFoundError:
        return tomllib.loads((here.parent / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def numbers(text):
    """"v0.10.0" as (0, 10, 0), or None."""
    found = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", text)
    return found and tuple(map(int, found.groups()))


def _file():
    return db.path().with_name("update.json")


def _read():
    try:
        state = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write(**changes):
    try:
        _file().write_text(json.dumps({**_read(), **changes}), encoding="utf-8")
    except OSError:
        pass  # a full or locked disk: then it asks again at the next start


def _release(data):
    """The version and the zip of GitHub's answer. Raises when the answer makes no sense."""
    link = next(asset["browser_download_url"] for asset in data["assets"] if asset["name"] == "gestion-ecole.zip")
    return {"version": ".".join(map(str, numbers(data["tag_name"]))), "url": link}


def _ask():
    """The release, or None. Nothing of the school is sent, and nobody logs in."""
    found = []

    def fetch():
        try:
            request = urllib.request.Request(URL, headers={"User-Agent": "update-check"})
            with urllib.request.urlopen(request, timeout=WAIT) as answer:
                found.append(_release(json.loads(answer.read(MAX_ANSWER))))
        except Exception:
            pass  # no internet, a limit of GitHub, nonsense: there is nothing to tell him

    # In a thread of its own: the timeout of urllib is for each wait, not for the name lookup or an answer in drops.
    thread = threading.Thread(target=fetch, daemon=True)
    thread.start()
    thread.join(WAIT)
    return found[0] if found else None


def check():
    """Ask GitHub, if the last question is a day old."""
    now = time.time()
    with _lock:
        asked = _read().get("asked")
        if isinstance(asked, (int, float)) and 0 <= now - asked < DAY:  # a clock that went back: ask
            return
        _write(asked=now, release=None)
    release = _ask()
    if release:
        with _lock:
            _write(release=release)


def start():
    global _thread
    _thread = threading.Thread(target=check, daemon=True)
    _thread.start()


def page():
    """For the home page: the version of now, the newer one if there is one, and whether the question still runs."""
    asking = bool(_thread and _thread.is_alive())
    state, now, new = _read(), version(), None
    try:
        release, later = state["release"], state.get("later")
        hidden = (later and later["version"] == release["version"]
                  and 0 < later["until"] - time.time() <= WEEK)
        if not hidden and numbers(release["version"]) > numbers(now) and DOWNLOAD.fullmatch(release["url"]):
            new = {"version": release["version"], "url": release["url"]}
    except (KeyError, TypeError):
        pass  # nothing known, or a file that somebody changed
    return {"version": now, "new": new, "asking": asking}


def answer(method, parts):
    if (method, parts) == ("GET", []):
        return page()
    if (method, parts) == ("POST", ["later"]):
        with _lock:
            release = _read().get("release")
            if isinstance(release, dict):
                _write(later={"version": release.get("version"), "until": time.time() + WEEK})
        return page()
    raise api.Refused(404, api.UNKNOWN)
