#!/usr/bin/env python3
"""Probe XVF3800 raw mic channels and estimate a first-pass 3D DoA vector.

The XVF3800 6-channel USB firmware exposes:
  channel 0: processed conference audio
  channel 1: processed ASR audio
  channel 2-5: raw mic 0-3 audio

This script records all 6 channels, analyzes channels 2-5 by default, and uses
GCC-PHAT time-delay estimates to solve a far-field direction vector.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import time
from pathlib import Path

np = None
sd = None

SPEED_OF_SOUND = 343.0
DEFAULT_GEOMETRY = [
    0.033, -0.033, 0.000,
    0.033, 0.033, 0.000,
    -0.033, 0.033, 0.000,
    -0.033, -0.033, 0.000,
]


def load_deps() -> None:
    global np, sd
    try:
        import numpy as _np
        import sounddevice as _sd
    except ImportError as exc:
        raise SystemExit(
            "Missing raw-audio dependency. Run `python -m pip install -r requirements.txt` "
            "inside your virtual environment. Original error: " + str(exc)
        ) from exc
    np = _np
    sd = _sd


def parse_int_list(value: str) -> list[int]:
    items = []
    for part in value.split(","):
        part = part.strip()
        if part:
            items.append(int(part))
    return items


def parse_geometry(value: str):
    values = [float(part.strip()) for part in value.replace(";", ",").split(",") if part.strip()]
    if len(values) != 12:
        raise argparse.ArgumentTypeError("geometry must contain 12 comma-separated values: x0,y0,z0,...,x3,y3,z3")
    return values


def geometry_array(values):
    return np.asarray(values, dtype=float).reshape(4, 3)


def parse_device(value):
    if value is None:
        return None
    text = str(value).strip()
    if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
        return int(text)
    return value


def device_summary(device):
    try:
        info = sd.query_devices(device, "input")
    except Exception as exc:
        raise SystemExit(f"Could not query input device {device!r}: {exc}") from exc
    return info


def find_respeaker_device():
    devices = sd.query_devices()
    best = None
    for index, device in enumerate(devices):
        name = str(device.get("name", "")).lower()
        inputs = int(device.get("max_input_channels", 0))
        if inputs >= 6 and ("respeaker" in name or "xvf3800" in name or "xmos" in name):
            best = index
            break
    if best is not None:
        return best

    for index, device in enumerate(devices):
        if int(device.get("max_input_channels", 0)) >= 6:
            return index

    raise SystemExit("Could not find an input device with at least 6 channels. Run `python raw_doa_probe.py --list-devices`.")


def rms(samples):
    return np.sqrt(np.mean(np.square(samples), axis=0))


def pick_loudest_window(raw, sample_rate: int, window_seconds: float):
    window = int(round(window_seconds * sample_rate))
    if window <= 0 or raw.shape[0] <= window:
        return raw, 0, raw.shape[0]

    power = np.mean(np.square(raw), axis=1)
    cumsum = np.concatenate(([0.0], np.cumsum(power)))
    step = max(1, window // 8)
    starts = np.arange(0, raw.shape[0] - window + 1, step)
    scores = cumsum[starts + window] - cumsum[starts]
    start = int(starts[int(np.argmax(scores))])
    return raw[start:start + window], start, start + window


def gcc_phat(sig, refsig, sample_rate: int, max_tau: float, interp: int):
    sig = np.asarray(sig, dtype=float) - np.mean(sig)
    refsig = np.asarray(refsig, dtype=float) - np.mean(refsig)

    n = sig.size + refsig.size
    nfft = 1 << (n - 1).bit_length()
    sig_fft = np.fft.rfft(sig, n=nfft)
    ref_fft = np.fft.rfft(refsig, n=nfft)
    cross = sig_fft * np.conj(ref_fft)
    denom = np.abs(cross)
    cross = np.divide(cross, denom, out=np.zeros_like(cross), where=denom > 1e-12)

    corr = np.fft.irfft(cross, n=nfft * interp)
    max_shift = min(int(interp * sample_rate * max_tau), corr.size // 2)
    if max_shift < 1:
        raise ValueError("max_tau is too small for the requested sample rate/interpolation")

    window = np.concatenate((corr[-max_shift:], corr[:max_shift + 1]))
    peak_index = int(np.argmax(np.abs(window)))
    shift = peak_index - max_shift
    tau = shift / float(interp * sample_rate)
    peak = float(np.abs(window[peak_index]))
    floor = float(np.median(np.abs(window)) + 1e-12)
    confidence = peak / floor
    return tau, shift, confidence


def estimate_direction(raw_mics, sample_rate: int, positions, speed: float, max_tau: float, max_tau_margin: float, interp: int, invert_delays: bool, azimuth_offset_degrees: float):
    rows = []
    rhs = []
    pair_results = []

    for i, j in itertools.combinations(range(raw_mics.shape[1]), 2):
        pair_distance = float(np.linalg.norm(positions[i] - positions[j]))
        physical_max_tau = pair_distance / speed
        pair_max_tau = max_tau if max_tau > 0 else physical_max_tau * max_tau_margin
        tau, shift, confidence = gcc_phat(raw_mics[:, i], raw_mics[:, j], sample_rate, pair_max_tau, interp)
        if invert_delays:
            tau = -tau
            shift = -shift

        delta = positions[i, :2] - positions[j, :2]
        rows.append(delta)
        rhs.append(-speed * tau)
        pair_results.append({
            "pair": [i, j],
            "tau_seconds": tau,
            "shift_samples_interp": shift,
            "confidence": confidence,
            "pair_distance_m": pair_distance,
            "physical_max_tau_seconds": physical_max_tau,
            "search_max_tau_seconds": pair_max_tau,
        })

    rows = np.asarray(rows, dtype=float)
    rhs = np.asarray(rhs, dtype=float)
    horizontal, residuals, rank, _ = np.linalg.lstsq(rows, rhs, rcond=None)

    horizontal_norm = float(np.linalg.norm(horizontal))
    clamped_norm = min(horizontal_norm, 1.0)
    z = math.sqrt(max(0.0, 1.0 - clamped_norm * clamped_norm))
    direction = np.array([float(horizontal[0]), float(horizontal[1]), z], dtype=float)

    norm = float(np.linalg.norm(direction))
    if norm > 0:
        direction = direction / norm

    raw_azimuth = (math.degrees(math.atan2(float(direction[0]), float(direction[1]))) + 360.0) % 360.0
    azimuth = (raw_azimuth + azimuth_offset_degrees) % 360.0
    elevation = math.degrees(math.atan2(float(direction[2]), math.hypot(float(direction[0]), float(direction[1]))))
    residual = float(residuals[0]) if residuals.size else 0.0

    return {
        "x": float(direction[0]),
        "y": float(direction[1]),
        "z": float(direction[2]),
        "azimuth_degrees": azimuth,
        "raw_azimuth_degrees": raw_azimuth,
        "azimuth_offset_degrees": azimuth_offset_degrees,
        "elevation_degrees": elevation,
        "horizontal_norm_before_clamp": horizontal_norm,
        "residual": residual,
        "rank": int(rank),
        "pairs": pair_results,
    }


def save_capture(path: Path, audio, raw_mics, sample_rate: int, channels: list[int], device, label: str, estimate: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        audio=audio,
        raw_mics=raw_mics,
        sample_rate=sample_rate,
        raw_channels=np.asarray(channels, dtype=int),
        device=str(device),
        label=label,
        estimate=json.dumps(estimate),
    )


def default_capture_name(label: str) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    suffix = f"_{label}" if label else ""
    return Path("captures") / f"raw_doa_{stamp}{suffix}.npz"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Record XVF3800 raw channels and estimate a first-pass 3D DoA vector.")
    parser.add_argument("--list-devices", action="store_true", help="Print sounddevice devices and exit.")
    parser.add_argument("--device", default=None, help="sounddevice device index/name. Defaults to first 6-channel reSpeaker/XVF3800 device.")
    parser.add_argument("--sample-rate", type=int, default=16000, help="Capture sample rate.")
    parser.add_argument("--channels", type=int, default=6, help="Total channels to record from the USB device.")
    parser.add_argument("--raw-channels", default="2,3,4,5", help="Zero-based raw mic channel indexes inside the USB capture stream.")
    parser.add_argument("--seconds", type=float, default=3.0, help="Seconds to record.")
    parser.add_argument("--analysis-window", type=float, default=0.25, help="Analyze the loudest window of this duration.")
    parser.add_argument("--geometry", type=parse_geometry, default=DEFAULT_GEOMETRY, help="12 comma-separated mic coordinates in meters.")
    parser.add_argument("--speed", type=float, default=SPEED_OF_SOUND, help="Speed of sound in m/s.")
    parser.add_argument("--max-tau", type=float, default=0.0, help="Maximum pair delay to search, seconds. 0 means derive it from mic spacing.")
    parser.add_argument("--max-tau-margin", type=float, default=1.15, help="Multiplier for geometry-derived max delay when --max-tau is 0.")
    parser.add_argument("--interp", type=int, default=16, help="GCC-PHAT interpolation factor.")
    parser.add_argument("--clip-threshold", type=float, default=0.95, help="Absolute raw-channel peak threshold used for clipping warnings.")
    parser.add_argument("--azimuth-offset-degrees", type=float, default=274.7, help="Calibration offset added to raw estimated azimuth.")
    parser.add_argument("--invert-delays", action="store_true", help="Flip TDOA sign if known positions come out backwards.")
    parser.add_argument("--label", default="", help="Optional label used in saved capture filename.")
    parser.add_argument("--save", action="store_true", help="Save the full capture as captures/raw_doa_*.npz.")
    parser.add_argument("--output", type=Path, default=None, help="Explicit .npz path when --save is used.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    load_deps()

    if args.list_devices:
        print(sd.query_devices())
        return 0

    raw_channels = parse_int_list(args.raw_channels)
    if len(raw_channels) != 4:
        raise SystemExit("--raw-channels must name exactly four channels, for example 2,3,4,5")
    if max(raw_channels) >= args.channels or min(raw_channels) < 0:
        raise SystemExit("--raw-channels must be within the recorded channel count")

    device = parse_device(args.device) if args.device is not None else find_respeaker_device()
    info = device_summary(device)
    max_inputs = int(info.get("max_input_channels", 0))
    if max_inputs < args.channels:
        raise SystemExit(
            f"Selected input device {device!r} has only {max_inputs} input channels, "
            f"but --channels is {args.channels}. Run `python raw_doa_probe.py --list-devices` "
            "and choose the reSpeaker ALSA device with 6 inputs."
        )

    frames = int(round(args.seconds * args.sample_rate))
    print(
        f"Recording {args.seconds:.2f}s from device {device!r} "
        f"({info.get('name')}), {args.channels}/{max_inputs} channels at {args.sample_rate} Hz..."
    )
    audio = sd.rec(frames, samplerate=args.sample_rate, channels=args.channels, dtype="float64", device=device, blocking=True)

    raw_mics = audio[:, raw_channels]
    window, start, stop = pick_loudest_window(raw_mics, args.sample_rate, args.analysis_window)
    positions = geometry_array(args.geometry)
    estimate = estimate_direction(window, args.sample_rate, positions, args.speed, args.max_tau, args.max_tau_margin, args.interp, args.invert_delays, args.azimuth_offset_degrees)

    all_rms = rms(audio)
    raw_rms = rms(raw_mics)
    raw_peak = np.max(np.abs(raw_mics), axis=0)
    clipped_channels = [int(i) for i, peak in enumerate(raw_peak) if peak >= args.clip_threshold]

    pair_confidences = [pair["confidence"] for pair in estimate["pairs"]]
    quality_notes = []
    if clipped_channels:
        quality_notes.append("raw channels clipped; repeat with a quieter or farther sound")
    if pair_confidences and min(pair_confidences) < 2.0:
        quality_notes.append("at least one mic-pair correlation is weak; try a sharper isolated sound or quieter room")
    if estimate["horizontal_norm_before_clamp"] > 1.05:
        quality_notes.append("estimated horizontal norm is physically too large; delays may be noisy or channel geometry/order may be wrong")

    report = {
        "device": str(device),
        "sample_rate": args.sample_rate,
        "seconds": args.seconds,
        "analysis_window_samples": [int(start), int(stop)],
        "raw_channels": raw_channels,
        "all_channel_rms": [float(v) for v in all_rms],
        "raw_channel_rms": [float(v) for v in raw_rms],
        "raw_channel_peak": [float(v) for v in raw_peak],
        "clip_threshold": args.clip_threshold,
        "clipped_raw_channels": clipped_channels,
        "clipping_warning": bool(clipped_channels),
        "quality_notes": quality_notes,
        "estimate": estimate,
    }

    print(json.dumps(report, indent=2))

    if args.save:
        output = args.output or default_capture_name(args.label)
        save_capture(output, audio, raw_mics, args.sample_rate, raw_channels, device, args.label, estimate)
        print(f"Saved capture: {output}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
