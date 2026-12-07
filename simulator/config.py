"""Centralized configuration loader for the Haas VF-2TR Digital Twin simulator.

Resolution precedence (highest to lowest):
    1. Explicit CLI argument (when non-empty / not None)
    2. Environment variable (CNC_UNREAL_HOST, CNC_UNREAL_PORT, CNC_UNREAL_ACTOR_PATH,
       CNC_DASHBOARD_HOST, CNC_DASHBOARD_PORT, CNC_LOGS_DIR, CNC_MODELS_DIR)
    3. simulator/config.toml
    4. Built-in default constants
"""

from __future__ import annotations

import os
from pathlib import Path
import tomllib
from typing import Any


_SIM_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _SIM_DIR.parent
DEFAULT_CONFIG_PATH = _SIM_DIR / "config.toml"

BUILTIN_DEFAULTS: dict[str, dict[str, Any]] = {
    "unreal": {
        "host": "127.0.0.1",
        "port": 30010,
        "level_path": "/Game/L_CNC_Machine",
        "actor_path": "/Game/L_CNC_Machine.L_CNC_Machine:PersistentLevel.BP_VF2TR_Machine_C_2",
        "actor_prefix": "BP_VF2TR_Machine_C_",
        "fallback_indices": [2, 0, 1, 3, 4, 5],
    },
    "dashboard": {
        "host": "127.0.0.1",
        "port": 8050,
    },
    "paths": {
        "logs_dir": "simulator/logs",
        "models_dir": "simulator/models",
    },
}


def load_toml_config(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Load simulator/config.toml with graceful fallback to built-in defaults."""
    merged: dict[str, dict[str, Any]] = {
        section: dict(values) for section, values in BUILTIN_DEFAULTS.items()
    }
    target = config_path or DEFAULT_CONFIG_PATH
    if not target.is_file():
        return merged
    try:
        with target.open("rb") as fh:
            parsed = tomllib.load(fh)
        for section, defaults in merged.items():
            raw_sec = parsed.get(section)
            if isinstance(raw_sec, dict):
                for key, val in raw_sec.items():
                    if val is not None:
                        defaults[key] = val
    except Exception:
        return merged
    return merged


def _resolve_str(cli_val: str | None, env_var: str, section: str, key: str, config_path: Path | None = None) -> str:
    if cli_val is not None and str(cli_val).strip() != "":
        return str(cli_val).strip()
    env_val = os.environ.get(env_var)
    if env_val is not None and env_val.strip() != "":
        return env_val.strip()
    cfg = load_toml_config(config_path)
    return str(cfg[section][key])


def _resolve_int(cli_val: int | None, env_var: str, section: str, key: str, config_path: Path | None = None) -> int:
    if cli_val is not None and int(cli_val) > 0:
        return int(cli_val)
    env_val = os.environ.get(env_var)
    if env_val is not None and env_val.strip() != "":
        try:
            parsed = int(env_val.strip())
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    cfg = load_toml_config(config_path)
    return int(cfg[section][key])


def get_unreal_host(cli_val: str | None = None, config_path: Path | None = None) -> str:
    """Resolve Unreal Remote Control host."""
    return _resolve_str(cli_val, "CNC_UNREAL_HOST", "unreal", "host", config_path)


def get_unreal_port(cli_val: int | None = None, config_path: Path | None = None) -> int:
    """Resolve Unreal Remote Control port."""
    return _resolve_int(cli_val, "CNC_UNREAL_PORT", "unreal", "port", config_path)


def get_unreal_level_path(config_path: Path | None = None) -> str:
    """Resolve Unreal persistent level asset path."""
    cfg = load_toml_config(config_path)
    return str(cfg["unreal"]["level_path"])


def get_unreal_actor_path(cli_val: str | None = None, config_path: Path | None = None) -> str:
    """Resolve Unreal BP_VF2TR_Machine actor path."""
    if cli_val is not None and str(cli_val).strip() != "" and str(cli_val).strip().lower() != "auto":
        return str(cli_val).strip()
    return _resolve_str(None, "CNC_UNREAL_ACTOR_PATH", "unreal", "actor_path", config_path)


def get_unreal_actor_prefix(config_path: Path | None = None) -> str:
    """Resolve Unreal actor name prefix for suffix probing."""
    cfg = load_toml_config(config_path)
    return str(cfg["unreal"]["actor_prefix"])


def get_unreal_fallback_indices(config_path: Path | None = None) -> list[int]:
    """Resolve ordered fallback actor instance indices."""
    cfg = load_toml_config(config_path)
    raw = cfg["unreal"].get("fallback_indices", BUILTIN_DEFAULTS["unreal"]["fallback_indices"])
    indices: list[int] = []
    for item in raw:
        try:
            indices.append(int(item))
        except (TypeError, ValueError):
            continue
    return indices or list(BUILTIN_DEFAULTS["unreal"]["fallback_indices"])


def get_unreal_actor_candidates(cli_val: str | None = None, config_path: Path | None = None) -> list[str]:
    """Return ordered Unreal actor paths (PIE + Editor) prioritizing configured/overridden actor_path."""
    primary = get_unreal_actor_path(cli_val=cli_val, config_path=config_path)
    level_path = get_unreal_level_path(config_path=config_path).rstrip("/")
    level_pkg = level_path.rsplit("/", 1)[-1]
    folder = level_path.rsplit("/", 1)[0] if "/" in level_path else "/Game"
    prefix = get_unreal_actor_prefix(config_path=config_path)
    indices = get_unreal_fallback_indices(config_path=config_path)

    candidates: list[str] = []

    def _add(path: str) -> None:
        if path and path not in candidates:
            candidates.append(path)

    if "UEDPIE" in primary:
        _add(primary)
    else:
        if "." in primary:
            pkg, rest = primary.split(".", 1)
            pkg_folder, pkg_name = pkg.rsplit("/", 1)
            _add(f"{pkg_folder}/UEDPIE_0_{pkg_name}.{rest}")
        _add(primary)

    actor_names = [f"{prefix}{idx}" for idx in indices] + ["BP_VF2TR_Machine"]
    for world_prefix in (f"UEDPIE_0_{level_pkg}", level_pkg):
        for actor_name in actor_names:
            _add(f"{folder}/{world_prefix}.{level_pkg}:{ 'PersistentLevel.'}{actor_name}")
    return candidates


def get_dashboard_host(cli_val: str | None = None, config_path: Path | None = None) -> str:
    """Resolve Web SCADA dashboard host."""
    return _resolve_str(cli_val, "CNC_DASHBOARD_HOST", "dashboard", "host", config_path)


def get_dashboard_port(cli_val: int | None = None, config_path: Path | None = None) -> int:
    """Resolve Web SCADA dashboard port."""
    return _resolve_int(cli_val, "CNC_DASHBOARD_PORT", "dashboard", "port", config_path)


def get_dashboard_url(
    cli_host: str | None = None,
    cli_port: int | None = None,
    config_path: Path | None = None,
) -> str:
    """Return base dashboard HTTP URL without trailing slash."""
    host = get_dashboard_host(cli_host, config_path)
    port = get_dashboard_port(cli_port, config_path)
    return f"http://{host}:{port}"


def get_logs_dir(cli_val: str | None = None, config_path: Path | None = None) -> Path:
    """Resolve digital thread logs directory path (relative paths resolved from repo root)."""
    raw = _resolve_str(cli_val, "CNC_LOGS_DIR", "paths", "logs_dir", config_path)
    p = Path(raw)
    return p if p.is_absolute() else (_REPO_ROOT / p)


def get_models_dir(cli_val: str | None = None, config_path: Path | None = None) -> Path:
    """Resolve trained models directory path (relative paths resolved from repo root)."""
    raw = _resolve_str(cli_val, "CNC_MODELS_DIR", "paths", "models_dir", config_path)
    p = Path(raw)
    return p if p.is_absolute() else (_REPO_ROOT / p)
