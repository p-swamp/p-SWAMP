"""The transports' codec: msgspec for a ``PmuFrame``, pydantic for the rest."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel

from pswamp_core.transport import codec
from pswamp_models.common import DataModel
from pswamp_models.pmu import PmuFrame, PmuHeader
from pswamp_models.player import SeekCommand, SpeedCommand

pytest.importorskip("msgspec")

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def frame(i=0, stations=("A", "B"), **header) -> PmuFrame:
    columns = [(s, m) for s in stations for m in ("f", "P")]
    layout = PmuHeader(
        station=[s for s, _ in columns], channel=[m for _, m in columns], measurement=[m for _, m in columns],
        units=["Hz" if m == "f" else "MW" for _, m in columns], data_rate=50.0, **header,
    )
    return PmuFrame(
        timestamp=T0 + timedelta(milliseconds=20 * i), mRID="s", header=layout,
        values=[50.0 + i if n % 3 else math.nan for n in range(len(columns))],
    )


def test_a_frame_reads_back_equal_to_what_pydantic_reads_from_its_json():
    sent = frame(3, cimReferenceId="grid", analog=["a1", None, "a3", "a4"])

    got = codec.decode(PmuFrame, codec.encode(sent))

    assert got == PmuFrame.model_validate_json(sent.model_dump_json())
    assert got.header.cimReferenceId == "grid" and got.header.header_id == sent.header.header_id
    assert got.values[0] is None  # NaN is null on the wire
    assert PmuFrame.model_validate_json(codec.encode(sent)) == got  # and a reader without msgspec reads it


def test_a_layout_seen_before_is_the_same_object_and_a_changed_one_is_a_new_object():
    first, again = (codec.decode(PmuFrame, codec.encode(frame(i))) for i in (0, 1))
    other = codec.decode(PmuFrame, codec.encode(frame(2, stations=("A", "B", "C"))))

    assert again.header is first.header and again.values != first.values
    assert other.header is not first.header and other.header.n_columns == 6


def test_a_frame_that_is_not_one_is_refused():
    good = codec.encode(frame())
    for bad in (good.replace(b'"v1"', b'"v2"'), good[:-3], good.replace(b'"values"', b'"vals"'), b"{}"):
        with pytest.raises(Exception):
            codec.decode(PmuFrame, bad)


def test_every_other_message_keeps_pydantic_s_validation():
    assert not codec.is_fast(SpeedCommand) and not codec.is_fast(SeekCommand)
    wire = SpeedCommand(speed=2.0).model_dump_json().replace("2.0", "-1.0").encode()
    assert codec.decode(SpeedCommand, codec.encode(SpeedCommand(speed=2.0))).speed == 2.0
    with pytest.raises(ValueError):
        codec.decode(SpeedCommand, wire)


def test_a_model_msgspec_would_not_carry_as_pydantic_does_cannot_be_registered():
    class Holds(BaseModel):
        value: int

    class Odd(DataModel):
        version: str = "v1"
        raw: bytes
        inner: Holds

    class Several(DataModel):
        version: str = "v1"
        inner: Holds | Odd

    for model in (Odd, Several):
        with pytest.raises(TypeError):
            codec.register(model)
    assert not codec.is_fast(Odd)


def test_without_msgspec_every_message_takes_pydantic_s_way(monkeypatch):
    monkeypatch.setattr(codec, "msgspec", None)
    sent = frame(1)

    assert not codec.is_fast(PmuFrame)
    assert codec.encode(sent) == sent.model_dump_json().encode()
    assert codec.decode(PmuFrame, codec.encode(sent)) == PmuFrame.model_validate_json(sent.model_dump_json())
