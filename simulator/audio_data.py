"""
Haas VF-2TR 5-Axis CNC Digital Twin - Feature C: Sound as Data (--audio-data)
=============================================================================
SYNTHETIC DIGITAL TWIN PHYSICAL ACOUSTIC MODEL — NOT PHYSICAL MICROPHONE RECORDINGS

This module implements discrete-time acoustic waveform synthesis, Short-Time
Fourier Transform (STFT) spectral analysis, and spectral chatter detection.
All waveforms, spectra, and modulations are deterministically generated from
physics telemetry (spindle speed, flute impact kinematics, Kienzle cutting force,
and structural dynamic chatter vibrations).

Metadata Tag:
    "audio_source": "SYNTHETIC_DIGITAL_TWIN_AUDIO"

References:
    - ASSUMPTIONS.md Section 9: Feature C: Sound as Data (--audio-data)
    - Altintas, Y. (2012). Manufacturing Automation: Metal Cutting Mechanics,
      Machine Tool Vibrations, and CNC Design. Cambridge University Press.
"""

from __future__ import annotations

import os
import json
import time
import math
import queue
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Any

import numpy as np

# Module-level metadata tag
AUDIO_SOURCE_TAG = "SYNTHETIC_DIGITAL_TWIN_AUDIO"


@dataclass
class AudioConfig:
    """Acoustic synthesis, FFT analysis, and spectral chatter detector parameters."""
    sample_rate_hz: int = 16000          # 16.0 kHz industrial acoustic sampling rate
    fft_window_size: int = 1024          # 1024-point FFT window (64.0 ms at 16 kHz)
    hop_size: int = 512                  # 512-point STFT hop (50% overlap, 32.0 ms)
    flutes: int = 4                      # Default 4-flute carousel endmill

    # Kinematic tooth-pass harmonics
    amp_tpf_fundamental: float = 1.0     # Normalized fundamental amplitude (f_TPF)
    amp_tpf_harmonic2: float = 0.55      # 2nd harmonic amplitude (2 * f_TPF)
    amp_tpf_harmonic3: float = 0.25      # 3rd harmonic amplitude (3 * f_TPF)

    # Broadband friction noise
    noise_idle: float = 0.02             # Idle acoustic floor (bearings, purge, fans)
    noise_load_gain: float = 0.35        # Cutting shear noise gain scaling with spindle load

    # Regenerative chatter tone
    chatter_center_freq_hz: float = 2150.0  # Spindle/trunnion structural resonance (Hz)
    chatter_mod_width_hz: float = 65.0      # Flutter modulation bandwidth (+-65 Hz)
    chatter_mod_rate_hz: float = 2.0        # Sinusoidal modulation frequency (Hz)
    chatter_amp_gain: float = 0.22          # Amplitude gain per mm/s excess vibration

    # Spectral detector thresholds (1700 - 3400 Hz)
    detector_band_low_hz: float = 1700.0
    detector_band_high_hz: float = 3400.0
    detector_energy_ratio_threshold: float = 0.28   # >= 28.0% in-band energy ratio
    detector_peak_median_db: float = 8.0            # >= 8.0 dB peak-to-median PSD ratio
    detector_hysteresis_frames: int = 3             # Consecutive frames to latch/clear

    # Spectrogram recording
    max_spectrogram_frames: int = 400               # Downsampled spectral frames for JSON report
    spectrogram_bands: int = 32                     # Compressed frequency bands (0-8000 Hz)


class SyntheticAudioAnalyzer:
    """
    Synthesizes acoustic waveforms and computes real-time FFT spectral metrics.
    Operates synchronously or via BackgroundAudioWorker.
    """

    def __init__(self, cfg: Optional[AudioConfig] = None):
        self.cfg = cfg or AudioConfig()
        self.dt_audio = 1.0 / float(self.cfg.sample_rate_hz)

        # Continuous phase accumulators for clean inter-frame waveforms
        self.phase_tpf: float = 0.0
        self.phase_chatter: float = 0.0
        self.t_elapsed: float = 0.0

        # Circular sliding-window buffer for 1024-point FFT
        self.buffer = np.zeros(self.cfg.fft_window_size, dtype=np.float64)
        self.window = np.hanning(self.cfg.fft_window_size)
        self.freqs = np.fft.rfftfreq(self.cfg.fft_window_size, d=self.dt_audio)

        # Precompute band masks
        self.band_mask = (self.freqs >= self.cfg.detector_band_low_hz) & (self.freqs <= self.cfg.detector_band_high_hz)
        self.band_indices = np.where(self.band_mask)[0]

        # Compressed spectrogram filterbank (32 log-spaced / uniform bands from 0 to 8000 Hz)
        self.spec_edges = np.linspace(0.0, float(self.cfg.sample_rate_hz / 2), self.cfg.spectrogram_bands + 1)

        # Hysteresis and agreement tracking
        self.chatter_raw_history = deque(maxlen=self.cfg.detector_hysteresis_frames)
        self.total_frames: int = 0
        self.cutting_frames: int = 0
        self.chatter_audio_frames: int = 0
        self.chatter_physics_frames: int = 0
        self.agreement_count: int = 0
        self.latency_samples: List[float] = []

        # Downsampled spectrogram storage for JSON logging
        self.spectrogram_history: List[Dict[str, Any]] = []
        self._last_metrics: Dict[str, Any] = {}

    def synthesize_and_analyze(
        self,
        dt_sample: float,
        rpm: float,
        spindle_load_pct: float,
        vib_mm_s: float,
        state: str = "IDLE",
        flutes: int = 4,
        is_chatter_susceptible: bool = True,
        in_chatter_lobe: bool = False,
        alert_str: str = ""
    ) -> Dict[str, Any]:
        """
        Executes one discrete simulation step: waveform generation, STFT analysis,
        spectral chatter detection, and Unreal spatial audio parameter modulation.
        """
        t0 = time.perf_counter()
        self.total_frames += 1

        is_cutting = (state == "CUT" or state == "TOOL_ENGAGED")
        if is_cutting:
            self.cutting_frames += 1

        # 1. Discrete sample count for this simulation frame (e.g., 533 samples at 30 Hz)
        n_samples = max(1, int(round(dt_sample * self.cfg.sample_rate_hz)))
        tau = np.arange(n_samples, dtype=np.float64) * self.dt_audio

        # 2. Kinematic tooth-pass frequency & harmonics
        flute_count = flutes if flutes > 0 else self.cfg.flutes
        f_tpf = (float(rpm) / 60.0) * flute_count if rpm > 10.0 else 0.0

        if f_tpf > 0.0:
            omega_1 = 2.0 * np.pi * f_tpf
            phi_t = self.phase_tpf + omega_1 * tau
            s_kinematic = (
                self.cfg.amp_tpf_fundamental * np.sin(phi_t) +
                self.cfg.amp_tpf_harmonic2 * np.sin(2.0 * phi_t) +
                self.cfg.amp_tpf_harmonic3 * np.sin(3.0 * phi_t)
            )
            self.phase_tpf = float((phi_t[-1] + omega_1 * self.dt_audio) % (2.0 * np.pi))
        else:
            s_kinematic = np.zeros(n_samples, dtype=np.float64)

        # 3. Broadband cutting noise floor
        if is_cutting:
            sigma_noise = self.cfg.noise_idle + self.cfg.noise_load_gain * min(1.0, float(spindle_load_pct) / 100.0)
        else:
            sigma_noise = self.cfg.noise_idle if rpm > 10.0 else 0.005
        s_noise = np.random.normal(0.0, max(0.001, sigma_noise), n_samples)

        # 4. Regenerative chatter whine
        physics_chatter = (
            is_cutting and is_chatter_susceptible and
            (in_chatter_lobe or vib_mm_s >= 4.5 or "WARN_CHATTER_DETECTED" in alert_str)
        )
        if physics_chatter:
            self.chatter_physics_frames += 1

        if physics_chatter and rpm > 500.0:
            # Narrowband carrier with structural flutter modulation
            f_c = self.cfg.chatter_center_freq_hz
            delta_f = self.cfg.chatter_mod_width_hz
            f_mod = self.cfg.chatter_mod_rate_hz
            t_vec = self.t_elapsed + tau
            f_inst = f_c + delta_f * np.sin(2.0 * np.pi * f_mod * t_vec)
            dphi = 2.0 * np.pi * f_inst * self.dt_audio
            phi_chatter = self.phase_chatter + np.cumsum(dphi)
            amp_chatter = self.cfg.chatter_amp_gain * max(0.2, float(vib_mm_s) - 2.0)
            s_chatter = amp_chatter * np.sin(phi_chatter)
            self.phase_chatter = float((phi_chatter[-1] + dphi[-1]) % (2.0 * np.pi))
        else:
            s_chatter = np.zeros(n_samples, dtype=np.float64)

        # Total audio chunk
        s_chunk = s_kinematic + s_noise + s_chatter
        self.t_elapsed += n_samples * self.dt_audio

        # 5. Push to circular 1024-point FFT buffer
        if n_samples >= self.cfg.fft_window_size:
            self.buffer[:] = s_chunk[-self.cfg.fft_window_size:]
        else:
            self.buffer = np.roll(self.buffer, -n_samples)
            self.buffer[-n_samples:] = s_chunk

        # 6. FFT & Power Spectral Density Computation
        windowed = self.buffer * self.window
        fft_vals = np.fft.rfft(windowed)
        psd = (np.abs(fft_vals) ** 2) / float(self.cfg.fft_window_size)

        # Overall peak frequency
        if len(psd) > 1:
            peak_idx = int(np.argmax(psd[1:])) + 1
            peak_freq_hz = float(self.freqs[peak_idx])
        else:
            peak_freq_hz = 0.0

        # In-band energy ratio (1700 - 3400 Hz)
        band_energy = float(np.sum(psd[self.band_mask])) if np.any(self.band_mask) else 0.0
        total_energy = float(np.sum(psd[1:])) if len(psd) > 1 else 1e-12
        band_energy_ratio = float(band_energy / (total_energy + 1e-12))

        # Peak-to-median PSD ratio (dB) in chatter band
        if np.any(self.band_mask) and np.max(psd[self.band_mask]) > 1e-12:
            band_peak = float(np.max(psd[self.band_mask]))
            band_median = float(np.median(psd[self.band_mask]))
            prominence_db = float(10.0 * np.log10(band_peak / (band_median + 1e-12)))
        else:
            prominence_db = 0.0

        # 7. Spectral Chatter Detector Rule
        # A valid tonal chatter resonance requires energy concentration in the chatter band
        # (band_energy_ratio >= 0.28) OR a prominent resonant peak (>= 8.0 dB) with non-negligible
        # in-band energy (>= 12.0%), preventing random thermal noise fluctuations in an empty band
        # from triggering false alarms.
        has_chatter_energy = (band_energy_ratio >= 0.12)
        raw_chatter = (
            is_cutting and rpm > 500.0 and
            ((band_energy_ratio >= self.cfg.detector_energy_ratio_threshold) or
             (has_chatter_energy and prominence_db >= self.cfg.detector_peak_median_db))
        )
        self.chatter_raw_history.append(raw_chatter)
        audio_chatter_detected = (
            sum(self.chatter_raw_history) >= max(1, self.cfg.detector_hysteresis_frames - 1)
        )
        if audio_chatter_detected:
            self.chatter_audio_frames += 1

        # Track frame-level temporal agreement between audio and physics
        is_agree = (audio_chatter_detected == physics_chatter)
        if is_agree:
            self.agreement_count += 1
        agreement_pct = round((self.agreement_count / max(1, self.total_frames)) * 100.0, 1)

        # 8. Unreal Engine Spatial Audio Modulations
        # Spindle pitch: 0.65 at idle to 1.65 at 8100 RPM
        spindle_pitch = float(np.clip(0.65 + (float(rpm) / 8100.0) * 1.00, 0.45, 2.20))
        # Cutting gain: scales with load (baseline 1.40 nominal)
        cutting_gain = float(np.clip(0.40 + 0.60 * (float(spindle_load_pct) / 8.0), 0.20, 1.40)) if is_cutting else 0.0
        # Chatter whine gain: +0.35 when chatter detected
        chatter_gain = 0.35 if audio_chatter_detected else 0.0

        t1 = time.perf_counter()
        latency_ms = (t1 - t0) * 1000.0
        self.latency_samples.append(latency_ms)

        # 9. Periodic downsampled spectrogram logging for JSON reports
        step_subsample = max(1, int(round(30.0 / 5.0)))  # ~5 spectrogram frames per second
        if self.total_frames % step_subsample == 0 and len(self.spectrogram_history) < self.cfg.max_spectrogram_frames:
            # Compress into 32 spectral bins
            band_powers = []
            for b in range(self.cfg.spectrogram_bands):
                idx_lo = int(b * (len(psd) / self.cfg.spectrogram_bands))
                idx_hi = int((b + 1) * (len(psd) / self.cfg.spectrogram_bands))
                p_sum = float(np.mean(psd[idx_lo:max(idx_lo + 1, idx_hi)]))
                band_powers.append(round(float(p_sum), 5))
            self.spectrogram_history.append({
                "frame": self.total_frames,
                "t_s": round(self.t_elapsed, 2),
                "peak_freq_hz": round(peak_freq_hz, 1),
                "band_ratio": round(band_energy_ratio, 4),
                "chatter": bool(audio_chatter_detected),
                "powers": band_powers
            })

        metrics = {
            "audio_source": AUDIO_SOURCE_TAG,
            "audio_tpf_hz": round(f_tpf, 1),
            "audio_peak_freq_hz": round(peak_freq_hz, 1),
            "audio_band_energy_ratio": round(band_energy_ratio, 4),
            "audio_peak_prominence_db": round(prominence_db, 2),
            "audio_chatter_detected": bool(audio_chatter_detected),
            "audio_physics_agreement_pct": float(agreement_pct),
            "audio_spindle_pitch": round(spindle_pitch, 3),
            "audio_cutting_gain": round(cutting_gain, 3),
            "audio_chatter_gain": round(chatter_gain, 3),
            "audio_latency_ms": round(latency_ms, 3)
        }
        self._last_metrics = metrics
        return metrics

    def process_frame(
        self,
        dt_sample: float,
        rpm: float,
        spindle_load_pct: float,
        vib_mm_s: float,
        state: str = "IDLE",
        flutes: int = 4,
        is_chatter_susceptible: bool = True,
        in_chatter_lobe: bool = False,
        alert_str: str = ""
    ) -> Dict[str, Any]:
        """Synchronous wrapper for offline simulation and test verification."""
        return self.synthesize_and_analyze(
            dt_sample, rpm, spindle_load_pct, vib_mm_s, state, flutes,
            is_chatter_susceptible, in_chatter_lobe, alert_str
        )

    def get_summary_report(self, program_name: str = "", material: str = "") -> Dict[str, Any]:
        """Generates comprehensive summary report for Feature C."""
        mean_latency = float(np.mean(self.latency_samples)) if self.latency_samples else 0.0
        max_latency = float(np.max(self.latency_samples)) if self.latency_samples else 0.0
        agreement_pct = round((self.agreement_count / max(1, self.total_frames)) * 100.0, 2)
        false_positives = max(0, self.chatter_audio_frames - self.chatter_physics_frames)
        false_positive_rate = round((false_positives / max(1, self.total_frames - self.chatter_physics_frames)) * 100.0, 2)

        return {
            "metadata": {
                "audio_source": AUDIO_SOURCE_TAG,
                "disclaimer": (
                    "SYNTHETIC DIGITAL TWIN PHYSICAL ACOUSTIC MODEL — "
                    "NOT PHYSICAL MICROPHONE RECORDINGS"
                ),
                "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "program": program_name,
                "material": material
            },
            "parameters": {
                "sample_rate_hz": self.cfg.sample_rate_hz,
                "fft_window_size": self.cfg.fft_window_size,
                "chatter_band_hz": [self.cfg.detector_band_low_hz, self.cfg.detector_band_high_hz],
                "energy_ratio_threshold": self.cfg.detector_energy_ratio_threshold,
                "peak_prominence_db_threshold": self.cfg.detector_peak_median_db
            },
            "metrics": {
                "total_frames": self.total_frames,
                "cutting_frames": self.cutting_frames,
                "chatter_audio_frames": self.chatter_audio_frames,
                "chatter_physics_frames": self.chatter_physics_frames,
                "frame_agreement_pct": agreement_pct,
                "false_positive_rate_pct": false_positive_rate,
                "mean_latency_ms": round(mean_latency, 3),
                "max_latency_ms": round(max_latency, 3),
                "latency_budget_pass": bool(mean_latency <= 5.0)
            },
            "spectrogram_samples": self.spectrogram_history
        }

    def save_json_report(self, program_name: str, material: str, log_dir: str) -> str:
        """Persists structured JSON report to simulator/logs/audio_<program>_<material>.json."""
        os.makedirs(log_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(program_name))[0]
        out_name = f"audio_{base}_{material}.json"
        out_path = os.path.join(log_dir, out_name)
        report = self.get_summary_report(program_name, material)
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
        return out_path


class BackgroundAudioWorker:
    """
    Thread-safe daemon worker maintaining an audio processing queue so live 30 Hz
    streaming to Unreal Engine is never blocked by synthesis or FFT computation.
    """

    def __init__(self, analyzer: Optional[SyntheticAudioAnalyzer] = None, max_queue: int = 150):
        self.analyzer = analyzer or SyntheticAudioAnalyzer()
        self.queue: queue.Queue = queue.Queue(maxsize=max_queue)
        self.running: bool = True
        self.latest_metrics: Dict[str, Any] = {}
        self.lock = threading.Lock()

        self.thread = threading.Thread(target=self._worker_loop, daemon=True, name="BackgroundAudioWorker")
        self.thread.start()

    def push(self, **kwargs):
        """Pushes a new frame kwargs tuple; drops stale frames non-blockingly if full."""
        try:
            self.queue.put_nowait(kwargs)
        except queue.Full:
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(kwargs)
            except Exception:
                pass

    def _worker_loop(self):
        while self.running:
            try:
                frame_data = self.queue.get(timeout=0.1)
                metrics = self.analyzer.process_frame(**frame_data)
                with self.lock:
                    self.latest_metrics = metrics
                self.queue.task_done()
            except queue.Empty:
                continue
            except Exception:
                pass

    def get_latest_metrics(self) -> Dict[str, Any]:
        """Returns the most recent calculated audio telemetry metrics in O(1)."""
        with self.lock:
            return dict(self.latest_metrics)

    def stop(self):
        """Cleanly drains and shuts down the background worker thread."""
        self.running = False
        try:
            self.thread.join(timeout=0.5)
        except Exception:
            pass
