"""Unified test runner for all Haas VF-2TR Digital Twin simulator test suites."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys
import time


REPO_ROOT = Path(__file__).resolve().parent.parent
FALLBACK_MACHINE_SIM_FLAGS = [
    "--test-phase7",
    "--test-phase8",
    "--test-phase9",
    "--test-phase10",
    "--test-phase11",
    "--test-phase12",
    "--test-phase13",
]
STREAM_TEST_FLAGS = ["--test-phase7"]
PHASE_FLAG_RE = re.compile(r"--test-phase(\d+)\b")


@dataclass(frozen=True)
class TestSuiteSpec:
    """Definition of a single CLI test suite invocation."""

    name: str
    module: str
    flag: str

    @property
    def command_display(self) -> str:
        """Return the relative command string for display."""
        return f"python -m {self.module} {self.flag}"


@dataclass(frozen=True)
class TestSuiteResult:
    """Execution outcome for a single test suite."""

    spec: TestSuiteSpec
    passed: bool
    exit_code: int
    duration_s: float
    diagnostic: str = ""


def _discover_phase_flags(module: str, fallback: list[str]) -> list[str]:
    """Inspect `<module> --help` to discover `--test-phaseN` flags sorted numerically."""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", module, "--help"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        text = f"{proc.stdout}\n{proc.stderr}"
        numbers = sorted({int(m.group(1)) for m in PHASE_FLAG_RE.finditer(text)})
        if numbers:
            return [f"--test-phase{n}" for n in numbers]
    except Exception:
        pass
    return list(fallback)


def discover_suites() -> list[TestSuiteSpec]:
    """Build the ordered list of simulator test suites."""
    suites: list[TestSuiteSpec] = []
    for flag in _discover_phase_flags("simulator.machine_sim", FALLBACK_MACHINE_SIM_FLAGS):
        phase_num = flag.replace("--test-phase", "")
        suites.append(
            TestSuiteSpec(
                name=f"machine_sim Phase {phase_num}",
                module="simulator.machine_sim",
                flag=flag,
            )
        )
    for flag in _discover_phase_flags("simulator.stream_to_unreal", STREAM_TEST_FLAGS):
        phase_num = flag.replace("--test-phase", "")
        suites.append(
            TestSuiteSpec(
                name=f"stream_to_unreal Phase {phase_num}",
                module="simulator.stream_to_unreal",
                flag=flag,
            )
        )
    return suites


def _format_failure_diagnostic(stdout: str, stderr: str, max_lines: int = 12) -> str:
    """Extract concise tail lines from stdout/stderr for failed suites."""
    lines = [line.rstrip() for line in f"{stdout}\n{stderr}".splitlines() if line.strip()]
    if not lines:
        return "(no output captured)"
    return "\n".join(lines[-max_lines:])


def run_suite(spec: TestSuiteSpec, verbose: bool = False) -> TestSuiteResult:
    """Execute one test suite in a subprocess and record status, exit code, and timing."""
    start = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", spec.module, spec.flag],
        cwd=str(REPO_ROOT),
        capture_output=not verbose,
        text=True,
        check=False,
    )
    elapsed = time.perf_counter() - start
    passed = proc.returncode == 0
    diagnostic = ""
    if not passed and not verbose:
        diagnostic = _format_failure_diagnostic(proc.stdout, proc.stderr)
    return TestSuiteResult(
        spec=spec,
        passed=passed,
        exit_code=proc.returncode,
        duration_s=elapsed,
        diagnostic=diagnostic,
    )


def print_summary_table(results: list[TestSuiteResult], total_elapsed_s: float) -> None:
    """Print an aligned summary table and overall pass/fail footer."""
    name_w = max([len("Suite Name"), *(len(r.spec.name) for r in results)])
    cmd_w = max([len("Command"), *(len(r.spec.command_display) for r in results)])
    status_w = len("Status")
    exit_w = max(len("Exit"), 4)
    dur_w = max(len("Duration"), 8)

    header = (
        f"{'Suite Name':<{name_w}} | "
        f"{'Command':<{cmd_w}} | "
        f"{'Status':<{status_w}} | "
        f"{'Exit':>{exit_w}} | "
        f"{'Duration':>{dur_w}}"
    )
    sep = "-" * len(header)
    print()
    print(sep)
    print(header)
    print(sep)
    for res in results:
        status = "PASS" if res.passed else "FAIL"
        dur_str = f"{res.duration_s:.3f}s"
        print(
            f"{res.spec.name:<{name_w}} | "
            f"{res.spec.command_display:<{cmd_w}} | "
            f"{status:<{status_w}} | "
            f"{res.exit_code:>{exit_w}} | "
            f"{dur_str:>{dur_w}}"
        )
    print(sep)

    passed_count = sum(1 for r in results if r.passed)
    total_count = len(results)
    print(f"SUMMARY: {passed_count} / {total_count} PASSED | Total Elapsed: {total_elapsed_s:.3f}s")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for running all simulator test suites."""
    parser = argparse.ArgumentParser(
        description="Run all Haas VF-2TR Digital Twin simulator test suites."
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Stream full subprocess output while tests run.",
    )
    args = parser.parse_args(argv)

    suites = discover_suites()
    if not suites:
        print("ERROR: No test suites discovered.", file=sys.stderr)
        return 1

    print(f"Discovered {len(suites)} simulator test suites. Running from repository root...")
    overall_start = time.perf_counter()
    results: list[TestSuiteResult] = []
    for spec in suites:
        print(f"  -> Running {spec.name} ({spec.command_display})...", flush=True)
        res = run_suite(spec, verbose=args.verbose)
        results.append(res)
        if not res.passed:
            print(f"     [FAIL] exit={res.exit_code} ({res.duration_s:.3f}s)", file=sys.stderr)
            if res.diagnostic:
                print(res.diagnostic, file=sys.stderr)

    total_elapsed = time.perf_counter() - overall_start
    print_summary_table(results, total_elapsed)
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
