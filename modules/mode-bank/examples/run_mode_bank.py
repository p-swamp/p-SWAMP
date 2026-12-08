"""Run the n4sid and mode bank modules over a synthetic stream, with no server, as a host chains them.

    uv run --package pswamp-mode-bank --extra examples python modules/mode-bank/examples/run_mode_bank.py

Ten stations at 50 Hz and one mode, 0.6 Hz at 2 % damping, driven by weak ambient forcing all along
and strongly from 60 s to 90 s. Each frame goes to n4sid; the frame, and the estimate n4sid publishes
about once a second, go to the mode bank. The script prints what changes in the bank, and the
alarms: the mode is found, and its excitation raises an alarm that clears after it has died out.

n4sid is named by its entry point (``pswamp_core.scripts.module``), never imported: the extra
installs it.
"""

from datetime import datetime, timedelta, timezone

import numpy as np

from pswamp_core.scripts import module
from pswamp_models.common import AlarmEvent
from pswamp_models.mode_bank import ModeBankResult
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_modules.mode_bank import ModeBankModule

RATE, SECONDS, STATIONS = 50.0, 150, 10
FREQ, DAMPING = 0.6, 0.02

rng = np.random.default_rng(0)
dt = 1 / RATE
pole = np.exp((-DAMPING * 2 * np.pi * FREQ + 2j * np.pi * FREQ * np.sqrt(1 - DAMPING**2)) * dt)
shape = rng.uniform(0.5, 1, STATIONS) * np.exp(1j * rng.uniform(-np.pi, np.pi, STATIONS))
header = PmuHeader(
    station=[f"S{i}" for i in range(STATIONS)], channel=["f"] * STATIONS, measurement=["f"] * STATIONS,
    units=["Hz"] * STATIONS, data_rate=RATE,
)  # fmt: skip
t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
n4sid = module("n4sid")
bank = ModeBankModule()

z = 0j
for k in range(int(SECONDS * RATE)):
    t = k * dt
    forcing = 3e-3 if 60 <= t < 90 else 3e-4
    z = pole * z + forcing * (rng.standard_normal() + 1j * rng.standard_normal())
    f = 50 + np.real(z * shape) + 1e-4 * rng.standard_normal(STATIONS)
    frame = PmuFrame(mRID="example", timestamp=t0 + timedelta(seconds=t), header=header, values=f.tolist())
    for message in [frame, *n4sid.run(frame)]:
        for out in bank.run(message):
            if isinstance(out, AlarmEvent):
                print(f"{t:6.1f} s  alarm {out.type}: {out.message}")
            elif isinstance(out, ModeBankResult):
                for event in out.result.events:
                    mode = next((m for m in out.result.modes if m.id == event.mode_id), None)
                    about = f" {mode.frequency_hz:.2f} Hz, damping {100 * mode.damping:.1f} %" if mode else ""
                    print(f"{t:6.1f} s  mode {event.mode_id} {event.kind}{about}")
