# State server image, with the web client baked in: the first stage below builds
# app/client-web to static assets that the server stage serves at / alongside /ws
# (same process, port, and origin) — so one image and one Service serve both.
#
# --- web client build stage -------------------------------------------------
#
# Build the Vite/React/TS web client to plain static files. A pinned Node image
# runs `npm ci` + `vite build`, emitting /web/dist (index.html + favicon/icons +
# hashed files under assets/). Only that dist/ is copied into the final image —
# Node and node_modules never ship. Pinned to a digest for reproducible builds
# (the tag is kept as documentation); this is the multi-arch index digest, so
# arm64/amd64 both resolve. Resolved 2026-09-01 from tag 24-bookworm-slim.
FROM docker.io/library/node:24-bookworm-slim@sha256:ba849c60be29959425b8734d57b8b4b7d56f98edd9504c9af091d5281095a71e AS web-build
WORKDIR /web
# Copy only the manifests first so `npm ci` is cached and re-runs only when the
# lockfile changes, not on every source edit.
COPY app/client-web/package.json app/client-web/package-lock.json ./
RUN npm ci
# The git commit this image is built from, threaded in as a build arg and exposed
# to Vite as VITE_GIT_SHA so `vite build` inlines it into the bundle
# (import.meta.env.VITE_GIT_SHA). The footer shows it on deployed origins so a
# visitor can tell exactly which commit the frontend was built off. Declared
# *after* `npm ci` so a changing SHA doesn't bust that cached layer; the source
# COPY + build below re-run every commit anyway. Empty in a plain `docker build`
# with no --build-arg (compose/minikube dev) — fine, the footer only shows it off
# localhost. CI's build-container.yml passes github.sha, and a downstream
# deployment building its own image should pass `git rev-parse HEAD`.
ARG GIT_SHA=""
ENV VITE_GIT_SHA=$GIT_SHA
COPY app/client-web/ ./
RUN npm run build

# --- module manifests stage -------------------------------------------------
#
# Every module is its own workspace member (modules/<name>/, one project each),
# (analysis modules and sources alike). `uv export --locked` below
# needs every member's pyproject.toml (and the README.md it names) to validate
# the lock, but a COPY glob would flatten modules/*/pyproject.toml into one
# directory. So this stage copies the folder whole and deletes everything
# but each project's own manifest and README; the server stage copies the
# result. Its output only changes when a manifest does, so the dependency
# install below stays cached across source edits, and a new module needs no
# edit here. Same base image as the server stage (already pulled), for `find`.
FROM ghcr.io/astral-sh/uv:python3.15-trixie-slim@sha256:4293845b089f4edea0dec16e1293ca170c53525b22c159b5d01f851109dbf8c8 AS module-manifests
COPY modules/ /manifests/modules/
RUN find /manifests -maxdepth 2 -type f -delete     && find /manifests -mindepth 4 -type f -delete     && find /manifests -type f ! -name pyproject.toml ! -name README.md -delete     && find /manifests -type d -empty -delete

# --- extra modules stage ----------------------------------------------------
#
# Empty, and so nothing extra in an image built the ordinary way (CI, minikube,
# a deployment). It is a hook for trying a module developed OUTSIDE this repo in
# the full stack: a named build context of the same name replaces this stage
# (BuildKit's rule: a named context overrides a stage) and is installed below:
# one project (a folder with a pyproject.toml), or a folder of them.
# `uv run pswamp dev server --extra-modules PATH` passes one; by hand it is
#   docker build --build-context extra-modules=<project, or folder of projects> .
# That context's own .dockerignore applies (keep its .venv out of it).
FROM scratch AS extra-modules

# --- server stage -----------------------------------------------------------
#
# Base: Astral's official uv image (Python 3.15 on Debian 13 "trixie" slim).
# Pinned to a digest for reproducible builds — the readable tag is kept as
# documentation, but Docker enforces the @sha256. This is the multi-arch OCI
# index digest, so arm64/amd64 still resolve automatically.
# Resolved 2026-12-04 from tag python3.15-trixie-slim. To refresh:
#   curl -s "https://ghcr.io/token?scope=repository:astral-sh/uv:pull" | ...
#   curl -sI -H "Authorization: Bearer <token>" \
#     -H "Accept: application/vnd.oci.image.index.v1+json" \
#     https://ghcr.io/v2/astral-sh/uv/manifests/python3.15-trixie-slim
FROM ghcr.io/astral-sh/uv:python3.15-trixie-slim@sha256:4293845b089f4edea0dec16e1293ca170c53525b22c159b5d01f851109dbf8c8

# The image mirrors the *whole repo* at its real depth, not just the server dir
# flattened to /app.
#
# The repo root is a uv workspace (root pyproject.toml + the one uv.lock), with
# models/, core/, every modules/<name>/, tools/ and
# app/server-python/ as members, so the root manifest and
# lock land at ${REPO_DIR} and each member at its own path below it -- where
# `uv export --locked` expects to find them. The server also finds pipelines/
# relative to its own source (shared.py), so one layout serves a development
# machine and the image alike.
ARG REPO_DIR=/workspace/p-SWAMP
ARG SERVER_DIR=${REPO_DIR}/app/server-python

WORKDIR ${REPO_DIR}

# curl is used by the compose healthcheck to probe /healthz.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Dependency manifests first, on their own layers: the install below is then
# cached and re-runs only when a pyproject.toml/uv.lock actually changes, not on
# every source edit. Same trick as `npm ci` in the web-build stage above. The
# workspace root's manifest and its one lockfile first, then the server member's
# manifest.
COPY pyproject.toml uv.lock ./
COPY app/server-python/pyproject.toml ${SERVER_DIR}/

# The message models (models/), a workspace member: its manifest now, for
# resolving; its source further down.
COPY models/pyproject.toml models/README.md ${REPO_DIR}/models/

# The shared core (core/), the next member: same again.
COPY core/pyproject.toml core/README.md ${REPO_DIR}/core/

# The module projects (modules/<name>/): every manifest and README, from the
# stage above.
COPY --from=module-manifests /manifests/ ${REPO_DIR}/

# The repo CLI (tools/, pswamp-tools): manifest only, and never installed. It is
# a workspace member (and in the server's dev group), so `uv export --locked`
# needs its manifest to validate the lock; --no-dev keeps it out of the export.
COPY tools/pyproject.toml tools/README.md ${REPO_DIR}/tools/

# The manifests declare the direct dependencies; the workspace uv.lock pins the
# whole transitive closure resolved from them. --package pswamp-server exports
# what the server needs (and so, through it, what the models, core and modules need). Install system-wide at build time, so
# container startup needs no network and no runtime resolution.
#
# --locked asserts the lockfile exists and still matches pyproject.toml: change a
# dependency without re-running `uv lock`, or forget to COPY the lock, and the
# build fails loudly here instead of silently re-resolving to whatever the index
# serves today. --no-emit-workspace skips the workspace members themselves (the
# non-packaged server, and the models, core and modules, installed from their own layers
# below), and --no-dev keeps the linter out of the image. Hashes are kept (no --no-hashes),
# so uv verifies every artifact it installs; the lock carries wheel hashes for
# both amd64 and arm64, so this stays multi-arch.
RUN uv export --locked --package pswamp-server --no-emit-workspace --no-dev \
      -o /tmp/requirements.txt \
    && uv pip install --system -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Compose enables this build argument for local profiling. Ordinary CI and
# deployment builds leave it off, so py-spy is not part of the shipped image.
ARG PSWAMP_PROFILE=0
RUN if [ "${PSWAMP_PROFILE}" = "1" ]; then \
      uv export --locked --package pswamp-server --only-group profiling --no-emit-workspace \
        -o /tmp/profiling-requirements.txt \
      && uv pip install --system -r /tmp/profiling-requirements.txt \
      && rm /tmp/profiling-requirements.txt; \
    fi

# The message models, installed editable so compose watch can sync edits in. models/tests/ is kept out by .dockerignore.
COPY models/ ${REPO_DIR}/models/
RUN uv pip install --system --no-deps -e ${REPO_DIR}/models

# The shared core, installed the same way. core/tests/ is kept out by
# .dockerignore.
COPY core/ ${REPO_DIR}/core/
RUN uv pip install --system --no-deps -e ${REPO_DIR}/core

# The module projects, one per module (analysis modules and sources),
# installed the same way: every project found,
# so a new module needs no edit here. Each is a portion of the pswamp_modules
# namespace and depends on the core and the models only, so a worker imports
# them from any working directory. tests/ and examples/ are kept out by
# .dockerignore.
COPY modules/ ${REPO_DIR}/modules/
RUN uv pip install --system --no-deps       $(for manifest in ${REPO_DIR}/modules/*/pyproject.toml; do           printf -- '-e %s ' "$(dirname "$manifest")";         done)

# The pipeline files (pipelines/<app>.toml): data, read by the server at import
# (found from shared.py at the repo-mirrored path, or PSWAMP_PIPELINES_DIR) and
# by each worker, which runs from this folder and names them relative to it
# (PSWAMP_WORKER_PIPELINES=pmu-test-streamer.toml). The import check below
# loads them, so a missing or broken file fails the build.
COPY pipelines/ ${REPO_DIR}/pipelines/

# The grid the server loads by default: the repo's modified Nordic44, grids/nordic44,
# with its LICENSE and README. It is CC BY-NC-SA 4.0, not Apache-2.0, so the image
# says it carries both (the label below). PSWAMP_CIM_PATH replaces it with another
# folder, the sample grid in CI; set but empty, LazyCIM downloads Statnett's original.
# The other folders under grids/ are local ones, kept out by .dockerignore.
COPY grids/nordic44/ ${REPO_DIR}/grids/nordic44/
ENV PSWAMP_CIM_PATH=${REPO_DIR}/grids/nordic44
LABEL org.opencontainers.image.licenses="Apache-2.0 AND CC-BY-NC-SA-4.0"

# The extra modules (the stage above): empty unless a build context replaced it,
# and then the project at /workspace/extra-modules, or each one in a folder
# below it, installed editable there, where compose watch syncs edits to.
#
# Not from the lock, so outside its guarantees: --no-sources ignores the
# project's own [tool.uv.sources] (paths to a p-SWAMP checkout, which mean
# nothing here), so its pswamp-* requirements are met by what is installed
# above, and --constraint holds every package already installed at its version:
# an extra module may add third-party packages (fetched from the index, at build
# time) but never move one the image locked. One it cannot live with fails here,
# naming it.
COPY --from=extra-modules / /workspace/extra-modules/
RUN set -e; \
    projects=$(for manifest in /workspace/extra-modules/pyproject.toml /workspace/extra-modules/*/pyproject.toml; do \
        if [ -e "$manifest" ]; then printf -- '-e %s ' "$(dirname "$manifest")"; fi; \
    done); \
    if [ -n "$projects" ]; then \
        uv pip freeze --system --exclude-editable > /tmp/installed.txt \
        && uv pip install --system --no-sources --constraint /tmp/installed.txt $projects \
        && rm /tmp/installed.txt; \
    fi

# Server source last, so editing it doesn't invalidate the dependency layer
# above. The image mirrors the repo, so server.py and the app packages beside it
# land in <server dir>/src exactly as they sit in the working tree.
# Copying the directory rather than naming files means a new module — or a whole
# new app package — needs no Dockerfile edit.
COPY app/server-python/src/ ${SERVER_DIR}/src/

# Prove the dependency set is actually sufficient. Importing server.py pulls in
# every app package, and through them the whole p-SWAMP import graph this server
# touches -- so a missing dependency fails the build here rather than at runtime,
# in a container someone has already deployed. Importing is side-effect
# free: the server only binds a port under __main__.
RUN cd ${SERVER_DIR}/src && python -c "import server" && echo "import graph OK"

# Web client assets: the Vite build output from the web-build stage above,
# dropped where server.py mounts it — static/ beside the source, i.e.
# Path(__file__).parent / "static". Content-hashed filenames, so it's safe to
# cache hard.
COPY --from=web-build /web/dist ${SERVER_DIR}/src/static

# Run as a non-root user (k8s-friendly). /data/recordings is where the opt-in
# recorder keeps its files (ADR-018); it is empty and unused unless a volume is
# mounted there, and owned by `app` so that a fresh volume is writable.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/recordings && chown app /data/recordings
USER app

# Run from the source dir, so `server.py`, `server:app` (the form compose's
# uvicorn --reload override uses) and the app packages it imports (`import
# pmu_test_streamer`) resolve off the working directory with no PYTHONPATH or
# --app-dir plumbing. Deps were installed system-wide above, so nothing here depends on
# where in the filesystem this sits.
WORKDIR ${SERVER_DIR}/src

# 0.0.0.0 so the port is reachable outside the container; see server.py.
ENV HOST=0.0.0.0 \
    PORT=8000

# Number of remote worker processes the server should spawn for remote history.
ENV REMOTE_WORKERS=8

# Two malloc arenas, not glibc's default of 8 per CPU the container sees (the
# node's, whatever its limit). Every grid-monitor pipeline starts four threads,
# each new thread may take an arena, and memory freed in one is seldom returned:
# without this the server leaves ~12 MB behind per pipeline it builds and runs
# out of memory after ~60 new clients.
ENV MALLOC_ARENA_MAX=2

# One BLAS thread per process, not OpenBLAS's default of one per CPU the
# container sees. Every matrix here is small (the grid simulation's Nordic44 is
# a few hundred states), so the threads only ever wait, and OpenBLAS's waiting
# threads spin: the simulation's engine and controller processes and the server
# each held a thread per CPU spinning, and starved one another. Measured on
# Nordic44 in compose (7 CPUs): 10 frames/s with gaps of up to half a second and
# the server at 1059 % CPU; with this, 50.0 frames/s, every gap 20 ms, 98 % CPU.
ENV OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
EXPOSE 8000

# Plain python: deps are already installed, so the PEP 723 metadata is ignored
# and there's no uv resolution at start.
CMD ["python", "server.py"]
