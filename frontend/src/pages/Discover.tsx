import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type SearchResult } from "../api";
import { useUser } from "../main";
import { Badge, Button, ErrorNote, post, useAction } from "../ui";
import { SourceSearch } from "./SuwayomiTab";

type Status = "available" | "partial" | "requested" | "pending" | null;
type Item = SearchResult & { status: Status; description?: string | null };
type Section = { title: string; items: Item[] };

const STATUS: Record<Exclude<Status, null>, { label: string; tone: "good" | "busy" | "muted" }> = {
  available: { label: "Available", tone: "good" },
  partial: { label: "Partly available", tone: "good" },
  requested: { label: "Requested", tone: "busy" },
  pending: { label: "Awaiting approval", tone: "muted" },
};

function Poster({ item, onOpen }: { item: Item; onOpen: () => void }) {
  return (
    <button onClick={onOpen} className="group w-36 shrink-0 text-left sm:w-40">
      <div className="relative aspect-[2/3] overflow-hidden rounded-lg border border-line bg-dark transition group-hover:border-primary group-focus-visible:border-primary">
        {item.cover_url
          ? <img src={item.cover_url} alt="" loading="lazy" className="h-full w-full object-cover transition group-hover:scale-105" />
          : <div className="flex h-full items-center justify-center p-2 text-center text-xs text-muted">{item.title}</div>}
        <span className="absolute left-1.5 top-1.5 rounded bg-main/85 px-1.5 py-0.5 text-[0.65rem] font-medium uppercase tracking-wide text-ink">
          {item.kind}
        </span>
        {item.status && <span className="absolute right-1.5 top-1.5"><Badge tone={STATUS[item.status].tone}>{STATUS[item.status].label}</Badge></span>}
      </div>
      <div className="mt-1.5 line-clamp-2 text-sm font-medium leading-tight group-hover:text-primary">{item.title}</div>
      {item.year && <div className="text-xs text-muted">{item.year}</div>}
    </button>
  );
}

function Details({ item, onClose }: { item: Item; onClose: () => void }) {
  const request = useAction(
    () => post("/requests", item.series_id ? { series_id: item.series_id } : { provider: item.provider, provider_id: item.provider_id }),
    [["discover"], ["discover-search"], ["requests"], ["series"]],
  );
  // Admins can add the series and link it to a Suwayomi source in one step.
  const admin = useUser().role === "admin";
  const [linking, setLinking] = useState(false);
  const [linked, setLinked] = useState<number | null>(null);
  const link = useAction(
    async (mangaId: number) => {
      const made = item.series_id
        ? { series_id: item.series_id }
        : await post("/requests", { provider: item.provider, provider_id: item.provider_id }) as { series_id: number };
      await api(`/series/${made.series_id}`, { method: "PATCH", body: { suwayomi_manga_id: mangaId } });
      setLinked(made.series_id);
    },
    [["discover"], ["discover-search"], ["requests"], ["series"]],
  );
  useEffect(() => {
    const close = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [onClose]);
  const status: Status = request.isSuccess ? (item.status ?? "requested") : item.status;
  const unit = item.kind === "manga" ? "chapters" : "issues";
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center bg-black/70 p-0 sm:items-center sm:p-6" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={item.title} onClick={(e) => e.stopPropagation()}
        className="flex max-h-full w-full max-w-3xl gap-5 overflow-y-auto rounded-t-xl border border-line bg-main p-5 sm:rounded-xl">
        {item.cover_url && <img src={item.cover_url} alt="" className="hidden h-64 rounded-lg sm:block" />}
        <div className="min-w-0 flex-1">
          <h1 className="leading-tight">{item.title} {item.year && <span className="font-normal text-muted">({item.year})</span>}</h1>
          <p className="mt-1 text-sm text-muted">
            {[item.kind === "manga" ? "Manga" : "Comic", item.publisher, item.issue_count != null && `${item.issue_count} ${unit}`].filter(Boolean).join(" · ")}
          </p>
          {status && <p className="mt-2"><Badge tone={STATUS[status].tone}>{STATUS[status].label}</Badge></p>}
          <p className="mt-3 max-h-48 overflow-y-auto whitespace-pre-line text-sm text-ink/85">{item.description || "No description."}</p>
          <ErrorNote error={request.error} />
          <div className="mt-4 flex flex-wrap gap-2">
            {!status && <Button tone="primary" disabled={request.isPending} onClick={() => request.mutate()}>{request.isPending ? "Requesting…" : "Request"}</Button>}
            {status === "partial" && !request.isSuccess && (
              <Button tone="primary" disabled={request.isPending} onClick={() => request.mutate()}>Request the rest</Button>
            )}
            {request.isSuccess && <span className="self-center text-sm text-success">Request sent.</span>}
            {item.series_id && <Link to={`/series/${item.series_id}`}><Button>Open series</Button></Link>}
            {admin && !linking && !linked && <Button onClick={() => setLinking(true)}>Link a Suwayomi source…</Button>}
            <Button onClick={onClose}>Close</Button>
          </div>
          {admin && linking && !linked && (
            <div className="mt-4 border-t border-line pt-3">
              <p className="mb-2 text-sm text-muted">
                Find this title on a source. Linking {item.series_id ? "it" : "adds the series to the library, monitored, and"} downloads
                its missing {unit} from that source.
              </p>
              <SourceSearch kind={item.kind} title={item.title} action={item.series_id ? "Link" : "Add and link"}
                picking={link.isPending} onPick={(id) => link.mutate(id)} />
              <ErrorNote error={link.error} />
            </div>
          )}
          {linked && (
            <p className="mt-3 text-sm text-success">
              Linked. <Link className="underline" to={`/series/${linked}`}>Open the series</Link> to see its Suwayomi tab.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

export default function Discover() {
  const [kind, setKind] = useState("comic");
  const [text, setText] = useState("");
  const [query, setQuery] = useState<{ q: string; kind: string } | null>(null);
  const [open, setOpen] = useState<Item | null>(null);
  const discover = useQuery({ queryKey: ["discover"], queryFn: () => api<{ sections: Section[]; errors: string[] }>("/discover"), staleTime: 60_000 });
  const found = useQuery({
    queryKey: ["discover-search", query],
    queryFn: () => api<{ results: Item[]; errors: string[] }>(`/search?kind=${query!.kind}&q=${encodeURIComponent(query!.q)}`),
    enabled: !!query,
  });
  // Show the open card's latest status after a request.
  const all = [...(found.data?.results ?? []), ...(discover.data?.sections.flatMap((s) => s.items) ?? [])];
  const current = open && (all.find((i) => i.provider === open.provider && i.provider_id === open.provider_id) ?? open);

  function submit(event: FormEvent) {
    event.preventDefault();
    setQuery(text.trim() ? { q: text.trim(), kind } : null);
  }

  return (
    <>
      <form onSubmit={submit} className="flex gap-2">
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Type" className="py-2">
          <option value="comic">Comics</option>
          <option value="manga">Manga</option>
        </select>
        <input className="flex-1 py-2 text-base" placeholder="Search for a series to request" value={text} onChange={(e) => setText(e.target.value)} />
        <Button tone="primary" disabled={!text.trim()}>Search</Button>
        {query && <Button type="button" onClick={() => { setQuery(null); setText(""); }}>Clear</Button>}
      </form>

      {query && (
        <section>
          <h2>Results for “{query.q}”</h2>
          <ErrorNote error={found.error} />
          {found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
          {found.isFetching && <p className="text-sm text-muted">Searching…</p>}
          {found.data && !found.isFetching && found.data.results.length === 0 && found.data.errors.length === 0 && (
            <p className="text-sm text-muted">No series found. Try the other type or a shorter name.</p>
          )}
          <div className="flex flex-wrap gap-4">
            {found.data?.results.map((item) => <Poster key={`${item.provider}|${item.provider_id}`} item={item} onOpen={() => setOpen(item)} />)}
          </div>
        </section>
      )}

      <ErrorNote error={discover.error} />
      {discover.isLoading && <p className="mt-6 text-sm text-muted">Loading what is trending…</p>}
      {discover.data?.sections.map((section) => (
        <section key={section.title}>
          <h2>{section.title}</h2>
          <div className="-mx-1 flex gap-4 overflow-x-auto px-1 pb-3">
            {section.items.map((item) => <Poster key={`${item.provider}|${item.provider_id}`} item={item} onOpen={() => setOpen(item)} />)}
          </div>
        </section>
      ))}
      {discover.data && discover.data.sections.length === 0 && (
        <p className="mt-6 text-sm text-muted">Nothing to show yet. Search above to request a series.</p>
      )}
      {current && <Details item={current} onClose={() => setOpen(null)} />}
    </>
  );
}
