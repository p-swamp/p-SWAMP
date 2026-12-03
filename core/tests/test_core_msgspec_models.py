# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

from typing import Literal

import msgspec
import pytest
from pydantic import BaseModel, Field

from pswamp_core.util.msgspec_models import struct_type


class _Inner(BaseModel):
    value: float
    unit: Literal["a", "b"] | None = None


class _Outer(BaseModel):
    mrid: str = Field(validation_alias="mRID")
    items: list[_Inner]
    by_name: dict[str, _Inner] = Field(default_factory=dict)
    note: str = ""


class _Line(BaseModel):
    kind: Literal["outer"]
    msg: _Outer


class _Other(BaseModel):
    kind: Literal["other"]
    count: int


def test_nested_models_aliases_and_defaults():
    outer = struct_type(_Outer)
    decoded = msgspec.json.decode(b'{"mRID": "x", "items": [{"value": 1.5}], "extra": 1}', type=outer)
    assert decoded.mrid == "x"
    assert decoded.items[0].value == 1.5 and decoded.items[0].unit is None
    assert decoded.by_name == {} and decoded.note == ""
    assert struct_type(_Inner) is type(decoded.items[0])


def test_literals_are_checked():
    with pytest.raises(msgspec.ValidationError):
        msgspec.json.decode(b'{"value": 1, "unit": "c"}', type=struct_type(_Inner))


def test_tagged_union_and_exclude():
    decoder = msgspec.json.Decoder(
        struct_type(_Line, tag_field="kind", exclude=("msg",)) | struct_type(_Other, tag_field="kind")
    )
    assert decoder.decode(b'{"kind": "other", "count": 3}').count == 3
    assert not hasattr(decoder.decode(b'{"kind": "outer", "msg": {"ignored": 1}}'), "msg")


def test_tag_field_must_be_a_single_literal():
    with pytest.raises(ValueError):
        struct_type(_Inner, tag_field="unit")
    with pytest.raises(ValueError):
        struct_type(_Inner, tag_field="missing")
