# CorgArr design

What CorgArr should do and how it should feel to use. [WORKFLOW.md](WORKFLOW.md) describes the steps in order; this document gives the rules behind them. Where the code differs from this document, one of the two is wrong.

## Purpose

People ask for comics and manga. CorgArr finds them, files them by series, and replaces single issues with better collected editions when they turn up. It is used by an admin who runs the library and by regular users who only want to ask and read.

## Principles

1. **Nothing good is lost.** A file is checked before it enters the library. A file already there goes to `.recycle`; it is never overwritten. Permanent deletion happens only when a person chooses it by name.
2. **One bad item stops nothing else.** A failing torrent, chapter, series or source never blocks the others.
3. **Say what is true.** No message claims a search, download or success that did not happen. If something cannot work, the page says why and links to where it is fixed.
4. **Large effects are announced.** An action that changes many issues, downloads in bulk or loses typed data says so first, with the number.
5. **Files by series, reading order on top.** The library folder follows official series. Collections link to issues; they do not rearrange them.
6. **Ask sources gently.** Nothing is asked of a metadata source more often than needed, and a refusal is respected.

## Words

One word per thing, in the app and in the documents.

| Word | Means | Not called |
|---|---|---|
| Series, issue (comics), chapter (manga) | The library's units. A page about both says "issue". | Volume, book |
| Collected edition | Volume, trade paperback, hardcover, omnibus | Collection |
| Collection | A reading order across series | Reading list, except for the `.cbl` file |
| Pack | A torrent whose files CorgArr can pick one by one | |
| Source | Where a file comes from: a pack, or a Suwayomi source | |
| Search automatically | CorgArr chooses the release | Auto, search now |
| Choose a release | The admin chooses from a list | Pick, interactive search |
| Blocked | A release CorgArr will not use again | Blacklisted, failed |

## Monitoring

- **The series switch** decides whether CorgArr looks for anything in a series. Turning it off keeps every issue's tick.
- **An issue's tick** marks it as wanted while the series is monitored.
- **Monitor new issues** decides whether issues that appear later get a tick.
- **Adding a series** asks which to monitor: all issues, only new ones, or none.
- **Changing it later** offers the same switches and a one-time "set issues to": all, missing or none, with the number affected.
- **Approving a request** ticks what was asked for. If the series was switched off, old ticks are cleared first, so approving one issue never starts others.

## Requests

- States: waiting for approval, approved, available, denied. An approved request also says whether something is downloading or nothing has been found yet.
- One person has at most one open request for the same thing. Asking again returns it.
- Approving one request approves others waiting for the same thing. A denied request can be approved later. An approved one cannot be denied.
- A request for a collected edition is available when that edition, or something as good for each issue in it, is on disk. An edition without contents cannot be requested.

## Finding releases

- Best format first. A release is used if it gives a wanted issue a better format than it has.
- Upgrades follow the format profile. With **Ask before replacing files** on, upgrades wait on Wanted until an admin starts them; missing issues still download.
- A file must be of the right series: the title, the run's year, and annual or not annual all have to agree. A name that covers a range of issues is not matched to its first one.
- A series is linked to a Suwayomi source by itself only when the name and something else agree: the author, the year of a comic, or a chapter list that fits. A wrong link downloads the wrong book, so in doubt an admin chooses.
- Blocked releases are never chosen automatically.
- A search a person starts runs at once and asks the indexers. The scheduled one asks them at most twice a day per series, and stops loading packs for a series after four that gave nothing.

## Downloads

| State | Means | The admin can |
|---|---|---|
| Downloading | In progress, with its percentage | Stop it, or block it and try another |
| Failed | It could not be imported or fetched, with the reason | Retry the same release, block it and try another, or stop it |

- A damaged file is blocked by itself and the next best release is tried. Any other failure waits for the admin, because the release may be fine.
- Stopping a download also removes the tick from its issues; otherwise it would start again.
- A stalled download is blocked after the time set in Settings. This is off by default: a dropped VPN stalls everything at once. Without it, a notice appears after a day without progress.
- A torrent removed from qBittorrent makes its pack unavailable. It works again when the torrent is back.

## Keeping up to date

- Every hour, series not refreshed for a day are refreshed, oldest first. For ComicVine, issue counts are read in batches and a series is read in full only if its count changed or 30 days have passed.
- Once a day the library folder is compared with the records.

## Notices

Admins see what needs attention at the top of every page, with a link to where it is fixed: library share offline, qBittorrent or Suwayomi unreachable, no download source, no source for comics, failed or stalled downloads. No notice is shown for something that is only optional.

## Pages

| Menu | For | Holds |
|---|---|---|
| Discover | Everyone | Trending, new and recently added series; search; request |
| Requests | Everyone | Own requests, or all for an admin, waiting ones first |
| Collections | Everyone | Reading orders; admins edit |
| Library | Admin | Series; Import |
| Wanted | Admin | Missing; Upgrades |
| Activity | Admin | Queue; History; Blocked; Packs |
| Settings | Admin | One tab per subject |

The menu shows how many requests wait and how many downloads failed.

**Series page.** Header with the switches and actions, then two tabs: issues, and collected editions. Choosing a release and linking a source open in a window. A regular user sees the state of their request here and cannot ask twice.

**Discover.** Looks like Seerr: rows of posters, each with arrows. The order is recently added, requests, trending, new comics, popular, genres, new and top rated manga. A poster shows its kind and a sign for its state; pointing at it shows the summary and, for a regular user, a Request button. Without a mouse the title stands on the poster. It opens a window with a backdrop, genres and rating. A search or genre has its own address, so Back returns. Novels are not listed in the rows or genres. Searches comics and manga together. A regular user never sees a message about settings.

## Interface rules

- Dark gunmetal surfaces. Mint marks the current page or tab and nothing else. Blue is for actions. Green, purple, red and grey are for states. Only on Discover do colors decorate: the genre tiles and the comic and manga tags.
- Everything works at 375 px wide without sideways scrolling, and by keyboard. An open window holds the focus and gives it back on closing. Focus is always visible.
- A page has a loading, an empty and an error state. An empty state says what to do next.
- Losing typed data, or a bulk change, asks first. Unsaved settings are marked, and leaving them asks.
- A test button tests what is on the screen, not what was saved. Suwayomi can only test a source with its saved settings, so there the button is off until the edits are saved.
- A saved password or key is never sent to the browser. Its field is empty, says that one is saved, and has a button to remove it.
- Dates and times are shown in the reader's own time zone.
