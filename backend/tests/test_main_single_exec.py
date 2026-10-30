"""`python main.py` must run main.py once: uvicorn's "main:app" re-imports it unless the
__main__ block registers the running module as `main`. Real run in a subprocess (uvicorn.run stubbed)."""
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

SCRIPT = """
import runpy, sys, uvicorn
calls = []
uvicorn.run = lambda target, **kw: calls.append((target, kw))
g = runpy.run_path("main.py", run_name="__main__")  # what `python main.py` does
import main  # what uvicorn.run("main:app") would do
assert calls and calls[0][0] == "main:app", calls
assert main.app is g["app"], "main.py executed twice: two FastAPI apps"
print("OK")
"""


def test_main_py_executes_once():
    out = subprocess.run(
        [sys.executable, "-c", SCRIPT], cwd=BACKEND, capture_output=True, text=True, timeout=300
    )
    assert out.returncode == 0 and out.stdout.strip().endswith("OK"), out.stderr[-2000:]
