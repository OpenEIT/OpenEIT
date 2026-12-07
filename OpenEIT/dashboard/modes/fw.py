"""

# Copyright (c) Mindseye Biomedical LLC. All rights reserved.
# Distributed under the (new) CC BY-NC-SA 4.0 License. See LICENSE.txt for more info.

"""
import base64
import logging
import os
import dash
from dash.dependencies import Output,Input,State
from dash import dcc
from dash import html
# import plotly.plotly as py
import plotly as py
import plotly.graph_objs as go
from flask import send_from_directory
import serial.tools.list_ports
import OpenEIT.dashboard
from OpenEIT.backend import board_modes as modes
import queue

FIRMWARE_URL = 'https://github.com/OpenEIT/Firmware'
JLINK_INSTALL_URL = FIRMWARE_URL + '/blob/main/bootloader/README.md#one-time-install-j-link'
# Shown on the Control tab when the board sends data but no status line.
OLD_FIRMWARE_NOTICE = [
    html.B('This board has the original firmware: please update it once with a J-Link. '),
    'The ',
    html.A('one-time J-Link install', href=JLINK_INSTALL_URL, target='_blank'),
    ' puts the current firmware and the USB bootloader on the board. After that, future firmware '
    'updates go over the USB cable from this page (Firmware update, below), with no J-Link. '
    'Until then Imaging, Time Series and Spectroscopy work, but slowly, and the Raw tab, the '
    'measurement settings (m) and Firmware update do not.',
]
OLD_FIRMWARE_STYLE = {'color': '#a33', 'border': '1px solid #a33', 'borderRadius': '4px',
                      'padding': '6px 10px', 'margin': '6px auto', 'maxWidth': '800px',
                      'textAlign': 'left'}

# TODO: It would be nice to livestream the data from the serial port here. 

PORT = 8050
S_TO_MS = 1000
PLOT_REFRESH_INTERVAL = 1.0 * S_TO_MS
#PLOT_REFRESH_INTERVAL = 1000.0 * S_TO_MS

_LOGGER = logging.getLogger(__name__)
_LOGGER.setLevel(logging.DEBUG)
_LOGGER.addHandler(logging.StreamHandler())

# Suppress unnecessary debug / warning messages from Flask
os.environ['FLASK_ENV'] = 'development'
flask_logger = logging.getLogger('werkzeug')
flask_logger.setLevel(logging.ERROR)

layout = html.Div([html.H5('Hello, world!')])


def list_port_names():
    """The serial ports present now, e.g. ['COM3'] (Control tab's port list)."""
    return [p.device for p in serial.tools.list_ports.comports()]

class FWgui(object):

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

        sep = ' '
        #rest = str(full_ports[-1]).split(sep, 1)[0]
        if len(full_ports) > 0:
            rest = str(full_ports[-1]).split(sep, 1)[0]
        else:
            rest = 'none'

        self.currentport = rest

        self.controller.setportname(self.currentport)
        self.data = ''
        self.layout = []

    # Get's new data off the serial port. 
    def process_data(self):
        while not self.controller.data_queue.empty():
            self.data = self.controller.data_queue.get()
            #self.data_dict[f] = amp

    def return_layout(self):
        full_ports = list(serial.tools.list_ports.comports())
        self.portnames  = [item[0] for item in full_ports]
        self.currentport = self.controller.getportname()
        #print (self.currentport)

        self.layout = html.Div( [
                html.Link(
                    rel='stylesheet',
                    href='/static/bootstrap.min.css'
                ),
                html.Div( [
                    html.Div( [
                    # the button controls      
                    dcc.Dropdown(
                        id='name-dropdownfw',
                        options=[{'label':name, 'value':name} for name in self.portnames],
                        #placeholder = 'hello',
                        value = self.currentport,
                        clearable=False
                        ),
                    ], className='btn-group',style={'width': '40%', 'display': 'inline-block','text-align': 'center'} ),

                    html.Div( [
                    html.Button(children='Refresh ports', id='refreshportsfw', className='btn btn-outline-dark',
                                title='Look again for serial ports, e.g. after plugging in the board'),
                    ], className='btn-group',style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                    html.Div( [
                    html.Button(children='Connect', id='connectbuttonfw', type='submit',className ='btn btn-outline-dark'),
                    ], className='btn-group',style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),
   
                ], style={'width': '100%', 'display': 'inline-block'} ),

                html.P(''),

                html.Div( [
                    # the button controls      
                    html.Div( [
                    dcc.Input(
                        id='send_data',
                        placeholder='a command, e.g. m',
                        type='text',
                        value=''
                    ),
                    ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                    html.Div( [
                    html.Button(children='Send', id='send', type='submit',className ='btn btn-outline-dark'),
                    ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                    html.Div( [
                    html.Ul(id="datasent"),
                    ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                
                ], style={'width': '100%', 'display': 'inline-block'} ),

                html.Div( [
                    html.Ul(id="current_mode"),
                ], style={'width': '100%', 'display': 'inline-block','text-align': 'center'} ),

                html.P(''),

                dcc.Textarea(
                    id ='textarea', 
                    #placeholder='',
                    value='string',
                    contentEditable = False,
                    #disabled = True,
                    maxLength = 500,
                    readOnly = True,
                    rows = 10,
                    style={'width': '60%'}
                ),
                html.P('Each tab puts the board in its own mode when you open it: Time Series (a), '
                       'Spectroscopy (b), Imaging (c, d or e: 8, 16 or 32 electrodes, chosen on the tab) '
                       'and Raw (h). The mode stays as it is while recording. The box above sends any '
                       'command to the board, for advanced use: for example m shows the measurement settings.'),

                # firmware update over the USB cable (needs the Spectra bootloader)
                html.Hr(),
                html.H5('Firmware update'),
                html.P('Choose a firmware file built for the bootloader '
                       '(Firmware repo: make BOOTLOADER=1, then gcc/build_app/openeit.hex). '
                       'The dashboard pauses the connection, updates the board over USB, '
                       'and reconnects.'),
                dcc.Upload(
                    id='fw-upload',
                    children=html.Div(['Drop a .hex file here, or ', html.A('choose one')]),
                    multiple=False,
                    style={'width': '60%', 'height': '50px', 'lineHeight': '50px',
                           'borderWidth': '1px', 'borderStyle': 'dashed',
                           'borderRadius': '5px', 'textAlign': 'center'},
                ),
                html.Div(id='fw-file', style={'margin': '8px 0'}),
                html.Button(children='Update firmware', id='fw-update-button',
                            className='btn btn-outline-dark'),
                html.Div(id='fw-start-ack', style={'display': 'none'}),
                html.Div([
                    html.Progress(id='fw-progress', value='0', max='1',
                                  style={'width': '60%', 'display': 'none'}),
                    html.Div(id='fw-update-status'),
                ], style={'margin': '8px 0'}),

                dcc.Interval(
                    id='interval-component',
                    interval=PLOT_REFRESH_INTERVAL,
                    n_intervals=0
                ),

            ] )     

        @self.app.callback(
            Output('textarea', 'value'),
            [Input('interval-component', 'n_intervals')])
        def update_textbox(n):
            return self.controller.return_line()

        @self.app.callback(
            Output('datasent', 'children'),
            [Input('send', 'n_clicks')],
            [State('send_data', 'value')],
            prevent_initial_call=True)
        def senddata(n_clicks, value):
            # only the Send button sends (typing in the box does not)
            if not self.connected:
                return 'connect to send data'
            value = (value or '').strip()
            if not value:
                return ''
            is_mode = modes.mode_letter(value) is not None
            if is_mode and self.controller.serial_handler.recording:
                return 'the mode stays as it is while recording'
            if is_mode:
                self.controller.serial_write(value + '\n')
            else:   # other commands (m, r ...) leave the mode alone
                self.controller.serial_handler.write(value + '\n')
            return 'sent ' + value

        @self.app.callback(
            Output('fw-file', 'children'),
            [Input('fw-upload', 'contents')],
            [State('fw-upload', 'filename')],
            prevent_initial_call=True)
        def firmware_file(contents, filename):
            if contents is None:
                return ''
            data = base64.b64decode(contents.split(',', 1)[1])
            ok, text = self.controller.firmware.load(filename or 'file', data)
            return html.Span(text, style={'color': 'green' if ok else 'red'})

        @self.app.callback(
            Output('fw-start-ack', 'children'),
            [Input('fw-update-button', 'n_clicks')],
            prevent_initial_call=True)
        def firmware_start(n_clicks):
            self.controller.firmware.start()
            return str(n_clicks)

        @self.app.callback(
            [Output('fw-update-status', 'children'),
             Output('fw-progress', 'value'),
             Output('fw-progress', 'max'),
             Output('fw-progress', 'style'),
             Output('fw-update-button', 'disabled')],
            [Input('interval-component', 'n_intervals'),
             Input('fw-start-ack', 'children')])
        def firmware_status(n, ack):
            st = self.controller.firmware.status()
            running = st['state'] == 'running'
            colour = {'error': 'red', 'done': 'green'}.get(st['state'], 'black')
            bar = {'width': '60%', 'display': 'block' if running and st['total'] else 'none'}
            return (html.Span(st['message'], style={'color': colour}),
                    str(st['done']), str(max(st['total'], 1)), bar, running)

        @self.app.callback(
            Output('current_mode', 'children'),
            [Input('interval-component', 'n_intervals')])   
        def mode(n):
            text = modes.name(self.controller.board_mode())
            fw = self.controller.serial_getfwinfo()
            if fw:
                text += ' | firmware {} ({}), board in mode {}, {} values per line'.format(
                    fw.get('fw', '?'), fw.get('git', '?'), fw.get('mode', '?'), fw.get('n', '?'))
            elif self.controller.old_firmware():
                return [text, html.Div(OLD_FIRMWARE_NOTICE, style=OLD_FIRMWARE_STYLE)]
            return text

        @self.app.callback(
            Output(component_id='connectbuttonfw', component_property='children'),
            [Input(component_id='connectbuttonfw', component_property='n_clicks'),
            Input(component_id='name-dropdownfw', component_property='value')]
        )
        def connect(n_clicks, dropdown_value):
            # only the button connects or disconnects: choosing another port, or
            # 'Refresh ports' changing the list, must not toggle the connection
            if n_clicks is not None and dash.callback_context.triggered_id == 'connectbuttonfw':
                try: 
                    if self.connected == False:
                        print(str(dropdown_value))                     
                        self.controller.connect(str(dropdown_value))
                        return 'Disconnect' 
                    else:
                        print('disconnect')
                        self.controller.disconnect()
                        return 'Connect'
                except: 
                    print ('problem')
            if self.connected is True: 
                return 'Disconnect' 
            else:
                return 'Connect'

        @self.app.callback(
            [Output('name-dropdownfw', 'options'), Output('name-dropdownfw', 'value')],
            [Input('refreshportsfw', 'n_clicks')],
            [State('name-dropdownfw', 'value')],
            prevent_initial_call=True)
        def refresh_ports(n_clicks, current):
            ports = list_port_names()
            self.portnames = ports
            options = [{'label': name, 'value': name} for name in ports]
            if current in ports:
                value = current
            elif self.connected and current:
                value = current                 # keep showing the port in use
            else:
                value = ports[0] if ports else None
            return options, value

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


