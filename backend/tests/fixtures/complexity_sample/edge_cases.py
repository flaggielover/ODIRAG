"""Frozen constructs where the guard deliberately counts more than radon 6.0.1."""

from __future__ import annotations


def assert_bool(a: bool, b: bool) -> None:
    assert a and b


def except_star() -> None:
    try:
        pass
    except* ValueError:
        pass


def except_star_else() -> None:
    try:
        pass
    except* ValueError:
        pass
    except* TypeError:
        pass
    else:
        pass


def guarded_wildcard(a: int, b: bool) -> None:
    match a:
        case _ if b:
            pass


def guarded_wildcard_after_case(a: int, b: bool) -> None:
    match a:
        case 1:
            pass
        case _ if b:
            pass
