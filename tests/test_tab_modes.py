"""
Tests for the tab-driven board modes in the dashboard.

Each tab puts the board in its own mode when it is opened (Time Series a,
Spectroscopy b, Imaging c/d/e, Raw h), nothing changes while recording or
without a board, the other function tabs are greyed out while recording (the
Control tab never is), the Imaging dropdowns apply at once, and the Control
tab's command box only sends on its button.

The real dashboard is built (controller, tabs and their callbacks) with a fake
board in place of the serial port, so no board or browser is needed. Run from
the repository root:

    py -m unittest discover tests
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dash import html
from dash._callback_context import context_value
from dash._utils import AttributeDict

from OpenEIT.backend import board_modes as modes
from OpenEIT.backend.electrode_tables import TABLES, MODE_TABLE
from OpenEIT.dashboard import Controller, runGui

MODE_LETTERS = modes.MODE_LETTERS


class FakeBoard(object):
    """Stands in for SerialHandler: records what is sent and answers mode
    letters the way the firmware does (its status line reports the new mode)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.sent = []
        self.connected = True
        self.recording = False
        self.fw_info = {'fw': '2.8.0', 'mode': 'd', 'n': '192'}
        self._mode = 'd\n'
        self.meas_line = ''

    # what the dashboard calls
    def write(self, text):
        cmd = text.strip()
        self.sent.append(cmd)
        if len(cmd) == 1 and cmd in MODE_LETTERS:
            self.fw_info['mode'] = cmd

    def is_connected(self):
        return self.connected

    def setmode(self, mode):
        self._mode = mode

    def getmode(self):
        return self._mode

    def get_fw_info(self):
        return dict(self.fw_info)

    def request_raw(self, command, timeout):
        return None, None, 'not used in these tests'

    @property
    def mode(self):
        return self.fw_info['mode']


def _callback(app, output):
    return app.callback_map[output]['callback'].__wrapped__


class TabModeTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.controller = Controller()
        cls.controller.configure()
        cls.board = FakeBoard()
        cls.controller.serial_handler = cls.board
        cls.gui = runGui(cls.controller)
        cls.gui.app.run = lambda *args, **kwargs: None      # register the callbacks, don't serve
        cls.gui.run()
        cls.controller.emit('connection_state_changed', True)
        app = cls.gui.app
        cls._page = staticmethod(_callback(app, 'page-content.children'))
        cls._nav = staticmethod(_callback(app, 'navbar-links.children'))
        cls._imaging = staticmethod(_callback(app, 'algorithm_setting.children'))
        cls._send = staticmethod(_callback(app, 'datasent.children'))

    def setUp(self):
        self.board.reset()
        c = self.controller
        if c.algorithm != 'jac' or c.n_el != 16:
            c.update_algorithm('jac', 16)
        c.imaging_mode = 'd'
        self.gui.raw_display.return_mode = None
        self.gui.imaging_display.algorithm = c.algorithm
        self.gui.imaging_display.n_el = c.n_el
        self.gui.imaging_display.x, self.gui.imaging_display.y, \
            self.gui.imaging_display.tri, self.gui.imaging_display.el_pos = c.plot_params()

    # ------------------------------------------------------------ helpers
    def call(self, func, *args, triggered=None):
        """Run a callback inside a Dash callback context; triggered is the
        'id.prop' that changed, or None for the call when a page is shown."""
        inputs = [{'prop_id': triggered, 'value': None}] if triggered else []
        token = context_value.set(AttributeDict(triggered_inputs=inputs))
        try:
            return func(*args)
        finally:
            context_value.reset(token)

    def open_tab(self, path):
        return self.call(self._page, path)

    def nav(self, path):
        return {link.children: link for link in self.call(self._nav, path, 'Record')}

    def pick(self, algorithm, electrodes, prop):
        return self.call(self._imaging, algorithm, electrodes, triggered=prop)

    def send(self, text):
        return self.call(self._send, 1, text)

    # ------------------------------------------------------------ tabs set the mode
    def test_each_tab_sets_its_mode(self):
        for path, mode in [('/TimeSeries', 'a'), ('/Spectroscopy', 'b'), ('/Imaging', 'd')]:
            self.open_tab(path)
            self.assertEqual(self.board.mode, mode, path)
        self.assertEqual(self.board.sent, ['a', 'b', 'd'])

    def test_time_series_tab_opens_with_an_empty_graph(self):
        display = self.gui.time_series_display
        display.x, display.y, display.y_filtered = ['t'], [1.0], [1.0]
        self.open_tab('/TimeSeries')
        self.assertEqual((display.x, display.y, display.y_filtered), ([], [], []))

    def test_control_tab_leaves_mode_alone(self):
        self.open_tab('/TimeSeries')
        self.board.sent.clear()
        for path in ['/Control', '/']:
            self.open_tab(path)
        self.assertEqual(self.board.sent, [])
        self.assertEqual(self.board.mode, 'a')

    def test_no_resend_when_already_in_mode(self):
        self.open_tab('/Imaging')          # the board starts in d
        self.assertEqual(self.board.sent, [])

    def test_board_left_in_mode_from_before_is_still_set_up(self):
        # connecting to a board still in time series from an earlier session:
        # the dashboard has sent nothing yet, so the tab must still set itself up
        self.board.fw_info['mode'] = 'a'
        self.board._mode = ''
        self.open_tab('/TimeSeries')
        self.assertEqual(self.controller.serial_getmode().strip(), 'a')

    def test_mode_stays_while_recording(self):
        self.board.recording = True
        for path in ['/TimeSeries', '/Spectroscopy', '/Imaging', '/Control']:
            self.open_tab(path)
        self.assertEqual(self.board.sent, [])
        self.assertEqual(self.board.mode, 'd')

    def test_nothing_sent_without_board(self):
        self.board.connected = False       # e.g. playing back a file
        for path in ['/TimeSeries', '/Spectroscopy', '/Imaging', '/Raw', '/Control']:
            self.open_tab(path)
        self.assertEqual(self.board.sent, [])

    def test_every_page_renders(self):
        for path in ['/', '/Control', '/TimeSeries', '/Spectroscopy', '/Imaging', '/Raw', '/nope', None]:
            self.assertIsInstance(self.open_tab(path), html.Div, path)

    # ------------------------------------------------------------ Raw tab
    def test_leaving_raw_for_a_function_tab_goes_straight_there(self):
        self.board.write('h\n')
        self.gui.raw_display.return_mode = 'd'
        self.board.sent.clear()
        self.open_tab('/TimeSeries')
        self.assertEqual(self.board.sent, ['a'])     # no stop in imaging on the way
        self.assertIsNone(self.gui.raw_display.return_mode)

    def test_leaving_raw_for_control_returns_to_imaging(self):
        self.board.write('h\n')
        self.gui.raw_display.return_mode = 'e'
        self.board.sent.clear()
        self.open_tab('/Control')
        self.assertEqual(self.board.sent, ['e'])

    def test_opening_raw_sends_nothing_until_a_capture(self):
        self.open_tab('/Raw')
        self.assertEqual(self.board.sent, [])

    # ------------------------------------------------------------ Imaging dropdowns
    def test_electrode_dropdown_applies_at_once(self):
        out = self.pick('jac', '32', 'electrode-dropdown.value')
        self.assertEqual(self.board.sent, ['e'])
        self.assertEqual(self.controller.n_el, 32)
        self.assertEqual(self.controller.imaging_mode, 'e')
        self.assertIn('32', out)

    def test_imaging_remembers_last_electrode_count(self):
        self.pick('jac', '8', 'electrode-dropdown.value')
        self.open_tab('/TimeSeries')
        self.open_tab('/Imaging')
        self.assertEqual(self.board.sent, ['c', 'a', 'c'])
        values = {}

        def walk(node):
            if getattr(node, 'id', None) in ('electrode-dropdown', 'algorithm-dropdown'):
                values[node.id] = node.value
            children = getattr(node, 'children', None)
            for child in children if isinstance(children, (list, tuple)) else [children]:
                if hasattr(child, 'to_plotly_json'):
                    walk(child)
        walk(self.gui.imaging_display.layout)
        self.assertEqual(values, {'electrode-dropdown': '8', 'algorithm-dropdown': 'jac'})

    def test_showing_imaging_tab_does_not_resend(self):
        out = self.pick('jac', '16', None)      # the call when the tab is shown
        self.assertEqual(self.board.sent, [])
        self.assertIn('16', out)

    def test_algorithm_change_needs_no_board_command(self):
        self.pick('bp', '16', 'algorithm-dropdown.value')
        self.assertEqual(self.board.sent, [])
        self.assertEqual(self.controller.algorithm, 'bp')
        self.assertEqual(self.gui.imaging_display.algorithm, 'bp')

    def test_imaging_dropdown_ignored_while_recording(self):
        self.board.recording = True
        self.pick('jac', '32', 'electrode-dropdown.value')
        self.assertEqual(self.board.sent, [])
        self.assertEqual(self.controller.n_el, 16)

    def test_imaging_dropdown_without_board(self):
        self.board.connected = False
        self.pick('jac', '8', 'electrode-dropdown.value')
        self.assertEqual(self.board.sent, [])
        self.assertEqual(self.controller.n_el, 8)       # playback still reconstructs at 8

    def test_imaging_follows_mode_set_elsewhere(self):
        self.send('e')                                   # typed on the Control tab
        self.pick(self.controller.algorithm, '16', None)
        self.assertEqual(self.gui.imaging_display.n_el, 32)

    # ------------------------------------------------------------ navbar
    def test_no_tab_greyed_when_not_recording(self):
        for link in self.nav('/TimeSeries').values():
            self.assertNotIn('disabled', link.className)

    def test_function_tabs_greyed_while_recording(self):
        self.board.recording = True
        links = self.nav('/TimeSeries')
        self.assertEqual(links['TimeSeries'].className, 'btn btn-light')
        for name in ['Spectroscopy', 'Imaging', 'Raw']:
            self.assertIn('disabled', links[name].className, name)
            self.assertEqual(links[name].style.get('pointer-events'), 'none', name)

    def test_control_tab_never_greyed(self):
        self.board.recording = True
        for path in ['/', '/Control', '/TimeSeries', '/Spectroscopy', '/Imaging', '/Raw']:
            control = self.nav(path)['Control']
            self.assertNotIn('disabled', control.className, path)
            self.assertNotIn('pointer-events', getattr(control, 'style', None) or {}, path)

    def test_entering_raw_keeps_the_algorithm(self):
        self.pick('bp', '16', 'algorithm-dropdown.value')
        self.controller.serial_write(modes.RAW + '\n')        # what the Raw tab sends
        self.open_tab('/Imaging')
        self.assertEqual(self.board.sent[-2:], ['h', 'd'])
        self.assertEqual(self.controller.algorithm, 'bp')

    # ------------------------------------------------------------ Control tab command box
    def test_command_box_sends_other_commands_without_mode_change(self):
        out = self.send('m')
        self.assertEqual(self.board.sent, ['m'])
        self.assertEqual(self.board.mode, 'd')
        self.assertEqual(self.controller.n_el, 16)
        self.assertEqual(out, 'sent m')

    def test_command_box_mode_letter(self):
        self.send('a')
        self.assertEqual(self.board.mode, 'a')

    def test_command_box_refuses_mode_while_recording(self):
        self.board.recording = True
        out = self.send('b')
        self.assertEqual(self.board.sent, [])
        self.assertIn('recording', out)

    def test_command_box_empty(self):
        self.assertEqual(self.send(''), '')
        self.assertEqual(self.send(None), '')
        self.assertEqual(self.board.sent, [])


class BoardModesTests(unittest.TestCase):
    """The shared list of firmware modes (OpenEIT/backend/board_modes.py)."""

    def test_mode_letter(self):
        self.assertEqual(modes.mode_letter('d\n'), 'd')
        self.assertEqual(modes.mode_letter(' h '), 'h')
        for text in ['m', 'r ch=b el=0,16,2,3', 'v', 'dd', '', None]:
            self.assertIsNone(modes.mode_letter(text), text)

    def test_imaging_modes_match_electrode_tables(self):
        self.assertEqual(sorted(TABLES), sorted(modes.N_EL_BY_MODE.values()))
        self.assertIs(MODE_TABLE, modes.N_EL_BY_MODE)
        for letter, n in modes.N_EL_BY_MODE.items():
            self.assertEqual(modes.MODE_BY_N_EL[n], letter)

    def test_every_mode_has_a_name(self):
        self.assertEqual(modes.MODE_LETTERS, 'abcdefgh')
        for letter in modes.MODE_LETTERS:
            self.assertNotEqual(modes.name(letter), 'another mode', letter)
        self.assertEqual(modes.name('z'), 'another mode')


if __name__ == '__main__':
    unittest.main()
