import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type SearchResult, type SeriesSummary } from "../api";
import { useUser } from "../main";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";

function Cover({ url, title }: { url: string | null; title: string }) {
  return url
    ? <img src={url} alt="" loading="lazy" className="aspect-[2/3] w-full rounded object-cover" />
    : <div className="flex aspect-[2/3] w-full items-center justify-center rounded bg-hover p-2 text-center text-xs text-muted">{title}</div>;
}

function AddSeries() {
  const admin = useUser().role === "admin";
  const [kind, setKind] = useState("comic");
  const [text, setText] = useState("");
  const [query, setQuery] = useState<{ q: string; kind: string } | null>(null);
  const found = useQuery({
    queryKey: ["search", query],
    queryFn: () => api<{ results: SearchResult[]; errors: string[] }>(`/search?kind=${query!.kind}&q=${encodeURIComponent(query!.q)}`),
    enabled: !!query,
  });
  const add = useAction(
    (r: SearchResult) => admin
      ? post("/series", { provider: r.provider, provider_id: r.provider_id })
      : post("/requests", { provider: r.provider, provider_id: r.provider_id }),
    [["series"], ["search"], ["requests"]],
  );

  function submit(event: FormEvent) {
    event.preventDefault();
    if (text.trim()) setQuery({ q: text.trim(), kind });
  }

  return (
    <section>
      <form onSubmit={submit} className="flex gap-2">
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Type">
          <option value="comic">Comics</option>
          <option value="manga">Manga</option>
        </select>
        <input className="flex-1" placeholder="Search for a series to add" value={text} onChange={(e) => setText(e.target.value)} />
        <Button tone="primary" disabled={!text.trim()}>Search</Button>
        {query && <Button type="button" onClick={() => { setQuery(null); setText(""); }}>Close</Button>}
      </form>
      <ErrorNote error={found.error ?? add.error} />
      {found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {found.isFetching && <p className="mt-3 text-sm text-muted">Searching…</p>}
      {found.data && !found.isFetching && query && (
        found.data.results.length === 0
          ? (found.data.errors.length === 0 && <p className="mt-3 text-sm text-muted">No series found for “{query.q}”.</p>)
          : (
            <ul className="mt-3 divide-y divide-line rounded border border-line">
              {found.data.results.map((r) => (
                <li key={`${r.provider}-${r.provider_id}`} className="flex items-center gap-3 px-3 py-2">
                  <div className="w-10 shrink-0"><Cover url={r.cover_url} title="" /></div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium">{r.title} {r.year && <span className="text-muted">({r.year})</span>}</div>
                    <div className="text-xs text-muted">
                      {[r.publisher, r.issue_count != null && `${r.issue_count} ${r.kind === "manga" ? "chapters" : "issues"}`, r.provider].filter(Boolean).join(" · ")}
                    </div>
                  </div>
                  {r.series_id
                    ? <Link to={`/series/${r.series_id}`} className="text-sm text-primary hover:underline">In library</Link>
                    : <Button disabled={add.isPending} onClick={() => add.mutate(r)}>{admin ? "Add" : "Request"}</Button>}
                </li>
              ))}
            </ul>
          )
      )}
    </section>
  );
}

export default function Library() {
  const series = useQuery({ queryKey: ["series"], queryFn: () => api<SeriesSummary[]>("/series") });
  const [filter, setFilter] = useState("");
  const [show, setShow] = useState("all");
  const text = filter.trim().toLowerCase();
  const shown = series.data?.filter((s) =>
    (!text || s.title.toLowerCase().includes(text)) &&
    (show === "all" || (show === "missing" ? s.have_count < s.issue_count : show === "monitored" ? s.monitored : s.kind === show)));
  return (
    <>
      <h1>Library</h1>
      <p className="mb-3 mt-1 text-sm text-muted">Add a series directly, without a request.</p>
      <AddSeries />
      <div className="mb-3 mt-6 flex flex-wrap items-center gap-2">
        <input className="w-64" placeholder="Filter by title" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <select value={show} onChange={(e) => setShow(e.target.value)} aria-label="Show">
          <option value="all">All series</option>
          <option value="comic">Comics</option>
          <option value="manga">Manga</option>
          <option value="monitored">Monitored</option>
          <option value="missing">Missing issues</option>
        </select>
        <span className="text-sm text-muted">{shown?.length ?? 0} of {series.data?.length ?? 0} series</span>
      </div>
      <ErrorNote error={series.error} />
      {series.data?.length === 0 && <Empty>Nothing here yet. Search above to add your first series.</Empty>}
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-6">
        {shown?.map((s) => (
          <Link key={s.id} to={`/series/${s.id}`} className="group">
            <Cover url={s.cover_url} title={s.title} />
            <div className="mt-1 truncate text-sm font-medium group-hover:text-primary">{s.title}</div>
            <div className="flex items-center gap-1 text-xs text-muted">
              {s.have_count} / {s.issue_count}
              {s.issue_count > 0 && s.have_count === s.issue_count && <Badge tone="good">Complete</Badge>}
              {!s.monitored && <Badge tone="muted">Unmonitored</Badge>}
            </div>
          </Link>
        ))}
      </div>
    </>
  );
}
