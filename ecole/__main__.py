"""Start the program: uv run python -m ecole"""
import http.client
import json
import threading
import webbrowser

from ecole.server import HOST, Server, identity

PORTS = range(8020, 8040)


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


def main():
    port, server = start()
    if server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    webbrowser.open(f"http://{HOST}:{port}/")
    if server:
        server.wait_until_unused()


if __name__ == "__main__":
    main()
