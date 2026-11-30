import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.exceptions import TelegramAPIError
from aiogram.types import TelegramObject, Update, User


class ThrottlingMiddleware(BaseMiddleware):
    """Limit bursts per Telegram user across messages and callbacks."""

    def __init__(self, rate: float = 2.0, burst: int = 2, max_users: int = 20_000) -> None:
        self.rate = rate
        self.burst = burst
        self.max_users = max_users
        self.buckets: OrderedDict[int, tuple[float, float, float]] = OrderedDict()

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None or not isinstance(event, Update):
            return await handler(event, data)

        now = time.monotonic()
        tokens, previous, next_warning = self.buckets.pop(user.id, (self.burst, now, 0))
        tokens = min(self.burst, tokens + (now - previous) * self.rate)
        allowed = tokens >= 1
        callback = event.callback_query
        warn = not allowed and callback is not None and now >= next_warning
        self.buckets[user.id] = (tokens - allowed, now, now + 2 if warn else next_warning)
        if len(self.buckets) > self.max_users:
            self.buckets.popitem(last=False)

        if allowed:
            return await handler(event, data)
        if warn and callback is not None:
            try:
                await callback.answer("So‘rovlar juda tez yuborildi. Biroz kuting.")
            except TelegramAPIError:
                pass
        return UNHANDLED
