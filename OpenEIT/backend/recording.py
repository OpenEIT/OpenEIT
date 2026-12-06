"""
Saving recordings: the raw text stream, and for the imaging modes an EIDORS
file for MATLAB.

Files go to the 'data' folder at the top of the dashboard repository (created
when needed, ignored by git).

The EIDORS file is a MATLAB .mat file:

    data          n_meas x n_frames, one column per frame, in the firmware's order
    t             1 x n_frames, seconds from the first frame (time each line arrived)
    stimulation   1 x n_drive struct array in EIDORS form (fwd_model.stimulation):
                  .stimulation = 'Amp', .stim_pattern (n_elec x 1, +1 at A+, -1 at A-),
                  .meas_pattern (n_meas_k x n_elec, +1 at V+, -1 at V-)
    n_elec        8, 16 or 32 (electrodes as EIDORS numbers them, 1..n_elec)
    mux_channel   1 x n_elec: the Spectra electrode connector pin of each EIDORS electrode
    meas_table    n_meas x 4: A+, A-, V+, V- in EIDORS electrode numbers
    freq_hz, fw, mode, units, notes

The values are what the firmware reports: magnitudes |V|/|I| scaled by
RTIA * 1.5 / in-amp gain (about 1.5 x the transfer impedance in ohms), with
no sign. That suits difference imaging (vi against a reference vh).
"""
import os
import time

import numpy as np

from .electrode_tables import TABLES, MODE_TABLE
from .serialhandler import parse_any_line

REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.path.join(REPO_DIR, 'data')
FREQ_HZ = 25000          # imaging excitation (FREQ in the firmware's modes.h)


def data_path(name):
    os.makedirs(DATA_DIR, exist_ok=True)
    return os.path.join(DATA_DIR, name)


def save_text(name, text):
    path = data_path(name)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(text)
    return path


def imaging_frames(lines, fw_info):
    """(times, frames) of the data lines that match the imaging mode the
    recording started in."""
    mode = (fw_info or {}).get('mode', '')
    if mode not in MODE_TABLE:
        return [], []
    n = len(TABLES[MODE_TABLE[mode]])
    times, frames = [], []
    for t, line in lines:
        vals = parse_any_line(line, mode)
        if vals is not None and len(vals) == n:
            times.append(t)
            frames.append(vals)
    return times, frames


def eidors_patterns(mode):
    """EIDORS stimulation struct array and helper arrays for a firmware mode."""
    from scipy import sparse

    table = TABLES[MODE_TABLE[mode]]
    channels = sorted({e for row in table for e in row})          # firmware electrodes 0..31
    num = {c: i for i, c in enumerate(channels)}                   # -> EIDORS 0-based
    n_elec = len(channels)

    runs = []                                                      # consecutive rows with one drive pair
    for row in table:
        if not runs or runs[-1][0] != row[:2]:
            runs.append((row[:2], []))
        runs[-1][1].append(row[2:])

    stim = np.empty((1, len(runs)), dtype=[('stimulation', 'O'), ('stim_pattern', 'O'), ('meas_pattern', 'O')])
    for k, ((ap, am), meas) in enumerate(runs):
        sp = np.zeros((n_elec, 1))
        sp[num[ap], 0], sp[num[am], 0] = 1.0, -1.0
        mp = np.zeros((len(meas), n_elec))
        for r, (vp, vm) in enumerate(meas):
            mp[r, num[vp]] += 1.0
            mp[r, num[vm]] -= 1.0
        stim[0, k] = ('Amp', sparse.csc_matrix(sp), sparse.csc_matrix(mp))
    meas_table = np.array([[num[e] + 1 for e in row] for row in table], dtype=float)
    mux = np.array([[c + 1 for c in channels]], dtype=float)
    return stim, n_elec, meas_table, mux


def save_eidors(name, times, frames, fw_info):
    from scipy.io import savemat

    mode = fw_info.get('mode', '')
    stim, n_elec, meas_table, mux = eidors_patterns(mode)
    data = np.asarray(frames, dtype=float).T                       # n_meas x n_frames
    t = np.asarray(times, dtype=float)
    t = (t - t[0])[None, :] if len(t) else np.zeros((1, 0))
    notes = ('Spectra EIT recording from the OpenEIT dashboard, {}. Columns of data are frames. '
             'Values are magnitudes |V|/|I| x RTIA x 1.5 / in-amp gain (about 1.5 x transfer impedance in ohm), '
             'unsigned: use difference imaging. stimulation is ready for fwd_model.stimulation; remove '
             'fwd_model.meas_select (the measurements are listed in meas_pattern). Electrode k is Spectra '
             'electrode connector pin mux_channel(k); number them around your model in that order.'
             .format(time.strftime('%Y-%m-%d %H:%M:%S')))
    path = data_path(name)
    savemat(path, {
        'data': data, 't': t, 'stimulation': stim, 'n_elec': float(n_elec), 'mux_channel': mux,
        'meas_table': meas_table, 'freq_hz': float(FREQ_HZ), 'fw': str(fw_info.get('fw', '')),
        'mode': mode, 'units': 'firmware value, about 1.5 x ohm', 'notes': notes,
    }, do_compression=True, oned_as='column')
    return path


def save_recording(text, lines, fw_info):
    """Write the text stream, and an EIDORS .mat for imaging recordings.
    Returns (text path, mat path or None, number of frames)."""
    stamp = time.strftime('%Y%m%d_%H%M%S')
    txt = save_text('recording_{}.txt'.format(stamp), text)
    times, frames = imaging_frames(lines, fw_info)
    mat = save_eidors('recording_{}_eidors.mat'.format(stamp), times, frames, fw_info) if frames else None
    return txt, mat, len(frames)
