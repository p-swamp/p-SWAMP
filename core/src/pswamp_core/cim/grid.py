# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The grid as it is loaded: every CGMES profile in a named graph of its own.

``stage`` reads the grid (the CGMES ``*_<PROFILE>.xml`` files of a folder, or
Nordic44, which LazyCIM downloads on first use; both it and the modified copy in the
repository's ``grids/nordic44``, the image's default, are CC BY-NC-SA 4.0) and the CGMES
vocabularies, then completes it in a private, in-process
copy, before any store sees it:

- every synchronous machine without dynamics gets those of the nearest Nordic44
  machine (``add_nordic44_dynamics``), in ``cgmes:model:DY``;
- a grid whose Operation profile has no PMU or SCADA measurements gets them
  (``measurements.add_measurements``), in ``cgmes:model:OP``, which is where CGMES
  keeps measurements; one that has them keeps its own, and nothing is added.

Then, when the settings name a **case** (``PSWAMP_CIM_CASE``: a Python file with
``apply(repo)``), it runs on the completed copy and its edits are kept: each changed
value in the profile that held it, anything new in the profile that already holds
that attribute or that object. One folder then serves many variants of a grid
(controllers tuned, a PSS switched off) without a copy of it for each. A case is
code run as the grid loads: it is the operator's, as the folder is.

Data graphs are ``cgmes:model:<KW>`` and vocabularies ``cgmes:schema:<KW>``, the
convention LazyCIM reads (``graphs="discover"``). The result is what a store is
filled with and what a reset puts back.
"""

from __future__ import annotations

import functools
import importlib.util
import threading
from dataclasses import dataclass
from pathlib import Path

from lazycim import CIMRepository, InMemoryGraphBackend
from lazycim.demo import CIM100, CorpusUnavailable, add_nordic44_dynamics, cgmes_profile_files, nordic44_files
from lazycim.export import vocabulary_source
from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from ..log import get_logger
from .measurements import add_measurements, has_measurements
from .settings import CimSettings

__all__ = ["NAMESPACE_ALIASES", "SAMPLE_GRID", "Grid", "model_graph", "schema_graph", "stage"]

logger = get_logger("pswamp_core.cim")

#: A small CGMES grid shipped with the core (Apache-2.0), for tests and for hosts with no
#: network: three substations, three lines, a bus coupler, a transformer, two generators, two loads.
SAMPLE_GRID = Path(__file__).parent / "sample_grid"

#: Nordic44's data says CIM100-EuropeanExtension where the CGMES vocabularies say CIM100-European.
NAMESPACE_ALIASES = {
    "http://iec.ch/TC57/CIM100-EuropeanExtension/1/0#": "http://iec.ch/TC57/CIM100-European#",
    "https://cim.ucaiug.io/ns#": "http://iec.ch/TC57/CIM100#",
}

_FULL_MODEL = URIRef("http://iec.ch/TC57/61970-552/ModelDescription/1#FullModel")


def model_graph(keyword: str) -> str:
    return f"cgmes:model:{keyword}"


def schema_graph(keyword: str) -> str:
    return f"cgmes:schema:{keyword}"


@dataclass(frozen=True)
class Grid:
    """The grid as loaded. Treat the graphs as read-only: a store copies them."""

    #: Graph name (``cgmes:model:EQ``, ``cgmes:schema:EQ``...) to its triples.
    graphs: dict[str, Graph]
    #: The EQ model's id (its ``md:FullModel``): what a PMU frame's ``cimReferenceId`` says.
    model_id: str
    #: Whether the vocabularies are in it: without them nothing can be created or edited.
    writable: bool

    def triples(self) -> int:
        return sum(len(graph) for graph in self.graphs.values())


_LOCK = threading.Lock()


def stage(settings: CimSettings | None = None) -> Grid:
    """The grid ``settings`` names, staged (see the module). Parsed once per process and folder.

    Raises ``RuntimeError`` saying what to do when the grid cannot be had."""
    settings = settings or CimSettings.from_env()
    with _LOCK:
        return _stage(settings.cim_path, settings.cim_case)


@functools.cache
def _stage(folder: Path | None, case: Path | None = None) -> Grid:
    if folder is None:
        try:
            files = nordic44_files()
        except CorpusUnavailable as error:
            raise RuntimeError(
                f"{error}. Nordic44 is downloaded on first use: set PSWAMP_CIM_PATH to a folder of CGMES "
                "files, or fill LazyCIM's cache while online (python -m lazycim.demo)."
            ) from error
    else:
        files = sorted(folder.glob("*.xml")) if folder.is_dir() else []
        if not files:
            raise RuntimeError(f"{folder} is not a folder of CGMES *_<PROFILE>.xml files")

    graphs: dict[str, Graph] = {}
    for file in files:
        keyword = file.stem.rsplit("_", 1)[-1].upper()
        # LazyCIM's loader parses under one base URI, so the profiles' fragments name the same objects.
        graphs.setdefault(model_graph(keyword), Graph()).__iadd__(InMemoryGraphBackend(file.name).load(file, format="xml").graph)
    model_id = _model_id(graphs.get(model_graph("EQ")), folder)

    try:
        vocabularies = cgmes_profile_files(dynamics=True)
    except CorpusUnavailable as error:
        if case is not None:
            raise RuntimeError(f"the case {case} cannot be applied: the CGMES vocabularies are not available ({error})") from error
        logger.warning("the CGMES vocabularies are not available (%s): the graph is read-only, with no measurements added", error)
        return Grid(graphs, model_id, writable=False)
    for file in vocabularies:
        graphs[schema_graph(str(vocabulary_source(file).keyword))] = Graph().parse(file, format="xml")

    merged = InMemoryGraphBackend("stage")
    for graph in graphs.values():
        merged.graph.__iadd__(graph)
    repo = CIMRepository(merged, default_namespace=CIM100, namespace_aliases=NAMESPACE_ALIASES)
    _complete(merged.graph, graphs, model_graph("DY"), lambda: add_nordic44_dynamics(repo), "machines given dynamics")
    _complete(merged.graph, graphs, model_graph("OP"), lambda: _measurements(repo), "PMU and SCADA measurements added")
    if case is not None:
        _apply_case(case, repo, merged.graph, graphs)
    return Grid(graphs, model_id, writable=True)


def _measurements(repo: CIMRepository) -> int:
    if has_measurements(repo):
        return 0  # the grid brings its own: they are used as they are
    added = add_measurements(repo)
    repo.commit()
    return added


def _complete(merged: Graph, graphs: dict[str, Graph], name: str, step, what: str) -> None:
    """Run ``step`` (it creates objects and commits) and file what it created under ``name``."""
    before = set(merged)
    count = step()
    created = graphs.setdefault(name, Graph())
    for triple in set(merged) - before:
        created.add(triple)
    logger.info("%d %s", count, what)


def _apply_case(case: Path, repo: CIMRepository, merged: Graph, graphs: dict[str, Graph]) -> None:
    """Run the case at ``case`` on ``repo`` (over ``merged``) and file its edits in ``graphs``.

    Raises ``RuntimeError`` when the file cannot be run as a case, and when it changed nothing: a
    query of a misspelt class matches nothing, and a case that silently does nothing is worse
    than one that fails."""
    if not case.is_file():
        raise RuntimeError(f"the case {case} is not a file")
    spec = importlib.util.spec_from_file_location(f"pswamp_cim_case_{case.stem}", case)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    apply = getattr(module, "apply", None)
    if not callable(apply):
        raise RuntimeError(f"the case {case} has no apply(repo)")

    before = set(merged)
    apply(repo)
    repo.commit()
    after = set(merged)
    removed, added = before - after, after - before
    if not removed and not added:
        raise RuntimeError(f"the case {case} changed nothing in the grid")

    models = {name: graph for name, graph in graphs.items() if name.startswith("cgmes:model:")}
    held: dict[tuple, str] = {}  # (subject, predicate) -> the profile its old value was in
    for name, graph in models.items():
        for triple in removed & set(graph):
            graph.remove(triple)
            held[triple[:2]] = name

    def holding(pattern: tuple) -> str | None:
        return next((name for name, graph in models.items() if pattern in graph), None)

    # A value where its old one was; else where that attribute already is; else where its object is.
    # A new object's type goes where its attributes went.
    placed: dict = {}
    types = []
    for triple in added:
        subject, predicate, _ = triple
        if predicate == RDF.type:
            types.append(triple)
            continue
        name = held.get((subject, predicate)) or holding((None, predicate, None)) or holding((subject, None, None))
        if name is None:
            raise RuntimeError(f"the case {case} set {predicate}, which no profile of the grid holds")
        models[name].add(triple)
        placed.setdefault(subject, name)
    for triple in types:
        name = held.get(triple[:2]) or placed.get(triple[0]) or holding((triple[0], None, None))
        if name is None:
            raise RuntimeError(f"the case {case} created {triple[0]} with no attribute to tell its profile")
        models[name].add(triple)
    logger.info("case %s: %d values removed, %d added", case.name, len(removed), len(added))


def _model_id(eq: Graph | None, folder: Path | None) -> str:
    subject = next(iter(sorted(eq.subjects(RDF.type, _FULL_MODEL))), None) if eq is not None else None
    if subject is None:
        return folder.name if folder is not None else "nordic44"
    text = str(subject)
    return text.removeprefix("urn:uuid:")
