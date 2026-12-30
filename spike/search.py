"""How the search of ecole/solve.py goes on for a long time: a line for each better timetable, and the memory each minute.

uv run python spike/search.py --seconds 60        the search with a fixed end
uv run python spike/search.py --quiet 600 --stop 1200    until nothing better comes for 600 s, killed after 1200 s
uv run python spike/search.py --quiet 600 --on --stop 7200    the same turns, but it goes on when nothing better comes
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

parser = argparse.ArgumentParser()
parser.add_argument("--seconds")
parser.add_argument("--quiet")
parser.add_argument("--on", action="store_true")
parser.add_argument("--stop", type=float, default=7200)
parser.add_argument("--seed", default="1")
parser.add_argument("--threads", default="2")
args = parser.parse_args()

with tempfile.TemporaryDirectory() as folder:
    os.environ["ECOLE_DATA"] = folder
    from ecole import assign, db
    with closing(db.connect()) as con:
        assign.assign(con, save=True)  # the starting school, with invented teachers
    limit = ["--quiet", args.quiet] if args.quiet else ["--seconds", args.seconds or "60"]
    # --on: the turns between rules and days stay as long as with --quiet, only the two ends are taken away: the one of
    # the whole search, and the one of its last turn, which is as long as --quiet and not half of it.
    program = ["-c", """if True:
        import sys
        from ecole import solve
        turn = solve.Run.search
        solve.Run.left = lambda run: 86400
        solve.Run.search = lambda run, m, seconds, *more, **options: turn(run, m, 86400 if seconds == run.quiet else seconds, *more, **options)
        sys.exit(solve.main())"""]
    run = subprocess.Popen([sys.executable, *(program if args.on else ["-m", "ecole.solve"]), "--threads", args.threads, "--seed", args.seed, *limit],
                           stdout=subprocess.PIPE, encoding="utf-8", cwd=ROOT)
    began = time.monotonic()

    def memory():
        """On Linux only: the memory of the solver, in MB."""
        while run.poll() is None:
            try:
                status = Path(f"/proc/{run.pid}/status").read_text()
                used = next(int(line.split()[1]) // 1024 for line in status.splitlines() if line.startswith("VmRSS"))
                print(f"memory {time.monotonic() - began:.0f} s: {used} MB", flush=True)
            except (OSError, StopIteration):
                return
            time.sleep(60)

    threading.Thread(target=memory, daemon=True).start()
    stop = threading.Timer(args.stop, run.kill)
    stop.start()
    for line in run.stdout:
        event = json.loads(line)
        event.pop("sessions", None)
        print(event, flush=True)
    run.wait()
    stop.cancel()
