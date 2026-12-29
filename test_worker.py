"""Supervisor tests without launching Telegram workers."""
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch
import worker


class WorkerTests(unittest.TestCase):
    def test_missing_token_does_not_start_children(self):
        with patch.dict('os.environ', {'BOT_TOKEN': ''}), patch('worker.load_dotenv'), patch('worker.subprocess.Popen') as spawn:
            with self.assertRaises(SystemExit):
                worker.main()
            spawn.assert_not_called()

    def test_crash_restarts_with_growing_wait_and_resets_when_stable(self):
        with patch('worker.time.monotonic') as clock, patch('worker.subprocess.Popen') as spawn:
            spawn.return_value = MagicMock(**{'poll.return_value': 1})
            clock.return_value = 0
            child = worker.Child('X', ['x.py'], 2, 5)
            for now, wait in ((0, 4), (10, 5), (20, 5)):
                clock.return_value = now
                child.tick()                  # start
                child.tick()                  # seen dead
                self.assertEqual(child.wait, wait)
            clock.return_value = 30
            child.tick()
            clock.return_value = 30 + worker.STABLE
            child.tick()
            self.assertEqual(child.start_at, 30 + worker.STABLE + 2)

    def test_reader_crash_leaves_bot_running(self):
        bot, reader = MagicMock(**{'poll.return_value': None}), MagicMock(**{'poll.return_value': 1})
        ticks = iter(range(0, 1000, 6))
        handlers = {}
        naps = []

        def nap(_):
            naps.append(1)
            if len(naps) == 4:
                handlers[worker.signal.SIGTERM](None, None)
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), patch('worker.load_dotenv'), patch('worker.os.umask'), \
             patch('worker.signal.signal', side_effect=lambda s, f: handlers.update({s: f})), \
             patch('worker.time.sleep', nap), patch('worker.time.monotonic', lambda: next(ticks)), \
             patch('worker.subprocess.Popen', side_effect=lambda args, **k: bot if 'bot.py' in args else reader) as spawn:
            self.assertEqual(worker.main(), 0)
        self.assertEqual(sum('bot.py' in c.args[0] for c in spawn.call_args_list), 1)
        bot.terminate.assert_called_once()

    def test_bot_never_loads_telethon(self):
        code = "import sys, bot; sys.exit('telethon' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, '-c', code]).returncode, 0)


if __name__ == '__main__':
    unittest.main()
