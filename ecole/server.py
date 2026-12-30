"""The web server: the pages of ecole/web/ and the data under /api/, for this computer only."""
import json
import os
import socketserver
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from ecole import absent, api, busy, compare, copies, db, excel, exchange, hours, links, moves, pdf, saved, settings, sheets, stages, teachers_file, times, update
from ecole.generate import Generator

HOST = "127.0.0.1"
WEB = Path(__file__).resolve().parent / "web"
# Not from mimetypes: on Windows it reads the registry, where .js is often wrong.
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".webp": "image/webp"}
OLD = {"rules.html": "/hours.html#rules", "sets.html": "/hours.html#rules"}  # pages of before version 0.6.0
MAX_BODY = 1_000_000
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BROKEN = "حدث خلل غير متوقع. أغلق البرنامج وافتحه من جديد."


def identity():
    """What this program answers to a second start, which must be of the same school."""
    return {"data": str(db.path().resolve())}


class Server(ThreadingHTTPServer):
    # On Windows this option lets two programs share one port.
    allow_reuse_address = os.name != "nt"
    idle = 0  # seconds without a call
    def __init__(self, port):
        self.generator = Generator()
        super().__init__((HOST, port), Handler)

    def server_bind(self):
        # Without the name lookup of HTTPServer, which can take seconds on a PC without internet.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def wait_until_unused(self, limit=180, step=5):
        """Come back when no page has called for `limit` seconds and no solver runs."""
        while self.idle < limit:
            # Counted in steps, not read from a clock: the sleep of the PC must not count.
            time.sleep(step)
            self.idle += step
            if self.generator.running():
                self.idle = 0


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.idle = 0
        # Another name for this address is a website that tries to read the data through the browser.
        if self.headers.get("Host") not in [f"{name}:{self.server.server_port}" for name in (HOST, "localhost")]:
            return self.reply(403, {"error": api.UNKNOWN})
        parts = [unquote(part) for part in urlsplit(self.path).path.split("/")[1:]]
        if parts[0] == "api":
            return self.reply(*self.data(parts[1:]))
        files = {file.name: file for file in WEB.iterdir()}
        file = files.get("/".join(parts) or "index.html")
        if self.command == "GET" and file:
            return self.reply(200, file.read_bytes(), TYPES[file.suffix])
        self.send_response(302)  # an old or mistyped address leads home
        self.send_header("Location", OLD.get("/".join(parts), "/"))
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_PUT = do_DELETE = do_GET

    def data(self, parts):
        try:
            if parts == ["ping"]:
                return 200, identity()
            if (self.command, parts) == ("POST", ["teachers-file", "read"]):
                choice = {key: value for key, value in parse_qsl(urlsplit(self.path).query)
                          if key in ("sheet", "names", "kind")}
                return 200, teachers_file.preview(self.file(teachers_file), choice)
            if (self.command, parts) == ("GET", ["teachers-file", "model"]):
                return 200, teachers_file.model(), EXCEL, teachers_file.MODEL_NAME
            sure = urlsplit(self.path).query == "sure=1"
            if parts[0] == "copies":
                if self.command == "POST" and self.server.generator.running():
                    raise api.Refused(409, settings.BUSY)
                if (self.command, parts) == ("GET", ["copies", "file"]):
                    return 200, copies.save_elsewhere(), "application/octet-stream", copies.file_name()
                if (self.command, parts) == ("POST", ["copies", "open"]):
                    return 200, copies.open_file(self.file(copies), sure)
                return 200, copies.answer(self.command, parts[1:], self.body() if self.command == "POST" else None, sure)
            body = self.body() if self.command in ("POST", "PUT") else None
            if parts[0] == "update":
                return 200, update.answer(self.command, parts[1:])
            if parts[0] == "distribution":
                return 200, links.answer(self.command, parts[1:], body)
            if self.command == "GET" and parts[0] == "absent":
                return 200, absent.answer(parts[1:])
            if (self.command, parts) == ("GET", ["sheets"]):
                return 200, compare.page()
            if (self.command, parts) == ("POST", ["pdf"]):
                made = pdf.answer(body, f"http://{HOST}:{self.server.server_port}")
                return (200, made, "application/pdf") if isinstance(made, bytes) else (200, made)
            if (self.command, parts) == ("POST", ["excel"]):
                return 200, excel.answer(body), EXCEL
            if (self.command, parts) == ("POST", ["teachers-file", "save"]):
                return 200, teachers_file.save(body)
            if parts[0] == "busy-times":
                return 200, busy.answer(self.command, parts[1:], body)
            if parts[0] in ("home", "stages"):
                return 200, stages.answer(self.command, parts, body)
            if parts[0] == "hours":
                return 200, hours.answer(self.command, parts[1:], body, sure)
            if parts[0] == "times":
                return 200, times.answer(self.command, parts[1:], body, sure)
            if parts[0] == "settings":
                if parts[1:] == ["season"] and self.server.generator.running():
                    raise api.Refused(409, settings.BUSY)
                return 200, settings.answer(self.command, parts[1:], body, sure)
            if parts[0] == "moves":
                if self.command == "POST" and self.server.generator.running():
                    raise api.Refused(409, settings.BUSY)
                return 200, moves.answer(self.command, parts[1:], body, sure)
            if parts[0] == "saved":
                if parts[2:] == ["open"] and self.server.generator.running():
                    raise api.Refused(409, settings.BUSY)
                return 200, saved.answer(self.command, parts[1:], body, sure)
            if parts[0] == "exchange":
                if (self.command == "POST" and parts[1:] not in (["look"], ["enough"], ["cancel"])
                        and self.server.generator.running()):
                    raise api.Refused(409, settings.BUSY)
                return 200, exchange.answer(self.command, parts[1:], body, self.server.generator)
            if (self.command, parts) == ("GET", ["generate", "best"]):
                return 200, sheets.best(self.server.generator)
            if parts[0] == "generate":
                return 200, self.server.generator.answer(self.command, parts[1:], body, sure)
            return 200, api.answer(self.command, parts, body, sure)
        except api.Refused as refused:
            return refused.status, {refused.key: str(refused)}
        except db.Broken:
            traceback.print_exc()
            return 503, {"broken": True, "error": BROKEN}  # app.js goes to the page of the copies
        except Exception as error:
            traceback.print_exc()
            why = db.not_written(error)
            return (507, {"error": api.NOT_WRITTEN[why]}) if why else (500, {"error": BROKEN})

    def body(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= MAX_BODY:
                raise ValueError(length)
            raw = self.rfile.read(length)
            # Other types can be sent by any website without the browser asking first.
            if self.headers.get_content_type() != "application/json":
                raise ValueError(self.headers.get_content_type())
            return json.loads(raw)
        except ValueError as error:
            raise api.Refused(400, api.INCOMPLETE) from error

    def file(self, wanted):
        """The bytes of a file. wanted: the module that reads it, with MAX_FILE, TOO_BIG and WRONG_FILE."""
        length = self.headers.get("Content-Length", "")
        # As in body(): a type that no website can send without the browser asking first.
        if not length.isdecimal() or length == "0" or self.headers.get_content_type() != "application/octet-stream":
            raise api.Refused(400, wanted.WRONG_FILE)
        if int(length) > wanted.MAX_FILE:
            raise api.Refused(413, wanted.TOO_BIG)
        return self.rfile.read(int(length))

    def reply(self, status, content, kind="application/json", download=None):
        if not isinstance(content, bytes):
            content = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(download)}")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args):
        """No line per call: on Windows the program has no window to write to."""
