"""qBittorrent Web API client. CorgArr never moves torrent data itself; it only drives qBittorrent."""
import httpx


class QBitError(RuntimeError):
    pass


class QBit:
    def __init__(self, url: str, username: str = "", password: str = "", transport=None):
        url = url.rstrip("/")
        self.username, self.password = username, password
        self.http = httpx.Client(base_url=url, timeout=30, headers={"Referer": url}, transport=transport)
        self._logged_in = False

    def _login(self) -> None:
        if self.username:
            r = self.http.post("/api/v2/auth/login", data={"username": self.username, "password": self.password})
            # Older versions answer 200 "Ok." / 200 "Fails."; newer ones 204 with no body / 401.
            if not r.is_success or r.text.strip() == "Fails.":
                raise QBitError("qBittorrent login failed: check the username and password")
        self._logged_in = True

    def _call(self, method: str, path: str, **kwargs) -> httpx.Response:
        if not self._logged_in:
            self._login()
        r = self.http.request(method, f"/api/v2/{path}", **kwargs)
        if r.status_code == 403:  # session expired
            self._login()
            r = self.http.request(method, f"/api/v2/{path}", **kwargs)
        return r

    def version(self) -> str:
        r = self._call("GET", "app/version")
        r.raise_for_status()
        return r.text.strip()

    def add(self, *, magnet: str | None = None, torrent: bytes | None = None, category: str = "") -> None:
        """Add a torrent so that nothing downloads.

        A .torrent is added stopped. A magnet has to run to fetch its metadata, so it is
        added with stopCondition=MetadataReceived (qBittorrent 4.5+) and stops by itself.
        """
        data = {"category": category} if category else {}
        if torrent is not None:
            data.update(stopped="true", paused="true")  # 5.x and 4.x names
            r = self._call("POST", "torrents/add", data=data, files={"torrents": ("pack.torrent", torrent)})
        else:
            data.update(urls=magnet, stopCondition="MetadataReceived")
            r = self._call("POST", "torrents/add", data=data)
        if not r.is_success or r.text.strip() == "Fails.":
            raise QBitError(f"qBittorrent refused the torrent ({r.status_code} {r.text.strip()[:80]})")

    def hashes(self) -> set[str]:
        """Infohashes of every torrent qBittorrent has."""
        r = self._call("GET", "torrents/info")
        r.raise_for_status()
        return {row[k].lower() for row in r.json() for k in ("hash", "infohash_v1") if row.get(k)}

    def info(self, infohash: str) -> dict | None:
        r = self._call("GET", "torrents/info", params={"hashes": infohash})
        r.raise_for_status()
        rows = r.json()
        return rows[0] if rows else None

    def files(self, infohash: str) -> list[dict]:
        """File list with 'index', 'name', 'size', 'progress', 'priority'. Empty until metadata exists."""
        r = self._call("GET", "torrents/files", params={"hash": infohash})
        if r.status_code == 404:
            return []
        r.raise_for_status()
        rows = r.json()
        for n, row in enumerate(rows):
            row.setdefault("index", n)
        return rows

    def set_priority(self, infohash: str, indexes: list[int], priority: int) -> None:
        for start in range(0, len(indexes), 500):
            ids = "|".join(str(i) for i in indexes[start:start + 500])
            r = self._call("POST", "torrents/filePrio", data={"hash": infohash, "id": ids, "priority": priority})
            if not r.is_success:
                raise QBitError(f"filePrio failed ({r.status_code})")

    def start(self, infohash: str) -> None:
        r = self._call("POST", "torrents/start", data={"hashes": infohash})
        if r.status_code == 404:  # qBittorrent 4.x
            r = self._call("POST", "torrents/resume", data={"hashes": infohash})
        r.raise_for_status()

    def stop(self, infohash: str) -> None:
        r = self._call("POST", "torrents/stop", data={"hashes": infohash})
        if r.status_code == 404:
            r = self._call("POST", "torrents/pause", data={"hashes": infohash})
        r.raise_for_status()

    def delete(self, infohash: str, delete_files: bool = False) -> None:
        self._call("POST", "torrents/delete", data={"hashes": infohash, "deleteFiles": str(delete_files).lower()})


def from_settings(settings: dict[str, str]) -> QBit | None:
    if not settings.get("qbit_url"):
        return None
    return QBit(settings["qbit_url"], settings.get("qbit_username", ""), settings.get("qbit_password", ""))


def map_path(settings: dict[str, str], remote: str) -> str:
    """Translate a path as qBittorrent sees it into a path inside this container."""
    remote = remote.replace("\\", "/")
    for rule in settings.get("qbit_path_map", "").split(";"):
        if "=>" in rule:
            src, dst = (x.strip().replace("\\", "/").rstrip("/") for x in rule.split("=>", 1))
            if src and (remote == src or remote.startswith(src + "/")):
                return dst + remote[len(src):]
    return remote
