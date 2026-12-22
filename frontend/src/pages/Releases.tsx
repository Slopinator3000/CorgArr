import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, FORMAT_LABEL } from "../api";
import { Badge, Button, ErrorNote, bytes, post, useAction } from "../ui";

type Local = {
  source: "pack"; ref: string; title: string; from: string; format: string; size: number;
  covers: string; issue_id: number | null; improves: boolean;
};
type Found = {
  indexer_id: number; indexer: string; guid: string; title: string; size: number; seeders: number | null;
  loaded: boolean; matches: boolean; contains: string | null; holds: boolean | null;
};
type Releases = { local: Local[]; indexer: Found[]; errors: string[]; has_indexers: boolean };

/** What an automatic search started, as one sentence. */
export function searchSummary(r: { grabbed: number; loaded: number; still_missing: number; qbittorrent: boolean; monitored: number }) {
  if (r.monitored === 0) return "Nothing is monitored in this series, so there is nothing to search for.";
  const parts = [];
  if (r.grabbed) parts.push(`started ${r.grabbed} download(s)`);
  if (r.loaded) parts.push(`loaded ${r.loaded} pack(s) from the indexers; their files appear once indexed`);
  const head = parts.length ? parts.join(", ") : "nothing new found";
  const tail = r.still_missing ? ` ${r.still_missing} still without a release.` : " Everything wanted has a release.";
  return head[0].toUpperCase() + head.slice(1) + "." + tail + (r.qbittorrent ? "" : " qBittorrent is not set up, so packs and indexers were skipped.");
}

/** Interactive search: every release for a series or one issue, each with its own grab button. */
export default function ReleasePicker({ seriesId, issue, onClose }: {
  seriesId: number; issue?: { id: number; number: string }; onClose?: () => void;
}) {
  const [grabbed, setGrabbed] = useState<string[]>([]);
  const key = ["releases", String(seriesId), String(issue?.id ?? "all")];
  const found = useQuery({
    queryKey: key,
    queryFn: () => api<Releases>(`/series/${seriesId}/releases${issue ? `?issue_id=${issue.id}` : ""}`),
    staleTime: Infinity, retry: false,
  });
  const refresh = [key, ["series", String(seriesId)], ["queue"], ["packs"]];
  const grab = useAction(
    (r: Local) => post("/releases/grab", { series_id: seriesId, source: r.source, ref: r.ref, issue_id: r.issue_id })
      .then(() => setGrabbed((g) => [...g, `${r.source}|${r.ref}`])),
    refresh,
  );
  const load = useAction(
    (r: Found) => post("/indexers/load", { indexer_id: r.indexer_id, guid: r.guid }).then(() => setGrabbed((g) => [...g, r.guid])),
    [["packs"]],
  );
  const data = found.data;
  return (
    <div>
      <div className="flex items-center gap-2">
        <h2 className="!m-0 flex-1">Torrent releases{issue ? ` for #${issue.number}` : " for the whole series"}</h2>
        <Button disabled={found.isFetching} onClick={() => found.refetch()}>{found.isFetching ? "Searching…" : "Search again"}</Button>
        {onClose && <Button onClick={onClose}>Show whole series</Button>}
      </div>
      <ErrorNote error={found.error ?? grab.error ?? load.error} />
      {data?.errors.map((e) => <ErrorNote key={e} error={new Error(e)} />)}
      {found.isFetching && !data && <p className="mt-2 text-sm text-muted">Searching loaded packs and the indexers…</p>}

      {data && (
        <>
          <h2>Ready to grab</h2>
          {data.local.length === 0
            ? <p className="text-sm text-muted">No loaded pack has this{issue ? " issue" : " series"}. Load one from the indexer results below, or on the Packs page.</p>
            : (
              <div className="max-h-80 overflow-y-auto">
                <table className="w-full">
                  <thead><tr><th>Release</th><th>From</th><th>Format</th><th>Contains</th><th>Size</th><th /></tr></thead>
                  <tbody>
                    {data.local.map((r) => (
                      <tr key={`${r.source}|${r.ref}`}>
                        <td className="break-all">{r.title}</td>
                        <td className="text-muted">{r.from}</td>
                        <td>{FORMAT_LABEL[r.format] ?? r.format}{!r.improves && <span className="text-xs text-muted"> (no better than what you have)</span>}</td>
                        <td className={r.covers === "contents not set" ? "text-warning" : "text-muted"}>{r.covers}</td>
                        <td className="whitespace-nowrap text-muted">{r.size ? bytes(r.size) : ""}</td>
                        <td className="text-right">
                          {grabbed.includes(`${r.source}|${r.ref}`)
                            ? <Badge tone="busy">Downloading</Badge>
                            : <Button tone={r.improves ? "primary" : "plain"} disabled={grab.isPending} onClick={() => grab.mutate(r)}>Grab</Button>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

          <h2>From the indexers</h2>
          {!data.has_indexers
            ? <p className="text-sm text-muted">No indexers are set up. Add Jackett, Prowlarr or nyaa under Settings, Indexers.</p>
            : data.indexer.length === 0
              ? <p className="text-sm text-muted">The indexers returned nothing for this search.</p>
              : (
                <>
                  <p className="mb-1 text-xs text-muted">
                    Loading a torrent adds it to qBittorrent with nothing downloading. Once its file list is indexed (a few
                    seconds, longer for magnets), press Search again: its files show under Ready to grab.
                  </p>
                  <div className="max-h-80 overflow-y-auto">
                    <table className="w-full">
                      <thead><tr><th>Release</th><th>Contains</th><th>Indexer</th><th>Size</th><th>Seeders</th><th /></tr></thead>
                      <tbody>
                        {data.indexer.map((r) => (
                          <tr key={`${r.indexer_id}|${r.guid}`} className={r.matches && r.holds !== false ? "" : "opacity-60"}>
                            <td className="break-all">{r.title}{!r.matches && <span className="text-xs text-muted"> (another series, or not a comic)</span>}</td>
                            <td className={r.holds ? "text-success" : "text-muted"}>
                              {r.contains}{issue && r.matches && (r.holds ? ` (has #${issue.number})` : r.holds === null ? " (volume contents not set)" : "")}
                            </td>
                            <td className="text-muted">{r.indexer}</td>
                            <td className="whitespace-nowrap text-muted">{r.size ? bytes(r.size) : ""}</td>
                            <td className={r.seeders === 0 ? "text-error" : "text-muted"}>{r.seeders ?? ""}</td>
                            <td className="text-right">
                              {r.loaded || grabbed.includes(r.guid)
                                ? <Badge tone="good">Loaded</Badge>
                                : <Button disabled={load.isPending} onClick={() => load.mutate(r)}>Load pack</Button>}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
        </>
      )}
    </div>
  );
}
