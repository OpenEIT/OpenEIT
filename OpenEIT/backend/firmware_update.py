"""

# Copyright (c) Mindseye Biomedical LLC. All rights reserved.
# Distributed under the (new) CC BY-NC-SA 4.0 License. See LICENSE.txt for more info.

Firmware updates over the USB serial cable, for boards running the Spectra
bootloader (Firmware repo, bootloader/README.md).

The dashboard hands over its serial port for the duration: it disconnects,
spectra_flash talks to the bootloader, and the dashboard reconnects and puts
the board back in the mode it was in.
"""
import logging
import os
import tempfile
import threading
import time

import serial

from . import spectra_flash

logger = logging.getLogger(__name__)


class FirmwareUpdater:

    def __init__(self, controller):
        self._controller = controller
        self._lock = threading.Lock()
        self._thread = None
        self._image = None
        self._filename = ''
        self._status = {'state': 'idle', 'message': '', 'done': 0, 'total': 0}

    # -- image -----------------------------------------------------------

    def load(self, filename, data):
        """Check an uploaded .hex file. Returns (ok, message)."""
        if not filename.lower().endswith('.hex'):
            self._image = None
            return False, '{}: choose the .hex file (gcc/build_app/openeit.hex)'.format(filename)
        fd, path = tempfile.mkstemp(suffix='.hex')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
            image = spectra_flash.Image.load(path)
        except spectra_flash.FlashError as err:
            self._image = None
            return False, '{}: {}'.format(filename, err)
        except (ValueError, UnicodeDecodeError):
            self._image = None
            return False, '{}: not an Intel HEX file'.format(filename)
        finally:
            os.remove(path)
        problems = spectra_flash.check_app(image)
        if problems:
            self._image = None
            return False, '{}: {}'.format(filename, '; '.join(problems))
        self._image = image
        self._filename = filename
        return True, '{}: {:.1f} KB app image, ready'.format(filename, (image.hi - image.lo) / 1024)

    # -- update ----------------------------------------------------------

    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def status(self):
        with self._lock:
            return dict(self._status)

    def _set(self, **kw):
        with self._lock:
            self._status.update(kw)

    def start(self):
        """Start an update in the background. Progress via status()."""
        if self.busy():
            return
        if self._image is None:
            self._set(state='error', message='Choose a firmware .hex file first.', done=0, total=0)
            return
        handler = self._controller.serial_handler
        connected = handler.is_connected()
        port = self._controller.getportname() if connected else ''
        if 'Bluetooth' in (port or ''):
            self._set(state='error', message='Firmware updates need the USB cable, not Bluetooth.')
            return
        if not port:
            try:
                port = spectra_flash.find_port()
            except spectra_flash.FlashError as err:
                self._set(state='error', message=str(err))
                return
        mode = handler.getmode() if connected else ''
        self._set(state='running', message='Starting ...', done=0, total=0)
        self._thread = threading.Thread(target=self._run, args=(port, connected, mode), daemon=True)
        self._thread.start()

    def _log(self, text):
        logger.info('firmware update: %s', text.strip())
        self._set(message=text.strip())

    def _progress(self, done, total):
        self._set(done=done, total=total,
                  message='Writing {:,} / {:,} bytes'.format(done, total))

    def _run(self, port, reconnect, mode):
        ok = False
        try:
            if reconnect:
                self._log('Disconnecting the dashboard from {} ...'.format(port))
                self._controller.disconnect()
                time.sleep(0.5)
            ser = serial.Serial(port, spectra_flash.BAUD, timeout=0.05)
            try:
                spectra_flash.flash_app(ser, self._image, log=self._log, progress=self._progress)
            finally:
                ser.close()
            ok = True
        except spectra_flash.FlashError as err:
            self._set(state='error', message='Update failed: {}. It is safe to try again.'.format(err))
        except Exception as err:                       # serial errors, unplugged cable, ...
            logger.exception('firmware update failed')
            self._set(state='error', message='Update failed: {}. It is safe to try again.'.format(err))

        note = ''
        if reconnect:
            time.sleep(1.5)                            # bootloader window + app start
            try:
                self._controller.connect(port)
                if mode and mode.strip() and mode.strip() != 'd':
                    time.sleep(1.0)                    # let the 'v' status request go first
                    self._controller.serial_handler.write(mode.strip()[0] + '\n')
            except Exception as err:
                logger.warning('reconnect after firmware update failed: %s', err)
                note = ' Press Connect to reconnect.'
        if ok:
            self._set(state='done', message='Firmware updated with {}.{}'.format(self._filename, note))
        elif note:
            with self._lock:
                self._status['message'] += note
