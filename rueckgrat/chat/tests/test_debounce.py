import asyncio
import inspect

from rueckgrat_client.common import Debounce


def test_a_fast_second_click_is_dropped():
    calls = []
    once = Debounce(lambda: calls.append(1))
    once("click")
    once("click")
    assert calls == [1]


def test_a_click_after_the_cooldown_runs_again():
    calls = []
    once = Debounce(lambda: calls.append(1), cooldown=0)
    once()
    once()
    assert calls == [1, 1]


def test_a_failing_handler_does_not_block_for_good():
    def fail():
        raise RuntimeError("no hub")
    once = Debounce(fail, cooldown=0)
    for _ in range(2):
        try:
            once()
        except RuntimeError:
            pass
    assert not once.is_blocked()


def test_an_async_handler_runs_once_while_it_awaits():
    calls = []

    async def send():
        calls.append(1)
        await asyncio.sleep(0.01)

    once = Debounce(send, cooldown=0)
    assert inspect.iscoroutinefunction(once)       # flet awaits it
    assert not inspect.iscoroutinefunction(Debounce(lambda: None))

    async def clicks():
        await asyncio.gather(once(), once(), once())
    asyncio.run(clicks())
    assert calls == [1]
