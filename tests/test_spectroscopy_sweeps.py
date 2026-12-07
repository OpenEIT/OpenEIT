"""
Tests for the Spectroscopy tab's sweep handling: each sweep is shown once,
complete, as soon as its last frequency arrives (before, every refresh showed
whatever had arrived, half the newest sweep and half the one before).

No board, browser or Dash server is needed. Run from the repository root:

    py -m unittest discover tests
"""
import os
import queue
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from OpenEIT.dashboard.modes import spectroscopy


class FakeController(object):
    """Just what the Spectroscopy tab's data handling uses."""

    def __init__(self):
        self.data_queue = queue.Queue()

    def register(self, name, callback):
        pass

    def serial_getmode(self):
        return 'b\n'


class SweepTests(unittest.TestCase):

    def setUp(self):
        self.controller = FakeController()
        self.gui = spectroscopy.BISgui(self.controller, app=None)
        self.freqs = list(self.gui.freqs)

    def send(self, freqs, value):
        for f in freqs:
            self.controller.data_queue.put([float(f), value])

    def test_half_a_sweep_is_not_shown(self):
        self.send(self.freqs[:7], 5.0)
        self.assertFalse(self.gui.process_data())
        self.assertEqual(self.gui.sweep_version, 0)
        self.assertEqual(self.gui.data_dict[self.freqs[0]], 0)

    def test_a_sweep_is_shown_whole_at_its_last_frequency(self):
        self.send(self.freqs[:7], 5.0)
        self.gui.process_data()
        self.send(self.freqs[7:], 5.0)
        self.assertTrue(self.gui.process_data())
        self.assertEqual(self.gui.sweep_version, 1)
        self.assertTrue(all(self.gui.data_dict[f] == 5.0 for f in self.freqs))

    def test_the_next_sweep_replaces_it_only_when_complete(self):
        self.send(self.freqs, 5.0)
        self.gui.process_data()
        self.send(self.freqs[:7], 9.0)
        self.assertFalse(self.gui.process_data())
        self.assertTrue(all(self.gui.data_dict[f] == 5.0 for f in self.freqs))
        self.send(self.freqs[7:], 9.0)
        self.assertTrue(self.gui.process_data())
        self.assertTrue(all(self.gui.data_dict[f] == 9.0 for f in self.freqs))

    def test_a_sweep_joined_halfway_is_shown_when_the_next_one_starts(self):
        self.send(self.freqs[10:13], 3.0)      # tab opened mid-sweep, top value lost
        self.assertFalse(self.gui.process_data())
        self.send(self.freqs[:2], 4.0)         # the next sweep begins
        self.assertTrue(self.gui.process_data())
        self.assertEqual(self.gui.data_dict[self.freqs[11]], 3.0)

    def test_only_frequencies_the_board_sends_are_plotted(self):
        old = [f if f != 65000 else 60000 for f in self.freqs]   # original firmware
        self.send(old, 5.0)
        self.assertTrue(self.gui.process_data())
        self.assertIn(60000, self.gui.data_dict)
        self.assertNotIn(65000, self.gui.data_dict)
        self.assertEqual(sorted(self.gui.data_dict), sorted(old))

    def test_values_that_are_not_spectroscopy_are_skipped(self):
        self.controller.data_queue.put([1.0, 2.0, 3.0])
        self.controller.data_queue.put(None)
        self.send(self.freqs, 5.0)
        self.assertTrue(self.gui.process_data())


if __name__ == '__main__':
    unittest.main()
