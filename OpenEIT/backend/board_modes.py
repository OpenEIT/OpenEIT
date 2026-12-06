"""
The Spectra firmware's modes. Each is a one-letter serial command ('d' then a
newline puts the board in 16 electrode imaging), and the board reports its
mode in its status line (mode=d).

Keep every mode letter here, so a new firmware mode means one change.
"""

TIME_SERIES = 'a'
SPECTROSCOPY = 'b'
RAW = 'h'                       # raw capture, firmware 2.8.0 and later
STATUS = 'v'                    # asks for the status line; not a mode

# imaging modes and their electrode counts
N_EL_BY_MODE = {'c': 8, 'd': 16, 'e': 32}
MODE_BY_N_EL = {n: m for m, n in N_EL_BY_MODE.items()}
IMAGING_MODES = tuple(N_EL_BY_MODE)
DEFAULT_IMAGING = 'd'

# modes that send no imaging frames, so the image reconstruction stops
NO_IMAGE_MODES = (TIME_SERIES, SPECTROSCOPY, RAW)

NAMES = {
    TIME_SERIES: 'time series mode',
    SPECTROSCOPY: 'bioimpedance spectroscopy mode',
    'c': '8 electrode imaging mode',
    'd': '16 electrode imaging mode',
    'e': '32 electrode imaging mode',
    'f': 'bipolar mode (f)',
    'g': 'bipolar mode (g)',
    RAW: 'raw capture mode (Raw tab)',
}
MODE_LETTERS = ''.join(NAMES)   # 'abcdefgh'


def mode_letter(text):
    """The mode letter of a command such as 'd\\n', or None if it is not a mode."""
    cmd = (text or '').strip()
    return cmd if len(cmd) == 1 and cmd in MODE_LETTERS else None


def name(letter):
    return NAMES.get(letter, 'another mode')
