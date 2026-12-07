#!/usr/bin/env python3
"""signals.py - simulated machine health signals with Mechanistic Kienzle cutting physics.

Takes the kinematic trajectory from machine_sim.py and calculates, for every sample:
  - Cutting force Fc (N) and cutting torque (Nm) via the Kienzle model
  - Spindle load percentage (% of 22.4 kW / 30 hp vector drive)
  - Spindle bearing and cutting temperature (first-order thermal differential model)
  - Vibration (baseline, speed quadratic, bearing damage, tool wear, cutting excitation)
  - Tool flank wear (dynamic wear integration driven by cutting energy)
  - Operational and safety alert flags
"""
import csv
import math
import random
import sys
from dataclasses import dataclass

# machine_sim import moved to main() to prevent circular import

# Material database: specific cutting force kc1.1 (N/mm^2) and exponent mc
KIENZLE_MATERIALS = {
    "AL6061": {"kc1_1": 790.0, "mc": 0.23},
    "STEEL_4140": {"kc1_1": 2100.0, "mc": 0.25},
    "TI6AL4V": {"kc1_1": 1650.0, "mc": 0.22},
}
# Aliases for backwards compatibility
KIENZLE_MATERIALS["aluminum"] = KIENZLE_MATERIALS["AL6061"]
KIENZLE_MATERIALS["steel"] = KIENZLE_MATERIALS["STEEL_4140"]
KIENZLE_MATERIALS["titanium"] = KIENZLE_MATERIALS["TI6AL4V"]

# Legacy specific cutting energy (W*s/mm^3) for backwards compatibility
KC = {
    "aluminum": 0.8,
    "steel": 2.4,
    "AL6061": 0.8,
    "STEEL_4140": 2.4,
    "TI6AL4V": 1.65
}


def compute_kienzle_force(material, ap_mm, ae_mm, feed_mm_min, rpm,
                         tool_diameter_mm=12.0, flutes=4, wear=0.0,
                         wear_limit_mm=0.3, spindle_power_kw=22.4,
                         idle_power_kw=1.0, max_rpm=8100.0):
    """
    Computes tangential cutting force Fc (N), torque (Nm), cutting power (kW), and load (%).
    """
    mat = KIENZLE_MATERIALS.get(material, KIENZLE_MATERIALS["AL6061"])
    kc1_1 = mat["kc1_1"]
    mc = mat["mc"]

    if ap_mm <= 0.0 or ae_mm <= 0.0 or rpm <= 0.0 or feed_mm_min <= 0.0:
        p_idle = idle_power_kw * (rpm / max_rpm) if rpm > 0 else 0.0
        load_pct = min(150.0, 100.0 * p_idle / spindle_power_kw)
        return 0.0, 0.0, 0.0, load_pct

    # Feed per tooth: fz = feed_mm_min / (rpm * flutes)
    fz = feed_mm_min / (rpm * flutes)

    # Mean uncut chip thickness: h = max(0.005, fz * sqrt(ae / D))
    ae_ratio = min(1.0, max(0.01, ae_mm / tool_diameter_mm))
    h = max(0.005, fz * math.sqrt(ae_ratio))

    # Chip width: b = ap_mm
    b = ap_mm

    # Flank wear factor: (1.0 + 0.65 * min(wear / wear_limit, 1.5))
    wear_factor = 1.0 + 0.65 * min(wear / wear_limit_mm, 1.5)

    # Tangential cutting force (N)
    fc = kc1_1 * b * (h ** (1.0 - mc)) * wear_factor

    # Cutting torque (Nm): Torque = Fc * (D / 2) / 1000
    torque_nm = (fc * (tool_diameter_mm / 2.0)) / 1000.0

    # Mechanical cutting power (kW): P_cut = Torque * 2 * pi * RPM / 60000
    p_cut_kw = (torque_nm * 2.0 * math.pi * rpm) / 60000.0

    # Spindle idle power (kW)
    p_idle_kw = idle_power_kw * (rpm / max_rpm)

    # Total load (% of 22.4 kW vector drive)
    load_pct = min(150.0, 100.0 * (p_cut_kw + p_idle_kw) / spindle_power_kw)

    return fc, torque_nm, p_cut_kw, load_pct


@dataclass
class Health:
    wear_start_mm: float = 0.0
    bearing_damage: float = 0.0       # 0 good .. 1 failed
    coolant_eff: float = 1.0          # 1 good .. 0.2 failing


@dataclass
class SignalConfig:
    material: str = "AL6061"
    radial_engagement_mm: float = 6.0     # ae default (0.5 * tool_diameter)
    axial_depth_mm: float = 5.0           # ap default
    spindle_power_kw: float = 22.4        # 30 hp vector drive
    max_rpm: float = 8100.0
    idle_power_kw: float = 1.0            # at max rpm
    wear_rate_mm_s: float = 1.25e-4       # about 0.3 mm in 40 min cutting
    wear_limit_mm: float = 0.3
    ambient_c: float = 25.0
    heat_fraction: float = 0.2            # share of power that heats the spindle
    cooling_w_per_k: float = 150.0
    heat_capacity_j_per_k: float = 6000.0
    bearing_heat_w: float = 2500.0        # extra heat at bearing_damage = 1
    load_alert_pct: float = 85.0
    temp_alert_c: float = 55.0
    vib_alert_mm_s: float = 5.0


class SignalModel:
    def __init__(self, cfg=None, health=None, accel=1.0, seed=1):
        self.cfg = cfg or SignalConfig()
        self.health = health or Health()
        self.accel = accel
        self.rng = random.Random(seed)

    def process(self, rows):
        c, h = self.cfg, self.health
        wear = h.wear_start_mm
        temp = c.ambient_c
        out = []
        prev = None

        for r in rows:
            dt = (r["t"] - prev["t"]) if prev else 0.0
            speed_mm_s = 0.0
            if prev and dt > 0:
                d = math.sqrt(sum((r[a] - prev[a]) ** 2 for a in ("X", "Y", "Z"))) * 10.0   # cm -> mm
                speed_mm_s = d / dt

            rpm = r.get("spindle_rpm", 0.0)
            state = r.get("state", "IDLE")

            # Synchronize tool wear if an automated tool change occurred
            if state == "TOOL_CHANGE" or (r.get("tool_wear_mm") is not None and r["tool_wear_mm"] < wear - 0.05):
                wear = 0.0

            # Extract kinematic context from row if available, else fallback to defaults
            ap_mm = r.get("ap_mm", c.axial_depth_mm if state == "CUT" else 0.0)
            ae_mm = r.get("ae_mm", c.radial_engagement_mm if state == "CUT" else 0.0)
            feed_mm_min = r.get("feed_mm_min", speed_mm_s * 60.0)
            fro_pct = r.get("fro_pct", 100.0)
            # Material: SignalConfig material takes precedence if explicitly passed
            mat_name = c.material if c.material else r.get("material", "AL6061")
            tool_d = r.get("tool_diameter_mm", 12.0)
            flutes = r.get("flutes", 4)

            cutting = (state == "CUT" and ap_mm > 0.0 and rpm > 0.0 and (feed_mm_min > 0.0 or speed_mm_s > 0.01))

            if cutting:
                effective_feed = feed_mm_min * (fro_pct / 100.0)
                fc, torque_nm, p_cut_kw, load = compute_kienzle_force(
                    mat_name, ap_mm, ae_mm, effective_feed, rpm,
                    tool_diameter_mm=tool_d, flutes=flutes, wear=wear,
                    wear_limit_mm=c.wear_limit_mm, spindle_power_kw=c.spindle_power_kw,
                    idle_power_kw=c.idle_power_kw, max_rpm=c.max_rpm
                )
                mat_entry = KIENZLE_MATERIALS.get(mat_name, KIENZLE_MATERIALS["AL6061"])
                kc1_1 = mat_entry["kc1_1"]
                wear += c.wear_rate_mm_s * (rpm / 5000.0) ** 1.5 * (kc1_1 / 790.0) ** 0.5 \
                    * (1.0 + 0.5 * min(p_cut_kw / 5.0, 2.0)) * dt * self.accel
            else:
                fc = 0.0
                torque_nm = 0.0
                p_cut_kw = 0.0
                p_idle_kw = c.idle_power_kw * (rpm / c.max_rpm) if rpm > 0 else 0.0
                load = min(150.0, 100.0 * p_idle_kw / c.spindle_power_kw)

            p_idle_kw = c.idle_power_kw * (rpm / c.max_rpm) if rpm > 0 else 0.0
            p_total_kw = p_cut_kw + p_idle_kw

            # Thermal model (heat from cutting + idle + bearing damage, cooled by coolant)
            heat_w = c.heat_fraction * p_total_kw * 1000.0 + h.bearing_damage * c.bearing_heat_w * (rpm / c.max_rpm)
            cool = c.cooling_w_per_k * h.coolant_eff
            temp += (heat_w - cool * (temp - c.ambient_c)) / c.heat_capacity_j_per_k * dt * self.accel

            # Vibration model (baseline + speed quadratic + wear + bearing damage + cutting excitation)
            vib = 0.3 + 2.0 * (rpm / c.max_rpm) ** 2 + 3.0 * min(wear / c.wear_limit_mm, 1.5) \
                + 6.0 * h.bearing_damage * (rpm / c.max_rpm)
            if cutting:
                vib += 0.5 + 0.6 * math.sqrt(max(0.0, fc / 500.0))
                if self.rng.random() < 0.01:                 # occasional chatter burst
                    vib += self.rng.uniform(0.3, 1.0)
            vib = max(0.05, vib + self.rng.gauss(0, 0.08 + 0.1 * vib / 4.0))

            # Health threshold alerts
            alerts = []
            if load >= c.load_alert_pct:
                alerts.append("LOAD_HIGH")
            if temp >= c.temp_alert_c:
                alerts.append("TEMP_HIGH")
            if vib >= c.vib_alert_mm_s:
                alerts.append("VIB_HIGH")
            if wear >= c.wear_limit_mm:
                alerts.append("TOOL_WORN")
            sim_alarm = r.get("alarm", "")
            if "WARN_TOOL_WEAR_HIGH" in sim_alarm:
                alerts.append("WARN_TOOL_WEAR_HIGH")
            if "TOOL_LIFE_EXCEEDED_ATC_REQ" in sim_alarm:
                alerts.append("TOOL_LIFE_EXCEEDED_ATC_REQ")

            rul = round(max(0.0, 240.0 * (1.0 - wear / c.wear_limit_mm)), 2)

            row = dict(r)
            row.update({
                "material": mat_name,
                "spindle_load_pct": round(load, 2),
                "spindle_temp_c": round(temp, 2),
                "vibration_mm_s": round(vib, 3),
                "tool_wear_mm": round(wear, 4),
                "rul_min": rul,
                "cutting_force_n": round(fc, 2),
                "force_n": round(fc, 2),
                "torque_nm": round(torque_nm, 3),
                "power_kw": round(p_total_kw, 3),
                "alert": ";".join(dict.fromkeys(alerts)),
                "fro_pct": round(fro_pct, 1)
            })
            out.append(row)
            prev = r

        return out


def arg(name, default, cast=float):
    if name in sys.argv:
        return cast(sys.argv[sys.argv.index(name) + 1])
    return default


def main():
    try:
        from machine_sim import Config, Simulator
    except ImportError:
        from simulator.machine_sim import Config, Simulator
    positional = []
    skip = False
    for a in sys.argv[1:]:
        if skip:
            skip = False
            continue
        if a.startswith("--"):
            skip = True
            continue
        positional.append(a)
    if not positional:
        print(__doc__)
        return
    with open(positional[0]) as fh:
        sim = Simulator(fh.read(), Config())
    rows = sim.run()
    cfg = SignalConfig(material=arg("--material", "AL6061", str))
    health = Health(arg("--wear-start", 0.0), arg("--bearing", 0.0), arg("--coolant", 1.0))
    model = SignalModel(cfg, health, accel=arg("--accel", 1.0), seed=int(arg("--seed", 1)))
    res = model.process(rows)
    path = positional[1] if len(positional) > 1 else "signals_out.csv"
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(res[0].keys()))
        w.writeheader()
        w.writerows(res)
    mx = lambda k: max(r[k] for r in res)
    alerts = sorted({a for r in res for a in r["alert"].split(";") if a})
    print("run time %.1f s   samples %d" % (res[-1]["t"], len(res)))
    print("max load %.1f %%   max temp %.1f C   max vibration %.2f mm/s   final wear %.3f mm" % (
        mx("spindle_load_pct"), mx("spindle_temp_c"), mx("vibration_mm_s"), res[-1]["tool_wear_mm"]))
    print("max cutting force %.1f N   max torque %.2f Nm" % (mx("cutting_force_n"), mx("torque_nm")))
    print("alerts raised:", ", ".join(alerts) if alerts else "none")
    print("written:", path)


if __name__ == "__main__":
    main()
