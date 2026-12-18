# Data licensing

p-SWAMP's code is **Apache-2.0**. Some of the data it uses is not, and the
difference matters if you reuse it.

## The Nordic44 grid model

The live grid simulation and the CIM graph page use, by default, the
[Nordic44 test model](https://github.com/statnett/Nordic44) published by
Statnett. It comes in two versions:

- **p-SWAMP's modified copy**, in the repository at `grids/nordic44/`, with
  measurements, machine dynamics and a geographic layout added. Its
  [README](../../grids/nordic44/README.md) gives the attribution and lists every
  change made to the original. It is the grid p-SWAMP runs on unless
  `PSWAMP_CIM_PATH` says otherwise: in `uv run pswamp dev server`, in the
  container image, which carries it, and in Kubernetes. **An image built from
  this repository therefore holds CC BY-NC-SA 4.0 data** besides its Apache-2.0
  code, and says so in its `org.opencontainers.image.licenses` label.
- **Statnett's original.** p-SWAMP does not ship it:
  [LazyCIM](https://github.com/p-swamp/LazyCIM) downloads it on first use, into
  a cache on your machine. p-SWAMP runs on it when `PSWAMP_CIM_PATH` is set but
  empty, and a script asks for it as `open_grid("nordic44")`.

Both are under the same licence, not Apache-2.0:

!!! warning "CC BY-NC-SA 4.0"

    - **BY**: attribute it: *Nordic44 test model, Statnett SF*.
    - **NC**: non-commercial use only.
    - **SA**: derivatives must carry the same licence.

    Full terms: <https://creativecommons.org/licenses/by-nc-sa/4.0/>

For anything commercial, point p-SWAMP at a grid of your own
(`PSWAMP_CIM_PATH`, a folder of CGMES files), or at the small sample grid that
ships with p-SWAMP's core (`core/src/pswamp_core/cim/sample_grid/`), which is
part of the source.

## Recordings in the repository

One recording in the repository holds *simulated* data from a Nordic 44 test
system, produced with the TOPS power system simulator:
`modules/sample-replay/src/pswamp_modules/sample_replay/sample_data.txt`, the
three-second sample recording (with its copy in `live-synthetic`).

It is a simulation, not a measurement of a real grid. Figures on this site made
from it say so in their captions.

## The monitor's map

The monitor draws the grid where the grid model places it (its geographical
profile), so it shows whatever grid p-SWAMP was started on. Under it, when the
grid lies inside them, it draws the Nordic coastlines and borders from
`app/server-python/src/grid_monitor/data/nordic_outlines.json`: the outlines the
former desktop application's grid view drew, taken from the country shapefile it
shipped with.

## Map tiles

The CIM graph page draws its map with tiles from
[OpenStreetMap](https://www.openstreetmap.org/copyright). Map data ©
OpenStreetMap contributors, available under the Open Database Licence. The map
on that page and in its screenshot carries the attribution.
