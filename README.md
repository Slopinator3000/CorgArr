# CorgArr

A self-hosted library manager for comics and manga, in the spirit of Sonarr and Radarr.

- **Library and requests.** Issues and chapters are the base unit. Collected editions (volume, trade paperback, hardcover, omnibus) are linked to the issues they contain. A format profile ranks the formats, so CorgArr grabs the best one available and upgrades later.
- **Suwayomi built in.** Suwayomi-Server runs headless inside the same container (bound to `127.0.0.1`, WebUI off, no port published). Extensions are managed from CorgArr's Settings page.
- **Torrent packs.** Load a large multi-issue torrent, and CorgArr maps every file to an issue or edition and turns on only the files the library needs. CorgArr has no torrent engine: qBittorrent does all transfers, and CorgArr drives it through its Web API.

## Run

A prebuilt image is published as `ghcr.io/slopinator3000/corgarr:latest` on every push to `main`, and under each version number for a `v*` tag (e.g. `:0.1.0`).

```
docker pull ghcr.io/slopinator3000/corgarr:latest
```

On a server, copy `docker-compose.yml`, adjust the volumes, and run:

```
docker compose up -d
```

To build from source instead, run `docker compose up -d --build` in a checkout.

Open `http://localhost:8787` and create the admin account.

Then, under **Settings**:

1. **qBittorrent**: Web UI address, username, password. If qBittorrent sits behind a VPN container, use that container's name and published Web UI port, and put CorgArr on the same Docker network (see the comments in `docker-compose.yml`).
2. **Path mapping**: mount qBittorrent's download folder into CorgArr (the `/downloads` line in `docker-compose.yml`) and tell CorgArr how the paths line up, for example `/data/torrents=>/downloads`.
3. **Metadata**: a ComicVine API key (free) for comics. Manga uses AniList and MangaUpdates and needs no key. A Metron account is optional.
4. **Suwayomi extensions**: add the index URL of an extension repository, then install sources. Suwayomi ships with none.
5. **FlareSolverr** (optional): a source behind Cloudflare's bot check needs FlareSolverr. Run your own (see the commented service in `docker-compose.yml`), then enter its address under Settings, Suwayomi. CorgArr pushes it into the built-in Suwayomi; it does not bundle FlareSolverr.

## Discover and requests

Everyone lands on **Discover**: trending and popular manga from AniList, comics with an issue on sale in the last two weeks from ComicVine (when a key is set), and the library's latest additions. A card opens a summary with a **Request** button and shows whether the series is available, requested or awaiting approval. Regular users see only Discover and Requests; the library, queue, packs, import and settings pages are for admins.

## Importing an existing collection

Put the folders anywhere under the library folder and open **Import**. CorgArr groups the comic files it does not manage yet by folder and series name, suggests a metadata match for each group, and shows a preview. Importing moves and renames the files into the series folder and marks those issues as on disk. Files that match nothing stay where they are.

## Collections

A collection is a reading list that follows a story, an event or a writer across series, in story order rather than release order. Each step is either a file of its own or an issue or collected edition from the library. On the **Import** page, a folder that is a reading-order pack can be imported whole as one collection. Each file is matched twice: to its series, where it is filed as an issue like any import, and to its place in the reading order. A file that fits no library series stays in `collections/<name>/` as the collection's own, numbered by position. On the **Collections** page, steps can be reordered, renamed, removed, and added from the library. A collection downloads as a `.cbl` reading list, which Komga and Kavita import.

## Indexers

Under **Settings**, add Jackett or Prowlarr indexers by their Torznab address and API key, or nyaa.si by its RSS feed. A torrent found by an indexer is loaded into qBittorrent as a pack with nothing downloading; the pack index then turns on only the files the library needs. Search by hand on the **Packs** page, or leave automatic search on: a series that still misses monitored issues is searched at most twice a day and at most two matching torrents are loaded per search.

## Searching

- **Automatic.** Every 15 minutes CorgArr checks loaded packs and linked Suwayomi sources for monitored issues, and twice a day it searches the indexers for series that still miss issues. **Search monitored** on a series page, **Auto** on an issue row, and the **Wanted** page start the same search at once, indexers included.
- **Interactive, torrents.** **Interactive search** on a series, or **Pick** on an issue, lists every torrent release: files in loaded packs and torrents the indexers return. **Grab** downloads the one you choose, even where the automatic search would choose another. **Load pack** adds an indexer result to qBittorrent with nothing downloading, so its files can be picked.
- **Suwayomi.** **Link Suwayomi** on a series links it to its page on a source and lists that source's chapters, each with a download button, plus one for everything missing. Under Settings, Suwayomi, each source is marked as serving comics, manga or both, so a series is only offered sources of its own kind. On Discover, an admin can add a series and link its source in one step.
- **Wanted** lists monitored issues that are not on disk, by series.

## How it decides what to download

Each issue has a coverage: the best format on disk that contains it. For every monitored issue below the profile's cutoff, CorgArr collects the releases it knows about (indexed pack files, chapters on a linked Suwayomi source), takes the best format first, and skips anything that would not improve an issue. When a collected edition replaces single issues, the singles move to `<library>/.recycle`; nothing is deleted.

A collected edition can only be used once CorgArr knows which issues it contains. For manga, MangaDex provides that for some series. Otherwise set it on the series page, under Collected editions. Printings such as 2-in-1 get their contents from the single volumes.

## Notes

- Magnet links need qBittorrent 4.5 or later (`stopCondition=MetadataReceived`), so nothing downloads before the file list is indexed. `.torrent` uploads are added stopped on any version.
- Torrent files are hardlinked into the library when downloads and library share a filesystem, and copied otherwise. Hardlinked files are never modified, so they keep seeding.
- The app runs as `PUID:PGID` (default 1000:1000). The container fixes the ownership of `/config` at start; the `/library` folder must be writable by that user.
- The library layout (`comics/<Series> (<Year>)/…`, `manga/<Series> (<Year>)/…`) is readable by Komga and Kavita.

- CorgArr puts a small file named `.corgarr-library` in the library folder. It shows that the share is mounted; keep it.
- [docs/WORKFLOW.md](docs/WORKFLOW.md) maps how a request becomes a file in the library.

## Development

```
cd backend && pip install -e ".[dev]" && pytest
cd frontend && npm install && npm run dev      # proxies /api to localhost:8787
```
