import asyncio
import inspect
import time


class Debounce:
    """#282 a click or submit handler that runs once per action, for buttons that must not fire twice (login, send).
    calls while the handler runs (an async one awaits) and calls within cooldown seconds after it finished are dropped:
    flet runs a sync handler on its event loop, so the clicks a slow one (login) held back arrive right after it ends.
    the event of the call is not handed on, the handler takes no arguments. an async handler gives an async Debounce,
    so flet awaits it"""

    COOLDOWN = 0.5    # seconds after the handler finished in which a call is dropped

    def __init__(self, handler, cooldown: float | None = None):
        self._handler = handler
        self._cooldown = self.COOLDOWN if cooldown is None else cooldown
        self._busy = False                  # the handler runs
        self._finished = float("-inf")      # time.monotonic() the handler last finished
        self._marked = inspect.iscoroutinefunction(handler) and hasattr(inspect, "markcoroutinefunction")   # python 3.12+
        if self._marked:
            inspect.markcoroutinefunction(self)     # flet awaits a coroutine function handler, else it calls it

    def is_blocked(self) -> bool:
        return self._busy or time.monotonic() - self._finished < self._cooldown

    def __call__(self, e=None):
        if inspect.iscoroutinefunction(self._handler):
            # unmarked (python < 3.12): flet calls it on its event loop without awaiting, so it runs as a task
            return self._run_async() if self._marked else asyncio.ensure_future(self._run_async())
        if self.is_blocked():
            return None
        self._busy = True
        try:
            return self._handler()
        finally:
            self._done()

    async def _run_async(self):
        if self.is_blocked():
            return None
        self._busy = True
        try:
            return await self._handler()
        finally:
            self._done()

    def _done(self):
        self._busy = False
        self._finished = time.monotonic()
