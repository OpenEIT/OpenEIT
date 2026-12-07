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

PORT = 8050
S_TO_MS = 1000
# The board sends one value per frequency as it measures them, a whole sweep
# in about a second. The tab checks this often and draws each sweep once,
# complete, as soon as its last frequency has arrived.
PLOT_REFRESH_INTERVAL = 0.1 * S_TO_MS

_LOGGER = logging.getLogger(__name__)
_LOGGER.setLevel(logging.DEBUG)
_LOGGER.addHandler(logging.StreamHandler())

# Suppress unnecessary debug / warning messages from Flask
os.environ['FLASK_ENV'] = 'development'
flask_logger = logging.getLogger('werkzeug')
flask_logger.setLevel(logging.INFO)

layout = html.Div([html.H5('Hello, world!')])

class BISgui(object):

    def __init__(self, controller, app):

        self.controller = controller
        self.app = app         
        self.controller.register(
            "recording_state_changed",
            self.on_record_state_changed
        )

        self.controller.register(
            "connection_state_changed",
            self.on_connection_state_changed
        )
        self.connected = False
        self.recording = False 
        self.currentport = ''
        full_ports = list(serial.tools.list_ports.comports())
        self.portnames  = [item[0] for item in full_ports]
        self.mode = self.controller.serial_getmode()
        print (self.mode)
        # b followed by \r gives bioimpedance spectroscopy data. 
        self.freqs = [200,500,800,1000,2000,5000,8000,10000,15000,20000,30000,40000,50000,65000,70000]   # as multifrequency[] in the firmware (65 kHz since fw 2.9.1)
        self.psd   = [0] * len(self.freqs)
        self.data_dict = {}
        self.data_dict = dict(zip(self.freqs, self.psd))
        self.sweep = {}               # the sweep being received
        self.received = set()         # frequencies the board has sent
        self.sweep_last_f = None
        self.sweep_version = 0        # +1 for every sweep shown
        self._drawn_version = None
        self.layout = []

    def _finish_sweep(self):
        if self.sweep:
            # plot only frequencies the board has sent: firmware before 2.9.1
            # (and the original firmware) measures 60 kHz instead of 65 kHz
            self.received.update(self.sweep)
            self.data_dict.update(self.sweep)
            for f in [f for f in self.data_dict if f not in self.received]:
                del self.data_dict[f]
            self.sweep = {}
            self.sweep_version += 1

    def process_data(self):
        """Collect the values of the sweep in progress, and publish a sweep
        when it is complete: at its highest frequency, or when the frequency
        starts again from the bottom (a sweep that began before the tab
        opened). Before, every refresh showed whatever had arrived, so each
        curve was half the newest sweep and half the one before.
        Returns True if a sweep was published."""
        before = self.sweep_version
        top = max(self.freqs)
        while not self.controller.data_queue.empty():
            item = self.controller.data_queue.get()
            try:
                f, amp = item
            except (TypeError, ValueError):
                continue                  # not a spectroscopy value
            if self.sweep_last_f is not None and f <= self.sweep_last_f:
                self._finish_sweep()      # a new sweep has started
            self.sweep[f] = amp
            self.sweep_last_f = f
            if f >= top:
                self._finish_sweep()
        return self.sweep_version != before

    def return_layout(self):
        self.layout = html.Div( [
                html.Link(
                    rel='stylesheet',
                    href='/static/bootstrap.min.css'
                ),

                # The graph. 
                dcc.Graph(
                    id='live-update-spectrogram',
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
     
        @self.app.callback(
            Output('live-update-spectrogram', 'figure'),
            [Input('interval-component', 'n_intervals')])
        def update_graph_scatter(n):
            self.mode = self.controller.serial_getmode()
            if 'b'in self.mode:
                # update the data queue. 
                self.process_data()

            # draw only when a complete sweep has come in since the last drawing
            if n and self.sweep_version == self._drawn_version:
                return dash.no_update
            self._drawn_version = self.sweep_version

            if len(self.data_dict.keys()) > 0:
                trace1 = go.Scatter(
                    x=sorted(self.data_dict),     # in frequency order
                    y=[self.data_dict[f] for f in sorted(self.data_dict)],
                    mode='lines',
                    name='PSD',
                    line={'shape': 'spline'},
                    fill='tozeroy'
                )

                data = [trace1]

                layout = go.Layout(
                    # title='Bioimpedance Spectroscopy',
                    xaxis=dict(
                        title='Frequency (Hz)',
                        type='linear',
                        autorange=True
                    ),
                    yaxis=dict(
                        title='Amplitude (Ohms)',
                        autorange=True
                    )
                )

                return {'data': data, 'layout': layout}

        return self.layout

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


