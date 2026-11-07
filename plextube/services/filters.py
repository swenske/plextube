"""Per-channel title filters: regular expressions that decide which videos are downloaded."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..db.models import Channel, Video, VideoStatus

log = logging.getLogger("plextube.filters")

# Videos set aside by a filter carry this note: it tells them apart from the other ignored ones.
NOTE_PREFIX = "title filter: "

FLAGS = re.IGNORECASE


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def patterns(text: str | None) -> list[str]:
    """One pattern per non-empty line."""
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def normalize(text: str | None) -> str | None:
    """The form value as stored: one pattern per line, None when there is none."""
    lines = patterns(text)
    return "\n".join(lines) if lines else None


def errors(text: str | None) -> list[str]:
    out = []
    for pattern in patterns(text):
        try:
            re.compile(_nfc(pattern), FLAGS)
        except re.error as exc:
            out.append(f"{pattern}: {exc}")
    return out


def _compile(text: str | None) -> list[re.Pattern]:
    out = []
    for pattern in patterns(text):
        try:
            out.append(re.compile(_nfc(pattern), FLAGS))
        except re.error as exc:  # validated on save, so only a pattern a newer Python refuses
            log.warning("title filter %r ignored: %s", pattern, exc)
    return out


@dataclass
class TitleFilter:
    include: list[re.Pattern] = field(default_factory=list)
    exclude: list[re.Pattern] = field(default_factory=list)

    @classmethod
    def of(cls, channel: Channel) -> TitleFilter:
        return cls(_compile(channel.title_include), _compile(channel.title_exclude))

    def __bool__(self) -> bool:
        return bool(self.include or self.exclude)

    def reason(self, title: str | None) -> str | None:
        """Why the filters set this title aside (the video's note), None when it is downloaded."""
        title = _nfc(title or "")
        if self.include and not any(p.search(title) for p in self.include):
            return (NOTE_PREFIX + "matches no 'download only' pattern")[:255]
        for p in self.exclude:
            if p.search(title):
                return (NOTE_PREFIX + f"matches {p.pattern}")[:255]
        return None


def is_filtered(video: Video) -> bool:
    return bool(video.note and video.note.startswith(NOTE_PREFIX))


@dataclass
class Reapplied:
    ignored: int = 0  # waiting videos the filters now set aside
    restored: int = 0  # videos set aside on a previous save, queued again
    released: int = 0  # videos set aside by a check, forgotten so the next check looks at them again


def reapply(session: Session, channel: Channel) -> Reapplied:
    """Apply changed filters to the videos already listed.

    Waiting videos (new, queued, failed) the filters now exclude are ignored; downloaded ones are
    kept. Videos a filter had set aside and that now pass come back: those that already had an
    episode number (they were waiting when a filter caught them) are queued again, the others (a
    check set them aside from the listing, before reading their metadata) are forgotten, so that
    the next check handles them like any new video (backfill watermark, Shorts...).
    A video downloaded on request despite a filter keeps its note and is left alone.
    """
    from ..services.jobs import enqueue_download

    f = TitleFilter.of(channel)
    out = Reapplied()
    for v in list(channel.videos):
        if is_filtered(v):
            if v.status != VideoStatus.IGNORED or f.reason(v.title) is not None:
                continue
            if v.season is not None and v.episode is not None:
                v.status = VideoStatus.NEW
                v.note = None
                enqueue_download(session, v, priority=6)
                out.restored += 1
            else:
                channel.videos.remove(v)  # delete-orphan: deleted at the next flush
                out.released += 1
        elif v.status in (VideoStatus.NEW, VideoStatus.QUEUED, VideoStatus.FAILED):
            note = f.reason(v.title)
            if note:
                v.status = VideoStatus.IGNORED
                v.note = note
                out.ignored += 1
    return out
