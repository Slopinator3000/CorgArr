"""Names of real torrents and of the files inside, as found on nyaa.si in December 2026."""
import pytest

from conftest import FakeQBit
from corgarr.models import Edition, EditionIssue, Issue, Series, Torrent, TorrentFile, sort_key
from corgarr.parsing import filename, release
from corgarr.sources import indexers, torrent_packs

MIB = 1024 ** 2


# Titles --------------------------------------------------------------------------------
@pytest.mark.parametrize("series, title, volumes, chapters", [
    ("Kaiju No. 8", "Kaiju No. 8 v01-15 + 119.1-129 (2021-2026) (Digital) (1r0n)", [(1, 15)], [(119.1, 129)]),
    ("Black Lagoon", "[Unpaid Ferryman] Black Lagoon v01-13, 112-118 (2008-2024) (Digital) (LuCaZ)", [(1, 13)], [(112, 118)]),
    ("Oshi no Ko", "[Oshi No Ko] v01-12 (2023-2025) (Digital) (1r0n)", [(1, 12)], []),
    ("Yuri Is My Job!", "Watashi no Yuri wa Oshigoto desu! / Yuri Is My Job! v01-14 (2019-2026) (Digital) (nao)", [(1, 14)], []),
    ("Naruto", "Naruto v01+72 (Colored) (Digital) (PZG)", [(1, 1), (72, 72)], []),
    ("Case Closed", "[drgn] Detective Conan aka Case Closed v001-v105 (Ongoing)", [(1, 105)], []),
    ("Berserk", "[Evil_Genius]Berserk_v38c336", [], [(336, 336)]),
    ("Maria no Danzai", "[MANGA] Maria no Danzai Chapter 1 to 46 PDF", [], [(1, 46)]),
    ("Cheese in the Trap", "[0v3r] Cheese in the Trap Season 1-4 (Chapters 0-300) (complete)", [], [(0, 300)]),
    ("Great Teacher Onizuka", "[Pajeet] Great Teacher Onizuka / GTO Volume 01-25 Complete [CBZ]", [(1, 25)], []),
    ("Boys Over Flowers Season 2", "Boys Over Flowers Season 2 v01-v13 (2017-2020) (Digital) (c1fi7)", [(1, 13)], []),
])
def test_titles(series, title, volumes, chapters):
    info = release.read(series, title)
    assert info and (info.volumes, info.chapters) == (volumes, chapters)


@pytest.mark.parametrize("series, title", [
    ("Spice and Wolf", "Spice and Wolf v01-07 [Yen Press] [Stick]"),  # the novels: no word says so
    ("Goblin Slayer", "Goblin Slayer - Volume 16 [Yen Press]"),
    ("Zatch Bell!", "Zatch Bell! 2 v01-07 (PDF) (2022 Sequel) (Scanlation)"),
    ("The Ancient Magus' Bride", "The Ancient Magus' Bride - Wizard's Blue (2020-2026) (Digital) (Rillant)"),
    ("Honzuki no Gekokujou", "Honzuki no Gekokujou | Ascendance of a Bookworm - Part 04 v01-07 (2025-2026) (Digital) (Kaos)"),
    ("JoJo's Bizarre Adventure", "JoJo's Bizarre Adventure - Part 5 - Golden Wind 124-140 (2023) (Digital) (suidana)"),
])
def test_titles_of_something_else(series, title):
    assert release.read(series, title) is None


def test_chapters_put_together_into_volumes_are_not_files_of_their_own():
    info = release.read("Ms. Natsume", "Ms. Natsume 001-006 as v01 + 007-011 (Digital-Compilation) (Oak)")
    assert info.volumes == [(1, 1)] and info.compiled == [(1, 6)]
    assert info.has_chapter(8) and not info.has_chapter(3)


def test_other_names_of_a_manga_count():
    title = "Hell's Paradise - Jigokuraku (2020-2022) (Digital) (1r0n)"
    assert release.read("Hell's Paradise", title) is None
    assert release.read("Hell's Paradise", title, ["Jigokuraku"]).whole_series
    assert release.read("The Apothecary Diaries", "Kusuriya no Hitorigoto v01-13 (Digital) (1r0n)", ["Kusuriya no Hitorigoto"])


# Files ---------------------------------------------------------------------------------
@pytest.mark.parametrize("path, series, fmt, number", [
    ("Centuria/Centuria 026 - Mother and Son (2024) (Digital) (Rillant).cbz", "Centuria", "issue", "26"),
    ("X/'Tis Time for 'Torture,' Princess/'Tis Time for 'Torture,' Princess 246 - Torture 246 (2024).cbz",
     "'Tis Time for 'Torture,' Princess", "issue", "246"),
    ("Flame Comics (EN)/Auto-Hunting With Clones/Chapter 129 - Tower of Odin Tour.cbz", "Auto-Hunting With Clones", "issue", "129"),
    ("Made in Abyss - (Chapters 72-74)/72 - Windows to Myth.cbz", "Made in Abyss", "issue", "72"),
    ("Solo Leveling v14 - Side Stories 1 (2025) (Digital) (1r0n).cbz", "Solo Leveling", "volume", "14"),
    ("Rose Guns Days Season 3 v01 (2017) (Digital) (LuCaZ).cbz", "Rose Guns Days Season 3", "volume", "1"),
    ("Umineko - Episode 4 - Alliance v03 (2-in-1 Edition) (2015).cbz", "Umineko - Episode 4 - Alliance", "omnibus", "3"),
    ("BLAME! Master Edition v01 (2016) (Digital) (danke-Empire).cbz", "BLAME!", "hardcover", "1"),
    ("Bleach - Digital Colored Comics v36 (2021) (KojoZero Scans).cbz", "Bleach", "volume", "36"),
    ("One Piece/One Piece v67 c657-667.rar", "One Piece", "volume", "67"),
    ("Oomuro-ke v01 c24.rar", "Oomuro-ke", "issue", "24"),
    ("Attack on Titan (Vol.27-34)/attackontitan_vol27.pdf", "Attack on Titan", "volume", "27"),
    ("Mushoku Tensei v26.1 (Digital).cbz", "Mushoku Tensei", "volume", "26.1"),
])
def test_files(path, series, fmt, number):
    got = filename.parse(path)
    assert (got.series, got.format, got.number) == (series, fmt, number)


def test_files_that_are_not_what_they_seem():
    assert filename.parse("Hero/Hero 024x1 (2021) (Digital).cbz").number is None  # an extra, not chapter 24
    assert filename.parse("Attack on Titan (Light Novel)/x_vol1.epub") is None
    assert filename.split_volumes(["a/X v02 c05-06.zip", "a/X v02 c07.zip", "a/X v03 c08-11.zip"]) == {"a/X v02 c05-06.zip", "a/X v02 c07.zip"}


# Choosing ------------------------------------------------------------------------------
@pytest.fixture()
def manga(db):
    """Twelve chapters in two volumes; the source does not say what volume 2 holds."""
    s = Series(kind="manga", title="Witch Hat Atelier", aliases="Tongari Boushi no Atelier", year=2016, provider="t", provider_id="9",
               monitored=True)
    s.issues = [Issue(number=str(n), sort=sort_key(str(n)), monitored=True) for n in range(1, 13)]
    s.editions = [Edition(format="volume", title=f"Vol. {n}", number=str(n)) for n in (1, 2)]
    db.add(s)
    db.flush()
    s.editions[0].issue_links = [EditionIssue(issue_id=i.id) for i in s.issues[:6]]
    db.commit()
    return s


def _pick(series, *offers):
    options = []
    for n, (title, size, seeders) in enumerate(offers):
        r = indexers.Release(1, "n", str(n), title, size=size, seeders=seeders)
        info = indexers.read(series, title)
        if info and indexers._acceptable(series, r, info):
            options.append((r, indexers.issues_in(series, info), info))
    return indexers._best(series, options, {i.id for i in series.issues[:6]})[0].title if options else None


def test_which_torrent(manga):
    plain = ("Witch Hat Atelier v01 (2019) (Digital) (LuCaZ)", 300 * MIB, 12)
    assert _pick(manga, ("Witch Hat Atelier v01 (Colored) (Digital) (X)", 300 * MIB, 90), plain) == plain[0]
    assert _pick(manga, ("Witch Hat Atelier 001-006 as v01 (Digital-Compilation) (Oak)", 300 * MIB, 90), plain) == plain[0]
    assert _pick(manga, ("Witch Hat Atelier 001-006 (2019) (Digital) (Oak)", 300 * MIB, 90), plain) == plain[0]
    assert _pick(manga, ("Tongari Boushi no Atelier v01 (2019) [Z]", 90 * MIB, 90), plain) == plain[0]
    assert _pick(manga, ("Witch Hat Atelier v01 (2019) (Digital) (Oak-JXL)", 200 * MIB, 90), plain) == plain[0]
    assert _pick(manga, ("Witch Hat Atelier v01 (2019)", 5 * MIB, 90)) is None  # far too small for a manga volume
    assert _pick(manga, ("Witch Hat Atelier v01 (2019) (Digital) [German]", 300 * MIB, 90), plain) == plain[0]
    # A dead one, or one that holds much less, does not win on quality.
    assert _pick(manga, ("Witch Hat Atelier v01 (Digital) (A)", 300 * MIB, 0), ("Witch Hat Atelier 001-006 [B]", 90 * MIB, 4)) \
        == "Witch Hat Atelier 001-006 [B]"


def test_deluxe_volume_one_is_not_volume_one(manga):
    info = indexers.read(manga, "Witch Hat Atelier - Deluxe Edition v01 (2025) (Digital) (1r0n)")
    assert info.special and indexers.issues_in(manga, info) == set()


def _load(db, tmp_path, names, name="Pack"):
    qb = FakeQBit(tmp_path / "dl", names)
    qb.added = True
    for r in qb.rows:
        r["size"] = 100 * MIB
    qb.info = lambda h: {"name": name, "save_path": qb.save_path}
    db.add(Torrent(infohash="d" * 40, state="loading"))
    db.commit()
    torrent_packs.index_pending(db, qb)


def test_which_file(db, manga, tmp_path):
    _load(db, tmp_path, ["Witch Hat Atelier v01 (Colored) (Digital).cbz", "Witch Hat Atelier v01 (2019) (Digital) (L).cbz",
                         "Tongari Boushi no Atelier v01 (2019) (Digital) (L) (f2).cbz", "Witch Hat Atelier v01 (2019) (Digital) (L) (f).cbz"])
    assert [c.title.split("(")[-1] for c in torrent_packs.candidates(db, manga)] == ["f2).cbz", "f).cbz", "L).cbz", "Digital).cbz"]


def test_a_name_tells_what_a_volume_holds(db, manga, tmp_path):
    _load(db, tmp_path, ["Witch Hat Atelier v02 c07-12.cbz"])
    db.expire_all()
    assert len(next(e for e in manga.editions if e.number == "2").issue_ids) == 6


def test_a_work_of_one_volume_needs_no_number(db, tmp_path):
    s = Series(kind="manga", title="Look Back", year=2021, provider="t", provider_id="8", monitored=True)
    s.issues, s.editions = [Issue(number="1", sort=1, monitored=True)], [Edition(format="volume", title="Vol. 1", number="1")]
    db.add(s)
    db.commit()
    _load(db, tmp_path, ["Look Back (2022) (Digital) (1r0n).cbz"])
    assert db.query(TorrentFile).one().edition_id == s.editions[0].id


def test_a_series_added_again_finds_its_two_in_one_books(db, manga, tmp_path):
    from corgarr.config import get_settings
    from corgarr.importer import pipeline
    from corgarr.models import LibraryFile

    folder = tmp_path / "library" / "manga" / "Witch Hat Atelier (2016)"
    folder.mkdir(parents=True)
    pipeline.require_library(db)
    (folder / "Witch Hat Atelier v01 (2-in-1).cbz").write_bytes(b"x")
    pipeline.scan_library(db, get_settings(db))
    edition = db.get(Edition, db.query(LibraryFile).one().edition_id)
    assert edition.version == "2-in-1" and len(edition.issue_ids) == 6


def test_a_whole_deluxe_or_omnibus_set_does_not_stand_in_for_the_volumes(manga):
    for title in ("Witch Hat Atelier Deluxe Edition (2019-2023) (Digital)", "Witch Hat Atelier Omnibus (2019-2023) (Digital)"):
        assert indexers.issues_in(manga, indexers.read(manga, title)) == set()
