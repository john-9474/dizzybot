from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Iterable
from typing import Any, ClassVar
from uuid import uuid4

import wavelink

from dizzybot.config import LavalinkConfig
from dizzybot.contracts import AudioEventHandler, BaseAudioBackend
from dizzybot.domain import BackendLoadResult, PlaybackEndReason, Source, Track
from dizzybot.errors import AudioBackendError, MediaUnavailableError, PlayerStateError

LOGGER = logging.getLogger(__name__)


class DefaultAudioBackend(BaseAudioBackend):
    _PLAYBACK_TOKEN = "dizzybot_playback_token"
    _QUEUE_KEY = "dizzybot_queue_key"
    _END_REASONS: ClassVar[dict[str, PlaybackEndReason]] = {
        "finished": PlaybackEndReason.FINISHED,
        "loadfailed": PlaybackEndReason.LOAD_FAILED,
        "stopped": PlaybackEndReason.STOPPED,
        "replaced": PlaybackEndReason.REPLACED,
        "cleanup": PlaybackEndReason.DISCONNECTED,
    }

    def __init__(self, config: LavalinkConfig) -> None:
        self._config = config
        self._handler: AudioEventHandler | None = None
        self._players: dict[int, wavelink.Player] = {}
        self._backend_key_aliases: dict[int, dict[str, str]] = {}
        self._track_exceptions: dict[int, Counter[str]] = {}
        self._playback_tokens: dict[int, str] = {}
        self._stop_requested: set[str] = set()
        self._prepared_tracks: dict[int, tuple[str, wavelink.Playable, float]] = {}
        self._ready = False
        self._client: Any | None = None

    def set_event_handler(self, handler: AudioEventHandler) -> None:
        self._handler = handler

    async def start(self, client: Any) -> None:
        self._client = client
        node = wavelink.Node(
            identifier=self._config.identifier,
            uri=self._config.uri,
            password=self._config.password.get_secret_value(),
            retries=self._config.connect_retries,
            inactive_player_timeout=None,
            inactive_channel_tokens=None,
        )
        try:
            # Wavelink's request cache has no expiry and also intercepts the
            # refresh before playback. SoundCloud media URLs must reach Lavalink
            # again, even when this URI has already been loaded in this process.
            wavelink.Pool.cache(None)
            await wavelink.Pool.connect(nodes=[node], client=client)
        except Exception as error:
            raise AudioBackendError("Could not connect to Lavalink.") from error
        client.add_listener(self._on_track_end, "on_wavelink_track_end")
        client.add_listener(self._on_track_exception, "on_wavelink_track_exception")
        client.add_listener(self._on_track_stuck, "on_wavelink_track_stuck")
        client.add_listener(self._on_node_ready, "on_wavelink_node_ready")
        client.add_listener(self._on_node_disconnected, "on_wavelink_node_disconnected")
        client.add_listener(self._on_node_closed, "on_wavelink_node_closed")
        self._ready = True

    async def close(self) -> None:
        self._ready = False
        for guild_id in tuple(self._players):
            await self.disconnect(guild_id)
        await wavelink.Pool.close()
        self._players.clear()

    def is_ready(self) -> bool:
        return self._ready

    @staticmethod
    def _source(value: str) -> Source:
        normalized = value.lower()
        if "soundcloud" in normalized:
            return Source.SOUNDCLOUD
        if "spotify" in normalized:
            return Source.SPOTIFY
        if "apple" in normalized:
            return Source.APPLE_MUSIC
        if "tidal" in normalized:
            return Source.TIDAL
        if "bandcamp" in normalized:
            return Source.BANDCAMP
        if "http" in normalized:
            return Source.RADIO
        return Source.YOUTUBE

    @classmethod
    def _track(cls, playable: wavelink.Playable) -> Track:
        return Track(
            identifier=playable.identifier,
            title=playable.title,
            author=playable.author,
            uri=playable.uri or "https://discord.com",
            source=cls._source(playable.source),
            duration_ms=None if playable.is_stream else playable.length,
            artwork_url=playable.artwork,
            is_stream=playable.is_stream,
            is_seekable=playable.is_seekable,
            backend_key=playable.encoded,
            backend_data=playable,
        )

    async def load_tracks(self, identifier: str) -> BackendLoadResult:
        if not self._ready:
            raise AudioBackendError()
        try:
            loaded = await wavelink.Pool.fetch_tracks(identifier)
        except Exception as error:
            LOGGER.warning("Lavalink failed to load %r: %s", identifier, error)
            raise MediaUnavailableError("The audio service could not load that media.") from error
        if isinstance(loaded, wavelink.Playlist):
            playables: Iterable[wavelink.Playable] = loaded.tracks
            playlist_name: str | None = loaded.name
        else:
            playables = loaded
            playlist_name = None
        return BackendLoadResult(
            tracks=tuple(self._track(track) for track in playables),
            playlist_name=playlist_name,
        )

    async def connect(self, guild_id: int, channel: Any) -> None:
        current = self._players.get(guild_id)
        if current is not None and current.connected:
            if current.channel.id != channel.id:
                raise PlayerStateError(
                    "The bot is already active in another channel; disconnect it first."
                )
            return
        try:
            player = await channel.connect(cls=wavelink.Player, self_deaf=True)
        except Exception as error:
            raise AudioBackendError("Could not join that voice channel.") from error
        self._players[guild_id] = player

    async def disconnect(self, guild_id: int) -> None:
        player = self._players.pop(guild_id, None)
        self._backend_key_aliases.pop(guild_id, None)
        self._track_exceptions.pop(guild_id, None)
        token = self._playback_tokens.pop(guild_id, None)
        if token:
            self._stop_requested.discard(token)
        self._prepared_tracks.pop(guild_id, None)
        if player is not None and player.connected:
            await player.disconnect()

    def _player(self, guild_id: int) -> wavelink.Player:
        if not self._ready:
            raise AudioBackendError("The audio service is reconnecting; try again shortly.")
        player = self._players.get(guild_id)
        if player is None or not player.connected:
            raise PlayerStateError()
        return player

    async def play(self, guild_id: int, track: Track, volume: int) -> None:
        if not isinstance(track.backend_data, wavelink.Playable):
            raise AudioBackendError("The selected audio backend cannot play that track.")
        playable = track.backend_data
        prepared = self._prepared_tracks.pop(guild_id, None)
        if prepared and prepared[0] == track.backend_key and time.monotonic() - prepared[2] < 120:
            playable = prepared[1]
        if track.source is Source.SOUNDCLOUD:
            playable = await self._refresh_soundcloud_track(track, playable)
        elif track.source is Source.RADIO:
            playable = await self._refresh_radio_track(track, playable)
        if playable.encoded and track.backend_key:
            self._backend_key_aliases[guild_id] = {playable.encoded: track.backend_key}
        # Lavalink re-encodes position in each event. Keep queue identity and the
        # individual playback attempt in userData instead of comparing encodings.
        token = uuid4().hex
        extras = {**dict(playable.extras), **dict(track.backend_data.extras)}
        playable = wavelink.Playable(playable.raw_data)
        playable.extras = {
            **extras,
            self._PLAYBACK_TOKEN: token,
            self._QUEUE_KEY: track.backend_key,
        }
        self._playback_tokens[guild_id] = token
        self._track_exceptions.pop(guild_id, None)
        try:
            await self._player(guild_id).play(playable, volume=volume, replace=True)
        except Exception:
            if self._playback_tokens.get(guild_id) == token:
                self._playback_tokens.pop(guild_id, None)
            raise

    async def prepare(self, guild_id: int, track: Track) -> None:
        if (
            not track.backend_key
            or track.is_stream
            or track.source
            not in {Source.YOUTUBE, Source.SPOTIFY, Source.APPLE_MUSIC, Source.TIDAL}
        ):
            return
        loaded = await wavelink.Pool.fetch_tracks("dizzybot:prepare:" + track.backend_key)
        candidates = loaded.tracks if isinstance(loaded, wavelink.Playlist) else loaded
        if candidates and self.is_connected(guild_id):
            self._prepared_tracks[guild_id] = (track.backend_key, candidates[0], time.monotonic())

    async def _refresh_soundcloud_track(
        self, track: Track, original: wavelink.Playable
    ) -> wavelink.Playable:
        """Refresh SoundCloud's expiring media URL immediately before playback."""
        try:
            loaded = await wavelink.Pool.fetch_tracks(track.uri)
        except Exception as error:
            LOGGER.warning("Could not refresh SoundCloud track %r: %s", track.uri, error)
            return original
        candidates = loaded.tracks if isinstance(loaded, wavelink.Playlist) else loaded
        return next(
            (candidate for candidate in candidates if candidate.identifier == track.identifier),
            candidates[0] if candidates else original,
        )

    async def _refresh_radio_track(
        self, track: Track, original: wavelink.Playable
    ) -> wavelink.Playable:
        """Reload a live stream so a reconnect uses a fresh manifest or media URL."""
        try:
            loaded = await wavelink.Pool.fetch_tracks(track.uri)
        except Exception as error:
            LOGGER.warning("Could not refresh radio stream %r: %s", track.uri, error)
            return original
        candidates = loaded.tracks if isinstance(loaded, wavelink.Playlist) else loaded
        return candidates[0] if candidates else original

    async def stop(self, guild_id: int) -> None:
        player = self._player(guild_id)
        token = self._playback_tokens.get(guild_id)
        if token:
            self._stop_requested.add(token)
        if player.current is not None:
            await player.skip(force=True)

    async def pause(self, guild_id: int, paused: bool) -> None:
        await self._player(guild_id).pause(paused)

    async def seek(self, guild_id: int, position_ms: int) -> None:
        await self._player(guild_id).seek(position_ms)

    async def set_volume(self, guild_id: int, volume: int) -> None:
        await self._player(guild_id).set_volume(volume)

    def is_connected(self, guild_id: int) -> bool:
        player = self._players.get(guild_id)
        return bool(player and player.connected)

    def channel_id(self, guild_id: int) -> int | None:
        player = self._players.get(guild_id)
        return player.channel.id if player and player.connected else None

    def position_ms(self, guild_id: int) -> int:
        player = self._players.get(guild_id)
        return player.position if player and player.connected else 0

    def is_paused(self, guild_id: int) -> bool:
        player = self._players.get(guild_id)
        return bool(player and player.paused)

    @staticmethod
    def _guild_id(payload: Any) -> int | None:
        player = getattr(payload, "player", None)
        guild = getattr(player, "guild", None)
        return getattr(guild, "id", None)

    @classmethod
    def _backend_key(cls, payload: Any) -> str | None:
        # Wavelink's `original` comes from mutable player state and can already
        # refer to the replacement track when a delayed end event arrives.
        track = getattr(payload, "track", None) or getattr(payload, "original", None)
        queue_key = getattr(getattr(track, "extras", None), cls._QUEUE_KEY, None)
        if isinstance(queue_key, str):
            return queue_key
        return getattr(track, "encoded", None)

    @classmethod
    def _event_token(cls, payload: Any) -> str | None:
        return getattr(
            getattr(getattr(payload, "track", None), "extras", None), cls._PLAYBACK_TOKEN, None
        )

    def _is_current_event(self, payload: Any) -> bool:
        token = self._event_token(payload)
        guild_id = self._guild_id(payload)
        return token is None or (
            guild_id is not None and self._playback_tokens.get(guild_id) == token
        )

    async def _dispatch(
        self, payload: Any, reason: PlaybackEndReason, *, requested_stop: bool = False
    ) -> None:
        if not requested_stop and not self._is_current_event(payload):
            return
        guild_id = self._guild_id(payload)
        if guild_id is not None and self._handler is not None:
            backend_key = self._backend_key(payload)
            if backend_key is not None:
                aliases = self._backend_key_aliases.get(guild_id, {})
                backend_key = aliases.pop(backend_key, backend_key)
            await self._handler(guild_id, reason, backend_key)

    async def _on_track_end(self, payload: wavelink.TrackEndEventPayload) -> None:
        token = self._event_token(payload)
        requested_stop = token in self._stop_requested
        if token:
            self._stop_requested.discard(token)
        if not requested_stop and not self._is_current_event(payload):
            return
        reason = self._END_REASONS.get(payload.reason.lower(), PlaybackEndReason.STOPPED)
        guild_id = self._guild_id(payload)
        backend_key = self._backend_key(payload)
        if guild_id is not None and backend_key is not None:
            exceptions = self._track_exceptions.get(guild_id)
            if exceptions and exceptions[backend_key]:
                exceptions[backend_key] -= 1
                if not exceptions[backend_key]:
                    del exceptions[backend_key]
                if not exceptions:
                    self._track_exceptions.pop(guild_id, None)
                reason = PlaybackEndReason.LOAD_FAILED
        await self._dispatch(payload, reason, requested_stop=requested_stop)

    async def _on_track_exception(self, payload: wavelink.TrackExceptionEventPayload) -> None:
        if not self._is_current_event(payload):
            return
        exception = getattr(payload, "exception", {})
        LOGGER.error(
            "Track playback failed in guild %s: title=%r source=%s severity=%s message=%s cause=%s",
            self._guild_id(payload),
            payload.track.title,
            payload.track.source,
            exception.get("severity"),
            exception.get("message"),
            exception.get("cause"),
        )
        # Lavalink follows a TrackExceptionEvent with a TrackEndEvent. Remember
        # the exception and normalize that single end event as a load failure,
        # avoiding two independent queue advances for the same track.
        guild_id = self._guild_id(payload)
        backend_key = self._backend_key(payload)
        if guild_id is None or backend_key is None:
            await self._dispatch(payload, PlaybackEndReason.LOAD_FAILED)
            return
        self._track_exceptions.setdefault(guild_id, Counter())[backend_key] += 1

    async def _on_track_stuck(self, payload: wavelink.TrackStuckEventPayload) -> None:
        LOGGER.warning(
            "Track stuck in guild %s: title=%r source=%s threshold_ms=%s",
            self._guild_id(payload),
            payload.track.title,
            payload.track.source,
            getattr(payload, "threshold", None),
        )
        await self._dispatch(payload, PlaybackEndReason.STUCK)

    async def _on_node_ready(self, payload: Any) -> None:
        # A successfully resumed Lavalink session retains its server-side players.
        # A new session does not, even though Wavelink's local Player objects remain
        # connected to Discord. Re-send their voice state and restart any track so
        # subsequent player updates do not target a missing Lavalink player.
        if getattr(payload, "resumed", False):
            self._ready = True
            return

        for guild_id, player in tuple(self._players.items()):
            if not player.connected:
                continue
            current = player.current
            backend_key = getattr(current, "encoded", None)
            if current is not None:
                backend_key = getattr(current.extras, self._QUEUE_KEY, backend_key)
            if backend_key is not None:
                backend_key = self._backend_key_aliases.get(guild_id, {}).get(
                    backend_key, backend_key
                )
            try:
                # Wavelink has no public API for re-sending an existing player's
                # cached Discord voice credentials to a replacement session.
                await player._dispatch_voice_update()  # pyright: ignore[reportPrivateUsage]
                if not player.connected:
                    raise AudioBackendError("Lavalink rejected the restored voice session.")
                if current is not None:
                    await player.play(
                        current,
                        replace=True,
                        start=0 if current.is_stream else player.position,
                        volume=player.volume,
                        paused=player.paused,
                        add_history=False,
                    )
                LOGGER.info("Restored Lavalink player for guild %d after reconnect", guild_id)
            except Exception:
                LOGGER.exception(
                    "Could not restore Lavalink player for guild %d after reconnect", guild_id
                )
                await self.disconnect(guild_id)
                if current is not None and self._handler is not None:
                    await self._handler(guild_id, PlaybackEndReason.DISCONNECTED, backend_key)
        self._ready = True

    async def _on_node_disconnected(self, payload: Any) -> None:
        self._ready = False
        LOGGER.warning(
            "Lost connection to Lavalink node %s; waiting to reconnect",
            getattr(getattr(payload, "node", None), "identifier", self._config.identifier),
        )

    async def _on_node_closed(self, node: Any, disconnected: Any) -> None:
        del node, disconnected
        self._ready = False
