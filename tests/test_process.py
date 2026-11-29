"""Real-process tests: on the Windows CI runner these exercise the ctypes path."""
import os
import subprocess
import sys
import time
import unittest

from grovegrab._process import pid_alive, terminate_pid


class TestProcessHelpers(unittest.TestCase):
    def test_current_process_is_alive(self):
        self.assertTrue(pid_alive(os.getpid()))

    def test_invalid_pids(self):
        for pid in (None, 0, -1, "123"):
            self.assertFalse(pid_alive(pid))
        self.assertFalse(terminate_pid(None))

    def test_terminate_running_process(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertTrue(pid_alive(proc.pid))
            self.assertTrue(terminate_pid(proc.pid))
            proc.wait(timeout=10)
            deadline = time.time() + 5
            while pid_alive(proc.pid) and time.time() < deadline:
                time.sleep(0.05)
            self.assertFalse(pid_alive(proc.pid))
        finally:
            if proc.poll() is None:
                proc.kill()

    def test_exited_process_is_not_alive(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=10)
        self.assertFalse(pid_alive(proc.pid))
        self.assertFalse(terminate_pid(proc.pid))


if __name__ == "__main__":
    unittest.main()
