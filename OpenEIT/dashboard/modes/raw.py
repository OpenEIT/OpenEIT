"""

# Copyright (c) Mindseye Biomedical LLC. All rights reserved.
# Distributed under the (new) CC BY-NC-SA 4.0 License. See LICENSE.txt for more info.

Raw tab: one measurement in detail, from the firmware's raw ADC capture.

The board is put in raw capture mode ('h', firmware 2.8.0+), where it runs no
frames, and is put back in the imaging mode it was in when the user leaves the
tab. Two kinds of recording:

- One imaging measurement (default):  r ch=b el=A+,A-,V+,V-
  exactly what imaging takes (same block lengths, waits and drive, from the
  board's 'm' settings): the drive current (TIA) block, then the voltage
  (in-amp) block, from one ADC stream.
- A longer recording of one input:  r ch=v|i n=<samples> w=<us> el=...
  up to 2048 samples (12.8 ms at 160 kSPS), starting w microseconds after the
  electrodes switch (w=0 shows the settling).

Electrodes are numbered 1-32 here and 0-31 on the wire.

Drive current: from firmware 2.11.0 the header of a current or imaging
capture carries i_ua=, the drive current in microamperes (peak), which the
board measures against its on-board 1 kOhm calibration resistor at the same
frequency. This tab shows that figure; with older firmware it falls back to an
estimate from the nominal ADC scale and the TIA resistor, which reads low at
higher frequencies.
"""
import base64
import csv
import io
import logging
import threading
import time

import dash
import numpy as np
import plotly.graph_objs as go
from dash import dcc, html
from dash.dependencies import Input, Output, State

from OpenEIT.backend import recording
from OpenEIT.backend import board_modes as modes

logger = logging.getLogger(__name__)

N_ELECTRODES = 32
RAW_MODE = modes.RAW
RAW_MODE_FW = (2, 8, 0)
IMAGING_MODES = modes.IMAGING_MODES
DEFAULT_IMAGING = modes.DEFAULT_IMAGING
MAX_SAMPLES = 2048                 # firmware limit for one 'r' capture
CLIP_CODES = 32700                 # within 68 codes of full scale
# ADC scale: 3.6 V span over 16 bits after an input gain of 1.5, as in the
# ADuCM350 SDK examples and Analog Devices' AFE FAQ. Not yet checked against
# the datasheet, so the mV figures are marked as approximate.
MV_PER_CODE = 3600.0 / 65536 / 1.5
COLOR_I = '#257de0'                # drive current
COLOR_V = '#f47230'                # voltage
INK = '#333333'
INK_2 = '#777777'

PRESETS = {
    'opp': ('Opposite drive 1-17, voltage 9-10', (1, 17, 9, 10)),
    'near': ('Opposite drive 1-17, voltage 3-4 (strong signal)', (1, 17, 3, 4)),
    'adj': ('Adjacent drive 1-2, voltage 9-10', (1, 2, 9, 10)),
    'same': ('Same-electrode test: drive 1-17, both voltage inputs on 9 (should read ~0)', (1, 17, 9, 9)),
}
KINDS = [
    {'label': ' One imaging measurement (current, then voltage, as imaging takes it)', 'value': 'b'},
    {'label': ' Longer recording: voltage', 'value': 'v'},
    {'label': ' Longer recording: current', 'value': 'i'},
]


def fw_tuple(text):
    try:
        return tuple(int(p) for p in str(text).split('.')[:3])
    except ValueError:
        return (0, 0, 0)


def parse_header(line):
    """'#RAW fw=2.8.0 mode=h i=0 el=0,16,8,9 ...' -> dict"""
    hdr = {}
    for tok in line.replace('#RAW', ' ').split():
        if '=' in tok:
            k, v = tok.split('=', 1)
            hdr[k] = v
    return hdr


def to_csv(hdr, data):
    """Same format as the firmware repo's tools/bench_frames.py raw."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(['# #RAW ' + ' '.join('{}={}'.format(k, v) for k, v in hdr.items())])
    w.writerow(['k', 'code'])
    for k, v in enumerate(data):
        w.writerow([k, v])
    return buf.getvalue()


def from_csv(text):
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or '#RAW' not in rows[0][0]:
        raise ValueError('not a raw capture file (first line should be "# #RAW ...")')
    hdr = parse_header(rows[0][0].lstrip('# '))
    data = [int(r[1]) for r in rows[2:] if len(r) >= 2]
    return hdr, data


def windows(hdr, n):
    """The blocks to analyse: [(name, start, length, colour, kind)], kind 'i' or 'v'."""
    if 'i0' in hdr and 'v0' in hdr:
        i0, ni, v0, nv = (int(hdr[k]) for k in ('i0', 'ni', 'v0', 'nv'))
        return [('Current (TIA)', i0, ni, COLOR_I, 'i'), ('Voltage (in-amp)', v0, nv, COLOR_V, 'v')]
    ch = hdr.get('ch', '')
    if ch == 'TIA':
        return [('Current (TIA)', 0, n, COLOR_I, 'i')]
    if ch == 'AN_A':
        return [('Voltage (in-amp)', 0, n, COLOR_V, 'v')]
    return [(ch or 'ADC', 0, n, INK, '')]


def analyse(x, start, fs, f):
    """25 kHz amplitude and phase (from the start of the capture), DC, what is
    left after removing DC and the 25 kHz sine, and the spectrum."""
    x = np.asarray(x, dtype=float)
    k = start + np.arange(len(x))
    c, s = np.cos(2 * np.pi * f * k / fs), np.sin(2 * np.pi * f * k / fs)
    A = np.column_stack([np.ones_like(c), c, s])
    coef, *_ = np.linalg.lstsq(A, x, rcond=None)
    dc, a, b = coef
    amp = float(np.hypot(a, b))
    phase = float(np.degrees(np.arctan2(-b, a)))
    resid = x - A @ coef
    w = np.hanning(len(x)) if len(x) > 8 else np.ones(len(x))
    spec = 2 * np.abs(np.fft.rfft((x - x.mean()) * w)) / max(w.sum(), 1e-9)
    freqs = np.fft.rfftfreq(len(x), 1 / fs)
    return {
        'n': len(x), 'start': start, 'amp': amp, 'phase': phase, 'dc': float(dc),
        'resid': float(np.sqrt(np.mean(resid ** 2))), 'min': int(x.min()), 'max': int(x.max()),
        'clip': int(np.sum(np.abs(x) >= CLIP_CODES)), 'freqs': freqs, 'spec': spec,
    }


class RawGui(object):

    def __init__(self, controller, app):
        self.controller = controller
        self.app = app
        self.connected = False
        self._busy = threading.Lock()
        self.return_mode = None          # imaging mode to go back to, set when this tab enters 'h'
        self.controller.register('connection_state_changed', self.on_connection_state_changed)

    # ------------------------------------------------------------ board
    def _enter_raw_mode(self):
        fw = self.controller.serial_getfwinfo()
        if fw.get('mode') == RAW_MODE:
            if self.return_mode is None:
                self.return_mode = DEFAULT_IMAGING
            return None
        if fw and fw_tuple(fw.get('fw')) < RAW_MODE_FW:
            return ('firmware {} has no raw capture mode: update to {} or later on the Control tab'
                    .format(fw.get('fw'), '.'.join(map(str, RAW_MODE_FW))))
        before = fw.get('mode', '')
        self.controller.serial_write(RAW_MODE + '\n')
        t_end = time.time() + 5          # the board finishes its current frame first
        while time.time() < t_end:
            fw = self.controller.serial_getfwinfo()
            if fw.get('mode') == RAW_MODE:
                self.return_mode = before if before and before in IMAGING_MODES else self.controller.imaging_mode
                return None
            time.sleep(0.05)
        return 'the board did not switch to raw capture mode (h)'

    def leave(self, restore=True):
        """Called when another tab is shown: put the board back in imaging if this tab took it out.
        restore=False when the next tab sets the mode itself."""
        if self.return_mode is None or not self.connected:
            return
        if restore and self.controller.serial_getfwinfo().get('mode') == RAW_MODE:
            logger.info('leaving the Raw tab: back to imaging mode %s', self.return_mode)
            self.controller.serial_write(self.return_mode + '\n')
        self.return_mode = None

    def capture(self, el, kind, n, w):
        if not self.connected:
            return None, 'Connect to the board on the Control tab first.'
        if not self._busy.acquire(blocking=False):
            return None, None
        try:
            err = self._enter_raw_mode()
            if err:
                return None, err
            self.controller.serial_handler.write('m\n')       # the settings, for the details table
            el_arg = 'el=' + ','.join(str(e - 1) for e in el)
            if kind == 'b':
                cmd = 'r ch=b ' + el_arg
            else:
                cmd = 'r ch={} n={} w={} {}'.format(kind, n, w, el_arg)
            hdr, data, err = self.controller.raw_capture(cmd, timeout=5 + w / 1e6)
            if err:
                return None, '{}: {}'.format(cmd, err)
            meas = self.controller.serial_handler.meas_line or ''
            return {'hdr': dict(hdr), 'data': data, 'meas': meas,
                    'time': time.strftime('%Y-%m-%d %H:%M:%S')}, None
        finally:
            self._busy.release()

    # ------------------------------------------------------------ layout
    def return_layout(self):
        dd_style = {'width': '90px', 'display': 'inline-block', 'margin-right': '12px',
                    'vertical-align': 'top'}
        lab_style = {'display': 'block', 'font-size': '13px', 'color': INK_2}
        el_opts = [{'label': str(k), 'value': k} for k in range(1, N_ELECTRODES + 1)]

        def el_dropdown(name, ident, value):
            return html.Div([
                html.Label(name, style=lab_style),
                dcc.Dropdown(id=ident, options=el_opts, value=value, clearable=False),
            ], style=dd_style)

        self.layout = html.Div([
            html.Link(rel='stylesheet', href='/static/bootstrap.min.css'),
            html.P('One measurement in detail: the raw ADC samples of the drive current and the voltage. '
                   'While this tab captures, the board is in raw capture mode (h) and does not image; it goes '
                   'back to imaging when you open another tab.', style={'color': INK_2}),
            html.Div([
                el_dropdown('Drive A+', 'raw-ap', 1),
                el_dropdown('Drive A-', 'raw-am', 17),
                el_dropdown('Voltage V+', 'raw-vp', 3),
                el_dropdown('Voltage V-', 'raw-vm', 4),
                html.Div([
                    html.Label('Preset', style=lab_style),
                    dcc.Dropdown(id='raw-preset', placeholder='choose...',
                                 options=[{'label': v[0], 'value': k} for k, v in PRESETS.items()]),
                ], style=dict(dd_style, width='360px')),
            ]),
            html.Div([
                html.Div([
                    html.Label('Recording', style=lab_style),
                    dcc.RadioItems(id='raw-kind', options=KINDS, value='b',
                                   labelStyle={'display': 'block'}),
                ], style={'display': 'inline-block', 'vertical-align': 'top', 'margin-right': '30px'}),
                html.Div([
                    html.Label('Samples (up to {})'.format(MAX_SAMPLES), style=lab_style),
                    dcc.Input(id='raw-n', type='number', min=16, max=MAX_SAMPLES, step=1, value=MAX_SAMPLES,
                              style={'width': '110px'}),
                ], style={'display': 'inline-block', 'vertical-align': 'top', 'margin-right': '20px'}),
                html.Div([
                    html.Label('Start after switching (us)', style=lab_style),
                    dcc.Input(id='raw-w', type='number', min=0, max=1000000, step=1, value=0,
                              style={'width': '110px'}),
                ], style={'display': 'inline-block', 'vertical-align': 'top', 'margin-right': '20px'}),
                html.Span(id='raw-len', style={'display': 'inline-block', 'vertical-align': 'top',
                                               'margin-top': '22px', 'color': INK_2, 'font-size': '13px'}),
            ], style={'margin-top': '12px'}),
            html.Div([
                html.Button('Capture', id='raw-capture', className='btn btn-dark',
                            style={'margin-right': '10px'}),
                dcc.Checklist(id='raw-repeat', options=[{'label': ' repeat every second', 'value': 'on'}],
                              value=[], inline=True,
                              style={'display': 'inline-block', 'margin-right': '20px'}),
                html.Button('Save CSV to data/', id='raw-save', className='btn btn-outline-dark',
                            style={'margin-right': '10px'}),
                dcc.Upload(id='raw-open', children=html.Button('Open a saved capture',
                                                               className='btn btn-outline-dark'),
                           multiple=False, style={'display': 'inline-block'}),
                html.Span(id='raw-status', style={'margin-left': '16px'}),
            ], style={'margin': '14px 0'}),
            dcc.Graph(id='raw-wave', config={'displaylogo': False}),
            dcc.Graph(id='raw-spec', config={'displaylogo': False}),
            html.Div(id='raw-details', style={'margin': '10px 0 30px 0'}),
            dcc.Store(id='raw-store'),
            dcc.Interval(id='raw-interval', interval=1000, n_intervals=0, disabled=True),
        ])

        @self.app.callback(
            [Output('raw-ap', 'value'), Output('raw-am', 'value'),
             Output('raw-vp', 'value'), Output('raw-vm', 'value')],
            [Input('raw-preset', 'value')], prevent_initial_call=True)
        def preset(key):
            if key not in PRESETS:
                return [dash.no_update] * 4
            return list(PRESETS[key][1])

        @self.app.callback(
            [Output('raw-n', 'disabled'), Output('raw-w', 'disabled'), Output('raw-len', 'children')],
            [Input('raw-kind', 'value'), Input('raw-n', 'value')])
        def kind_options(kind, n):
            if kind == 'b':
                return True, True, 'Length and timing follow the imaging settings (m).'
            n = int(n or 0)
            return False, False, '{:.2f} ms at 160 kSPS'.format(n / 160.0) if n else ''

        @self.app.callback(Output('raw-interval', 'disabled'), [Input('raw-repeat', 'value')])
        def repeat(value):
            return 'on' not in (value or [])

        @self.app.callback(
            [Output('raw-store', 'data'), Output('raw-status', 'children')],
            [Input('raw-capture', 'n_clicks'), Input('raw-interval', 'n_intervals'),
             Input('raw-open', 'contents')],
            [State('raw-open', 'filename'), State('raw-ap', 'value'), State('raw-am', 'value'),
             State('raw-vp', 'value'), State('raw-vm', 'value'), State('raw-kind', 'value'),
             State('raw-n', 'value'), State('raw-w', 'value')],
            prevent_initial_call=True)
        def take(n_clicks, n_int, contents, filename, ap, am, vp, vm, kind, n, w):
            trig = dash.callback_context.triggered_id
            if trig == 'raw-open':
                try:
                    text = base64.b64decode(contents.split(',', 1)[1]).decode('utf-8', 'replace')
                    hdr, data = from_csv(text)
                except Exception as e:  # noqa: BLE001 - any bad file
                    return dash.no_update, 'Could not open {}: {}'.format(filename, e)
                return ({'hdr': hdr, 'data': data, 'meas': '', 'time': filename},
                        'Opened {}'.format(filename))
            if ap == am:
                return dash.no_update, 'The two drive electrodes must differ.'
            try:
                n = int(n)
                w = int(w or 0)
            except (TypeError, ValueError):
                return dash.no_update, 'Samples and start time must be whole numbers.'
            if kind != 'b' and not 16 <= n <= MAX_SAMPLES:
                return dash.no_update, 'Samples must be 16 to {}.'.format(MAX_SAMPLES)
            if not 0 <= w <= 1000000:
                return dash.no_update, 'Start after switching must be 0 to 1000000 us.'
            cap, err = self.capture((ap, am, vp, vm), kind, n, w)
            if cap is None:
                return dash.no_update, (err if err else dash.no_update)
            return cap, 'Captured {} samples at {}'.format(len(cap['data']), cap['time'][-8:])

        @self.app.callback(
            [Output('raw-wave', 'figure'), Output('raw-spec', 'figure'), Output('raw-details', 'children')],
            [Input('raw-store', 'data')])
        def show(cap):
            if not cap:
                empty = go.Figure(layout=go.Layout(template='plotly_white', height=120,
                                                   xaxis={'visible': False}, yaxis={'visible': False},
                                                   annotations=[{'text': 'No capture yet', 'showarrow': False,
                                                                 'font': {'color': INK_2}}]))
                return empty, empty, ''
            return self.figures(cap)

        @self.app.callback(Output('raw-status', 'children', allow_duplicate=True), [Input('raw-save', 'n_clicks')],
                           [State('raw-store', 'data')], prevent_initial_call=True)
        def save(n, cap):
            if not cap:
                return 'Nothing to save yet.'
            hdr = cap['hdr']
            el = '-'.join(str(int(e) + 1) for e in hdr.get('el', '0,0,0,0').split(','))
            name = 'raw_el{}_{}_{}.csv'.format(el, hdr.get('ch', 'raw').replace('+', ''),
                                               time.strftime('%Y%m%d_%H%M%S'))
            try:
                recording.save_text(name, to_csv(hdr, cap['data']))
            except OSError as err:
                return 'Could not save: {}'.format(err)
            return 'Saved data/{}'.format(name)

        return self.layout

    # ------------------------------------------------------------ plots
    def figures(self, cap):
        hdr, data = cap['hdr'], cap['data']
        fs = float(hdr.get('fs', 160000))
        f = float(hdr.get('f', 25000))
        n = len(data)
        t_us = np.arange(n) / fs * 1e6
        wins = windows(hdr, n)
        res = [(name, col, kind, analyse(data[s:s + m], s, fs, f))
               for name, s, m, col, kind in wins if m > 0 and s + m <= n]
        el = [int(e) + 1 for e in hdr.get('el', '0,0,0,0').split(',')]
        title = 'Drive {} to {}, voltage {} to {}'.format(*el) if len(el) == 4 else ''
        w_us = hdr.get('w', '0')

        # waveform: codes on the left, the same in mV at the ADC input on the right
        lo, hi = min(data), max(data)
        pad = max((hi - lo) * 0.06, 20)
        lo, hi = lo - pad, hi + pad
        wave = go.Figure()
        if len(wins) > 1:
            for name, s, m, col, _ in wins:
                wave.add_vrect(x0=s / fs * 1e6, x1=(s + m) / fs * 1e6, fillcolor=col, opacity=0.10,
                               line_width=0, annotation_text=name, annotation_position='top left',
                               annotation_font_color=INK)
        line_col = wins[0][3] if len(wins) == 1 else INK
        wave.add_trace(go.Scatter(x=t_us, y=data, mode='lines', line={'width': 1.5, 'color': line_col},
                                  name='ADC code',
                                  customdata=np.asarray(data) * MV_PER_CODE,
                                  hovertemplate='%{x:.1f} us<br>%{y} codes (%{customdata:.2f} mV)<extra></extra>'))
        x_title = ('time from the start of the capture (us)' if len(wins) > 1
                   else 'time from the start of the recording (us); electrodes switched {} us before'.format(w_us))
        wave.update_layout(
            template='plotly_white', height=380, showlegend=False,
            margin={'l': 65, 'r': 70, 't': 50, 'b': 85 if len(wins) > 1 else 50},
            title={'text': 'Raw samples - ' + title, 'font': {'size': 15}},
            xaxis={'title': x_title},
            yaxis={'title': 'ADC code', 'range': [lo, hi]},
            yaxis2={'title': 'mV at the ADC input (approx.)', 'overlaying': 'y', 'side': 'right',
                    'range': [lo * MV_PER_CODE, hi * MV_PER_CODE], 'showgrid': False, 'zeroline': False})
        # an invisible trace so the right axis is drawn
        wave.add_trace(go.Scatter(x=[t_us[0]], y=[data[0] * MV_PER_CODE], yaxis='y2', mode='markers',
                                  marker={'opacity': 0}, hoverinfo='skip', showlegend=False))
        if len(wins) > 1:
            wave.add_annotation(text='The ADC input switches from the current to the voltage between the blocks; '
                                     'unshaded samples are skipped by imaging.',
                                xref='paper', yref='paper', x=0, y=-0.30, showarrow=False,
                                font={'size': 11, 'color': INK_2}, xanchor='left')

        # spectra
        spec = go.Figure()
        for name, col, _, r in res:
            spec.add_trace(go.Scatter(x=r['freqs'] / 1000, y=20 * np.log10(np.maximum(r['spec'], 1e-3)),
                                      mode='lines', line={'width': 2, 'color': col}, name=name,
                                      hovertemplate='%{x:.2f} kHz<br>%{y:.1f} dB<extra>' + name + '</extra>'))
        spec.add_vline(x=f / 1000, line={'color': INK_2, 'width': 1, 'dash': 'dot'},
                       annotation_text='{:g} kHz drive'.format(f / 1000), annotation_font_color=INK_2)
        spec.update_layout(template='plotly_white', height=320, margin={'l': 65, 'r': 20, 't': 50, 'b': 45},
                           title={'text': 'Spectrum (Hann window; 0 dB = 1 code = {:.3f} mV)'.format(MV_PER_CODE),
                                  'font': {'size': 15}},
                           xaxis={'title': 'frequency (kHz)', 'range': [0, fs / 2000]},
                           yaxis={'title': 'amplitude (dB re 1 code)'},
                           showlegend=len(res) > 1,
                           legend={'orientation': 'h', 'y': 1.02, 'x': 1, 'xanchor': 'right', 'yanchor': 'bottom'})

        return wave, spec, self.details(cap, res, fs, el)

    def details(self, cap, res, fs, el):
        hdr = cap['hdr']
        cell = {'padding': '3px 14px 3px 0', 'vertical-align': 'top'}
        head = dict(cell, color=INK_2, **{'font-weight': 'normal'})
        try:
            rtia = float(hdr['rtia'])
        except (KeyError, ValueError):
            rtia = None
        try:
            gain = float(hdr['gain'])
        except (KeyError, ValueError):
            gain = None
        try:
            i_ua = float(hdr['i_ua'])
        except (KeyError, ValueError):
            i_ua = None
        w0 = float(hdr.get('w', 0)) if len(res) == 1 else 0.0

        def row(label, *vals):
            return html.Tr([html.Th(label, style=head)] + [html.Td(v, style=cell) for v in vals])

        def physical(kind, r):
            mv = r['amp'] * MV_PER_CODE
            if kind == 'i' and i_ua is not None:
                return '{:.2f} uA peak (calibrated)'.format(i_ua)
            if kind == 'i' and rtia:
                return '{:.2f} uA peak'.format(mv / rtia * 1000)
            if kind == 'v' and gain:
                return '{:.3f} mV peak'.format(mv / gain)
            return ''

        rows = [html.Tr([html.Th('', style=head)] + [html.Th(name, style=dict(cell, color=col))
                                                       for name, col, _, _ in res])]
        f_khz = float(hdr.get('f', 25000)) / 1000
        rows += [
            row('samples (from - to)', *['{} ({} - {})'.format(r['n'], r['start'], r['start'] + r['n'] - 1) for _, _, _, r in res]),
            row('time from switching (us)', *['{:.1f} - {:.1f}'.format(w0 + r['start'] / fs * 1e6, w0 + (r['start'] + r['n']) / fs * 1e6) for _, _, _, r in res]),
            row('{:g} kHz amplitude (codes)'.format(f_khz), *['{:.1f}'.format(r['amp']) for _, _, _, r in res]),
            row('{:g} kHz amplitude at the ADC (mV, approx.)'.format(f_khz), *['{:.2f}'.format(r['amp'] * MV_PER_CODE) for _, _, _, r in res]),
            row('drive current / electrode voltage (approx.)', *[physical(k, r) for _, _, k, r in res]),
            row('phase (degrees)', *['{:.1f}'.format(r['phase']) for _, _, _, r in res]),
            row('DC offset (codes)', *['{:.1f}'.format(r['dc']) for _, _, _, r in res]),
            row('left after DC and the sine, rms (codes)', *['{:.1f} ({:.2f} %)'.format(r['resid'], 100 * r['resid'] / r['amp'] if r['amp'] else 0) for _, _, _, r in res]),
            row('lowest / highest code', *['{} / {}'.format(r['min'], r['max']) for _, _, _, r in res]),
            row('samples near full scale', *[html.Span(str(r['clip']), style={'color': '#b00020'} if r['clip'] else {}) for _, _, _, r in res]),
        ]
        table = html.Table(rows, style={'font-size': '14px', 'margin-bottom': '10px'})

        summary = []
        if i_ua is not None and any(k == 'i' for _, _, k, _ in res):
            summary.append(html.P([html.B('Drive current {:.2f} uA peak'.format(i_ua)),
                                   ' ({:.2f} uA rms) at {:g} kHz, measured by the board against its 1 kOhm '
                                   'calibration resistor.'.format(i_ua / np.sqrt(2), f_khz)]))
        if len(res) == 2 and res[0][3]['amp'] > 0 and rtia and gain:
            ri, rv = res[0][3], res[1][3]
            value = rv['amp'] / ri['amp'] * rtia * 1.5 / gain
            summary.append(html.P([html.B('Value about {:.1f}'.format(value)),
                                   ' (as imaging reports it; |Z| about {:.1f} ohm). Voltage phase minus '
                                   'current phase {:.1f} degrees. Imaging uses its own window, so its value '
                                   'differs slightly.'.format(value / 1.5, ((rv['phase'] - ri['phase'] + 180) % 360) - 180)]))

        info = ['Electrodes: drive A+ {}, A- {}; voltage V+ {}, V- {}.'.format(*el) if len(el) == 4 else '',
                'Firmware {}, mode {}, channel {}, sample rate {:g} kHz, drive {:g} kHz, start after switching {} us.'.format(
                    hdr.get('fw', '?'), hdr.get('mode', '?'), hdr.get('ch', '?'), fs / 1000, f_khz, hdr.get('w', '?')),
                'TIA resistor {} ohm, in-amp gain {}.'.format(hdr.get('rtia', '-'), hdr.get('gain', '-')),
                'mV figures assume a 3.6 V ADC span over 16 bits after an input gain of 1.5 ({:.4f} mV per code), '
                'as in the chip vendor\'s examples; not yet checked against the datasheet. '
                'Electrode voltage = mV / in-amp gain.'.format(MV_PER_CODE),
                ('Drive current calibrated by the board against its 1 kOhm resistor (firmware 2.11.0+).'
                 if i_ua is not None else
                 'Drive current = mV / TIA resistor: an estimate that reads low at higher frequencies; '
                 'firmware 2.11.0+ reports a calibrated current.'),
                'Captured {}.'.format(cap.get('time', ''))]
        meas = cap.get('meas') or ''
        if meas:
            info.append('Imaging settings (m): ' + meas.replace('#MEAS', '').strip())
        return html.Div(summary + [table] + [html.P(t, style={'margin': '2px 0', 'color': INK_2, 'font-size': '13px'})
                                             for t in info if t])

    def on_connection_state_changed(self, connected):
        self.connected = bool(connected)
