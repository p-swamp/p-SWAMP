"""Every message carries an example of its own, exactly as it travels.

A message's example is assembled from its fields' (``Field(example=...)``, and
``__example__`` for what only makes sense in context; see
``pswamp_models.common.examples``). It reaches the message's JSON Schema, the
Kafka topic catalogue and the web api contract.

A message whose example cannot be assembled fails here, with the field to give
an example to, which is what keeps the catalogue complete. A field with no
example of its own gets a placeholder inferred from its type; that passes, but
with a loud warning naming the field, since a placeholder tells a reader nothing
of what the field typically holds. An example is the wire
form, nulls included: validating it and serialising the result gives it back
unchanged, so a reader can take it as what a consumer receives.
"""

from __future__ import annotations

import json
import warnings

import pytest
from test_models_descriptions import MESSAGES

from pswamp_models.common import DataModel, MissingExample, example_of, inferred_fields


def test_the_messages_are_found():
    names = {cls.__name__ for cls in MESSAGES}
    assert {"PmuFrame", "SeekCommand", "ErrorEvent", "FrameStatsResult", "ScadaScan"} <= names
    assert not names & {"DataModel", "Command", "PlayerCommand", "ResultEnvelope"}


@pytest.mark.parametrize("cls", MESSAGES, ids=lambda cls: cls.__name__)
def test_a_message_has_an_example(cls):
    try:
        example_of(cls)
    except MissingExample as error:
        pytest.fail(f"{cls.__module__}.{cls.__name__}: {error}")


class InferredExample(UserWarning):
    """A message's example holds a placeholder inferred from a field's type."""


@pytest.mark.parametrize("cls", MESSAGES, ids=lambda cls: cls.__name__)
def test_an_example_is_written_not_inferred(cls):
    """Warns, does not fail: an inferred value keeps the catalogue whole, but says nothing."""
    inferred = inferred_fields(cls)
    if inferred:
        warnings.warn(
            InferredExample(
                f"\n\n  !!! {cls.__module__}.{cls.__name__}: the example of {', '.join(inferred)} was "
                "INFERRED from the type (0, \"\", [], ...).\n"
                "  An example is what an outside reader of the Kafka topic catalogue and the api "
                "contract learns a message from: it should be realistic, a typical value of the field "
                "(a frequency of 49.98, a station named 'Alpha_400'), not a placeholder.\n"
                '  Give each field one: Field(description="...", example=<a typical value>).\n'
            ),
            stacklevel=1,
        )


@pytest.mark.parametrize("cls", MESSAGES, ids=lambda cls: cls.__name__)
def test_an_example_is_the_wire_form(cls):
    example = example_of(cls)
    assert cls.model_validate(example).model_dump(mode="json") == example
    assert cls.model_validate_json(json.dumps(example)).model_dump(mode="json") == example


@pytest.mark.parametrize("cls", MESSAGES, ids=lambda cls: cls.__name__)
def test_an_example_reaches_the_json_schema(cls):
    assert cls.model_json_schema()["examples"] == [example_of(cls)]


def test_a_generic_base_gets_no_example():
    from pswamp_models.common import ResultEnvelope

    assert "examples" not in ResultEnvelope.model_json_schema()
    assert issubclass(ResultEnvelope, DataModel)
