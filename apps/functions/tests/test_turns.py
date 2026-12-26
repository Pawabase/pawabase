"""Who may start next, and that nobody is held up by a function that only waits."""

from __future__ import annotations

import asyncio
import time

import pytest

from functions.runtime.turns import Turns


async def test_no_more_start_than_there_are_processors_while_those_are_busy():
    turns = Turns(2, meter=lambda: time.monotonic() * 2)  # both always in use
    await turns.take()
    await turns.take()
    third = asyncio.create_task(turns.take())
    await asyncio.sleep(0.25)
    assert not third.done()
    turns.done()
    await asyncio.wait_for(third, 0.1)
    assert turns.running == 2


@pytest.mark.parametrize("meter", [lambda: 0.0, lambda: None])
async def test_a_function_that_only_waits_does_not_hold_the_next_one_up(meter):
    turns = Turns(1, meter=meter)
    await turns.take()
    await asyncio.wait_for(turns.take(), 1)
    assert turns.running == 2


async def test_a_call_that_gives_up_leaves_its_place_to_others():
    turns = Turns(1, meter=time.monotonic)
    await turns.take()
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(turns.take(), 0.05)
    turns.done()
    await asyncio.wait_for(turns.take(), 0.1)
    assert turns.running == 1
