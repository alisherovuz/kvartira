"""Run the existing reader and public bot together on the same persistent disk."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from dotenv import load_dotenv

HERE = Path(__file__).parent


def main():
    load_dotenv(HERE / ".env")
    if not os.getenv("BOT_TOKEN"):
        raise SystemExit("Set BOT_TOKEN before starting worker.py. Use main.py watch for the reader alone.")
    os.umask(0o077)
    Path(os.getenv("DATA_DIR") or HERE).mkdir(parents=True, exist_ok=True)
    children = []
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        for args in (["main.py", "watch"], ["bot.py"]):
            children.append(subprocess.Popen([sys.executable, "-u", *args], cwd=HERE))
        while not stopping:
            if any(child.poll() is not None for child in children):
                print("A worker stopped. Stopping both so the host can restart the service.", flush=True)
                return 1
            time.sleep(0.5)
        return 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        deadline = time.monotonic() + 10
        for child in children:
            try:
                child.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    raise SystemExit(main())
