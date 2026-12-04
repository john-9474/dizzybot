from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from dizzybot.defaults.controls import DefaultPlaybackControls
from dizzybot.defaults.permissions import DefaultPermissionPolicy
from dizzybot.defaults.player import DefaultGuildPlayer
from dizzybot.defaults.presenter import DefaultPresenter
from dizzybot.defaults.queue import DefaultQueue
from dizzybot.domain import GuildSettings, PlaybackEndReason, QueueSnapshot, ResolveResult, Source
from tests.fakes import (
    FakeAudioBackend,
    FakePlaybackControls,
    FakePresenter,
    FakeSettingsRepository,
    make_track,
)


class ObservedControls(FakePlaybackControls):
    def __init__(self) -> None:
        super().__init__()
        self.snapshots: asyncio.Queue[QueueSnapshot] = asyncio.Queue()
        self.fail_next = False

    async def update(self, guild_id: int, channel_id: int, snapshot: QueueSnapshot) -> None:
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("Temporary panel failure")
        await super().update(guild_id, channel_id, snapshot)
        self.snapshots.put_nowait(snapshot)

    async def next_snapshot(self) -> QueueSnapshot:
        return await asyncio.wait_for(self.snapshots.get(), timeout=1)


async def refreshing_player() -> tuple[DefaultGuildPlayer, FakeAudioBackend, ObservedControls]:
    audio = FakeAudioBackend()
    controls = ObservedControls()
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        controls,
        GuildSettings(guild_id=1),
        queue_limit=10,
        playback_refresh_interval_seconds=0.001,
    )
    await player.connect(SimpleNamespace(id=22), 33)
    return player, audio, controls


async def test_timer_refreshes_backend_position_without_a_command() -> None:
    player, audio, controls = await refreshing_player()
    try:
        await player.enqueue(ResolveResult((make_track(),)), 33)
        assert (await controls.next_snapshot()).position_ms == 0
        audio.positions[1] = 15_000
        assert (await controls.next_snapshot()).position_ms == 15_000
        audio.positions[1] = 30_000
        assert (await controls.next_snapshot()).position_ms == 30_000
        assert len(audio.played) == 1
    finally:
        await player.leave()


async def test_timer_edits_existing_discord_panel_with_new_playback_time() -> None:
    edited = asyncio.Event()
    message = SimpleNamespace(edit=AsyncMock(side_effect=lambda **_: edited.set()))
    channel = SimpleNamespace(send=AsyncMock(return_value=message))
    controls = DefaultPlaybackControls(
        SimpleNamespace(get_channel=lambda _: channel),
        FakeSettingsRepository(),
        DefaultPermissionPolicy(),
        DefaultPresenter(),
    )
    audio = FakeAudioBackend()
    player = DefaultGuildPlayer(
        1,
        audio,
        DefaultQueue(),
        FakePresenter(),
        controls,
        GuildSettings(guild_id=1),
        queue_limit=10,
        playback_refresh_interval_seconds=0.001,
    )
    try:
        await player.connect(SimpleNamespace(id=22), 33)
        await player.enqueue(ResolveResult((make_track(),)), 33)
        audio.positions[1] = 15_000
        await asyncio.wait_for(edited.wait(), timeout=1)
        channel.send.assert_awaited_once()
        assert message.edit.call_args.kwargs["embed"].fields[0].value == "0:15 / 3:00"
    finally:
        await player.leave()


async def test_timer_skips_paused_and_unavailable_playback_then_resumes() -> None:
    player, audio, controls = await refreshing_player()
    try:
        await player.enqueue(ResolveResult((make_track(),)), 33)
        await controls.next_snapshot()
        await player.pause()
        assert (await controls.next_snapshot()).paused is True
        await asyncio.sleep(0.01)
        assert controls.snapshots.empty()

        await player.resume()
        assert (await controls.next_snapshot()).paused is False
        audio.ready = False
        await asyncio.sleep(0.01)
        assert controls.snapshots.empty()
        audio.positions[1] = 25_000
        audio.ready = True
        assert (await controls.next_snapshot()).position_ms == 25_000
    finally:
        await player.leave()


@pytest.mark.parametrize("ending", ["stop", "leave", "finished", "idle"])
async def test_timer_stops_when_playback_ends(ending: str) -> None:
    player, audio, controls = await refreshing_player()
    try:
        track = make_track()
        await player.enqueue(ResolveResult((track,)), 33)
        await controls.next_snapshot()
        if ending == "stop":
            await player.stop()
        elif ending == "leave":
            await player.leave()
        elif ending == "finished":
            await player.handle_track_end(PlaybackEndReason.FINISHED, track.backend_key)
        else:
            await player.update_settings(GuildSettings(guild_id=1, idle_timeout_seconds=0))
            await controls.next_snapshot()
            await player.update_human_presence(False)
        await asyncio.sleep(0.01)
        assert controls.snapshots.empty()
        assert (await player.snapshot()).current is None
        assert controls.cleared
        assert len(audio.played) == 1
    finally:
        await player.leave()


async def test_timer_follows_next_song_and_stops_for_live_streams() -> None:
    player, audio, controls = await refreshing_player()
    try:
        first, second = make_track("first"), make_track("second")
        radio = make_track("radio", source=Source.RADIO, stream=True, seekable=False)
        await player.enqueue(ResolveResult((first, second, radio)), 33)
        await controls.next_snapshot()
        await player.skip()
        assert (await controls.next_snapshot()).current == second
        audio.positions[1] = 10_000
        refreshed = await controls.next_snapshot()
        assert refreshed.current == second
        assert refreshed.position_ms == 10_000
        await player.skip()
        assert (await controls.next_snapshot()).current == radio
        await asyncio.sleep(0.01)
        assert controls.snapshots.empty()
        await player.previous()
        assert (await controls.next_snapshot()).current == second
        assert (await controls.next_snapshot()).current == second
    finally:
        await player.leave()


async def test_timer_recovers_after_a_panel_update_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    player, audio, controls = await refreshing_player()
    try:
        await player.enqueue(ResolveResult((make_track(),)), 33)
        await controls.next_snapshot()
        controls.fail_next = True
        audio.positions[1] = 40_000
        assert (await controls.next_snapshot()).position_ms == 40_000
        assert "Could not refresh playback position for guild 1" in caplog.text
    finally:
        await player.leave()
