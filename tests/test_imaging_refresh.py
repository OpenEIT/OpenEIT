"""
Tests for the Imaging tab's refresh: each refresh shows the newest
reconstructed image and drops older ones still queued, so the picture keeps up
when the board sends frames faster than the tab refreshes (before, it took one
image per refresh and fell further and further behind the data).

No board, browser or Dash server is needed. Run from the repository root:

    py -m unittest discover tests
"""
import os
import queue
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from OpenEIT.dashboard.modes import imaging


class FakeController(object):
    """Just what the Imaging tab's data handling uses."""

    def __init__(self):
        self.image_queue = queue.Queue()
        self.n_el = 16
        self.algorithm = 'jac'

    def register(self, name, callback):
        pass

    def serial_getmode(self):
        return 'd\n'


class ImagingRefreshTests(unittest.TestCase):

    def setUp(self):
        self.controller = FakeController()
        self.gui = imaging.Tomogui(self.controller, app=None)

    def test_shows_the_newest_image_and_drops_older_ones(self):
        for k in range(5):
            self.controller.image_queue.put(np.full(4, float(k)))
        self.assertTrue(self.gui.process_data())
        self.assertEqual(self.gui.img[0], 4.0)
        self.assertTrue(self.controller.image_queue.empty())
        self.assertEqual(self.gui.img_skipped, 4)

    def test_no_new_image_keeps_the_last_one(self):
        self.controller.image_queue.put(np.full(4, 7.0))
        self.gui.process_data()
        version = self.gui.img_version
        self.assertFalse(self.gui.process_data())
        self.assertEqual(self.gui.img[0], 7.0)
        self.assertEqual(self.gui.img_version, version)

    def test_redraw_key_changes_only_with_a_new_image_or_colour_range(self):
        self.controller.image_queue.put(np.arange(4.0))
        self.gui.process_data()
        key = self.gui._plot_key()
        self.assertEqual(key, self.gui._plot_key())
        self.gui.vmin, self.gui.vmax = 0.0, 10.0
        self.assertNotEqual(key, self.gui._plot_key())
        key = self.gui._plot_key()
        self.controller.image_queue.put(np.arange(4.0))
        self.gui.process_data()
        self.assertNotEqual(key, self.gui._plot_key())

    def test_refresh_is_faster_than_the_frame_rate(self):
        # a 16-electrode frame takes about 0.164 s at the firmware 2.13 defaults
        self.assertLess(imaging.PLOT_REFRESH_INTERVAL, 164)


class FaceColourTests(unittest.TestCase):

    def test_matches_the_one_at_a_time_colours(self):
        import matplotlib.cm as cm
        rng = np.random.default_rng(1)
        img = rng.random(50)
        tri = rng.integers(0, 50, (80, 3))
        fast = imaging.Tomogui.face_colors(img, tri, cm.plasma, 0.1, 0.9)
        slow = [imaging.Tomogui.map_z2color(None, np.mean(img[t]), cm.plasma, 0.1, 0.9) for t in tri]
        self.assertEqual(fast, slow)


class LineDeliveryTests(unittest.TestCase):
    """The serial port is asked to pass on each line as it ends (Windows FTDI)."""

    def test_other_systems_are_left_alone(self):
        from OpenEIT.backend import serialhandler
        saved = serialhandler.platform
        try:
            serialhandler.platform = 'linux'
            self.assertFalse(serialhandler.deliver_each_line(object()))
        finally:
            serialhandler.platform = saved

    def test_a_port_without_a_handle_is_not_fatal(self):
        from OpenEIT.backend import serialhandler
        saved = serialhandler.platform
        try:
            serialhandler.platform = 'win32'
            self.assertFalse(serialhandler.deliver_each_line(object()))
        finally:
            serialhandler.platform = saved


if __name__ == '__main__':
    unittest.main()
