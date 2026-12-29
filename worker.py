"""Runs the public bot and the channel reader side by side. A crash of one never stops the other."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from dotenv import load_dotenv

HERE = Path(__file__).parent
STABLE = 300                   # a process that ran this long was healthy: the next wait starts short again


class Child:
    def __init__(self, name, args, first_wait, longest_wait, delay=0):
        self.name, self.args = name, args
        self.first_wait, self.longest_wait = first_wait, longest_wait
        self.wait, self.process, self.started = first_wait, None, 0
        self.start_at = time.monotonic() + delay

    def tick(self):
        now = time.monotonic()
        if self.process is None:
            if now >= self.start_at:
                self.process, self.started = subprocess.Popen([sys.executable, "-u", *self.args], cwd=HERE), now
            return
        code = self.process.poll()
        if code is None:
            return
        if now - self.started >= STABLE:
            self.wait = self.first_wait
        reason = "killed, probably out of memory" if code in (-9, 137) else f"code {code}"
        print(f"{self.name} stopped ({reason}), starting again in {self.wait}s", flush=True)
        self.process, self.start_at = None, now + self.wait
        self.wait = min(self.wait * 2, self.longest_wait)


def main():
    load_dotenv(HERE / ".env")
    if not os.getenv("BOT_TOKEN"):
        raise SystemExit("Set BOT_TOKEN before starting worker.py. Use main.py watch for the reader alone.")
    os.umask(0o077)
    os.environ.setdefault("MALLOC_ARENA_MAX", "2")       # less memory lost to fragmentation
    Path(os.getenv("DATA_DIR") or HERE).mkdir(parents=True, exist_ok=True)
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # The bot answers people, so it starts first. The reader is heavier and follows once the bot is up.
    children = [Child("BOT", ["bot.py"], 2, 60), Child("READER", ["main.py", "watch"], 10, 300, delay=5)]
    try:
        while not stopping:
            for child in children:
                child.tick()
            time.sleep(0.5)
        return 0
    finally:
        running = [child.process for child in children if child.process and child.process.poll() is None]
        for process in running:
            process.terminate()
        deadline = time.monotonic() + 9
        for process in running:
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
