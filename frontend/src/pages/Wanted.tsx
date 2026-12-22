import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, FORMAT_LABEL, units, when } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, post, TabLinks, useAction } from "../ui";
import { searchSummary, type SearchResultCounts } from "./Releases";

type Head = { series_id: number; title: string; year: number | null; kind: string; downloading_count: number };
type Missing = Head & { missing_count: number; monitored_count: number; numbers: string[]; last_search: string | null };
type Upgrade = Head & { below_count: number; cutoff: string; available: { title: string; format: string; replaces: number; covers: string }[] };
type Answer = { missing: Missing[]; upgrades: Upgrade[]; ask: boolean; recycle: boolean };
export type Job = { running: boolean; done: number; of: number; message: string | null; ok: boolean | null; finished: string | null };

/** A job that runs on the server. It keeps going when the page is left, and shows how far it is. */
export function useJob(name: "search" | "scan", refresh: string[][]) {
  const client = useQueryClient();
  const seen = useRef<string | null | undefined>(undefined);
  const jobs = useQuery({
    queryKey: ["jobs"], queryFn: () => api<Record<string, Job>>("/tasks"),
    refetchInterval: (q) => (Object.values(q.state.data ?? {}).some((j) => j.running) ? 1500 : false),
  });
  const job = jobs.data?.[name];
  const start = useAction(() => post(`/tasks/${name}`), [["jobs"]]);
  useEffect(() => {
    if (!job) return;
    if (seen.current !== undefined && seen.current !== job.finished) refresh.forEach((key) => client.invalidateQueries({ queryKey: key }));
    seen.current = job.finished;
  }, [job?.finished]);
  return { job, start, running: !!job?.running || start.isPending };
}

/** What a finished or running job has to say. */
export function JobLine({ job, error }: { job?: Job; error: unknown }) {
  if (error) return <ErrorNote error={error} />;
  if (job?.running) return <Loading>{job.of ? `Searching series ${job.done + 1 > job.of ? job.of : job.done + 1} of ${job.of}…` : "Working…"} You can leave this page.</Loading>;
  if (job?.message) return <p role="status" className={`my-2 text-sm ${job.ok ? "text-muted" : "text-error"}`}>{job.message}{job.finished && <span className="text-muted"> ({when(job.finished)})</span>}</p>;
  return null;
}

function Tabs({ data }: { data?: Answer }) {
  return (
    <>
      <h1 className="mb-2">Wanted</h1>
      <TabLinks tabs={[
        { to: "/wanted", label: "Missing", count: data?.missing.reduce((n, r) => n + r.missing_count, 0) },
        { to: "/wanted/upgrades", label: "Upgrades", count: data?.upgrades.reduce((n, r) => n + r.available.length, 0) },
      ]} />
    </>
  );
}

const useWanted = () => useQuery({ queryKey: ["wanted"], queryFn: () => api<Answer>("/wanted"), refetchInterval: 30000 });

function Title({ row }: { row: Head }) {
  return (
    <>
      <Link className="font-medium hover:text-primary" to={`/series/${row.series_id}`}>{row.title}</Link>
      {row.year && <span className="text-muted"> ({row.year})</span>}
    </>
  );
}

/** Start something for one series at a time and keep what it said under that series. */
function usePerSeries(path: (id: number) => string) {
  const [said, setSaid] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<number | null>(null);
  const run = useAction((id: number) => {
    setBusy(id);
    return post(path(id))
      .then((r) => setSaid((x) => ({ ...x, [id]: searchSummary(r as SearchResultCounts) })))
      .catch((e: Error) => setSaid((x) => ({ ...x, [id]: `Failed: ${e.message}` })))
      .finally(() => setBusy(null));
  }, [["wanted"], ["queue"]]);
  const line = (id: number) => said[id] && (
    <div role="status" className={`text-xs ${said[id].startsWith("Failed") ? "text-error" : "text-muted"}`}>{said[id]}</div>
  );
  return { busy, run, line };
}

export default function Wanted() {
  const wanted = useWanted();
  const all = useJob("search", [["wanted"], ["queue"], ["notices"]]);
  const one = usePerSeries((id) => `/series/${id}/search`);
  const rows = wanted.data?.missing;
  return (
    <>
      <Tabs data={wanted.data} />
      <div className="flex flex-wrap items-start gap-3">
        <p className="min-w-0 flex-1 basis-80 text-sm text-muted">
          Ticked issues of monitored series that are not on disk. CorgArr looks in loaded packs and linked Suwayomi sources every
          15 minutes. A search you start also asks the indexers now.
        </p>
        <Button tone="primary" disabled={all.running || !rows?.length} onClick={() => all.start.mutate()}>
          {all.running ? "Searching…" : "Search automatically for all"}
        </Button>
      </div>
      <ErrorNote error={wanted.error} />
      <JobLine job={all.job} error={all.start.error} />
      {wanted.isLoading && <Loading />}
      {rows?.length === 0 && <div className="mt-4"><Empty>Nothing is missing. To want more, monitor a series on its page.</Empty></div>}
      {!!rows?.length && (
        <table className="stack mt-4 w-full">
          <thead><tr><th>Series</th><th>Missing</th><th>Indexers last asked</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.series_id}>
                <td><Title row={r} />{one.line(r.series_id)}</td>
                <td>
                  {r.missing_count} of {r.monitored_count} {units(r.kind, r.monitored_count)}
                  {r.downloading_count > 0 && <> <Badge tone="busy">{r.downloading_count} downloading</Badge></>}
                  <div className="max-w-md break-words text-xs text-muted">
                    #{r.numbers.join(", #")}{r.missing_count > r.numbers.length && ` and ${r.missing_count - r.numbers.length} more`}
                  </div>
                </td>
                <td data-label="Indexers last asked" className="text-muted">{r.last_search ? when(r.last_search) : "Never"}</td>
                <td className="text-right">
                  <Button disabled={one.busy !== null || all.running} onClick={() => one.run.mutate(r.series_id)}>
                    {one.busy === r.series_id ? "Searching…" : "Search automatically"}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function Upgrades() {
  const wanted = useWanted();
  const one = usePerSeries((id) => `/series/${id}/upgrade`);
  const rows = wanted.data?.upgrades;
  return (
    <>
      <Tabs data={wanted.data} />
      <p className="text-sm text-muted">
        Issues on disk in a format below the one their profile aims for.{" "}
        {wanted.data?.ask
          ? "A better release found in a pack waits here until you start it."
          : "A better release found in a pack replaces them by itself."}{" "}
        {wanted.data?.recycle ? "Single issues it replaces move to the .recycle folder." : "Single issues it replaces stay in the library as well."} You can change this under <Link className="text-primary hover:underline" to="/settings#general">Settings, General</Link>.
      </p>
      <ErrorNote error={wanted.error} />
      {wanted.isLoading && <Loading />}
      {rows?.length === 0 && <div className="mt-4"><Empty>Nothing to upgrade: every file on disk is as good as its profile asks.</Empty></div>}
      {!!rows?.length && (
        <table className="stack mt-4 w-full">
          <thead><tr><th>Series</th><th>Could be better</th><th>Found</th><th /></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.series_id}>
                <td><Title row={r} />{one.line(r.series_id)}</td>
                <td className="text-muted">
                  {r.below_count} {units(r.kind, r.below_count)}, aiming for {FORMAT_LABEL[r.cutoff].toLowerCase()}
                  {r.downloading_count > 0 && <> <Badge tone="busy">{r.downloading_count} downloading</Badge></>}
                </td>
                <td>
                  {r.available.length === 0 ? <span className="text-muted">Nothing better in the loaded packs</span> : (
                    <ul className="space-y-1">
                      {r.available.map((a) => (
                        <li key={a.title} className="break-all text-xs">
                          {a.title}
                          <div className="text-muted">{FORMAT_LABEL[a.format]} with {a.covers}, replaces {a.replaces} {units(r.kind, a.replaces)} on disk</div>
                        </li>
                      ))}
                    </ul>
                  )}
                </td>
                <td className="text-right">
                  {r.available.length > 0 && (
                    <Button tone="primary" disabled={one.busy !== null} onClick={() => {
                      const n = r.available.reduce((sum, a) => sum + a.replaces, 0);
                      if (confirm(`Download ${r.available.length} release(s) for ${r.title}?\n\n${n} ${units(r.kind, n)} on disk will be replaced${wanted.data?.recycle ? " and move to .recycle" : "; their files stay as well"}.`)) one.run.mutate(r.series_id);
                    }}>{one.busy === r.series_id ? "Starting…" : "Upgrade"}</Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
