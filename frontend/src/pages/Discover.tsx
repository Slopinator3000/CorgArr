import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  api, MONITOR_LABEL, REQUEST_STATUS, STATUS, units, type Monitor, type RequestRow, type SearchAnswer, type SearchResult, type Status,
} from "../api";
import { useUser } from "../main";
import { Badge, Button, ButtonLink, Dialog, Empty, ErrorNote, post, useAction } from "../ui";
import { SourceSearch } from "./SuwayomiTab";

type Item = SearchResult;
type Section = { title: string; items: Item[] };
const keyOf = (i: Item) => `${i.provider}|${i.provider_id}`;
const REFRESH = [["discover"], ["discover-search"], ["discover-genre"], ["requests"], ["series"], ["wanted"], ["notices"]];
const ask = (i: Item) => post("/requests", i.series_id ? { series_id: i.series_id } : { provider: i.provider, provider_id: i.provider_id });

const ICON = {
  search: "M21 21l-4.3-4.3M11 18a7 7 0 100-14 7 7 0 000 14z", close: "M6 6l12 12M18 6L6 18",
  left: "M15 5l-7 7 7 7", right: "M9 5l7 7-7 7", check: "M5 12.5l4.5 4.5L19 7.5", part: "M6 12h12",
  clock: "M12 3a9 9 0 100 18 9 9 0 000-18zM12 7.5V12l3 2", bell: "M7 16V11a5 5 0 0110 0v5l1.5 1.5h-13L7 16zM10.5 20h3",
};
function Icon({ name, className = "h-5 w-5" }: { name: keyof typeof ICON; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="none" stroke="currentColor" strokeWidth={2.25} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={ICON[name]} />
    </svg>
  );
}

/** The state of a series as a small sign on its poster; the words are read out and shown on hover. */
const SIGN: Record<Exclude<Status, null>, { icon: keyof typeof ICON; color: string }> = {
  available: { icon: "check", color: "bg-success-fill" }, partial: { icon: "part", color: "bg-success-fill" },
  requested: { icon: "clock", color: "bg-queue-fill" }, looking: { icon: "clock", color: "bg-queue-fill" },
  pending: { icon: "bell", color: "bg-neutral-fill" },
};
function StatusSign({ status }: { status: Exclude<Status, null> }) {
  return (
    <span title={STATUS[status].label} className={`flex h-6 w-6 items-center justify-center rounded-full text-white shadow ring-1 ring-white/40 ${SIGN[status].color}`}>
      <Icon name={SIGN[status].icon} className="h-4 w-4" /><span className="sr-only">{STATUS[status].label}</span>
    </span>
  );
}

function KindTag({ kind }: { kind: string }) {
  return (
    <span className={`rounded-full px-2 py-0.5 text-[0.65rem] font-bold uppercase tracking-wider text-white shadow ring-1 ring-white/20 ${kind === "manga" ? "bg-violet-700/90" : "bg-sky-700/90"}`}>
      {kind}
    </span>
  );
}

const CARD = "relative overflow-hidden rounded-xl bg-gradient-to-br from-hover to-dark shadow-lg ring-1 ring-line";
const canAsk = (status: Status | undefined) => !status || status === "partial";

function Poster({ item, onOpen, fill }: { item: Item; onOpen: () => void; fill?: boolean }) {
  const admin = useUser().role === "admin";
  const request = useAction(() => ask(item), REFRESH);
  const show = "opacity-0 transition-opacity duration-200 group-hover:opacity-100 group-has-[:focus-visible]:opacity-100";
  return (
    <div className={`group snap-start ${fill ? "" : "w-36 shrink-0 sm:w-44"}`}>
      <div className={`${CARD} aspect-[2/3] transition duration-200 hover:z-10 hover:scale-105 hover:ring-white/50 has-[:focus-visible]:scale-105 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-primary`}>
        {item.cover_url
          ? <img src={item.cover_url} alt="" loading="lazy" className="h-full w-full object-cover" />
          : <div className="flex h-full items-center justify-center bg-gradient-to-br from-line to-dark p-3 text-center text-sm font-medium text-muted">{item.title}</div>}
        {/* Without a mouse there is no hover, so the title is always on the poster there. */}
        <div className="absolute inset-x-0 bottom-0 hidden bg-gradient-to-t from-black/95 via-black/70 to-transparent px-2.5 pb-2.5 pt-10 [@media(hover:none)]:block">
          <div className="line-clamp-2 text-sm font-bold leading-tight text-white">{item.title}</div>
        </div>
        <div className={`absolute inset-0 flex flex-col justify-end bg-gradient-to-t from-black/95 via-black/75 to-black/30 p-3 text-white [@media(hover:none)]:hidden ${show}`}>
          {item.year && <div className="text-xs font-medium">{item.year}</div>}
          <div className="line-clamp-3 break-words text-base font-bold leading-tight">{item.title}</div>
          {item.description && <p className="mt-1.5 line-clamp-3 text-xs leading-snug text-white/85">{item.description}</p>}
          {!admin && canAsk(item.status) && <div className="h-10" />}
        </div>
        <div className="pointer-events-none absolute inset-x-2 top-2 flex items-start justify-between gap-1">
          <KindTag kind={item.kind} />{item.status && <StatusSign status={item.status} />}
        </div>
        <button onClick={onOpen} aria-label={`${item.title}${item.year ? `, ${item.year}` : ""}, ${item.kind}`} className="absolute inset-0 cursor-pointer !outline-none" />
        {!admin && canAsk(item.status) && (
          <Button tone="primary" className={`absolute inset-x-3 bottom-3 !py-1.5 [@media(hover:none)]:hidden ${show}`} disabled={request.isPending || request.isSuccess}
            aria-label={`Request ${item.title}`} onClick={() => request.mutate()}>
            {request.isPending ? "Requesting…" : request.isError ? "Failed. Try again" : request.isSuccess ? "Request sent" : item.status === "partial" ? "Request the rest" : "Request"}
          </Button>
        )}
      </div>
    </div>
  );
}

/** A heading with a row that scrolls sideways: by touch, by keyboard, or with the arrows. */
function Row({ title, children }: { title: ReactNode; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState({ start: true, end: true });
  const measure = () => {
    const el = ref.current;
    if (el) setAt({ start: el.scrollLeft < 8, end: el.scrollLeft + el.clientWidth > el.scrollWidth - 8 });
  };
  useEffect(() => {
    measure();
    const watch = new ResizeObserver(measure);
    watch.observe(ref.current!);
    return () => watch.disconnect();
  }, [children]);
  const turn = (by: number) => ref.current!.scrollBy({ left: by * ref.current!.clientWidth * 0.85, behavior: "smooth" });
  return (
    <section className="mt-8">
      <div className="flex items-center gap-1">
        <h2 className="!m-0 flex-1 !text-xl !font-bold !normal-case !tracking-normal !text-ink sm:!text-2xl">{title}</h2>
        {!(at.start && at.end) && ([[-1, "left", at.start, "back"], [1, "right", at.end, "on"]] as const).map(([by, icon, off, word]) => (
          <button key={icon} disabled={off} onClick={() => turn(by)} aria-label={`Scroll ${word}`}
            className="rounded-full p-1.5 text-muted hover:bg-hover hover:text-ink disabled:opacity-30 disabled:hover:bg-transparent"><Icon name={icon} /></button>
        ))}
      </div>
      {/* The padding leaves room for a card that grows under the pointer. */}
      <div ref={ref} onScroll={measure} className="row-scroll -mx-6 scroll-px-6 gap-4 px-6 py-4 max-md:-mx-4 max-md:scroll-px-4 max-md:px-4">{children}</div>
    </section>
  );
}

function Skeletons({ n, fill }: { n: number; fill?: boolean }) {
  return <>{Array.from({ length: n }, (_, i) => <div key={i} aria-hidden className={`aspect-[2/3] animate-pulse rounded-xl bg-hover ${fill ? "" : "w-36 shrink-0 sm:w-44"}`} />)}</>;
}

function RequestCard({ r }: { r: RequestRow }) {
  const admin = useUser().role === "admin";
  return (
    <Link to={`/series/${r.series_id}`} className={`${CARD} flex h-36 w-72 shrink-0 snap-start items-stretch gap-3 p-3 transition hover:ring-white/50 sm:w-80`}>
      {r.cover_url && <img src={r.cover_url} alt="" loading="lazy" className="absolute inset-0 h-full w-full scale-125 object-cover opacity-40 blur-md" />}
      <span className="absolute inset-0 bg-gradient-to-r from-dark via-dark/85 to-dark/40" />
      <span className="relative flex min-w-0 flex-1 flex-col">
        {r.year && <span className="text-xs text-ink/80">{r.year}</span>}
        <span className="line-clamp-2 break-words font-bold leading-tight">{r.series}</span>
        <span className="mt-1 truncate text-xs text-ink/80">{r.target ?? "Whole series"}{admin && ` · ${r.user}`}</span>
        <span className="mt-auto"><Badge tone={REQUEST_STATUS[r.status].tone}>{REQUEST_STATUS[r.status].label}</Badge></span>
      </span>
      {r.cover_url && <img src={r.cover_url} alt="" loading="lazy" className="relative aspect-[2/3] h-full rounded-md object-cover shadow-lg" />}
    </Link>
  );
}

const GENRE_COLORS = ["#b3261e", "#0f766e", "#b45309", "#6d28d9", "#1d4ed8", "#7f1d1d", "#334155", "#86198f", "#be185d", "#0e7490", "#4d7c0f", "#c2410c", "#5b21b6", "#3f3f46"];

/** Tiles in one colour each, over a banner of a series of that genre. */
function GenreRow({ genres, items, onPick }: { genres: string[]; items: Item[]; onPick: (genre: string) => void }) {
  const used = new Set<string>();
  const tiles = genres.map((genre) => {
    const banner = items.find((i) => i.banner_url && !used.has(i.banner_url) && i.genres?.includes(genre))?.banner_url;
    if (banner) used.add(banner);
    return { genre, banner };
  });
  return (
    <Row title="Manga genres">
      {tiles.map(({ genre, banner }, n) => (
        <button key={genre} onClick={() => onPick(genre)} style={{ backgroundColor: GENRE_COLORS[n % GENRE_COLORS.length] }}
          className="relative h-28 w-56 shrink-0 cursor-pointer snap-start overflow-hidden rounded-xl shadow-lg ring-1 ring-line transition duration-200 hover:scale-105 hover:ring-white/50 sm:h-32 sm:w-64">
          {banner && <img src={banner} alt="" loading="lazy" className="absolute inset-0 h-full w-full object-cover opacity-50 mix-blend-luminosity" />}
          <span className="absolute inset-0 bg-black/20" />
          <span className="relative text-xl font-bold text-white [text-shadow:0_1px_6px_rgb(0_0_0/0.9)]">{genre}</span>
        </button>
      ))}
    </Row>
  );
}

function Grid({ children }: { children: ReactNode }) {
  return <div className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(8.5rem,1fr))] gap-4 sm:grid-cols-[repeat(auto-fill,minmax(10.5rem,1fr))]">{children}</div>;
}

function Details({ item, onClose }: { item: Item; onClose: () => void }) {
  const admin = useUser().role === "admin";
  const [monitor, setMonitor] = useState<Monitor>("all");
  const [linking, setLinking] = useState(false);
  const [done, setDone] = useState<{ id: number; text: string } | null>(null);
  const request = useAction(() => ask(item), REFRESH);
  const add = useAction(
    () => post("/series", { provider: item.provider, provider_id: item.provider_id, monitor })
      .then((s) => setDone({ id: (s as { id: number }).id, text: "Added to the library." })),
    REFRESH,
  );
  // An admin can add a series and link it to a Suwayomi source in one step.
  const link = useAction(
    async (mangaId: number) => {
      const id = item.series_id ?? (await post("/series", { provider: item.provider, provider_id: item.provider_id, monitor }) as { id: number }).id;
      await api(`/series/${id}`, { method: "PATCH", body: { suwayomi_manga_id: mangaId } });
      setDone({ id, text: "Linked to the source." });
      setLinking(false);
    },
    REFRESH,
  );
  const status: Status = item.status ?? null;
  const unit = units(item.kind);
  return (
    <Dialog bare title={item.title} onClose={onClose}>
      <div className="relative h-40 overflow-hidden sm:h-56">
        {(item.banner_url ?? item.cover_url) && (
          <img src={(item.banner_url ?? item.cover_url)!} alt="" className={`h-full w-full object-cover ${item.banner_url ? "opacity-70" : "scale-125 opacity-50 blur-xl"}`} />
        )}
        <div className="absolute inset-0 bg-gradient-to-t from-main via-main/40 to-transparent" />
        <button onClick={onClose} aria-label="Close" className="absolute right-3 top-3 rounded-full bg-black/60 p-2 text-white hover:bg-black/90"><Icon name="close" /></button>
      </div>
      <div className="relative -mt-20 flex gap-5 px-5 pb-6 sm:-mt-28 sm:px-7">
        {item.cover_url && <img src={item.cover_url} alt="" className="hidden h-64 w-44 shrink-0 rounded-xl object-cover shadow-2xl ring-1 ring-white/20 sm:block" />}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <KindTag kind={item.kind} />{status && <Badge tone={STATUS[status].tone}>{STATUS[status].label}</Badge>}
          </div>
          <h1 className="mt-2 break-words !text-2xl leading-tight [text-shadow:0_1px_8px_rgb(0_0_0/0.8)] sm:!text-3xl">
            {item.title}{item.year && <span className="font-normal text-ink/75"> ({item.year})</span>}
          </h1>
          <p className="mt-1.5 text-sm text-ink/80">
            {[item.publisher, item.issue_count != null && `${item.issue_count} ${units(item.kind, item.issue_count)}`, item.score && `Rated ${item.score}%`].filter(Boolean).join(" · ")}
          </p>
          {!!item.genres?.length && (
            <ul aria-label="Genres" className="mt-3 flex flex-wrap gap-1.5">
              {item.genres.map((g) => <li key={g} className="rounded-full border border-line bg-hover px-2.5 py-0.5 text-xs text-ink/90">{g}</li>)}
            </ul>
          )}
          <p className="mt-4 max-h-60 overflow-y-auto whitespace-pre-line text-sm leading-relaxed text-ink/90">{item.description || "No description."}</p>
          <ErrorNote error={request.error ?? add.error ?? link.error} />
          {admin && !item.series_id && (
            <label className="mt-4 flex flex-wrap items-center gap-2 text-sm">Look for
              <select value={monitor} onChange={(e) => setMonitor(e.target.value as Monitor)}>
                {(Object.keys(MONITOR_LABEL) as Monitor[]).map((m) => <option key={m} value={m}>{MONITOR_LABEL[m]}</option>)}
              </select>
            </label>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-2">
            {!admin && canAsk(status) && !request.isSuccess && (
              <Button tone="primary" disabled={request.isPending} onClick={() => request.mutate()}>
                {request.isPending ? "Requesting…" : status === "partial" ? "Request the rest" : "Request"}
              </Button>
            )}
            {request.isSuccess && <span role="status" className="text-sm text-success">Request sent. You can follow it under Requests.</span>}
            {admin && !item.series_id && <Button tone="primary" disabled={add.isPending || link.isPending} onClick={() => add.mutate()}>{add.isPending ? "Adding…" : "Add to library"}</Button>}
            {admin && !linking && !done && <Button onClick={() => setLinking(true)}>{item.series_id ? "Link a Suwayomi source" : "Add and link a Suwayomi source"}</Button>}
            {item.series_id && <ButtonLink to={`/series/${item.series_id}`}>Open series</ButtonLink>}
          </div>
          {done && <p role="status" className="mt-3 text-sm text-success">{done.text} <Link className="underline" to={`/series/${done.id}`}>Open the series</Link></p>}
          {admin && linking && (
            <div className="mt-4 border-t border-line pt-3">
              <p className="mb-2 text-sm text-muted">
                Find this title on a source. Its missing ticked {unit} then download from there.
              </p>
              <SourceSearch kind={item.kind} title={item.title} action={item.series_id ? "Link" : "Add and link"}
                picking={link.isPending} onPick={(id) => link.mutate(id)} />
            </div>
          )}
        </div>
      </div>
    </Dialog>
  );
}

export default function Discover() {
  const admin = useUser().role === "admin";
  const [params, setParams] = useSearchParams();  // so that Back leaves a search or genre
  const query = params.get("q"), genre = params.get("genre");
  const [text, setText] = useState(query ?? "");
  useEffect(() => { setText(query ?? ""); }, [query]);
  const [open, setOpen] = useState<Item | null>(null);
  const discover = useQuery({
    queryKey: ["discover"], queryFn: () => api<{ sections: Section[]; genres: string[]; errors: string[] }>("/discover"), staleTime: 60_000,
  });
  const requests = useQuery({ queryKey: ["requests"], queryFn: () => api<RequestRow[]>("/requests") });
  const found = useQuery({
    queryKey: ["discover-search", query], queryFn: () => api<SearchAnswer>(`/search?q=${encodeURIComponent(query!)}`), enabled: !!query,
  });
  const listed = useQuery({
    queryKey: ["discover-genre", genre], queryFn: () => api<{ results: Item[] }>(`/discover/genre/${encodeURIComponent(genre!)}`), enabled: !!genre && !query, retry: false,
  });
  const sections = discover.data?.sections ?? [];
  const items = sections.flatMap((s) => s.items);
  // Show the open card's latest status after a request.
  const current = open && ([...(found.data?.results ?? []), ...(listed.data?.results ?? []), ...items].find((i) => keyOf(i) === keyOf(open)) ?? open);
  const results = query ? found : listed;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (text.trim()) setParams({ q: text.trim() });
  }
  const posters = (list: Item[], fill?: boolean) => list.map((item) => <Poster key={keyOf(item)} item={item} fill={fill} onOpen={() => setOpen(item)} />);
  const row = (s: Section) => <Row key={s.title} title={s.title}>{posters(s.items)}</Row>;
  // The library first, then what was asked for, then what is out there; genres sit after the popular ones.
  const own = sections.filter((s) => s.title === "Recently added"), rest = sections.filter((s) => s.title !== "Recently added");
  const split = rest.findIndex((s) => s.title === "Popular manga") + 1 || rest.length;

  return (
    <>
      <h1 className="sr-only">Discover</h1>
      <form role="search" onSubmit={submit} className="relative">
        <Icon name="search" className="pointer-events-none absolute left-4 top-1/2 h-5 w-5 -translate-y-1/2 text-muted" />
        <input className="w-full !rounded-full !py-3 !pl-12 !pr-28 !text-base" placeholder="Search comics and manga" enterKeyHint="search"
          aria-label="Search for a comic or manga" value={text} onChange={(e) => setText(e.target.value)} />
        <span className="absolute right-2 top-1/2 flex -translate-y-1/2 items-center gap-1">
          {(text || query) && (
            <button type="button" aria-label="Clear the search" onClick={() => { setText(""); if (query) setParams({}); }}
              className="rounded-full p-1.5 text-muted hover:bg-hover hover:text-ink"><Icon name="close" className="h-4 w-4" /></button>
          )}
          <Button tone="primary" className="!rounded-full !px-4 !py-1.5" disabled={!text.trim()}>Search</Button>
        </span>
      </form>

      {(query || genre) ? (
        <section className="mt-8">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="!m-0 min-w-0 flex-1 break-words !text-xl !font-bold sm:!text-2xl !normal-case !tracking-normal !text-ink">{query ? `Results for “${query}”` : `${genre} manga`}</h2>
            <Button onClick={() => setParams({})}>Back to Discover</Button>
          </div>
          <ErrorNote error={results.error} />
          {query && found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
          {query && found.data?.no_comics && (
            <p className="mt-2 text-sm text-muted">
              {admin ? <>Only manga was searched: no comic source is set up. <Link className="text-primary underline" to="/settings#metadata">Add a ComicVine key</Link></>
                : "Only manga can be searched at the moment."}
            </p>
          )}
          {results.isLoading && <p role="status" className="sr-only">Searching…</p>}
          {results.data?.results.length === 0 && !(query && found.data?.errors.length) && <div className="mt-4"><Empty>No series found. Try a shorter name.</Empty></div>}
          <Grid>{results.isLoading ? <Skeletons n={14} fill /> : posters(results.data?.results ?? [], true)}</Grid>
        </section>
      ) : (
        <>
          <ErrorNote error={discover.error} />
          {admin && discover.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
          {discover.isLoading && (
            <>
              <p role="status" className="sr-only">Loading…</p>
              {[0, 1].map((n) => <Row key={n} title={<span aria-hidden className="block h-7 w-48 animate-pulse rounded bg-hover" />}><Skeletons n={12} /></Row>)}
            </>
          )}
          {own.map(row)}
          {!!discover.data && !!requests.data?.length && (
            <Row title={admin ? "Recent requests" : "Your requests"}>{requests.data.slice(0, 15).map((r) => <RequestCard key={r.id} r={r} />)}</Row>
          )}
          {rest.slice(0, split).map(row)}
          {items.some((i) => i.genres?.length) && <GenreRow genres={discover.data!.genres} items={items} onPick={(g) => setParams({ genre: g })} />}
          {rest.slice(split).map(row)}
          {discover.data && sections.length === 0 && <div className="mt-6"><Empty>Nothing to show yet. Search above to find a series.</Empty></div>}
        </>
      )}
      {current && <Details item={current} onClose={() => setOpen(null)} />}
    </>
  );
}
