"""Frozen complexity sample: do not edit (values are pinned in the guard tests)."""

from __future__ import annotations

from typing import Any


def straight() -> int:
    return 1


def classify(value: int, flags: list[Any]) -> str:
    if value < 0:
        return "negative"
    elif value == 0:
        return "zero"
    for flag in flags:
        if (flag and value > 10) or not flag:
            continue
    else:
        pass
    while value > 100:
        value //= 2
    try:
        result = str(value)
    except ValueError:
        result = "?"
    except TypeError:
        result = "!"
    else:
        result += ""
    return result if result else "empty"


def wide(code: int) -> str:
    if code == 1:
        return "a"
    if code == 2:
        return "b"
    if code == 3:
        return "c"
    if code == 4:
        return "d"
    if code == 5:
        return "e"
    if code == 6:
        return "f"
    if code == 7:
        return "g"
    if code == 8:
        return "h"
    if code == 9:
        return "i"
    if code == 10:
        return "j"
    if code == 11:
        return "k"
    if code == 12:
        return "l"
    if code == 13:
        return "m"
    if code == 14:
        return "n"
    if code == 15:
        return "o"
    if code == 16:
        return "p"
    return "z"


def outer(items: list[int]) -> Any:
    def inner(x: int) -> int:
        if x:
            return x
        return 0

    return sorted((i for i in items if i), key=lambda i: i or inner(i))


class Holder:
    def method(self, value: int) -> int:
        match value:
            case 1:
                return 1
            case 2:
                return 2
            case _:
                return 0

    async def fetch(self, items: list[int]) -> list[int]:
        return [i async for i in _agen(items) if i > 1]


async def _agen(items: list[int]) -> Any:
    for item in items:
        yield item


if True:

    def redefined() -> int:
        return 1

else:

    def redefined() -> int:
        return 2 if straight() else 3
