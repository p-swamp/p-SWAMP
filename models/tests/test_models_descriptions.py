"""Every field of every message says what it is.

The descriptions are what a reader of the Kafka topic catalogue and of the api
contract gets for each field, so a field without one is undocumented on the
wire. Nested bodies (a result's ``result``, a frame's ``header``) count too.
``version`` is the exception: a message pins it again (``Literal["v2"]``), and
what it means is said once, for every message.
"""

from __future__ import annotations

import importlib
import pkgutil
import types
import typing

import pytest
from pydantic import BaseModel

import pswamp_models
from pswamp_models.common import DataModel


def _messages() -> list[type[DataModel]]:
    """Every message: a concrete ``DataModel`` subclass of ``pswamp_models``, not a base that
    others extend (``Command``) nor a generic parametrisation (``ResultEnvelope[FrameStats]``)."""
    for found in pkgutil.walk_packages(pswamp_models.__path__, "pswamp_models."):
        importlib.import_module(found.name)
    seen: set[type[DataModel]] = set()
    pending = [DataModel]
    while pending:
        for sub in pending.pop().__subclasses__():
            if sub not in seen and sub.__module__.startswith("pswamp_models."):
                seen.add(sub)
                pending.append(sub)
    generic = {cls for cls in seen if cls.__pydantic_generic_metadata__["origin"] is not None}
    concrete = seen - generic
    bases = {base for cls in concrete for base in cls.__mro__[1:]}
    return sorted((cls for cls in concrete if cls not in bases), key=lambda cls: cls.__name__)


MESSAGES = _messages()


def _models_in(annotation) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    if typing.get_origin(annotation) is not None or isinstance(annotation, types.UnionType):
        return [model for arg in typing.get_args(annotation) for model in _models_in(arg)]
    return []


def _undescribed(cls: type[BaseModel], seen: set[type[BaseModel]]) -> list[str]:
    if cls in seen:
        return []
    seen.add(cls)
    missing = []
    for name, field in cls.model_fields.items():
        if not field.description and name != "version":
            missing.append(f"{cls.__qualname__}.{name}")
        for model in _models_in(field.annotation):
            missing += _undescribed(model, seen)
    return missing


@pytest.mark.parametrize("cls", MESSAGES, ids=lambda cls: cls.__name__)
def test_every_field_of_a_message_has_a_description(cls):
    assert _undescribed(cls, set()) == []
