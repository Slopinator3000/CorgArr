from corgarr.config import env
from corgarr.decision import engine
from corgarr.importer import library_import
from corgarr.models import LibraryFile


def _touch(rel: str):
    """A stand-in file: a real (tiny) ZIP for .cbz and .zip, one byte for anything else."""
    path = env.library_dir / rel
    if path.suffix in (".cbz", ".zip"):
        return _zip(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")


def _page() -> bytes:
    """A real, tiny JPEG: conversion reads every page in full."""
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 12), "navy").save(out, "JPEG")
    return out.getvalue()


def _zip(rel: str, pages=("p1.jpg", "p2.jpg")):
    import zipfile

    path = env.library_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name in pages:
            z.writestr(name, _page())


def _tar(rel: str, pages=("p2.jpg", "p1.jpg", "Thumbs.db")):
    import io
    import tarfile

    path = env.library_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w") as t:
        for name in pages:
            data = _page() if name.endswith(".jpg") else b"not-a-page"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def _layout():
    for n in (1, 2, 3):
        _touch(f"Saga (2012-)/Saga {n:03d} (2012) (Digital).cbz")
    _touch("Saga (2012-)/Saga 099 (2030).cbz")  # not in the metadata
    _touch("Saga (2012-)/Saga v01 (2012) (Digital TPB).cbz")
    _touch("Saga (2012-)/cover.jpg")
    _touch("Mixed/Saga 004.cbz")
    _touch("Mixed/Other Book 001.cbz")
    _touch("G.I. Joe_ A Real American Hero (2024-)/G.I. Joe - A Real American Hero 301 (2024).cbz")


def test_scan_groups_by_folder_and_series_name(db, saga):
    _layout()
    rows = {(r.folder, r.title): r for r in library_import.scan(db)}
    assert set(rows) == {
        ("Saga (2012-)", "Saga"), ("Mixed", "Saga"), ("Mixed", "Other Book"),
        ("G.I. Joe_ A Real American Hero (2024-)", "G.I. Joe - A Real American Hero"),
    }
    main = rows[("Saga (2012-)", "Saga")]
    assert len(main.files) == 5 and main.year == 2012 and main.series_id == saga.id
    assert rows[("Mixed", "Other Book")].series_id is None
    assert rows[("G.I. Joe_ A Real American Hero (2024-)", "G.I. Joe - A Real American Hero")].year == 2024


def test_dry_run_changes_nothing(db, saga):
    _layout()
    plan = library_import.run(db, saga, "Saga (2012-)", "saga", dry_run=True)
    assert len(plan["moved"]) == 4
    assert plan["skipped"] == [{"file": "Saga (2012-)/Saga 099 (2030).cbz", "reason": "No issue 99 in the metadata"}]
    assert (env.library_dir / "Saga (2012-)/Saga 001 (2012) (Digital).cbz").is_file()
    assert db.query(LibraryFile).count() == 0
    assert len(saga.editions) == 1


def test_import_moves_renames_and_records(db, saga):
    _layout()
    done = library_import.run(db, saga, "Saga (2012-)", "saga", dry_run=False)
    target = env.library_dir / "comics" / "Saga (2012)"
    assert {m["to"] for m in done["moved"]} == {
        "comics/Saga (2012)/Saga #001.cbz", "comics/Saga (2012)/Saga #002.cbz",
        "comics/Saga (2012)/Saga #003.cbz", "comics/Saga (2012)/Saga v01 (TPB).cbz",
    }
    assert (target / "Saga #002.cbz").is_file() and (target / "Saga v01 (TPB).cbz").is_file()
    # The unmatched file and the non-comic file stay, so the old folder stays too.
    assert (env.library_dir / "Saga (2012-)/Saga 099 (2030).cbz").is_file()
    assert (env.library_dir / "Saga (2012-)/cover.jpg").is_file()
    cov = engine.coverage(db, saga)
    assert [cov[i.id] for i in saga.issues[:7]] == [1, 1, 1, 1, 1, 1, -1]  # TPB holds 1-6
    # Imported files are known now: only the leftover shows up in the next scan.
    again = [r for r in library_import.scan(db) if r.folder == "Saga (2012-)"]
    assert [len(r.files) for r in again] == [1]


def test_import_removes_emptied_folder_and_keeps_others(db, saga):
    _touch("Old Saga/Saga 005.cbz")
    _touch("Mixed/Saga 004.cbz")
    _touch("Mixed/Other Book 001.cbz")
    library_import.run(db, saga, "Old Saga", "saga", dry_run=False)
    library_import.run(db, saga, "Mixed", "saga", dry_run=False)
    assert not (env.library_dir / "Old Saga").exists()
    assert (env.library_dir / "Mixed/Other Book 001.cbz").is_file()
    assert (env.library_dir / "comics/Saga (2012)/Saga #004.cbz").is_file()


def test_existing_target_is_not_overwritten(db, saga):
    _touch("A/Saga 001.cbz")
    _touch("B/Saga 001 (2012).cbz")
    library_import.run(db, saga, "A", "saga", dry_run=False)
    second = library_import.run(db, saga, "B", "saga", dry_run=False)
    assert second["moved"] == [] and second["skipped"][0]["reason"] == "Saga #001.cbz already exists"
    assert (env.library_dir / "B/Saga 001 (2012).cbz").is_file()


def test_folder_outside_library_is_refused(db, saga):
    import pytest

    with pytest.raises(ValueError):
        library_import.run(db, saga, "../elsewhere", "saga", dry_run=True)


def test_names_that_are_not_utf8():
    raw = "Assassin\udc92s Creed (2012-)"  # byte 0x92: a Windows-1252 apostrophe
    assert library_import.display(raw) == "Assassin\u2019s Creed (2012-)"
    assert library_import.display("Pok\u00e9mon") == "Pok\u00e9mon"
    library_import.display(raw).encode("utf-8")
    assert library_import.folder_from_id(library_import.folder_id(raw)) == raw
    import pytest
    with pytest.raises(ValueError):
        library_import.folder_from_id("%%%")


def test_annual_goes_to_one_issue_series_and_plain_file_beats_variant(db, saga):
    from corgarr.models import Issue, Series

    annual = Series(kind="comic", title="Saga 2025 Annual", year=2025, provider="test", provider_id="2")
    annual.issues = [Issue(number="1", sort=1.0)]
    db.add(annual)
    db.commit()
    _touch("Saga (2012-)/#Annual 2025.cbz")
    _touch("Saga (2012-)/#1 Noir Edition.cbz")
    _touch("Saga (2012-)/#1.cbz")
    _touch("Saga (2012-)/#2.cbz")
    rows = {r.title: r for r in library_import.scan(db)}
    assert set(rows) == {"Saga", "Saga Annual 2025"}

    done = library_import.run(db, annual, "Saga (2012-)", rows["Saga Annual 2025"].key, dry_run=False)
    assert [m["to"] for m in done["moved"]] == ["comics/Saga 2025 Annual (2025)/Saga 2025 Annual #001.cbz"]

    done = library_import.run(db, saga, "Saga (2012-)", rows["Saga"].key, dry_run=False)
    assert {m["file"]: m["to"] for m in done["moved"]} == {
        "Saga (2012-)/#1.cbz": "comics/Saga (2012)/Saga #001.cbz",
        "Saga (2012-)/#2.cbz": "comics/Saga (2012)/Saga #002.cbz",
        "Saga (2012-)/#1 Noir Edition.cbz": "comics/Saga (2012)/Saga #001 (Noir Edition).cbz",
    }
    assert done["skipped"] == []
    # A variant found later, when issue 1 is already imported, also lands beside it.
    _touch("Saga (2012-)/#1 Foil Variant.cbz")
    later = library_import.run(db, saga, "Saga (2012-)", rows["Saga"].key, dry_run=False)
    assert [m["to"] for m in later["moved"]] == ["comics/Saga (2012)/Saga #001 (Foil Variant).cbz"]


def test_report_says_what_is_not_listed_and_plain_archives_import(db, saga):
    _zip("Saga (2012-)/Saga 001.zip")
    _zip("Saga (2012-)/Saga 002.cbr")  # a ZIP wearing a .cbr name: renamed, not converted
    _touch("Scans/Saga 003/page01.jpg")
    _touch("Scans/Saga 003/page02.jpg")
    _touch("Scans/notes.txt")
    report = library_import.skipped_report(db)
    assert report == {"unreadable": [], "other_files": {".jpg": 2, ".txt": 1}}
    (row,) = library_import.scan(db)
    done = library_import.run(db, saga, row.folder, row.key, dry_run=False)
    assert sorted(m["to"] for m in done["moved"]) == ["comics/Saga (2012)/Saga #001.cbz", "comics/Saga (2012)/Saga #002.cbz"]
    assert not any(m["converted"] for m in done["moved"])


def test_conversion_to_cbz_is_verified_and_failures_keep_the_original(db, saga):
    import zipfile

    import pytest

    from corgarr.importer import convert

    if not convert._tools():
        pytest.skip("no extraction tool on this machine")
    _tar("Saga (2012-)/Saga 001.cbt")
    _touch("Saga (2012-)/Saga 002.cbr")  # one byte: not an archive at all
    _tar("Saga (2012-)/Saga 003.cbt", pages=("readme.txt",))  # extracts, but holds no pages
    (row,) = library_import.scan(db)

    plan = library_import.run(db, saga, row.folder, row.key, dry_run=True)
    assert all(m["converted"] and m["to"].endswith(".cbz") for m in plan["moved"]) and len(plan["moved"]) == 3

    done = library_import.run(db, saga, row.folder, row.key, dry_run=False)
    assert [(m["to"], m["converted"]) for m in done["moved"]] == [("comics/Saga (2012)/Saga #001.cbz", True)]
    new = env.library_dir / "comics/Saga (2012)/Saga #001.cbz"
    with zipfile.ZipFile(new) as z:
        assert z.namelist() == ["p1.jpg", "p2.jpg"] and z.testzip() is None  # junk dropped, pages in order
    assert not (env.library_dir / "Saga (2012-)/Saga 001.cbt").exists()

    reasons = {s["file"]: s["reason"] for s in done["skipped"]}
    assert set(reasons) == {"Saga (2012-)/Saga 002.cbr", "Saga (2012-)/Saga 003.cbt"}
    assert "no page images" in reasons["Saga (2012-)/Saga 003.cbt"]
    # Failed files are untouched and nothing half-written is left behind.
    assert (env.library_dir / "Saga (2012-)/Saga 002.cbr").read_bytes() == b"x"
    assert (env.library_dir / "Saga (2012-)/Saga 003.cbt").is_file()
    assert sorted(p.name for p in new.parent.iterdir()) == ["Saga #001.cbz"]
    cov = __import__("corgarr.decision.engine", fromlist=["x"]).coverage(db, saga)
    assert [cov[i.id] for i in saga.issues[:3]] == [0, -1, -1]


def test_unnumbered_editions_do_not_collide_and_missing_files_are_forgotten(db, saga):
    from corgarr.config import get_settings
    from corgarr.importer import pipeline

    _touch("Trades/Saga - The Long Road (TPB) (2014).cbz")
    _touch("Trades/Saga - Another Story (TPB) (2015).cbz")
    rows = library_import.scan(db)
    assert len(rows) == 2
    for row in rows:
        done = library_import.run(db, saga, row.folder, row.key, dry_run=False)
        assert len(done["moved"]) == 1 and done["skipped"] == []
    files = db.query(LibraryFile).all()
    assert len(files) == 2 and len({f.edition_id for f in files}) == 2

    # A file removed by hand: the next library scan drops its record.
    from pathlib import Path
    Path(files[0].path).unlink()
    pipeline.scan_library(db, get_settings(db))
    assert [f.id for f in db.query(LibraryFile)] == [files[1].id]


def test_as_issues_override_reads_volume_names_as_issue_numbers(db, saga):
    _touch("Wrong/Saga v02 (HC).cbz")
    _touch("Wrong/Saga v04 (HC).cbz")
    (row,) = library_import.scan(db)
    default = library_import.run(db, saga, row.folder, row.key, dry_run=True)
    assert all("(HC)" in m["to"] for m in default["moved"])
    done = library_import.run(db, saga, row.folder, row.key, dry_run=False, as_issues=True)
    assert sorted(m["to"] for m in done["moved"]) == ["comics/Saga (2012)/Saga #002.cbz", "comics/Saga (2012)/Saga #004.cbz"]
    assert len(saga.editions) == 1  # no edition was invented


def test_extraction_errors_are_accepted_only_when_every_page_is_sound(db, saga, monkeypatch, tmp_path):
    import io
    import zipfile

    import pytest
    from PIL import Image

    from corgarr.importer import convert

    def png() -> bytes:
        out = io.BytesIO()
        Image.new("RGB", (40, 60), "navy").save(out, "PNG")
        return out.getvalue()

    def fake_extract(pages: dict):
        def run(src, work):  # a tool that wrote these files, then reported an error
            out = work / "tool"
            out.mkdir()
            for name, data in pages.items():
                (out / name).write_bytes(data)
            return out, ["tool: checksum error in notes.nfo"]
        return run

    src = tmp_path / "book.cbr"
    src.write_bytes(b"not really rar")
    monkeypatch.setattr(convert, "_listing", lambda src: ["p1.png", "p2.png", "notes.nfo"])

    # Only the text file failed: both pages decode, so the CBZ is made.
    monkeypatch.setattr(convert, "_extract", fake_extract({"p1.png": png(), "p2.png": png()}))
    assert convert.to_cbz(src, tmp_path / "ok.cbz") == 2
    with zipfile.ZipFile(tmp_path / "ok.cbz") as z:
        assert z.namelist() == ["p1.png", "p2.png"]

    # A page that is cut short is refused, and named.
    monkeypatch.setattr(convert, "_extract", fake_extract({"p1.png": png(), "p2.png": png()[:60]}))
    with pytest.raises(convert.ConvertError, match="Page p2.png is damaged"):
        convert.to_cbz(src, tmp_path / "bad.cbz")
    # A page that never came out is refused too.
    monkeypatch.setattr(convert, "_extract", fake_extract({"p1.png": png()}))
    with pytest.raises(convert.ConvertError, match="Page p2.png could not be extracted"):
        convert.to_cbz(src, tmp_path / "missing.cbz")
    assert not (tmp_path / "bad.cbz").exists() and not list(tmp_path.glob("*.part"))


def test_folder_becomes_a_collection_in_reading_order(db):
    from corgarr.models import Collection

    pack = "Infinite Crisis (Ultimate Collection) (2005-2006)"
    _touch(f"{pack}/06_Prelude to Infinite Crisis 10 Villains United.cbz")
    _touch(f"{pack}/06_Prelude to Infinite Crisis 02 Teen Titan - Death of Donna Troy.cbz")
    _touch(f"{pack}/07_Infinite Crisis 01 (2005) (digital).cbz")
    _touch(f"{pack}/Extras/01 Secret Files.cbz")
    _touch("Elsewhere/Saga 001.cbz")

    plan = library_import.import_collection(db, pack, "Infinite Crisis", dry_run=True)
    assert [m["title"] for m in plan["moved"]] == [
        "Prelude to Infinite Crisis 02 Teen Titan - Death of Donna Troy",
        "Prelude to Infinite Crisis 10 Villains United",  # 10 after 2: numbers sort as numbers
        "Infinite Crisis 01",
        "Secret Files",
    ]
    assert db.query(Collection).count() == 0 and (env.library_dir / pack).is_dir()

    done = library_import.import_collection(db, pack, "Infinite Crisis", dry_run=False)
    assert [m["to"] for m in done["moved"]][:2] == [
        "collections/Infinite Crisis/001 - Prelude to Infinite Crisis 02 Teen Titan - Death of Donna Troy.cbz",
        "collections/Infinite Crisis/002 - Prelude to Infinite Crisis 10 Villains United.cbz",
    ]
    collection = db.query(Collection).one()
    assert [e.position for e in collection.entries] == [1, 2, 3, 4]
    assert not (env.library_dir / pack).exists()  # emptied, so removed
    # The files are managed now: the import page no longer lists them, and other folders are untouched.
    assert [r.folder for r in library_import.scan(db)] == ["Elsewhere"]

    import pytest
    with pytest.raises(ValueError):
        library_import.import_collection(db, ".", "Everything", dry_run=True)


def test_collection_import_matches_files_to_series_and_to_the_collection(db, saga):
    from corgarr.models import Collection

    pack = "Saga Event (2012-2014)"
    _touch(f"{pack}/01_Saga 001 (2012).cbz")
    _touch(f"{pack}/02_Tie-in - The Other Story.cbz")
    _touch(f"{pack}/03 - Saga 002 (2012).cbz")
    _touch(f"{pack}/04_Saga 099.cbz")          # the series has no issue 99
    _touch("Old/Saga 003.cbz")
    library_import.run(db, saga, "Old", "saga", dry_run=False)   # issue 3 is in the library already
    _touch(f"{pack}/05_Saga 003 (2012).cbz")

    plan = library_import.import_collection(db, pack, "Saga Event", dry_run=True)
    assert [(s["position"], s["linked"], s["to"]) for s in plan["steps"]] == [
        (1, "Saga #1", "comics/Saga (2012)/Saga #001.cbz"),
        (2, None, "collections/Saga Event/002 - Tie-in - The Other Story.cbz"),
        (3, "Saga #2", "comics/Saga (2012)/Saga #002.cbz"),
        (4, None, "collections/Saga Event/004 - Saga 099.cbz"),
        (5, "Saga #3", None),
    ]
    assert "No issue 99" in plan["steps"][3]["note"] and "Already in the library" in plan["steps"][4]["note"]
    assert db.query(Collection).count() == 0

    library_import.import_collection(db, pack, "Saga Event", dry_run=False)
    entries = db.query(Collection).one().entries
    ids = {i.number: i.id for i in saga.issues}
    assert [(e.position, e.issue_id, bool(e.path)) for e in entries] == [
        (1, ids["1"], False), (2, None, True), (3, ids["2"], False), (4, None, True), (5, ids["3"], False)]
    # Matched files are in the series folder and count as on disk there.
    assert (env.library_dir / "comics/Saga (2012)/Saga #001.cbz").is_file()
    cov = engine.coverage(db, saga)
    assert [cov[i.id] >= 0 for i in saga.issues[:4]] == [True, True, True, False]
    # The duplicate of issue 3 was not moved over the copy the library has.
    assert (env.library_dir / pack / "05_Saga 003 (2012).cbz").is_file()


def test_collection_import_match_can_be_overridden_per_file(db, saga):
    pack = "Mixed Pack"
    _touch(f"{pack}/01_Saga 001.cbz")
    _touch(f"{pack}/02_Chapter Two 002.cbz")
    plan = library_import.import_collection(db, pack, "Mixed", dry_run=True)
    first, second = plan["steps"]
    assert first["series_id"] == saga.id and second["series_id"] is None
    # Keep the first as the collection's own file; say the second is Saga #2.
    again = library_import.import_collection(db, pack, "Mixed", dry_run=True,
                                             matches={first["file_id"]: None, second["file_id"]: saga.id})
    assert [(s["linked"], s["to"]) for s in again["steps"]] == [
        (None, "collections/Mixed/001 - Saga 001.cbz"), ("Saga #2", "comics/Saga (2012)/Saga #002.cbz")]
