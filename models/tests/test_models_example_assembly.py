"""How a message's example is assembled from its fields' (``pswamp_models.common.examples``)."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any, ClassVar, Literal

import pytest
from pydantic import BaseModel

from pswamp_models.common import (
    Command,
    DataModel,
    Field,
    MissingExample,
    ResultEnvelope,
    example_of,
    inferred_fields,
)


class _Point(BaseModel):
    x: float = Field(description="x", example=1.5)
    y: float = Field(description="y", example=-2.0)


class _Reading(DataModel):
    version: Literal["v1"] = "v1"
    kind: Literal["reading"]
    value: float = Field(description="The value.", example=49.98)
    samples: list[float] = Field(description="The samples.", example=[1.0, 2.0])
    note: str | None = Field(default=None, description="A note.")
    where: _Point = Field(description="Where.")
    path: list[_Point] = Field(description="Along.")


def test_example_takes_one_value_and_stores_it_as_pydantics_examples():
    assert _Reading.model_fields["samples"].examples == [[1.0, 2.0]]
    assert _Reading.model_fields["note"].examples is None


def test_example_and_examples_together_are_refused():
    with pytest.raises(TypeError):
        Field(example=1, examples=[1, 2])


def test_the_example_is_assembled_from_the_fields_in_its_wire_form():
    assert example_of(_Reading) == {
        "version": "v1",
        "mRID": None,
        "timestamp": "2026-03-14T09:26:53Z",
        "kind": "reading",
        "value": 49.98,
        "samples": [1.0, 2.0],
        "note": None,
        "where": {"x": 1.5, "y": -2.0},
        "path": [{"x": 1.5, "y": -2.0}],
    }


def test_the_class_overrides_what_only_makes_sense_in_context():
    class Overridden(_Reading):
        __example__: ClassVar[dict] = {"mRID": "live.rtsim", "note": "tripped", "where": {"y": 7.0}}

    example = example_of(Overridden)
    assert example["mRID"] == "live.rtsim"
    assert example["note"] == "tripped"
    assert example["where"] == {"x": 1.5, "y": 7.0}


def test_a_redefined_field_keeps_its_bases_example_unless_it_gives_one():
    class Redefined(_Reading):
        timestamp: datetime = Field(description="When it was read.")
        value: float = Field(description="Another value.", example=50.02)

    example = example_of(Redefined)
    assert example["timestamp"] == "2026-03-14T09:26:53Z"
    assert example["value"] == 50.02


def test_a_redefined_default_wins_over_the_bases_example():
    class Second(_Reading):
        version: Literal["v2"] = "v2"

    assert example_of(Second)["version"] == "v2"


def test_a_misspelt_override_is_refused():
    class Misspelt(_Reading):
        __example__: ClassVar[dict] = {"vlaue": 1.0}

    with pytest.raises(MissingExample, match="vlaue"):
        example_of(Misspelt)


class _Kind(enum.Enum):
    PMU = "pmu"
    SCADA = "scada"


def test_a_required_field_without_an_example_is_inferred_from_its_type():
    class Bare(DataModel):
        version: Literal["v1"] = "v1"
        n_stations: int = Field(description="Stations.")
        mean: float | None = Field(description="Mean.")
        name: str = Field(description="Name.")
        tripped: bool = Field(description="Tripped.")
        values: list[float] = Field(description="Values.")
        extra: dict[str, int] = Field(description="Extra.")
        kind: _Kind = Field(description="Kind.")
        level: Literal["low", "high"] = Field(description="Level.")
        at: datetime = Field(description="At.")
        id: uuid.UUID = Field(description="Id.")

    example = example_of(Bare)
    assert {key: example[key] for key in ("n_stations", "mean", "name", "tripped", "values", "extra")} == {
        "n_stations": 0,
        "mean": 0.0,
        "name": "",
        "tripped": False,
        "values": [],
        "extra": {},
    }
    assert (example["kind"], example["level"]) == ("pmu", "low")
    assert example["at"] == "2026-01-01T00:00:00Z"
    assert example["id"] == "00000000-0000-0000-0000-000000000000"
    assert inferred_fields(Bare) == [
        f"Bare.{name}"
        for name in ("n_stations", "mean", "name", "tripped", "values", "extra", "kind", "level", "at", "id")
    ]


def test_an_inferred_nested_field_is_named_by_its_path():
    class Inner(BaseModel):
        depth: int = Field(description="Depth.")

    class Outer(DataModel):
        version: Literal["v1"] = "v1"
        inner: Inner = Field(description="Inner.")

    assert example_of(Outer)["inner"] == {"depth": 0}
    assert inferred_fields(Outer) == ["Outer.inner.depth"]


def test_a_field_given_an_example_is_not_inferred():
    assert inferred_fields(_Reading) == []


def test_a_field_whose_type_says_nothing_is_named():
    class Opaque(DataModel):
        version: Literal["v1"] = "v1"
        payload: Any = Field(description="Anything.")

    with pytest.raises(MissingExample, match=r"Opaque\.payload has no example.*example="):
        example_of(Opaque)


def test_an_inferred_value_that_breaks_a_constraint_says_so():
    class Positive(DataModel):
        version: Literal["v1"] = "v1"
        rate: float = Field(description="Rate.", gt=0)

    with pytest.raises(MissingExample, match=r"Positive\.rate had no example"):
        example_of(Positive)


def test_an_invalid_example_is_refused():
    class Wrong(DataModel):
        version: Literal["v1"] = "v1"
        count: int = Field(description="Count.", example="many")

    with pytest.raises(MissingExample, match="not a valid Wrong"):
        example_of(Wrong)


def test_a_command_says_only_its_own_fields():
    class Bump(Command):
        by: int = Field(description="How much.", example=2)

    assert example_of(Bump) == {
        "version": "v1",
        "mRID": None,
        "timestamp": "2026-03-14T09:26:53Z",
        "request_id": "5d0c8a3f1e2b4c6d9a7e0f1b2c3d4e5f",
        "client_id": "4812937",
        "by": 2,
    }


def test_a_result_says_its_module_and_its_body():
    class Body(BaseModel):
        count: int = Field(description="Count.", example=3)

    class CountResult(ResultEnvelope[Body]):
        __example__: ClassVar[dict] = {"app": {"name": "counter"}}

    assert example_of(CountResult) == {
        "version": "v1",
        "mRID": None,
        "timestamp": "2026-03-14T09:26:53Z",
        "app": {"name": "counter", "uuid": "b1946ac92492d2347c6235b4d2611184"},
        "parameters": {},
        "request_id": None,
        "result": {"count": 3},
    }


def test_a_timestamp_example_is_a_utc_instant():
    assert isinstance(_Reading.model_validate(example_of(_Reading)).timestamp, datetime)
