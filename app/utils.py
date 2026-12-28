"""Small shared helpers used across cogs."""
from __future__ import annotations

import random

# LAG ping tiers: (upper bound in ms, label, emoji), evaluated low -> high.
PING_TIERS: list[tuple[float, str, str]] = [
    (40, "Fiber-optic god", "🟢"),
    (90, "Butter smooth", "🟢"),
    (180, "Totally playable", "🟡"),
    (350, "That's a lag spike, not your internet", "🟠"),
    (float("inf"), "You ARE the LAG", "🔴"),
]


def roll_ping() -> tuple[int, str, str]:
    """Return a randomized (ping_ms, label, emoji) with LAG-flavored flavor text."""
    ms = random.randint(5, 500)
    for threshold, label, emoji in PING_TIERS:
        if ms < threshold:
            return ms, label, emoji
    # Unreachable: the final tier bound is infinite.
    return ms, PING_TIERS[-1][1], PING_TIERS[-1][2]


# Cheeky verdicts for !average — (headline, quip), randomly picked.
# LAG = League of Average Gamers, so everyone is some flavor of average.
AVERAGE_VERDICTS: list[tuple[str, str]] = [
    ("Below average", "Hey, in the League of Average Gamers that still puts you above the tutorial NPCs."),
    ("Mildly below average", "But your potential is above average. Probably. We're keeping an eye on you."),
    ("Perfectly average", "The bell curve saw you and felt relieved — someone finally gets it right."),
    ("Aggressively average", "You're the control group this entire server measures itself against. Thank you for your service."),
    ("Comfortably average", "Not the best, not the worst — you're the cozy middle where champions go to relax."),
    ("Above average", "The bar was on the floor and you still cleared it. Honestly? Inspired."),
    ("Suspiciously above average", "We see you. In a league of average gamers, that's practically misconduct."),
    ("Exceptionally average", "You've advanced past average into territory we don't have a word for yet. Congrats, I guess."),
    ("Mathematically average", "The algorithm rounded you to the mean and called it a work of art."),
    ("Peak average", "Scientists study you. Mostly they sigh, take notes, and rename the curve after you."),
    ("Average, with a chance of greatness", "Forecast says scattered moments of brilliance, mostly around 3 AM."),
    ("So average it loops back around", "You're practically extraordinary at being completely, utterly standard."),
]


def roll_average() -> tuple[str, str]:
    """Return a random (verdict, quip) pair for the !average command."""
    return random.choice(AVERAGE_VERDICTS)


def parse_args(content: str) -> list[str]:
    """Split a command message into its arguments.

    fluxer.py matches the prefix+command and hands us the raw Message, so
    argument parsing is manual. The first token is the command itself
    (e.g. ``!lag``); everything after it is returned.
    """
    parts = content.strip().split()
    return parts[1:]