# Sound Orb

Sound Orb is a small 3D audio visualizer. It listens for sound direction and
signal strength from a Seeed Studio reSpeaker XVF3800 4-Mic Array, then shows the
result as moving Three.js objects in the browser.

In plain terms: when a sound comes from the front, side, or above the microphone,
the shape on screen should point, stretch, rotate, or pulse in that direction.

The project can run in three useful modes:

- Browser-only simulation: no microphone needed; the app reads dummy frames from
  `doa_xyz_frames.jsonl`.
- Live 2D DoA: uses the microphone firmware's built-in horizontal direction of
  arrival.
- Live raw 3D-ish DoA: records the four raw microphone channels and estimates
  horizontal direction plus an experimental elevation value.

## How It Works

The browser app is built with Vite, JavaScript, and Three.js. It opens a 3D scene
and listens for JSON frames over WebSocket at `ws://127.0.0.1:8765`.

Each frame looks roughly like this:

```json
{
  "x": 0.0,
  "y": 1.0,
  "z": 0.4,
  "volume": 180.0,
  "azimuth_degrees": 0.0,
  "elevation_degrees": 24.0,
  "speech": true
}
```

The frontend converts that frame into a Three.js direction vector. The dropdown
in the top-right corner lets you switch between visual styles live.

The Python bridge is the piece that talks to the microphone. For the raw 3D
bridge, it records the XVF3800's 6-channel USB audio stream. Channels `0` and
`1` are processed audio, while channels `2`, `3`, `4`, and `5` are the raw
microphones. The bridge compares tiny timing differences between those raw mic
signals, estimates where the sound came from, and sends the result to the
browser.

Important limitation: the four microphones are placed in a flat plane. That
means elevation is not perfect "true 3D location"; it is a useful estimate based
on timing, calibration, and the assumption that the source is above the mic
plane.

## Requirements

For the browser app:

- Node.js LTS
- npm

For live microphone input:

- Python 3.10 or newer
- PortAudio
- A Seeed Studio reSpeaker XVF3800 4-Mic Array
- Python packages from `requirements.txt`

On Fedora, install the system packages with:

```bash
sudo dnf install nodejs npm python3 python3-pip python3-virtualenv portaudio portaudio-devel alsa-utils usbutils git
```

On Ubuntu/Debian, the equivalent is usually:

```bash
sudo apt update
sudo apt install nodejs npm python3 python3-pip python3-venv portaudio19-dev alsa-utils usbutils git
```

## Clone And Install

On the new computer, open a terminal and clone the project:

```bash
git clone <repo-url>
cd Orb
```

If the repository folder has a different name, `cd` into that folder instead.

Install the JavaScript dependencies:

```bash
npm install
```

Create and activate a Python virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the Python dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

## Run The Browser App

Start the Three.js app:

```bash
npm run dev
```

Vite will print a local URL, usually:

```text
http://localhost:5173/
```

Open that URL in your browser. If no live bridge is running, the app falls back
to simulated data from `doa_xyz_frames.jsonl`.

## Run Live Raw 3D DoA

Plug in the XVF3800 microphone.

In one terminal, activate the Python environment:

```bash
source .venv/bin/activate
```

List audio devices:

```bash
python realtime_raw_doa_bridge.py --list-devices
```

Look for the reSpeaker device with 6 inputs. It may look something like:

```text
reSpeaker XVF3800 4-Mic Array: USB Audio ... (6 in, 0 out)
```

The bridge can usually auto-detect it. Test one frame:

```bash
python realtime_raw_doa_bridge.py --once
```

If auto-detection picks the wrong device, pass the device index:

```bash
python realtime_raw_doa_bridge.py --device <device-index> --once
```

Start the live raw bridge:

```bash
python realtime_raw_doa_bridge.py --print-frames
```

Or, with an explicit device index:

```bash
python realtime_raw_doa_bridge.py --device <device-index> --print-frames
```

In another terminal, run the browser app:

```bash
npm run dev
```

Now the browser should receive live direction, elevation, and signal strength
from the microphone.

## Run Live 2D DoA

The 2D bridge uses the XVF3800 firmware's built-in direction value. This is
simpler and often more stable, but it does not estimate elevation.

First you need Seeed/XMOS `xvf_host.py` or the compiled `xvf_host` tool. If it is
inside this project, the path may be:

```text
tools/reSpeaker_XVF3800_USB_4MIC_ARRAY/python_control/xvf_host.py
```

Run:

```bash
source .venv/bin/activate
python realtime_doa_bridge.py --xvf-host tools/reSpeaker_XVF3800_USB_4MIC_ARRAY/python_control/xvf_host.py --mirror-x --print-frames
```

Then run the browser app in another terminal:

```bash
npm run dev
```

Use either `realtime_raw_doa_bridge.py` or `realtime_doa_bridge.py`, not both at
the same time. They both use WebSocket port `8765` by default.

## Calibration Notes

The current raw 3D bridge defaults are based on local calibration tests:

```bash
python realtime_raw_doa_bridge.py --azimuth-offset-degrees 274.7 --elevation-zero-degrees 14.5
```

If the visual direction is mirrored, try:

```bash
python realtime_raw_doa_bridge.py --mirror-x --print-frames
```

If the motion is too sensitive, reduce volume scale:

```bash
python realtime_raw_doa_bridge.py --volume-scale 12000 --print-frames
```

If quiet background noise triggers movement, raise the RMS threshold:

```bash
python realtime_raw_doa_bridge.py --min-rms 0.005 --print-frames
```

If direction jumps too much, require stronger mic-pair timing confidence:

```bash
python realtime_raw_doa_bridge.py --min-confidence 3 --print-frames
```

## Useful Commands

Build the frontend:

```bash
npm run build
```

Preview the built frontend:

```bash
npm run preview
```

Check Python syntax:

```bash
python -m py_compile realtime_raw_doa_bridge.py realtime_doa_bridge.py raw_doa_probe.py
```

Record a short raw DoA test:

```bash
python raw_doa_probe.py --seconds 3 --save --label front
```

List ALSA capture devices:

```bash
arecord -l
```

List USB devices:

```bash
lsusb
```

## Troubleshooting

If `--device 7` worked before but fails now, the audio device index probably
changed. Run:

```bash
python realtime_raw_doa_bridge.py --list-devices
```

Then use the new reSpeaker index, or omit `--device` and let the bridge
auto-detect.

If you see `No module named 'numpy'` or `No module named 'sounddevice'`, install
the Python dependencies inside the virtual environment:

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

If you see `Invalid input sample format`, use the default `float32` capture
format, or pass it explicitly:

```bash
python realtime_raw_doa_bridge.py --dtype float32 --print-frames
```

If the browser says `SIM` in the bottom-left HUD, it is not receiving live
WebSocket frames. Start one of the Python bridges and keep it running.

If the microphone clips, move the sound source farther away or lower the input
level. Clipping makes timing estimates unreliable.

## Project Structure

```text
app.js                         Browser entry point and style dropdown
sceneSetup.js                  Shared Three.js scene, WebSocket, HUD, DoA state
styles/                        Switchable visualization styles
doa_xyz_frames.jsonl           Simulated fallback data
realtime_raw_doa_bridge.py     Live raw-channel 3D-ish DoA WebSocket bridge
realtime_doa_bridge.py         Live firmware-based 2D DoA WebSocket bridge
raw_doa_probe.py               Offline raw-channel calibration/test tool
requirements.txt               Python dependencies
package.json                   JavaScript dependencies and npm scripts
public/                        3D model assets
```

## Useful Resources

- Seeed Studio reSpeaker XVF3800 introduction: https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/
- Three.js documentation: https://threejs.org/docs/
- Vite documentation: https://vite.dev/guide/
- Python sounddevice documentation: https://python-sounddevice.readthedocs.io/
- PortAudio: https://www.portaudio.com/
- WebSocket API: https://developer.mozilla.org/en-US/docs/Web/API/WebSocket
