import pytest

from dizzybot.defaults.queue import DefaultQueue
from dizzybot.domain import PlaybackEndReason, RepeatMode
from dizzybot.errors import InvalidRequestError
from tests.fakes import make_track


def test_queue_order_move_remove_clear_and_reset() -> None:
    queue = DefaultQueue()
    tracks = tuple(make_track(str(index)) for index in range(1, 5))
    queue.enqueue(tracks)
    assert queue.take_next() == tracks[0]
    assert queue.take_next() == tracks[0]
    assert queue.move(3, 1) == tracks[3]
    assert queue.upcoming() == (tracks[3], tracks[1], tracks[2])
    assert queue.remove(2) == tracks[1]
    assert queue.clear_upcoming() == 2
    queue.set_repeat_mode(RepeatMode.QUEUE)
    queue.reset()
    assert queue.current is None
    assert queue.upcoming() == ()
    assert queue.repeat_mode is RepeatMode.OFF


def test_stop_clears_playback_but_preserves_repeat_setting() -> None:
    queue = DefaultQueue()
    queue.enqueue((make_track(),))
    queue.take_next()
    queue.set_repeat_mode(RepeatMode.QUEUE)
    queue.stop()
    assert queue.current is None
    assert queue.upcoming() == ()
    assert queue.total_size == 0
    assert queue.repeat_mode is RepeatMode.QUEUE


@pytest.mark.parametrize("mode", [RepeatMode.OFF, RepeatMode.TRACK, RepeatMode.QUEUE])
def test_natural_completion_honours_repeat(mode: RepeatMode) -> None:
    queue = DefaultQueue()
    first, second = make_track("first"), make_track("second")
    queue.enqueue((first, second))
    queue.take_next()
    queue.set_repeat_mode(mode)
    queue.complete_current(PlaybackEndReason.FINISHED)
    expected = first if mode is RepeatMode.TRACK else second
    assert queue.take_next() == expected
    if mode is RepeatMode.QUEUE:
        assert queue.upcoming() == (first,)


def test_skip_never_repeats_and_invalid_positions_fail() -> None:
    queue = DefaultQueue()
    first, second = make_track("first"), make_track("second")
    queue.enqueue((first, second))
    queue.take_next()
    queue.set_repeat_mode(RepeatMode.TRACK)
    queue.complete_current(PlaybackEndReason.SKIPPED)
    assert queue.take_next() == second
    with pytest.raises(InvalidRequestError):
        queue.remove(0)
    with pytest.raises(InvalidRequestError):
        queue.move(1, 3)


def test_shuffle_preserves_all_tracks(monkeypatch: pytest.MonkeyPatch) -> None:
    queue = DefaultQueue()
    tracks = tuple(make_track(str(index)) for index in range(4))
    queue.enqueue(tracks)
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue.shuffle()
    assert queue.upcoming() == tuple(reversed(tracks))
    assert queue.shuffle_enabled is True
    queue.shuffle()
    assert queue.upcoming() == tracks
    assert queue.shuffle_enabled is False


def test_shuffle_restores_remaining_order_after_playback_removals_and_additions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue = DefaultQueue()
    tracks = tuple(make_track(str(index)) for index in range(6))
    queue.enqueue(tracks[:4])
    assert queue.take_next() == tracks[0]
    queue.shuffle()
    assert queue.current == tracks[0]
    assert queue.upcoming() == (tracks[3], tracks[2], tracks[1])
    queue.complete_current(PlaybackEndReason.FINISHED)
    assert queue.take_next() == tracks[3]
    assert queue.remove(1) == tracks[2]
    queue.enqueue(tracks[4:])
    assert queue.shuffle_enabled is True
    assert queue.upcoming() == (tracks[5], tracks[4], tracks[1])
    queue.shuffle()
    assert queue.current == tracks[3]
    assert queue.upcoming() == (tracks[1], tracks[4], tracks[5])


def test_shuffle_tracks_duplicate_occurrences_independently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue = DefaultQueue()
    duplicate, middle, last = make_track("duplicate"), make_track("middle"), make_track("last")
    queue.enqueue((make_track("current"), duplicate, middle, duplicate, last))
    queue.take_next()
    queue.shuffle()
    assert queue.remove(2) == duplicate
    queue.shuffle()
    assert queue.upcoming() == (duplicate, middle, last)


def test_shuffle_restores_manual_order_and_respects_clear(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue = DefaultQueue()
    first, second, third = make_track("first"), make_track("second"), make_track("third")
    queue.enqueue((first, second, third))
    queue.move(3, 1)
    queue.shuffle()
    queue.move(1, 3)
    queue.shuffle()
    assert queue.upcoming() == (third, first, second)
    queue.shuffle()
    assert queue.clear_upcoming() == 3
    queue.enqueue((first, second))
    queue.shuffle()
    assert queue.upcoming() == (first, second)


@pytest.mark.parametrize("mode", [RepeatMode.TRACK, RepeatMode.QUEUE])
def test_shuffle_repeat_and_previous_preserve_each_occurrence(
    monkeypatch: pytest.MonkeyPatch,
    mode: RepeatMode,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue = DefaultQueue()
    first, second, third = make_track("first"), make_track("second"), make_track("third")
    queue.enqueue((first, second, third))
    queue.take_next()
    queue.set_repeat_mode(mode)
    queue.shuffle()
    queue.complete_current(PlaybackEndReason.FINISHED)
    if mode is RepeatMode.TRACK:
        assert queue.take_next() == first
        queue.shuffle()
        assert queue.upcoming() == (second, third)
    else:
        assert queue.take_next() == third
        assert queue.take_previous() == first
        queue.shuffle()
        assert queue.upcoming() == (third, second)


@pytest.mark.parametrize("ending", ["stop", "reset", "exhausted"])
def test_shuffle_clears_when_session_ends(ending: str) -> None:
    queue = DefaultQueue()
    queue.enqueue((make_track(),))
    queue.take_next()
    queue.shuffle()
    if ending == "stop":
        queue.stop()
    elif ending == "reset":
        queue.reset()
    else:
        queue.complete_current(PlaybackEndReason.FINISHED)
        assert queue.take_next() is None
    assert queue.shuffle_enabled is False
    assert queue.upcoming() == ()


@pytest.mark.parametrize("shuffled", [False, True])
def test_playnext_prepends_in_order_and_survives_shuffle_changes(
    monkeypatch: pytest.MonkeyPatch,
    shuffled: bool,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue = DefaultQueue()
    current, first, second = make_track("current"), make_track("first"), make_track("second")
    urgent, urgent_two, later = make_track("urgent"), make_track("urgent-two"), make_track("later")
    queue.enqueue((current, first, second))
    queue.take_next()
    if shuffled:
        queue.shuffle()
    queue.enqueue((urgent, urgent_two), next_up=True)
    queue.enqueue((later,))
    assert queue.current == current
    assert queue.upcoming()[:2] == (urgent, urgent_two)
    queue.shuffle()
    assert queue.upcoming()[:2] == (urgent, urgent_two)
    if not shuffled:
        queue.shuffle()
    assert queue.upcoming() == (urgent, urgent_two, first, second, later)


def test_playnext_latest_request_is_first_and_priority_expires_after_playing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("random.shuffle", lambda values: values.reverse())
    queue = DefaultQueue()
    current, first, second = make_track("current"), make_track("first"), make_track("second")
    urgent, newest = make_track("urgent"), make_track("newest")
    queue.enqueue((current, first, second))
    queue.take_next()
    queue.enqueue((urgent,), next_up=True)
    queue.enqueue((newest,), next_up=True)
    assert queue.upcoming() == (newest, urgent, first, second)
    queue.set_repeat_mode(RepeatMode.QUEUE)
    queue.complete_current(PlaybackEndReason.FINISHED)
    assert queue.take_next() == newest
    queue.complete_current(PlaybackEndReason.FINISHED)
    assert queue.take_next() == urgent
    queue.shuffle()
    assert queue.upcoming() == (newest, current, second, first)


def test_previous_and_queue_progress() -> None:
    queue = DefaultQueue()
    first, second, third = make_track("first"), make_track("second"), make_track("third")
    queue.enqueue((first, second, third))
    assert queue.total_size == 3
    assert queue.take_next() == first
    assert queue.current_position == 1
    assert queue.can_go_previous is False

    queue.complete_current(PlaybackEndReason.SKIPPED)
    assert queue.take_next() == second
    assert queue.current_position == 2
    assert queue.can_go_previous is True
    assert queue.take_previous() == first
    assert queue.current_position == 1
    assert queue.upcoming() == (second, third)

    assert queue.remove(2) == third
    assert queue.total_size == 2
    assert queue.clear_upcoming() == 1
    assert queue.total_size == 1


def test_previous_with_repeat_queue_does_not_duplicate_track() -> None:
    queue = DefaultQueue()
    first, second = make_track("first"), make_track("second")
    queue.enqueue((first, second))
    queue.set_repeat_mode(RepeatMode.QUEUE)
    queue.take_next()
    queue.complete_current(PlaybackEndReason.FINISHED)
    assert queue.take_next() == second
    assert queue.current_position == 2
    assert queue.take_previous() == first
    assert queue.current_position == 1
    assert queue.upcoming() == (second,)


def test_failed_track_is_not_available_as_previous() -> None:
    queue = DefaultQueue()
    failed, good = make_track("failed"), make_track("good")
    queue.enqueue((failed, good))
    queue.take_next()
    queue.complete_current(PlaybackEndReason.LOAD_FAILED)
    assert queue.take_next() == good
    assert queue.total_size == 1
    assert queue.current_position == 1
    with pytest.raises(InvalidRequestError, match="no previous"):
        queue.take_previous()
