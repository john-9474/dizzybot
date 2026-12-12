from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter
from collections.abc import Callable
from typing import Any

from dizzybot.contracts import (
    BaseAudioBackend,
    BaseGuildPlayer,
    BasePlaybackControls,
    BasePlayerManager,
    BasePresenter,
    BaseQueue,
    BaseRadioMetadataProvider,
    BaseSettingsRepository,
)
from dizzybot.domain import (
    GuildSettings,
    PlaybackEndReason,
    QueueSnapshot,
    RadioMetadata,
    RepeatMode,
    ResolveResult,
    Source,
    Track,
)
from dizzybot.errors import InvalidRequestError, PlayerStateError, QueueLimitError

GuildPlayerFactory = Callable[..., BaseGuildPlayer]
QueueFactory = Callable[[], BaseQueue]
LOGGER = logging.getLogger(__name__)


class DefaultGuildPlayer(BaseGuildPlayer):
    RADIO_RETRY_LIMIT = 3

    def __init__(
        self,
        guild_id: int,
        backend: BaseAudioBackend,
        queue: BaseQueue,
        presenter: BasePresenter,
        controls: BasePlaybackControls,
        settings: GuildSettings,
        *,
        queue_limit: int,
        radio_metadata: BaseRadioMetadataProvider | None = None,
        radio_metadata_poll_interval_seconds: float = 30.0,
        playback_refresh_interval_seconds: float = 15.0,
    ) -> None:
        if radio_metadata_poll_interval_seconds <= 0:
            raise ValueError("radio_metadata_poll_interval_seconds must be positive")
        if playback_refresh_interval_seconds <= 0:
            raise ValueError("playback_refresh_interval_seconds must be positive")
        self.guild_id = guild_id
        self._backend = backend
        self._queue = queue
        self._presenter = presenter
        self._controls = controls
        self._settings = settings
        self._queue_limit = queue_limit
        self._radio_metadata_provider = radio_metadata
        self._radio_metadata_poll_interval_seconds = radio_metadata_poll_interval_seconds
        self._volume = settings.default_volume
        self._announce_channel_id: int | None = None
        self._has_humans = True
        self._idle_task: asyncio.Task[None] | None = None
        self._ignored_end_events: Counter[str] = Counter()
        self._radio_retry_key: str | None = None
        self._radio_retry_attempts = 0
        self._radio_metadata: RadioMetadata | None = None
        self._radio_metadata_task: asyncio.Task[None] | None = None
        self._playback_refresh_interval_seconds = playback_refresh_interval_seconds
        self._playback_refresh_task: asyncio.Task[None] | None = None
        self._preparation_task: asyncio.Task[None] | None = None
        self._preparation_key: tuple[str, str] | None = None
        self._lock = asyncio.Lock()

    async def connect(self, channel: Any, announce_channel_id: int) -> None:
        async with self._lock:
            await self._backend.connect(self.guild_id, channel)
            self._announce_channel_id = announce_channel_id
            # Player instances survive voice disconnects. Re-establish presence from
            # the newly joined channel so an empty-channel state from the previous
            # session cannot disconnect active playback after the idle timeout.
            members = getattr(channel, "members", None)
            self._has_humans = (
                True
                if members is None
                else any(not getattr(member, "bot", False) for member in members)
            )
            LOGGER.info(
                "Connected guild %d to voice channel %s (human listeners: %s)",
                self.guild_id,
                getattr(channel, "id", "unknown"),
                self._has_humans,
            )
            await self._backend.set_volume(self.guild_id, self._volume)
            self._refresh_idle_timer_locked()

    async def enqueue(
        self, result: ResolveResult, announce_channel_id: int, *, next_up: bool = False
    ) -> int:
        async with self._lock:
            if not self._backend.is_connected(self.guild_id):
                raise PlayerStateError("The bot is not connected to a voice channel.")
            occupied = len(self._queue.upcoming()) + (1 if self._queue.current else 0)
            if occupied + len(result.tracks) > self._queue_limit:
                raise QueueLimitError(
                    f"This would exceed the server queue limit of {self._queue_limit} tracks."
                )
            if result.is_playlist and self._queue.shuffle_enabled:
                self._queue.shuffle()
            self._announce_channel_id = announce_channel_id
            self._queue.enqueue(result.tracks, next_up=next_up)
            await self._play_next_locked()
            return len(result.tracks)

    async def _play_next_locked(self) -> None:
        starting_track = self._queue.current is None
        if starting_track:
            self._cancel_radio_metadata_locked()
        while self._queue.current is None:
            track = self._queue.take_next()
            if track is None:
                LOGGER.info("Playback queue exhausted in guild %d", self.guild_id)
                self._cancel_playback_refresh_locked()
                self._cancel_preparation_locked()
                self._radio_retry_key = None
                self._radio_retry_attempts = 0
                self._refresh_idle_timer_locked()
                await self._controls.clear(self.guild_id)
                return
            self._radio_retry_key = self._track_retry_key(track)
            self._radio_retry_attempts = 0
            LOGGER.info(
                "Starting track %r in guild %d: source=%s remaining=%d",
                track.title,
                self.guild_id,
                track.source.value,
                len(self._queue.upcoming()),
            )
            try:
                await self._backend.play(self.guild_id, track, self._volume)
            except Exception:
                LOGGER.exception("Could not start track %r in guild %d", track.title, self.guild_id)
                self._queue.complete_current(PlaybackEndReason.LOAD_FAILED)
                if self._announce_channel_id is not None:
                    await self._presenter.notify(
                        self._announce_channel_id,
                        "Track failed",
                        f"Could not play **{track.title}**; continuing with the queue.",
                        error=True,
                    )
                continue
        self._refresh_idle_timer_locked()
        await self._update_controls_locked()
        if starting_track:
            self._start_radio_metadata_locked()

    def _snapshot_locked(self) -> QueueSnapshot:
        return QueueSnapshot(
            current=self._queue.current,
            upcoming=self._queue.upcoming(),
            repeat_mode=self._queue.repeat_mode,
            volume=self._volume,
            paused=self._backend.is_paused(self.guild_id),
            position_ms=self._backend.position_ms(self.guild_id),
            queue_position=self._queue.current_position,
            queue_total=self._queue.total_size,
            can_go_previous=self._queue.can_go_previous,
            radio_metadata=self._radio_metadata,
            shuffle_enabled=self._queue.shuffle_enabled,
        )

    async def _update_controls_locked(self) -> None:
        self._prepare_next_locked()
        if self._announce_channel_id is None:
            return
        track = self._queue.current
        if track is None or track.is_stream:
            self._cancel_playback_refresh_locked()
        elif self._playback_refresh_task is None or self._playback_refresh_task.done():
            self._playback_refresh_task = asyncio.create_task(
                self._refresh_playback_position(),
                name=f"dizzybot-playback-refresh-{self.guild_id}",
            )
        await self._controls.update(
            self.guild_id,
            self._announce_channel_id,
            self._snapshot_locked(),
        )

    def _cancel_playback_refresh_locked(self) -> None:
        self._cancel_preparation_locked()
        if self._playback_refresh_task is not None:
            self._playback_refresh_task.cancel()
        self._playback_refresh_task = None

    def _cancel_preparation_locked(self) -> None:
        if self._preparation_task is not None:
            self._preparation_task.cancel()
        self._preparation_task = None
        self._preparation_key = None

    def _prepare_next_locked(self) -> None:
        current = self._queue.current
        upcoming = self._queue.upcoming()
        following = (
            current
            if self._queue.repeat_mode is RepeatMode.TRACK
            else upcoming[0]
            if upcoming
            else current
            if self._queue.repeat_mode is RepeatMode.QUEUE
            else None
        )
        if current is None or current.is_stream or following is None:
            self._cancel_preparation_locked()
            return
        key = (self._track_retry_key(current), self._track_retry_key(following))
        if self._preparation_key == key:
            return
        self._cancel_preparation_locked()
        self._preparation_key = key
        self._preparation_task = asyncio.create_task(
            self._prepare_following(current, following),
            name=f"dizzybot-prepare-next-{self.guild_id}",
        )

    async def _prepare_following(self, current: Track, following: Track) -> None:
        try:
            while True:
                if not self._backend.is_ready() or self._backend.is_paused(self.guild_id):
                    await asyncio.sleep(1)
                    continue
                remaining = (current.duration_ms or 0) - self._backend.position_ms(self.guild_id)
                if remaining > 45_000:
                    await asyncio.sleep(min(5, (remaining - 45_000) / 1000))
                    continue
                async with asyncio.timeout(60):
                    await self._backend.prepare(self.guild_id, following)
                # Refresh after an extended pause/seek without preloading the playlist.
                await asyncio.sleep(60)
        except Exception:
            LOGGER.warning(
                "Could not prepare next track %r in guild %d; playback will load it normally",
                following.title,
                self.guild_id,
                exc_info=True,
            )

    async def _refresh_playback_position(self) -> None:
        while True:
            await asyncio.sleep(self._playback_refresh_interval_seconds)
            try:
                async with self._lock:
                    track = self._queue.current
                    if track is None or track.is_stream:
                        return
                    if (
                        self._backend.is_ready()
                        and self._backend.is_connected(self.guild_id)
                        and not self._backend.is_paused(self.guild_id)
                    ):
                        await self._update_controls_locked()
            except Exception:
                LOGGER.exception("Could not refresh playback position for guild %d", self.guild_id)

    def _ignore_current_end_locked(self) -> None:
        current = self._queue.current
        if current is not None and current.backend_key:
            self._ignored_end_events[current.backend_key] += 1

    @staticmethod
    def _track_retry_key(track: Track) -> str:
        return track.backend_key or f"{track.source.value}:{track.identifier}"

    def _cancel_radio_metadata_locked(self) -> None:
        task = self._radio_metadata_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        self._radio_metadata_task = None
        self._radio_metadata = None

    def _start_radio_metadata_locked(self) -> None:
        track = self._queue.current
        if (
            self._radio_metadata_provider is None
            or track is None
            or track.source is not Source.RADIO
        ):
            return
        track_key = self._track_retry_key(track)
        self._radio_metadata_task = asyncio.create_task(
            self._poll_radio_metadata(track_key, track.uri),
            name=f"dizzybot-radio-metadata-{self.guild_id}",
        )

    async def _poll_radio_metadata(self, track_key: str, url: str) -> None:
        assert self._radio_metadata_provider is not None
        while True:
            try:
                metadata = await self._radio_metadata_provider.fetch(url)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.debug(
                    "Radio metadata provider failed in guild %d",
                    self.guild_id,
                    exc_info=True,
                )
                metadata = None

            async with self._lock:
                current = self._queue.current
                if current is None or self._track_retry_key(current) != track_key:
                    return
                if metadata is not None and metadata != self._radio_metadata:
                    self._radio_metadata = metadata
                    await self._update_controls_locked()
            await asyncio.sleep(self._radio_metadata_poll_interval_seconds)

    async def leave(self) -> None:
        async with self._lock:
            self._cancel_idle_timer_locked()
            self._cancel_radio_metadata_locked()
            self._cancel_playback_refresh_locked()
            self._ignore_current_end_locked()
            self._queue.reset()
            if self._backend.is_connected(self.guild_id):
                await self._backend.disconnect(self.guild_id)
            self._announce_channel_id = None
            await self._controls.clear(self.guild_id)

    def _require_current(self) -> Track:
        track = self._queue.current
        if track is None:
            raise PlayerStateError("Nothing is currently playing.")
        return track

    async def pause(self) -> None:
        async with self._lock:
            self._require_current()
            if self._backend.is_paused(self.guild_id):
                raise PlayerStateError("Playback is already paused.")
            await self._backend.pause(self.guild_id, True)
            await self._update_controls_locked()

    async def resume(self) -> None:
        async with self._lock:
            self._require_current()
            if not self._backend.is_paused(self.guild_id):
                raise PlayerStateError("Playback is not paused.")
            await self._backend.pause(self.guild_id, False)
            await self._update_controls_locked()

    async def skip(self) -> Track:
        async with self._lock:
            track = self._require_current()
            self._ignore_current_end_locked()
            self._queue.complete_current(PlaybackEndReason.SKIPPED)
            await self._backend.stop(self.guild_id)
            await self._play_next_locked()
            return track

    async def previous(self) -> Track:
        async with self._lock:
            interrupted = self._require_current()
            track = self._queue.take_previous()
            self._cancel_radio_metadata_locked()
            self._radio_retry_key = self._track_retry_key(track)
            self._radio_retry_attempts = 0
            if interrupted.backend_key:
                self._ignored_end_events[interrupted.backend_key] += 1
            await self._backend.stop(self.guild_id)
            try:
                await self._backend.play(self.guild_id, track, self._volume)
            except Exception:
                self._queue.complete_current(PlaybackEndReason.LOAD_FAILED)
                if self._announce_channel_id is not None:
                    await self._presenter.notify(
                        self._announce_channel_id,
                        "Track failed",
                        f"Could not replay **{track.title}**; continuing with the queue.",
                        error=True,
                    )
                await self._play_next_locked()
            else:
                await self._update_controls_locked()
                self._start_radio_metadata_locked()
            return track

    async def stop(self) -> None:
        async with self._lock:
            self._require_current()
            self._cancel_radio_metadata_locked()
            self._cancel_playback_refresh_locked()
            self._ignore_current_end_locked()
            self._queue.stop()
            await self._backend.stop(self.guild_id)
            self._refresh_idle_timer_locked()
            await self._controls.clear(self.guild_id)

    async def remove(self, position: int) -> Track:
        async with self._lock:
            track = self._queue.remove(position)
            await self._update_controls_locked()
            return track

    async def move(self, from_position: int, to_position: int) -> Track:
        async with self._lock:
            track = self._queue.move(from_position, to_position)
            await self._update_controls_locked()
            return track

    async def clear(self) -> int:
        async with self._lock:
            count = self._queue.clear_upcoming()
            await self._update_controls_locked()
            return count

    async def shuffle(self) -> None:
        async with self._lock:
            self._require_current()
            self._queue.shuffle()
            await self._update_controls_locked()

    async def set_repeat(self, mode: RepeatMode) -> None:
        async with self._lock:
            self._queue.set_repeat_mode(mode)
            await self._update_controls_locked()

    async def set_volume(self, volume: int) -> None:
        if not 0 <= volume <= 100:
            raise InvalidRequestError("Volume must be between 0 and 100.")
        async with self._lock:
            if not self._backend.is_connected(self.guild_id):
                raise PlayerStateError()
            self._volume = volume
            await self._backend.set_volume(self.guild_id, volume)
            await self._update_controls_locked()

    async def seek(self, position_ms: int) -> None:
        async with self._lock:
            track = self._require_current()
            if not track.is_seekable or track.is_stream:
                raise PlayerStateError("That track cannot be seeked.")
            if position_ms < 0 or (
                track.duration_ms is not None and position_ms >= track.duration_ms
            ):
                raise InvalidRequestError("Seek position is outside the track duration.")
            await self._backend.seek(self.guild_id, position_ms)
            await self._update_controls_locked()

    async def snapshot(self) -> QueueSnapshot:
        async with self._lock:
            return self._snapshot_locked()

    async def repost_controls(self) -> None:
        async with self._lock:
            if self._announce_channel_id is None or self._queue.current is None:
                return
            await self._controls.repost(
                self.guild_id,
                self._announce_channel_id,
                self._snapshot_locked(),
            )

    async def handle_track_end(self, reason: PlaybackEndReason, backend_key: str | None) -> None:
        async with self._lock:
            if backend_key and self._ignored_end_events[backend_key]:
                self._ignored_end_events[backend_key] -= 1
                if not self._ignored_end_events[backend_key]:
                    del self._ignored_end_events[backend_key]
                return
            current = self._queue.current
            if current is None:
                return
            if backend_key and current.backend_key and backend_key != current.backend_key:
                LOGGER.debug(
                    "Ignoring delayed %s event in guild %d for a different track",
                    reason.value,
                    self.guild_id,
                )
                return
            LOGGER.info(
                "Track ended in guild %d: title=%r source=%s reason=%s",
                self.guild_id,
                current.title,
                current.source.value,
                reason.value,
            )
            failed = reason in {PlaybackEndReason.LOAD_FAILED, PlaybackEndReason.STUCK}
            retryable_radio_end = current.source is Source.RADIO and (
                failed or reason is PlaybackEndReason.FINISHED
            )
            if retryable_radio_end and await self._retry_radio_locked(current, reason):
                return
            self._queue.complete_current(reason)
            if failed and self._announce_channel_id is not None:
                retry_detail = (
                    f" after {self._radio_retry_attempts} reconnect attempts"
                    if current.source is Source.RADIO and self._radio_retry_attempts
                    else ""
                )
                await self._presenter.notify(
                    self._announce_channel_id,
                    "Playback error",
                    f"**{current.title}** failed{retry_detail}; continuing with the queue.",
                    error=True,
                )
            await self._play_next_locked()

    async def _retry_radio_locked(self, track: Track, reason: PlaybackEndReason) -> bool:
        retry_key = self._track_retry_key(track)
        if self._radio_retry_key != retry_key:
            self._radio_retry_key = retry_key
            self._radio_retry_attempts = 0
        if self._radio_retry_attempts >= self.RADIO_RETRY_LIMIT:
            LOGGER.warning(
                "Radio stream %r in guild %d exhausted %d reconnect attempts",
                track.title,
                self.guild_id,
                self.RADIO_RETRY_LIMIT,
            )
            return False

        self._radio_retry_attempts += 1
        attempt = self._radio_retry_attempts
        LOGGER.warning(
            "Radio stream %r ended with %s in guild %d; reconnecting (%d/%d)",
            track.title,
            reason.value,
            self.guild_id,
            attempt,
            self.RADIO_RETRY_LIMIT,
        )
        try:
            await self._backend.play(self.guild_id, track, self._volume)
        except Exception:
            LOGGER.exception(
                "Radio reconnect failed for %r in guild %d", track.title, self.guild_id
            )
            return False

        self._refresh_idle_timer_locked()
        await self._update_controls_locked()
        if self._announce_channel_id is not None:
            await self._presenter.notify(
                self._announce_channel_id,
                "Radio reconnected",
                f"**{track.title}** was interrupted and resumed automatically "
                f"(attempt {attempt}/{self.RADIO_RETRY_LIMIT}).",
            )
        return True

    async def update_human_presence(self, has_humans: bool) -> None:
        async with self._lock:
            if has_humans != self._has_humans:
                LOGGER.info(
                    "Human listener presence for guild %d changed to %s",
                    self.guild_id,
                    has_humans,
                )
            self._has_humans = has_humans
            self._refresh_idle_timer_locked()

    def channel_id(self) -> int | None:
        return self._backend.channel_id(self.guild_id)

    def is_connected(self) -> bool:
        return self._backend.is_connected(self.guild_id)

    async def update_settings(self, settings: GuildSettings) -> None:
        async with self._lock:
            timeout_changed = settings.idle_timeout_seconds != self._settings.idle_timeout_seconds
            self._settings = settings
            if timeout_changed:
                self._cancel_idle_timer_locked()
            self._refresh_idle_timer_locked()
            await self._update_controls_locked()

    def _should_idle_disconnect(self) -> bool:
        return (
            not self._settings.stay_connected
            and self.is_connected()
            and (self._queue.current is None or not self._has_humans)
        )

    def _refresh_idle_timer_locked(self) -> None:
        if not self._should_idle_disconnect():
            self._cancel_idle_timer_locked()
        elif self._idle_task is None or self._idle_task.done():
            reason = "no active playback" if self._queue.current is None else "no human listeners"
            LOGGER.info(
                "Scheduling voice disconnect for guild %d in %d seconds: %s",
                self.guild_id,
                self._settings.idle_timeout_seconds,
                reason,
            )
            self._idle_task = asyncio.create_task(
                self._idle_disconnect_after_delay(),
                name=f"dizzybot-idle-{self.guild_id}",
            )

    def _cancel_idle_timer_locked(self) -> None:
        if self._idle_task is not None and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    async def _idle_disconnect_after_delay(self) -> None:
        try:
            await asyncio.sleep(self._settings.idle_timeout_seconds)
            async with self._lock:
                if not self._should_idle_disconnect():
                    return
                channel_id = self._announce_channel_id
                no_active_playback = self._queue.current is None
                reason = "no active playback" if no_active_playback else "no human listeners"
                LOGGER.info(
                    "Disconnecting guild %d after %d seconds: %s",
                    self.guild_id,
                    self._settings.idle_timeout_seconds,
                    reason,
                )
                self._ignore_current_end_locked()
                self._cancel_radio_metadata_locked()
                self._cancel_playback_refresh_locked()
                self._queue.reset()
                await self._backend.disconnect(self.guild_id)
                self._idle_task = None
                await self._controls.clear(self.guild_id)
                if channel_id is not None:
                    detail = (
                        f"Left voice after **{self._settings.idle_timeout_seconds} seconds** "
                        "with no active playback."
                        if no_active_playback
                        else f"Left voice after **{self._settings.idle_timeout_seconds} seconds** "
                        "without any human listeners."
                    )
                    await self._presenter.notify(
                        channel_id,
                        "Disconnected",
                        detail,
                    )
        except asyncio.CancelledError:
            raise


class DefaultPlayerManager(BasePlayerManager):
    def __init__(
        self,
        backend: BaseAudioBackend,
        settings: BaseSettingsRepository,
        presenter: BasePresenter,
        controls: BasePlaybackControls,
        *,
        player_factory: GuildPlayerFactory,
        queue_factory: QueueFactory,
        queue_limit: int,
        radio_metadata: BaseRadioMetadataProvider | None = None,
    ) -> None:
        self._backend = backend
        self._settings = settings
        self._presenter = presenter
        self._controls = controls
        self._player_factory = player_factory
        self._queue_factory = queue_factory
        self._queue_limit = queue_limit
        self._radio_metadata = radio_metadata
        self._players: dict[int, BaseGuildPlayer] = {}
        self._lock = asyncio.Lock()
        backend.set_event_handler(self.handle_track_end)

    async def get_or_create(self, guild_id: int) -> BaseGuildPlayer:
        player = self._players.get(guild_id)
        if player is not None:
            return player
        async with self._lock:
            player = self._players.get(guild_id)
            if player is None:
                guild_settings = await self._settings.get(guild_id)
                player = self._player_factory(
                    guild_id,
                    self._backend,
                    self._queue_factory(),
                    self._presenter,
                    self._controls,
                    guild_settings,
                    queue_limit=self._queue_limit,
                    radio_metadata=self._radio_metadata,
                )
                self._players[guild_id] = player
                self._controls.bind_player(player)
        return player

    def get(self, guild_id: int) -> BaseGuildPlayer | None:
        return self._players.get(guild_id)

    async def repost_controls(self, guild_id: int) -> None:
        player = self._players.get(guild_id)
        if player is not None:
            await player.repost_controls()

    async def handle_track_end(
        self, guild_id: int, reason: PlaybackEndReason, backend_key: str | None
    ) -> None:
        player = self._players.get(guild_id)
        if player is not None:
            await player.handle_track_end(reason, backend_key)

    async def close(self) -> None:
        for player in tuple(self._players.values()):
            with contextlib.suppress(Exception):
                await player.leave()
        self._players.clear()
