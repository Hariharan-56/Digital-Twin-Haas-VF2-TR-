# Engineering Assumptions & Optimization Model Reference

> [!CAUTION]
> **SIMULATION & DIGITAL TWIN DISCLAIMER**
> All mathematical models, constants, cost rates, tool-life parameters, and simulation outputs documented in this file represent **synthetic engineering approximations** developed specifically for the Haas VF-2TR 5-Axis CNC Digital Twin software environment. They are intended for simulation, algorithmic testing, closed-loop control development, and educational analysis. They **do not represent calibrated empirical measurements from a physical CNC machine tool** and must not be used for actual physical machining operations without independent empirical qualification, manufacturer validation, and physical dynamometer/tool-setter calibration.

---

## 1. Context & Alignment with Existing Simulator Architecture

Feature A (`--optimize-process`) provides an automated machining process optimization engine for the Haas VF-2TR Digital Twin. It couples mechanistic cutting forces (Kienzle model), dynamic regenerative chatter avoidance, kinematic surface roughness ($R_a$), and tool wear economics into an optimal parameter selector ($N^*, f_z^*, a_p^*, a_e^*$).

To preserve seamless interoperability across the digital twin pipeline, all optimization models inherit the exact materials, tool geometries, machine limits, and physics constants implemented in `simulator/precision_physics.py`, `simulator/signals.py`, `simulator/multi_tool.py`, and `simulator/machine_sim.py`.

### Existing Architectural Baseline Constants
- **Supported Workpiece Materials**: `AL6061`, `STEEL_4140`, `TI6AL4V` (with legacy aliases `aluminum`, `steel`, `titanium`).
- **Kienzle Specific Cutting Force ($k_{c1.1}, m_c$)**:
  - `AL6061`: $k_{c1.1} = 790.0\text{ N/mm}^2,\ m_c = 0.23$
  - `STEEL_4140`: $k_{c1.1} = 2100.0\text{ N/mm}^2,\ m_c = 0.25$
  - `TI6AL4V`: $k_{c1.1} = 1650.0\text{ N/mm}^2,\ m_c = 0.22$
- **Machine Rating**: Haas VF-2TR 40-Taper Vector Drive Spindle, $22.4\text{ kW}$ ($30\text{ hp}$), maximum $8,100\text{ RPM}$, $42.3\text{ cm/s}$ ($25,380\text{ mm/min}$) rapid travel rate.
- **Carousel Tools**:
  - `T01` (Roughing): $12.0\text{ mm}$ diameter, 4 flutes, $r_\varepsilon = 0.8\text{ mm}$ corner radius, flat endmill.
  - `T02` (Finishing): $8.0\text{ mm}$ diameter, 4 flutes, $r_\varepsilon = 4.0\text{ mm}$ corner radius, ball-nose endmill.
- **Physical Flank Wear Limit ($VB$)**: $0.30\text{ mm}$ critical limit ($240.0\text{ min}$ nominal tool life at baseline cutting speed).

---

## 2. Taylor Tool-Life Model ($V \cdot T^n = C$)

The classical Taylor equation governs cutting tool longevity as a function of cutting velocity $V$:
$$V \cdot T^n = C \implies T = \left(\frac{C}{V}\right)^{1/n}$$
where:
- $V = \frac{\pi \cdot D \cdot N}{1000}$ is cutting surface speed ($\text{m/min}$), with cutter diameter $D$ in $\text{mm}$ and spindle speed $N$ in $\text{RPM}$.
- $T$ is the anticipated tool life ($\text{minutes}$) until reaching the critical flank wear threshold ($VB = 0.30\text{ mm}$).
- $n$ is the Taylor tool-life exponent (dimensionless, material/tool couple slope).
- $C$ is the Taylor speed constant ($\text{m/min}$), representing the theoretical cutting speed resulting in exactly $1.0\text{ minute}$ of tool life.

### Taylor Model Parameter Assumptions (Carbide Endmill Baseline)

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **`AL6061` Taylor Exponent $n$** | `0.35` | Dimensionless | Standard value for micrograin carbide tooling cutting non-ferrous aluminum alloys with high thermal conductivity and low abrasive resistance (Kalpakjian & Schmid; Sandvik Coromant Guide). | In optimizer config: `cfg.materials["AL6061"].taylor_n` or CLI `--taylor-n-al 0.35` |
| **`AL6061` Taylor Constant $C$** | `850.0` | $\text{m/min}$ | Calibrated so standard roughing at $V \approx 250\text{ m/min}$ ($N \approx 6,600\text{ RPM}$ for $\varnothing 12\text{ mm}$) yields nominal tool life $T \approx 33\text{–}60\text{ min}$ under continuous heavy cuts, scaling to $>200\text{ min}$ at moderate feeds. | In optimizer config: `cfg.materials["AL6061"].taylor_c` or CLI `--taylor-c-al 850.0` |
| **`STEEL_4140` Taylor Exponent $n$** | `0.25` | Dimensionless | Classic exponent for coated carbide endmills milling medium carbon alloy steels (AISI 4140, 28–32 HRC) under moderate shock and thermal cycling (Boothroyd & Knight; Machining Data Handbook). | In optimizer config: `cfg.materials["STEEL_4140"].taylor_n` or CLI `--taylor-n-steel 0.25` |
| **`STEEL_4140` Taylor Constant $C$** | `260.0` | $\text{m/min}$ | Produces $T \approx 15\text{–}25\text{ min}$ at aggressive speeds ($V \approx 140\text{ m/min}$, $N \approx 3,700\text{ RPM}$) and aligns with the simulator's $240.0\text{ min}$ nominal tool life at conservative speeds ($V \approx 65\text{ m/min}$, $N \approx 1,720\text{ RPM}$). | In optimizer config: `cfg.materials["STEEL_4140"].taylor_c` or CLI `--taylor-c-steel 260.0` |
| **`TI6AL4V` Taylor Exponent $n$** | `0.20` | Dimensionless | Reflects high thermal localization at the cutting edge and chemical reactivity of Grade 5 titanium, causing rapid diffusion wear and steep tool-life degradation at elevated cutting speeds. | In optimizer config: `cfg.materials["TI6AL4V"].taylor_n` or CLI `--taylor-n-ti 0.20` |
| **`TI6AL4V` Taylor Constant $C$** | `115.0` | $\text{m/min}$ | Restricts realistic economic titanium cutting speeds to $V \approx 35\text{–}65\text{ m/min}$ ($N \approx 900\text{–}1,700\text{ RPM}$ for $\varnothing 12\text{ mm}$), yielding $T \approx 20\text{–}45\text{ min}$ tool life before flank failure. | In optimizer config: `cfg.materials["TI6AL4V"].taylor_c` or CLI `--taylor-c-ti 115.0` |

---

## 3. Machining Economics & Cost Model ($C_{\text{part}}$)

The process optimization engine minimizes total production cost per part ($C_{\text{part}}$) or maximizes production rate based on Gilbert's classical machining economics model (Gilbert 1950, Boothroyd & Knight 2006):

$$C_{\text{part}} = \underbrace{C_m \cdot t_L}_{\text{Loading/Handling}} + \underbrace{C_m \cdot t_m}_{\text{Machining}} + \underbrace{\left(C_m \cdot t_c + C_t\right) \cdot \left(\frac{t_m}{T}\right)}_{\text{Tool Replacement & Wear Cost}}$$

where:
- $t_m = \frac{L_{\text{cut}}}{F}$ is actual cutting time ($\text{min}$) over path length $L_{\text{cut}}$ at feed rate $F = N \cdot z \cdot f_z$ ($\text{mm/min}$).
- $\frac{t_m}{T}$ is tool fractional consumption per part.
- $t_L$ is part load/unload non-operational handling time ($\text{min}$).

### Cost Model Parameter Assumptions

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Machine Hourly Operating Rate ($C_{\text{hourly}}$)** | `$75.00` | `$/hr` | Blended industrial shop rate for a 5-axis vertical machining center (Haas VF-2TR with TR160 trunnion), incorporating machine capital depreciation, floor space, electrical power, preventative maintenance overhead, and direct CNC technician labor. | In optimizer config: `cfg.cost.machine_hourly_rate` or CLI `--machine-rate 75.0` |
| **Machine Minute Operating Rate ($C_m$)** | `$1.25` | `$/min` | Direct derivative of machine hourly rate: $C_m = \frac{\$75.00}{60\text{ min}} = \$1.25/\text{min}$. | Derived automatically from `machine_hourly_rate` |
| **Cutting Tool / Insert Edge Cost ($C_t$)** | `$45.00` | `$/tool` | Replacement cost for an industrial-grade AlTiN-coated 4-flute solid carbide endmill ($\varnothing 12\text{ mm}$), or effective re-grind/indexing cost allocation per cutting life cycle ($0.30\text{ mm}$ wear). | In optimizer config: `cfg.cost.tool_cost` or CLI `--tool-cost 45.0` |
| **Tool Replacement Downtime ($t_c$)** | `120.0` (2.0) | `s` (`min`) | Total non-cutting shop downtime required when a tool reaches end of life ($VB \ge 0.30\text{ mm}$): operator inspection, insert indexing or toolholder replacement in the carousel, spindle touch-off with optical tool setter, and cycle restart. | In optimizer config: `cfg.cost.tool_change_downtime_s` or CLI `--tool-change-downtime 120.0` |
| **Rapid ATC Carousel Swap ($t_{\text{atc}}$)** | `1.8` | `s` | Mechanically simulated double-arm carousel tool change duration for active multi-tool swaps in G-code (`M06`), matching `PredictiveMaintenanceManager.atc_cycle_time_s = 1.8`. | Defined in `simulator/predictive_maintenance.py: ToolHealthConfig.atc_cycle_time_s` |
| **Part Loading / Setup Time ($t_L$)** | `180.0` (3.0) | `s` (`min`) | Fixed pneumatic/hydraulic vise loading, part datum probing, door closure, and safety pre-check time per part cycle. | In optimizer config: `cfg.cost.part_loading_time_s` or CLI `--loading-time 180.0` |

---

## 4. Machine & Process Physical Constraints

Any candidate set of operating parameters $(N, f_z, a_p, a_e)$ must satisfy all simultaneous physical boundary constraints:

$$\begin{aligned}
P_{\text{cut}} + P_{\text{idle}} &\le P_{\text{max}} = 22.4\text{ kW} \\
\text{Spindle Load} &\le \text{Load}_{\text{ceiling}} = 8.0\%\text{ (Adaptive nominal) / }85.0\%\text{ (Max rated)} \\
R_a &\le 1.6\ \mu\text{m}\text{ (ISO N7 QA Pass Threshold)} \\
N &\notin [4800, 6300]\text{ RPM for susceptible alloys without SSV} \\
F &\le 42.3\text{ cm/s } (25,380\text{ mm/min})
\end{aligned}$$

### Process Constraint Parameter Assumptions

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Spindle Vector Power Limit ($P_{\text{max}}$)** | `22.4` | `kW` | Nameplate continuous/peak vector drive power of Haas VF-2TR ($30\text{ hp}$ continuous). Governed by Kienzle cutting power equation: $P_{\text{cut}} = \frac{T_c \cdot 2\pi N}{60000}$. Aligns with `signals.py: spindle_power_kw = 22.4`. | In optimizer config: `cfg.limits.spindle_power_kw` or CLI `--spindle-power 22.4` |
| **Spindle Idle Power ($P_{\text{idle}}$)** | `1.0` | `kW` | Parasitic mechanical spindle friction and cooling pump power at maximum RPM ($8,100\text{ RPM}$): $P_{\text{idle}} = 1.0 \times \left(\frac{N}{8100}\right)\text{ kW}$. Aligns with `signals.py: idle_power_kw = 1.0`. | In optimizer config: `cfg.limits.idle_power_kw` or CLI `--idle-power 1.0` |
| **Spindle Load Target / Ceiling ($\text{Load}_{\text{target}}$)** | `8.0` | `%` | Closed-loop adaptive feed control target spindle load percentage, maintaining stable, predictable tool deflection and temperature. Aligns with `machine_sim.py: StockConfig.target_load_pct = 8.0`. | In optimizer config: `cfg.limits.target_load_pct` or CLI `--target-load 8.0` |
| **Spindle Load Hard Alarm Limit ($\text{Load}_{\text{alarm}}$)** | `85.0` | `%` | Upper threshold for spindle overload warnings before protective feed override derating engages. Aligns with `signals.py: SignalConfig.load_alert_pct = 85.0`. | In optimizer config: `cfg.limits.max_load_pct` or CLI `--max-load 85.0` |
| **Surface Finish QA Limit ($R_{a,\text{max}}$)** | `1.6` | $\mu\text{m}$ | Upper limit for ISO N7 precision surface roughness QA pass threshold: $R_a = \frac{f_z^2}{32 \cdot r_\varepsilon} \times 1000 + 0.35 \cdot \text{vib}$. Aligns with `precision_physics.py: ra_pass_threshold_um = 1.6`. | In optimizer config: `cfg.limits.max_ra_um` or CLI `--max-ra 1.6` |
| **Chatter Lobe Lower Bound ($N_{\text{chatter,min}}$)** | `4800.0` | `RPM` | Lower stability limit of primary structural resonance lobe on Haas VF-2TR spindle/trunnion assembly. Aligns with `precision_physics.py: chatter_rpm_min = 4800.0`. | In optimizer config: `cfg.limits.chatter_rpm_min` or CLI `--chatter-rpm-min 4800.0` |
| **Chatter Lobe Upper Bound ($N_{\text{chatter,max}}$)** | `6300.0` | `RPM` | Upper stability limit of primary structural resonance lobe. Aligns with `precision_physics.py: chatter_rpm_max = 6300.0`. | In optimizer config: `cfg.limits.chatter_rpm_max` or CLI `--chatter-rpm-max 6300.0` |
| **Chatter Susceptible Materials** | `STEEL_4140, TI6AL4V` | List | Dynamic regenerative chatter actively destabilizes cutting in high-force, high-modulus alloys; aluminum `AL6061` possesses wider stability lobes and is treated as non-chatter-limited at standard milling speeds. | In optimizer config: `cfg.limits.chatter_materials` |
| **Chatter Vibration Threshold** | `4.5` | `mm/s` | Vibration amplitude above which structural chatter is detected, triggering `WARN_CHATTER_DETECTED`. Aligns with `precision_physics.py: evaluate_step`. | In optimizer config: `cfg.limits.chatter_vib_limit` or CLI `--chatter-vib-limit 4.5` |
| **Maximum Rapid Feed Rate ($F_{\text{rapid}}$)** | `42.3` | `cm/s` | Maximum physical linear axis traverse rate on Haas VF-2TR ($42.3\text{ cm/s} = 25,380\text{ mm/min} \approx 1,000\text{ in/min}$). Aligns with `machine_sim.py: Config.max_feed_cm_s = 42.3`. | In optimizer config: `cfg.limits.max_feed_cm_s` or CLI `--max-feed 42.3` |

---

## 5. Process Optimization Search Grid Bounds

The optimizer evaluates candidate operating parameters across a discretized search grid to identify optimal operating points:

$$\text{Search Space: } \mathcal{S} = \{(N_i, f_{z,j}, a_{p,k}, a_{e,l}) \in [N_{\min}, N_{\max}] \times [f_{z,\min}, f_{z,\max}] \times [a_{p,\min}, a_{p,\max}] \times [a_{e,\min}, a_{e,\max}]\}$$

### Search Grid Bounds & Discretization Steps

| Parameter | Minimum | Maximum | Step Size | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Spindle Speed ($N$)** | `1000.0` | `8100.0` | `250.0` | `RPM` | Covers operational envelope from low-speed titanium milling ($1,000\text{ RPM}$) up to the Haas VF-2TR maximum mechanical spindle speed ($8,100\text{ RPM}$). | In optimizer config: `cfg.grid.rpm_min`, `rpm_max`, `rpm_step` or CLI `--rpm-range 1000:8100:250` |
| **Chip Load / Feed per Tooth ($f_z$)** | `0.02` | `0.20` | `0.01` | `mm/tooth` | Range spans fine finishing pass chip loads ($0.02\text{–}0.05\text{ mm}$) to aggressive roughing chip loads ($0.15\text{–}0.20\text{ mm}$) without tooth breakage. | In optimizer config: `cfg.grid.fz_min`, `fz_max`, `fz_step` or CLI `--fz-range 0.02:0.20:0.01` |
| **Axial Depth of Cut ($a_p$)** | `1.0` | `10.0` | `0.5` | `mm` | Represents standard shallow finish passes ($1.0\text{ mm}$) to heavy 1xD slotting/profiling passes ($10.0\text{ mm}$) within the $12\text{ mm}$ cutter flute length. | In optimizer config: `cfg.grid.ap_min`, `ap_max`, `ap_step` or CLI `--ap-range 1.0:10.0:0.5` |
| **Radial Engagement ($a_e$)** | `0.5` | `12.0` | `0.5` | `mm` | Spans clean micro-step finishing passes ($0.5\text{ mm}$) up to full slotting ($12.0\text{ mm} = 1.0 \times D$). Baseline standard engagement is $0.5 \times D = 6.0\text{ mm}$. | In optimizer config: `cfg.grid.ae_min`, `ae_max`, `ae_step` or CLI `--ae-range 0.5:12.0:0.5` |

---

## 6. Optimization Objective Formulations

Feature A supports three primary optimization objectives:

1. **Minimum Cost per Part ($\min C_{\text{part}}$)**:
   Solves for optimal cutting speed $V^*$ and feed $f_z^*$ where marginal tooling replacement costs balance marginal machine hourly operational expenses:
   $$V_{\text{opt}} = \frac{C}{\left[\left(\frac{1}{n} - 1\right) \left(t_c + \frac{C_t}{C_m}\right)\right]^n}$$

2. **Maximum Material Removal Rate ($\max \text{MRR}$)**:
   Subject to spindle power $P \le 22.4\text{ kW}$, load $\le 8.0\%$, and tool deflection:
   $$\text{MRR} = \frac{a_p \cdot a_e \cdot F}{1000} \quad \left[\text{cm}^3/\text{min}\right]$$

3. **Target Tool Life ($\text{Constrained } T \ge T_{\text{target}}$)**:
   Selects maximum possible feed rate and cutting speed while guaranteeing minimum tool longevity (e.g., $T \ge 60\text{ min}$ or $T \ge 120\text{ min}$ to finish an entire production batch without mid-program tool swaps).

---

## 7. Change Management & Verification Protocol

When updating any assumption in this document:
1. Ensure unit consistency across equations ($V$ in $\text{m/min}$, $F$ in $\text{mm/min}$, $P$ in $\text{kW}$, $R_a$ in $\mu\text{m}$, costs in $\$$).
2. Validate that modified material keys exist in `KIENZLE_MATERIALS` within `simulator/signals.py`.
3. Verify that new chatter lobe boundaries align with `chatter_rpm_min` and `chatter_rpm_max` in `simulator/precision_physics.py`.
4. Run regression self-tests (`python -m simulator.machine_sim --test-phase5` through `--test-phase8`) to confirm existing physics benchmarks remain unimpacted.

---

## 8. Feature B: Online Digital Twin Synchronization & State Estimation (`--twin-sync`)

> [!CAUTION]
> **SYNTHETIC GROUND-TRUTH PLANT DISCLAIMER**
> The "hidden physical machine" simulated in Feature B (`--twin-sync`) is a **synthetic ground-truth benchmark plant** modeled in software to rigorously evaluate online state estimation algorithms. It **does not represent empirical sensor logs or physical measurements from a physical Haas CNC machine**. All secret parameter offsets, sensor noises, and thermal drifts are simulated mathematical perturbations designed to stress-test estimator convergence, observability, and closed-loop model synchronization.

### 8.1 Concept & Estimation Architecture

In real-world manufacturing environments, physical workpieces deviate from nominal handbook material specifications due to batch-to-batch alloy chemistry and heat-treatment variations (causing higher or lower specific cutting resistance $K_c$). Concurrently, cutting tools experience unmodeled micro-chipping, abrasive inclusions, and accelerated flank wear ($VB$), while shop-floor physical sensors exhibit high-frequency Gaussian measurement noise and slow thermal/electrical bias drifts.

If a Digital Twin relies purely on open-loop nominal equations, its predicted state will progressively diverge from physical reality. Feature B implements closed-loop **Digital Twin Synchronization**:
1. **Hidden Physical Plant (`hidden_physical_machine.py`)**: Simulates the true machine behavior with unmodeled secret perturbations (a $+8.0\%$ material hardness offset, a $1.35\times$ wear progression rate with $+0.015\text{ mm}$ initial wear step, sensor Gaussian noise, and slow bias drift).
2. **Online Extended Kalman Filter (`twin_estimator.py`)**: Ingests real-time streaming telemetry frames at 30 Hz ($\text{spindle load } \%$, $\text{vibration mm/s}$, $\text{temperature } ^\circ\text{C}$) to estimate the true unmeasured states in real time:
   $$\mathbf{x} = \begin{bmatrix} \hat{VB} \\ \hat{\delta}_{K_c} \end{bmatrix} = \begin{bmatrix} \text{est\_wear\_mm} \\ \text{est\_kc\_error\_pct} \end{bmatrix}$$
3. **Synchronized Digital Twin State**: Updates the twin's internal model states with $\hat{\mathbf{x}}$, realigning predicted tool life, cutting force, and maintenance schedules with the true physical plant.

---

### 8.2 Hidden Physical Plant Secret Perturbations & Sensor Models

The hidden physical machine applies the following continuous perturbations relative to nominal digital twin parameters:

1. **Specific Cutting Force Perturbation ($K_c$)**:
   $$K_{c,\text{plant}} = K_{c,\text{nominal}} \cdot \left(1 + \frac{\delta_{K_c}}{100}\right) \quad \text{where default } \delta_{K_c} = +8.0\%$$

2. **Accelerated Flank Wear Dynamics ($VB_{\text{plant}}$)**:
   $$\dot{VB}_{\text{plant}}(t) = 1.35 \times \dot{VB}_{\text{nominal}}(t)$$
   $$VB_{\text{plant}}(0) = VB_{\text{nominal}}(0) + 0.015\text{ mm}$$

3. **Noisy Sensor Observation Models with Bias Drift**:
   $$\begin{aligned}
   y_{\text{load}}(t) &= \text{Load}_{\text{true}}(t) + b_{\text{load}}(t) + \nu_{\text{load}}(t), \quad &\nu_{\text{load}} \sim \mathcal{N}(0, \sigma_{\text{load}}^2), \quad &\dot{b}_{\text{load}} = +0.005\ \%/\text{min} \\
   y_{\text{vib}}(t) &= \text{Vib}_{\text{true}}(t) + \nu_{\text{vib}}(t), \quad &\nu_{\text{vib}} \sim \mathcal{N}(0, \sigma_{\text{vib}}^2) \\
   y_{\text{temp}}(t) &= \text{Temp}_{\text{true}}(t) + b_{\text{temp}}(t) + \nu_{\text{temp}}(t), \quad &\nu_{\text{temp}} \sim \mathcal{N}(0, \sigma_{\text{temp}}^2), \quad &\dot{b}_{\text{temp}} = +0.02\ ^\circ\text{C/min}
   \end{aligned}$$

#### Hidden Plant Parameter Assumptions

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Material Hardness / Force Offset ($\delta_{K_c}$)** | `+8.0` | `%` | Represents realistic workpiece metallurgical variation (e.g., upper hardness tolerance band for AISI 4140 steel, 30–32 HRC vs nominal 28 HRC), increasing cutting force and spindle load above nominal model expectations. | In hidden plant config: `cfg.hidden_kc_offset_pct = 8.0` or CLI `--plant-kc-offset 8.0` |
| **Flank Wear Rate Acceleration Multiplier** | `1.35` | Dimensionless | Represents unmodeled abrasive tool wear acceleration due to microstructural inclusions and thermal cycling during continuous milling. | In hidden plant config: `cfg.wear_rate_multiplier = 1.35` or CLI `--plant-wear-mult 1.35` |
| **Initial Flank Wear Offset ($\Delta VB_0$)** | `+0.015` | `mm` | Simulates slight initial edge pre-wear, microscopic tool grinding radius imperfection, or initial run-in wear unaccounted for by the nominal twin. | In hidden plant config: `cfg.initial_wear_offset_mm = 0.015` or CLI `--plant-wear-offset 0.015` |
| **Spindle Load Measurement Noise ($\sigma_{\text{load}}$)** | `0.25` | `%` | Typical high-frequency electrical current sensor ripple and inverter vector PWM measurement noise on the Haas 40-taper vector drive. | In hidden plant config: `cfg.noise_sigma_load = 0.25` or CLI `--noise-load 0.25` |
| **Vibration Measurement Noise ($\sigma_{\text{vib}}$)** | `0.18` | `mm/s` | Broadband accelerometer floor noise and structural background vibration from coolant pump, axis servos, and chip conveyor. | In hidden plant config: `cfg.noise_sigma_vib = 0.18` or CLI `--noise-vib 0.18` |
| **Temperature Measurement Noise ($\sigma_{\text{temp}}$)** | `0.35` | `°C` | Thermocouple / PT100 RTD sensor quantization error and thermal boundary layer air turbulence around the spindle head housing. | In hidden plant config: `cfg.noise_sigma_temp = 0.35` or CLI `--noise-temp 0.35` |
| **Spindle Load Sensor Bias Drift Rate ($\dot{b}_{\text{load}}$)** | `+0.005` | `%/min` | Slow current transducer zero-point drift caused by control cabinet ambient temperature rise during extended shifts. | In hidden plant config: `cfg.drift_rate_load = 0.005` or CLI `--drift-load 0.005` |
| **Spindle Temperature Sensor Bias Drift Rate ($\dot{b}_{\text{temp}}$)** | `+0.02` | `°C/min` | Environmental ambient warming of electrical junction enclosures and uncompensated machine casting thermal saturation. | In hidden plant config: `cfg.drift_rate_temp = 0.02` or CLI `--drift-temp 0.02` |

---

### 8.3 Online Extended Kalman Filter (EKF) State Estimator

The EKF tracks the dynamic state vector $\mathbf{x}_k = [\hat{VB}_k, \hat{\delta}_{K_c, k}]^T$ using real-time measurement updates:

1. **State Transition Model ($\mathbf{f}$)**:
   $$\begin{aligned}
   \hat{VB}_k &= \hat{VB}_{k-1} + \Delta t \cdot \dot{VB}\left(\text{RPM}_k, P_{\text{cut},k}, K_{c,\text{nominal}} \cdot \left(1 + \frac{\hat{\delta}_{K_c, k-1}}{100}\right)\right) \\
   \hat{\delta}_{K_c, k} &= \hat{\delta}_{K_c, k-1} \quad (\text{random walk parameter tracking})
   \end{aligned}$$

2. **Nonlinear Observation Model ($\mathbf{h}$)**:
   $$\mathbf{z}_k = \begin{bmatrix} y_{\text{load}, k} \\ y_{\text{vib}, k} \end{bmatrix} = \mathbf{h}(\mathbf{x}_k, \mathbf{u}_k) + \mathbf{v}_k = \begin{bmatrix} \text{Spindle\_Load}(\mathbf{u}_k, \hat{VB}_k, \hat{\delta}_{K_c, k}) \\ \text{Vibration}(\mathbf{u}_k, \hat{VB}_k, \hat{\delta}_{K_c, k}) \end{bmatrix} + \mathbf{v}_k$$
   where $\mathbf{u}_k = [\text{RPM}, \text{feed}, a_p, a_e, \text{stage}]^T$ is the commanded kinematic input vector.

3. **Covariance Update & Filter Tuning**:
   $$\mathbf{P}_{k|k-1} = \mathbf{F}_k \mathbf{P}_{k-1|k-1} \mathbf{F}_k^T + \mathbf{Q}$$
   $$\mathbf{K}_k = \mathbf{P}_{k|k-1} \mathbf{H}_k^T \left(\mathbf{H}_k \mathbf{P}_{k|k-1} \mathbf{H}_k^T + \mathbf{R}\right)^{-1}$$
   $$\mathbf{x}_{k|k} = \mathbf{x}_{k|k-1} + \mathbf{K}_k \left(\mathbf{z}_k - \mathbf{h}(\mathbf{x}_{k|k-1}, \mathbf{u}_k)\right)$$
   $$\mathbf{P}_{k|k} = \left(\mathbf{I} - \mathbf{K}_k \mathbf{H}_k\right) \mathbf{P}_{k|k-1}$$

#### EKF State Estimator Tuning Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Initial Flank Wear Variance ($P_{0,11}$)** | `1.0e-4` ($0.010^2$) | `mm²` | Reflects initial tool wear uncertainty of approximately $\pm 0.010\text{ mm}$ for fresh or pre-inspected tools. | In estimator config: `cfg.P0_wear = 1.0e-4` or CLI `--ekf-p0-wear 1.0e-4` |
| **Initial Material Offset Variance ($P_{0,22}$)** | `25.0` ($5.0^2$) | `%²` | Reflects $\pm 5.0\%$ prior uncertainty in raw workpiece material specific cutting resistance before cutting begins. | In estimator config: `cfg.P0_kc = 25.0` or CLI `--ekf-p0-kc 25.0` |
| **Wear Process Noise Spectral Density ($Q_{11}$)** | `1.0e-8` | `mm²/s` | Accommodates stochastic micro-wear rate variations, thermal fluctuations, and unmodeled chip friction perturbations. | In estimator config: `cfg.Q_wear = 1.0e-8` or CLI `--ekf-q-wear 1.0e-8` |
| **Material Constant Process Noise ($Q_{22}$)** | `1.0e-4` | `%²/s` | Allows the filter to adapt to gradual billet hardness gradients or tool corner radius wear changes without excessive sensitivity. | In estimator config: `cfg.Q_kc = 1.0e-4` or CLI `--ekf-q-kc 1.0e-4` |
| **Spindle Load Measurement Covariance ($R_{11}$)** | `0.0625` ($0.25^2$) | `%²` | Directly matches the physical spindle load sensor variance $\sigma_{\text{load}}^2 = (0.25\%)^2$, balancing filter gain. | In estimator config: `cfg.R_load = 0.0625` or CLI `--ekf-r-load 0.0625` |
| **Vibration Measurement Covariance ($R_{22}$)** | `0.0324` ($0.18^2$) | `(mm/s)²` | Matches the accelerometer measurement variance $\sigma_{\text{vib}}^2 = (0.18\text{ mm/s})^2$, rejecting sensor noise while tracking wear trends. | In estimator config: `cfg.R_vib = 0.0324` or CLI `--ekf-r-vib 0.0324` |
| **Update Sample Interval ($\Delta t$)** | `0.0333` ($30.0\text{ Hz}$) | `s` | Matches the Haas VF-2TR Digital Twin streaming tick rate ($30\text{ Hz}$), executing recursive EKF updates synchronously with telemetry frames. | Fixed by simulator tick rate: `1.0 / cfg.sample_rate_hz` |

---

### 8.4 Quantitative Acceptance Tolerances for Phase 10 Verification (`--test-phase10`)

The automated Phase 10 verification suite (`--test-phase10`) validates that the online EKF successfully synchronizes the digital twin against the hidden physical machine under continuous cutting conditions across all acceptance criteria:

#### Phase 10 Synchronization Acceptance Criteria

| Parameter / Metric | Assumed Value / Tolerance | Unit | Engineering Rationale / Benchmark Condition | How to Change It / Test Assertion |
| :--- | :--- | :--- | :--- | :--- |
| **Steady-State Flank Wear Estimation Error** | `≤ 0.015` | `mm` | Upper bound for absolute steady-state error $|\hat{VB} - VB_{\text{plant}}| \le 0.015\text{ mm}$ evaluated over the final $5.0\text{ s}$ of cutting. Ensures predicted tool life remains accurate to within $\approx 5\text{–}10\text{ min}$ of true failure. | In verification suite: `assert steady_state_wear_error <= 0.015` |
| **Overall Flank Wear Estimation RMSE** | `≤ 0.020` | `mm` | Maximum allowable Root Mean Square Error $\sqrt{\frac{1}{N}\sum (\hat{VB}_i - VB_{\text{plant},i})^2} \le 0.020\text{ mm}$ over the entire cutting trajectory, including the initial transient convergence phase. | In verification suite: `assert wear_rmse <= 0.020` |
| **Material Constant Error Estimate Accuracy ($\hat{\delta}_{K_c}$)** | `Within ±2.5% of true (+8.0%)` (`+5.5% to +10.5%`) | `%` | Converged estimate $\hat{\delta}_{K_c}$ must capture the unmodeled $+8.0\%$ workpiece hardness offset within $\pm 2.5\%$, confirming observability of material resistance independent of tool wear. | In verification suite: `assert abs(final_est_kc_pct - true_kc_offset_pct) <= 2.5` |
| **Estimator Convergence Time** | `≤ 15.0` | `s` | Maximum elapsed active cutting time ($a_p > 0$) required for both state estimates to enter and continuously remain within their respective steady-state tolerance bands. | In verification suite: `assert convergence_time_s <= 15.0` |

---

## 9. Feature C: Sound as Data (`--audio-data`)

> [!CAUTION]
> **SYNTHETIC ACOUSTIC MODEL DISCLAIMER**
> The continuous time-domain acoustic waveform, FFT spectrogram calculations, and Unreal Engine sound modulations implemented for Feature C (`--audio-data`) represent **synthetic digital-twin physical acoustic models**. They are deterministically generated from kinematic tool-pass equations, Kienzle cutting force loading, and structural dynamic chatter vibrations. They **do not represent physical microphone transducer recordings** captured from an operating physical Haas VF-2TR machine tool and must not be used as empirical baseline acoustics for factory safety certification or regulatory noise dosimetry.

---

### 9.1 Context & Digital Twin Acoustic Signal Chain

Feature C (`--audio-data`) treats sound as an engineering telemetry channel rather than purely cosmetic audio. In CNC milling, machining acoustics contain high-bandwidth signatures directly correlated with tool tooth engagement, cutting load, and dynamic structural chatter instabilities.

In the Haas VF-2TR Digital Twin, the acoustic pipeline couples seamlessly with existing models:
1. **Kinematic Tooth-Pass Harmonic Synthesis**: Synthesizes periodic acoustic pulses from spindle speed ($N$) and tool flute count ($N_{\text{flutes}}$) with harmonic decay.
2. **Broadband Cutting Noise Floor**: Scales stochastic acoustic friction noise linearly with `spindle_load_pct` and `cutting_force_n`.
3. **Regenerative Chatter Whine**: Modulates high-frequency narrowband tones ($2150\text{ Hz} \pm 65\text{ Hz}$) when structural chatter occurs ($4800\text{--}6300\text{ RPM}$, $\text{vibration} \ge 4.5\text{ mm/s}$).
4. **Spectral Chatter Detector**: Performs real-time Short-Time Fourier Transform (STFT) / Fast Fourier Transform (FFT) analysis, computing band-energy ratios and peak-to-median PSD ratios to classify chatter independently from kinematics.
5. **Unreal Engine 3D Spatial Audio Modulation**: Modulates the existing 7 spatialized `AudioComponent` instances (`Audio_Spindle`, `Audio_Cutting`, `Audio_Coolant`, `Audio_Servo`, `Audio_Door`, `Audio_ATC`, `Audio_Alarm`) in `BP_VF2TR_Machine` via pitch and volume gain multipliers while supporting master volume and mute controls.

---

### 9.2 Discrete Acoustic Signal Synthesis & FFT Spectrogram Parameters

The synthetic acoustic signal is generated in discrete time blocks aligned with the simulation tick rate ($30\text{ Hz}$, $33.33\text{ ms}$) and analyzed via Short-Time Fourier Transform (STFT).

#### Acoustic Sampling & STFT Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Acoustic Sampling Rate ($f_s$)** | `16000` ($16.0\text{ kHz}$) | `Hz` | Standard industrial audio sampling rate. Provides a Nyquist bandwidth of $8000\text{ Hz}$, fully capturing spindle harmonics ($f_{\text{rot}} \le 135\text{ Hz}$), tooth-pass fundamental frequencies ($f_{\text{TPF}} \le 540\text{ Hz}$), high harmonics ($2\times, 3\times, 4\times \le 2160\text{ Hz}$), and structural regenerative chatter bands ($1700\text{--}3400\text{ Hz}$). | In audio config: `cfg.sample_rate_hz = 16000` or CLI `--audio-sample-rate 16000` |
| **Nyquist Frequency ($f_{\text{Nyquist}}$)** | `8000` | `Hz` | Theoretical upper frequency bound ($f_s / 2$). Prevents spectral aliasing for all audible machining and structural vibration phenomena up to $8.0\text{ kHz}$. | Derived automatically: `f_s / 2` |
| **FFT Window Length ($N_{\text{FFT}}$)** | `1024` | Samples | Window duration $T_w = \frac{1024}{16000} = 64.0\text{ ms}$. Balances frequency resolution ($\Delta f = 15.625\text{ Hz}$) and temporal responsiveness ($\Delta t = 64\text{ ms}$), enabling rapid transient detection of chatter onset. | In audio config: `cfg.fft_window_size = 1024` or CLI `--fft-window 1024` |
| **Frequency Bin Resolution ($\Delta f$)** | `15.625` | `Hz` | $\Delta f = \frac{f_s}{N_{\text{FFT}}} = \frac{16000}{1024} = 15.625\text{ Hz/bin}$. Provides sufficient resolution to isolate fundamental tooth-pass peaks from adjacent structural resonances. | Derived automatically: `f_s / N_FFT` |
| **FFT Window Function** | `Hann` | Type | Standard cosine bell window $w[n] = 0.5 \cdot \left(1 - \cos\frac{2\pi n}{N_{\text{FFT}}-1}\right)$. Attenuates side-lobe leakage down to $-31.5\text{ dB}$, preventing false spectral detection in adjacent frequency bands. | In audio config: `cfg.window_type = "hann"` |
| **STFT Hop Size ($H$)** | `512` (or `533` per tick) | Samples | 50% window overlap ($32.0\text{ ms}$ step) providing continuous spectrogram smoothing without temporal gaps between successive 30 Hz simulation frames ($533.3\text{ samples/frame}$). | In audio config: `cfg.hop_size = 512` |

---

### 9.3 Kinematic Tool Flute Passing ($f_{\text{TPF}}$) & Harmonic Modeling

As each flute strikes the workpiece stock during milling, an acoustic impulse is generated. The primary fundamental frequency is the **Tooth-Pass Frequency ($f_{\text{TPF}}$)**:

$$f_{\text{TPF}} = \frac{N}{60} \cdot N_{\text{flutes}}$$

where:
- $N$ is spindle speed in $\text{RPM}$.
- $N_{\text{flutes}}$ is the active tool flute count ($4$ for `T01` roughing endmill and `T02` finishing ball-nose endmill).
- For nominal roughing at $N = 5000\text{ RPM}$:
  $$f_{\text{TPF}} = \frac{5000}{60} \times 4 = 333.33\text{ Hz}$$
- Spindle rotation fundamental: $f_{\text{rot}} = \frac{5000}{60} = 83.33\text{ Hz}$.

The discrete periodic acoustic signal $s_{\text{kinematic}}(t)$ incorporates the fundamental and higher harmonics:
$$s_{\text{kinematic}}(t) = A_1 \sin(2\pi f_{\text{TPF}} t) + A_2 \sin(2\pi \cdot 2f_{\text{TPF}} t) + A_3 \sin(2\pi \cdot 3f_{\text{TPF}} t)$$

#### Tool Flute Acoustic Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Tool Flute Count ($N_{\text{flutes}}$)** | `4` | Flutes | Default carousel tooling on Haas VF-2TR (`T01` 12mm 4-flute flat endmill, `T02` 8mm 4-flute ball-nose endmill). Inherits from `multi_tool.py: ToolDefinition.flutes`. | In tool definition: `tool.flutes` |
| **Fundamental TPF Amplitude ($A_1$)** | `1.0` (Normalized) | Dimensionless | Dominant periodic pressure oscillation caused by cyclical chip shear impact. | In audio config: `cfg.amp_tpf_fundamental = 1.0` |
| **2nd Harmonic Amplitude ($A_2$)** | `0.55` | Dimensionless | 2nd harmonic ($2 \cdot f_{\text{TPF}} = 666.67\text{ Hz}$ at $5000\text{ RPM}$) caused by asymmetric flute entry and exit geometry under peripheral milling. | In audio config: `cfg.amp_tpf_harmonic2 = 0.55` |
| **3rd Harmonic Amplitude ($A_3$)** | `0.25` | Dimensionless | 3rd harmonic ($3 \cdot f_{\text{TPF}} = 1000.0\text{ Hz}$ at $5000\text{ RPM}$) representing toolholder deflection shock and rapid shearing transients. | In audio config: `cfg.amp_tpf_harmonic3 = 0.25` |

---

### 9.4 Broadband Cutting Noise & Dynamic Regenerative Chatter Whine

Total cutting sound combines kinematic periodic pulses with stochastic shear noise and dynamic regenerative chatter tones:

$$s_{\text{total}}(t) = s_{\text{kinematic}}(t) + s_{\text{broadband}}(t) + s_{\text{chatter}}(t)$$

1. **Broadband Cutting Noise Floor ($s_{\text{broadband}}$)**:
   Generated via shaped Gaussian noise whose standard deviation $\sigma_{\text{noise}}$ scales linearly with cutting power and spindle load:
   $$\sigma_{\text{noise}} = \sigma_{\text{idle}} + k_{\text{load}} \cdot \left(\frac{\text{spindle\_load\_pct}}{100.0}\right)$$
   Active only during physical stock engagement ($a_p > 0$ and $F > 0$).

2. **Regenerative Chatter Whine ($s_{\text{chatter}}$)**:
   Activated when structural chatter occurs ($a_p > 0$, material susceptible, $N \in [4800, 6300]\text{ RPM}$, vibration $\ge 4.5\text{ mm/s}$ or alert `WARN_CHATTER_DETECTED`).
   Synthesized as a high-frequency acoustic tone with carrier frequency $f_c = 2150.0\text{ Hz}$ modulated by structural modal flutter ($\Delta f_c = \pm 65.0\text{ Hz}$ at $2.0\text{ Hz}$):
   $$f_{\text{chatter}}(t) = 2150.0 + 65.0 \cdot \sin(2\pi \cdot 2.0 \cdot t)$$
   $$s_{\text{chatter}}(t) = A_{\text{chatter}} \cdot \sin\left(2\pi \int_0^t f_{\text{chatter}}(\tau) d\tau\right)$$
   where $A_{\text{chatter}} = k_{\text{vib}} \cdot \max(0.0, \text{vib\_mm\_s} - 2.0)$.

#### Broadband Noise & Chatter Acoustic Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Idle Acoustic Noise Floor ($\sigma_{\text{idle}}$)** | `0.02` | Amplitude (0..1) | Background acoustic floor from spindle bearings, pneumatic air purge, and cooling fans in the Haas enclosure. | In audio config: `cfg.noise_idle = 0.02` |
| **Cutting Noise Load Gain ($k_{\text{load}}$)** | `0.35` | Amplitude (0..1) | Scales broadband shear acoustic pressure with spindle load percentage up to peak nominal cut. | In audio config: `cfg.noise_load_gain = 0.35` |
| **Chatter Center Carrier Frequency ($f_c$)** | `2150.0` | `Hz` | Matches the dominant structural bending modal frequency of the Haas VF-2TR 40-taper spindle shaft and trunnion housing assembly. | In audio config: `cfg.chatter_center_freq_hz = 2150.0` or CLI `--chatter-freq 2150.0` |
| **Chatter Frequency Modulation ($\Delta f_c$)** | `±65.0` | `Hz` | Frequency modulation width ($2085\text{ Hz}$ to $2215\text{ Hz}$) simulating dynamic variation in chip thickness and non-linear contact stiffness during regenerative chatter. | In audio config: `cfg.chatter_mod_width_hz = 65.0` |
| **Chatter Modulation Rate** | `2.0` | `Hz` | Sinusoidal frequency modulation envelope matching `PrecisionPhysicsConfig.ssv_freq_hz = 2.0`. | In audio config: `cfg.chatter_mod_rate_hz = 2.0` |
| **Chatter Amplitude Gain ($k_{\text{vib}}$)** | `0.22` | Amplitude / (mm/s) | Scales acoustic chatter tone volume proportionally with excess vibration amplitude above baseline. | In audio config: `cfg.chatter_amp_gain = 0.22` |

---

### 9.5 Spectral Chatter Detection Rule & Feature Extraction

The digital twin analyzes the 1024-point FFT Power Spectral Density (PSD) $S[k] = |X[k]|^2$ across each window to detect chatter without relying on kinematics or pre-programmed toolpaths.

#### Chatter Band & Detection Metrics
- **Chatter Frequency Band**: $\mathcal{B}_{\text{chatter}} = [1700, 3400]\text{ Hz}$ (Frequency bins $k \in [109, 217]$ for $\Delta f = 15.625\text{ Hz}$).
- **Total In-Band Energy Ratio ($\eta_{\text{chatter}}$)**:
  $$\eta_{\text{chatter}} = \frac{\sum_{k \in \mathcal{B}_{\text{chatter}}} S[k]}{\sum_{k=1}^{N_{\text{FFT}}/2} S[k]}$$
- **Peak-to-Median In-Band PSD Ratio ($\rho_{\text{PMR}}$)**:
  $$\rho_{\text{PMR}} = 10 \log_{10} \left( \frac{\max_{k \in \mathcal{B}_{\text{chatter}}} S[k]}{\text{median}_{k \in \mathcal{B}_{\text{chatter}}} S[k] + \epsilon} \right)\text{ dB}$$

#### Spectral Detection Rule
Acoustic chatter is positively flagged when cutting is active and either the in-band energy ratio or the peak-to-median ratio breaches its threshold:
$$\text{Audio\_Chatter\_Detected} = \left(\eta_{\text{chatter}} \ge 0.28 \quad \text{OR} \quad \rho_{\text{PMR}} \ge 8.0\text{ dB}\right) \quad \text{AND} \quad (\text{Machine\_State} == \text{"CUT"})$$

#### Spectral Detector Parameter Assumptions

| Parameter | Assumed Value | Unit | Engineering Rationale / Reference Basis | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Chatter Spectral Band Lower Limit** | `1700.0` | `Hz` | Bounds lower limit of high-frequency regenerative chatter harmonics while excluding tooth-pass fundamentals ($f_{\text{TPF}} \le 540\text{ Hz}$). | In audio config: `cfg.detector_band_low_hz = 1700.0` |
| **Chatter Spectral Band Upper Limit** | `3400.0` | `Hz` | Captures secondary chatter harmonics while avoiding sensor noise floor above $3.5\text{ kHz}$. | In audio config: `cfg.detector_band_high_hz = 3400.0` |
| **Band Energy Ratio Threshold ($\eta_{\text{threshold}}$)** | `0.28` (28.0%) | Ratio | In nominal cutting, broadband noise in $[1700, 3400]\text{ Hz}$ accounts for $< 15\%$ of total energy. When chatter occurs, resonant tone concentrates $> 28\%$ of spectral power into this band. | In audio config: `cfg.detector_energy_ratio_threshold = 0.28` |
| **Peak-to-Median PSD Ratio Threshold ($\rho_{\text{threshold}}$)** | `8.0` | `dB` | High-Q tonal peaks from resonant tool chatter rise $> 8.0\text{ dB}$ above surrounding in-band median noise, providing robust detection even under heavy background noise. | In audio config: `cfg.detector_peak_median_db = 8.0` |
| **Detection Hysteresis / Persistence** | `3` | Consecutive Frames | Requires 3 consecutive 30 Hz frames ($\approx 100\text{ ms}$) above threshold to trigger and latch chatter state, eliminating single-frame false alarms. | In audio config: `cfg.detector_hysteresis_frames = 3` |

---

### 9.6 Unreal Engine Audio Modulation & Parameter Mapping

In Unreal Engine, `BP_VF2TR_Machine` already features 7 spatialized `AudioComponent` instances wired through `SA_CNC_Machine` attenuation (`InnerRadius = 900.0 cm`, `FalloffDistance = 4500.0 cm`). Feature C modulates these components dynamically to reflect real-time machining physics without removing or breaking existing sounds:

#### Existing Component Baseline & Feature C Dynamic Modulation

| Audio Component Name | Existing Attached Parent | Sound Cue / Wave Asset | Existing Base Vol | Feature C Dynamic Parameter Modulation | Modulation Formula / Trigger Condition |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`Audio_Spindle`** | `37-2091-DEF-4` (Spindle Head) | `SFX_Spindle_Loop` | `1.30` | Spindle pitch multiplier ($0.65\text{–}1.65$) & volume scaling | $\text{Pitch} = \text{Clamp}(0.65 + \frac{\text{RPM}}{8100} \cdot 1.00, 0.45, 2.20)$; $\text{Vol} = 1.30 \cdot \text{Master\_Vol}$ when $\text{RPM} > 10$ |
| **`Audio_Cutting`** | `ChipSpark_FX` (Cutter Tip) | `SFX_Cutting_Loop` | `1.40` | Cutting load volume scaling & chatter whine boost | $\text{Vol} = \text{Clamp}(0.40 + 0.60 \cdot \frac{\text{Load}}{8.0}, 0.20, 1.40) \times 1.40 \cdot \text{Master\_Vol}$; Boosted by $+0.35$ during chatter |
| **`Audio_Coolant`** | `HAAS-P-COOL` (Nozzle Tip) | `SFX_Coolant_Loop` | `1.20` | Binary state volume scaling | $\text{Vol} = 1.20 \cdot \text{Master\_Vol}$ when $(\text{State} == \text{"CUT"} \text{ OR } \text{Nozzle\_Manual\_Aim})$ |
| **`Audio_Servo`** | `37-0281-DEF` (Table) | `SFX_Servo_Loop` | `1.20` | Axis rapid motion volume | $\text{Vol} = 1.20 \cdot \text{Master\_Vol}$ when $\text{NOT Axes\_In\_Position}$ |
| **`Audio_Door`** | `37-0400-LEFT_DOOR` (Door) | `SFX_Door_Slide` | `1.75` | One-shot slide sound | $\text{Vol} = 1.75 \cdot \text{Master\_Vol}$ triggered on `Toggle_Cabin()` |
| **`Audio_ATC`** | `37-3531-DEF` (Carousel) | `SFX_ATC_Swap` | `1.60` | One-shot carousel swap | $\text{Vol} = 1.60 \cdot \text{Master\_Vol}$ triggered on `Trigger_Tool_Change()` |
| **`Audio_Alarm`** | `37-2091-DEF-4` (Spindle Head) | `SFX_Alarm_Buzzer` | `1.40` | Intermittent fault alarm | $\text{Vol} = 1.40 \cdot \text{Master\_Vol}$ when `State == "ALARM" OR Is_Real_Fault_Alert(Alert)` |

#### Master Control Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Control Behavior | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **`Audio_Master_Volume`** | `1.0` (Range `0.0` to `1.0`) | Linear Gain | Global master gain multiplier applied across all 7 audio components simultaneously. | Level property in Unreal or Blueprint variable `Audio_Master_Volume` |
| **`Audio_Muted`** | `False` | Boolean | Global silence mute toggle. When `True`, sets volume multiplier of all audio components to `0.0`. | Level property in Unreal or Blueprint variable `Audio_Muted` |
| **Spindle Idle Pitch Floor** | `0.65` | Multiplier | Minimum pitch multiplier at low idle RPM ($< 500\text{ RPM}$), producing deep motor hum. | In Blueprint `Update_CNC_Audio` or audio config |
| **Spindle Max Pitch Ceiling** | `1.65` | Multiplier | Maximum pitch multiplier at full rated speed ($8100\text{ RPM}$), producing sharp vector-drive whine. | In Blueprint `Update_CNC_Audio` or audio config |

---

### 9.7 Quantitative Acceptance Tolerances for Phase 11 Verification (`--test-phase11`)

The automated Phase 11 verification suite (`--test-phase11`) validates that the synthetic acoustic waveform generator and spectral chatter detector accurately mirror physics states and detect structural instability:

#### Phase 11 Audio Data Acceptance Criteria

| Parameter / Metric | Assumed Value / Tolerance | Unit | Engineering Rationale / Benchmark Condition | How to Change It / Test Assertion |
| :--- | :--- | :--- | :--- | :--- |
| **Chatter Spectral Peak Prominence** | `≥ 8.0` | `dB` | During uncompensated chatter (`demo_cut.nc` on `STEEL_4140`), the PSD peak in $[1700, 3400]\text{ Hz}$ must rise $\ge 8.0\text{ dB}$ above the in-band median noise floor. | In verification suite: `assert peak_to_median_db >= 8.0` |
| **In-Band Energy Ratio During Chatter** | `≥ 0.28` (28.0%) | Ratio | In-band energy ratio $\eta_{\text{chatter}}$ must exceed $0.28$ during active chatter frames. | In verification suite: `assert max_chatter_energy_ratio >= 0.28` |
| **Audio vs. Physics Chatter Flag Agreement** | `≥ 85.0%` | `%` | Frame-by-frame temporal agreement between acoustic detector flag and physics `WARN_CHATTER_DETECTED` flag must reach $\ge 85.0\%$ across the entire cutting trajectory. | In verification suite: `assert frame_agreement_pct >= 85.0` |
| **Nominal Run False Positive Rate** | `≤ 5.0%` | `%` | During nominal non-chatter cuts (`demo_cut.nc` on `AL6061` or with `--ssv`), the acoustic chatter detector must flag chatter on $\le 5.0\%$ of frames. | In verification suite: `assert false_positive_rate <= 0.05` |
| **Audio Synthesis Execution Latency** | `≤ 5.0` | `ms/frame` | Synthesis of 64 ms acoustic audio chunk must execute in $\le 5.0\text{ ms}$ on a single CPU core ($> 10\times$ faster than real time), guaranteeing zero stalls on 30 Hz streaming loops. | In verification suite: `assert compute_latency_ms <= 5.0` |

---

## 10. Feature D: 5-Axis Tool-Centre-Point Control (`--tcp`)

### 10.1 System Architecture & Synthetic Engineering Model Scope

> [!NOTE]
> The 5-axis RTCP (Rotation Tool Centre Point / Tool Center Point Management, functionally equivalent to Haas Dynamic Work Offsets / Tool Center Point Control - DWO/TCPC / G234) kinematic transformation model described herein is a rigorous mathematical engineering model of the Haas VF-2TR vertical machining center equipped with a TR160 dual-axis trunnion rotary table. It is derived directly from verified CAD ground-truth geometry (`VF-2TR_STEP__1_2023.STEP`), Haas factory kinematic specifications, and classical multi-axis spatial kinematics literature. It is an independent digital-twin simulation model and does not use proprietary Haas CNC firmware source code or vendor-confidential algorithms.

The `--tcp` feature enables True Tool Centre Point (RTCP) programming in the workpiece coordinate system (WCS). In standard 3-axis machining or non-TCP 5-axis machining (positioning / 3+2 indexing), rotating table axes $A$ and $C$ swings the workpiece away from the stationary tool tip, requiring CAM post-processors to manually recalculate every linear $X, Y, Z$ command for a fixed rotary pivot offset. When RTCP (`--tcp`) is engaged, the CNC controller dynamically compensates for table rotary tilts ($A$) and spins ($C$) in real time at 30 Hz, continuously translating physical machine axes $X_m, Y_m, Z_m$ so that the physical cutter tip remains locked to the programmed workpiece coordinate $[X_w, Y_w, Z_w]$ regardless of part tilt or rotary motion.

---

### 10.2 Machine Kinematic Configuration & Coordinate Topologies

The Haas VF-2TR with TR160 trunnion is classified topologically as a **Table-Table / Trunnion-Table dual-rotary kinematic structure** ($T_X \to T_Y \to R_A \to R_C$ workpiece chain, $T_Z$ tool chain):

1. **Workpiece Chain**: The base supports the Y-axis saddle, which carries the X-axis table. The TR160 trunnion assembly is bolted directly to the X-axis table. The trunnion housing tilts about the machine X-axis (tilt axis $A$). Mounted inside the trunnion cradle is the platter, which spins about its normal axis (rotary axis $C$). The workpiece and its Workpiece Coordinate System (WCS) are clamped to the platter top surface.
2. **Tool Chain**: The base column supports the Z-axis spindle head. The spindle carries the cutting tool of gauge length $L_{\text{tool}}$, pointing vertically downwards along the negative machine Z-axis ($-\hat{z}_m$).

#### Kinematic Topology Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Haas VF-2TR Spec Source | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Kinematic Structure** | Table-Table (Trunnion-Table) | Topology | Haas VF-2TR standard architecture: Saddle moves Y, Table moves X, TR160 Trunnion tilts $A$ and spins $C$. Spindle head moves Z. Base and column fixed. | Fixed mechanical design |
| **WCS Origin** | Platter Center Top Face $(0, 0, 0)$ | Coordinates | Workpiece Coordinate System origin $[X_w=0, Y_w=0, Z_w=0]^T$ is established at the intersection of the platter rotary C-axis with the platter top clamping face. | Program origin / G54 setup |
| **Machine Origin (MCS)** | Center of Physical Travels | Coordinates | Physical actuator limits: $X_m \in [-38.1, +38.1]\text{ cm}$, $Y_m \in [-25.4, +25.4]\text{ cm}$, $Z_m \in [-50.8, 0.0]\text{ cm}$. In Unreal Engine, mapped to non-negative display space $[0, 76.2]\text{ cm}$, $[0, 40.64]\text{ cm}$, $[0, 50.8]\text{ cm}$. | Defined in `Config.limits_cm` in `machine_sim.py` |

---

### 10.3 TR160 Trunnion Kinematic Parameters & Pivot Offsets

The TR160 trunnion geometry dictates the spatial lever arm during rotary tilts:

#### TR160 Kinematic Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Haas VF-2TR Spec Source | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Trunnion Pivot Offset ($D_{\text{pivot}}$)** | `3.2` ($0.127\text{ in}$) | `mm` | Distance from the A-tilt centerline to the top surface of the platter along the platter normal. **VERIFIED from CAD ground truth** (`VF-2TR_STEP__1_2023.STEP`). In pivot vector format: $\vec{P}_{\text{pivot}} = [0.0, 0.0, 3.2\text{ mm}]^T$. | In kinematics config / `kinematics_5axis.py` |
| **A-Axis Tilt Centerline** | Parallel to Machine X | Axis | Rotation axis $A$ rotates around the physical machine X-axis. Tilting $A > 0$ elevates or depresses the front/rear of the trunnion cradle. | Machine kinematic topology |
| **C-Axis Rotary Centerline** | Perpendicular to Platter Face | Axis | Rotation axis $C$ passes vertically through the center of the platter and perpendicularly intersects the A-axis centerline. | Machine kinematic topology |
| **Platter Diameter** | `160.0` | `mm` | Standard Haas TR160 platter face diameter ($6.30\text{ in}$). Optional $250.0\text{ mm}$ platter supported by CAD models. | Mesh/fixture definition |
| **A-Axis Travel Limits** | `[-120.0, +35.0]` | `deg` | Haas factory catalog range is $[-120.0^\circ, +120.0^\circ]$. Default simulation configuration clamps positive tilt to $+35.0^\circ$ to prevent trunnion enclosure clearance issues. | `Config.a_limits_deg` in `machine_sim.py` |
| **C-Axis Travel Limits** | `(-∞, +∞)` | `deg` | Continuous platter rotation without mechanical hard stops. Unwrapped trajectory tracking supported. | `Config.c_limits_deg` in `machine_sim.py` |
| **Rotary Rapid Traverse** | `80.0` | `deg/s` | Maximum rapid positioning velocity for both A and C rotary axes ($13.33\text{ RPM}$). | `Config.rapid_deg_s` in `machine_sim.py` |

---

### 10.4 Active Tool Offsets & Gauge Lengths

In 5-axis RTCP kinematics, the effective tool length vector directly influences linear axis compensation. When the table tilts, the tool tip must stay anchored at the workpiece contact point, meaning the spindle nose must orbit along an arc whose radius depends on the active tool gauge length:

#### Tool Geometry & Gauge Length Parameters

| Parameter | Assumed Value | Unit | Engineering Rationale / Haas VF-2TR Spec Source | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **T01 Gauge Length ($L_1$)** | `75.0` | `mm` | Default gauge length from spindle gauge line to cutter tip for Tool 1 ($12.0\text{ mm}$ 4-flute roughing flat endmill). | `ToolSpec.gauge_length_mm` / `multi_tool.py` |
| **T02 Gauge Length ($L_2$)** | `75.0` | `mm` | Default gauge length from spindle gauge line to ball tip center for Tool 2 ($8.0\text{ mm}$ 4-flute finishing ball-nose endmill). | `ToolSpec.gauge_length_mm` / `multi_tool.py` |
| **Spindle Reference Length ($L_{\text{spindle}}$)** | `250.0` | `mm` | Effective mechanical spindle shaft length from upper bearing reference to spindle nose, utilized for structural thermal expansion drift compensation. | `PrecisionPhysicsConfig.spindle_length_mm` in `precision_physics.py` |
| **Tool Orientation Vector in Spindle** | `[0.0, 0.0, -1.0]` | Unit Vector | In the machine spindle head frame, the tool shank points along $-\hat{z}_m$ (pointing downwards into the machining volume). | Machine spindle configuration |

---

### 10.5 Linear Travel Limits and Over-Travel Alarms

When RTCP is active, programmed workpiece moves that appear modest (e.g., a $20\text{ mm}$ arc on the part) can cause significant physical $X, Y, Z$ axis excursions due to the combined trunnion pivot offset and tool gauge lever arm:

#### Physical Axis Travel Limits & Alarm Triggers

| Axis | Minimum Travel | Maximum Travel | Total Stroke | Over-Travel Alarm Tag | Engineering Spec / Machine Travel Reference |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Linear X** | `-381.0 mm` (`-38.1 cm`) | `+381.0 mm` (`+38.1 cm`) | `762.0 mm` (`30.0 in`) | `ALARM_OVERTRAVEL_X` | Haas VF-2TR catalog travel ($30.0\text{ in}$ X stroke). Triggered if $X_m < -381.0\text{ mm}$ or $X_m > +381.0\text{ mm}$. |
| **Linear Y** | `-254.0 mm` (`-25.4 cm`) | `+254.0 mm` (`+25.4 cm`) | `508.0 mm` (`20.0 in`) | `ALARM_OVERTRAVEL_Y` | Haas VF-2TR travel configuration in simulator ($20.0\text{ in}$ Y envelope; standard catalog table travel $406.4\text{ mm}$ / $16.0\text{ in}$). Triggered if $Y_m < -254.0\text{ mm}$ or $Y_m > +254.0\text{ mm}$. |
| **Linear Z** | `-508.0 mm` (`-50.8 cm`) | `0.0 mm` (`0.0 cm`) | `508.0 mm` (`20.0 in`) | `ALARM_OVERTRAVEL_Z` | Haas VF-2TR catalog travel ($20.0\text{ in}$ vertical Z stroke). $Z_m = 0.0$ represents maximum spindle head retraction. Triggered if $Z_m < -508.0\text{ mm}$ or $Z_m > 0.0\text{ mm}$. |
| **Rotary A** | `-120.0°` | `+35.0°` | `155.0°` | `ALARM_OVERTRAVEL_A` | TR160 trunnion tilt travel in simulator. Triggered if $A < -120.0^\circ$ or $A > +35.0^\circ$. |
| **Rotary C** | `-∞` | `+∞` | Continuous | None | TR160 continuous rotary platter. Continuous rotation without over-travel tripping. |
| **Linear Rapid** | `423.0 mm/s` (`42.3 cm/s`) | — | — | — | Haas VF-2 rapids: $1000\text{ in/min} \approx 423.3\text{ mm/s}$. |

---

### 10.6 Mathematical Forward & Inverse Kinematic Transformations

Let the programmed position of the cutter tip in the Workpiece Coordinate System (WCS) be:

$$\vec{P}_{\text{wcs}} = \begin{bmatrix} X_w \\ Y_w \\ Z_w \end{bmatrix}$$

Let the rotary orientation of the TR160 trunnion be specified by tilt angle $A$ (degrees around machine X-axis) and platter angle $C$ (degrees around platter surface normal).

#### 1. Rotary Transformation Matrices

The platter rotation $C$ occurs first about the workpiece $Z$-axis:

$$R_C(C) = \begin{bmatrix} \cos C & -\sin C & 0 \\ \sin C & \cos C & 0 \\ 0 & 0 & 1 \end{bmatrix}$$

The trunnion tilt $A$ occurs about the machine $X$-axis:

$$R_A(A) = \begin{bmatrix} 1 & 0 & 0 \\ 0 & \cos A & -\sin A \\ 0 & \sin A & \cos A \end{bmatrix}$$

The total composite table rotation matrix $R(A, C)$ mapping coordinates from the platter frame to the unrotated machine base frame is:

$$R(A, C) = R_A(A) \cdot R_C(C) = \begin{bmatrix} \cos C & -\sin C & 0 \\ \cos A \sin C & \cos A \cos C & -\sin A \\ \sin A \sin C & \sin A \cos C & \cos A \end{bmatrix}$$

#### 2. Pivot Offset Integration

The center of the platter top face sits at distance $D_{\text{pivot}} = 3.2\text{ mm}$ along the platter normal from the physical A-axis tilt centerline:

$$\vec{P}_{\text{pivot}} = \begin{bmatrix} 0 \\ 0 \\ D_{\text{pivot}} \end{bmatrix} = \begin{bmatrix} 0 \\ 0 \\ 3.2\text{ mm} \end{bmatrix}$$

A point $\vec{P}_{\text{wcs}}$ defined relative to the platter center is expressed relative to the A-axis tilt center as $(\vec{P}_{\text{wcs}} + \vec{P}_{\text{pivot}})$. When tilted and spun, its position in the machine frame becomes:

$$\vec{P}_{\text{part, machine}} = R(A, C) \cdot \vec{P}_{\text{wcs}} + R_A(A) \cdot \vec{P}_{\text{pivot}} - \vec{P}_{\text{pivot}}$$

Equivalently, shifting the rotation origin to the A-axis pivot:

$$\vec{P}_{\text{part, machine}} = R(A, C) \cdot \vec{P}_{\text{wcs}} + \begin{bmatrix} 0 \\ -D_{\text{pivot}} \sin A \\ D_{\text{pivot}} (\cos A - 1) \end{bmatrix}$$

#### 3. Tool Gauge Length & Forward Kinematics (FK: WCS $\to$ Machine)

The physical cutter tip attached to the spindle head must track $\vec{P}_{\text{part, machine}}$. Because the tool extends downwards from the spindle gauge line by length $L_{\text{tool}}$, the physical machine linear axes $[X_m, Y_m, Z_m]^T$ commanding the spindle position are:

$$\begin{aligned}
X_m &= X_w \cos C - Y_w \sin C \\
Y_m &= X_w \cos A \sin C + Y_w \cos A \cos C - Z_w \sin A - D_{\text{pivot}} \sin A \\
Z_m &= X_w \sin A \sin C + Y_w \sin A \cos C + Z_w \cos A + D_{\text{pivot}} (\cos A - 1)
\end{aligned}$$

When referenced against spindle gauge line origin with tool length $L_{\text{tool}}$, the commanded physical Z axis position is shifted by $-L_{\text{tool}}$:

$$Z_{m, \text{command}} = Z_m - L_{\text{tool}}$$

#### 4. Inverse Kinematics (IK: Machine $\to$ WCS)

Given physical machine positions $[X_m, Y_m, Z_m, A, C]$, the corresponding tool tip coordinate $\vec{P}_{\text{wcs}} = [X_w, Y_w, Z_w]^T$ in the workpiece frame is recovered by applying the inverse rotation $R(A, C)^T = R_C(-C) \cdot R_A(-A)$:

$$\vec{P}_{\text{delta}} = \begin{bmatrix} X_m \\ Y_m + D_{\text{pivot}} \sin A \\ Z_m - D_{\text{pivot}} (\cos A - 1) \end{bmatrix}$$

$$\vec{P}_{\text{wcs}} = R(A, C)^T \cdot \vec{P}_{\text{delta}} = R_C(-C) \cdot R_A(-A) \cdot \vec{P}_{\text{delta}}$$

Expanded component equations:

$$\begin{aligned}
X_{\text{rot}} &= X_m \\
Y_{\text{rot}} &= (Y_m + D_{\text{pivot}} \sin A) \cos A + (Z_m - D_{\text{pivot}} (\cos A - 1)) \sin A \\
Z_{\text{rot}} &= -(Y_m + D_{\text{pivot}} \sin A) \sin A + (Z_m - D_{\text{pivot}} (\cos A - 1)) \cos A
\end{aligned}$$

$$\begin{aligned}
X_w &= X_{\text{rot}} \cos C + Y_{\text{rot}} \sin C \\
Y_w &= -X_{\text{rot}} \sin C + Y_{\text{rot}} \cos C \\
Z_w &= Z_{\text{rot}}
\end{aligned}$$

#### 5. Tool Orientation Vector Transformation

In the machine spindle coordinate system, the tool vector is constant and vertical along $-\hat{z}_m$: $\hat{O}_{\text{tool, machine}} = [0, 0, -1]^T$. In the workpiece coordinate system, the effective tool vector $\hat{O}_{\text{tool, wcs}} = [I, J, K]^T$ pointing from tool tip to tool holder is:

$$\hat{O}_{\text{tool, wcs}} = R(A, C)^T \cdot \begin{bmatrix} 0 \\ 0 \\ 1 \end{bmatrix} = \begin{bmatrix} \sin A \sin C \\ \sin A \cos C \\ \cos A \end{bmatrix}$$

---

### 10.7 Singularity Handling & Boundary Management ($A = 0.0^\circ$)

#### Mathematical Singularity (Gimbal Lock)

When $A = 0.0^\circ$ (platter flat), the rotary C-axis $[0, 0, 1]^T$ aligns exactly parallel with the spindle Z-axis $[0, 0, 1]^T$. At this kinematic pose:

$$\hat{O}_{\text{tool, wcs}} = \begin{bmatrix} \sin(0) \sin C \\ \sin(0) \cos C \\ \cos(0) \end{bmatrix} = \begin{bmatrix} 0 \\ 0 \\ 1 \end{bmatrix}$$

The tool orientation vector $[I, J, K] = [0, 0, 1]^T$ is mathematically independent of $C$. The azimuthal angle $C$ becomes indeterminate (rank-deficient Jacobian). In unconstrained numerical inverse kinematics, any infinitesimal disturbance in $I$ or $J$ causes $C = \text{atan2}(I, J)$ to violently spin by $180^\circ$ or experience numerical chatter.

#### Singularity Handling Policy

| Parameter / Feature | Assumed Value | Unit | Engineering Mitigation Rule | How to Change It |
| :--- | :--- | :--- | :--- | :--- |
| **Singularity Threshold ($\epsilon_{\text{singularity}}$)** | `1e-4` ($0.0001^\circ \approx 1.745 \times 10^{-6}\text{ rad}$) | `deg` | If $\|A\| < \epsilon_{\text{singularity}}$, the rotary table is mathematically classified in the gimbal lock singularity zone. | `SINGULARITY_TOL_DEG` in `kinematics_5axis.py` |
| **Singularity Mitigation Behavior** | Lock Preceding Angle ($\Delta C = 0.0$) | Policy | When inside the singularity threshold, $C$ is locked to its previous frame orientation ($C_k = C_{k-1}$). Linear axes $X_m, Y_m$ absorb all workpiece translation without rotary spin. | Algorithmic logic in `kinematics_5axis.py` |
| **Angular Shortest-Path Tracking** | Modulo $360^\circ$ Unwrapping | Policy | When transitioning out of singularity, $\Delta C$ is unwrapped to $[-180^\circ, +180^\circ]$ to ensure the platter takes the shortest angular path and does not exceed $80^\circ/\text{s}$. | Continuous angle unwrap filter |
| **Numerical Singularity Guard** | Division-by-Zero Guard | Safety | When normalizing $[I, J, K]$ vectors, if $\sqrt{I^2 + J^2} < 10^{-6}$, angle $C$ defaults to current rotary position rather than executing $\text{atan2}(0, 0)$. | In inverse kinematic solver |

---

### 10.8 Quantitative Acceptance Tolerances for Phase 12 Verification (`--test-phase12`)

The automated Phase 12 verification suite (`--test-phase12`) validates that the 5-axis RTCP kinematic engine executes with sub-micron accuracy, maintains perfect continuity across singularities, and detects travel boundary violations:

#### Phase 12 RTCP Acceptance Criteria

| Metric / Test Assertion | Acceptance Tolerance | Unit | Engineering Rationale / Benchmark Condition | Test Validation Method |
| :--- | :--- | :--- | :--- | :--- |
| **Forward-Inverse Roundtrip Error** | `≤ 1e-6` ($1.0\text{ nm}$) | `mm` | Applying inverse kinematics to forward-kinematics outputs $\|IK(FK(\vec{P}_{\text{wcs}})) - \vec{P}_{\text{wcs}}\|$ must produce sub-nanometer closed-loop identity. | `assert max_roundtrip_err_mm <= 1e-6` |
| **Workpiece Tip Tracking Error** | `< 0.001` ($1.0\ \mu\text{m}$) | `mm` | Across any continuous 5-axis toolpath (`cone_5axis.nc` / `impeller_blade.nc`), tracking error $\|P_{\text{tip, actual}} - P_{\text{tip, programmed}}\|$ must be under $1.0\ \mu\text{m}$. | `assert max_tcp_error_mm < 0.001` |
| **Singularity Crossing Continuity** | `0` NaN / Inf, $\le 80^\circ/\text{s}$ | `deg/s` | Transitioning through $A = 0.0^\circ$ must yield zero numerical instabilities, zero infinite values, and angular rates $\le 80.0^\circ/\text{s}$. | `assert not np.isnan(c_vals).any()` and `assert max_c_vel <= 80.0` |
| **Over-Travel Alarm Detection** | `100%` Detection Rate | `%` | Programmed moves that force physical axes outside limits ($X \notin [-38.1, 38.1]$, $Y \notin [-25.4, 25.4]$, $Z \notin [-50.8, 0.0]$, $A \notin [-120.0, 35.0]$) must trigger `ALARM_OVERTRAVEL_<AXIS>` on the exact frame. | `assert alarm == f"ALARM_OVERTRAVEL_{axis}"` |
| **Kinematic Computation Latency** | `≤ 0.1` | `ms/point` | Single-point forward and inverse RTCP transformations must execute in $\le 0.1\text{ ms}$ ($> 300\times$ faster than 30 Hz streaming tick), ensuring zero stutter during streaming. | `assert latency_ms <= 0.1` |



---

## 11. Feature E: Fault View & Exploded Diagnostics (--fault-view)

### 11.1 Diagnostic Architecture & Rule-Based Mapping

Feature E introduces an interactive 3D exploded view and visual diagnostic isolation engine for the Haas VF-2TR digital twin. When triggered via `--fault-view` or the UI diagnostic launcher, the digital twin correlates real-time physical telemetry, synthetic acoustic chatter detections, and AI anomaly classifications to identify the root subsystem at fault, smoothly transitions the camera to focus on the afflicted assembly, and translates obstructing machine components away along collision-free outward trajectories.

The diagnostic resolution engine (`simulator/fault_map.py`) executes a deterministic rule-based evaluation mapping telemetry and AI outputs into 12 structured CAD part groups:

1. **Hardware Alarms & Physical Collisions (Critical / Explode)**:
   - `COLLISION_RAPID_INTO_STOCK` / `COLLISION_FIXTURE_CRASH` $\rightarrow$ `spindle_tool` (`40T_Spindle_37-4212`, secondary `37-2091-DEF-4`), Severity: `critical`, Explode: `True`.
   - `ALARM_OVERTRAVEL_X` $\rightarrow$ `table` (`37-0281-DEF`), Severity: `critical`, Explode: `True`.
   - `ALARM_OVERTRAVEL_Y` $\rightarrow$ `saddle` (`37-0059-DEF`), Severity: `critical`, Explode: `True`.
   - `ALARM_OVERTRAVEL_Z` $\rightarrow$ `spindle_head` (`37-2091-DEF-4`), Severity: `critical`, Explode: `True`.
   - `ALARM_OVERTRAVEL_A` / `ALARM_OVERTRAVEL_C` $\rightarrow$ `trunnion` (`SM_RotaryBody`, `SM_Trunnion`, `SM_160mmPlatter`), Severity: `critical`, Explode: `True`.

2. **Tooling & Cutter Degradation**:
   - `TOOL_LIFE_EXCEEDED_ATC_REQ` ($VB \ge 0.35\text{ mm}$) $\rightarrow$ `spindle_tool`, Severity: `critical`, Explode: `True` (when halted).
   - `WARN_TOOL_WEAR_HIGH` ($VB \ge 0.25\text{ mm}$) $\rightarrow$ `spindle_tool`, Severity: `warning`, Explode: `False` (visual glow only).
   - `WARN_CHATTER_DETECTED` (Spectral chatter) $\rightarrow$ `spindle_tool`, Severity: `warning`, Explode: `False`.

3. **Subsystem AI Classifications & Thermal Drift**:
   - `AI_BEARING_FAULT` / Vibration $\ge 6.0\text{ mm/s}$ $\rightarrow$ `spindle_head` (`37-2091-DEF-4`), Severity: `critical` (if in `ALARM` state) / `warning`, Explode: `True` upon alarm stop.
   - `AI_COOLANT_FAULT` / Temperature $\ge 55.0^\circ\text{C}$ $\rightarrow$ `coolant_nozzle` (`HAAS-P-COOL`), Severity: `critical` / `warning`.
   - `WARN_THERMAL_DRIFT` $\rightarrow$ `spindle_head`, Severity: `warning`, Explode: `False`.

4. **Forced Fault Testing Presets (`--force-fault`)**:
   - `bearing`: `spindle_head` $\rightarrow$ Critical, Explode = True.
   - `worn_tool`: `spindle_tool` $\rightarrow$ Critical, Explode = True.
   - `coolant`: `coolant_nozzle` $\rightarrow$ Critical, Explode = True.
   - `collision`: `spindle_tool` $\rightarrow$ Critical, Explode = True.
   - `overtravel`: `table` $\rightarrow$ Critical, Explode = True.

---

### 11.2 Honesty Disclaimer: CAD Part-Group Level Highlighting vs. Sub-Component Physics

> [!IMPORTANT]
> **HONESTY & FIDELITY BOUNDARY**:
> In the official Haas CAD assembly (`Reference/CAD/VF-2TR_STEP__1_2023.STEP`) and imported Unreal Engine assets (`/Game/CNC_Components/`), internal sub-mechanisms—such as individual spindle ball bearings, angular contact bearing races, internal rotary labyrinth seals, and ballscrew recirculating nut assemblies—are not modeled as separate geometric meshes.
> 
> Furthermore, **no dedicated cutting tool or toolholder mesh** exists in the imported asset library. The cutting tool and holder are physically integrated into `40T_Spindle_37-4212` and `37-2091-DEF-4`.
> 
> Consequently, visual diagnostics, dynamic shader highlighting, and exploded disassembly operate strictly at the top-level **part-group level** (e.g., highlighting the entire spindle head or spindle nose rather than isolating an internal bearing ring). The digital twin clearly communicates this boundary in all diagnostic readouts and API payloads (`diagnostic_resolution: "part_group_level"`).

---

### 11.3 Explode Offsets, Directions, Spacing & Animation Easing

All exploded translation vectors ($\vec{d}_{\text{explode}}$) and distances are defined in `simulator/fault_offsets.json` in Unreal Engine machine local coordinates ($X$: lateral right/left, $Y$: vertical up, $Z$: front/back). Offsets are engineered to prevent inter-part bounding-box collisions during disassembly:

#### CAD Part-Group Exploded Disassembly Vectors

| Part Group Key | Associated CAD Meshes & Hierarchy Components | Exploded Direction Vector $[X, Y, Z]$ | Translation Distance ($\text{cm}$) | Target Focus Offset $[X, Y, Z]\ (\text{cm})$ | Primary Failure Modes Mapped |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `base_castings` | `VF2_01_Base` | $[0.0, 0.0, -1.0]$ | $35.0\text{ cm}$ | $[0.0, 150.0, 250.0]$ | Leveling pad shift, structural resonance |
| `saddle` | `37-0059-DEF` | $[0.0, 1.0, 0.0]$ | $45.0\text{ cm}$ | $[120.0, 140.0, 180.0]$ | Y-axis over-travel, ballscrew backlash |
| `table` | `37-0281-DEF` | $[0.0, 1.0, 0.0]$ | $70.0\text{ cm}$ | $[120.0, 120.0, 160.0]$ | X-axis over-travel, table crash |
| `trunnion` | `SM_RotaryBody`, `SM_Trunnion`, `SM_160mmPlatter` | $[0.0, 1.0, 0.15]$ | $95.0\text{ cm}$ | $[80.0, 100.0, 120.0]$ | A/C rotary over-travel, trunnion binding |
| `spindle_head` | `37-2091-DEF-4` | $[0.0, 0.0, 1.0]$ | $65.0\text{ cm}$ | $[70.0, 90.0, 110.0]$ | Z-axis over-travel, bearing fault, thermal drift |
| `spindle_tool` | `40T_Spindle_37-4212` | $[0.0, 0.25, 1.0]$ | $90.0\text{ cm}$ | $[50.0, 70.0, 90.0]$ | Flank wear, chatter, rapid tool collision |
| `coolant_nozzle` | `HAAS-P-COOL` | $[1.0, 0.2, 0.2]$ | $55.0\text{ cm}$ | $[40.0, 60.0, 70.0]$ | Coolant pump starvation, nozzle obstruction |
| `doors` | `37-0400-LEFT_DOOR`, `RIGHT_DOOR`, `SIDE_DOORS-main` | $[0.0, 1.0, 0.1]$ | $85.0\text{ cm}$ | $[0.0, 200.0, 150.0]$ | Door interlock fault, maintenance clearance |
| `main_enclosure` | `37-0400-DEF-main`, `AIR-CABIN_CLOSED`, rear electrical | $[0.0, -0.35, 1.0]$ | $80.0\text{ cm}$ | $[0.0, -220.0, 200.0]$ | Enclosure exhaust fault, electrical overheat |
| `pendant` | `Pendant_body`, `Pendant_storage` | $[1.0, 0.2, 0.0]$ | $75.0\text{ cm}$ | $[120.0, 120.0, 140.0]$ | E-stop switch fault, pendant communication |
| `tool_changer` | `37-3531-DEF`, `37-3531-ARM-DEF_001` | $[-1.0, 0.0, 0.1]$ | $75.0\text{ cm}$ | $[-120.0, 100.0, 150.0]$ | ATC arm binding, tool drop, carousel index |
| `chip_conveyor` | `CONV-HOLDER-VF-SM`, `CONV-SHELF-VF-SM` | $[-1.0, 0.25, -0.1]$ | $65.0\text{ cm}$ | $[-130.0, 110.0, 80.0]$ | Chip auger overload, conveyor blockage |

**Stationary Unmoved Anchors**: `Column_New` (`37-4938-DEF`), `37-2104-DEF` (umbrella carousel), and `37-3531-ARM-DEF` remain stationary at offset $[0.0, 0.0, 0.0]$ to preserve spatial context.

**Animation Kinematics**:
- Interpolation duration: $T_{\text{explode}} = 1.5\text{ s}$ using smooth sinusoidal ease-in/out interpolation:
  $$\alpha(t) = \frac{1 - \cos(\pi \cdot t / T)}{2}, \quad t \in [0, T]$$
- Target camera focus: Smooth $1.0\text{ s}$ blend (`VTBlend_EaseInOut`) targeting the bounding centroid of the afflicted part group.

---

### 11.4 Shader Parameter Modulation (Glow, Dimming, Emissive Pulse)

Visual diagnostic isolation relies on dynamic material instances (`MaterialInstanceDynamic`) applied across the CAD hierarchy:

1. **Afflicted Part Group (Glow & Pulse)**:
   - **Critical Fault**: `BaseColor` = $[0.95, 0.08, 0.05, 1.0]$ (Vibrant warning red). `EmissiveStrength` oscillates between $2.5$ and $8.0$ at $f_{\text{pulse}} = 2.0\text{ Hz}$ via:
     $$E(t) = E_{\min} + \frac{E_{\max} - E_{\min}}{2} \cdot \left(1 + \sin(2\pi \cdot f_{\text{pulse}} \cdot t)\right)$$
   - **Warning Condition**: `BaseColor` = $[1.0, 0.78, 0.05, 1.0]$ (Amber yellow). `EmissiveStrength` oscillates between $1.0$ and $3.5$ at $f_{\text{pulse}} = 1.0\text{ Hz}$.

2. **Unafflicted Machine Components (Contextual Dimming)**:
   - To emphasize the diagnostic focus without losing contextual orientation, unaffected assemblies are attenuated to $25\%$ scalar brightness (`dim_brightness = 0.25`) with zero emissive output ($E = 0.0$).

3. **Nominal State Restoration**:
   - Upon fault clearance or transition back to `IDLE`/`RUN`, all dynamic materials reset to machined steel `BaseColor` $[0.35, 0.37, 0.40, 1.0]$ and $E = 0.0$.

---

### 11.5 Quantitative Acceptance Tolerances for Phase 13 Verification (`--test-phase13`)

The automated Phase 13 verification suite (`--test-phase13`) validates that fault-to-part mappings, explode offset matrices, and diagnostic states meet the following quantitative criteria:

#### Phase 13 Fault View Acceptance Criteria

| Metric / Test Assertion | Acceptance Tolerance | Unit | Engineering Rationale / Benchmark Condition | Test Validation Method |
| :--- | :--- | :--- | :--- | :--- |
| **Forced Fault Mapping Identity** | `100%` (5 / 5 presets) | `%` | All 5 forced presets (`bearing`, `worn_tool`, `coolant`, `collision`, `overtravel`) must map to their exact primary CAD part group and trigger `explode=True`. | `assert result.part_group == expected_group and result.explode is True` |
| **Explode Vector Clearance** | $\ge 35.0$ | $\text{cm}$ | Every active part group must translate at least $35.0\text{ cm}$ outward from the machine origin, preventing bounding-box overlap during disassembly. | `assert grp['distance_cm'] >= 35.0` |
| **Stationary Anchor Invariance** | Exactly `0.0` | $\text{cm}$ | `Column_New` (`37-4938-DEF`) and stationary anchors must maintain an absolute exploded displacement of zero. | `assert anchor_offset == [0.0, 0.0, 0.0]` |
| **Explode Execution Guard** | `explode == False` on warnings | N/A | Warnings (`WARN_TOOL_WEAR_HIGH`, `WARN_CHATTER_DETECTED`, `WARN_THERMAL_DRIFT`) must emit visual glow and UI diagnostics while keeping mechanical components unexploded (`explode=False`). | `assert result.explode is False and result.severity == 'warning'` |
| **Diagnostic Resolution Latency** | $\le 0.05$ | $\text{ms}$ | Full fault-to-part mapping resolution must complete in $\le 50\ \mu\text{s}$, well within the 30 Hz streaming cycle. | `assert latency_ms <= 0.05` |
