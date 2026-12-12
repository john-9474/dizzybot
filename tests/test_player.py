from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from dizzybot.defaults.player import DefaultGuildPlayer, DefaultPlayerManager
from dizzybot.defaults.queue import DefaultQueue
from dizzybot.domain import (
    GuildSettings,
    PlaybackEndReason,
    Playlist,
    RadioMetadata,
    RepeatMode,
    ResolveResult,
    Source,
)
from dizzybot.errors import InvalidRequestError, PlayerStateError, QueueLimitError
from tests.fakes import (
    FakeAudioBackend,
    FakePlaybackControls,
    FakePresenter,
    FakeRadioMetadataProvider,
    FakeSettingsRepository,
    make_track,
)


def make_player(
    *,
    queue_limit: int = 10,
    idle_timeout: int = 300,
    stay_connected: bool = False,
) -> tuple[DefaultGuildPlayer, FakeAudioBackend, FakePresenter]:
    audio = FakeAudioBackend()
    presenter = FakePresenter()
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        presenter,
        FakePlaybackControls(),
        GuildSettings(
            guild_id=1,
            idle_timeout_seconds=idle_timeout,
            stay_connected=stay_connected,
        ),
        queue_limit=queue_limit,
    )
    return player, audio, presenter


async def connect(player: DefaultGuildPlayer) -> None:
    await player.connect(SimpleNamespace(id=22), 33)


async def test_player_enqueues_advances_and_isolates_state() -> None:
    player, audio, _ = make_player()
    await connect(player)
    first, second = make_track("first"), make_track("second")
    assert await player.enqueue(ResolveResult((first, second)), 33) == 2
    assert [call[1] for call in audio.played] == [first]
    await player.handle_track_end(PlaybackEndReason.FINISHED, first.backend_key)
    assert [call[1] for call in audio.played] == [first, second]
    snapshot = await player.snapshot()
    assert snapshot.current == second
    assert snapshot.upcoming == ()


async def test_next_track_preparation_does_not_block_controls_and_follows_queue_changes() -> None:
    class PreparingAudio(FakeAudioBackend):
        def __init__(self) -> None:
            super().__init__()
            self.started: asyncio.Queue[str] = asyncio.Queue()
            self.cancelled: asyncio.Queue[str] = asyncio.Queue()

        async def prepare(self, guild_id: int, track) -> None:
            assert guild_id == 1
            self.started.put_nowait(track.identifier)
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled.put_nowait(track.identifier)

    audio = PreparingAudio()
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        FakePlaybackControls(),
        GuildSettings(guild_id=1),
        queue_limit=10,
    )
    await connect(player)
    audio.positions[1] = 140_000
    first, second, urgent = (make_track(name) for name in ("first", "second", "urgent"))
    try:
        await player.enqueue(ResolveResult((first, second)), 33)
        assert await asyncio.wait_for(audio.started.get(), 1) == "second"
        assert (await asyncio.wait_for(player.snapshot(), 1)).current == first
        await player.enqueue(ResolveResult((urgent,)), 33, next_up=True)
        assert await asyncio.wait_for(audio.cancelled.get(), 1) == "second"
        assert await asyncio.wait_for(audio.started.get(), 1) == "urgent"
        await player.clear()
        assert await asyncio.wait_for(audio.cancelled.get(), 1) == "urgent"
        assert player._preparation_task is None
    finally:
        await player.leave()


async def test_preparation_waits_until_near_end_and_stops_on_disconnect() -> None:
    class PreparingAudio(FakeAudioBackend):
        async def prepare(self, guild_id: int, track) -> None:
            raise AssertionError("This long track is not near its end")

    audio = PreparingAudio()
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        FakePlaybackControls(),
        GuildSettings(guild_id=1),
        queue_limit=10,
    )
    await connect(player)
    await player.enqueue(ResolveResult((make_track("first"), make_track("second"))), 33)
    task = player._preparation_task
    await asyncio.sleep(0)
    assert task is not None and not task.done()
    await player.leave()
    await asyncio.sleep(0)
    assert task.cancelled()


async def test_skip_stop_clear_move_shuffle_repeat_and_leave() -> None:
    player, audio, _ = make_player()
    await connect(player)
    tracks = tuple(make_track(str(index)) for index in range(5))
    await player.enqueue(ResolveResult(tracks), 33)
    moved = await player.move(4, 1)
    assert moved == tracks[4]
    removed = await player.remove(2)
    assert removed == tracks[1]
    await player.set_repeat(RepeatMode.TRACK)
    skipped = await player.skip()
    assert skipped == tracks[0]
    assert audio.stopped == [1]
    await player.shuffle()
    assert await player.clear() == 2
    await player.stop()
    assert (await player.snapshot()).current is None
    await player.leave()
    assert player.is_connected() is False


async def test_player_controls_and_validation() -> None:
    player, audio, _ = make_player()
    with pytest.raises(PlayerStateError):
        await player.pause()
    await connect(player)
    track = make_track("track")
    await player.enqueue(ResolveResult((track,)), 33)
    await player.pause()
    assert audio.paused[1] is True
    with pytest.raises(PlayerStateError, match="already paused"):
        await player.pause()
    await player.resume()
    assert audio.paused[1] is False
    with pytest.raises(PlayerStateError, match="not paused"):
        await player.resume()
    await player.set_volume(0)
    await player.set_volume(100)
    assert audio.volumes[1] == 100
    with pytest.raises(InvalidRequestError):
        await player.set_volume(101)
    await player.seek(10_000)
    assert audio.positions[1] == 10_000
    with pytest.raises(InvalidRequestError):
        await player.seek(180_000)


async def test_shuffle_toggles_without_interrupting_playback_and_with_one_track(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    player, audio, _ = make_player()
    try:
        with pytest.raises(PlayerStateError):
            await player.shuffle()
        await connect(player)
        tracks = tuple(make_track(str(index)) for index in range(4))
        await player.enqueue(ResolveResult(tracks), 33)
        audio.positions[1] = 60_000
        await player.shuffle()
        shuffled = await player.snapshot()
        assert shuffled.shuffle_enabled is True
        assert shuffled.upcoming == tuple(reversed(tracks[1:]))
        assert shuffled.current == tracks[0]
        assert shuffled.position_ms == 60_000
        await player.clear()
        await player.shuffle()
        assert (await player.snapshot()).shuffle_enabled is False
        await player.shuffle()
        assert (await player.snapshot()).shuffle_enabled is True
        assert len(audio.played) == 1
    finally:
        await player.leave()


@pytest.mark.parametrize("next_up", [False, True])
async def test_new_playlist_disables_shuffle_and_restores_queue_order(
    monkeypatch: pytest.MonkeyPatch,
    next_up: bool,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    player, audio, _ = make_player()
    current, first, second = make_track("current"), make_track("first"), make_track("second")
    additions = (make_track("new-first"), make_track("new-second"))
    try:
        await connect(player)
        await player.enqueue(ResolveResult((current, first, second)), 33)
        await player.shuffle()
        assert (await player.snapshot()).upcoming == (second, first)
        audio.positions[1] = 30_000
        playlist = Playlist("New playlist", Source.YOUTUBE, additions)
        await player.enqueue(ResolveResult(additions, playlist=playlist), 33, next_up=next_up)
        snapshot = await player.snapshot()
        assert snapshot.shuffle_enabled is False
        assert snapshot.current == current
        assert snapshot.position_ms == 30_000
        assert snapshot.upcoming == (
            (*additions, first, second) if next_up else (first, second, *additions)
        )
        assert len(audio.played) == 1
    finally:
        await player.leave()


async def test_single_song_preserves_shuffle_setting() -> None:
    player, _, _ = make_player()
    try:
        await connect(player)
        await player.enqueue(ResolveResult((make_track("current"),)), 33)
        await player.shuffle()
        await player.enqueue(ResolveResult((make_track("new-song"),)), 33)
        assert (await player.snapshot()).shuffle_enabled is True
    finally:
        await player.leave()


async def test_rejected_playlist_preserves_shuffle_and_queue() -> None:
    player, _, _ = make_player(queue_limit=3)
    try:
        await connect(player)
        await player.enqueue(ResolveResult((make_track("current"), make_track("waiting"))), 33)
        await player.shuffle()
        before = await player.snapshot()
        additions = (make_track("new-first"), make_track("new-second"))
        with pytest.raises(QueueLimitError):
            await player.enqueue(
                ResolveResult(additions, playlist=Playlist("Too long", Source.YOUTUBE, additions)),
                33,
            )
        assert await player.snapshot() == before
    finally:
        await player.leave()


async def test_player_rejects_unseekable_and_queue_overflow() -> None:
    player, _, _ = make_player(queue_limit=1)
    await connect(player)
    with pytest.raises(QueueLimitError):
        await player.enqueue(ResolveResult((make_track("one"), make_track("two"))), 33)
    await player.enqueue(ResolveResult((make_track("one", seekable=False),)), 33)
    with pytest.raises(PlayerStateError, match="cannot be seeked"):
        await player.seek(1)


async def test_playnext_preserves_current_track_and_enforces_queue_limit() -> None:
    player, audio, _ = make_player(queue_limit=3)
    current, waiting, urgent = make_track("current"), make_track("waiting"), make_track("urgent")
    try:
        with pytest.raises(PlayerStateError, match="not connected"):
            await player.enqueue(ResolveResult((urgent,)), 33, next_up=True)
        await connect(player)
        await player.enqueue(ResolveResult((current, waiting)), 33)
        audio.positions[1] = 40_000
        assert await player.enqueue(ResolveResult((urgent,)), 33, next_up=True) == 1
        snapshot = await player.snapshot()
        assert snapshot.current == current
        assert snapshot.position_ms == 40_000
        assert snapshot.upcoming == (urgent, waiting)
        assert len(audio.played) == 1
        with pytest.raises(QueueLimitError):
            await player.enqueue(ResolveResult((make_track("overflow"),)), 33, next_up=True)
        assert (await player.snapshot()).upcoming == (urgent, waiting)
        await player.handle_track_end(PlaybackEndReason.FINISHED, current.backend_key)
        assert audio.played[-1][1] == urgent
    finally:
        await player.leave()


async def test_failed_tracks_notify_and_continue() -> None:
    player, audio, presenter = make_player()
    await connect(player)
    bad, good = make_track("bad", title="Bad"), make_track("good")
    audio.fail_titles.add("Bad")
    await player.enqueue(ResolveResult((bad, good)), 33)
    assert (await player.snapshot()).current == good
    assert presenter.notifications[0][1] == "Track failed"
    await player.handle_track_end(PlaybackEndReason.STUCK, good.backend_key)
    assert presenter.notifications[-1][1] == "Playback error"


@pytest.mark.parametrize("repeat", list(RepeatMode))
async def test_more_than_three_spotify_failures_keep_advancing(repeat: RepeatMode) -> None:
    player, audio, presenter = make_player()
    await connect(player)
    tracks = tuple(make_track(str(index), source=Source.SPOTIFY) for index in range(6))
    try:
        await player.enqueue(ResolveResult(tracks), 33)
        await player.set_repeat(repeat)
        await player.shuffle()
        for _ in range(5):
            current = (await player.snapshot()).current
            assert current is not None
            await player.handle_track_end(PlaybackEndReason.LOAD_FAILED, current.backend_key)
        snapshot = await player.snapshot()
        assert snapshot.current is not None
        assert snapshot.upcoming == ()
        assert len(audio.played) == 6
        assert len(presenter.notifications) == 5
        assert player._idle_task is None
        assert player.is_connected()
    finally:
        await player.leave()


async def test_failed_radio_reconnects_before_advancing_queue() -> None:
    player, audio, presenter = make_player()
    await connect(player)
    radio = make_track("radio", source=Source.RADIO, stream=True, seekable=False)
    following = make_track("following")
    await player.enqueue(ResolveResult((radio, following)), 33)

    await player.handle_track_end(PlaybackEndReason.LOAD_FAILED, radio.backend_key)

    snapshot = await player.snapshot()
    assert snapshot.current == radio
    assert snapshot.upcoming == (following,)
    assert [call[1] for call in audio.played] == [radio, radio]
    assert presenter.notifications[-1][1] == "Radio reconnected"


async def test_radio_metadata_updates_controls_and_clears_for_next_track() -> None:
    audio = FakeAudioBackend()
    controls = FakePlaybackControls()
    first_metadata = RadioMetadata(station_name="Test FM", now_playing="Artist - First")
    second_metadata = RadioMetadata(station_name="Test FM", now_playing="Artist - Second")

    class ChangingMetadataProvider(FakeRadioMetadataProvider):
        def __init__(self) -> None:
            super().__init__(first_metadata)
            self.second_started = asyncio.Event()
            self.release_second = asyncio.Event()

        async def fetch(self, url: str) -> RadioMetadata | None:
            self.urls.append(url)
            if len(self.urls) == 1:
                return first_metadata
            if len(self.urls) == 2:
                self.second_started.set()
                await self.release_second.wait()
                return second_metadata
            await asyncio.Event().wait()
            return None

    metadata_provider = ChangingMetadataProvider()
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        controls,
        GuildSettings(guild_id=1),
        queue_limit=10,
        radio_metadata=metadata_provider,
        radio_metadata_poll_interval_seconds=0.001,
    )
    await connect(player)
    radio = make_track("radio", source=Source.RADIO, stream=True, seekable=False)
    following = make_track("following")
    await player.enqueue(ResolveResult((radio, following)), 33)

    for _ in range(10):
        if (await player.snapshot()).radio_metadata is not None:
            break
        await asyncio.sleep(0)

    snapshot = await player.snapshot()
    assert snapshot.radio_metadata == first_metadata
    assert controls.updates[-1][2].radio_metadata == first_metadata

    await asyncio.wait_for(metadata_provider.second_started.wait(), timeout=1)
    metadata_provider.release_second.set()
    for _ in range(10):
        if (await player.snapshot()).radio_metadata == second_metadata:
            break
        await asyncio.sleep(0)
    assert (await player.snapshot()).radio_metadata == second_metadata
    assert all(url == radio.uri for url in metadata_provider.urls)

    await player.skip()
    snapshot = await player.snapshot()
    assert snapshot.current == following
    assert snapshot.radio_metadata is None
    await player.stop()


async def test_radio_advances_after_reconnect_limit_is_exhausted() -> None:
    player, audio, presenter = make_player()
    await connect(player)
    radio = make_track("radio", source=Source.RADIO, stream=True, seekable=False)
    following = make_track("following")
    await player.enqueue(ResolveResult((radio, following)), 33)

    for _ in range(player.RADIO_RETRY_LIMIT + 1):
        await player.handle_track_end(PlaybackEndReason.LOAD_FAILED, radio.backend_key)

    assert (await player.snapshot()).current == following
    assert [call[1] for call in audio.played] == [radio, radio, radio, radio, following]
    assert presenter.notifications[-1][1] == "Playback error"
    assert "3 reconnect attempts" in presenter.notifications[-1][2]


async def test_ignored_backend_event_does_not_skip_new_track() -> None:
    player, _, _ = make_player()
    await connect(player)
    first, second = make_track("first"), make_track("second")
    await player.enqueue(ResolveResult((first, second)), 33)
    await player.skip()
    await player.handle_track_end(PlaybackEndReason.REPLACED, first.backend_key)
    assert (await player.snapshot()).current == second


async def test_previous_replays_history_and_restores_interrupted_track() -> None:
    player, audio, _ = make_player()
    await connect(player)
    first, second = make_track("first"), make_track("second")
    await player.enqueue(ResolveResult((first, second)), 33)
    await player.skip()
    assert (await player.snapshot()).current == second

    assert await player.previous() == first
    snapshot = await player.snapshot()
    assert snapshot.current == first
    assert snapshot.upcoming == (second,)
    assert snapshot.queue_position == 1
    assert snapshot.queue_total == 2
    assert audio.played[-1][1] == first


async def test_unavailable_previous_does_not_ignore_natural_track_end() -> None:
    player, _, _ = make_player()
    await connect(player)
    track = make_track("only")
    await player.enqueue(ResolveResult((track,)), 33)
    with pytest.raises(InvalidRequestError, match="no previous"):
        await player.previous()
    await player.handle_track_end(PlaybackEndReason.FINISHED, track.backend_key)
    assert (await player.snapshot()).current is None


async def test_idle_disconnects_empty_or_humanless_player() -> None:
    player, _, presenter = make_player(idle_timeout=0)
    await connect(player)
    await asyncio.sleep(0.01)
    assert player.is_connected() is False
    assert presenter.notifications[-1][1] == "Disconnected"
    assert "no active playback" in presenter.notifications[-1][2]

    player, _, presenter = make_player(idle_timeout=0)
    await connect(player)
    await player.enqueue(ResolveResult((make_track(),)), 33)
    await player.update_human_presence(False)
    await asyncio.sleep(0.01)
    assert player.is_connected() is False
    assert "without any human listeners" in presenter.notifications[-1][2]


async def test_reconnect_resets_stale_empty_channel_presence_for_radio() -> None:
    player, _, presenter = make_player(idle_timeout=0)
    human = SimpleNamespace(bot=False)
    channel = SimpleNamespace(id=22, members=[human])

    await player.connect(channel, 33)
    await player.enqueue(ResolveResult((make_track(),)), 33)
    await player.update_human_presence(False)
    await asyncio.sleep(0.01)
    assert player.is_connected() is False

    await player.connect(channel, 33)
    radio = make_track("radio", stream=True, seekable=False)
    await player.enqueue(ResolveResult((radio,)), 33)
    await asyncio.sleep(0.01)

    assert player.is_connected() is True
    assert (await player.snapshot()).current == radio
    assert len(presenter.notifications) == 1


async def test_24_7_mode_suppresses_and_restores_empty_channel_timeout() -> None:
    player, _, presenter = make_player(idle_timeout=0, stay_connected=True)
    await connect(player)
    await player.update_human_presence(False)
    await asyncio.sleep(0.01)
    assert player.is_connected() is True

    await player.update_settings(
        GuildSettings(guild_id=1, idle_timeout_seconds=0, stay_connected=False)
    )
    await asyncio.sleep(0.01)
    assert player.is_connected() is False
    assert presenter.notifications[-1][1] == "Disconnected"


async def test_player_manager_creation_routing_settings_and_close() -> None:
    audio = FakeAudioBackend()
    settings = FakeSettingsRepository(GuildSettings(guild_id=0, default_volume=55))
    presenter = FakePresenter()
    manager = DefaultPlayerManager(
        audio,
        settings,
        presenter,
        FakePlaybackControls(),
        player_factory=DefaultGuildPlayer,
        queue_factory=DefaultQueue,
        queue_limit=5,
    )
    first, same, other = await asyncio.gather(
        manager.get_or_create(1), manager.get_or_create(1), manager.get_or_create(2)
    )
    assert first is same
    assert first is not other
    await first.connect(SimpleNamespace(id=10), 20)
    track = make_track()
    await first.enqueue(ResolveResult((track,)), 20)
    await audio.emit(1, PlaybackEndReason.FINISHED, track.backend_key)
    assert (await first.snapshot()).current is None
    assert manager.get(999) is None
    await manager.close()
    assert first.is_connected() is False
