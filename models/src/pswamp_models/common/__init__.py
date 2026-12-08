# SPDX-License-Identifier: Apache-2.0
# Copyright Contributors to the p-SWAMP Project.

"""The bases every message builds on, and the pipeline's own messages.

- ``DataModel``: the base of every message (version, topic, UTC timestamp).
- ``Command``: the base of every upstream action.
- ``ResultEnvelope`` and ``AppIdentity``: what a module publishes.
- ``ErrorEvent``: something in a pipeline failed.
- ``AlarmEvent`` and ``AppStatus``: a module's alarms, and the status behind them;
  ``AlarmAction``: what an operator did with one.
- ``PipelineClosed``: a run stopped.
- ``Field``: pydantic's, plus ``example=``; ``example_of`` assembles a message's example
  from its fields' (``examples.py``).
"""

from .alarms import AlarmAction, AlarmActionType, AlarmEvent, AppStatus
from .command import ACTS_ON, ActsOn, Command
from .control import ModuleStarted, PipelineClosed
from .data_model import DataModel, sent_at, stamp_sent_at, topic_from_name
from .errors import ErrorEvent
from .examples import Field, MissingExample, example_of, inferred_fields
from .recordable import recordable_models
from .results import AppIdentity, ResultEnvelope

__all__ = [
    "ACTS_ON",
    "ActsOn",
    "AlarmAction",
    "AlarmActionType",
    "AlarmEvent",
    "AppStatus",
    "AppIdentity",
    "Command",
    "DataModel",
    "ErrorEvent",
    "Field",
    "MissingExample",
    "ModuleStarted",
    "PipelineClosed",
    "ResultEnvelope",
    "example_of",
    "inferred_fields",
    "recordable_models",
    "sent_at",
    "stamp_sent_at",
    "topic_from_name",
]
