from __future__ import annotations

import random
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import ClassVar

from dizzybot.contracts import BaseAudioBackend
from dizzybot.domain import RandomMusicCategory, Track
from dizzybot.errors import MediaUnavailableError

RandomMusicLoader = Callable[[RandomMusicCategory, int], Awaitable[tuple[Track, ...]]]


class DefaultRandomMusicLoader:
    TRACKS_PER_BATCH = 5
    SEARCH_COUNT = 3
    RECENT_TRACK_LIMIT = 500
    _SEARCH_TERMS: ClassVar[dict[RandomMusicCategory, tuple[str, ...]]] = {
        RandomMusicCategory.IRAQI: (
            "اغاني عراقية",
            "اغاني عراقية مشهورة",
            "اغاني عراقية طرب",
            "اغاني عراقية جديدة",
            "اغاني عراقية قديمة",
            "اغاني عراقية حماسية",
            "اغاني عراقية حزينة",
        ),
        RandomMusicCategory.ARABIC: (
            "اغاني عربية مشهورة",
            "اغاني عربية جديدة",
            "اغاني عربية طرب",
            "اغاني عربية حماسية",
            "arabic music hits",
            "اغاني عربية قديمة",
        ),
        RandomMusicCategory.FOREIGN: (
            "popular English songs",
            "English pop hits",
            "international music hits",
            "popular foreign songs",
            "classic rock hits",
            "dance pop hits",
        ),
    }

    def __init__(self, backend: BaseAudioBackend) -> None:
        self._backend = backend
        self._recent: dict[int, deque[str]] = defaultdict(
            lambda: deque(maxlen=self.RECENT_TRACK_LIMIT)
        )

    async def __call__(self, category: RandomMusicCategory, requester_id: int) -> tuple[Track, ...]:
        terms = self._SEARCH_TERMS[category]
        searches = random.sample(terms, k=min(self.SEARCH_COUNT, len(terms)))
        candidates: dict[str, Track] = {}
        for term in searches:
            try:
                loaded = await self._backend.load_tracks(f"scsearch:{term}")
            except Exception:
                continue
            for track in loaded.tracks:
                if not track.is_stream:
                    candidates.setdefault(track.identifier, track)

        recent = self._recent[requester_id]
        recent_ids = set(recent)
        fresh = [track for key, track in candidates.items() if key not in recent_ids]
        if not fresh and candidates:
            recent.clear()
            fresh = list(candidates.values())
        random.shuffle(fresh)
        selected = fresh[: self.TRACKS_PER_BATCH]
        if not selected:
            raise MediaUnavailableError(
                "ما حصلت أغاني متاحة بهالفئة على SoundCloud. راح أعيد المحاولة تلقائياً."
            )

        for track in selected:
            recent.append(track.identifier)
        return tuple(track.requested(requester_id) for track in selected)
