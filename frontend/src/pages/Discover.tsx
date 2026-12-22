import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, MONITOR_LABEL, STATUS, units, type Monitor, type SearchAnswer, type SearchResult, type Status } from "../api";
import { useUser } from "../main";
import { Badge, Button, ButtonLink, Dialog, Empty, ErrorNote, Loading, post, useAction } from "../ui";
import { SourceSearch } from "./SuwayomiTab";

type Item = SearchResult;
type Section = { title: string; items: Item[] };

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
        {item.status && <span className="absolute bottom-1.5 left-1.5"><Badge tone={STATUS[item.status].tone}>{STATUS[item.status].label}</Badge></span>}
      </div>
      <div className="mt-1.5 line-clamp-2 text-sm font-medium leading-tight group-hover:text-primary">{item.title}</div>
      {item.year && <div className="text-xs text-muted">{item.year}</div>}
    </button>
  );
}

function Details({ item, onClose }: { item: Item; onClose: () => void }) {
  const admin = useUser().role === "admin";
  const refresh = [["discover"], ["discover-search"], ["requests"], ["series"], ["wanted"], ["notices"]];
  const [monitor, setMonitor] = useState<Monitor>("all");
  const [linking, setLinking] = useState(false);
  const [done, setDone] = useState<{ id: number; text: string } | null>(null);
  const request = useAction(
    () => post("/requests", item.series_id ? { series_id: item.series_id } : { provider: item.provider, provider_id: item.provider_id }),
    refresh,
  );
  const add = useAction(
    () => post("/series", { provider: item.provider, provider_id: item.provider_id, monitor })
      .then((s) => setDone({ id: (s as { id: number }).id, text: "Added to the library." })),
    refresh,
  );
  // An admin can add a series and link it to a Suwayomi source in one step.
  const link = useAction(
    async (mangaId: number) => {
      const id = item.series_id ?? (await post("/series", { provider: item.provider, provider_id: item.provider_id, monitor }) as { id: number }).id;
      await api(`/series/${id}`, { method: "PATCH", body: { suwayomi_manga_id: mangaId } });
      setDone({ id, text: "Linked to the source." });
      setLinking(false);
    },
    refresh,
  );
  const status: Status = item.status ?? null;
  const unit = units(item.kind);
  return (
    <Dialog title={item.title} onClose={onClose}>
      <div className="flex gap-5">
        {item.cover_url && <img src={item.cover_url} alt="" className="hidden h-64 shrink-0 rounded-lg sm:block" />}
        <div className="min-w-0 flex-1">
          <p className="text-sm text-muted">
            {[item.kind === "manga" ? "Manga" : "Comic", item.year, item.publisher, item.issue_count != null && `${item.issue_count} ${units(item.kind, item.issue_count)}`].filter(Boolean).join(" · ")}
          </p>
          {status && <p className="mt-2"><Badge tone={STATUS[status].tone}>{STATUS[status].label}</Badge></p>}
          <p className="mt-3 max-h-48 overflow-y-auto whitespace-pre-line text-sm text-ink/85">{item.description || "No description."}</p>
          <ErrorNote error={request.error ?? add.error ?? link.error} />
          {admin && !item.series_id && (
            <label className="mt-4 flex flex-wrap items-center gap-2 text-sm">Look for
              <select value={monitor} onChange={(e) => setMonitor(e.target.value as Monitor)}>
                {(Object.keys(MONITOR_LABEL) as Monitor[]).map((m) => <option key={m} value={m}>{MONITOR_LABEL[m]}</option>)}
              </select>
            </label>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-2">
            {!admin && (!status || status === "partial") && !request.isSuccess && (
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
  const [text, setText] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [open, setOpen] = useState<Item | null>(null);
  const discover = useQuery({ queryKey: ["discover"], queryFn: () => api<{ sections: Section[]; errors: string[] }>("/discover"), staleTime: 60_000 });
  const found = useQuery({
    queryKey: ["discover-search", query], queryFn: () => api<SearchAnswer>(`/search?q=${encodeURIComponent(query!)}`), enabled: !!query,
  });
  // Show the open card's latest status after a request.
  const all = [...(found.data?.results ?? []), ...(discover.data?.sections.flatMap((s) => s.items) ?? [])];
  const current = open && (all.find((i) => i.provider === open.provider && i.provider_id === open.provider_id) ?? open);

  function submit(event: FormEvent) {
    event.preventDefault();
    setQuery(text.trim() || null);
  }

  return (
    <>
      <h1 className="sr-only">Discover</h1>
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <input className="min-w-0 flex-1 basis-56 py-2 text-base" placeholder={admin ? "Search for a comic or manga" : "Search for a comic or manga to request"}
          aria-label="Search for a comic or manga" value={text} onChange={(e) => setText(e.target.value)} />
        <Button tone="primary" disabled={!text.trim()}>Search</Button>
        {query && <Button type="button" onClick={() => { setQuery(null); setText(""); }}>Clear</Button>}
      </form>

      {query && (
        <section>
          <h2>Results for “{query}”</h2>
          <ErrorNote error={found.error} />
          {found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
          {found.data?.no_comics && (
            <p className="mb-3 text-sm text-muted">
              {admin ? <>Only manga was searched: no comic source is set up. <Link className="text-primary underline" to="/settings#metadata">Add a ComicVine key</Link></>
                : "Only manga can be searched at the moment."}
            </p>
          )}
          {found.isFetching && <Loading>Searching…</Loading>}
          {found.data && !found.isFetching && found.data.results.length === 0 && found.data.errors.length === 0 && (
            <Empty>No series found. Try a shorter name.</Empty>
          )}
          <div className="flex flex-wrap items-start gap-4">
            {found.data?.results.map((item) => <Poster key={`${item.provider}|${item.provider_id}`} item={item} onOpen={() => setOpen(item)} />)}
          </div>
        </section>
      )}

      <ErrorNote error={discover.error} />
      {discover.isLoading && <Loading>Loading what is trending…</Loading>}
      {admin && discover.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {discover.data?.sections.map((section) => (
        <section key={section.title}>
          <h2>{section.title}</h2>
          <div tabIndex={0} role="group" aria-label={section.title} className="-mx-1 flex items-start gap-4 overflow-x-auto px-1 pb-3 pt-1">
            {section.items.map((item) => <Poster key={`${item.provider}|${item.provider_id}`} item={item} onOpen={() => setOpen(item)} />)}
          </div>
        </section>
      ))}
      {discover.data && discover.data.sections.length === 0 && <div className="mt-6"><Empty>Nothing to show yet. Search above to find a series.</Empty></div>}
      {current && <Details item={current} onClose={() => setOpen(null)} />}
    </>
  );
}
