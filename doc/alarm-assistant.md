# The alarm assistant (a demonstration)

When alarms come in on the grid monitor, a language model running **on your own machine** writes a
short explanation of the situation for the operator: what happened, where, how severe it is, and
what to check next. The text appears in the alarm's details as it is written, and its first sentence
in the alarm list. It is off unless you start it.

It is a demonstration, not an operator aid: the text is generated, it may be wrong, and the page
says so beside it.

## Start it

```
uv run pswamp dev server -f docker-compose.assistant.yml
uv run pswamp dev client
```

The overlay adds two services to the stack: Ollama, which serves the model, and `ollama-pull`,
which downloads the model once (about 2 GB for the default) into the `ollama-models` volume and
exits. Until that download is done, an alarm's Assistant box says the model is not available yet.
`docker compose -f docker-compose.yml -f docker-compose.assistant.yml down -v` deletes the volume.

To see it on the small sample grid, start the server with
`PSWAMP_CIM_PATH=/workspace/p-SWAMP/core/src/pswamp_core/cim/sample_grid`. Then, on the Grid page,
take out `Alpha-Gamma 400 kV line` and `Beta-Gamma 400 kV line`. About ten seconds later the
islanding alarm is raised and the assistant starts writing. Reset the grid afterwards.

## What it does

- **One explanation per situation.** Alarms raised within a few seconds of each other
  (`ASSISTANT_GROUP_S`, 5 s) are one situation: an island and the oscillations it excites, say.
  They share one explanation, written once. Situations are explained one at a time, in order.
- **It sees what a control room sees.** The model is given the alarms, each analysis module's
  status, the islands found by the islanding detection, the lines the line-outage detection
  measures at zero current, the poorly damped oscillation modes, and whether the measurements are
  streaming. It is never told what the simulation itself did ("line X tripped"): a real operator
  has no such list. "What it saw", under the explanation, shows exactly what it was given.
- **One question, no tools.** The facts are collected by the server and the model is asked once.
  A small model on a CPU is too slow and too unreliable for an agent that looks things up itself.

The code is `app/server-python/src/grid_monitor/assistant/` (server) and
`app/client-web/src/pages/grid-monitor/islanding/AssistantNote.tsx` (page).

## Settings

Set on the server (the overlay sets the first three):

| Variable | Default | What it is |
|---|---|---|
| `ASSISTANT_URL` | unset: off | Ollama's address. |
| `ASSISTANT_MODEL` | `qwen2.5:3b` | The model, as Ollama names it. |
| `ASSISTANT_THREADS` | Ollama's choice | CPU threads the model may use. |
| `ASSISTANT_GROUP_S` | `5` | Seconds an alarm waits for related ones. |
| `ASSISTANT_TIMEOUT_S` | `300` | Seconds one explanation may take. |

And in the shell, for the overlay: `ASSISTANT_MODEL`, `ASSISTANT_URL` (another Ollama), and
`ASSISTANT_CPUS` (2), the CPUs Ollama may
take. Keep that below your machine's count: the live grid simulation runs on the same CPUs, and
falls behind real time when it is starved.

## Choosing a model

On a CPU, a 3-billion-parameter model writes an explanation in 10 to 30 seconds. With a GPU, a
larger one is better and faster. Docker on Windows and macOS gives a container no GPU without extra
setup, so the simplest way to use one is to install Ollama on the machine itself and point the
server at it (the overlay's own Ollama then stays idle):

```
ollama pull qwen2.5:7b
ASSISTANT_URL=http://host.docker.internal:11434 ASSISTANT_MODEL=qwen2.5:7b uv run pswamp dev server -f docker-compose.assistant.yml
```

Under podman the host is `host.containers.internal`.

**Check a model's licence before you use it.** The default, `qwen2.5:3b`, is under the
[Qwen Research License](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE)
(non-commercial), unlike most of the Qwen2.5 sizes, which are Apache-2.0. The weights are
downloaded when the stack runs, and are never part of this repository or its image.
