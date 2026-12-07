"""
Tests for recognising a board with the original firmware (from before 2.0.0,
the gcc port): it sends data but never a status line, so the Control tab can
ask for a firmware update.

No board, browser or Dash server is needed. Run from the repository root:

    py -m unittest discover tests
"""
import os
import queue
import sys
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from OpenEIT.backend.serialhandler import SerialHandler


class OldFirmwareTests(unittest.TestCase):

    def setUp(self):
        self.h = SerialHandler(queue.Queue())
        self.h._reader_thread = object()            # as if connected
        self.h._connect_time = time.time() - 5      # 5 s ago
        self.h.setmode('d\n')

    def test_data_without_status_is_old_firmware(self):
        self.h.handle_status_or_data('    2181.7500 ')
        self.assertTrue(self.h.old_firmware())

    def test_status_line_is_current_firmware(self):
        self.h.handle_status_or_data('#OpenEIT fw=2.15.0 git=b14c8bf mode=d n=192')
        self.h.handle_status_or_data('magnitudes: 1.0,2.0')
        self.assertFalse(self.h.old_firmware())

    def test_no_lines_is_not_old_firmware(self):
        # nothing received: a board that is off or still starting
        self.assertFalse(self.h.old_firmware())

    def test_not_decided_straight_after_connecting(self):
        self.h._connect_time = time.time()
        self.h.handle_status_or_data('    2181.7500 ')
        self.assertFalse(self.h.old_firmware())

    def test_not_connected_is_not_old_firmware(self):
        self.h.handle_status_or_data('    2181.7500 ')
        self.h._reader_thread = None
        self.assertFalse(self.h.old_firmware())


if __name__ == '__main__':
    unittest.main()
