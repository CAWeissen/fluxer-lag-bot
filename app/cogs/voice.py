"""Voice activity — passive session tracking + voice XP (no commands).

The bot never joins voice (no audio playback, so no `[voice]` extra); it only
observes VOICE_STATE_UPDATE events and records sessions in `voice_sessions`:
a 'voice' session per connected user, plus a nested 'stream' sub-session
while `self_stream` is on. Streaming time is a subset of voice time.

The data feeds the voice/stream achievement ladders (app.achievements) and
voice XP: when a 'voice' session ends (disconnect or move) the user is
awarded `config.VOICE_XP_PER_MINUTE` XP per full minute of session time via
the levels cog, so voice-only members keep pace with chatters. Stream
sub-sessions never award XP on their own (that time is already in the
parent voice session). Bots (including ourselves) are never tracked — no
sessions, no XP, no achievements, no leaderboard rows.

AFK exclusion: when `config.AFK_CHANNEL_ID` is set, time in that channel
earns nothing — sessions are not opened there at all, so AFK time counts
neither toward XP nor toward the voice/stream achievement ladders. Moving
out of a normal channel into AFK still banks the XP for the normal part.

Caveat (PLAN §5.5): stream sub-sessions depend on the gateway emitting
`self_stream` changes in VOICE_STATE_UPDATE. If it doesn't, streaming simply
never tracks — voice time is unaffected. Verify live.

Restart resilience: sessions left open by a previous run are closed at
startup (cog_load) — with voice XP awarded for the time genuinely spent —
so downtime is never counted as voice time.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import fluxer
from fluxer import Cog

from .. import config, db, utils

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
        now_dt = datetime.now(timezone.utc)
        closed = db.close_orphaned_voice_sessions(now_dt.isoformat())
        if not closed:
            return
        log.info("Closed %d orphaned voice session(s) from a previous run.", len(closed))

        # The closed time was genuinely spent in voice — bank its XP (and
        # re-check the achievement ladders) per user. LevelsCog always loads
        # before VoiceCog (app/main.py sorts by filename: levels < voice).
        levels = self.bot.get_cog("LevelsCog")
        if levels is None:
            return
        by_user: dict[tuple[str, str], int] = {}
        for row in closed:
            key = (str(row["guild_id"]), str(row["user_id"]))
            xp = self._xp_for_session(row, now_dt) if row["kind"] == _VOICE else 0
            by_user[key] = by_user.get(key, 0) + xp
        for (guild_id, user_id), voice_xp in by_user.items():
            await levels.evaluate_voice_achievements(user_id, guild_id, voice_xp=voice_xp)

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
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()

        open_voice = db.get_open_voice_session(guild_id, user_id, _VOICE)
        open_stream = db.get_open_voice_session(guild_id, user_id, _STREAM)
        closed = False  # did any session end on this event?
        voice_xp = 0    # XP for the voice session that just ended (0 if none)

        if voice_state.channel_id is None:
            # Left voice: close the stream sub-session first, then the voice one.
            if open_stream:
                db.close_voice_session(open_stream["id"], now)
                closed = True
            if open_voice:
                voice_xp = self._xp_for_session(open_voice, now_dt)
                db.close_voice_session(open_voice["id"], now)
                closed = True
        elif self._is_afk(voice_state.channel_id):
            # AFK channel: bank whatever the previous session earned, then
            # track nothing — AFK time earns no XP and no achievement time.
            if open_stream:
                db.close_voice_session(open_stream["id"], now)
                closed = True
            if open_voice:
                voice_xp = self._xp_for_session(open_voice, now_dt)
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
                    voice_xp = self._xp_for_session(open_voice, now_dt)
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
            # Voice time just accrued — let the levels cog award the XP for
            # it and check the voice/stream achievement ladders right away
            # (disconnect, move, or stream toggle).
            levels = self.bot.get_cog("LevelsCog")
            if levels is not None:
                await levels.evaluate_voice_achievements(
                    user_id, guild_id, voice_xp=voice_xp
                )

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

    @staticmethod
    def _is_afk(channel_id: int | str) -> bool:
        """True if `channel_id` is the configured AFK channel.

        AFK time earns neither XP nor achievement progress — sessions are
        simply not opened there. An unset AFK_CHANNEL_ID disables the check.
        """
        return (
            config.AFK_CHANNEL_ID is not None
            and str(channel_id) == config.AFK_CHANNEL_ID
        )

    @staticmethod
    def _xp_for_session(session_row, now: datetime) -> int:
        """Voice XP for a session that just ended.

        One unit per *full* minute (`config.VOICE_XP_PER_MINUTE`), floored —
        a 59-second blip earns nothing. Returns 0 when voice XP is disabled.
        """
        rate = config.VOICE_XP_PER_MINUTE
        if rate <= 0:
            return 0
        seconds = utils.session_seconds(session_row["started_at"], None, now)
        return int(seconds // 60) * rate


async def setup(bot: fluxer.Bot) -> None:
    await bot.add_cog(VoiceCog(bot))