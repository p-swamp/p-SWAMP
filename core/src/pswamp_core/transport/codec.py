# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""How a transport turns a message into bytes and back: its JSON.

``encode(message)`` and ``decode(model, data)`` are ``model_dump_json`` and
``model_validate_json`` for every message but the ones registered as *fast*, which
go through msgspec: a ``PmuFrame`` of a hundred stations is 30 KB, 50 times a
second, and pydantic spends about 70 % of its time reading it back validating the
header's four lists of 700 strings, which the sender's own model has validated
already.

A fast message:

- **is encoded by msgspec** straight off the model's fields. A computed field
  (``PmuHeader.header_id``) is not written: whoever needs it computes it, as
  after any decode.
- **is decoded into the msgspec twin of its model** (``struct_type``), which
  checks the structure and the types, the literals included (a ``"v2"`` frame is
  refused), and then rebuilt as the model **without running its validators**
  (``model_construct``): the width of ``values`` against the header, the sign of
  ``data_rate`` and the like are the sender's to keep, as they are for a source's
  NDJSON, and a transport is not where they are checked again.
- is the same JSON in both directions as pydantic's, to the extent a consumer can
  read either: a reader that does not use msgspec reads what msgspec wrote.

- **reuses a header it has already decoded.** ``register(model, shared=("header",))`` names fields
  that repeat unchanged from message to message: the decoder keeps the field's raw JSON, and when
  the bytes are those of one it decoded before, the message gets that object, with nothing
  parsed, allocated or hashed again. A ``PmuFrame``'s 700-string layout is 60 % of its bytes and
  of its decoding. One object then serves many messages, as it does when a source or the
  enrichment keeps one header for a stream (nothing here changes a message in place:
  enrichment copies).

Every other message keeps pydantic's full validation on receipt (commands above
all, and a result's ``dict[str, Any]``). ``register`` makes a class fast, and
refuses one whose fields msgspec would not write as pydantic does. Without msgspec
installed (the core's ``[msgspec]`` extra) nothing is fast and every message takes
pydantic's way.
"""

from __future__ import annotations

import types
import typing
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

try:
    import msgspec
except ImportError:  # the extra is not installed: every message takes pydantic's way
    msgspec = None  # type: ignore[assignment]

if typing.TYPE_CHECKING:
    from pswamp_models.common import DataModel

__all__ = ["decode", "encode", "is_fast", "register"]

#: What msgspec writes and reads as pydantic does (floats, strings, UTC datetimes, ``null``).
_PLAIN = (str, int, float, bool, type(None), datetime)

#: How many distinct values of a shared field are kept (the layouts of the streams in flight).
_SHARED_KEPT = 64


@dataclass(frozen=True)
class _Plan:
    decoder: Any
    #: Field name -> (is a list, the model of what it holds), for each field that holds models.
    nested: dict[str, tuple[bool, type[BaseModel]]]
    #: Field name -> the model it holds, for the fields read raw and reused (``register(shared=)``).
    shared: dict[str, type[BaseModel]] = field(default_factory=dict)
    #: Field name -> raw JSON -> the model decoded from it, the oldest first out.
    seen: dict[str, dict[bytes, Any]] = field(default_factory=dict)


_registered: set[type] = set()
_plans: dict[type, _Plan] = {}


def register(model: type[BaseModel], *, shared: tuple[str, ...] = ()) -> None:
    """Make ``model`` a fast message (see the module docstring); ``shared`` names its required
    fields of one model each that repeat unchanged. Raises ``TypeError`` for a model with a field
    msgspec would not carry as pydantic does."""
    _plan_of(model, shared)
    _registered.add(model)


def is_fast(model: type) -> bool:
    return msgspec is not None and model in _registered


def encode(message: DataModel) -> bytes:
    """``message``'s JSON."""
    if type(message) in _registered and msgspec is not None:
        return _ENCODER.encode(message)
    return message.model_dump_json().encode()


def decode(model: type[DataModel], data: bytes) -> DataModel:
    """The ``model`` that ``data`` is the JSON of; any exception means it is not."""
    if model in _registered and msgspec is not None:
        plan = _plans[model]
        return _build(model, plan, plan.decoder.decode(data))
    return model.model_validate_json(data)


def _hook(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return {name: getattr(obj, name) for name in type(obj).model_fields}
    raise NotImplementedError(f"cannot encode {type(obj).__name__}")


_ENCODER = msgspec.json.Encoder(enc_hook=_hook) if msgspec is not None else None


def _build(model: type[BaseModel], plan: _Plan, decoded: Any) -> Any:
    values = {name: getattr(decoded, name) for name in decoded.__struct_fields__}
    for name, sub in plan.shared.items():
        raw = bytes(values[name])
        kept = plan.seen.setdefault(name, {})
        value = kept.get(raw)
        if value is None:
            sub_plan = _plans[sub]
            value = _build(sub, sub_plan, sub_plan.decoder.decode(raw))
            if len(kept) >= _SHARED_KEPT:
                del kept[next(iter(kept))]
            kept[raw] = value
        values[name] = value
    for name, (many, sub) in plan.nested.items():
        value = values[name]
        if value is None:
            continue
        sub_plan = _plans[sub]
        values[name] = [_build(sub, sub_plan, item) for item in value] if many else _build(sub, sub_plan, value)
    return model.model_construct(**values)


def _plan_of(model: type[BaseModel], shared: tuple[str, ...] = ()) -> _Plan | None:
    if msgspec is None:
        return None
    if model in _plans and (not shared or set(shared) == set(_plans[model].shared)):
        return _plans[model]
    from ..util.msgspec_models import struct_type

    nested: dict[str, tuple[bool, type[BaseModel]]] = {}
    shares: dict[str, type[BaseModel]] = {}
    for name, info in model.model_fields.items():
        found = _models_in(model, name, info.annotation)
        if found is None:
            if name in shared:
                raise TypeError(f"{model.__name__}.{name}: a shared field must hold a model")
            continue
        _plan_of(found[1])
        if name in shared:
            if found[0] or not info.is_required():
                raise TypeError(f"{model.__name__}.{name}: a shared field must be one required model")
            shares[name] = found[1]
        else:
            nested[name] = found
    missing = set(shared) - set(shares)
    if missing:
        raise TypeError(f"{model.__name__} has no field {', '.join(sorted(missing))} to share")
    struct = struct_type(model)
    if shares:
        struct = _with_raw(struct, set(shares))
    plan = _Plan(msgspec.json.Decoder(struct), nested, shares)
    _plans[model] = plan
    return plan


def _with_raw(struct: type, raw: set[str]) -> type:
    """``struct`` with the named fields left as raw JSON (``msgspec.Raw``)."""
    fields = []
    for info in msgspec.structs.fields(struct):
        kwargs: dict[str, Any] = {}
        if info.default is not msgspec.NODEFAULT:
            kwargs["default"] = info.default
        if info.default_factory is not msgspec.NODEFAULT:
            kwargs["default_factory"] = info.default_factory
        if info.encode_name != info.name:
            kwargs["name"] = info.encode_name
        fields.append((info.name, msgspec.Raw if info.name in raw else info.type, msgspec.field(**kwargs)))
    return msgspec.defstruct(struct.__name__, fields, kw_only=True)


def _models_in(model: type, field: str, annotation: Any) -> tuple[bool, type[BaseModel]] | None:
    """The model a field holds (or a list of them), ``None`` for a field of plain values; ``TypeError``
    for any shape msgspec would not carry as pydantic does."""
    where = f"{model.__name__}.{field}"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return False, annotation
    origin, args = typing.get_origin(annotation), typing.get_args(annotation)
    if annotation in _PLAIN:
        return None
    if origin is Literal:
        return None
    if origin is typing.Annotated:
        return _models_in(model, field, args[0])
    if origin in (typing.Union, types.UnionType):
        members = [arg for arg in args if arg is not type(None)]
        found = [_models_in(model, field, arg) for arg in members]
        models = [f for f in found if f is not None]
        if not models:
            return None
        if len(members) != 1:
            raise TypeError(f"{where}: a union holding a model is not carried by msgspec as pydantic does")
        return models[0]
    if origin is list and len(args) == 1:
        inner = _models_in(model, field, args[0])
        if inner is None:
            return None
        if inner[0]:
            raise TypeError(f"{where}: a list of lists of models is not carried by msgspec as pydantic does")
        return True, inner[1]
    raise TypeError(f"{where}: {annotation!r} is not carried by msgspec as pydantic does")


def _register_frames() -> None:
    from pswamp_models.pmu import PmuFrame

    register(PmuFrame, shared=("header",))


_register_frames()
