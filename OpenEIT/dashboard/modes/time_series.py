"""

# Copyright (c) Mindseye Biomedical LLC. All rights reserved.
# Distributed under the (new) CC BY-NC-SA 4.0 License. See LICENSE.txt for more info.

"""
import logging
import os
import dash
from dash.dependencies import Output, Input
from dash import dcc
from dash import html
# import plotly.plotly as py
import plotly as py
import plotly.graph_objs as go
from flask import send_from_directory
import serial.tools.list_ports
import OpenEIT.dashboard
import queue
import time
from datetime import datetime, timedelta
import numpy as np
from scipy import signal

layout = html.Div([html.H5('Hello, world!')])

_LOGGER = logging.getLogger(__name__)
_LOGGER.setLevel(logging.DEBUG)
_LOGGER.addHandler(logging.StreamHandler())

PORT = 8050
S_TO_MS = 1000
PLOT_REFRESH_INTERVAL = 0.2 * S_TO_MS


DATA_OUTPUT_DIR = 'data'
BUFFER_SIZE = 500
NSPERG = 256
DT_FORMAT = '%y-%m-%d %H:%M:%S.%f'
# Filter params
FILTER_ORDER = 1
SAMPLING_FREQUENCY = 25.0      # lines a second from the firmware (fw 2.9.0+)
F_NYQUIST = 0.5 * SAMPLING_FREQUENCY
FILTER_TYPE = 'low'
CUTOFF_FREQUENCY = 3.0
CUTOFF = CUTOFF_FREQUENCY / F_NYQUIST


# Suppress unnecessary debug / warning messages from Flask
os.environ['FLASK_ENV'] = 'development'
flask_logger = logging.getLogger('werkzeug')
flask_logger.setLevel(logging.INFO)



def _format_timestamp_to_string(timestamp):
    """
    Input timestamp can be:
    - Epoch time or counter
    - Datetime
    """
    if type(timestamp) == datetime:
        return timestamp.strftime(DT_FORMAT)
    else:
        return str(timestamp)


def _read_string_timestamp(str_timestamp):
    """
    Input string timestamp can be:
    - Epoch time or counter (E.g. '250') --> can be cast to int
    - Formatted datetime (E.g. '2018-12-01 12:05:04') --> cannot be cast to int
    """
    try:
        timestamp = int(str_timestamp)
    except ValueError:
        timestamp = datetime.strptime(str_timestamp, DT_FORMAT)
    return timestamp

class DeviceNotFoundException(Exception):
    pass

class Timeseriesgui(object):

    def __init__(self,controller,app):

        self.controller = controller
        self.app 		= app 

        self.controller.register(
            "recording_state_changed",
            self.on_record_state_changed
        )

        self.controller.register(
            "connection_state_changed",
            self.on_connection_state_changed
        )
        self.connected      = False
        self.recording      = False 
        self.currentport    = ''
        full_ports          = list(serial.tools.list_ports.comports())
        self.portnames      = [item[0] for item in full_ports]
        self.mode = self.controller.serial_getmode()
        self.canned_data_interval = 1/SAMPLING_FREQUENCY
        self.tdelta = timedelta(seconds=self.canned_data_interval)
        # Filtered data True or False. 
        self.filter_data = True #filter_data
        self.b, self.a = signal.butter(FILTER_ORDER, CUTOFF, btype=FILTER_TYPE)
        self.y_filtered = []
        self.zi = None          # low-pass filter state, carried from one batch to the next
        # Stats
        self.nb_points = 0
        self.start_time = time.time()
        # Time series
        self.buffer_size = BUFFER_SIZE
        self.x = []
        self.y = []
        # PSD
        self.freqs = []
        self.psd = []

    def _log_stats(self):
        elapsed_time = time.time() - self.start_time
        sampling_rate = self.nb_points / elapsed_time
        stats = {
            'elapsed_time': elapsed_time,
            'nb_points': self.nb_points,
            'sampling_rate': sampling_rate
        }
        _LOGGER.debug(stats)

    def reset(self):
        """Start an empty graph (when the Time Series tab opens)."""
        self.x = []
        self.y = []
        self.y_filtered = []
        self.zi = None
        self.freqs = []
        self.psd = []
        self.nb_points = 0
        self.start_time = time.time()

    def _timestamps(self, n):
        """Times for n new values. The firmware (2.9.0+) sends a steady
        SAMPLING_FREQUENCY lines a second, so the values are spaced 1/fs apart,
        following on from the last one; when that drifts from the clock (a pause,
        a slow refresh, an older firmware) the run starts again from now."""
        now = datetime.now()
        start = now - n * self.tdelta
        if self.x:
            follow = self.x[-1]
            if start - timedelta(seconds=1) < follow <= now:
                start = follow
        return [start + (i + 1) * self.tdelta for i in range(n)]

    def process_data(self):
        """Take every value off the queue (each item is the list of numbers on
        one line; a time series line holds one)."""
        values = []
        while not self.controller.data_queue.empty():
            item = self.controller.data_queue.get()
            values.extend(v for v in item if v)
        if not values:
            return
        if self.zi is None:     # filter starts settled on the first value
            self.zi = signal.lfilter_zi(self.b, self.a) * values[0]
        filtered, self.zi = signal.lfilter(self.b, self.a, values, zi=self.zi)

        self.x.extend(self._timestamps(len(values)))
        self.y.extend(values)
        self.y_filtered.extend(filtered.tolist())
        del self.x[:-self.buffer_size], self.y[:-self.buffer_size], self.y_filtered[:-self.buffer_size]
        self.nb_points += len(values)

        nsperg = min(NSPERG, len(self.y))
        self.freqs, self.psd = signal.welch(np.asarray(self.y, dtype=float),
                                            nperseg=nsperg, fs=SAMPLING_FREQUENCY)

    def return_layout(self):

        self.layout = html.Div( [
                html.Link(
                    rel='stylesheet',
                    href='/static/bootstrap.min.css'
                ),

                dcc.Graph(
                    id='live-update-time-series',
                    animate=False,
                    config={
                        'displayModeBar': False
                    }
                ),
                dcc.Graph(
                    id='live-update-psd',
                    animate=False,
                    config={
                        'displayModeBar': False
                    }
                ),
                dcc.Interval(
                    id='interval-component',
                    interval=PLOT_REFRESH_INTERVAL,
                    n_intervals=0
                ),

            ] )      
         
        @self.app.callback(Output('live-update-time-series', 'figure'),
                      [Input('interval-component', 'n_intervals')])
        def update_graph_scatter(n):
            self.mode = self.controller.serial_getmode()

            if 'a' in self.mode:
                # update from the data queue. 
                self.process_data()

            if len(self.x) > 0:
                trace1 = go.Scatter(
                    x=self.x,
                    y=self.y,
                    mode='lines',
                    name='Data',
                    # line={'shape': 'spline'}
                )

                data = [trace1]

                if len(self.y_filtered) > 0:
                    trace2 = go.Scatter(
                        x=self.x,
                        y=self.y_filtered,
                        mode='lines',
                        name='Filtered Data',
                        # line={'shape': 'spline'}
                    )
                    data.append(trace2)

                x_min = min(self.x)
                x_max = max(self.x)
                y_min = min(self.y)
                y_max = max(self.y)

                layout = go.Layout(
                    title='Time Series Data',
                    xaxis=dict(
                        title='Time',
                        range=[x_min, x_max]
                    ),
                    yaxis=dict(
                        title='Impedance (Ohms)',
                        range=[y_min, y_max]
                    ),

                )

                return {'data': data, 'layout': layout}

        @self.app.callback(Output('live-update-psd', 'figure'),
                      [Input('interval-component', 'n_intervals')])
        def update_graph_scatter(n):
            if len(self.x) > 0:
                trace1 = go.Scatter(
                    x=self.freqs,
                    y=self.psd,
                    mode='lines',
                    name='PSD',
                    line={'shape': 'spline'},
                    fill='tozeroy'
                )

                data = [trace1]

                layout = go.Layout(
                    title='Power Spectrum Density',
                    xaxis=dict(
                        title='Frequency (Hz) Log Scale',
                        type='log',
                        autorange=True
                    ),

                    yaxis=dict(
                        title='Power (dB)',
                        autorange=True
                    )
                )

                return {'data': data, 'layout': layout}
        
        return self.layout
        # _LOGGER.debug('App running at: http://localhost:%s' % PORT)
        # app.run_server(port=PORT)

    def on_connection_state_changed(self, connected):
        if connected:
            self.connected = True
        else:
            self.connected = False 

    def on_record_state_changed(self, recording):
        if recording:
            self.recording = True
        else:
            self.recording = False 


