"""The Kafka topic catalogue: generate it, or check the committed copy is current.

One committed artifact, ``doc/kafka/catalogue.json``: every topic of every
pipeline file, the message on it, who produces and who consumes it, and each
message's schema and examples. ``pswamp_core.catalogue`` builds it; it is run
in the server's environment (``uv run --project app/server-python``), where
every module is installed, as ``pswamp modules list`` is, since this package
imports nothing from the workspace.

``pswamp api generate`` writes it along with the api contract, and ``pswamp
check`` compares a fresh copy with the committed one, line endings ignored
(``contract.stale_diff``).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from . import _ui
from ._paths import repo_root
from ._proc import require_tools, run, uv_server
from .contract import REGENERATE_HINT, normalise, read_text, stale_diff

CATALOGUE = Path("doc/kafka/catalogue.json")
PIPELINES = Path("pipelines")


def _write(out: Path) -> bool:
    root = repo_root()
    dump = uv_server("python", "-m", "pswamp_core.catalogue", "dump", str(out), "--pipelines", str(root / PIPELINES))
    if run(dump, cwd=root) != 0:
        _ui.error("building the Kafka topic catalogue failed (see the output above)")
        return False
    return True


def generate(check: bool = False) -> int:
    """Regenerate the catalogue in place, or (``check``) compare a fresh copy with it. Returns an exit code."""
    require_tools("uv", purpose="to generate the Kafka topic catalogue")
    root = repo_root()
    if not check:
        path = root / CATALOGUE
        before = normalise(read_text(path)) if path.is_file() else None
        if not _write(path):
            return 1
        if before == normalise(read_text(path)):
            _ui.console.print("No changes in the Kafka topic catalogue")
        elif before is None:
            _ui.console.print(f"Wrote the Kafka topic catalogue, {CATALOGUE.as_posix()}: commit it.")
        else:
            _ui.console.print("Updated the Kafka topic catalogue to match the code:")
            run(["git", "--no-pager", "diff", "--stat", "--", str(CATALOGUE)], cwd=root)
        return 0

    label = CATALOGUE.as_posix()
    with tempfile.TemporaryDirectory(prefix="pswamp-catalogue-") as tmp:
        fresh = Path(tmp) / "catalogue.json"
        if not _write(fresh):
            return 1
        committed = root / CATALOGUE
        if not committed.is_file():
            _ui.console.print(f"[red]  {label} is missing[/red]")
            diff: list[str] | None = []
        else:
            diff = stale_diff(committed, fresh, label)
    if diff is not None:
        if diff:
            _ui.console.print(f"[red]  {label} is out of date:[/red]")
            for line in diff:
                _ui.console.print(line, markup=False)
        _ui.console.print(f"\nThe Kafka topic catalogue does not match the code. {REGENERATE_HINT}")
        return 1
    _ui.info(f"{label} matches the code.")
    return 0
