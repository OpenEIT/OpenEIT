"""
Tests for the Time Series tab's data handling: every value the board sends is
plotted (not only the last line of each refresh), the values are spaced at the
firmware's steady 25 lines a second and carry on from one refresh to the next,
the low-pass filter carries its state across refreshes, and the graph clears.

No board, browser or Dash server is needed. Run from the repository root:

    py -m unittest discover tests
"""
import os
import queue
import sys
import unittest
from datetime import timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from OpenEIT.dashboard.modes import time_series as ts


class FakeController(object):
    """Just what the Time Series tab uses: a data queue and the mode."""

    def __init__(self):
        self.data_queue = queue.Queue()

    def register(self, name, callback):
        pass

    def serial_getmode(self):
        return 'a\n'


class TimeSeriesTests(unittest.TestCase):

    def setUp(self):
        self.controller = FakeController()
        self.gui = ts.Timeseriesgui(self.controller, app=None)

    def send(self, values):
        for v in values:
            self.controller.data_queue.put([v])     # one line, one value

    def test_every_value_is_kept(self):
        self.send([100.0, 101.0, 102.0, 103.0, 104.0])
        self.gui.process_data()
        self.assertEqual(self.gui.y, [100.0, 101.0, 102.0, 103.0, 104.0])
        self.assertEqual(len(self.gui.x), 5)
        self.assertEqual(len(self.gui.y_filtered), 5)
        self.assertTrue(self.controller.data_queue.empty())

    def test_values_are_spaced_at_the_firmware_rate_across_refreshes(self):
        step = timedelta(seconds=1 / ts.SAMPLING_FREQUENCY)
        self.send([1.0, 2.0, 3.0])
        self.gui.process_data()
        self.send([4.0, 5.0])
        self.gui.process_data()
        gaps = [b - a for a, b in zip(self.gui.x, self.gui.x[1:])]
        self.assertEqual(gaps, [step] * 4)

    def test_filter_starts_settled_and_follows(self):
        self.send([500.0] * 10)
        self.gui.process_data()
        for v in self.gui.y_filtered:
            self.assertAlmostEqual(v, 500.0, places=6)
        self.send([600.0] * 200)                    # step: the filter moves to it
        self.gui.process_data()
        self.assertAlmostEqual(self.gui.y_filtered[-1], 600.0, places=3)
        self.assertLess(self.gui.y_filtered[-200], 600.0)

    def test_buffer_is_bounded(self):
        self.send([float(i + 1) for i in range(ts.BUFFER_SIZE + 50)])
        self.gui.process_data()
        self.assertEqual(len(self.gui.y), ts.BUFFER_SIZE)
        self.assertEqual(len(self.gui.x), ts.BUFFER_SIZE)
        self.assertEqual(len(self.gui.y_filtered), ts.BUFFER_SIZE)
        self.assertEqual(self.gui.y[-1], float(ts.BUFFER_SIZE + 50))

    def test_reset_clears_the_graph(self):
        self.send([1.0, 2.0])
        self.gui.process_data()
        self.gui.reset()
        self.assertEqual((self.gui.x, self.gui.y, self.gui.y_filtered), ([], [], []))
        self.send([7.0])
        self.gui.process_data()
        self.assertEqual(self.gui.y, [7.0])
        self.assertAlmostEqual(self.gui.y_filtered[0], 7.0)

    def test_empty_queue_changes_nothing(self):
        self.gui.process_data()
        self.assertEqual(self.gui.y, [])


if __name__ == '__main__':
    unittest.main()
