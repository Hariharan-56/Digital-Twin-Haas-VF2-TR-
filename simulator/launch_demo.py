"""One-command demo launcher for the Haas VF-2TR Digital Twin simulator and SCADA dashboard."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import socket
import subprocess
import sys
import time

try:
    from simulator.config import get_dashboard_host, get_dashboard_port
except ImportError:
    from config import get_dashboard_host, get_dashboard_port


REPO_ROOT = Path(__file__).resolve().parent.parent
DASHBOARD_SCRIPT = "simulator/web_dashboard.py"
STREAM_SCRIPT = "simulator/stream_to_unreal.py"
DASHBOARD_HOST = get_dashboard_host()
DASHBOARD_PORT = get_dashboard_port()


@dataclass(frozen=True)
class DemoPreset:
    """Named demonstration scenario mapping to stream_to_unreal.py arguments."""

    name: str
    description: str
    args: tuple[str, ...]


PRESETS: dict[str, DemoPreset] = {
    "healthy": DemoPreset(
        name="healthy",
        description="Healthy cut baseline (STEEL_4140)",
        args=("simulator/demo_cut.nc", "--signals", "--predict", "--material", "STEEL_4140"),
    ),
    "adaptive": DemoPreset(
        name="adaptive",
        description="Chatter & steel with adaptive feed, SSV, and thermal compensation",
        args=(
            "simulator/demo_cut.nc",
            "--signals",
            "--predict",
            "--material",
            "STEEL_4140",
            "--adaptive",
            "--target-load",
            "8.0",
            "--ssv",
            "--thermal-comp",
        ),
    ),
    "worn-atc": DemoPreset(
        name="worn-atc",
        description="Worn tool progression with automatic tool change (ATC)",
        args=(
            "simulator/demo_cut.nc",
            "--signals",
            "--predict",
            "--material",
            "STEEL_4140",
            "--initial-wear",
            "0.298",
            "--auto-atc",
        ),
    ),
    "multitool": DemoPreset(
        name="multitool",
        description="Multi-tool roughing and finishing sequence",
        args=("simulator/demo_multitool.nc", "--signals", "--predict", "--material", "STEEL_4140"),
    ),
    "fault": DemoPreset(
        name="fault",
        description="Fault injection & 3D exploded fault view demo (bearing)",
        args=(
            "simulator/demo_cut.nc",
            "--signals",
            "--predict",
            "--material",
            "STEEL_4140",
            "--fault-view",
            "--force-fault",
            "bearing",
        ),
    ),
}


def print_presets() -> None:
    """Print all available demo presets and their resolved relative commands."""
    print("Available Haas VF-2TR Demo Presets:")
    print("-" * 78)
    for preset in PRESETS.values():
        cmd = " ".join(["python", STREAM_SCRIPT, *preset.args])
        print(f"  {preset.name:<10} : {preset.description}")
        print(f"               {cmd}")
    print("-" * 78)


def print_preflight_checklist(offline: bool) -> None:
    """Print the Unreal Engine 5.8 pre-flight checklist box."""
    lines = [
        "UNREAL ENGINE 5.8 PRE-FLIGHT CHECKLIST",
        "1. Open /Game/L_CNC_Machine in Unreal Engine 5.8",
        "2. Type WebControl.StartServer in the Unreal Cmd bar",
        "3. Press Alt + P to start Play mode",
        "   Controls: 1/2/3 camera views | F9 Quality/Fast | F10 Look A/B",
        f"4. Open http://{DASHBOARD_HOST}:{DASHBOARD_PORT}/ in a browser (5-tab Web SCADA)",
    ]
    if offline:
        lines.append("   [OFFLINE MODE] Stream runs with --dry-run (no Unreal connection required)")
    width = max(len(line) for line in lines) + 4
    border = "+" + "-" * width + "+"
    print(border)
    for idx, line in enumerate(lines):
        print(f"|  {line:<{width - 4}}  |")
        if idx == 0:
            print(border)
    print(border)


def build_commands(
    preset_name: str,
    offline: bool,
    no_dashboard: bool,
    extra_args: list[str],
) -> tuple[list[str] | None, list[str]]:
    """Build the dashboard and stream_to_unreal commands."""
    preset = PRESETS[preset_name]
    filtered_extra = [arg for arg in extra_args if arg != "--"]

    dash_cmd: list[str] | None = None
    if not no_dashboard:
        dash_cmd = [sys.executable, DASHBOARD_SCRIPT]

    stream_cmd = [sys.executable, STREAM_SCRIPT, *preset.args]
    if offline and "--dry-run" not in filtered_extra:
        stream_cmd.append("--dry-run")
    stream_cmd.extend(filtered_extra)
    return dash_cmd, stream_cmd


def _format_relative_cmd(cmd: list[str]) -> str:
    """Format a command list using relative 'python' instead of the full interpreter path."""
    if not cmd:
        return ""
    return " ".join(["python", *cmd[1:]])


def wait_for_port(host: str, port: int, timeout_s: float = 5.0) -> bool:
    """Poll until a local TCP port accepts connections or timeout expires."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def _terminate_process(proc: subprocess.Popen[bytes] | subprocess.Popen[str] | None) -> None:
    """Cleanly terminate a background subprocess."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2.0)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for launching a preset Haas VF-2TR demo."""
    parser = argparse.ArgumentParser(
        description="One-command demo launcher for Haas VF-2TR simulator and SCADA dashboard."
    )
    parser.add_argument(
        "--preset",
        choices=list(PRESETS.keys()),
        default="healthy",
        help="Named demo preset to launch (default: healthy).",
    )
    parser.add_argument(
        "--list-presets",
        action="store_true",
        help="List all supported presets and exit.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Append --dry-run to stream_to_unreal.py so the simulation runs without Unreal Engine.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print pre-flight checklist and resolved commands, then exit 0 without spawning servers.",
    )
    parser.add_argument(
        "--no-dashboard",
        action="store_true",
        help="Skip launching simulator/web_dashboard.py in the background.",
    )
    args, extra_args = parser.parse_known_args(argv)

    if args.list_presets:
        print_presets()
        return 0

    dash_cmd, stream_cmd = build_commands(
        preset_name=args.preset,
        offline=args.offline,
        no_dashboard=args.no_dashboard,
        extra_args=extra_args,
    )

    print_preflight_checklist(offline=args.offline)
    print(f"Preset:            {args.preset} ({PRESETS[args.preset].description})")
    if dash_cmd is not None:
        print(f"Dashboard Command: {_format_relative_cmd(dash_cmd)}")
    else:
        print("Dashboard Command: (skipped via --no-dashboard)")
    print(f"Stream Command:    {_format_relative_cmd(stream_cmd)}")

    if args.dry_run:
        print("[DRY-RUN] Exiting 0 without starting background or streaming processes.")
        return 0

    dash_proc: subprocess.Popen[str] | None = None
    try:
        if dash_cmd is not None:
            print(f"Starting web dashboard on http://{DASHBOARD_HOST}:{DASHBOARD_PORT}/ ...")
            dash_proc = subprocess.Popen(
                dash_cmd,
                cwd=str(REPO_ROOT),
                text=True,
            )
            if wait_for_port(DASHBOARD_HOST, DASHBOARD_PORT, timeout_s=5.0):
                print("Web dashboard is ready.")
            else:
                print("Web dashboard started (still initializing port 8050).")

        print(f"Launching simulator stream ({args.preset})...")
        stream_proc = subprocess.run(
            stream_cmd,
            cwd=str(REPO_ROOT),
            check=False,
        )
        return stream_proc.returncode
    except KeyboardInterrupt:
        print("\nInterrupted by user; shutting down...")
        return 130
    finally:
        _terminate_process(dash_proc)


if __name__ == "__main__":
    raise SystemExit(main())
