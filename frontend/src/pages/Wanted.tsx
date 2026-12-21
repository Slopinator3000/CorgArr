import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";
import { searchSummary } from "./Releases";

type Row = {
  series_id: number; title: string; year: number | null; kind: string; missing_count: number;
  monitored_count: number; downloading_count: number; numbers: string[]; last_search: string | null;
};

export default function Wanted() {
  const [results, setResults] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const wanted = useQuery({ queryKey: ["wanted"], queryFn: () => api<Row[]>("/wanted"), refetchInterval: 30000 });
  const all = useAction(() => post("/tasks/search"), [["wanted"], ["queue"]]);
  const one = useAction(
    (id: number) => {
      setBusy(id);
      return post(`/series/${id}/search`)
        .then((r) => setResults((x) => ({ ...x, [id]: searchSummary(r as Parameters<typeof searchSummary>[0]) })))
        .catch((e: Error) => setResults((x) => ({ ...x, [id]: `Failed: ${e.message}` })))
        .finally(() => setBusy(null));
    },
    [["wanted"], ["queue"]],
  );
  const total = wanted.data?.reduce((n, r) => n + r.missing_count, 0) ?? 0;
  return (
    <>
      <div className="flex items-center gap-2">
        <h1 className="flex-1">Wanted</h1>
        <Button tone="primary" disabled={all.isPending || !wanted.data?.length} onClick={() => all.mutate()}>
          {all.isPending ? "Searching…" : "Search all"}
        </Button>
      </div>
      <p className="mt-1 text-sm text-muted">
        Monitored issues that are not on disk: {total} across {wanted.data?.length ?? 0} series. The scheduled search runs every 15 minutes
        against loaded packs and Suwayomi, and twice a day against the indexers. A search started here runs now.
      </p>
      <ErrorNote error={wanted.error ?? all.error} />
      {all.isSuccess && <p className="mt-2 text-sm text-success">Search finished. Started downloads show under Queue.</p>}
      {wanted.data?.length === 0 && <div className="mt-4"><Empty>Nothing is wanted: every monitored issue is on disk.</Empty></div>}
      {!!wanted.data?.length && (
        <table className="mt-4 w-full">
          <thead><tr><th>Series</th><th>Missing</th><th>Last indexer search</th><th /></tr></thead>
          <tbody>
            {wanted.data.map((r) => (
              <tr key={r.series_id}>
                <td>
                  <Link className="font-medium hover:text-primary" to={`/series/${r.series_id}`}>{r.title}</Link>
                  {r.year && <span className="text-muted"> ({r.year})</span>}
                  {results[r.series_id] && (
                    <div className={`text-xs ${results[r.series_id].startsWith("Failed") ? "text-error" : "text-muted"}`}>{results[r.series_id]}</div>
                  )}
                </td>
                <td>
                  {r.missing_count} of {r.monitored_count}
                  {r.downloading_count > 0 && <> <Badge tone="busy">{r.downloading_count} downloading</Badge></>}
                  <div className="max-w-md break-words text-xs text-muted">
                    #{r.numbers.join(", #")}{r.missing_count > r.numbers.length && ` and ${r.missing_count - r.numbers.length} more`}
                  </div>
                </td>
                <td className="whitespace-nowrap text-muted">{r.last_search ? new Date(r.last_search + "Z").toLocaleString() : "Never"}</td>
                <td className="text-right">
                  <Button disabled={busy !== null} onClick={() => one.mutate(r.series_id)}>{busy === r.series_id ? "Searching…" : "Search"}</Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
