from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# Formats a file or release can have. "issue" is the base unit: a comic issue or a manga chapter.
FORMATS = ["issue", "tpb", "volume", "hardcover", "omnibus"]
DEFAULT_RANKING = ["issue", "tpb", "volume", "hardcover", "omnibus"]


def now() -> datetime:
    return datetime.now(timezone.utc)


def naive_now() -> datetime:
    """Now in UTC without a zone, as SQLite gives dates back."""
    return now().replace(tzinfo=None)


def sort_key(number: str) -> float | None:
    try:
        return float(number)
    except (TypeError, ValueError):
        return None


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    pw_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="user")  # admin | user


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class FormatProfile(Base):
    __tablename__ = "format_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    ranking: Mapped[list] = mapped_column(JSON, default=lambda: list(DEFAULT_RANKING))  # worst to best
    cutoff: Mapped[str] = mapped_column(String(16), default="omnibus")  # stop upgrading at this format
    upgrade: Mapped[bool] = mapped_column(Boolean, default=True)

    def rank(self, fmt: str) -> int:
        return self.ranking.index(fmt) if fmt in self.ranking else -1


class Series(Base):
    __tablename__ = "series"
    __table_args__ = (UniqueConstraint("provider", "provider_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # comic | manga
    title: Mapped[str] = mapped_column(String(256))
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(128), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    provider: Mapped[str] = mapped_column(String(16))
    provider_id: Mapped[str] = mapped_column(String(64))
    monitored: Mapped[bool] = mapped_column(Boolean, default=False)  # the series switch; issues keep their ticks
    # Whether issues that appear later get a tick. Empty only in rows from before this column.
    monitor_new: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    refreshed: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # last looked at
    refreshed_full: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # last read in full
    source_issue_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    profile_id: Mapped[int | None] = mapped_column(ForeignKey("format_profiles.id"), nullable=True)
    suwayomi_manga_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    aliases: Mapped[str | None] = mapped_column(Text, nullable=True)  # other names, one per line
    authors: Mapped[str | None] = mapped_column(Text, nullable=True)
    # How the link to a Suwayomi source stands. wanted: to be looked for. auto: CorgArr linked it. hand: a person
    # did. unsure: a person has to choose. none: not found. off: a person unlinked it. Empty: from before this
    # was kept; such a series is left alone until someone asks.
    link_state: Mapped[str | None] = mapped_column(String(8), nullable=True)
    link_info: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {"note", "options"}
    link_checked: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    dropped_editions: Mapped[str | None] = mapped_column(Text, nullable=True)  # source keys an admin removed, one per line

    profile: Mapped[FormatProfile | None] = relationship()
    @property
    def names(self) -> list[str]:
        """The title, then the other names."""
        return [self.title, *(self.aliases or "").splitlines()]

    issues: Mapped[list["Issue"]] = relationship(back_populates="series", cascade="all, delete-orphan")
    editions: Mapped[list["Edition"]] = relationship(back_populates="series", cascade="all, delete-orphan")


class Issue(Base):
    __tablename__ = "issues"
    __table_args__ = (UniqueConstraint("series_id", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    number: Mapped[str] = mapped_column(String(32))
    sort: Mapped[float | None] = mapped_column(Float, nullable=True)
    title: Mapped[str | None] = mapped_column(String(256), nullable=True)
    release_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    monitored: Mapped[bool] = mapped_column(Boolean, default=False)

    series: Mapped[Series] = relationship(back_populates="issues")


class Edition(Base):
    """A collected release: manga volume, trade paperback, hardcover or omnibus."""

    __tablename__ = "editions"
    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    format: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(256))
    number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # A printing with its own numbering: "2-in-1" no. 4 holds volumes 7 and 8. None: the standard one.
    version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # True: a person set the contents. False: they follow the source. Empty: from before this was kept.
    by_hand: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    source_key: Mapped[str | None] = mapped_column(String(64), nullable=True)  # what the source calls it: "volume:3"

    series: Mapped[Series] = relationship(back_populates="editions")
    issue_links: Mapped[list["EditionIssue"]] = relationship(cascade="all, delete-orphan")

    @property
    def issue_ids(self) -> list[int]:
        return [link.issue_id for link in self.issue_links]


class EditionIssue(Base):
    __tablename__ = "edition_issues"
    edition_id: Mapped[int] = mapped_column(ForeignKey("editions.id"), primary_key=True)
    issue_id: Mapped[int] = mapped_column(ForeignKey("issues.id"), primary_key=True)


class LibraryFile(Base):
    __tablename__ = "library_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(String(1024), unique=True)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"), nullable=True, index=True)
    edition_id: Mapped[int | None] = mapped_column(ForeignKey("editions.id"), nullable=True, index=True)
    format: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))  # pack | suwayomi | scan
    size: Mapped[int] = mapped_column(Integer, default=0)
    recycled: Mapped[bool] = mapped_column(Boolean, default=False)
    added: Mapped[datetime] = mapped_column(DateTime, default=now)


class Request(Base):
    __tablename__ = "requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"), nullable=True)
    edition_id: Mapped[int | None] = mapped_column(ForeignKey("editions.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|denied|available
    created: Mapped[datetime] = mapped_column(DateTime, default=now)

    user: Mapped[User] = relationship()
    series: Mapped[Series] = relationship()


class Torrent(Base):
    __tablename__ = "torrents"
    id: Mapped[int] = mapped_column(primary_key=True)
    infohash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(512), default="")
    state: Mapped[str] = mapped_column(String(16), default="loading")  # loading | indexed | gone (not in qBittorrent)
    save_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    for_series: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the automatic search that loaded it
    for_issue: Mapped[int | None] = mapped_column(Integer, nullable=True)  # one issue a person searched for
    added: Mapped[datetime] = mapped_column(DateTime, default=now)

    files: Mapped[list["TorrentFile"]] = relationship(back_populates="torrent", cascade="all, delete-orphan")


class TorrentFile(Base):
    __tablename__ = "torrent_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    torrent_id: Mapped[int] = mapped_column(ForeignKey("torrents.id"), index=True)
    index: Mapped[int] = mapped_column(Integer)  # file index inside the torrent, as qBittorrent numbers it
    path: Mapped[str] = mapped_column(String(1024))
    size: Mapped[int] = mapped_column(Integer, default=0)
    parsed_series: Mapped[str | None] = mapped_column(String(256), nullable=True)
    parsed_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    parsed_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parsed_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"), nullable=True, index=True)
    edition_id: Mapped[int | None] = mapped_column(ForeignKey("editions.id"), nullable=True, index=True)
    manual: Mapped[bool] = mapped_column(Boolean, default=False)  # match set by hand, never re-matched
    status: Mapped[str] = mapped_column(String(16), default="indexed")  # indexed | selected | imported
    progress: Mapped[float] = mapped_column(Float, default=0.0)

    torrent: Mapped[Torrent] = relationship(back_populates="files")


class Grab(Base):
    """One download in flight or finished, from any source."""

    __tablename__ = "grabs"
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(16))  # pack | suwayomi
    ref: Mapped[str] = mapped_column(String(64))  # torrent_file id | suwayomi chapter id
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id"), index=True)
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"), nullable=True)
    edition_id: Mapped[int | None] = mapped_column(ForeignKey("editions.id"), nullable=True)
    format: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | done | failed
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime, default=now)
    moved: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # when progress last went up


class Blocked(Base):
    """A release that is not used again."""

    __tablename__ = "blocked"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(256), unique=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    source: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text, default="")
    series_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime, default=now)


class History(Base):
    __tablename__ = "history"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    event: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)


class Collection(Base):
    """An ordered reading list that follows a story, an event or a writer across series."""

    __tablename__ = "collections"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(256), unique=True)
    created: Mapped[datetime] = mapped_column(DateTime, default=now)

    entries: Mapped[list["CollectionEntry"]] = relationship(
        back_populates="collection", cascade="all, delete-orphan", order_by="CollectionEntry.position")


class CollectionEntry(Base):
    """One step of a collection: a file of its own, or an issue or edition of the library."""

    __tablename__ = "collection_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    collection_id: Mapped[int] = mapped_column(ForeignKey("collections.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(512))
    issue_id: Mapped[int | None] = mapped_column(ForeignKey("issues.id"), nullable=True)
    edition_id: Mapped[int | None] = mapped_column(ForeignKey("editions.id"), nullable=True)
    path: Mapped[str | None] = mapped_column(String(1024), nullable=True)  # the entry's own file

    collection: Mapped[Collection] = relationship(back_populates="entries")


class Indexer(Base):
    __tablename__ = "indexers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # torznab | nyaa
    url: Mapped[str] = mapped_column(String(512))
    api_key: Mapped[str] = mapped_column(String(256), default="")
    categories: Mapped[str] = mapped_column(String(128), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class IndexerSeen(Base):
    """Releases already loaded or tried, so an automatic search never loads one twice."""

    __tablename__ = "indexer_seen"
    guid: Mapped[str] = mapped_column(String(512), primary_key=True)


class SeriesSearch(Base):
    """When the indexers were last searched for a series."""

    __tablename__ = "series_searches"
    series_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)


def log(db, event: str, message: str) -> None:
    db.add(History(event=event, message=message))
