from __future__ import annotations

import pytest

from dizzybot.defaults.random_music import DefaultRandomMusicLoader
from dizzybot.domain import BackendLoadResult, RandomMusicCategory, Source
from dizzybot.errors import MediaUnavailableError
from tests.fakes import FakeAudioBackend, make_track


async def test_random_music_loader_searches_soundcloud_and_deduplicates_results() -> None:
    backend = FakeAudioBackend()
    queries: list[str] = []
    backend.loaded = BackendLoadResult(
        (
            make_track("song-a", source=Source.SOUNDCLOUD),
            make_track("song-a", source=Source.SOUNDCLOUD),
            make_track("live", source=Source.SOUNDCLOUD, stream=True),
            make_track("song-b", source=Source.SOUNDCLOUD),
        )
    )
    original_load = backend.load_tracks

    async def record_query(identifier: str) -> BackendLoadResult:
        queries.append(identifier)
        return await original_load(identifier)

    backend.load_tracks = record_query
    loader = DefaultRandomMusicLoader(backend)

    tracks = await loader(RandomMusicCategory.IRAQI, 73)

    assert len(queries) == loader.SEARCH_COUNT
    assert all(query.startswith("scsearch:") for query in queries)
    assert {track.identifier for track in tracks} == {"song-a", "song-b"}
    assert all(track.requested_by == 73 for track in tracks)

    repeated_tracks = await loader(RandomMusicCategory.IRAQI, 73)
    assert {track.identifier for track in repeated_tracks} == {"song-a", "song-b"}


async def test_random_music_loader_reports_when_soundcloud_has_no_playable_results() -> None:
    backend = FakeAudioBackend()

    async def fail_query(_identifier: str) -> BackendLoadResult:
        raise RuntimeError("SoundCloud search unavailable")

    backend.load_tracks = fail_query
    loader = DefaultRandomMusicLoader(backend)

    with pytest.raises(MediaUnavailableError, match="SoundCloud"):
        await loader(RandomMusicCategory.FOREIGN, 73)
