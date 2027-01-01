"""Tests for the dice commands (!d4 ... !d100).

Loads the dice cog, rolls every die many times through the real command
handler, and checks the output format plus the result range. The
distinct-faces sanity check catches a broken RNG (a constant or degenerate
roll would show few faces across 200 attempts).

Run with pytest (`python -m pytest tests/`) or directly
(`python tests/test_dice.py`).
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path

# Point the DB at a throwaway file BEFORE importing app modules (the dice
# cog itself needs no DB, but the convention keeps suites hermetic).
_DB = Path(tempfile.gettempdir()) / "opencode_lag_bot_dice.db"
if _DB.exists():
    _DB.unlink()
os.environ["DATABASE_PATH"] = str(_DB)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fluxer  # noqa: E402

from app import db  # noqa: E402
from app.cogs.dice import DICE_SIDES  # noqa: E402

ROLLS_PER_DIE = 200


class _FakeCtx:
    def __init__(self) -> None:
        self.replies: list[str] = []

    async def reply(self, content: str = "", **kwargs) -> None:
        self.replies.append(content)


async def _run_all_dice() -> None:
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    await bot.load_extension("app.cogs.dice")

    assert set(bot._commands) == {f"d{s}" for s in DICE_SIDES} | {"statroll"}, (
        list(bot._commands)
    )

    for sides in DICE_SIDES:
        handler = bot._commands[f"d{sides}"]
        pattern = re.compile(rf"🎲 \*\*d{sides}:\*\* (\d+)")
        seen: set[int] = set()
        for _ in range(ROLLS_PER_DIE):
            ctx = _FakeCtx()
            await handler(ctx)
            assert len(ctx.replies) == 1, ctx.replies
            match = pattern.fullmatch(ctx.replies[0])
            assert match, f"d{sides}: unexpected output {ctx.replies[0]!r}"
            value = int(match.group(1))
            assert 1 <= value <= sides, f"d{sides}: out-of-range roll {value}"
            seen.add(value)
        # A working RNG shows most faces across 200 rolls; a broken one
        # (constant, always-1, etc.) shows almost none.
        assert len(seen) > sides * 0.7, (
            f"d{sides}: only {len(seen)}/{sides} distinct faces in "
            f"{ROLLS_PER_DIE} rolls: {sorted(seen)}"
        )


async def _run_statroll() -> None:
    db.init_db()
    bot = fluxer.Bot(command_prefix="!", intents=fluxer.Intents.default())
    await bot.load_extension("app.cogs.dice")

    handler = bot._commands["statroll"]
    for _ in range(50):
        ctx = _FakeCtx()
        await handler(ctx)
        assert len(ctx.replies) == 1, ctx.replies
        lines = ctx.replies[0].split("\n")
        assert lines[0] == "🎲 **Stat roll**", lines[0]
        assert lines[1] == "|STR|DEX|CON|INT|WIS|CHA|", lines[1]
        assert lines[2] == "|-|-|-|-|-|-|", lines[2]
        cells = lines[3].strip("|").split("|")
        assert len(cells) == 6, lines[3]
        for cell in cells:
            assert cell.isdigit(), f"non-numeric cell {cell!r}"
            assert 1 <= int(cell) <= 20, f"out-of-range roll {cell}"


def test_statroll_rolls_six_d20s():
    asyncio.run(_run_statroll())


def test_dice_commands_roll_in_range():
    asyncio.run(_run_all_dice())


if __name__ == "__main__":
    try:
        test_dice_commands_roll_in_range()
        test_statroll_rolls_six_d20s()
        print("PASS dice: all 7 dice + !statroll roll in range with sane distribution")
    finally:
        try:
            os.unlink(os.environ["DATABASE_PATH"])
        except OSError:
            pass