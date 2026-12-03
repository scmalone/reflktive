from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "benchmark-panel-rate.py"


def load_script_module():
    spec = importlib.util.spec_from_file_location("benchmark_panel_rate", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parser_defaults_to_twenty_frames_and_requires_a_matrix_class() -> None:
    parser = load_script_module().build_parser()

    args = parser.parse_args(["frame.png", "--payload-class", "static-studio-png"])

    assert args.frames == 20
    assert args.payload_class == "static-studio-png"


def test_parser_rejects_an_out_of_matrix_payload_class() -> None:
    parser = load_script_module().build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["frame.png", "--payload-class", "arbitrary-png"])


def test_measure_rate_records_each_acknowledgment_and_lateness() -> None:
    module = load_script_module()

    class Receipt:
        submitted_frame_bytes = 9
        acknowledged_at_epoch = 123.45
        send_duration_seconds = 0.004321

    class Sender:
        def send(self, payload):
            assert payload == b"jpeg-bytes"
            return Receipt()

    result = module.measure_rate(Sender(), b"jpeg-bytes", rate=1000, frames=2)

    assert result["fps"] == 1000
    assert result["frames"] == 2
    assert result["mean_send_ms"] == 4.3
    assert result["max_send_ms"] == 4.3
    assert len(result["acknowledgments"]) == 2
    assert result["acknowledgments"][0] == {
        "frame": 1,
        "requested_fps": 1000,
        "submitted_frame_bytes": 9,
        "acknowledged_at_epoch": 123.45,
        "send_ms": 4.321,
        "scheduling_lateness_ms": pytest.approx(0, abs=0.1),
    }
