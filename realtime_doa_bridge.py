#!/usr/bin/env python3
"""Stream 2D direction-of-arrival frames from an XVF3800 host tool to Three.js.

The browser consumes JSON frames over WebSocket:
{"x": 0.0, "y": 1.0, "z": 0.0, "volume": 350.0, "azimuth_degrees": 0.0, "speech": true}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
from pathlib import Path
import shlex
import subprocess
import sys
import time
from typing import Iterable

NUMBER_RE = re.compile(
    r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?|[-+]?nan|[-+]?inf",
    re.IGNORECASE,
)


def extract_numbers(text: str) -> list[float]:
    values: list[float] = []
    for match in NUMBER_RE.findall(text):
        try:
            values.append(float(match))
        except ValueError:
            pass
    return values


def command_numbers(output: str, command: str) -> list[float]:
    command = command.upper()
    candidates = []
    for line in output.splitlines():
        upper_line = line.upper()
        if command in upper_line and not upper_line.lstrip().startswith("READCMD"):
            candidates.append(line)

    if candidates:
        return extract_numbers(candidates[-1])

    return extract_numbers(output)


def coerce_speech(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "none", "nan"}
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return bool(value)
    return math.isfinite(number) and number != 0


def build_payload(
    azimuth_degrees: float,
    speech_detected: object = True,
    energy: float | None = None,
    fallback_volume: float = 350.0,
    angle_offset_degrees: float = 0.0,
    volume_floor: float = 0.0,
    mirror_x: bool = False,
    volume_scale: float = 1.0,
    volume_max: float | None = 2000.0,
    source: str = "xvf_host",
) -> dict[str, object]:
    speech = coerce_speech(speech_detected)
    azimuth = (float(azimuth_degrees) + angle_offset_degrees) % 360.0
    radians = math.radians(azimuth)
    x = math.sin(radians)
    y = math.cos(radians)
    if mirror_x:
        x = -x

    raw_volume = 0.0
    volume = 0.0
    if energy is not None and math.isfinite(float(energy)):
        raw_volume = max(0.0, float(energy))

    if speech:
        usable_energy = raw_volume > 0
        volume = raw_volume * volume_scale if usable_energy else fallback_volume
        volume = max(volume_floor, volume)
        if volume_max is not None and volume_max > 0:
            volume = min(volume, volume_max)

    return {
        "x": x,
        "y": y,
        "z": 0.0,
        "volume": volume,
        "rawVolume": raw_volume,
        "azimuth_degrees": azimuth,
        "speech": speech,
        "source": source,
        "timestamp": time.time(),
    }


def build_host_argv(args: argparse.Namespace, command: str) -> list[str]:
    host_args = shlex.split(args.host_args)
    if args.xvf_host.endswith(".py"):
        return [sys.executable, args.xvf_host, *host_args, command]
    return [args.xvf_host, *host_args, command]


def run_host_command(args: argparse.Namespace, command: str) -> str:
    argv = build_host_argv(args, command)
    completed = subprocess.run(
        argv,
        capture_output=True,
        check=False,
        text=True,
        timeout=args.timeout,
    )
    output = "\n".join(part for part in (completed.stdout, completed.stderr) if part)
    if completed.returncode != 0:
        raise RuntimeError(f"{command} failed with exit code {completed.returncode}: {output.strip()}")
    return output


def first_finite(values: Iterable[float]) -> float | None:
    for value in values:
        if math.isfinite(value):
            return value
    return None


def read_doa(args: argparse.Namespace) -> tuple[float, bool]:
    output = run_host_command(args, args.doa_command)
    values = command_numbers(output, args.doa_command)
    if not values:
        raise RuntimeError(f"Could not parse DoA from output: {output.strip()}")

    if args.doa_command.upper() == "DOA_VALUE":
        azimuth = first_finite(values)
        if azimuth is None:
            raise RuntimeError(f"DoA output did not contain a finite angle: {output.strip()}")
        speech = values[1] if len(values) > 1 else True
        return azimuth % 360.0, coerce_speech(speech)

    value = first_finite(values)
    if value is None:
        raise RuntimeError(f"DoA output did not contain a finite angle: {output.strip()}")

    units = args.doa_units
    if units == "auto":
        units = "radians" if abs(value) <= math.tau else "degrees"

    azimuth = math.degrees(value) if units == "radians" else value
    return azimuth % 360.0, True


def read_energy(args: argparse.Namespace) -> float | None:
    if not args.energy_command:
        return None

    output = run_host_command(args, args.energy_command)
    values = [value for value in command_numbers(output, args.energy_command) if math.isfinite(value)]
    values = [value for value in values if value >= 0]
    if not values:
        return None
    return max(values)


def read_xvf_frame(args: argparse.Namespace) -> dict[str, object]:
    azimuth, speech = read_doa(args)
    energy = None
    if args.energy_command:
        try:
            energy = read_energy(args)
            speech = speech or bool(energy and energy > 0)
        except Exception as exc:  # Keep the direction bridge alive if energy is unavailable.
            if args.require_energy:
                raise
            print(f"warning: {exc}", file=sys.stderr)

    return build_payload(
        azimuth,
        speech,
        energy,
        args.fallback_volume,
        args.angle_offset_degrees,
        args.volume_floor,
        args.mirror_x,
        args.volume_scale,
        args.volume_max,
        source="xvf_host",
    )


def read_mock_frame(args: argparse.Namespace) -> dict[str, object]:
    period = max(args.mock_period, 0.1)
    phase = (time.monotonic() % period) / period
    azimuth = phase * 360.0
    energy = args.fallback_volume * (0.75 + 0.25 * math.sin(phase * math.tau))
    return build_payload(
        azimuth,
        True,
        energy,
        args.fallback_volume,
        args.angle_offset_degrees,
        args.volume_floor,
        args.mirror_x,
        1.0,
        None,
        source="mock",
    )


def read_frame(args: argparse.Namespace) -> dict[str, object]:
    if args.mock:
        return read_mock_frame(args)
    return read_xvf_frame(args)


async def run_server(args: argparse.Namespace) -> int:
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

    async def handler(websocket):
        clients.add(websocket)
        try:
            if last_frame is not None:
                await websocket.send(json.dumps(last_frame, separators=(",", ":")))
            await websocket.wait_closed()
        finally:
            clients.discard(websocket)

    async with websockets.serve(handler, args.host, args.port):
        print(f"DoA bridge listening on ws://{args.host}:{args.port}")
        print("Press Ctrl+C to stop.")
        last_error = ""
        while True:
            try:
                last_frame = read_frame(args)
                last_error = ""
            except Exception as exc:
                message = str(exc)
                if message != last_error:
                    print(f"warning: {message}", file=sys.stderr)
                    last_error = message
                await asyncio.sleep(max(args.interval, 1.0))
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
        description="Bridge XVF3800 2D direction-of-arrival data to the Three.js app over WebSocket."
    )
    parser.add_argument("--xvf-host", help="Path to xvf_host.py or the compiled xvf_host executable.")
    parser.add_argument(
        "--host-args",
        default="",
        help='Extra arguments passed before the command, for example: --host-args "--use usb"',
    )
    parser.add_argument("--doa-command", default="DOA_VALUE", help="Host command used for horizontal DoA.")
    parser.add_argument(
        "--doa-units",
        choices=("auto", "degrees", "radians"),
        default="auto",
        help="Units for non-DOA_VALUE angle commands.",
    )
    parser.add_argument("--energy-command", default="AEC_SPENERGY_VALUES", help="Host command used for volume.")
    parser.add_argument("--no-energy", action="store_true", help="Only read DoA and use fallback volume when speech is detected.")
    parser.add_argument("--require-energy", action="store_true", help="Stop frame generation if the energy command fails.")
    parser.add_argument("--host", default="127.0.0.1", help="WebSocket bind host.")
    parser.add_argument("--port", type=int, default=8765, help="WebSocket bind port.")
    parser.add_argument("--interval", type=float, default=0.2, help="Polling interval in seconds.")
    parser.add_argument("--timeout", type=float, default=2.0, help="Host command timeout in seconds.")
    parser.add_argument("--fallback-volume", type=float, default=350.0, help="Volume used when speech is detected but energy is unavailable.")
    parser.add_argument("--volume-scale", type=float, default=1.0, help="Multiplier for AEC_SPENERGY_VALUES.")
    parser.add_argument("--volume-max", type=float, default=2000.0, help="Maximum scaled volume sent to the browser; use 0 to disable.")
    parser.add_argument("--volume-floor", type=float, default=0.0, help="Minimum non-zero volume while speech is detected.")
    parser.add_argument("--angle-offset-degrees", type=float, default=0.0, help="Calibration offset for device orientation.")
    parser.add_argument("--mirror-x", action="store_true", help="Mirror the x axis if the visual direction is reversed.")
    parser.add_argument("--mock", action="store_true", help="Generate a rotating test direction without microphone hardware.")
    parser.add_argument("--mock-period", type=float, default=8.0, help="Seconds per full mock rotation.")
    parser.add_argument("--once", action="store_true", help="Print one JSON frame and exit without starting WebSocket.")
    parser.add_argument("--print-frames", action="store_true", help="Print each outgoing JSON frame.")
    args = parser.parse_args(argv)

    if args.no_energy:
        args.energy_command = ""

    if args.volume_max <= 0:
        args.volume_max = None

    if not args.mock:
        if not args.xvf_host:
            parser.error("--xvf-host is required unless --mock is used")
        if args.xvf_host.startswith("/path/to/"):
            parser.error("replace the placeholder /path/to/... with the real path to xvf_host.py or xvf_host")

        host_path = Path(args.xvf_host).expanduser()
        if not host_path.exists():
            parser.error(f"--xvf-host does not exist: {host_path}")
        args.xvf_host = str(host_path)

    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.once:
        print(json.dumps(read_frame(args), separators=(",", ":")))
        return 0

    try:
        return asyncio.run(run_server(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
