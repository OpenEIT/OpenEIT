# OpenEIT Dashboard

[![Buy Spectra: open-source EIT and bioimpedance system](https://img.shields.io/badge/Buy-Spectra%20EIT%20%26%20bioimpedance%20system-2ea44f?style=for-the-badge)](https://mindseyelabs.org/products/spectra-eit-kit)

> **New firmware, December 2026:** Spectra firmware 2.15.0 brings much faster imaging, time series at 100 values a second, a Raw tab, and firmware updates over USB from the dashboard. Boards with the original firmware need a one-time J-Link install. Download it from the [firmware release](https://github.com/OpenEIT/Firmware/releases/latest); see the [announcement](https://github.com/OpenEIT/OpenEIT/discussions/63) and [how to update](https://openeit.github.io/docs/html/tutorial4-firmwareupdate.html).

**See it working:** [a glass moving in a tank of salt water, imaged live by Spectra and OpenEIT](https://youtu.be/TrTjGdL2UPQ) (YouTube).

Biomedical Imaging has previously been expensive and near impossible to hack and experiment with. If more people experimented and understood how imaging works we could move it forward much faster and make these transformative technologies available to everyone. OpenEIT(EIT is for electrical impedance tomography) uses non-ionizing AC current to recreate an image of any conductive material, such as your lungs, arm or head, using the same tomographic reconstruction technique as a CATSCAN. The PCB is only 2" square, with bluetooth, making it a portable and hackable way to do biomedical imaging!

## NOTE FOR WINDOWS USERS
SPECTRA uses an FTDI chip to communicate via UART. The VCP FTDI driver is now installed by default on windows. If for some reason it isn't install: https://www.ftdichip.com/Drivers/VCP.htm

##  How to install the python dashboard. 

## Requirements
```
Python 3.13
```

## Install
```
pip install -r requirements.txt

```
If you have any problems, it's likely that the requirements installation didn't complete, and you have incorrect versions of the modules installed. The following command will check the version of a single module, and you should check each module to ensure it is the same as listed in the requirements.txt file. 

```
pip show <package_name>

```

Alternatively you can run the following command to get a list of all installed modules. Before creating an issue in this repository regarding the installation process, check each version in the requirements.txt against your installed version. They should match! 

```
pip freeze

```

You can also install in a virtual environment following the directions below, which means any other python modules you have installed remain the same, and the EIT project will be in a separate sandbox. 

```
virtualenv -p python3 envtest

source envtest/bin/activate

git clone https://github.com/OpenEIT/OpenEIT.git

cd OpenEIT

pip install -r requirements.txt

python app.py 
```

## Make sure the button is in the 'ON' position. 

Plug in your microUSB cable if using with serial, then make sure that switch is turned on. Bluetooth and serial comms should now be active. 

<p align="center">
	<img src="images/on_switch.png" height="300">
</p>


## Run
```
python app.py
```
You should now see the server running through the console at a server location accessible by any internet browser at Running on http://127.0.0.1:8050/. To see the dashboard open a browser window(I use chrome) to this address.

The dashboard should now be open and running and look like this: 

<p align="center">
	<img src="images/software.png" height="400">
</p>

## Functionality 

The dashboard can connect to the SPECTRA device via Bluetooth or Serial connection, do tomographic reconstructions in real-time, or by reading in offline data. You can also record data for later analysis. We suggest you have a look in the tutorials to try time series, bioimpedance spectroscopy and electrical impedance tomography functionality, update the firmware and collect raw data. [Tutorials](https://openeit.github.io/)

<p align="center">
	<img src="images/eit32.jpeg" height="300">
</p>


Connect to the board on the **Control** tab. Each of the other tabs puts the board in its own mode when you
open it: Time Series, Spectroscopy, Imaging (choose 8, 16 or 32 electrodes on the tab) and Raw. While
recording, the mode stays as it is and the other tabs are greyed out; the Control tab is always available.
The Control tab's command box sends any command to the board, for advanced use.
The Imaging tab draws each new image as it arrives, up to about 30 a second. With firmware 2.14.0 that is every
frame at 16 electrodes (6 a second) and 32 (one every 0.77 s), and about 32 of the 35 frames a second at 8.
With older firmware, 16-electrode frames reach the PC three at a time and the picture changes about twice a second.
The Spectroscopy tab draws each sweep once it is complete, about once a second.
The Time Series tab plots every value and shows the sample rate Fs in its titles: 100 values a second with
firmware 2.15.0 (set on the board with `m t=`), 25 with older firmware. It shows the last 20 seconds.

### Control tab

<p align="center">
	<img src="images/dashboard_control.png" width="800">
</p>

Choose the board's port and press **Connect**. If you plugged the board in after opening the dashboard, press
**Refresh ports** to list it. The line under the buttons shows the board's mode, firmware
version and how many values it sends per line, and the box below shows its output as it arrives. The
**Firmware update** section updates the board over the same USB cable.

### Raw tab

<p align="center">
	<img src="images/dashboard_raw.png" width="800">
</p>

One measurement in detail, for checking the electrodes, cables and signal levels. Choose the two drive
electrodes and the two voltage electrodes (1 to 32), or a preset, and press **Capture**. It shows the raw ADC
samples of the drive current and the voltage, their spectrum, and a table with the amplitude, phase, DC offset,
noise and the value imaging would report. With firmware 2.11.0 or later it also shows the drive current in
microamperes, which the board measures against its on-board 1 kOhm calibration resistor (about 4.4 uA peak at
25 kHz on a saline phantom); with older firmware the table gives an uncalibrated estimate. A longer recording of
the voltage or the current (up to 2048 samples) gives a closer look at noise. When you open another tab, the
board goes back to imaging.

## Tests

The tests use a stand-in for the board, so they need neither a board nor a browser. From this folder:

```
python -m unittest discover tests
```

The firmware's mode letters are listed once, in `OpenEIT/backend/board_modes.py`.

## Recordings and EIDORS files

Press **Record** in the top bar, then **Stop Recording**. The recording is saved in the `data` folder of
this repository (the folder is created when needed and ignored by git):

- `recording_<date>_<time>.txt`: every line the board sent.
- `recording_<date>_<time>_eidors.mat`, for recordings in an imaging mode (`c`, `d` or `e`): the frames,
  ready for [EIDORS](https://eidors3d.sourceforge.net/) in MATLAB or Octave.

The `.mat` file holds:

| Variable | Contents |
|---|---|
| `data` | One column per frame, in the firmware's measurement order |
| `t` | Seconds from the first frame, by arrival time (USB delivers lines in bursts, so use it as a rough clock) |
| `stimulation` | EIDORS stimulation patterns (`fwd_model.stimulation`): one per drive pair, with its measurements in `meas_pattern` |
| `n_elec` | 8, 16 or 32 |
| `mux_channel` | The Spectra electrode connector pin of each EIDORS electrode (mode `d` uses pins 1, 3, 5 ... 31) |
| `meas_table` | A+, A-, V+, V- of every measurement, in EIDORS electrode numbers |
| `freq_hz`, `fw`, `mode`, `units`, `notes` | Drive frequency, firmware version, mode and a description |

The values are the magnitudes the firmware reports (about 1.5 x the transfer impedance in ohms) without a
sign, so use difference imaging: a reference frame against later frames. For example, with EIDORS started:

```matlab
d = load('data/recording_20261206_095539_eidors.mat');
imdl = mk_common_model('c2c2', double(d.n_elec));       % or your own model
imdl.fwd_model.stimulation = d.stimulation;
if isfield(imdl.fwd_model, 'meas_select')
    imdl.fwd_model = rmfield(imdl.fwd_model, 'meas_select');   % meas_pattern lists the measurements
end
vh = mean(d.data(:, 1:5), 2);                            % reference
img = inv_solve(imdl, vh, d.data(:, end));               % last frame against it
show_fem(img);
```

Electrode k of the model is connector pin `d.mux_channel(k)`; number the electrodes around your model in
that order. The Raw tab's **Save CSV** also writes into `data`.

## Updating the Spectra firmware

The **Control** page has a **Firmware update** section. It updates the board over the same USB cable, with no J-Link. It needs a board that has the Spectra bootloader installed. That is a one-time J-Link install; see `bootloader/README.md` in the Firmware repo.

A board with the original firmware (from before firmware 2.0.0) sends no status line, and the Control page then
asks you to make that one-time J-Link install, which puts the current firmware and the bootloader on the board.
Until then Imaging, Time Series and Spectroscopy still work, but slowly (one 16-electrode image every 7.8 s, about
24 time series values a second); the Raw tab, the measurement settings and Firmware update need the current firmware.

1. Choose the firmware file. This is `gcc/build_app/openeit.hex` from the Firmware repo, built with `make BOOTLOADER=1`. The dashboard checks the file and refuses one built without the bootloader option.
2. Press **Update firmware**. If the dashboard is connected, it disconnects, updates the board (erase, write, CRC check), then reconnects and puts the board back in the mode it was in. If it isn't connected, it finds the board's USB port by itself.

An interrupted update leaves the board waiting in its bootloader. Pressing **Update firmware** again finishes the job.

In the root OpenEIT folder there are a couple of extra scripts which are helpful when doing analysis. 

# offline.py 

Is an example of how to read in offline data for analysis outside the dashboard. It will read in a file created by simdata.py, or one that is saved by the dashboard. Read through this file, and modify it for your own application. This is an example, and do note that algorithms can be tuned and optimized. You can look at the pyEIT documentation to find more details on this. 

```
python offline.py

```

# simdata.py 

Simdata creates data in the same format as the hardware device, incase you want to do simulations before collecting real data. Simdata currently appends data to the simdata.txt file. Do note, that if you change parameters for recording, you should remove the pre-exisitng simdata file, so the data contained in it is all of the same format. 

Example usage:

```
python simdata.py

```

Outputs a simdata.txt file in the same format as the EIT dashboard. 

You can also use the main software to do either time series or bioimpedance spectroscopy. Instructions for these can be found in the [tutorials](https://openeit.github.io/). 

<p align="center">
	<img src="images/LungscomparedtoCTScan.png" height="300">
</p>

## Algorithms 

There are three classic EIT algorithms implemented - Back Projection, Graz Consensus and Gauss Newton Methods using the pyEIT toolbox - [pyEIT](https://github.com/liubenyuan/pyEIT). Each has many parameters which can be adjusted to get better results. It's also possible to create 3D meshes with this software in a similar manner to EIDORS(a matlab based EIT software suite). 

## License 

The Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License seems to fit best with this project. Basically your'e liable to keep any derivative works open, and if you want to do a private fork for a commercial application please contact us and pay a small fee(which goes towards the open source project next revision) either in cash or equity in your company. Check out the human readable summary here: 

<a rel="license" href="http://creativecommons.org/licenses/by-nc-sa/4.0/"><img alt="Creative Commons License" style="border-width:0" src="https://i.creativecommons.org/l/by-nc-sa/4.0/88x31.png" /></a><br />This work is licensed under a <a rel="license" href="http://creativecommons.org/licenses/by-nc-sa/4.0/">Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License</a>.

If you'd like to make a derivative of this project in a commercial setting, we'd love a payment in exchange for a commercial license so that we can afford to spend time both maintaining this project and making more projects like this one. If this hybrid open source model works, it would enable open source projects to receive some funding, making the global commons stronger to benefit everyone. 

## Donate! 
Are you using this effort? Is it helpful to you? Would you like to see it maintained, updated and perhaps a new iteration come out sometime? This project has taken a lot of time and effort! The best way to keep it going is to donate. 

<a class="dbox-donation-button" href="https://donorbox.org/donate-to-make-biomedical-imaging-more-accessible?hide_donation_meter=true" style="background:#2d81c5 url(https://d1iczxrky3cnb2.cloudfront.net/red_logo.png) no-repeat 56px center; color: #fff;text-decoration: none;font-family: Verdana,sans-serif;display: inline-block;font-size: 16px;padding: 17px 64px 17px 94px; -webkit-border-radius: 4px; -moz-border-radius: 4px; border-radius: 4px; box-shadow: 0 2px 0 0 #1f5a89; text-shadow: 0 1px rgba(0, 0, 0, 0.3);" ><img src="images/button-medium-blue.png"></a>




