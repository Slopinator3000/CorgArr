import os

os.environ["CORGARR_SCHEDULER"] = "false"
os.environ["CORGARR_SECRET_KEY"] = "test-secret"

import pytest

from corgarr import db as dbmod
from corgarr.config import env
from corgarr.models import Edition, EditionIssue, Issue, Series, sort_key


@pytest.fixture()
def db(tmp_path):
    env.library_dir = tmp_path / "library"
    env.config_dir = tmp_path / "config"
    env.library_dir.mkdir()
    engine = dbmod.init_engine("sqlite:///:memory:")
    session = dbmod.SessionLocal()
    yield session
    session.close()
    dbmod.Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def saga(db):
    """A comic with issues 1-12 and a TPB holding 1-6."""
    series = Series(kind="comic", title="Saga", year=2012, provider="test", provider_id="1", monitored=True)
    series.issues = [Issue(number=str(n), sort=sort_key(str(n)), monitored=True) for n in range(1, 13)]
    db.add(series)
    db.flush()
    tpb = Edition(format="tpb", title="Saga Vol. 1", number="1")
    series.editions.append(tpb)
    db.flush()
    tpb.issue_links = [EditionIssue(issue_id=i.id) for i in series.issues[:6]]
    db.commit()
    return series


def comic_file(pages=2) -> bytes:
    """A real, tiny CBZ: imports read the file before they accept it."""
    import io
    import zipfile

    from PIL import Image

    page, out = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (8, 12), "navy").save(page, "JPEG")
    with zipfile.ZipFile(out, "w") as z:
        for n in range(pages):
            z.writestr(f"p{n}.jpg", page.getvalue())
    return out.getvalue()


class FakeQBit:
    """Stands in for qBittorrent: remembers priorities and lets a test finish files."""

    def __init__(self, save_path, names):
        self.save_path = str(save_path).replace("\\", "/")
        self.rows = [{"index": n, "name": name, "size": 10, "progress": 0.0, "priority": 1}
                     for n, name in enumerate(names)]
        self.added = self.started = False

    def add(self, **kwargs):
        self.added = True

    def files(self, infohash):
        return [dict(r) for r in self.rows] if self.added else []

    def hashes(self):
        return {"*"} if self.added else set()

    def info(self, infohash):
        return {"name": "Test Pack", "save_path": self.save_path}

    def set_priority(self, infohash, indexes, priority):
        for i in indexes:
            self.rows[i]["priority"] = priority

    def start(self, infohash):
        self.started = True

    def finish_selected(self):
        """Write every selected file to disk, as qBittorrent would."""
        from pathlib import Path

        for r in self.rows:
            if r["priority"] > 0:
                path = Path(self.save_path) / r["name"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(comic_file())
                r["progress"] = 1.0
