"""Supervisor process tests without launching Telegram workers."""
import unittest
from unittest.mock import MagicMock, patch
import worker


class WorkerTests(unittest.TestCase):
    def test_missing_token_does_not_start_children(self):
        with patch.dict('os.environ', {'BOT_TOKEN': ''}), patch('worker.load_dotenv'), patch('worker.subprocess.Popen') as spawn:
            with self.assertRaises(SystemExit):
                worker.main()
            spawn.assert_not_called()

    def test_child_exit_terminates_remaining_process(self):
        reader = MagicMock()
        reader.poll.return_value = None
        bot = MagicMock()
        bot.poll.return_value = 1
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), patch('worker.load_dotenv'), \
             patch('worker.os.umask'), patch('worker.signal.signal'), \
             patch('worker.subprocess.Popen', side_effect=[reader, bot]) as spawn:
            self.assertEqual(worker.main(), 1)
            self.assertEqual(spawn.call_count, 2)
        reader.terminate.assert_called_once()
        bot.terminate.assert_not_called()
        reader.wait.assert_called_once()

    def test_spawn_failure_cleans_up_first_process(self):
        reader = MagicMock()
        reader.poll.return_value = None
        with patch.dict('os.environ', {'BOT_TOKEN': 'test'}), patch('worker.load_dotenv'), \
             patch('worker.os.umask'), patch('worker.signal.signal'), \
             patch('worker.subprocess.Popen', side_effect=[reader, OSError('spawn failed')]):
            with self.assertRaises(OSError):
                worker.main()
        reader.terminate.assert_called_once()
        reader.wait.assert_called_once()


if __name__ == '__main__':
    unittest.main()
