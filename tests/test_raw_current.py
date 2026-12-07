"""
Tests for the Raw tab's drive current: with firmware 2.11.0+ the capture header
carries i_ua= (the drive current the board measured against its 1 kOhm
calibration resistor) and the tab shows that figure; without it the tab falls
back to its estimate from the ADC scale and the TIA resistor.

No board, browser or Dash server is needed. Run from the repository root:

    py -m unittest discover tests
"""
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from OpenEIT.dashboard.modes import raw


class FakeController(object):
    def register(self, name, callback):
        pass


def text_of(component):
    """All the text in a Dash component tree."""
    if component is None:
        return ''
    if isinstance(component, (str, int, float)):
        return str(component)
    if isinstance(component, (list, tuple)):
        return ' '.join(text_of(c) for c in component)
    return text_of(getattr(component, 'children', None))


def capture(extra):
    """An imaging capture (ch=b) as the firmware sends it, with a 25 kHz tone in each block."""
    k = np.arange(276)
    data = (2725 * np.cos(2 * np.pi * 25000 * k / 160000)).astype(int).tolist()
    hdr = raw.parse_header('#RAW fw=2.11.0 mode=h i=0 el=0,16,4,2 ch=TIA+AN_A fs=160000 f=25000 '
                           'n=276 w=0 i0=8 ni=64 v0=84 nv=192 rtia=33000 gain=1.494' + extra)
    return {'hdr': hdr, 'data': data, 'meas': '', 'time': 'test'}


class RawCurrentTests(unittest.TestCase):

    def setUp(self):
        self.gui = raw.RawGui(FakeController(), app=None)

    def test_calibrated_current_is_shown(self):
        _, _, details = self.gui.figures(capture(' i_ua=4.396'))
        text = text_of(details)
        self.assertIn('Drive current 4.40 uA peak', text)
        self.assertIn('3.11 uA rms', text)
        self.assertIn('4.40 uA peak (calibrated)', text)
        self.assertIn('calibrated by the board', text)

    def test_older_firmware_falls_back_to_the_estimate(self):
        _, _, details = self.gui.figures(capture(''))
        text = text_of(details)
        self.assertNotIn('(calibrated)', text)
        self.assertNotIn('Drive current 3', text)
        self.assertIn('3.02 uA peak', text)
        self.assertIn('reads low at higher frequencies', text)


if __name__ == '__main__':
    unittest.main()
