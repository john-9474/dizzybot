from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import wavelink

from dizzybot.config import LavalinkConfig
from dizzybot.defaults.audio import DefaultAudioBackend
from dizzybot.defaults.player import DefaultGuildPlayer
from dizzybot.defaults.queue import DefaultQueue
from dizzybot.domain import GuildSettings, PlaybackEndReason, ResolveResult, Source
from dizzybot.errors import AudioBackendError, MediaUnavailableError, PlayerStateError
from tests.fakes import FakePlaybackControls, FakePresenter


def playable(
    identifier: str = "id", *, source: str = "youtube", stream: bool = False
) -> wavelink.Playable:
    return wavelink.Playable(
        {
            "encoded": f"encoded-{identifier}",
            "info": {
                "identifier": identifier,
                "isSeekable": not stream,
                "author": "Artist",
                "length": 1000,
                "isStream": stream,
                "position": 0,
                "title": "Song",
                "uri": "https://example.com/song",
                "artworkUrl": None,
                "isrc": None,
                "sourceName": source,
            },
            "pluginInfo": {},
            "userData": {},
        }
    )


class FakeWavelinkPlayer:
    def __init__(self, channel_id: int) -> None:
        self.connected = True
        self.channel = SimpleNamespace(id=channel_id)
        self.current: Any | None = object()
        self.position = 12
        self.paused = False
        self.volume = 100
        self.played: Any | None = None
        self.play_kwargs: dict[str, Any] = {}
        self.voice_update_count = 0

    async def disconnect(self) -> None:
        self.connected = False

    async def play(self, track: Any, **kwargs: Any) -> None:
        self.current = track
        self.played = track
        self.play_kwargs = kwargs
        self.volume = kwargs["volume"]

    async def _dispatch_voice_update(self) -> None:
        self.voice_update_count += 1

    async def skip(self, **kwargs: Any) -> None:
        self.current = None

    async def pause(self, value: bool) -> None:
        self.paused = value

    async def seek(self, value: int) -> None:
        self.position = value

    async def set_volume(self, value: int) -> None:
        self.volume = value


def backend() -> DefaultAudioBackend:
    return DefaultAudioBackend(LavalinkConfig(password="password"))


async def test_audio_start_close_and_listeners(monkeypatch: pytest.MonkeyPatch) -> None:
    audio = backend()
    listeners: list[str] = []
    client = SimpleNamespace(add_listener=lambda callback, name: listeners.append(name))

    async def connect(**kwargs: Any) -> dict[str, Any]:
        del kwargs
        return {}

    async def close() -> None:
        return None

    monkeypatch.setattr(wavelink.Pool, "connect", connect)
    monkeypatch.setattr(wavelink.Pool, "close", close)
    await audio.start(client)
    assert audio.is_ready() is True
    assert "on_wavelink_track_end" in listeners
    assert "on_wavelink_node_disconnected" in listeners
    await audio.close()
    assert audio.is_ready() is False


async def test_audio_loads_lists_playlists_and_maps_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = backend()
    audio._ready = True

    async def fetch_list(query: str) -> list[wavelink.Playable]:
        del query
        return [playable(source="soundcloud")]

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch_list)
    result = await audio.load_tracks("scsearch:test")
    assert result.tracks[0].source is Source.SOUNDCLOUD

    async def fetch_http(query: str) -> list[wavelink.Playable]:
        del query
        return [playable(source="http", stream=True)]

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch_http)
    result = await audio.load_tracks("https://radio.example/stream")
    assert result.tracks[0].source is Source.RADIO

    playlist = wavelink.Playlist(
        {
            "info": {"name": "List", "selectedTrack": -1},
            "pluginInfo": {},
            "tracks": [playable("spotify", source="spotify").raw_data],
        }
    )

    async def fetch_playlist(query: str) -> wavelink.Playlist:
        del query
        return playlist

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch_playlist)
    result = await audio.load_tracks("spotify-url")
    assert result.playlist_name == "List"
    assert result.tracks[0].source is Source.SPOTIFY

    for source_name, expected in (
        ("applemusic", Source.APPLE_MUSIC),
        ("tidal", Source.TIDAL),
        ("bandcamp", Source.BANDCAMP),
    ):

        async def fetch_provider(
            query: str, *, provider: str = source_name
        ) -> list[wavelink.Playable]:
            del query
            return [playable(provider, source=provider)]

        monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch_provider)
        result = await audio.load_tracks(f"{source_name}-url")
        assert result.tracks[0].source is expected


async def test_audio_load_failure_and_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    audio = backend()
    with pytest.raises(AudioBackendError):
        await audio.load_tracks("test")
    audio._ready = True

    async def fail(query: str) -> list[wavelink.Playable]:
        del query
        raise RuntimeError("failure")

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fail)
    with pytest.raises(MediaUnavailableError):
        await audio.load_tracks("test")


async def test_audio_player_controls_and_events(monkeypatch: pytest.MonkeyPatch) -> None:
    del monkeypatch
    audio = backend()
    player = FakeWavelinkPlayer(5)

    async def channel_connect(**kwargs: Any) -> FakeWavelinkPlayer:
        del kwargs
        return player

    channel = SimpleNamespace(id=5, connect=channel_connect)
    await audio.connect(1, channel)
    audio._ready = True
    track = audio._track(playable())
    await audio.play(1, track, 70)
    await audio.pause(1, True)
    await audio.seek(1, 500)
    await audio.set_volume(1, 50)
    assert audio.is_connected(1) is True
    assert audio.channel_id(1) == 5
    assert audio.position_ms(1) == 500
    assert audio.is_paused(1) is True
    await audio.stop(1)

    events: list[tuple[int, PlaybackEndReason, str | None]] = []

    async def handler(guild_id: int, reason: PlaybackEndReason, key: str | None) -> None:
        events.append((guild_id, reason, key))

    audio.set_event_handler(handler)
    event_player = SimpleNamespace(guild=SimpleNamespace(id=1))
    event_track = playable()
    await audio._on_track_end(
        SimpleNamespace(
            player=event_player, reason="finished", original=event_track, track=event_track
        )
    )
    await audio._on_track_exception(SimpleNamespace(player=event_player, track=event_track))
    assert [event[1] for event in events] == [PlaybackEndReason.FINISHED]
    await audio._on_track_end(
        SimpleNamespace(
            player=event_player, reason="finished", original=event_track, track=event_track
        )
    )
    await audio._on_track_stuck(SimpleNamespace(player=event_player, track=event_track))
    assert [event[1] for event in events] == [
        PlaybackEndReason.FINISHED,
        PlaybackEndReason.LOAD_FAILED,
        PlaybackEndReason.STUCK,
    ]
    await audio.disconnect(1)
    assert audio.is_connected(1) is False
    with pytest.raises(PlayerStateError):
        await audio.pause(1, True)


async def test_delayed_end_uses_event_track_instead_of_replacement_original() -> None:
    audio = backend()
    ended = playable("ended")
    replacement = playable("replacement")
    event_player = SimpleNamespace(guild=SimpleNamespace(id=1), _previous=replacement)
    events: list[tuple[int, PlaybackEndReason, str | None]] = []

    async def handler(guild_id: int, reason: PlaybackEndReason, key: str | None) -> None:
        events.append((guild_id, reason, key))

    audio.set_event_handler(handler)
    # Use Wavelink's actual payload: `original` is read from the player, not the event.
    payload = wavelink.TrackEndEventPayload(event_player, ended, "replaced")  # type: ignore[arg-type]
    assert payload.original is replacement
    await audio._on_track_end(payload)
    assert events == [(1, PlaybackEndReason.REPLACED, ended.encoded)]


async def test_audio_refreshes_soundcloud_track_before_playback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = backend()
    player = FakeWavelinkPlayer(5)

    async def channel_connect(**kwargs: Any) -> FakeWavelinkPlayer:
        del kwargs
        return player

    await audio.connect(1, SimpleNamespace(id=5, connect=channel_connect))
    audio._ready = True
    original = playable("soundcloud-id", source="soundcloud")
    fresh_data = dict(original.raw_data)
    fresh_data["encoded"] = "fresh-encoded"
    fresh = wavelink.Playable(fresh_data)

    async def fetch_tracks(query: str) -> list[wavelink.Playable]:
        assert query == original.uri
        return [fresh]

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch_tracks)
    track = audio._track(original)
    await audio.play(1, track, 70)
    assert player.played.encoded == fresh.encoded

    events: list[tuple[int, PlaybackEndReason, str | None]] = []

    async def handler(guild_id: int, reason: PlaybackEndReason, key: str | None) -> None:
        events.append((guild_id, reason, key))

    audio.set_event_handler(handler)
    event_player = SimpleNamespace(guild=SimpleNamespace(id=1))
    await audio._on_track_end(
        SimpleNamespace(player=event_player, reason="finished", original=fresh, track=fresh)
    )
    assert events[-1][2] == original.encoded


async def test_audio_soundcloud_refresh_does_not_reuse_wavelink_request_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = backend()
    original = playable("soundcloud-id", source="soundcloud")
    fresh_data = dict(original.raw_data, encoded="fresh-encoded")
    requests: list[str] = []

    async def fetch_tracks(query: str) -> dict[str, Any]:
        requests.append(query)
        return {
            "loadType": "track",
            "data": original.raw_data if len(requests) == 1 else fresh_data,
        }

    async def connect(**kwargs: Any) -> dict[str, Any]:
        # Reproduce Pool.connect's cache configuration without a live node.
        if kwargs.get("cache_capacity"):
            wavelink.Pool.cache(kwargs["cache_capacity"])
        return {}

    monkeypatch.setattr(wavelink.Pool, "_Pool__cache", None)
    wavelink.Pool.cache(100)
    monkeypatch.setattr(wavelink.Pool, "connect", connect)
    monkeypatch.setattr(
        wavelink.Pool, "get_node", lambda: SimpleNamespace(_fetch_tracks=fetch_tracks)
    )
    await audio.start(SimpleNamespace(add_listener=lambda *args: None))
    player = FakeWavelinkPlayer(5)
    audio._players[1] = player  # type: ignore[assignment]

    # Use the real Pool.fetch_tracks: mocking it would hide the cache bug.
    loaded = await audio.load_tracks(original.uri or "")
    await audio.play(1, loaded.tracks[0], 70)

    assert len(requests) == 2
    assert requests[0] == requests[1]
    assert player.played.encoded == "fresh-encoded"


async def test_audio_logs_lavalink_track_exception_details(
    caplog: pytest.LogCaptureFixture,
) -> None:
    audio = backend()
    await audio._on_track_exception(
        SimpleNamespace(
            player=SimpleNamespace(guild=SimpleNamespace(id=42)),
            track=playable(source="soundcloud"),
            exception={
                "message": "Something broke when playing the track.",
                "severity": "fault",
                "cause": "java.io.IOException: Invalid status code for soundcloud stream: 404",
            },
        )
    )

    assert "guild 42" in caplog.text
    assert "title='Song' source=soundcloud severity=fault" in caplog.text
    assert "message=Something broke when playing the track." in caplog.text
    assert (
        "cause=java.io.IOException: Invalid status code for soundcloud stream: 404" in caplog.text
    )


async def test_audio_refreshes_radio_stream_before_playback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = backend()
    player = FakeWavelinkPlayer(5)

    async def channel_connect(**kwargs: Any) -> FakeWavelinkPlayer:
        del kwargs
        return player

    await audio.connect(1, SimpleNamespace(id=5, connect=channel_connect))
    audio._ready = True
    original = playable("radio-id", source="http", stream=True)
    fresh_data = dict(original.raw_data)
    fresh_data["encoded"] = "fresh-radio-encoded"
    fresh = wavelink.Playable(fresh_data)

    async def fetch_tracks(query: str) -> list[wavelink.Playable]:
        assert query == original.uri
        return [fresh]

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch_tracks)
    track = audio._track(original)
    await audio.play(1, track, 70)

    assert player.played.encoded == fresh.encoded


async def test_audio_tracks_node_disconnect_and_restores_unresumed_players() -> None:
    audio = backend()
    player = FakeWavelinkPlayer(5)
    current = playable("radio-id", source="http", stream=True)
    player.current = current
    audio._players[1] = player  # type: ignore[assignment]
    audio._ready = True

    await audio._on_node_disconnected(SimpleNamespace(node=SimpleNamespace(identifier="node")))
    assert audio.is_ready() is False
    with pytest.raises(AudioBackendError, match="reconnecting"):
        await audio.stop(1)

    await audio._on_node_ready(SimpleNamespace(resumed=False))

    assert audio.is_ready() is True
    assert player.voice_update_count == 1
    assert player.played is current
    assert player.play_kwargs["start"] == 0
    assert player.play_kwargs["add_history"] is False


async def test_audio_preserves_resumed_lavalink_players() -> None:
    audio = backend()
    player = FakeWavelinkPlayer(5)
    audio._players[1] = player  # type: ignore[assignment]

    await audio._on_node_ready(SimpleNamespace(resumed=True))

    assert audio.is_ready() is True
    assert player.voice_update_count == 0


def event_track(played: wavelink.Playable, position: int) -> wavelink.Playable:
    # Lavalink calls encodeTrack again for events; its encoding includes position.
    return wavelink.Playable(
        {
            **played.raw_data,
            "encoded": f"{played.encoded}-position-{position}",
            "info": {**played.raw_data["info"], "position": position},
            "userData": dict(played.extras),
        }
    )


async def test_natural_end_with_changed_encoding_advances_real_backend_queue() -> None:
    audio = backend()
    audio._ready = True
    transport = FakeWavelinkPlayer(5)
    audio._players[1] = transport  # type: ignore[assignment]
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        FakePlaybackControls(),
        GuildSettings(guild_id=1),
        queue_limit=10,
    )
    tracks = tuple(audio._track(playable(str(index), source="spotify")) for index in range(4))

    async def handler(guild: int, reason: PlaybackEndReason, key: str | None) -> None:
        assert guild == 1
        await player.handle_track_end(reason, key)

    audio.set_event_handler(handler)
    try:
        await player.enqueue(ResolveResult(tracks), 33)
        for index in range(4):
            assert (await player.snapshot()).current == tracks[index]
            ended = transport.played
            transport._previous = playable("unrelated-replacement")
            await audio._on_track_end(
                wavelink.TrackEndEventPayload(
                    SimpleNamespace(guild=SimpleNamespace(id=1), _previous=transport._previous),
                    event_track(ended, 180_000),
                    "finished",
                )
            )  # type: ignore[arg-type]
        assert (await player.snapshot()).current is None
    finally:
        await player.leave()


async def test_repeated_track_ignores_old_attempt_and_accepts_late_stop_acknowledgement() -> None:
    audio = backend()
    audio._ready = True
    transport = FakeWavelinkPlayer(5)
    audio._players[1] = transport  # type: ignore[assignment]
    track = audio._track(playable("repeat", source="spotify"))
    events: list[tuple[int, PlaybackEndReason, str | None]] = []

    async def handler(guild: int, reason: PlaybackEndReason, key: str | None) -> None:
        events.append((guild, reason, key))

    audio.set_event_handler(handler)
    payload_player = SimpleNamespace(guild=SimpleNamespace(id=1))
    await audio.play(1, track, 75)
    first = transport.played
    await audio.stop(1)
    await audio.play(1, track, 75)
    second = transport.played
    assert first.extras.dizzybot_playback_token != second.extras.dizzybot_playback_token
    assert dict(track.backend_data.extras) == {}
    await audio._on_track_end(
        SimpleNamespace(player=payload_player, track=event_track(first, 999), reason="stopped")
    )
    await audio._on_track_end(
        SimpleNamespace(player=payload_player, track=event_track(first, 1000), reason="finished")
    )
    await audio._on_track_end(
        SimpleNamespace(player=payload_player, track=event_track(second, 1000), reason="finished")
    )
    assert events == [
        (1, PlaybackEndReason.STOPPED, track.backend_key),
        (1, PlaybackEndReason.FINISHED, track.backend_key),
    ]


async def test_exception_and_end_at_different_positions_advance_once() -> None:
    audio = backend()
    audio._ready = True
    transport = FakeWavelinkPlayer(5)
    audio._players[1] = transport  # type: ignore[assignment]
    original = playable(source="spotify")
    await audio.play(1, audio._track(original), 75)
    events = []

    async def handler(guild: int, reason: PlaybackEndReason, key: str | None) -> None:
        events.append((guild, reason, key))

    audio.set_event_handler(handler)
    payload_player = SimpleNamespace(guild=SimpleNamespace(id=1))
    await audio._on_track_exception(
        SimpleNamespace(player=payload_player, track=event_track(transport.played, 50))
    )
    await audio._on_track_end(
        SimpleNamespace(
            player=payload_player, track=event_track(transport.played, 100), reason="finished"
        )
    )
    assert events == [(1, PlaybackEndReason.LOAD_FAILED, original.encoded)]


async def test_prepared_mirror_is_used_and_keeps_spotify_queue_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio = backend()
    audio._ready = True
    transport = FakeWavelinkPlayer(5)
    audio._players[1] = transport  # type: ignore[assignment]
    track = audio._track(playable("spotify", source="spotify"))
    track.backend_data.extras = {"requester": 42}
    mirror = playable("mirror", source="youtube")

    async def fetch(identifier: str) -> list[wavelink.Playable]:
        assert identifier == "dizzybot:prepare:" + track.backend_key
        return [mirror]

    monkeypatch.setattr(wavelink.Pool, "fetch_tracks", fetch)
    await audio.prepare(1, track)
    await audio.play(1, track, 75)
    assert transport.played.encoded == mirror.encoded
    assert transport.played.extras.requester == 42
    assert (
        audio._backend_key(SimpleNamespace(track=event_track(transport.played, 1000)))
        == track.backend_key
    )
    await audio.prepare(1, track)
    key, prepared, when = audio._prepared_tracks[1]
    audio._prepared_tracks[1] = (key, prepared, when - 121)
    await audio.play(1, track, 75)
    assert transport.played.encoded == track.backend_key


async def test_skip_after_server_finished_preserves_next_occurrence_of_same_song() -> None:
    audio = backend()
    audio._ready = True
    transport = FakeWavelinkPlayer(5)
    audio._players[1] = transport  # type: ignore[assignment]
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        FakePlaybackControls(),
        GuildSettings(guild_id=1),
        queue_limit=10,
    )
    same = audio._track(playable("same", source="spotify"))
    following = audio._track(playable("following", source="spotify"))

    async def handler(guild: int, reason: PlaybackEndReason, key: str | None) -> None:
        await player.handle_track_end(reason, key)

    audio.set_event_handler(handler)
    payload_player = SimpleNamespace(guild=SimpleNamespace(id=1))
    try:
        await player.enqueue(ResolveResult((same, same, following)), 33)
        first = transport.played
        transport.current = None  # WebSocket cleared it; the natural end callback is still pending.
        await player.skip()
        second = transport.played
        await audio._on_track_end(
            SimpleNamespace(
                player=payload_player, track=event_track(first, 1000), reason="finished"
            )
        )
        await audio._on_track_end(
            SimpleNamespace(
                player=payload_player, track=event_track(second, 1000), reason="finished"
            )
        )
        assert (await player.snapshot()).current == following
        assert not player._ignored_end_events
    finally:
        await player.leave()
