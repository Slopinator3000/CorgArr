# CorgArr workflow

How a comic gets from "I want this" to a file in the library, as the code does it today. File names in brackets say where each step lives, under `backend/corgarr/`.

## Terms

| Term | Meaning |
|---|---|
| **Series** | One run, as its metadata source defines it: ComicVine or Metron for comics, AniList for manga. |
| **Issue** | The base unit: a comic issue or a manga chapter. |
| **Edition** | A collected release (volume, TPB, hardcover, omnibus), linked to the issues it contains. A **version** is a printing with its own numbering: 2-in-1 no. 4 holds volumes 7 and 8. |
| **Pack** | A torrent whose file list CorgArr has indexed. Every file starts as "do not download". |
| **Coverage** | For one issue, the best format on disk that contains it: its own file, or an edition that includes it. |
| **Profile** | The order of formats, the format to stop upgrading at (cutoff), and whether to upgrade at all. |
| **Monitored** | CorgArr looks for this issue by itself. Monitoring a series monitors all its current issues, and those a later metadata refresh adds. |
| **Grab** | One download, in flight or finished, from a pack or from Suwayomi. The Queue page lists them. |
| **Collection** | A reading order across series. It links to issues and editions, or holds files of its own. |

## The main path

```mermaid
flowchart TD
  A[User: Discover or search] -->|Request| B{Admin, or auto-approve?}
  B -->|no| C[Request pending] -->|admin approves| D
  B -->|yes| D[Issues become monitored]
  L[Admin: Library, add series] --> D
  I[Admin: Import existing files] --> K[Coverage]
  D --> E[Search]
  E --> F{Is a known release better than what is on disk?}
  F -->|file in a loaded pack| G[Select that file in qBittorrent]
  F -->|chapter on the linked source| H[Queue it in Suwayomi]
  F -->|nothing for a missing issue| N[Search the indexers]
  N -->|load up to 2 torrents| P[Pack is indexed] --> E
  G --> Q[Download finishes]
  H --> Q
  Q --> R[Import: place, convert to CBZ, rename]
  R --> K
  K -->|an edition replaced single issues| S[Singles move to .recycle]
  K -->|everything asked for is on disk| T[Request becomes available]
```

## Step by step

### 1. A series enters the library

- **Request.** Any user picks a series on Discover and presses Request. The series is created at once, unmonitored, and the request waits. For an admin, or with auto-approve on, it is approved straight away. `[api/routes.py: create_request]`
- **Direct add.** An admin adds it on the Library page, monitored.
- **Discover and link.** An admin adds it and links a Suwayomi source in one step.
- **Import.** An admin matches folders already on disk. The files move into the series folder and count as on disk. `[importer/library_import.py]`

Creating a series fetches its issues and, for manga, its volumes. MangaDex supplies which chapters a volume holds where its data is consistent; otherwise an admin sets it. MangaUpdates gives the chapter count of a running series.

The issue list is read again only when an admin presses **Refresh metadata**. New issues do not appear by themselves. `[metadata/]`

### 2. Approval

Approving monitors what was asked for: the series, one issue, or the issues of one edition. Denying changes nothing else. `[api/routes.py: _approve]`

### 3. Search

| Trigger | Covers | Indexers |
|---|---|---|
| Every 15 minutes | Monitored issues | At most twice a day per series, if the setting is on |
| After a series, edition, match, profile or approval changes | Monitored issues | Same limit |
| Search monitored; Search on a Wanted row | Monitored issues of a series | Now |
| Search all (Wanted), Search for wanted now (Queue) | Monitored issues of every series | Same limit |
| Auto on an issue row | That issue, monitored or not | Now |
| Interactive search, Pick | Lists torrent releases; the admin chooses | Now |

`[jobs/tasks.py: search_series]`

### 4. Choosing a release

Candidates are files in loaded packs and, when an issue is missing, chapters on the linked Suwayomi source. They are taken best format first. One is chosen when it gives at least one wanted issue a better format than it has. Missing issues always qualify. Issues on disk qualify only if the profile upgrades and they are below the cutoff. `[decision/engine.py: plan]`

An edition whose contents are not set covers no issue, so it is never chosen automatically.

### 5. Indexers

When a missing issue has no candidate, the indexers are asked. Titles are read for series, volume and chapter ranges, and version. The release that holds the most missing issues is loaded into qBittorrent with nothing downloading, two at most per search. Releases with no seeders, and releases loaded or tried before, are skipped. A release titled by volume counts only for volumes whose contents are set. All of this needs qBittorrent.

Once the file list is indexed, step 3 runs again for monitored issues. After Auto on an unmonitored issue, press Auto again. `[sources/indexers.py, parsing/release.py]`

### 6. Packs

A pack comes from an indexer, a magnet link or a `.torrent`. Each file is matched to an issue or an edition by its name. Runs that share a title are told apart by year: a file must fit the release date of its issue or the first year of its run. A numbered collected file with no edition creates one. Unmatched files are matched again whenever the library changes. An admin can set a match by hand. `[sources/torrent_packs.py]`

### 7. Download and import

Every 15 seconds CorgArr checks progress. A finished file is:

1. **Staged and checked** beside its place in the series folder. An archive that is not ZIP is converted to CBZ (setting: Convert, on by default) and every page is read. A ZIP or CBZ has its checksums tested. Other files are taken as they are. A damaged file fails the download and changes nothing in the library.
2. **Put in place.** A file already there goes to `.recycle`. It is never overwritten.
3. **Recorded**, which updates coverage.
4. **Followed up:** single issues a checked edition replaces move to `.recycle` (setting on by default), and finished requests become available.

`[importer/pipeline.py]`

### 8. When something fails

| Failure | Where it shows | What happens next |
|---|---|---|
| A pack file is damaged or cannot be imported | Queue, History | Waits for Retry |
| The library share is offline | History | Imports wait until it is back |
| The file is gone from qBittorrent | Queue | Chosen again at the next search |
| Suwayomi cannot download a chapter | Queue | Queued again at the next search |
| qBittorrent or Suwayomi cannot be reached | Container log only | Tried again in 15 seconds |
| A magnet never gets its file list | Packs, as Loading | Waits without a limit |

Retry removes the entry and searches at once, for monitored issues.

### 9. Files changed outside CorgArr

Scan library folder, on the Queue page, records files it finds in place and forgets files that are gone. It never runs by itself. It forgets nothing when more than half of the files look missing. A series added to the library picks up files already in its folder.

The file `.corgarr-library` in the library folder shows that the share is mounted. Without it, and with none of the recorded files in sight, CorgArr writes nothing there.

## States

```mermaid
stateDiagram-v2
  direction LR
  [*] --> pending
  pending --> approved: admin or auto-approve
  pending --> denied
  approved --> available: all on disk
```

```mermaid
stateDiagram-v2
  direction LR
  state "Grab: pending" as p
  state "Grab: done" as d
  state "Grab: failed" as f
  [*] --> p
  p --> d: imported
  p --> f: file gone, not found, or source error
  f --> [*]: Retry
```

## Who sees what

| Page | User | Admin |
|---|---|---|
| Discover, Requests, Collections (view) | yes | yes |
| Series page | View and request | Everything |
| Library, Wanted, Queue, Packs, Import, Settings | no | yes |
