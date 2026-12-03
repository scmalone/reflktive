#!/usr/bin/env python3
"""Measure acknowledged panel-send timing at fixed frame rates."""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from studio.benchmark import PAYLOAD_CLASSES, payload_metadata
from studio.frame_sender import FrameSender


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frame", type=Path, help="existing PNG/JPEG frame")
    parser.add_argument(
        "--payload-class",
        required=True,
        choices=PAYLOAD_CLASSES,
        help="evidence scope, for example static-studio-png or video-frame-jpeg",
    )
    parser.add_argument("--device", default="0416:5302")
    parser.add_argument("--frames", type=int, default=20)
    parser.add_argument("--rates", type=float, nargs="+", default=[1, 5, 10, 15, 30])
    return parser


def measure_rate(sender, payload: bytes, *, rate: float, frames: int) -> dict[str, object]:
    interval = 1 / rate
    acknowledgments = []
    deadline = time.perf_counter()
    for frame_number in range(1, frames + 1):
        now = time.perf_counter()
        if now < deadline:
            time.sleep(deadline - now)
        started = time.perf_counter()
        lateness = max(0.0, started - deadline)
        receipt = sender.send(payload)
        acknowledgments.append({
            "frame": frame_number,
            "requested_fps": rate,
            "submitted_frame_bytes": receipt.submitted_frame_bytes,
            "acknowledged_at_epoch": receipt.acknowledged_at_epoch,
            "send_ms": round(receipt.send_duration_seconds * 1000, 3),
            "scheduling_lateness_ms": round(lateness * 1000, 3),
        })
        deadline += interval
    durations = [row["send_ms"] for row in acknowledgments]
    lateness = [row["scheduling_lateness_ms"] for row in acknowledgments]
    return {
        "fps": rate,
        "frames": frames,
        "mean_send_ms": round(statistics.mean(durations), 1),
        "max_send_ms": round(max(durations), 1),
        "max_late_ms": round(max(lateness), 1),
        "acknowledgments": acknowledgments,
    }


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    payload = args.frame.read_bytes()
    metadata = payload_metadata(args.frame, args.payload_class, payload)
    sender = FrameSender(args.device)
    resolution = sender.read_resolution()
    if resolution is None:
        raise SystemExit("panel sender did not report a resolution")
    results = []
    try:
        for rate in args.rates:
            results.append(measure_rate(sender, payload, rate=rate, frames=args.frames))
    finally:
        sender.close()
    print(json.dumps({"resolution": resolution, **metadata, "rates": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
