# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""A message's example, assembled from its fields' examples.

Every message carries one example of itself, as it travels: it reaches the message's
JSON Schema, the Kafka topic catalogue and the web api contract. Nobody writes that
example whole. Each field says what a typical value of it is, beside its description::

    from ..common import Field

    class FrameStats(BaseModel):
        n_stations: int = Field(description="Stations with a frequency value.", example=4)
        values: list[float] = Field(description="One value per column.", example=[401.7, -3.42])

``example=`` takes the one value, as it would appear in the message (a list is a list:
no extra brackets). The message's example is then built from them by ``example_of``:

1. a value the class gives in ``__example__`` (a dict, field name → value), for what
   only makes sense in context: a frame's ``values`` must match its header's columns.
   For a field that is a model, a dict there replaces only the keys it names:
   ``__example__ = {"app": {"name": "line-outage"}}`` keeps the rest of ``app``'s example;
2. else the field's own ``example=``;
3. else, for a field with a default, that default (``None`` for most optional fields);
4. else, for a field a base class declares too (every message's ``timestamp``), the
   base's example;
5. else, for a field that is itself a model (or a list of one), that model's example;
6. else, for a ``Literal`` with one value, that value;
7. else a neutral value inferred from its type (``0``, ``0.0``, ``""``, ``False``, ``[]``,
   ``{}``, an enum's first member, a fixed instant...), which ``inferred_fields`` lists:
   it gives the example the right shape, not a typical value, so write one instead;
8. else (``Any``, a class of no known kind) it is missing, and ``MissingExample`` says
   which field and how to fix it.

The base classes give their fields' examples once (``DataModel.timestamp``,
``Command.request_id``, ``AppIdentity.name``...), so a message says only what is its own.

Nothing here runs when a message is built or validated: an example is metadata on its
field. It is assembled when a JSON Schema asks for it (``DataModel``'s ``json_schema_extra``),
which is when the catalogue and the api contract are generated, and in the models' tests.
"""

from __future__ import annotations

import datetime as dt
import enum
import types
import typing
import uuid
from typing import Annotated, Any, Literal

import pydantic
from pydantic import BaseModel
from pydantic_core import PydanticUndefined

__all__ = ["Field", "MissingExample", "example_of", "inferred_fields"]

_NO_EXAMPLE: Any = object()

# Neutral values of the plain types, for a field that gives no example (step 7). A fixed
# instant rather than now, so that a generated file does not change on every run.
_NEUTRAL: dict[type, Any] = {
    bool: False,  # before int: a bool is an int
    int: 0,
    float: 0.0,
    str: "",
    bytes: b"",
    dt.datetime: dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
    dt.date: dt.date(2026, 1, 1),
    dt.time: dt.time(0, 0),
    dt.timedelta: dt.timedelta(0),
    uuid.UUID: uuid.UUID(int=0),
}


def Field(*args: Any, example: Any = _NO_EXAMPLE, **kwargs: Any) -> Any:
    """``pydantic.Field``, plus ``example=``: one typical value of the field.

    Everything else is passed to ``pydantic.Field`` as it is (``description=``,
    ``default=``, ``default_factory=``, ``ge=``...). ``example=x`` is stored as pydantic's
    ``examples=[x]``, which also puts it in the field's JSON Schema.

    Editors and type checkers know ``pydantic.Field`` by name; through this wrapper they no
    longer see a field's default. Nothing in this repository type-checks Python, so only an
    editor's hints are affected.
    """
    if example is not _NO_EXAMPLE:
        if "examples" in kwargs:
            raise TypeError("give a Field either example= (one value) or examples= (several), not both")
        kwargs["examples"] = [example]
    return pydantic.Field(*args, **kwargs)


class MissingExample(ValueError):
    """A message's example cannot be assembled: a field has no example and no default."""


def _overrides(cls: type[BaseModel]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for klass in reversed(cls.__mro__):
        merged.update(klass.__dict__.get("__example__", {}))
    unknown = sorted(set(merged) - set(cls.model_fields))
    if unknown:
        raise MissingExample(
            f"{cls.__name__}.__example__ names {', '.join(unknown)}, which {cls.__name__} has no field "
            "of: check the spelling"
        )
    return merged


def _model_in(annotation: Any) -> tuple[type[BaseModel], bool] | None:
    """The model a field holds, and whether it is a list of them: ``X``, ``X | None``, ``list[X]``."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation, False
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin in (list, tuple) and args:
        found = _model_in(args[0])
        return (found[0], True) if found and not found[1] else None
    if origin is typing.Union or isinstance(annotation, types.UnionType):
        models = [found for arg in args if arg is not type(None) and (found := _model_in(arg))]
        return models[0] if len(models) == 1 else None
    return None


def _infer(annotation: Any) -> Any:
    """A neutral value of ``annotation``'s type, or ``_NO_EXAMPLE`` when it has none."""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is Annotated:
        return _infer(args[0])
    if origin is Literal:
        return args[0]
    if origin is typing.Union or isinstance(annotation, types.UnionType):
        for arg in args:
            if arg is not type(None) and (value := _infer(arg)) is not _NO_EXAMPLE:
                return value
        return None if type(None) in args else _NO_EXAMPLE
    if origin is tuple and args and args[-1] is not Ellipsis:
        items = [_infer(arg) for arg in args]  # a fixed-length tuple needs every item
        return _NO_EXAMPLE if _NO_EXAMPLE in items else items
    kind = origin or annotation
    if not isinstance(kind, type):
        return _NO_EXAMPLE
    if issubclass(kind, enum.Enum):
        return next(iter(kind), _NO_EXAMPLE)
    if issubclass(kind, (list, tuple, set, frozenset)):
        return []
    if issubclass(kind, dict):
        return {}
    for neutral_type, value in _NEUTRAL.items():
        if issubclass(kind, neutral_type):
            return value
    return _NO_EXAMPLE


def field_examples(cls: type[BaseModel], name: str) -> list[Any] | None:
    """The examples of ``cls``'s field ``name``: its own, else those of the nearest base that
    declares the field with some (a subclass that redefines ``timestamp`` keeps its example)."""
    for klass in cls.__mro__:
        fields = getattr(klass, "__pydantic_fields__", None)
        if fields and name in fields and fields[name].examples:
            return fields[name].examples
    return None


def _raw_example(cls: type[BaseModel], path: str, inferred: list[str] | None = None) -> dict[str, Any]:
    if inferred is None:
        inferred = []
    overrides = _overrides(cls)
    example: dict[str, Any] = {}
    for name, field in cls.model_fields.items():
        key = field.serialization_alias or field.alias or name
        nested = _model_in(field.annotation)
        if name in overrides:
            value = overrides[name]
            if isinstance(value, dict) and nested is not None and not nested[1]:
                # a partial override of a nested model: {"app": {"name": "line-outage"}}
                value = {**_raw_example(nested[0], f"{path}.{name}", inferred), **value}
            example[key] = value
        elif field.examples:
            example[key] = field.examples[0]
        elif field.default is not PydanticUndefined:
            continue  # validation fills it in, so the example shows the default
        elif (examples := field_examples(cls, name)) is not None:
            example[key] = examples[0]
        elif nested is not None:
            model, many = nested
            value = _raw_example(model, f"{path}.{name}", inferred)
            example[key] = [value] if many else value
        elif typing.get_origin(field.annotation) is Literal and len(typing.get_args(field.annotation)) == 1:
            example[key] = typing.get_args(field.annotation)[0]
        elif (value := _infer(field.annotation)) is not _NO_EXAMPLE:
            example[key] = value
            inferred.append(f"{path}.{name}")
        else:
            raise MissingExample(
                f"{path}.{name} has no example: give its Field one, as in "
                f'{name}: ... = Field(description="...", example=<a typical value>)'
            )
    return example


def example_of(cls: type[BaseModel]) -> dict[str, Any]:
    """``cls``'s example, in its wire form: what a consumer of the message receives.

    Assembled from its fields' examples (see the module docstring), then validated and
    serialised, so it is exactly what ``model_dump(mode="json")`` gives, nulls included.

    Raises:
        MissingExample: a field has no example to give, naming it and saying how to add one.
    """
    inferred: list[str] = []
    raw = _raw_example(cls, cls.__name__, inferred)
    try:
        return cls.model_validate(raw).model_dump(mode="json")
    except pydantic.ValidationError as error:
        hint = (
            f"\n{', '.join(inferred)} had no example, and the value inferred from the type may not "
            "satisfy the field's constraints: give it one"
            if inferred
            else ""
        )
        raise MissingExample(f"{cls.__name__}'s example is not a valid {cls.__name__}:\n{error}{hint}") from error


def inferred_fields(cls: type[BaseModel]) -> list[str]:
    """The fields of ``cls``'s example whose value was inferred from their type (step 7 of
    the module docstring), as ``Message.field.subfield`` paths: each gives no example of its
    own, so the example has a neutral placeholder there where a reader wants a typical value.

    Raises:
        MissingExample: a field has no example to give, not even an inferred one.
    """
    inferred: list[str] = []
    _raw_example(cls, cls.__name__, inferred)
    return inferred


def put_example(schema: dict[str, Any], cls: type[BaseModel]) -> None:
    """``json_schema_extra`` of every message: its JSON Schema carries its example.

    A generic base (``ResultEnvelope``) or its parametrisation (``ResultEnvelope[T]``) is
    not a message, and gets none.
    """
    meta = getattr(cls, "__pydantic_generic_metadata__", None)
    if meta and (meta["parameters"] or meta["origin"] is not None):
        return
    schema["examples"] = [example_of(cls)]
