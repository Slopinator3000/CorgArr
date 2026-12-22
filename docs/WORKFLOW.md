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
| **Monitored** | A series has a switch, and each issue has a tick. CorgArr looks for ticked issues of monitored series. A second switch, Monitor new issues, decides whether issues that appear later get a tick. |
| **Grab** | One download, in flight or finished, from a pack or from Suwayomi. Activity, Queue lists the open ones. |
| **Blocked** | A release CorgArr will not choose again by itself. |
| **Collection** | A reading order across series. It links to issues and editions, or holds files of its own. |

## The main path

```mermaid
flowchart TD
  A[User: Discover or search] -->|Request| B{Admin, or auto-approve?}
  B -->|no| C[Waiting for approval] -->|admin approves| D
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

- **Request.** Any user picks a series on Discover, or an issue or collected edition on a series page, and presses Request. A new series is created at once, not monitored, and the request waits. For an admin, or with auto-approve on, it is approved straight away. Asking again while a request is open returns that request; after a denial it is put to the admins again. What CorgArr looks for already is approved at once. `[api/routes.py: create_request]`
- **Direct add.** An admin adds it on Library or Discover and chooses what to look for: all issues, only new ones, or nothing yet.
- **Discover and link.** An admin adds it and links a Suwayomi source in one step. Without that, CorgArr finds the source by itself, see section 5.
- **Import.** An admin matches folders already on disk. The files move into the series folder and count as on disk. `[importer/library_import.py]`

Creating a series fetches its issues and, for manga, its volumes. MangaDex supplies which chapters a volume holds where its data is consistent; otherwise an admin sets it. MangaUpdates gives the chapter count of a running series.

Every hour, series not refreshed for a day are refreshed, 25 at a time, oldest first. ComicVine is asked only for issue counts, 100 series per call; a series is read in full when its count changed or 30 days have passed. New issues get a tick if the series says so. **Refresh metadata** does it at once. `[metadata/, jobs/tasks.py: refresh_due]`

### 2. Approval

Approving ticks what was asked for: the whole series, one issue, or the issues of one edition, and turns the series on. If the series was off, its old ticks are cleared first, except those of other approved requests. Others waiting for the same thing are approved with it. Denying changes nothing else, and a denied request can be approved later. `[api/routes.py: _approve]`

### 3. Search

| Trigger | Covers | Indexers |
|---|---|---|
| Every 15 minutes | Wanted issues | At most twice a day per series, if the setting is on |
| After a series, edition, match, profile or approval changes | Wanted issues of the series that changed | Same limit |
| Search automatically, on a series page or a Wanted row | Wanted issues of that series | Now |
| Search automatically for all, on Wanted | Wanted issues of every series, in the background | Now |
| Automatic, on an issue row | That issue, ticked or not | Now |
| Choose a release | Lists torrent releases; the admin chooses | Now |

"Wanted" means ticked, in a monitored series, and not on disk or below the profile's cutoff. One failing series or release does not stop the rest.

`[jobs/tasks.py: search_series]`

### 4. Choosing a release

Candidates are files in loaded packs and, when an issue is missing, chapters on the linked Suwayomi source. They are taken best format first. One is chosen when it gives at least one wanted issue a better format than it has. Missing issues always qualify. Issues on disk qualify only if the profile upgrades and they are below the cutoff. With **Ask before replacing files** on, releases that would replace files wait under Wanted, Upgrades, also when they would fill a gap as well. Blocked releases are skipped. `[decision/engine.py: plan]`

An edition whose contents are not set covers no issue, so it is never chosen automatically.

### 5. Indexers

When a missing issue has no candidate, the indexers are asked. Titles are read for series, volume and chapter ranges, and version. The best release is loaded into qBittorrent with nothing downloading, two at most per search. Releases with no seeders, and releases loaded or tried before, are skipped.

The best release is the one that holds the most missing issues; releases within a tenth of the most count as equal. Among those, one with at least three seeders goes first. For manga, the next points are, in order: volumes before loose chapters, black and white before colored, published volumes before chapters an uploader joined, images every reader opens before JPEG XL and AVIF, a digital source, and a corrected version. What is still equal is decided by the number of missing issues, then by seeders.

A manga is found under all its names from AniList, so "Kusuriya no Hitorigoto" and "The Apothecary Diaries" are the same series. The automatic search never loads releases tagged as raw or in another language than English. For manga it also never loads:

- novels and audiobooks, which nyaa.si lists beside manga: "Title v01-07 [Yen Press] [Stick]" is a novel, and so is anything under 12 MB per volume
- colored editions, unless the series itself is one
- deluxe, collector's and omnibus editions in place of normal volumes: they number their books differently
- another part or a spin-off of the series

An admin can load any of these with **Load pack**.

A release titled by volume counts only for volumes whose contents are set. All of this needs qBittorrent.

The scheduled search stops loading packs for a series after four that gave it nothing; a person can still load more.

Once the file list is indexed, step 3 runs again for the series, and for the one issue an Automatic search was started for. `[sources/indexers.py, parsing/release.py]`

**Finding a series on Suwayomi.** When the torrent search brought nothing for issues that are missing, CorgArr looks for the series on the installed sources that serve its kind, English ones first. Torrents go first because a source has single chapters only, and once a series is linked its chapters are taken from there. A pack that was just loaded gets half an hour to show its files. `[sources/linker.py, jobs/tasks.py: link_series]`

- A title counts only if it is one of the series' names; case, accents, punctuation, spaces and the spelling of long Japanese vowels do not matter. Words in brackets such as "Colored" make it another book.
- It is linked if the author agrees and the chapter list is plausible. If the author is not known, the title has to be the main or Japanese name, the only one like it on that source, and the chapter list has to fit.
- A comic is linked if the title names the very year the run began; Amazing Spider-Man began anew in 2014 and in 2015. If both ComicVine and the source name the makers, one has to be the same. A title without a year, or a year off, is for an admin to choose. Annuals and collections listed among the issues do not count as issues.
- Of several sure ones, the source with most of the missing chapters is linked.
- Anything less sure is not linked. It shows as a notice, and an admin chooses on the series page.
- Not found is tried again after three days; a source that failed, after six hours. Both are tried again at the next search when an extension is installed or the settings of a source change.
- A source can have settings of its own, such as a server address or a login. They are kept in Suwayomi and are set under Settings, Suwayomi, Sources. **Test source** asks it for its popular titles. `[sources/source_settings.py]`
- This covers series added or approved from this version on. For older ones, and to look at once, press **Find automatically** in the Suwayomi window. A series a person unlinked is left alone. The whole can be turned off under Settings, Suwayomi.

### 6. Packs

A pack comes from an indexer, a magnet link or a `.torrent`. Each file is matched to an issue or an edition by its name. Runs that share a title are told apart by year: a file must fit the release date of its issue or the first year of its run. Annuals match only annuals, and a file that covers a range of issues is not matched to its first one. A numbered collected file with no edition creates one. A manga of one volume needs no number. Where a name tells which chapters a volume holds ("v67 c657-667", "001-006 as v01") and nothing else does, the volume gets those contents. When several files hold the same thing, the order of step 5 decides. Unmatched files are matched again whenever the library changes. An admin can set a match by hand. `[sources/torrent_packs.py]`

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
| A file is damaged | Blocked, History | The release is blocked and the next best one is tried |
| A file cannot be imported for another reason | Queue, History, menu count | Waits: Retry, or Block and try another |
| Suwayomi cannot download a chapter | Queue, History, menu count | The same |
| A download makes no progress | Notice after a day | With a time limit in Settings, it is blocked and another is tried |
| The torrent was removed from qBittorrent | Packs, Queue | The pack is not used until the torrent is back |
| The library share is offline | Notice | Imports wait until it is back |
| qBittorrent or Suwayomi cannot be reached | Notice | Tried again in 15 seconds |
| A magnet never gets its file list | Notice after a while; Packs, as Loading | Waits; other packs go on |

Every torrent, file and chapter is handled by itself, so one failure holds up nothing else.

An admin can also stop a running or failed download. That takes the tick off its issues, so it does not start again. Blocked releases can be unblocked under Activity, Blocked. `[jobs/tasks.py: stop_grab, block_grab, retry_grab]`

### 9. Files changed outside CorgArr

Once a day, or with **Check library folder** on the Library page, CorgArr records files it finds in place and forgets files that are gone. It forgets nothing when more than half of the files look missing. A series added to the library picks up files already in its folder.

The file `.corgarr-library` in the library folder shows that the share is mounted. Without it, and with none of the recorded files in sight, CorgArr writes nothing there.

## States

```mermaid
stateDiagram-v2
  direction LR
  [*] --> pending
  pending --> approved: admin or auto-approve
  pending --> denied
  pending --> available: it came in meanwhile
  available --> approved: its files were lost
  denied --> approved: admin changes their mind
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
  p --> f: cannot be imported or fetched
  p --> blocked: damaged, stalled, or by the admin
  p --> [*]: stopped
  f --> p: Retry
  f --> blocked: by the admin
  blocked --> [*]: the next best release is tried
```

## Who sees what

| Page | User | Admin |
|---|---|---|
| Discover, Collections (view) | yes | yes |
| Requests | Their own | All, and decides |
| Series page | View and request | Everything |
| Library (Series, Import), Wanted (Missing, Upgrades), Activity (Queue, History, Blocked, Packs), Settings | no | yes |
| Notices on top of every page | no | yes |
