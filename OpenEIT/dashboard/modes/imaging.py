"""

# Copyright (c) Mindseye Biomedical LLC. All rights reserved.
# Distributed under the (new) CC BY-NC-SA 4.0 License. See LICENSE.txt for more info.

"""
import logging
import os
import dash
from dash.dependencies import Input, Output, State
from dash import dcc
from dash import html
from dash import Patch
import time
# import plotly.plotly as py
import plotly as py
from plotly.graph_objs import *
import plotly.graph_objs as go
import plotly.figure_factory as FF
import matplotlib.cm as cm
from flask import send_from_directory
import serial.tools.list_ports
import OpenEIT.dashboard
from OpenEIT.backend import board_modes as modes
import queue
import numpy as np
import base64
#import io
#import decimal 
from plotly import exceptions, optional_imports
import plotly.colors as clrs
from plotly.graph_objs import graph_objs

PORT    = 8050
S_TO_MS = 1000
# With firmware 2.13 the board sends 8-electrode frames about every 29 ms,
# 16-electrode every 0.164 s and 32-electrode every 0.77 s. Each refresh shows
# the newest image and skips older ones, redraws nothing when nothing changed
# (a check takes a few ms), and otherwise sends only the new colours, so a
# short interval keeps up: about 32 of the 35 8-electrode frames a second.
PLOT_REFRESH_INTERVAL = 0.03 * S_TO_MS
# The histogram under the image is redrawn at most this often (seconds), so the
# browser's time goes to the image when frames come fast (8 electrodes).
HIST_MIN_PERIOD = 0.25

# _LOGGER = logging.getLogger(__name__)
# _LOGGER.setLevel(logging.DEBUG)
# _LOGGER.addHandler(logging.StreamHandler())

logger = logging.getLogger(__name__)

layout = html.Div([html.H5('Hello, world!')])
# Suppress unnecessary debug / warning messages from Flask
os.environ['FLASK_ENV'] = 'development'
flask_logger = logging.getLogger('werkzeug')
flask_logger.setLevel(logging.INFO)

class Tomogui(object):

    def __init__(self, controller, app):

        self.controller = controller
        self.app= app 

        self.n_el = self.controller.n_el
        self.algorithm = self.controller.algorithm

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

        # None = auto: colour range follows each new image until the user fixes a range.
        self.vmin = None
        self.vmax = None
        self.mode = self.controller.serial_getmode()
        # self.rsvaluemin = self.vmin
        # self.rsvaluemax = self.vmax
        self.run_file = False 

        self.n_electrodes = ['8','16','32']
        self.algorithms   = ['jac','bp','greit']
        self.img = None
        self.img_version = 0          # +1 for every new image shown
        self.img_skipped = 0          # older images dropped because a newer one was waiting
        self._last_plot_key = None
        self._last_hist_key = None
        self._last_hist_time = 0.0

    # Get's new data off the serial port. 
    def process_data(self):
        """Take the newest reconstructed image and drop any older ones still
        queued. Taking one image per refresh, as before, fell behind once the
        board sent frames faster than the refresh rate, and the picture lagged
        further and further behind the data. Returns True if there was a new one."""
        newest = None
        n = 0
        while True:
            try:
                newest = self.controller.image_queue.get_nowait()
            except queue.Empty:
                break
            n += 1
        if n == 0:
            return False
        self.img = newest
        self.img_version += 1
        self.img_skipped += n - 1
        if n > 1:
            logger.debug('imaging: showed the newest of %d queued images', n)
        return True

    @staticmethod
    def face_colors(img, simplices, colormap, vmin, vmax):
        """'rgb(r,g,b)' for each triangle, from the mean of its three corners,
        as map_z2color does one at a time (vectorised: 8-electrode frames come
        about 35 times a second)."""
        zmean = np.asarray(img, dtype=float)[np.asarray(simplices)].mean(axis=1)
        span = float(vmax - vmin) if vmax > vmin else 1.0
        t = np.clip((zmean - vmin) / span, 0.0, 1.0)
        rgb = (np.asarray(colormap(t))[:, :3] * 255 + 0.5).astype(int)
        return ['rgb({},{},{})'.format(r, g, b) for r, g, b in rgb]

    def _plot_key(self):
        """What the image depends on: an unchanged key means nothing to redraw."""
        return (self.img_version, self.color_range(), self.algorithm, self.controller.n_el)

    def set_baseline(self):
        print ('setting the baseline')
        self.controller.baseline()

    def run_file(self):
        self.run_file = True
        # this should be a bool so that self. controller.step_file is called every update interval. 
        # self.controller.step_file()

    def image_range(self):
        """Min/max of the current image, ignoring NaNs; safe fallback if empty/flat."""
        if self.img is None:
            return 0.0, 1.0
        vals = np.asarray(self.img, dtype=float).ravel()
        vals = vals[np.isfinite(vals)]
        if vals.size == 0:
            return 0.0, 1.0
        lo, hi = float(vals.min()), float(vals.max())
        if hi <= lo:
            hi = lo + 1e-9
        return lo, hi

    def color_range(self):
        if self.vmin is not None and self.vmax is not None and self.vmin < self.vmax:
            return self.vmin, self.vmax
        return self.image_range()

    def map_z2color(self,zval, colormap, vmin, vmax):
        #map the normalized value zval to a corresponding color in the colormap

        if vmin>vmax:
            raise ValueError('incorrect relation between vmin and vmax')
        t=min(max((zval-vmin)/float((vmax-vmin)),0.0),1.0)#normalize val
        R, G, B, alpha=colormap(t)
        return 'rgb('+'{:d}'.format(int(R*255+0.5))+','+'{:d}'.format(int(G*255+0.5))+\
               ','+'{:d}'.format(int(B*255+0.5))+')'

    def tri_indices(self,simplices):
        #simplices is a numpy array defining the simplices of the triangularization
        #returns the lists of indices i, j, k

        return ([triplet[c] for triplet in simplices] for c in range(3))

    def sync_dropdowns(self):
        """Show the current algorithm and electrode count when the tab is opened again."""
        def walk(node):
            if getattr(node, 'id', None) == 'algorithm-dropdown':
                node.value = self.controller.algorithm
            elif getattr(node, 'id', None) == 'electrode-dropdown':
                node.value = str(self.controller.n_el)
            children = getattr(node, 'children', None)
            if isinstance(children, (list, tuple)):
                for c in children:
                    walk(c)
            elif children is not None and hasattr(children, 'to_plotly_json'):
                walk(children)
        walk(self.layout)

    def return_layout(self):

        self.layout = html.Div( [
                # stylesheet. 
                html.Link(
                    rel='stylesheet',
                    href='/static/bootstrap.min.css'
                ),
                html.Div( [  
                    # The histogram and controls part: 
                    html.Div( [

                        html.Div( [
                            html.Div( [
                            html.P('Algorithm Settings: '),    
                            ], style={'width': '50%', 'display': 'inline-block','text-align': 'center'} ),

                            html.Div( [
                            html.Ul(id="algorithm_setting"),
                            ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                        ], style={'width': '70%', 'display': 'inline-block'} ),

                        html.Div( [
                            html.Div( [

                            dcc.Dropdown(
                                id='algorithm-dropdown',
                                options=[{'label':name, 'value':name} for name in self.algorithms],
                                placeholder = 'Select Algorithm',
                                value = self.controller._algorithm,
                                clearable = False,
                                ),
                            ], className='btn-group',style={'width': '40%', 'display': 'inline-block','text-align': 'center'} ),

                            html.Div( [
                            dcc.Dropdown(
                                id='electrode-dropdown',
                                options=[{'label':name, 'value':name} for name in self.n_electrodes],
                                placeholder = 'Electrodes',
                                value = str(self.controller._n_el),
                                clearable = False,
                                ),
                            ], className='btn-group',style={'width': '30%', 'display': 'inline-block','text-align': 'center'} ),

                        ], style={'width': '70%', 'display': 'inline-block'} ),

                        html.Div( [
                            html.P('Offline File Control: '),
                            # the offline controls 
                            html.Div( [
                 
                                dcc.Upload(id='readfromfile',children='Read File',className ='btn btn-outline-dark'),

                                html.Button(children='Step', id='stepfile', type='submit',className ='btn btn-outline-dark'),
               
                                html.Button(children='Step Back', id='stepback', type='submit',className ='btn btn-outline-dark'),
                      
                                html.Button(children='Run', id='runfile', type='submit',className ='btn btn-outline-dark'),
                  
                                html.Button(children='Reset', id='resetfilem', type='submit',className='btn btn-outline-dark'),
                
                            ], className='btn-group', style={'width': '100%', 'display': 'inline-block'} ),

                        ], style={'width': '100%', 'display': 'inline-block'} ),

                        html.Div( [
                
                            html.P('Realtime Control: '),
                  
                            html.Button(children='Baseline', id='baseline', type='submit',className ='btn btn-outline-dark'),
             
                            html.Button(children='Autoscale', id='autoscale', type='submit',className ='btn btn-outline-dark'),
                     
                            html.Div( [
                            html.Div(id='output-container-range-slider')
                            ], className='btn-group', style={'width': '100%', 'display': 'inline-block','text-align': 'center'} ),

                        ], className='btn-group',  style={'width': '100%', 'display': 'inline-block'} ),


                        html.Div(
                                id='slider-container',
                                style={'width': '100%', 'display': 'inline-block','text-align': 'center'}
                        ),
                        html.P(''),


                        ## insert sliders and things here:
                        html.Div( [

                            html.Div( [
                            html.P('Range Min: '),
                            ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                            html.Div( [
                            dcc.Input(
                                id='minimum_range',
                                placeholder='Enter',
                                style={'width': 80},
                                type='number',
                                value=None
                            ),
                            ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                     
                            html.Div( [
                                html.P('Range Max: '),
                            ], style={'width': '20%', 'display': 'inline-block','text-align': 'center'} ),

                            html.Div( [
                            dcc.Input(
                                id='maximum_range',
                                placeholder='Enter',
                                type='number',
                                style={'width': 80},
                                value=None
                            ),
                            ] , style={'width': '20%', 'display': 'inline-block','text-align': 'center'}), 
                         
                        ], style={'width': '100%', 'display': 'inline-block'} ),
                        

                        html.Div( [
                        dcc.Graph(
                            id='live-update-histogram',
                            animate=False,
                            config={
                                'displayModeBar': False
                            }
                                ),
                        ], style={'width': '100%', 'display': 'inline-block','text-align': 'center'} ),


                    ], style={'width': '40%', 'display': 'inline-block','text-align': 'center'} ),


                    html.Div( [
                        # The big image graph. 
                        dcc.Graph(
                            id='live-update-image',
                            animate=False,
                            config={
                                'displayModeBar': False
                            }
                        ),
                        # which mesh this page's figure holds ('16-jac'), so later
                        # refreshes can send only the colours; empty on a new page
                        dcc.Store(id='img-mesh'),
                        dcc.Interval(
                        id='interval-component',
                        interval=PLOT_REFRESH_INTERVAL,
                        n_intervals=0
                    ),
                    ] , style={'width': '50%', 'display': 'inline-block','text-align': 'center'}), 


                ], style={'width': '100%', 'display': 'inline-block'} ),

                html.Ul(id="afilelist",style={'display': 'none'}),
                html.Ul(id="astepfile"),
                html.Ul(id="astepback"),
                html.Ul(id="arunfile"),
                html.Ul(id="aresetfilem"),
                html.Ul(id="abaseline"),
                html.Ul(id="aautoscale"),
                html.Ul(id="a"),
                html.Ul(id="ab"),
            ] )      

        @self.app.callback(Output("afilelist", "children"),
               [Input('readfromfile', 'contents')],
              [State('readfromfile', 'filename'),
               State('readfromfile', 'last_modified')])       
        def readfile_output(contents, filename, date):
            if filename is not None:
                content_type, content_string = contents.split(',')
                decoded = base64.b64decode(content_string)
                self.controller.load_file(filename,decoded)
                self.run_file = False
                return 'file loaded'
            else: 
                return 'no file'

        @self.app.callback(
                    Output("astepfile", "children"),
                    [Input("stepfile", "n_clicks")], )
        def step_call(n_clicks):
            if n_clicks is not None:
                print ('step forward')
                self.controller.step_file()
                self.run_file = False
                return 'step'
            else: 
                return 'not step'

        @self.app.callback(
                    Output("astepback", "children"),
                    [Input("stepback", "n_clicks")], )
        def stepback_call(n_clicks):
            if n_clicks is not None:
                print ('step back')
                self.controller.step_file_back()
                self.run_file = False
                return 'step back'
            else: 
                return 'not step back'
###
        @self.app.callback(
            dash.dependencies.Output('algorithm_setting', 'children'),
            [dash.dependencies.Input('algorithm-dropdown', 'value'),
            dash.dependencies.Input('electrode-dropdown', 'value'),
            ], )
        def update_output(selected_algorithm,selected_electrodes):
            # A change of either dropdown applies at once. The call when the tab is
            # shown only reports (the tab has already put the board in its mode).
            changed = (dash.callback_context.triggered_id is not None
                       and selected_algorithm and selected_electrodes
                       and (selected_algorithm != self.controller.algorithm
                            or int(selected_electrodes) != self.controller.n_el))
            if changed and self.controller.serial_handler.recording:
                changed = False      # the mode stays as it is while recording
            if changed:
                # change the setting in firmware; only the electrode count needs the board
                if (self.controller.serial_handler.is_connected()
                        and int(selected_electrodes) != self.controller.n_el):
                    value = modes.MODE_BY_N_EL[int(selected_electrodes)]
                    data_to_send = value + '\n'
                    self.controller.serial_write(data_to_send,selected_algorithm)
                else:
                    # algorithm only, or no device (e.g. playing back a file):
                    # rebuild the reconstruction worker directly.
                    self.controller.update_algorithm(selected_algorithm, int(selected_electrodes))

            # follow the controller (also when the mode was set elsewhere, e.g. a typed command)
            if self.algorithm != self.controller.algorithm or self.n_el != self.controller.n_el:
                self.algorithm  = self.controller.algorithm
                self.n_el       = self.controller.n_el
                # if the algorithm setting is change, we need to re-initialize the whole thing.
                if self.algorithm  == 'greit':
                    self.gx,self.gy,self.ds = self.controller.greit_params()
                    self.img = self.ds # np.zeros((32,32),dtype=float)
                else:
                    self.x,self.y,self.tri,self.el_pos = self.controller.plot_params()
                    self.img = np.zeros(self.x.shape[0])

            return '{} electrodes, {}'.format(self.controller.n_el, self.controller.algorithm)

        @self.app.callback(
                    Output("arunfile", "children"),
                    [Input("runfile", "n_clicks")], )
        def runfile(n_clicks):
            if n_clicks is not None:
                self.run_file = True
                return 'runfile'
            else: 
                return 'not runfile'

        @self.app.callback(
                    Output("aresetfilem", "children"),
                    [Input("resetfilem", "n_clicks")], )
        def resetfilemarker(n_clicks):
            if n_clicks is not None:
                self.controller.reset_file()  
                self.run_file = False
                return 'reset filem'
            else: 
                return 'reset not'   

        @self.app.callback(
                    Output("abaseline", "children"),
                    [Input("baseline", "n_clicks")], )
        def baseline_data(n_clicks):
            if n_clicks is not None:
                self.set_baseline()
                return 'baseline'
            else: 
                return 'not baseline'

        @self.app.callback(
            [Output("minimum_range", "value"),
             Output("maximum_range", "value")],
            [Input("autoscale", "n_clicks")],
            prevent_initial_call=True)
        def autoscale_data(n_clicks):
            lo, hi = self.image_range()
            return round(lo, 4), round(hi, 4)

        @self.app.callback(
            Output('output-container-range-slider', 'children'),
            [Input('range-slider', 'value')],
            prevent_initial_call=True)
        def update_output(value):
            if not value or value[0] is None or value[1] is None or value[0] == value[1]:
                return dash.no_update
            self.vmin, self.vmax = min(value), max(value)
            return '({:.4g}, {:.4g})'.format(self.vmin, self.vmax)

        @self.app.callback(
            Output('slider-container', 'children'),
            [Input('minimum_range', 'value'),
             Input('maximum_range', 'value')])
        def display_controls(lo, hi):
            # Empty or invalid range -> auto mode (colour range follows the data).
            try:
                lo, hi = float(lo), float(hi)
            except (TypeError, ValueError):
                self.vmin = self.vmax = None
                return html.P('colour range: auto')
            if lo >= hi:
                self.vmin = self.vmax = None
                return html.P('colour range: auto (min must be below max)')
            self.vmin, self.vmax = lo, hi
            return html.Div(dcc.RangeSlider(
                id='range-slider', min=lo, max=hi, step=(hi - lo) / 100.0,
                value=[lo, hi], marks=None,
                tooltip={'placement': 'bottom', 'always_visible': False}))

        @self.app.callback(
            [Output('live-update-image', 'figure'), Output('img-mesh', 'data')],
            [Input('interval-component', 'n_intervals')],
            [State('img-mesh', 'data')])
        def update_graph_scatter(n, shown):
            # update the data queue. 
            if self.run_file is True: 
               if self.controller.step_file():
                  print ('stepped the file')
                  # self.process_data()
               else: 
                    self.run_file = False

            self.mode = self.controller.serial_getmode()
            if 'c' in self.mode or 'd' in self.mode or 'e' in self.mode: # and self.run_file is False:
                self.process_data()

            # nothing new since the last drawing: leave the browser's figure as it is
            key = self._plot_key()
            if self.algorithm == 'greit':
                mesh_id = '{}-greit'.format(self.controller.n_el)
            else:
                # The mesh itself, read once here and used for the whole drawing.
                # After the electrode count changes, the controller switches n_el
                # at once but its mesh only when the new reconstruction is set
                # up, so a label from the settings could name a mesh the figure
                # does not have, and colours would land on the wrong triangles.
                mx, my, mtri, mel = self.controller.plot_params()
                mtri = np.asarray(mtri)
                mesh_id = '{}-{}-{}-{}'.format(self.algorithm, len(mx), len(mtri), int(mtri.sum()))
            if shown == mesh_id and key == self._last_plot_key:
                return dash.no_update, dash.no_update
            self._last_plot_key = key

            if self.algorithm  == 'greit':
                self.gx,self.gy,self.ds = self.controller.greit_params()

                # If algorithm is GREIT 
                layout = go.Layout(
                    width = 500,
                    height = 500,
                    # title = "EIT reconstruction",
                    xaxis = dict(
                      #nticks = 10,
                      domain = [0.0, 0.0],
                      showgrid=False,
                      zeroline=False,
                      showline=False,
                      ticks='',
                      showticklabels=False,
                      # autorange = 'reversed',
                      # title='EIT',
                    ),
                    yaxis = dict(
                      scaleanchor = "x",
                      domain = [0, 0.0],
                      showgrid=False,
                      zeroline=False,
                      showline=False,
                      ticks='',
                      showticklabels=False,
                      # autorange = 'reversed',
                    ),
                    showlegend= False
                )

                data = [
                    go.Heatmap(
                        z=self.img,
                        colorscale='Jet',
                        zmin=self.color_range()[0], zmax=self.color_range()[1],
                        colorbar=dict(
                                #title='Colorbar',
                                lenmode = 'fraction',
                                len = 1.0,
                                x=1.2,
                                y = 0.5
                            ),
                    )
                ]
            else: 

                camera = dict(
                    up=dict(x=0, y=0, z=1),
                    center=dict(x=0, y=0, z=0),
                    eye=dict(x=0.0, y=0.0, z=2.5)
                )

                noaxis=dict(showbackground=False,
                            showline=False,
                            zeroline=False,
                            showgrid=False,
                            showticklabels=False,
                            title=''
                          )

                layout = go.Layout(
                         width=800,
                         height=800,
                         scene=dict(
                            xaxis=noaxis,
                            yaxis=noaxis,
                            zaxis=noaxis,
                            aspectratio=dict(
                                x=1.0,
                                y=1.0,
                                z=0.0),
                            camera =camera,
                            )
                        )

                self.x, self.y, self.tri, self.el_pos = mx, my, mtri, mel
                simplices = mtri
                colormap = cm.plasma # specify the colormap
                img = self.img
                if img is None or len(img) != len(mx):
                    # no image yet, or one made on the previous mesh: draw the
                    # mesh with a placeholder until an image for it arrives
                    img = np.zeros(len(mx))
                    img[1] = 2.0
                    self._last_plot_key = None      # draw again on the next refresh

                lo, hi = self.color_range()
                facecolor = self.face_colors(img, simplices, colormap, lo, hi)

                # Same mesh as the figure this page already has: send only the
                # new colours instead of the whole figure (35 KB at 16 electrodes).
                if shown == mesh_id:
                    patch = Patch()
                    patch['data'][0]['facecolor'] = facecolor
                    return patch, dash.no_update

                I,J,K=self.tri_indices(simplices)
                self.zoro = np.zeros(len(mx))

                data = [
                    go.Mesh3d(x=mx,y=my,z=self.zoro,facecolor = facecolor,i=I,j=J,k=K,name='')
                ]

            return {'data': data, 'layout': layout}, mesh_id

        @self.app.callback(
            Output('live-update-histogram', 'figure'),
            [Input('interval-component', 'n_intervals')])
        def update_graph_scatter(n):
            key = self._plot_key()
            if n and key == self._last_hist_key:
                return dash.no_update
            now = time.monotonic()
            if n and now - self._last_hist_time < HIST_MIN_PERIOD:
                return dash.no_update       # drawn on a later refresh
            self._last_hist_key = key
            self._last_hist_time = now

            flatimg = [0,1,0]
            #data = [go.Histogram(x=flatimg)]
            if self.algorithm == 'greit':
                # print ('algorithm is greit')
                # self.gx,self.gy,self.ds = self.controller.greit_params()
                # self.img = self.ds 
                if self.img is None:
                    self.img = np.zeros((32,32),dtype=float)
                    nanless = self.img[~np.isnan(self.img)]
                    flatimg = (nanless).flatten()
                else: 
                    nanless = self.img[~np.isnan(self.img)]
                    flatimg = (nanless).flatten()
            else: 
                self.x,self.y,self.tri,self.el_pos = self.controller.plot_params()
                if self.img is not None:
                    flatness = np.array(self.img).ravel()
                    nanless = flatness[~np.isnan(flatness)]
                    flatimg = (nanless).flatten()

                else: 
                    print ('nothing to histogram yet')
                    flatimg = [0,1,0]
            data = [go.Histogram(x=flatimg)]

            layout = go.Layout(
                title='Histogram',
                width=500,
                height=300,
                xaxis=dict(
                    title='Amplitudes',
                    type='linear',
                    autorange=True
                ),
                yaxis=dict(
                    title='Frequency',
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

