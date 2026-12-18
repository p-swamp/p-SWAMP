"""``pswamp api``: the published api contract (was scripts/generate-api-contract.sh)."""

from __future__ import annotations

import typer

from .. import catalogue, contract

app = typer.Typer(
    help=(
        "The published contracts: the web api's, doc/api/openapi.json and the TypeScript the web "
        "client reads it through (app/client-web/src/api/schema.ts), and the Kafka topic "
        "catalogue, doc/kafka/catalogue.json. All are generated from the code and committed; "
        "regenerate them after changing an endpoint, a socket message, a message model, a "
        "module's inputs or outputs, or a pipeline file."
    ),
    no_args_is_help=True,
)


@app.command()
def generate(
    check: bool = typer.Option(
        False,
        "--check",
        help="Read-only: generate into a temp dir and fail (exit 1, with a diff) if any committed "
        "file is stale. Line endings are ignored, so a CRLF checkout (core.autocrlf) is not stale.",
    ),
) -> None:
    """Regenerate doc/api/openapi.json, app/client-web/src/api/schema.ts and doc/kafka/catalogue.json.

    Runs app/server-python/tools/dump_openapi.py in the server's environment
    (it imports the FastAPI app but starts no server and binds no port), then
    openapi-typescript (the web client's pinned devDependency; `npm ci` first if
    it is missing), then `python -m pswamp_core.catalogue dump` over pipelines/
    (it reads the pipeline files and the installed modules, and connects to
    nothing). Commit the files with the change.
    """
    api = contract.generate(check=check)
    kafka = catalogue.generate(check=check)
    raise typer.Exit(api or kafka)
