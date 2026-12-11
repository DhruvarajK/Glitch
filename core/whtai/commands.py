"""Recognising work instructions in what the user typed or dictated.

The same bargain as `core.tools.intents`: anything matched here is an AI
request that never happens, and anything missed is ordinary conversation.
Only consulted while whtai is connected.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from core.tools.intents import parse_duration


@dataclass(frozen=True)
class Command:
    """`name` is also the handler: `WorkService.do_<name>`."""

    name: str
    text: str = ""
    minutes: float = 0.0
    # Worded so loosely that it only counts if it names a real task.
    tentative: bool = False


_POLITE = re.compile(
    r"^(?:(?:hey|hi|ok|okay|please|glitch|can you|could you|would you)[\s,]+)+"
)
_TRAILING = re.compile(r"(?:[\s,]+(?:please|now|glitch|for me|thanks))+$")

_THE = r"(?:(?:the|my|this|that|current)\s+)*"

# First match wins, so the specific phrasings come before the general ones.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern))
    for name, pattern in (
        ("clock_in", r"(?:clock|punch) (?:me )?in|start my (?:work)?day|start my shift"),
        ("clock_out", r"(?:clock|punch) (?:me )?out|end my (?:work)?day|end my shift"),
        (
            "start_break",
            r"(?:(?:i'm |i am |let me |i'll |i want to |i need to )?(?:take|taking|start|"
            r"going on|go on)(?: an?| my| the)? )?(?:(?:short|lunch|coffee|tea) )?break"
            r"(?: time)?",
        ),
        (
            "end_break",
            r"(?:end|stop|finish) (?:my |the )?break|(?:i'm |i am )?back to work"
            r"|(?:my )?break(?:'s| is) over",
        ),
        (
            "list",
            r"(?:(?:what(?:'s| is| are)|show(?: me)?|list|read(?: me)?|tell me) )?"
            r"(?:all )?(?:of )?my (?:open |pending |current |work |whtai )?(?:tasks?|to-?dos?)"
            r"(?: list)?(?: for)?(?: today)?|what(?:'s| is) on my plate(?: today)?"
            r"|do i have (?:any )?(?:new |open |pending )?tasks?(?: today)?"
            r"|(?:any )?new tasks?",
        ),
        (
            "next",
            r"what(?:'s| is) (?:my )?next(?: task)?|(?:my )?next task"
            r"|what should i (?:work on|do)(?: next| first)?",
        ),
        ("refresh", r"(?:refresh|sync|check|update) " + _THE + r"(?:whtai|tasks?)"),
        (
            "status",
            r"how long have i (?:been (?:working|clocked in)|worked)(?: today)?"
            r"|am i (?:clocked in|on the clock|on (?:a )?break)",
        ),
        ("estimate", r"(?:set (?:the |an )?)?estimate(?: is| of| to| at)? (?P<text>.+)"),
        (
            "start",
            r"(?:start|begin|do) " + _THE + r"next(?: task| one)?"
            r"|(?:start|resume|continue|begin) " + _THE + r"task",
        ),
        (
            "start",
            r"(?:start|begin|resume) (?:working )?(?:on )?(?:the )?task (?P<text>.+)"
            r"|(?:(?:i'm |i am )?(?:start )?working on|start work on|work on) (?P<text2>.+)",
        ),
        ("pause", r"(?:pause|stop|hold) " + _THE + r"(?:task|timer|work)"),
        (
            "done",
            r"(?:i'm |i am |i've |i have )?(?:done|finished|completed?|finish)(?: with)? "
            + _THE + r"task|(?:the |my |this )?task(?:'s| is)? (?:done|finished|complete)"
            r"|mark (?:it|this|the task|my task)(?: as)? (?:done|finished|complete)",
        ),
        (
            "done",
            r"(?:complete|finish|close) (?:the )?task (?P<text>.+)"
            r"|mark (?P<text2>.+?)(?: as)? (?:done|finished|complete)",
        ),
    )
)

# Ordinary words that only mean work while there is something to answer.
_ACK = re.compile(
    r"got it|i saw (?:it|them)|stop (?:nagging|reminding)(?: me)?(?: about .*)?|i know"
)
_BACK = re.compile(r"i'm back|i am back|back")


def _tidy(message: str) -> str:
    text = " ".join((message or "").lower().replace("’", "'").split())
    text = _POLITE.sub("", text.strip(" .!?,"))
    return _TRAILING.sub("", text).strip(" .!?,")


def parse(
    message: str,
    *,
    on_break: bool = False,
    nagging: bool = False,
    estimating: bool = False,
) -> Command | None:
    """The work instruction in `message`, or None when it is something else."""
    text = _tidy(message)
    if not text:
        return None
    if nagging and _ACK.fullmatch(text):
        return Command("ack")
    if on_break and _BACK.fullmatch(text):
        return Command("end_break")
    if estimating:
        minutes = parse_duration(text)
        if minutes and len(text.split()) <= 5:
            return Command("estimate", minutes=minutes)

    for name, pattern in _PATTERNS:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        groups = match.groupdict()
        rest = (groups.get("text") or groups.get("text2") or "").strip()
        if name == "estimate":
            minutes = parse_duration(rest)
            if not minutes:
                continue
            return Command(name, minutes=minutes)
        return Command(name, text=rest, tentative=bool(groups.get("text2")))
    return None
