"""
Cross-platform file helpers.
"""
import os
import sys
import time

# On Windows a file that another process has open (``grovegrab logs -f`` in a
# second terminal, an antivirus scan, a backup or indexing tool) cannot be
# replaced: os.replace raises PermissionError until the handle is closed.
# Those handles are short-lived, so retry for up to about a second.
_RETRY_DELAYS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.4)


def replace_file(src, dst) -> None:
    """Atomically move ``src`` over ``dst``, retrying briefly on Windows."""
    if sys.platform != "win32":
        os.replace(src, dst)
        return
    for delay in _RETRY_DELAYS:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(src, dst)
