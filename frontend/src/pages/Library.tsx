import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, MONITOR_LABEL, units, type Monitor, type SearchAnswer, type SearchResult, type SeriesDetail, type SeriesSummary } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, post, TabLinks, useAction } from "../ui";
import { JobLine, useJob } from "./Wanted";

function Cover({ url, title }: { url: string | null; title: string }) {
  return url
    ? <img src={url} alt="" loading="lazy" className="aspect-[2/3] w-full rounded object-cover" />
    : <div className="flex aspect-[2/3] w-full items-center justify-center rounded bg-hover p-2 text-center text-xs text-muted">{title}</div>;
}

function AddSeries() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [monitor, setMonitor] = useState<Monitor>("all");
  const [added, setAdded] = useState<{ id: number; title: string; ticked: number; kind: string } | null>(null);
  const found = useQuery({
    queryKey: ["search", query], queryFn: () => api<SearchAnswer>(`/search?q=${encodeURIComponent(query!)}`), enabled: !!query,
  });
  const add = useAction(
    (r: SearchResult) => post("/series", { provider: r.provider, provider_id: r.provider_id, monitor }).then((s) => {
      const made = s as SeriesDetail;
      setAdded({ id: made.id, title: made.title, kind: made.kind, ticked: made.issues.filter((i) => i.monitored).length });
    }),
    [["series"], ["search"], ["discover"], ["wanted"]],
  );

  function submit(event: FormEvent) {
    event.preventDefault();
    if (text.trim()) { setQuery(text.trim()); setAdded(null); }
  }

  return (
    <section>
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <input className="min-w-0 flex-1 basis-60" placeholder="Search for a comic or manga to add" aria-label="Search for a series to add" value={text} onChange={(e) => setText(e.target.value)} />
        <Button tone="primary" disabled={!text.trim()}>Search</Button>
        {query && <Button type="button" onClick={() => { setQuery(null); setText(""); setAdded(null); }}>Close</Button>}
      </form>
      <ErrorNote error={found.error ?? add.error} />
      {added && (
        <p role="status" className="mt-3 text-sm text-success">
          Added <Link className="underline" to={`/series/${added.id}`}>{added.title}</Link>.{" "}
          {added.ticked ? `CorgArr now looks for ${added.ticked} ${units(added.kind, added.ticked)}.` : "Nothing is being looked for yet."}
        </p>
      )}
      {found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {found.data?.no_comics && <p className="mt-3 text-sm text-warning">Only manga was searched: no comic source is set up. <Link className="text-primary underline" to="/settings#metadata">Add a ComicVine key</Link></p>}
      {found.isFetching && <Loading>Searching…</Loading>}
      {found.data && !found.isFetching && query && (
        found.data.results.length === 0
          ? (found.data.errors.length === 0 && <p className="mt-3 text-sm text-muted">No series found for “{query}”. Try a shorter name.</p>)
          : (
            <>
              <label className="mt-3 flex flex-wrap items-center gap-2 text-sm">When adding, look for
                <select value={monitor} onChange={(e) => setMonitor(e.target.value as Monitor)}>
                  {(Object.keys(MONITOR_LABEL) as Monitor[]).map((m) => <option key={m} value={m}>{MONITOR_LABEL[m]}</option>)}
                </select>
              </label>
              <ul className="mt-2 divide-y divide-line rounded border border-line">
                {found.data.results.map((r) => (
                  <li key={`${r.provider}-${r.provider_id}`} className="flex items-center gap-3 px-3 py-2">
                    <div className="w-10 shrink-0"><Cover url={r.cover_url} title="" /></div>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium">{r.title} {r.year && <span className="text-muted">({r.year})</span>}</div>
                      <div className="text-xs text-muted">
                        {[r.kind === "manga" ? "Manga" : "Comic", r.publisher, r.issue_count != null && `${r.issue_count} ${units(r.kind, r.issue_count)}`].filter(Boolean).join(" · ")}
                      </div>
                    </div>
                    {r.series_id
                      ? <Link to={`/series/${r.series_id}`} className="text-sm text-primary hover:underline">In library</Link>
                      : <Button disabled={add.isPending} onClick={() => add.mutate(r)}>{add.isPending && add.variables === r ? "Adding…" : "Add"}</Button>}
                  </li>
                ))}
              </ul>
            </>
          )
      )}
    </section>
  );
}

export function LibraryTabs() {
  return (
    <>
      <h1 className="mb-2">Library</h1>
      <TabLinks tabs={[{ to: "/library", label: "Series" }, { to: "/library/import", label: "Import" }]} />
    </>
  );
}

export default function Library() {
  const series = useQuery({ queryKey: ["series"], queryFn: () => api<SeriesSummary[]>("/series") });
  const scan = useJob("scan", [["series"], ["wanted"]]);
  const [filter, setFilter] = useState("");
  const [show, setShow] = useState("all");
  const text = filter.trim().toLowerCase();
  const shown = series.data?.filter((s) =>
    (!text || s.title.toLowerCase().includes(text)) &&
    (show === "all" || (show === "missing" ? s.have_count < s.issue_count : show === "monitored" ? s.monitored : s.kind === show)));
  return (
    <>
      <LibraryTabs />
      <AddSeries />
      <div className="mb-3 mt-6 flex flex-wrap items-center gap-2">
        <input className="w-56" placeholder="Filter by title" aria-label="Filter by title" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <select value={show} onChange={(e) => setShow(e.target.value)} aria-label="Show">
          <option value="all">All series</option>
          <option value="comic">Comics</option>
          <option value="manga">Manga</option>
          <option value="monitored">Monitored</option>
          <option value="missing">Not complete</option>
        </select>
        <span className="flex-1 text-sm text-muted">{shown?.length ?? 0} of {series.data?.length ?? 0} series</span>
        <Button disabled={scan.running} title="Record files added to the library folder by hand, and forget ones that are gone. This also happens once a day."
          onClick={() => scan.start.mutate()}>{scan.running ? "Checking…" : "Check library folder"}</Button>
      </div>
      <JobLine job={scan.job} error={scan.start.error} />
      <ErrorNote error={series.error} />
      {series.isLoading && <Loading />}
      {series.data?.length === 0 && (
        <Empty>Nothing here yet. Search above to add a series, or <Link className="text-primary hover:underline" to="/library/import">import files you already have</Link>.</Empty>
      )}
      {!!series.data?.length && shown?.length === 0 && <Empty>No series matches this filter.</Empty>}
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-6">
        {shown?.map((s) => (
          <Link key={s.id} to={`/series/${s.id}`} className="group">
            <Cover url={s.cover_url} title={s.title} />
            <div className="mt-1 truncate text-sm font-medium group-hover:text-primary">{s.title}</div>
            <div className="flex flex-wrap items-center gap-1 text-xs text-muted">
              <span className="whitespace-nowrap">{s.have_count} / {s.issue_count}</span>
              {s.issue_count > 0 && s.have_count === s.issue_count && <Badge tone="good">Complete</Badge>}
              {!s.monitored && <Badge tone="muted">Not monitored</Badge>}
            </div>
          </Link>
        ))}
      </div>
    </>
  );
}
