"""A stand-in for ``python -m fabricgym``: prints its argv as JSON, then acts on FAKE_* variables.

FAKE_MODE: ``exit`` (default) exits with FAKE_EXIT; ``sleep`` blocks until FAKE_GATE exists;
``stdin`` reads stdin to EOF and prints what it got; ``json`` prints FAKE_STDOUT as is, or,
when FAKE_STDOUT_BY (a JSON object ``{token: text}``) has a key that is one of the arguments, the
text of the first such key: one setting answers a preview's ``--print`` and the out-of-date
check's ``build-status`` differently. With FAKE_OTHERWISE set (a mode: ``exit``, ``sleep``), an
argv that matches no FAKE_STDOUT_BY key is not answered with FAKE_STDOUT but runs in that
mode: ``lab status`` is answered while the smoke run it offers prints its argv.
FAKE_OTHERWISE_EXIT is the exit code of that mode. FAKE_LOG, a file name, gets one JSON line of the argv per invocation.
"""

import json
import os
import sys
import time
from pathlib import Path

mode = os.environ.get("FAKE_MODE", "exit")
if os.environ.get("FAKE_LOG"):
    with open(os.environ["FAKE_LOG"], "a") as log:
        log.write(json.dumps(sys.argv[1:]) + "\n")
pidfile = os.environ.get("FAKE_PIDFILE")
if pidfile:
    Path(pidfile).write_text(str(os.getpid()))
if os.environ.get("FAKE_GRANDCHILD"):
    import subprocess

    grand = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    Path(os.environ["FAKE_GRANDCHILD"]).write_text(str(grand.pid))
exit_code = os.environ.get("FAKE_EXIT", "0")
if mode == "json":
    by = json.loads(os.environ.get("FAKE_STDOUT_BY", "{}"))
    chosen = next((by[k] for k in by if k in sys.argv[1:]), None)
    if chosen is None and os.environ.get("FAKE_OTHERWISE"):
        mode = os.environ["FAKE_OTHERWISE"]
        exit_code = os.environ.get("FAKE_OTHERWISE_EXIT", exit_code)
if mode == "json":
    sys.stdout.write(chosen if chosen is not None else os.environ.get("FAKE_STDOUT", ""))
    sys.stdout.flush()
    if os.environ.get("FAKE_HANG"):
        time.sleep(600)
    sys.exit(int(exit_code))
print(json.dumps(sys.argv[1:]), flush=True)
if mode == "sleep":
    gate = Path(os.environ["FAKE_GATE"])
    while not gate.exists():
        time.sleep(0.02)
elif mode == "stdin":
    print("stdin:" + json.dumps(sys.stdin.read()), flush=True)
elif mode == "hang":
    time.sleep(600)
sys.exit(int(exit_code))
