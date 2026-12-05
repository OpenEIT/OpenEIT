#!/usr/bin/env python3
# Vendored from the OpenEIT Firmware repo (bootloader/spectra_flash.py).
# Keep the two copies the same: fix bugs there first, then copy here.
"""Serial firmware updater for Spectra / OpenEIT (ADuCM350).

Talks to either
  * the Spectra UART bootloader (bootloader/bootloader.c), entered from the
    running app with the 'u' command - works on Spectra V3 and V4, no buttons;
  * the ADuCM350 ROM serial downloader (AN-1262), entered on Spectra V4 by
    holding BOOT and tapping RESET (--rom).

Usage (the port can be left out: the tool picks the board's FTDI port)
  python spectra_flash.py flash ../gcc/build_app/openeit.hex
  python spectra_flash.py flash COM3 ../gcc/build_app/openeit.hex
  python spectra_flash.py flash --rom build/spectra_full.hex
  python spectra_flash.py info                 (or info --rom)
  python spectra_flash.py check ../gcc/build_app/openeit.hex
  python spectra_flash.py merge build/spectra_bl.hex app.hex -o full.hex

The dashboard can call flash_app() / flash_rom() directly with an open
serial.Serial (115200 8N1). Close any other program using the port first.

Needs pyserial (pip install pyserial) for the serial commands; check and
merge need only the standard library.
"""
import argparse
import sys
import time
import zlib

# Flash map - keep in step with bl_shared.h
BL_BASE, BL_SIZE = 0x00000, 0x04000
BL_INFO_ADDR, BL_INFO_MAGIC = 0x00800, 0x4C42534D
APP_BASE, APP_END = 0x04000, 0x3E000
PAGE = 0x800
PROTECT_LO, PROTECT_HI = 0x5F800, 0x60000      # last flash-1 page: SWD-disable + keys
FLASH_END = 0x60000

ACK, BEL = 0x06, 0x07
CHUNK = 248                                     # <= 250, multiple of 8
BAUD = 115200


class FlashError(Exception):
    pass


# ----------------------------------------------------------------------------
# Images

class Image:
    """Sparse byte image: {address: byte}."""

    def __init__(self, mem=None):
        self.mem = dict(mem or {})

    @classmethod
    def load(cls, path, base=None):
        if path.lower().endswith('.bin'):
            if base is None:
                raise FlashError('a .bin file needs --addr (e.g. 0x4000)')
            data = open(path, 'rb').read()
            return cls({base + i: b for i, b in enumerate(data)})
        mem, upper = {}, 0
        with open(path) as f:
            for ln, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                if not line.startswith(':'):
                    raise FlashError(f'{path}:{ln}: not Intel HEX')
                raw = bytes.fromhex(line[1:])
                if sum(raw) & 0xFF:
                    raise FlashError(f'{path}:{ln}: bad record checksum')
                n, addr, rtype, data = raw[0], (raw[1] << 8) | raw[2], raw[3], raw[4:4 + raw[0]]
                if rtype == 0:
                    for i, b in enumerate(data):
                        mem[upper + addr + i] = b
                elif rtype == 1:
                    break
                elif rtype == 2:
                    upper = int.from_bytes(data, 'big') << 4
                elif rtype == 4:
                    upper = int.from_bytes(data, 'big') << 16
        if not mem:
            raise FlashError(f'{path}: no data')
        return cls(mem)

    def save_hex(self, path):
        out, upper = [], None

        def rec(rtype, addr, data):
            body = bytes([len(data), (addr >> 8) & 0xFF, addr & 0xFF, rtype]) + data
            return ':' + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()

        addrs = sorted(self.mem)
        i = 0
        while i < len(addrs):
            start = addrs[i]
            run = [self.mem[start]]
            while (i + len(run) < len(addrs) and addrs[i + len(run)] == start + len(run)
                   and len(run) < 16 and ((start + len(run)) & 0xFFFF) != 0):
                run.append(self.mem[start + len(run)])
            if start >> 16 != upper:
                upper = start >> 16
                out.append(rec(4, 0, upper.to_bytes(2, 'big')))
            out.append(rec(0, start & 0xFFFF, bytes(run)))
            i += len(run)
        out.append(':00000001FF')
        with open(path, 'w') as f:
            f.write('\n'.join(out) + '\n')

    @property
    def lo(self):
        return min(self.mem)

    @property
    def hi(self):
        return max(self.mem) + 1

    def word(self, a):
        return int.from_bytes(bytes(self.mem.get(a + i, 0xFF) for i in range(4)), 'little')

    def span(self, lo, hi):
        return bytes(self.mem.get(a, 0xFF) for a in range(lo, hi))

    def merged(self, other):
        clash = set(self.mem) & set(other.mem)
        if clash:
            raise FlashError(f'images overlap at 0x{min(clash):05X}')
        m = dict(self.mem)
        m.update(other.mem)
        return Image(m)


def _check_vectors(img, base, problems):
    sp, pc = img.word(base), img.word(base + 4)
    if not (0x20000000 < sp <= 0x20004000 or 0x20040000 < sp <= 0x20044000) or sp & 3:
        problems.append(f'initial SP 0x{sp:08X} at 0x{base:05X} is not in RAM')
    if not (pc & 1) or (pc & ~1) not in img.mem:
        problems.append(f'reset vector 0x{pc:08X} at 0x{base + 4:05X} is not a Thumb address in the image')


def check_app(img):
    """Image built with BOOTLOADER=1: everything inside [0x4000, 0x3E000)."""
    p = []
    if img.lo < APP_BASE:
        p.append(f'data at 0x{img.lo:05X}: this looks like a standalone build. '
                 'Rebuild with  make BOOTLOADER=1  (app at 0x4000).')
    if img.hi > APP_END:
        p.append(f'data up to 0x{img.hi:05X}, past the app area end 0x{APP_END:05X}')
    if not p:
        _check_vectors(img, APP_BASE, p)
    return p


def check_bootloader(img):
    p = []
    if img.lo < BL_BASE or img.hi > BL_BASE + BL_SIZE:
        p.append(f'bootloader spans 0x{img.lo:05X}-0x{img.hi:05X}, must fit 0x0000-0x3FFF')
    _check_vectors(img, BL_BASE, p)
    if img.word(BL_INFO_ADDR) != BL_INFO_MAGIC:
        p.append('no bootloader info block at 0x800')
    p += _check_page0(img)
    return p


def check_full(img):
    """Anything written through the ROM loader (bootloader+app, or a standalone app)."""
    p = []
    _check_vectors(img, 0, p)
    p += _check_page0(img)
    bad = [a for a in img.mem if PROTECT_LO <= a < PROTECT_HI and img.mem[a] != 0xFF]
    if bad:
        p.append(f'data in the protection page at 0x{min(bad):05X}: would lock out SWD. Refusing.')
    if img.hi > FLASH_END:
        p.append(f'data past the end of flash (0x{img.hi:05X})')
    return p


def _check_page0(img):
    p = []
    for a in (0x7F8, 0x7FC):
        w = img.word(a)
        if w != 0xFFFFFFFF:
            p.append(f'0x{a:03X} = 0x{w:08X}: must be erased or the boot kernel refuses to start')
    return p


# ----------------------------------------------------------------------------
# Protocol

class Loader:
    def __init__(self, ser, log=print):
        self.ser = ser
        self.log = log
        self.ident = b''

    @property
    def is_rom(self):
        return self.ident.startswith(b'ADuCM')

    def _read_until_id(self, deadline, poke, interval=0.25):
        buf = b''
        nxt = 0.0
        while time.monotonic() < deadline:
            now = time.monotonic()
            if now >= nxt:
                poke()
                nxt = now + interval
            buf += self.ser.read(self.ser.in_waiting or 1)
            for tag in (b'SPECTRA-BL', b'ADuCM'):
                i = buf.find(tag)
                if i >= 0 and len(buf) >= i + 24:
                    self.ident = buf[i:i + 24]
                    time.sleep(0.15)                 # let repeated IDs arrive, then drop them
                    self.ser.reset_input_buffer()
                    return self.ident
        raise FlashError('no reply from a loader')

    def sync(self, timeout=10.0, enter_from_app=True, interval=0.25):
        """Get a loader's attention. With enter_from_app, first ask the running
        app to jump into the bootloader."""
        self.ser.reset_input_buffer()
        deadline = time.monotonic() + timeout
        if enter_from_app:
            self._enter_from_app(deadline)

        def poke():
            self.ser.write(b'\x08')                     # autobaud / sync character

        ident = self._read_until_id(deadline, poke, interval)
        return ident.decode('ascii', 'replace').strip()

    def _enter_from_app(self, deadline):
        # The app's UART driver has a 2-byte receive buffer, read only between
        # measurement frames; a third byte before then locks the driver up
        # (uart.c: while(1) on overflow). So send exactly "u\n" and nothing
        # else until the app has answered.
        self.ser.write(b'u\n')
        buf = b''
        end = min(deadline, time.monotonic() + 8.0)
        while time.monotonic() < end:
            buf += self.ser.read(self.ser.in_waiting or 1)
            if b'#BOOTLOADER' in buf:
                time.sleep(0.1)                         # app drains its UART, jumps
                self.ser.reset_input_buffer()
                return
            if b'#ERR' in buf:
                raise FlashError('the firmware answered "no bootloader": this board needs the '
                                 'one-time J-Link install (bootloader/: make flash-full)')
            buf = buf[-64:]
        self.log('  no "#BOOTLOADER" reply from the app; trying the bootloader directly')

    def command(self, cmd, value, data=b'', timeout=2.0, extra=0, retries=2):
        n = 5 + len(data)
        if not 5 <= n <= 255:
            raise ValueError('packet too long')
        body = bytes([n, ord(cmd)]) + value.to_bytes(4, 'big') + bytes(data)
        pkt = b'\x07\x0e' + body + bytes([(-sum(body)) & 0xFF])
        for attempt in range(retries + 1):
            self.ser.write(pkt)
            r = self._read(1, timeout)
            if r == bytes([ACK]):
                if extra:
                    more = self._read(extra, timeout)
                    if len(more) != extra:
                        raise FlashError(f"'{cmd}' reply cut short")
                    return more
                return b''
            if r == bytes([BEL]):
                raise FlashError(f"loader refused '{cmd}' at 0x{value:05X}")
            # nothing back: line noise or a lost byte; packets are safe to repeat
        raise FlashError(f"no answer to '{cmd}' at 0x{value:05X}")

    def _read(self, n, timeout):
        deadline = time.monotonic() + timeout
        out = b''
        while len(out) < n and time.monotonic() < deadline:
            out += self.ser.read(n - len(out))
        return out

    def erase(self, addr, pages):
        # 0 pages = mass erase (ROM: whole user flash; bootloader: app area)
        t = 3.0 + 0.1 * (pages or 192)
        self.command('E', addr, bytes([pages]), timeout=t, retries=0)

    def write(self, addr, data):
        self.command('W', addr, data)

    def crc(self, addr, length):
        r = self.command('C', addr, length.to_bytes(4, 'big'), timeout=5.0, extra=4)
        return int.from_bytes(r, 'big')

    def reset(self):
        try:
            self.command('R', 1, timeout=1.0, retries=0)
        except FlashError:
            pass


def _chunks(img, lo, hi, last_lo, last_hi):
    """(addr, data) chunks covering [lo, hi), all-0xFF chunks skipped, the
    [last_lo, last_hi) region (vector page) sent last."""
    first, last = [], []
    for a in range(lo, hi, CHUNK):
        data = img.span(a, min(a + CHUNK, hi))
        data += b'\xff' * (-len(data) % 4)
        if data.count(0xFF) == len(data):
            continue
        (last if last_lo <= a < last_hi else first).append((a, data))
    return first + last


def _write_all(ld, chunks, progress):
    total = sum(len(d) for _, d in chunks)
    done = 0
    for a, d in chunks:
        ld.write(a, d)
        done += len(d)
        progress(done, total)


def _bar(log):
    state = {'t': 0}

    def progress(done, total):
        now = time.monotonic()
        if done == total or now - state['t'] > 0.2:
            state['t'] = now
            pct = 100 * done // max(total, 1)
            sys.stdout.write(f'\r  writing {done}/{total} bytes  {pct:3d}%')
            sys.stdout.flush()
            if done == total:
                sys.stdout.write('\n')
    return progress if log is print else (lambda d, t: None)


def flash_app(ser, img, log=print, progress=None, enter_from_app=True, sync_timeout=10.0):
    """Program an app image (built with BOOTLOADER=1) through the Spectra
    bootloader. ser: open serial.Serial at 115200."""
    probs = check_app(img)
    if probs:
        raise FlashError('; '.join(probs))
    progress = progress or _bar(log)
    ld = Loader(ser, log)
    log('waiting for the bootloader ...')
    ident = ld.sync(sync_timeout, enter_from_app)
    log(f'  {ident}')
    if ld.is_rom:
        raise FlashError('this is the ROM loader (BOOT held at reset); use --rom with a full image')

    lo = APP_BASE
    hi = (img.hi + PAGE - 1) // PAGE * PAGE
    pages = (hi - lo) // PAGE
    log(f'erasing 0x{lo:05X}-0x{hi:05X} ({pages} pages) ...')
    ld.erase(lo, pages)                     # vector page goes first, so a cut-off
    _write_all(ld, _chunks(img, lo, img.hi, APP_BASE, APP_BASE + PAGE), progress)  # upload leaves no valid app

    log('verifying ...')
    end = (img.hi + 3) // 4 * 4
    want = zlib.crc32(img.span(lo, end)) & 0xFFFFFFFF
    got = ld.crc(lo, end - lo)
    if got != want:
        raise FlashError(f'CRC mismatch: flash 0x{got:08X}, image 0x{want:08X}. '
                         'The app is not trusted; run the update again.')
    log(f'  CRC32 0x{got:08X} OK')
    ld.reset()
    log('done - the app starts in about half a second.')


def flash_rom(ser, img, log=print, progress=None, sync_timeout=10.0):
    """Program a full image (bootloader+app, or a standalone app) through the
    ADuCM350 ROM loader. On Spectra V4: hold BOOT, tap RESET, release BOOT."""
    probs = check_full(img)
    if probs:
        raise FlashError('; '.join(probs))
    progress = progress or _bar(log)
    ld = Loader(ser, log)
    log('waiting for the ROM loader (hold BOOT, tap RESET, release BOOT) ...')
    ident = ld.sync(sync_timeout, enter_from_app=False)
    log(f'  {ident}')
    if not ld.is_rom:
        raise FlashError('this is the Spectra bootloader, not the ROM loader; flash the app without --rom')
    log('mass erase ...')
    ld.erase(0, 0)
    _write_all(ld, _chunks(img, 0, img.hi, 0, PAGE), progress)
    ld.reset()

    # If the image carries the Spectra bootloader, catch its post-reset
    # window and read back a CRC, since the ROM loader cannot.
    if img.word(BL_INFO_ADDR) == BL_INFO_MAGIC:
        log('verifying through the new bootloader ...')
        ld2 = Loader(ser, log)
        try:
            ld2.sync(3.0, enter_from_app=False, interval=0.05)   # 0.5 s window after reset
        except FlashError:
            log('  could not catch the bootloader window; the image is written but not verified.')
            return
        end = (img.hi + 3) // 4 * 4
        want = zlib.crc32(img.span(0, end)) & 0xFFFFFFFF
        got = ld2.crc(0, end)
        ld2.reset()
        if got != want:
            raise FlashError(f'CRC mismatch: flash 0x{got:08X}, image 0x{want:08X}')
        log(f'  CRC32 0x{got:08X} OK')
    log('done.')


# ----------------------------------------------------------------------------
# CLI

FTDI_VID = 0x0403          # Spectra's USB-serial chip (FT230X)


def find_port():
    """The Spectra's serial port: the one FTDI port, or the only port at all."""
    try:
        from serial.tools import list_ports
    except ImportError:
        raise FlashError('pyserial is missing:  pip install pyserial')
    ports = list(list_ports.comports())
    ftdi = [p for p in ports if p.vid == FTDI_VID]
    pick = ftdi if ftdi else ports
    if len(pick) == 1:
        return pick[0].device
    if not pick:
        raise FlashError('no serial ports found. Is the board plugged in and switched on?')
    names = ', '.join(f'{p.device} ({p.description})' for p in pick)
    raise FlashError(f'several possible ports: {names}. Choose one, e.g.  flash COM3 image.hex')


def _open(port):
    try:
        import serial
    except ImportError:
        raise FlashError('pyserial is missing:  pip install pyserial')
    if not port or port.lower() == 'auto':
        port = find_port()
        print(f'using {port}')
    try:
        return serial.Serial(port, BAUD, timeout=0.05)
    except serial.SerialException as e:
        raise FlashError(f'cannot open {port}: {e} (is the dashboard still connected?)')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)

    f = sub.add_parser('flash', help='program an image')
    f.add_argument('port', nargs='?', help='e.g. COM3; leave out to find the board automatically')
    f.add_argument('image', help='.hex (or .bin with --addr)')
    f.add_argument('--addr', type=lambda s: int(s, 0), help='load address for a .bin')
    f.add_argument('--rom', action='store_true', help='use the ADuCM350 ROM loader (Spectra V4 BOOT button)')
    f.add_argument('--no-enter', action='store_true',
                   help="don't send 'u' (the board is already in the bootloader, e.g. after a failed update)")
    f.add_argument('--wait', type=float, default=10.0, help='seconds to wait for the loader (default 10)')

    i = sub.add_parser('info', help='show which loader answers, then reset')
    i.add_argument('port', nargs='?', help='e.g. COM3; leave out to find the board automatically')
    i.add_argument('--rom', action='store_true')

    c = sub.add_parser('check', help='check an image against the flash map')
    c.add_argument('image')
    c.add_argument('--addr', type=lambda s: int(s, 0))
    g = c.add_mutually_exclusive_group()
    g.add_argument('--bootloader', action='store_true')
    g.add_argument('--full', action='store_true', help='bootloader+app or standalone image (ROM loader)')

    m = sub.add_parser('merge', help='combine bootloader and app hex files')
    m.add_argument('bootloader')
    m.add_argument('app')
    m.add_argument('-o', '--out', required=True, help='merged .hex')
    m.add_argument('-b', '--bin', help='also write a .bin from 0x0 (for J-Link verifybin)')

    a = ap.parse_args(argv)
    try:
        if a.cmd == 'check':
            img = Image.load(a.image, a.addr)
            probs = (check_bootloader if a.bootloader else check_full if a.full else check_app)(img)
            print(f'{a.image}: {len(img.mem)} bytes, 0x{img.lo:05X}-0x{img.hi:05X}')
            for p in probs:
                print('  FAIL', p)
            print('PASS' if not probs else 'FAILED')
            return 1 if probs else 0

        if a.cmd == 'merge':
            bl, app = Image.load(a.bootloader), Image.load(a.app)
            probs = check_bootloader(bl) + check_app(app)
            if probs:
                raise FlashError('; '.join(probs))
            full = bl.merged(app)
            full.save_hex(a.out)
            if a.bin:
                with open(a.bin, 'wb') as fb:
                    fb.write(full.span(0, full.hi))
            print(f'{a.out}: bootloader 0x{bl.lo:05X}-0x{bl.hi:05X} + app 0x{app.lo:05X}-0x{app.hi:05X}')
            return 0

        ser = _open(a.port)
        try:
            if a.cmd == 'info':
                ld = Loader(ser)
                print(ld.sync(10.0, enter_from_app=not a.rom))
                ld.reset()
                return 0
            img = Image.load(a.image, a.addr)
            if a.rom:
                flash_rom(ser, img, sync_timeout=a.wait)
            else:
                flash_app(ser, img, enter_from_app=not a.no_enter, sync_timeout=a.wait)
            return 0
        finally:
            ser.close()
    except FlashError as e:
        print(f'error: {e}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
