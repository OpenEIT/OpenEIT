"""

# Copyright (c) Mindseye Biomedical LLC. All rights reserved.
# Distributed under the (new) CC BY-NC-SA 4.0 License. See LICENSE.txt for more info.

"""
# Serial handler class.
from __future__ import absolute_import
from sys import platform
import time
import threading
import logging
import serial
import serial.threaded
import uuid

import os 

if platform == "linux" or platform == "linux2":
    # linux
    from OpenEIT.backend.bluetooth import Adafruit_BluefruitLE
    from OpenEIT.backend.bluetooth.Adafruit_BluefruitLE.services import UART
elif platform == "darwin_xx":
    # OS X
    import objc
    from PyObjCTools import AppHelper    
    from OpenEIT.backend.bluetooth import Adafruit_BluefruitLE
    from OpenEIT.backend.bluetooth.Adafruit_BluefruitLE.services import UART
elif platform == "win32":
    print ('windows users')

# Define service and characteristic UUIDs used by the UART service.
UART_SERVICE_UUID = uuid.UUID('6E400001-B5A3-F393-E0A9-E50E24DCCA9E')
TX_CHAR_UUID      = uuid.UUID('6E400002-B5A3-F393-E0A9-E50E24DCCA9E')
RX_CHAR_UUID      = uuid.UUID('6E400003-B5A3-F393-E0A9-E50E24DCCA9E')

logger = logging.getLogger(__name__)


def deliver_each_line(ser):
    """Ask a Windows FTDI USB serial port to pass each line on as soon as it ends.

    The board prints its values while it measures, so the data never pauses
    for the driver's 16 ms latency timer, and the PC received nothing until a
    4 KB USB block had filled: three 16-electrode frames at a time, every half
    second, so the Imaging tab could show only about 2 images a second. With
    the newline as the FTDI event character, the chip sends its buffer at the
    end of every line, and frames arrive one by one as the board sends them.
    Returns True if it was set. Other systems and drivers are left as they are.
    """
    if platform != 'win32':
        return False
    try:
        import ctypes
        from serial import win32
        dcb = win32.DCB()
        if not win32.GetCommState(ser._port_handle, ctypes.byref(dcb)):
            return False
        dcb.EvtChar = b'\n'
        if not win32.SetCommState(ser._port_handle, ctypes.byref(dcb)):
            return False
        EV_RXFLAG = 0x0002          # enables the event character
        return bool(ctypes.windll.kernel32.SetCommMask(ser._port_handle, EV_RXFLAG))
    except Exception as err:        # not fatal: frames then arrive in blocks
        logger.warning('could not set the line event character: %s', err)
        return False


def parse_any_line(line, mode):  

    items = []
    if 'a' in mode:
        for item in line.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                items.append(float(item))
            except ValueError:
                return None
    elif 'b' in mode:
        try:  
            _, data = line.split(":", 1)
        except ValueError:
            return None

        for item in data.split(";"):
            item = item.strip()
            if not item:
                continue
            try:
                items.append(float(item))
            except ValueError:
                return None
    else:
        try:  
            _, data = line.split(":", 1)
        except ValueError:
            return None

        for item in data.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                items.append(float(item))
            except ValueError:
                return None

    return items


STATUS_PREFIX = '#OpenEIT'


def parse_status_line(line):
    """Parse a firmware status line into a dict, or return None.

    Firmware 2.0.0+ prints, at boot, after each mode change and on 'v':
        #OpenEIT fw=2.0.0 git=5eff0ee mode=d n=192
    n is the number of values per data line in that mode.
    """
    line = line.strip()
    if not line.startswith(STATUS_PREFIX):
        return None
    info = {}
    for token in line[len(STATUS_PREFIX):].split():
        if '=' in token:
            key, value = token.split('=', 1)
            info[key] = value
    try:
        info['n'] = int(info['n'])
    except (KeyError, ValueError):
        info['n'] = None
    return info


class SerialHandler:

    def __init__(self, queue):
        self._connection_lock = threading.Lock()
        self._reader_thread = None
        self._queue = queue
        #self._mpqueue = Queue()
        self._recording_lock = threading.Lock()
        self._recording = False
        self._record_file = None
        self._bytestream = ''
        self._record_lines = []
        self.record_fw_info = {}
        # self._data_type = data_type
        self._mode = 'd' # mode
        # Firmware status (from the "#OpenEIT ..." line); empty for older firmware.
        self.fw_info = {}
        self._dropped_frames = 0
        self._connect_time = None     # when the port was opened
        self._lines_seen = 0          # lines received since then
        # Last raw ADC capture (reply to the firmware's 'r' command, fw 2.1.0+)
        self._raw_lock = threading.Lock()
        self._raw_event = threading.Event()
        self._raw_header = None
        self.raw_capture = None      # (header dict, list of codes, time received)
        self.raw_error = None        # last '#ERR ...' line
        self.meas_line = None        # last '#MEAS ...' line (reply to a bare 'm')

        self.raw_text = 'streamed data'
        if platform == "darwin_xx":
            # Get the BLE provider for the current  platform.
            self.ble = Adafruit_BluefruitLE.get_provider()
        # add these into the main scope of Serial handler instead of the BLE Class handler. 
        self.ble_line = ''
        self.get_line_lock = 0 
        self.device = ''
        self.stoprequest = threading.Event()

    def is_connected(self):
        with self._connection_lock:
            return self._reader_thread is not None

    def return_last_line(self):
        with self._connection_lock:
            return self.raw_text

    # this needs updating to have a bluetooth method separate from the reader_thread serial method. 
    def disconnect(self):
        with self._connection_lock:
            if self._reader_thread is None:
                return

            self._reader_thread.close()
            self._reader_thread = None

    def write(self, text):
        self._reader_thread.write(text.encode())

    def setmode(self, mode):
        self._mode = mode

    def getmode(self):
        return self._mode

    def get_fw_info(self):
        return dict(self.fw_info)

    def old_firmware(self, wait=3.0):
        """True when the board sends data but no status line: the original
        firmware, from before 2.0.0 (the gcc port), which ignores 'v'. Firmware
        2.0.0 and later answers the 'v' sent on connecting at once."""
        return (self.is_connected() and not self.fw_info and self._lines_seen > 0
                and self._connect_time is not None
                and time.time() - self._connect_time > wait)

    def handle_status_or_data(self, line):
        """Handle one received line: a status line updates fw_info, a data
        line is parsed and queued if its length matches the firmware's n."""
        self._lines_seen += 1
        info = parse_status_line(line)
        if info is not None:
            if info != self.fw_info:
                logger.info('firmware status: %s', line.strip())
            self.fw_info = info
            self._dropped_frames = 0
            return None

        res = parse_any_line(line, self._mode)
        if res is None:
            return None

        expected = self.fw_info.get('n')
        fw_mode = self.fw_info.get('mode')
        if expected and fw_mode and fw_mode in self._mode and len(res) != expected:
            self._dropped_frames += 1
            if self._dropped_frames == 1 or self._dropped_frames % 100 == 0:
                logger.warning('dropped frame with %d values; firmware %s mode %s sends %d '
                               '(%d dropped so far)', len(res), self.fw_info.get('fw'),
                               fw_mode, expected, self._dropped_frames)
            return None
        return res

    def handle_raw_line(self, line):
        """Keep the firmware's reply to an 'r' command:
            #RAW fw=2.7.4 mode=d i=0 el=0,16,8,9 ch=TIA+AN_A fs=160000 ... gain=1.494
            #RAWDATA -12,431,...          (signed ADC codes)
        or an '#ERR ...' line, and the '#MEAS ...' reply to 'm'. Returns True
        if the line was one of these."""
        line = line.strip()
        if line.startswith('#MEAS'):
            self.meas_line = line
            return True
        if line.startswith('#RAWDATA'):
            with self._raw_lock:
                header, self._raw_header = self._raw_header, None
                try:
                    data = [int(v) for v in line.split(None, 1)[1].split(',')]
                except (IndexError, ValueError):
                    data = None
                if header is not None and data:
                    self.raw_capture = (header, data, time.time())
                else:
                    self.raw_error = '#ERR raw capture line could not be read'
            self._raw_event.set()
            return True
        if line.startswith('#RAW'):
            header = {}
            for token in line.split()[1:]:
                if '=' in token:
                    key, value = token.split('=', 1)
                    header[key] = value
            with self._raw_lock:
                self._raw_header = header
            return True
        if line.startswith('#ERR'):
            with self._raw_lock:
                self.raw_error = line
            self._raw_event.set()
            return True
        return False

    def request_raw(self, command, timeout=5.0):
        """Send an 'r ...' command and wait for its capture.
        Returns (header, data, None) or (None, None, error text)."""
        with self._raw_lock:
            self._raw_event.clear()
            self.raw_capture = None
            self.raw_error = None
            self._raw_header = None
        self.write(command.strip() + '\n')
        if not self._raw_event.wait(timeout):
            return None, None, 'no reply within {:.0f} s'.format(timeout)
        with self._raw_lock:
            if self.raw_capture is not None:
                header, data, _ = self.raw_capture
                return header, data, None
            return None, None, self.raw_error

    def getbytes(self):
        return self._bytestream

    def connect(self, port_selection):
        with self._connection_lock:
            if self._reader_thread is not None:
                raise RuntimeError("serial already connected")

            print('connecting to: ', port_selection)
            self.fw_info = {}
            self._connect_time = time.time()
            self._lines_seen = 0

            if 'Bluetooth' in port_selection:
                #print ('Bluetooth Callback')
                # Initialize the BLE system.  MUST be called before other BLE calls!
                #self.ble.initialize()
                print ('initializing')
            else: 
                # configure the serial connection
                ser = serial.Serial()
                ser.port = port_selection
                ser.baudrate = 115200
                ser.bytesize = serial.EIGHTBITS
                ser.parity = serial.PARITY_NONE
                ser.stopbits = serial.STOPBITS_ONE
                ser.timeout = None
                ser.xonxoff = False
                ser.rtscts = False
                ser.dsrdtr = False
                ser.writeTimeout = 2

                try:
                    ser.open()
                    deliver_each_line(ser)
                    # on connect, write the mode from the config file. 
                    #ser.write(self._mode.encode())
                    #print ('writing mode to device')

                except serial.SerialException:
                    print ('could not connect')
                    logger.error('Cannot connect to %s', port_selection)
                    raise

            serialhandler = self

            class LineReader(serial.threaded.LineReader):

                TERMINATOR = b'\n'
                def data_received(self, data):
                    # Firmware may end lines with \r, \n or \r\n - treat any of them as a line end.
                    self.buffer.extend(data.replace(b'\r', b'\n'))
                    while b'\n' in self.buffer:
                        packet, self.buffer = self.buffer.split(b'\n', 1)
                        if packet.strip():
                            self.handle_packet(bytes(packet))


                def connection_made(self, transport):
                    serialhandler._connected = True
                    super().connection_made(transport)
                    logger.info('connection made now')
                    # Ask the firmware for its status line. Firmware before 2.0.0
                    # ignores 'v'.
                    try:
                        transport.write(b'v\n')
                    except Exception as err:
                        logger.warning('could not request firmware status: %s', err)

                def handle_line(self, line):
                    # XXX: we should not record the raw stream but the
                    # parsed data
                    # print (line)
                    serialhandler.raw_text = line

                    with serialhandler._recording_lock:
                        if serialhandler._recording:
                            # serialhandler._record_file.write(line + "\n")
                            serialhandler._bytestream = serialhandler._bytestream + line + '\n'
                            serialhandler._record_lines.append((time.time(), line))

                    if serialhandler.handle_raw_line(line):
                        return
                    res = serialhandler.handle_status_or_data(line)
                    if res is not None:
                        serialhandler._queue.put(res)

                def connection_lost(self, exc):
                    if exc is not None:
                        logger.error('connection lost %s', str(exc))
                    else:
                        logger.info('connection lost')

                    with serialhandler._connection_lock:
                        if serialhandler._reader_thread is self:
                            serialhandler._reader_thread = None

            class bleThread(threading.Thread):

                def __init__(self, blehandle, queue):
                    super().__init__()
                    # Get the BLE provider for the current platform.
                    self._queue = queue
                    self.ble = blehandle
                    self.uart = None
                    # so we can process line reading 
                    self.ble_line = ''
                    self.get_line_lock = 0 
                    self.device = ''
                    self.stoprequest = threading.Event()

                def run(self):

                    while not self.stoprequest.isSet():

                        self.ble = Adafruit_BluefruitLE.get_provider()
                        self.ble.initialize()
                        # Clear any cached data because both bluez and CoreBluetooth have issues with
                        # caching data and it going stale.
                        self.ble.clear_cached_data()
                        adapter = self.ble.get_default_adapter()
                        adapter.power_on()

                        print('Using adapter: {0}'.format(adapter.name))
                        # Disconnect any currently connected UART devices.  Good for cleaning up and
                        # starting from a fresh state.
                        print('Disconnecting any connected UART devices...')
                        UART.disconnect_devices()

                        # Scan for UART devices.
                        print('Searching for UART device...')
                        try:
                            adapter.start_scan()
                            # Search for the first UART device found (will time out after 60 seconds
                            # but you can specify an optional timeout_sec parameter to change it).
                            self.device = UART.find_device()
                            if self.device is None:
                                raise RuntimeError('Failed to find UART device!')
                        finally:
                            # Make sure scanning is stopped before exiting.
                            adapter.stop_scan()

                        print('Connecting to ', self.device.name)
                        self.device.connect()  # Will time out after 60 seconds, specify timeout_sec parameter
                                               # to change the timeout.

                        # Once connected do everything else in a try/finally to make sure the device
                        # is disconnected when done.
                        try:
                            # Wait for service discovery to complete for the UART service.  Will
                            # time out after 60 seconds (specify timeout_sec parameter to override).
                            print('Discovering services...')
                            UART.discover(self.device)
                            # Once service discovery is complete create an instance of the service
                            # and start interacting with it.
                            self.uart = UART(self.device)
                            serialhandler._connected = True
                            logger.info('connection made now')
                            charline = ''
                            def handle_line(data):
                                # print ('handling the line')
                                # print (data)
                                serialhandler.raw_text = data
                                with serialhandler._recording_lock:
                                    if serialhandler._recording:
                                        # logger.info("serialhandler._recording")
                                        # serialhandler._record_file.write(data + "\n")
                                        serialhandler._bytestream = serialhandler._bytestream + data + ('' if data.endswith('\n') else '\n')

                                res = parse_any_line(data,serialhandler._mode)

                                if res is not None:
                                    self._queue.put(res)

                            while self.device.is_connected: 
                                if self.uart is not None: 
                                    newdata=self.uart.read(timeout_sec=1)
                                    if newdata is None:
                                        print('Received None: {0}'.format(newdata))
                                    else: 
                                        characters = newdata.decode()
                                        if "\r" in characters: 
                                            charline = charline+characters
                                            handle_line(charline)
                                            charline = ''
                                        else: 
                                            charline = charline+characters
                        finally:
                            logger.info('device disconnecting')
                            try:
                                serialhandler._connected = False
                                print('changed state')
                                self.stoprequest.set()
                                self.device.disconnect()
                                print ('disconnected device')
                            except: 
                                print ('disconnecting problem')
                                          
                def close(self):
                    try: 
                        #UART.disconnect_devices()  
                        serialhandler._connected =False
                        self.stoprequest.set()
                        self.device.disconnect()
                        logger.info('connection lost')
                    except: 
                        print ('problem disconnecting the bluetooth')
                    # with serialhandler._connection_lock:
                    #     if serialhandler._reader_thread is self:
                    #         serialhandler._reader_thread = None
                    # self.stopper.set()

                def write(self,text):
                    if self.uart is not None: 
                        with self._queue.mutex:
                            self._queue.queue.clear()
                        self.uart.write(text)
                    else: 
                        print ('there is no uart connected')

            if 'Bluetooth' in port_selection: 

                self._reader_thread = bleThread(self.ble,self._queue)
                self._reader_thread.daemon = True
                self._reader_thread.start() 

            else: 
                self._reader_thread = serial.threaded.ReaderThread(
                    ser,
                    LineReader
                )
                # start the reader thread
                self._reader_thread.start()
                self._reader_thread.connect()

    @property
    def recording(self):
        with self._recording_lock:
            return self._recording

    def start_recording(self):
        with self._recording_lock:
            print('recording started!!')
            timestr = time.strftime("%Y%m%d-%H%M%S")
            self._recording = True
            # self._record_file = open('data_' + timestr + '.txt', 'a')
            self._bytestream = ''
            self._record_lines = []                  # (time received, line), for the EIDORS export
            self.record_fw_info = dict(self.fw_info)  # firmware and mode when recording started

    def get_record_lines(self):
        with self._recording_lock:
            return list(self._record_lines)

    def stop_recording(self):
        with self._recording_lock:
            print('recording stopped')
            self._recording = False
            # self._record_file.close()
