"""Every command says what it acts on: the real grid, the simulation only, a replay or a module.

A reader of the topics has to tell an operation an operator would perform on a real grid
(open a breaker) from one that exists only to stage a scenario in the simulation (trip a
line, short-circuit a node). ``Command.acts_on`` says it, and the Kafka topic catalogue
shows it.
"""

from __future__ import annotations

import typing

import pytest
from test_models_examples import MESSAGES

from pswamp_models.common import ACTS_ON, ActsOn, Command
from pswamp_models.rtsim import DISTURBANCES, OPERATIONS, ResetSimulationCommand

COMMANDS = [cls for cls in MESSAGES if issubclass(cls, Command)]


def test_every_value_is_explained():
    assert set(ACTS_ON) == set(typing.get_args(ActsOn))


@pytest.mark.parametrize("cls", COMMANDS, ids=lambda cls: cls.__name__)
def test_a_command_says_what_it_acts_on(cls):
    assert cls.acts_on in ACTS_ON, f"{cls.__name__}: set acts_on to one of {', '.join(ACTS_ON)}"


def test_the_simulation_s_operations_act_on_the_grid_and_its_disturbances_on_the_simulation():
    assert {cls.acts_on for cls in OPERATIONS} == {"grid"}
    assert {cls.acts_on for cls in (*DISTURBANCES, ResetSimulationCommand)} == {"simulation"}
