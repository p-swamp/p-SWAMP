# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""msgspec ``Struct`` types derived from pydantic models, for fast decoding.

msgspec decodes JSON several times faster than pydantic, which matters for a hot
stream (the remote history's NDJSON). The pydantic model stays the one definition
of the shape; ``struct_type`` derives its msgspec twin from it, so the two cannot
drift apart::

    _Record = struct_type(RecordMessage)
    record = msgspec.json.decode(line, type=_Record)

A tagged union (a discriminated line, ``{"kind": "record", "msg": {...}}``) is one
derived struct per member, joined with ``|``::

    _Line = msgspec.json.Decoder(
        struct_type(RecordResponse, tag_field="kind") | struct_type(EndResponse, tag_field="kind")
    )

What carries over: field names (the validation alias is the wire name), types
(nested models become nested structs, in unions, lists and dicts), ``Literal``
types, and defaults. What does not: pydantic validators and constraints
(``ge``, ``min_length``, ``field_validator``), and ``extra="forbid"`` (msgspec
ignores unknown keys). A derived struct is for reading trusted-shape data fast, not
for validating it.

The core does not require msgspec: a project that imports this module declares it
(the core's ``[msgspec]`` extra).
"""

from __future__ import annotations

import types
import typing
from collections.abc import Collection
from typing import Any, Literal

import msgspec
from pydantic import BaseModel

__all__ = ["struct_type"]

_cache: dict[tuple, type[msgspec.Struct]] = {}


def struct_type(
    model: type[BaseModel],
    *,
    exclude: Collection[str] = (),
    tag_field: str | None = None,
) -> type[msgspec.Struct]:
    """The msgspec ``Struct`` twin of a pydantic model, made once per argument set.

    Args:
        model: The pydantic model.
        exclude: Names of this model's own fields to leave out, so that msgspec skips
            them while decoding. Nested models are always derived whole.
        tag_field: Make the struct a member of a tagged union on this field. The field
            must be a single-value ``Literal`` on the model; its value becomes the tag
            and the field is no longer a struct field.

    Returns:
        The struct type. It is a new class, not a subclass of ``model``.

    Raises:
        ValueError: ``tag_field`` is not a field of the model, or not a single-value ``Literal``.
    """
    key = (model, frozenset(exclude), tag_field)
    if key not in _cache:
        _cache[key] = _derive(model, frozenset(exclude), tag_field)
    return _cache[key]


def _derive(model: type[BaseModel], exclude: frozenset[str], tag_field: str | None) -> type[msgspec.Struct]:
    tag = None
    if tag_field is not None:
        tag = _tag_value(model, tag_field)
        exclude = exclude | {tag_field}
    fields = []
    for name, info in model.model_fields.items():
        if name in exclude:
            continue
        wire = info.validation_alias if isinstance(info.validation_alias, str) else info.alias
        kwargs: dict[str, Any] = {} if wire in (None, name) else {"name": wire}
        if info.default_factory is not None:
            kwargs["default_factory"] = info.default_factory
        elif not info.is_required():
            kwargs["default"] = info.default
        field = msgspec.field(**kwargs) if kwargs else msgspec.field()
        fields.append((name, _convert(info.annotation), field))
    return msgspec.defstruct(
        model.__name__,
        fields,
        kw_only=True,
        tag_field=tag_field,
        tag=tag,
    )


def _tag_value(model: type[BaseModel], tag_field: str) -> str | int:
    info = model.model_fields.get(tag_field)
    values = typing.get_args(info.annotation) if info is not None and typing.get_origin(info.annotation) is Literal else ()
    if len(values) != 1:
        raise ValueError(f"{model.__name__}.{tag_field} is not a single-value Literal, so it cannot tag a struct")
    return values[0]


def _convert(annotation: Any) -> Any:
    """The annotation with each pydantic model in it replaced by its struct."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return struct_type(annotation)
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is None or origin is Literal or not args:
        return annotation
    if origin is typing.Annotated:
        return _convert(args[0])
    converted = tuple(_convert(arg) for arg in args)
    if origin is typing.Union or origin is types.UnionType:
        return typing.Union[converted]
    return origin[converted]
