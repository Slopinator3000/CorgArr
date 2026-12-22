import { useQuery } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type SeriesDetail, type SeriesSummary } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, bytes, useAction } from "../ui";
import { ActivityTabs } from "./Activity";

type Pack = { id: number; infohash: string; name: string; state: string; file_count: number; matched: number; selected: number; running: number };
type PackFile = {
  id: number; path: string; size: number; status: "indexed" | "selected" | "imported"; progress: number;
  parsed: { series: string | null; number: string | null; format: string | null };
  match: string | null; manual: boolean;
};

function MatchPicker({ file, packId, onDone }: { file: PackFile; packId: number; onDone: () => void }) {
  const [seriesId, setSeriesId] = useState("");
  const [target, setTarget] = useState("");
  const all = useQuery({ queryKey: ["series"], queryFn: () => api<SeriesSummary[]>("/series") });
  const detail = useQuery({ queryKey: ["series", seriesId], queryFn: () => api<SeriesDetail>(`/series/${seriesId}`), enabled: !!seriesId });
  const save = useAction((body: object) => api(`/packs/files/${file.id}/match`, { method: "PUT", body }).then(onDone),
    [["pack-files", String(packId)], ["packs"]]);
  return (
    <div className="flex flex-wrap items-center gap-2 py-1">
      <select value={seriesId} onChange={(e) => { setSeriesId(e.target.value); setTarget(""); }} aria-label="Series">
        <option value="">Series…</option>
        {all.data?.map((s) => <option key={s.id} value={s.id}>{s.title}{s.year ? ` (${s.year})` : ""}</option>)}
      </select>
      <select value={target} onChange={(e) => setTarget(e.target.value)} disabled={!detail.data} aria-label="Issue or edition">
        <option value="">Issue or edition…</option>
        {detail.data?.editions.map((e) => <option key={`e${e.id}`} value={`e${e.id}`}>{e.title}</option>)}
        {detail.data?.issues.map((i) => <option key={`i${i.id}`} value={`i${i.id}`}>#{i.number}</option>)}
      </select>
      <Button tone="primary" disabled={!target}
        onClick={() => save.mutate(target[0] === "e" ? { edition_id: Number(target.slice(1)) } : { issue_id: Number(target.slice(1)) })}>
        Save
      </Button>
      {file.match && <Button onClick={() => save.mutate({})}>Clear match</Button>}
      <Button onClick={onDone}>Cancel</Button>
      <ErrorNote error={save.error} />
    </div>
  );
}

function Files({ pack }: { pack: Pack }) {
  const [filter, setFilter] = useState("all");
  const [editing, setEditing] = useState<number | null>(null);
  const files = useQuery({
    queryKey: ["pack-files", String(pack.id)], queryFn: () => api<PackFile[]>(`/packs/${pack.id}/files`),
    refetchInterval: (q) => (q.state.data?.some((f) => f.status === "selected") ? 5000 : false),
  });
  const shown = files.data?.filter((f) =>
    filter === "all" || (filter === "unmatched" ? !f.match : filter === "matched" ? !!f.match : f.status !== "indexed"));
  return (
    <div className="border-t border-line bg-dark/60 px-3 py-2">
      <div className="mb-2 flex items-center gap-2 text-sm">
        Show
        <select value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter files">
          <option value="all">All files</option>
          <option value="matched">Matched</option>
          <option value="unmatched">Unmatched</option>
          <option value="selected">Downloaded or downloading</option>
        </select>
      </div>
      <ErrorNote error={files.error} />
      {files.isLoading && <Loading />}
      {shown?.length === 0 && <p className="py-2 text-sm text-muted">No files in this view.</p>}
      <div className="max-h-[32rem] overflow-y-auto">
        <table className="stack w-full">
          <tbody>
            {shown?.map((f) => (
              <tr key={f.id}>
                <td className="break-all">
                  {f.path}
                  {editing === f.id && <MatchPicker file={f} packId={pack.id} onDone={() => setEditing(null)} />}
                </td>
                <td className="whitespace-nowrap text-muted">{bytes(f.size)}</td>
                <td>
                  {f.match
                    ? <span className="text-success">{f.match}</span>
                    : <span className="text-muted">{f.parsed.series ? `Unmatched: ${f.parsed.series} ${f.parsed.number ?? ""}` : "Not a comic file"}</span>}
                </td>
                <td>
                  {f.status === "imported" ? <Badge tone="good">Imported</Badge>
                    : f.status === "selected" ? <Badge tone="busy">{Math.round(f.progress * 100)}%</Badge>
                    : <Badge tone="muted">Not downloaded</Badge>}
                </td>
                <td className="text-right">
                  {f.status === "indexed" && editing !== f.id && <Button onClick={() => setEditing(f.id)}>Match</Button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type Release = { indexer_id: number; indexer: string; guid: string; title: string; size: number; seeders: number | null; loaded: boolean };

function IndexerSearch() {
  const [text, setText] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [loadedNow, setLoadedNow] = useState<string[]>([]);
  const found = useQuery({
    queryKey: ["indexer-search", query],
    queryFn: () => api<{ results: Release[]; errors: string[] }>(`/indexers/search?q=${encodeURIComponent(query!)}`),
    enabled: !!query, staleTime: Infinity, retry: false,
  });
  const load = useAction((r: Release) => api("/indexers/load", { body: { indexer_id: r.indexer_id, guid: r.guid } })
    .then(() => setLoadedNow((l) => [...l, r.guid])), [["packs"]]);
  return (
    <>
      <h2>Search indexers</h2>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) setQuery(text.trim()); }}>
        <input className="min-w-0 flex-1" aria-label="Search the indexers" placeholder="Search the indexers for a pack" value={text} onChange={(e) => setText(e.target.value)} />
        <Button disabled={!text.trim() || found.isFetching}>{found.isFetching ? "Searching…" : "Search"}</Button>
      </form>
      <ErrorNote error={found.error ?? load.error} />
      {found.data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {found.data && !found.isFetching && found.data.results.length === 0 && found.data.errors.length === 0 && (
        <p className="mt-2 text-sm text-muted">No results for “{query}”. <Link className="text-primary underline" to="/settings#indexers">Check the indexers</Link></p>
      )}
      {!!found.data?.results.length && (
        <div className="mt-2 max-h-96 overflow-y-auto">
          <table className="stack w-full">
            <thead><tr><th>Release</th><th>Indexer</th><th>Size</th><th>Seeders</th><th /></tr></thead>
            <tbody>
              {found.data.results.map((r) => (
                <tr key={`${r.indexer_id}|${r.guid}`}>
                  <td className="break-all">{r.title}</td>
                  <td className="text-muted">{r.indexer}</td>
                  <td className="whitespace-nowrap text-muted">{r.size ? bytes(r.size) : ""}</td>
                  <td data-label="Seeders" className={r.seeders === 0 ? "text-error" : "text-muted"}>{r.seeders ?? ""}</td>
                  <td className="text-right">
                    {r.loaded || loadedNow.includes(r.guid)
                      ? <Badge tone="good">Loaded</Badge>
                      : <Button disabled={load.isPending} onClick={() => load.mutate(r)}>Load pack</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export default function Packs() {
  const [magnet, setMagnet] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const packs = useQuery({
    queryKey: ["packs"], queryFn: () => api<Pack[]>("/packs"),
    refetchInterval: (q) => (q.state.data?.some((p) => p.state === "loading") ? 4000 : 30000),
  });
  const add = useAction((form: FormData) => api("/packs", { form }).then(() => {
    setMagnet("");
    if (fileInput.current) fileInput.current.value = "";
  }), [["packs"]]);
  const remove = useAction((id: number) => api(`/packs/${id}`, { method: "DELETE" }), [["packs"], ["queue"], ["notices"], ["series"], ["wanted"]]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const form = new FormData();
    const file = fileInput.current?.files?.[0];
    if (file) form.append("file", file);
    else form.append("magnet", magnet.trim());
    add.mutate(form);
  }

  return (
    <>
      <ActivityTabs />
      <p className="text-sm text-muted">
        A pack is a torrent CorgArr can pick single files from. It is loaded into qBittorrent with nothing downloading, and
        only the files the library needs are switched on. Packs are also loaded by themselves when a search finds one.
      </p>
      <form onSubmit={submit} className="mt-4 flex flex-wrap items-center gap-2">
        <input className="min-w-0 flex-1 basis-60" placeholder="Magnet link" aria-label="Magnet link" value={magnet} onChange={(e) => setMagnet(e.target.value)} />
        <span className="text-sm text-muted">or</span>
        <input ref={fileInput} type="file" accept=".torrent" aria-label="Torrent file" />
        <Button tone="primary" disabled={add.isPending}>{add.isPending ? "Loading…" : "Load pack"}</Button>
      </form>
      <ErrorNote error={add.error ?? packs.error ?? remove.error} />

      <IndexerSearch />

      <h2>Loaded packs</h2>
      {packs.isLoading && <Loading />}
      {packs.data?.length === 0 && <Empty>No packs loaded. Search the indexers, or add a magnet link or .torrent file above.</Empty>}
      <div className="divide-y divide-line rounded border border-line empty:hidden">
        {packs.data?.map((p) => (
          <div key={p.id}>
            <div className="flex items-center gap-3 px-3 py-2">
              <button className="min-w-0 flex-1 text-left" aria-expanded={open === p.id} onClick={() => setOpen(open === p.id ? null : p.id)}>
                <div className="truncate text-sm font-medium">{p.name}</div>
                <div className="text-xs text-muted">
                  {p.state === "loading"
                    ? "Waiting for qBittorrent to fetch the file list…"
                    : `${p.file_count} files · ${p.matched} matched to the library · ${p.selected} downloaded or downloading`}
                </div>
              </button>
              {p.state === "loading" && <Badge tone="busy">Loading</Badge>}
              {p.state === "gone" && <Badge tone="bad">Not in qBittorrent</Badge>}
              <Button tone="danger" onClick={() => {
                if (confirm(`Forget "${p.name}"? The torrent stays in qBittorrent.${p.running ? ` ${p.running} running download(s) from it stop.` : ""}`)) remove.mutate(p.id);
              }}>Forget</Button>
            </div>
            {open === p.id && p.state !== "loading" && <Files pack={p} />}
          </div>
        ))}
      </div>
    </>
  );
}
