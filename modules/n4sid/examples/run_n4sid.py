"""Run the N4SID module over a synthetic stream with two modes of known frequency and damping, with
no server.

    uv run python modules/n4sid/examples/run_n4sid.py

Ten stations at 50 Hz. Each mode is a damped oscillator driven by random forcing (ambient
excitation), seen at every station with a mode shape of its own. Once the 20 s window has filled,
the module prints the electromechanical modes it identifies every 5 s.
"""

from datetime import datetime, timedelta, timezone

import numpy as np

from pswamp_models.n4sid import ModeEstimationResult
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.n4sid import N4SIDModule

RATE, SECONDS, STATIONS = 50.0, 60, 10
MODES = [(0.45, 0.04), (1.1, 0.08)]  # (frequency [Hz], damping ratio)

rng = np.random.default_rng(0)
dt = 1 / RATE
poles = [np.exp((-d * 2 * np.pi * f + 1j * 2 * np.pi * f * np.sqrt(1 - d**2)) * dt) for f, d in MODES]
shapes = [rng.uniform(0.5, 1, STATIONS) * np.exp(1j * rng.uniform(-np.pi, np.pi, STATIONS)) for _ in MODES]

header = PmuHeader(
    station=[f"S{i}" for i in range(STATIONS)], channel=["f"] * STATIONS, measurement=["f"] * STATIONS,
    units=["Hz"] * STATIONS, data_rate=RATE,
)  # fmt: skip
t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
module = N4SIDModule(window_s=20, eval_freq=0.2)

print("True modes: " + ", ".join(f"{f:.2f} Hz {100 * d:.0f} %" for f, d in MODES))
z = np.zeros(len(MODES), dtype=complex)
for k in range(int(SECONDS * RATE)):
    z = np.array(poles) * z + 1e-3 * (rng.standard_normal(len(MODES)) + 1j * rng.standard_normal(len(MODES)))
    f = 50 + sum(np.real(z[m] * shapes[m]) for m in range(len(MODES))) + 1e-4 * rng.standard_normal(STATIONS)
    frame = PmuFrame(mRID="example", timestamp=t0 + timedelta(seconds=k * dt), header=header, values=f.tolist())
    for message in module.run(frame):
        if isinstance(message, ModeEstimationResult):  # the other output is an AlarmEvent
            modes = [m for m in message.result.modes if m.electromechanical and m.frequency_hz > 0]
            found = ", ".join(f"{m.frequency_hz:.2f} Hz {100 * m.damping:.1f} %" for m in modes)
            print(f"{k * dt:5.1f} s  {message.result.status:9}  {found}")
