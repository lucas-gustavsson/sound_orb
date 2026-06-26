#!/usr/bin/env python3
"""Stream raw-channel 3D-ish DoA frames from the XVF3800 to Three.js.

This bridge captures the XVF3800 6-channel USB audio stream, estimates TDOA
from raw mic channels 2-5, calibrates the result into the browser's frame shape,
and sends JSON frames over WebSocket:
{"x": 0.0, "y": 1.0, "z": 0.0, "volume": 160.0, "azimuth_degrees": 0.0, "elevation_degrees": 0.0}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import threading
import time

import raw_doa_probe as probe


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


class RollingAudioBuffer:
    def __init__(self, capacity_frames: int, channels: int):
        if capacity_frames <= 0:
            raise ValueError("capacity_frames must be positive")
        self.capacity_frames = capacity_frames
        self.channels = channels
        self.buffer = None
        self.write_index = 0
        self.frames_seen = 0
        self.lock = threading.Lock()

    def init_array(self):
        self.buffer = probe.np.zeros((self.capacity_frames, self.channels), dtype="float64")

    def append(self, frames):
        if self.buffer is None:
            self.init_array()

        data = probe.np.asarray(frames, dtype="float64")
        if data.ndim != 2 or data.shape[1] != self.channels:
            return

        if data.shape[0] >= self.capacity_frames:
            data = data[-self.capacity_frames :]

        count = int(data.shape[0])
        if count <= 0:
            return

        with self.lock:
            first = min(count, self.capacity_frames - self.write_index)
            self.buffer[self.write_index : self.write_index + first] = data[:first]
            remaining = count - first
            if remaining:
                self.buffer[:remaining] = data[first:]
            self.write_index = (self.write_index + count) % self.capacity_frames
            self.frames_seen += count

    def snapshot(self, frames: int | None = None):
        if self.buffer is None:
            self.init_array()

        with self.lock:
            available = min(self.frames_seen, self.capacity_frames)
            if available <= 0:
                return probe.np.empty((0, self.channels), dtype="float64")

            count = min(int(frames or available), available)
            start = (self.write_index - count) % self.capacity_frames
            if start + count <= self.capacity_frames:
                return self.buffer[start : start + count].copy()
            first = self.capacity_frames - start
            return probe.np.concatenate((self.buffer[start:], self.buffer[: count - first]), axis=0)


class AudioStatus:
    def __init__(self):
        self.value = ""
        self.lock = threading.Lock()

    def set(self, value: object) -> None:
        text = str(value).strip()
        if not text:
            return
        with self.lock:
            self.value = text

    def pop(self) -> str:
        with self.lock:
            value = self.value
            self.value = ""
            return value


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def calibrated_vector(estimate: dict[str, object], args: argparse.Namespace) -> tuple[float, float, float, float, float]:
    azimuth = float(estimate["azimuth_degrees"])
    measured_elevation = float(estimate["elevation_degrees"])
    elevation = (measured_elevation - args.elevation_zero_degrees) * args.elevation_scale
    elevation = clamp(elevation, 0.0, args.elevation_max_degrees)

    azimuth_radians = math.radians(azimuth)
    elevation_radians = math.radians(elevation)
    horizontal = math.cos(elevation_radians)
    x = math.sin(azimuth_radians) * horizontal
    y = math.cos(azimuth_radians) * horizontal
    z = math.sin(elevation_radians)

    if args.mirror_x:
        x = -x
        azimuth = (math.degrees(math.atan2(x, y)) + 360.0) % 360.0

    return x, y, z, azimuth, elevation


def quiet_frame(reason: str) -> dict[str, object]:
    return {
        "x": 0.0,
        "y": 0.0,
        "z": 0.0,
        "volume": 0.0,
        "rawVolume": 0.0,
        "azimuth_degrees": None,
        "elevation_degrees": None,
        "speech": False,
        "source": "raw_tdoa",
        "timestamp": time.time(),
        "quality": {"reason": reason},
    }


def build_raw_frame(audio, args: argparse.Namespace, positions) -> dict[str, object]:
    minimum_frames = max(1, int(round(args.analysis_window * args.sample_rate)))
    if audio.shape[0] < minimum_frames:
        return quiet_frame("warming_up")

    raw_mics = audio[:, args.raw_channels]
    window, start, stop = probe.pick_loudest_window(raw_mics, args.sample_rate, args.analysis_window)
    estimate = probe.estimate_direction(
        window,
        args.sample_rate,
        positions,
        args.speed,
        args.max_tau,
        args.max_tau_margin,
        args.interp,
        args.invert_delays,
        args.azimuth_offset_degrees,
    )

    raw_rms = probe.rms(raw_mics)
    window_rms = probe.rms(window)
    raw_peak = probe.np.max(probe.np.abs(raw_mics), axis=0)
    raw_volume = float(probe.np.max(window_rms))
    scaled_volume = clamp(raw_volume * args.volume_scale, 0.0, args.volume_max)

    clipped_channels = [int(i) for i, peak in enumerate(raw_peak) if float(peak) >= args.clip_threshold]
    confidences = [float(pair["confidence"]) for pair in estimate["pairs"]]
    min_confidence = min(confidences) if confidences else 0.0
    speech = raw_volume >= args.min_rms and min_confidence >= args.min_confidence
    if args.reject_clipping and clipped_channels:
        speech = False

    x, y, z, azimuth, elevation = calibrated_vector(estimate, args)
    if not speech:
        scaled_volume = 0.0

    return {
        "x": x if speech else 0.0,
        "y": y if speech else 0.0,
        "z": z if speech else 0.0,
        "volume": scaled_volume,
        "rawVolume": raw_volume,
        "azimuth_degrees": azimuth if speech else None,
        "raw_azimuth_degrees": estimate["raw_azimuth_degrees"],
        "elevation_degrees": elevation if speech else None,
        "measured_elevation_degrees": estimate["elevation_degrees"],
        "horizontal_norm_before_clamp": estimate["horizontal_norm_before_clamp"],
        "speech": speech,
        "source": "raw_tdoa",
        "timestamp": time.time(),
        "quality": {
            "analysis_window_samples": [int(start), int(stop)],
            "raw_channel_rms": [float(v) for v in raw_rms],
            "raw_channel_peak": [float(v) for v in raw_peak],
            "min_pair_confidence": min_confidence,
            "clipped_raw_channels": clipped_channels,
            "clipping_warning": bool(clipped_channels),
        },
    }


def hold_last_direction(frame: dict[str, object], last_active: dict[str, object] | None) -> dict[str, object]:
    if frame.get("speech") or last_active is None:
        return frame

    for key in ("x", "y", "z", "azimuth_degrees", "elevation_degrees"):
        frame[key] = last_active.get(key)
    frame["heldDirection"] = True
    return frame


def read_once_frame(args: argparse.Namespace, positions) -> dict[str, object]:
    seconds = max(args.buffer_seconds, args.analysis_window)
    frames = int(round(seconds * args.sample_rate))
    audio = probe.sd.rec(
        frames,
        samplerate=args.sample_rate,
        channels=args.channels,
        dtype=args.dtype,
        device=args.device,
        blocking=True,
    )
    return build_raw_frame(audio, args, positions)


async def run_server(args: argparse.Namespace, positions) -> int:
    try:
        import websockets
    except ImportError:
        print(
            "Missing dependency: websockets. Install bridge dependencies with `python -m pip install -r requirements.txt`.",
            file=sys.stderr,
        )
        return 1

    clients = set()
    last_frame: dict[str, object] | None = None
    last_active_frame: dict[str, object] | None = None
    last_error = ""
    last_status = ""

    requested_frames = int(round(args.buffer_seconds * args.sample_rate))
    ring = RollingAudioBuffer(requested_frames, args.channels)
    ring.init_array()
    status = AudioStatus()

    def audio_callback(indata, frame_count, time_info, callback_status):
        if callback_status:
            status.set(callback_status)
        ring.append(indata)

    async def handler(websocket):
        clients.add(websocket)
        try:
            if last_frame is not None:
                await websocket.send(json.dumps(last_frame, separators=(",", ":")))
            await websocket.wait_closed()
        finally:
            clients.discard(websocket)

    stream = probe.sd.InputStream(
        samplerate=args.sample_rate,
        channels=args.channels,
        dtype=args.dtype,
        device=args.device,
        blocksize=args.blocksize,
        callback=audio_callback,
    )

    with stream:
        async with websockets.serve(handler, args.host, args.port):
            print(f"Raw 3D DoA bridge listening on ws://{args.host}:{args.port}")
            print(
                f"Capturing device {args.device!r}, channels {args.channels}, "
                f"raw mics {','.join(str(v) for v in args.raw_channels)} at {args.sample_rate} Hz."
            )
            print("Press Ctrl+C to stop.")

            while True:
                note = status.pop()
                if note and note != last_status:
                    print(f"audio warning: {note}", file=sys.stderr)
                    last_status = note

                try:
                    audio = ring.snapshot(requested_frames)
                    frame = build_raw_frame(audio, args, positions)
                    frame = hold_last_direction(frame, last_active_frame)
                    if frame.get("speech"):
                        last_active_frame = frame
                    last_frame = frame
                    last_error = ""
                except Exception as exc:
                    message = str(exc)
                    if message != last_error:
                        print(f"warning: {message}", file=sys.stderr)
                        last_error = message
                    await asyncio.sleep(max(args.interval, 0.5))
                    continue

                message = json.dumps(last_frame, separators=(",", ":"))
                if args.print_frames:
                    print(message, flush=True)

                stale = set()
                for websocket in list(clients):
                    try:
                        await websocket.send(message)
                    except Exception:
                        stale.add(websocket)
                clients.difference_update(stale)

                await asyncio.sleep(args.interval)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bridge XVF3800 raw 6-channel audio to the Three.js app as calibrated 3D-ish DoA frames."
    )
    parser.add_argument("--list-devices", action="store_true", help="Print sounddevice devices and exit.")
    parser.add_argument("--device", default=None, help="sounddevice device index/name. Defaults to first 6-channel reSpeaker/XVF3800 device.")
    parser.add_argument("--host", default=DEFAULT_HOST, help="WebSocket bind host.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="WebSocket bind port.")
    parser.add_argument("--sample-rate", type=int, default=16000, help="Capture sample rate.")
    parser.add_argument("--channels", type=int, default=6, help="Total channels to capture from the USB device.")
    parser.add_argument("--dtype", default="float32", choices=("float32", "int16", "int32"), help="PortAudio capture sample format.")
    parser.add_argument("--raw-channels", default="2,3,4,5", help="Zero-based raw mic channel indexes inside the USB capture stream.")
    parser.add_argument("--buffer-seconds", type=float, default=0.50, help="Rolling audio buffer length used for each estimate.")
    parser.add_argument("--analysis-window", type=float, default=0.25, help="Analyze the loudest window of this duration.")
    parser.add_argument("--interval", type=float, default=0.12, help="Seconds between outgoing frames.")
    parser.add_argument("--blocksize", type=int, default=0, help="PortAudio callback block size. 0 lets PortAudio choose.")
    parser.add_argument("--geometry", type=probe.parse_geometry, default=probe.DEFAULT_GEOMETRY, help="12 comma-separated mic coordinates in meters.")
    parser.add_argument("--speed", type=float, default=probe.SPEED_OF_SOUND, help="Speed of sound in m/s.")
    parser.add_argument("--max-tau", type=float, default=0.0, help="Maximum pair delay to search, seconds. 0 means derive it from mic spacing.")
    parser.add_argument("--max-tau-margin", type=float, default=1.15, help="Multiplier for geometry-derived max delay when --max-tau is 0.")
    parser.add_argument("--interp", type=int, default=16, help="GCC-PHAT interpolation factor.")
    parser.add_argument("--invert-delays", action="store_true", help="Flip TDOA sign if known positions come out backwards.")
    parser.add_argument("--azimuth-offset-degrees", type=float, default=274.7, help="Calibration offset added to raw estimated azimuth.")
    parser.add_argument("--mirror-x", action="store_true", help="Mirror the emitted x axis if the browser direction is reversed.")
    parser.add_argument("--elevation-zero-degrees", type=float, default=14.5, help="Measured elevation treated as level/front zero.")
    parser.add_argument("--elevation-scale", type=float, default=1.0, help="Multiplier applied after subtracting elevation zero.")
    parser.add_argument("--elevation-max-degrees", type=float, default=80.0, help="Maximum emitted elevation.")
    parser.add_argument("--min-rms", type=float, default=0.003, help="Minimum raw RMS for an active DoA frame.")
    parser.add_argument("--min-confidence", type=float, default=2.0, help="Minimum GCC-PHAT pair confidence for an active DoA frame.")
    parser.add_argument("--clip-threshold", type=float, default=0.95, help="Absolute raw-channel peak threshold used for clipping warnings.")
    parser.add_argument("--reject-clipping", action="store_true", help="Mark frames quiet when any raw channel clips.")
    parser.add_argument("--volume-scale", type=float, default=20000.0, help="Multiplier from raw RMS to browser visual volume.")
    parser.add_argument("--volume-max", type=float, default=2000.0, help="Maximum scaled volume sent to the browser.")
    parser.add_argument("--once", action="store_true", help="Print one JSON frame and exit without starting WebSocket.")
    parser.add_argument("--print-frames", action="store_true", help="Print each outgoing JSON frame.")
    return parser.parse_args(argv)


def prepare_args(args: argparse.Namespace) -> argparse.Namespace:
    args.raw_channels = probe.parse_int_list(args.raw_channels)
    if len(args.raw_channels) != 4:
        raise SystemExit("--raw-channels must name exactly four channels, for example 2,3,4,5")
    if max(args.raw_channels) >= args.channels or min(args.raw_channels) < 0:
        raise SystemExit("--raw-channels must be within the recorded channel count")

    if args.buffer_seconds < args.analysis_window:
        args.buffer_seconds = args.analysis_window
    if args.interval <= 0:
        raise SystemExit("--interval must be greater than 0")
    if args.volume_max <= 0:
        raise SystemExit("--volume-max must be greater than 0")
    if not (0 <= args.elevation_max_degrees <= 89.0):
        raise SystemExit("--elevation-max-degrees must be between 0 and 89")

    args.device = probe.parse_device(args.device) if args.device is not None else probe.find_respeaker_device()
    info = probe.device_summary(args.device)
    max_inputs = int(info.get("max_input_channels", 0))
    if max_inputs < args.channels:
        raise SystemExit(
            f"Selected input device {args.device!r} has only {max_inputs} input channels, "
            f"but --channels is {args.channels}. Run `python realtime_raw_doa_bridge.py --list-devices` "
            "and choose the reSpeaker ALSA device with 6 inputs."
        )
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    probe.load_deps()

    if args.list_devices:
        print(probe.sd.query_devices())
        return 0

    args = prepare_args(args)
    positions = probe.geometry_array(args.geometry)

    if args.once:
        print(json.dumps(read_once_frame(args, positions), separators=(",", ":")))
        return 0

    try:
        return asyncio.run(run_server(args, positions))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
