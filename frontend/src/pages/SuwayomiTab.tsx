import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api, type SourceLink } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, post, useAction } from "../ui";

export type Source = { id: string; displayName: string; kind: "comic" | "manga" | "both"; isConfigurable: boolean };
type Chapter = {
  chapter_id: number; name: string; number: number; scanlator: string | null; issue_id: number | null;
  issue_number: string | null; have: boolean; downloading: boolean; duplicate: boolean; coming: boolean;
};

/** Choose a source for this kind of series, search it, and pick the matching title. */
export function SourceSearch({ kind, title, onPick, picking, action = "Link" }: {
  kind: string; title: string; onPick: (mangaId: number) => void; picking: boolean; action?: string;
}) {
  const [source, setSource] = useState("");
  const [text, setText] = useState(title);
  const [query, setQuery] = useState<string | null>(null);
  const sources = useQuery({ queryKey: ["sw-sources", kind], queryFn: () => api<Source[]>(`/suwayomi/sources?kind=${kind}`) });
  const found = useQuery({
    queryKey: ["sw-search", source, query],
    queryFn: () => api<{ id: number; title: string }[]>(`/suwayomi/search?source=${source}&q=${encodeURIComponent(query!)}`),
    enabled: !!query && !!source, retry: false,
  });
  const label = kind === "manga" ? "manga" : "comics";
  return (
    <div>
      <ErrorNote error={sources.error ?? found.error} />
      {sources.data && sources.data.length === 0
        ? <p className="text-sm text-muted">No source is set up for {label}. <Link className="text-primary underline" to="/settings#suwayomi">Install an extension</Link> and say what it is used for.</p>
        : (
          <form className="flex flex-wrap gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); setQuery(text.trim()); }}>
            <select value={source} onChange={(e) => setSource(e.target.value)} aria-label="Source">
              <option value="">Choose a source</option>
              {sources.data?.map((s) => <option key={s.id} value={s.id}>{s.displayName}</option>)}
            </select>
            <input className="min-w-48 flex-1" value={text} onChange={(e) => setText(e.target.value)} aria-label="Title on the source" />
            <Button disabled={!source || !text.trim() || found.isFetching}>{found.isFetching ? "Searching…" : "Find on source"}</Button>
          </form>
        )}
      {found.data?.length === 0 && <p className="mt-2 text-sm text-muted">The source has no match for “{query}”.</p>}
      <ul className="mt-2 max-h-56 overflow-y-auto">
        {found.data?.map((m) => (
          <li key={m.id} className="flex items-center justify-between gap-2 border-t border-line py-1 text-sm">
            <span className="min-w-0 break-words">{m.title}</span>
            <Button disabled={picking} onClick={() => onPick(m.id)}>{action}</Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The Suwayomi window of a series: its linked source and the chapters that source has. */
export default function SuwayomiTab({ series }: { series: { id: number; kind: string; title: string; suwayomi_manga_id: number | null; monitored: boolean; link: SourceLink | null } }) {
  const keys = [["series", String(series.id)], ["sw-chapters", String(series.id)], ["queue"]];
  const unit = series.kind === "manga" ? "chapter" : "issue";
  const link = useAction((id: number) => api(`/series/${series.id}`, { method: "PATCH", body: { suwayomi_manga_id: id } }), keys);
  const find = useAction(() => post(`/series/${series.id}/suwayomi/find`), keys);
  const unlink = useAction(() => api(`/series/${series.id}`, { method: "PATCH", body: { unlink_suwayomi: true } }), keys);
  const chapters = useQuery({
    queryKey: ["sw-chapters", String(series.id)],
    queryFn: () => api<{ linked: boolean; chapters: Chapter[] }>(`/series/${series.id}/suwayomi/chapters`),
    enabled: !!series.suwayomi_manga_id, retry: false,
    refetchInterval: (q) => (q.state.data?.chapters.some((c) => c.downloading) ? 6000 : false),
  });
  const download = useAction((ids: number[] | void) => post(`/series/${series.id}/suwayomi/download`, ids ? { chapter_ids: ids } : {}), keys);

  const info = series.link;
  if (!series.suwayomi_manga_id) {
    return (
      <>
        <p className="mb-3 text-sm text-muted">
          Suwayomi downloads single {unit}s straight from websites, without torrents. Link this series to its page on one
          of your sources. Ticked {unit}s that are missing then download from it by themselves.
        </p>
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded border border-line bg-dark/60 p-3 text-sm">
          <span role="status" className="min-w-0 flex-1 basis-64">
            {info?.looking ? "Looking on your sources. This can take a few minutes; you can close this window."
              : info?.state === "unsure" ? "These have the right name, but something does not agree. Choose one if it is the right book:"
              : info?.state === "none" ? "CorgArr looked and found no title with this name on your sources."
              : info?.state === "wanted" ? "CorgArr looks for it by itself when it searches and torrents do not have what is missing."
              : info?.state === "off" ? "You unlinked this series, so CorgArr does not link it by itself."
              : "CorgArr can compare the name, author and chapters on every installed source."}
          </span>
          <Button tone="primary" disabled={find.isPending || info?.looking} onClick={() => find.mutate()}>{info?.looking ? "Looking…" : "Find automatically"}</Button>
          {!info?.looking && !!info?.options.length && (
            <ul className="basis-full">
              {info.options.map((o) => (
                <li key={o.manga_id} className="flex flex-wrap items-center gap-2 border-t border-line py-1.5">
                  <span className="min-w-0 flex-1 basis-48 break-words">{o.title} <span className="text-muted">on {o.source}: {o.why}. Has {o.covers} missing {unit}(s).</span></span>
                  <Button disabled={link.isPending} onClick={() => link.mutate(o.manga_id)}>Link</Button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <p className="mb-2 text-sm font-medium">Or search a source yourself</p>
        <SourceSearch kind={series.kind} title={series.title} onPick={(id) => link.mutate(id)} picking={link.isPending} />
        <ErrorNote error={link.error ?? find.error} />
      </>
    );
  }
  const rows = chapters.data?.chapters ?? [];
  const missing = rows.filter((c) => c.issue_id && !c.have && !c.duplicate && !c.downloading && !c.coming);
  const unmatched = rows.filter((c) => !c.issue_id).length;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge tone="good">Linked</Badge>
        <span className="flex-1 text-muted">{series.monitored ? `Ticked ${unit}s that are missing download from this source by themselves.`
          : "This series is not monitored, so nothing downloads by itself. You can still download here."}</span>
        <Button disabled={chapters.isFetching} onClick={() => chapters.refetch()}>{chapters.isFetching ? "Checking…" : "Check source again"}</Button>
        <Button tone="primary" disabled={missing.length === 0 || download.isPending} onClick={() => { if (missing.length < 20 || confirm(`Download ${missing.length} ${unit}s now?`)) download.mutate(); }}>
          {download.isPending ? "Queueing…" : `Download ${missing.length} missing`}
        </Button>
        <Button onClick={() => { if (confirm("Unlink this series from its Suwayomi source?")) unlink.mutate(); }}>Unlink</Button>
      </div>
      {info?.state === "auto" && info.note && <p className="mt-2 text-sm text-muted">Linked by CorgArr to {info.note}. Wrong book? Press Unlink.</p>}
      <ErrorNote error={chapters.error ?? download.error ?? unlink.error} />
      {unmatched > 0 && (
        <p className="mt-2 text-sm text-warning">
          {unmatched} {unit}(s) on the source match no {unit} in the metadata, so they cannot be filed. Press Refresh metadata; if the
          metadata is behind the source, they stay unavailable until it catches up.
        </p>
      )}
      {chapters.isLoading && <Loading>Reading the source…</Loading>}
      {chapters.data && rows.length === 0 && <div className="mt-3"><Empty>The source lists no {unit}s for this title.</Empty></div>}
      {rows.length > 0 && (
        <div className="mt-3 max-h-[36rem] overflow-y-auto">
          <table className="stack w-full">
            <thead><tr><th>On the source</th><th>Group</th><th>Library {unit}</th><th>State</th><th /></tr></thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.chapter_id} className={c.duplicate ? "opacity-80" : ""}>
                  <td className="break-words">{c.name}</td>
                  <td className="text-muted">{c.scanlator}</td>
                  <td data-label={`Library ${unit}`} className="text-muted">{c.issue_number ? `#${c.issue_number}` : "No match"}{c.duplicate && " (another version)"}</td>
                  <td>
                    {c.downloading ? <Badge tone="busy">Downloading</Badge>
                      : c.have ? <Badge tone="good">On disk</Badge>
                      : <Badge tone="muted">Missing</Badge>}
                  </td>
                  <td className="text-right">
                    {c.issue_id && !c.downloading && (
                      <Button disabled={download.isPending} onClick={() => download.mutate([c.chapter_id])}>{c.have ? "Download again" : "Download"}</Button>
                    )}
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
