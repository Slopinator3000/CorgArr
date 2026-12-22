import pytest

from corgarr.parsing.filename import normalize, parse

CASES = [
    # path, series, number, format, year
    ("Batman 001 (2016) (Digital) (Zone-Empire).cbr", "Batman", "1", "issue", 2016),
    ("Batman v3 045 (2018) (Webrip) (The Last Kryptonian-DCP).cbz", "Batman", "45", "issue", 2018),
    ("Saga #12 (2013).cbz", "Saga", "12", "issue", 2013),
    ("Saga 054 (2018) (digital) (Son of Ultron-Empire).cbr", "Saga", "54", "issue", 2018),
    ("Spider-Man 2099 001 (1992).cbz", "Spider-Man 2099", "1", "issue", 1992),
    ("100 Bullets 050 (2004).cbr", "100 Bullets", "50", "issue", 2004),
    ("Y - The Last Man 001 (2002).cbz", "Y - The Last Man", "1", "issue", 2002),
    ("The Walking Dead 193 (2019) (Digital).cbz", "The Walking Dead", "193", "issue", 2019),
    ("Invincible 012.5 (2004).cbz", "Invincible", "12.5", "issue", 2004),
    ("Crossed 03 (of 09) (2009).cbz", "Crossed", "3", "issue", 2009),
    ("Batman/Batman 404 (1987).cbr", "Batman", "404", "issue", 1987),
    ("One Piece v001 (2003) (Digital) (AnHeroGold-Empire).cbz", "One Piece", "1", "volume", 2003),
    ("One Piece c1050.cbz", "One Piece", "1050", "issue", None),
    ("Chainsaw Man - Chapter 12.cbz", "Chainsaw Man", "12", "issue", None),
    ("Berserk Vol. 14 (Digital).cbz", "Berserk", "14", "volume", None),
    ("Vinland Saga v03 c015.cbz", "Vinland Saga", "15", "issue", None),
    ("Saga v01 (2012) (Digital TPB).cbz", "Saga", "1", "tpb", 2012),
    ("Saga TPB 03 (2014).cbz", "Saga", "3", "tpb", 2014),
    ("Invincible Compendium 2 (2013).cbr", "Invincible", "2", "omnibus", 2013),
    ("Absolute Sandman v2 (2007).cbz", "Absolute Sandman", "2", "volume", 2007),
    ("Sandman Absolute Edition v2 (2007).cbz", "Sandman", "2", "omnibus", 2007),
    ("Absolute Batman 003 (2025) (Digital).cbz", "Absolute Batman", "3", "issue", 2025),
    ("Batman - The Long Halloween (TPB) (2011).cbz", "Batman - The Long Halloween", None, "tpb", 2011),
    ("Hellboy Omnibus v01 (2018) (digital).cbz", "Hellboy", "1", "omnibus", 2018),
    ("Planetary HC Vol 2 (2010).cbr", "Planetary", "2", "hardcover", 2010),
    ("Other Book 001.cbz", "Other Book", "1", "issue", None),
    ("01_Vinland Saga c001.cbz", "Vinland Saga", "1", "issue", None),
    ("06_Infinite Crisis 01 (2005).cbz", "Infinite Crisis", "1", "issue", 2005),
    ("100 Bullets 050 (2004) (digital).cbz", "100 Bullets", "50", "issue", 2004),
    ("Flashpoint Digital Deluxe 03 (of 05) (2011) (4 covers) (.cbr", "Flashpoint Digital Deluxe", "3", "issue", 2011),
    ("Flashpoint Digital Deluxe 01 (of 05) (2011) (3 covers (HC).cbz", "Flashpoint Digital Deluxe", "1", "issue", 2011),
    ("The Walking Dead Deluxe 001 (2020) (Digital).cbz", "The Walking Dead Deluxe", "1", "issue", 2020),
    ("Batman Deluxe Edition v2 (2015).cbz", "Batman", "2", "hardcover", 2015),
    ("Watchmen TPB 01 (of 12) (1986).cbz", "Watchmen", "1", "issue", 1986),
    ("Absolute Batman (2024-)/#Annual 2025.cbz", "Absolute Batman Annual 2025", None, "issue", 2025),
    ("Absolute Batman (2024-)/#1 Noir Edition.cbz", "Absolute Batman", "1", "issue", None),
    ("Absolute Batman (2024-)/#10.cbz", "Absolute Batman", "10", "issue", None),
    ("Energon Universe Special 2024.cbz", "Energon Universe Special 2024", None, "issue", 2024),
    ("Batman Annual 2025 (2025) (Digital).cbz", "Batman Annual 2025", None, "issue", 2025),
    ("Sandman Book 2 (2019).cbz", "Sandman", "2", "volume", 2019),
    ("G.I. Joe - A Real American Hero 301 (2024).cbz", "G.I. Joe - A Real American Hero", "301", "issue", 2024),
    ("Absolute Power_ Ground Zero 001 (2024).cbz", "Absolute Power Ground Zero", "1", "issue", 2024),
]


@pytest.mark.parametrize("path,series,number,fmt,year", CASES)
def test_parse(path, series, number, fmt, year):
    p = parse(path)
    assert p is not None
    assert (p.series, p.number, p.format, p.year) == (series, number, fmt, year)


@pytest.mark.parametrize("path", ["readme.txt", "cover.jpg", "Batman/Thumbs.db"])
def test_ignores_other_files(path):
    assert parse(path) is None


def test_normalize():
    assert normalize("The Walking Dead") == normalize("walking dead")
    assert normalize("Spider-Man: Blue") == normalize("Spider Man Blue")
    assert normalize("Li\u2019l Battlestar Galactica") == normalize("Li'l Battlestar Galactica") == normalize("Lil Battlestar Galactica")
    assert normalize("Assassin's Creed") == normalize("Assassins Creed")


def test_variant_label_and_folder_title():
    p = parse("Absolute Batman (2024-)/#1 Noir Edition.cbz")
    assert (p.series, p.number, p.extra) == ("Absolute Batman", "1", "Noir Edition")
    p = parse("Teenage Mutant Ninja Turtles_ The Last Ronin (2020-)/#Director's Cut 1.cbz")
    assert (p.series, p.number, p.extra) == ("Teenage Mutant Ninja Turtles The Last Ronin Director's Cut", "1", "Director's Cut")
    assert parse("Batman 001 (2016).cbz").extra is None


def test_combined_printings_are_a_version_of_their_own():
    p = parse("Vinland Saga/Vinland Saga v04 (2014) (2-in-1 Edition) (Digital) (lfp-DCP).cbz")
    assert (p.series, p.number, p.format, p.version, p.year) == ("Vinland Saga", "4", "omnibus", "2-in-1", 2014)
    p = parse("Naruto (3-in-1 Edition) v02 (2011) (Digital).cbz")
    assert (p.series, p.number, p.version) == ("Naruto", "2", "3-in-1")
    assert parse("Vinland Saga v04 (2014) (Digital).cbz").version is None
