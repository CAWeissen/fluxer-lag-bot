"""Voice activity — passive session tracking (no commands).

The bot never joins voice (no audio playback, so no `[voice]` extra); it only
observes VOICE_STATE_UPDATE events and records sessions in `voice_sessions`:
a 'voice' session per connected user, plus a nested 'stream' sub-session
while `self_stream` is on. Streaming time is a subset of voice time.

The data feeds the voice/stream achievement ladders (app.achievements): they
are evaluated when a session ends (disconnect/move/stream toggle, via the
levels cog) and again in the message pipeline. Bots (including ourselves) are
never tracked — no sessions, no achievements, no leaderboard rows.

Caveat (PLAN §5.5): stream sub-sessions depend on the gateway emitting
`self_stream` changes in VOICE_STATE_UPDATE. If it doesn't, streaming simply
never tracks — voice time is unaffected. Verify live.

Restart resilience: sessions left open by a previous run are closed at
startup (cog_load), so downtime is never counted as voice time.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import fluxer
from fluxer import Cog

from .. import db

log = logging.getLogger(__name__)

_VOICE = "voice"
_STREAM = "stream"


class VoiceCog(Cog):
    """Track voice + streaming sessions (feeds the achievement ladders)."""

    def __init__(self, bot: fluxer.Bot) -> None:
        super().__init__(bot)
        # user_id -> is_bot, resolved lazily (member flag or fetch_user) so
        # repeated events for the same bot don't re-hit the API.
        self._bot_cache: dict[str, bool] = {}

    async def cog_load(self) -> None:
        closed = db.close_orphaned_voice_sessions(
            datetime.now(timezone.utc).isoformat()
        )
        if closed:
            log.info("Closed %d orphaned voice session(s) from a previous run.", closed)

    # -- session tracking ----------------------------------------------------

    @Cog.listener()
    async def on_voice_state_update(self, voice_state: fluxer.VoiceState) -> None:
        """Open/close/roll voice + stream sessions as voice states change."""
        if voice_state.guild_id is None:
            return
        bot_user = getattr(self.bot, "user", None)
        if bot_user is not None and voice_state.user_id == bot_user.id:
            return  # never track ourselves
        if await self._is_bot(voice_state):
            return  # never track other bots (no sessions, no achievements)

        guild_id = str(voice_state.guild_id)
        user_id = str(voice_state.user_id)
        now = datetime.now(timezone.utc).isoformat()

        open_voice = db.get_open_voice_session(guild_id, user_id, _VOICE)
        open_stream = db.get_open_voice_session(guild_id, user_id, _STREAM)
        closed = False  # did any session end on this event?

        if voice_state.channel_id is None:
            # Left voice: close the stream sub-session first, then the voice one.
            if open_stream:
                db.close_voice_session(open_stream["id"], now)
                closed = True
            if open_voice:
                db.close_voice_session(open_voice["id"], now)
                closed = True
        else:
            channel_id = str(voice_state.channel_id)
            if open_voice is None or str(open_voice["channel_id"]) != channel_id:
                # Join or move: the old session (and its stream sub-session) ends.
                if open_stream:
                    db.close_voice_session(open_stream["id"], now)
                    open_stream = None
                    closed = True
                if open_voice:
                    db.close_voice_session(open_voice["id"], now)
                    closed = True
                db.open_voice_session(guild_id, user_id, channel_id, _VOICE, now)

            # Stream sub-session (only meaningful while in a voice channel).
            if voice_state.self_stream and open_stream is None:
                db.open_voice_session(guild_id, user_id, channel_id, _STREAM, now)
            elif not voice_state.self_stream and open_stream is not None:
                db.close_voice_session(open_stream["id"], now)
                closed = True

        if closed:
            # Voice time just accrued — let the levels cog check the
            # voice/stream achievement ladders right away (disconnect, move,
            # or stream toggle).
            levels = self.bot.get_cog("LevelsCog")
            if levels is not None:
                await levels.evaluate_voice_achievements(user_id, guild_id)

    async def _is_bot(self, voice_state: fluxer.VoiceState) -> bool:
        """True if the voice-state user is a bot.

        Uses the member payload when the gateway includes it; otherwise
        resolves via fetch_user and caches the answer. If the lookup fails
        we assume human (track the time) and retry on the next event —
        losing a human's voice time is worse than briefly tracking one
        whose bot status can't be resolved.
        """
        user_id = str(voice_state.user_id)
        cached = self._bot_cache.get(user_id)
        if cached is not None:
            return cached

        member = voice_state.member
        if member is not None and getattr(member.user, "bot", False):
            self._bot_cache[user_id] = True
            return True

        try:
            user = await self.bot.fetch_user(user_id)
        except Exception:
            return False  # can't tell yet; don't cache, retry next event

        is_bot = bool(getattr(user, "bot", False))
        self._bot_cache[user_id] = is_bot
        return is_bot


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(VoiceCog(bot))