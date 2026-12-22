import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, when } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, post, TabLinks, useAction } from "../ui";
import { searchSummary, type SearchResultCounts } from "./Releases";

type Download = {
  id: number; source: "pack" | "suwayomi"; title: string; format: string; status: "pending" | "failed"; progress: number;
  error: string | null; series_id: number; series: string | null; target: string | null; stuck: boolean; issues: number;
};
type Event = { id: number; at: string; event: string; message: string };
type BlockedRow = { id: number; title: string; source: string; reason: string; series_id: number | null; series: string | null; created: string };

const SOURCE: Record<string, string> = { pack: "Pack", suwayomi: "Suwayomi" };

export function ActivityTabs() {
  return (
    <>
      <h1 className="mb-2">Activity</h1>
      <TabLinks tabs={[
        { to: "/activity", label: "Queue" }, { to: "/activity/history", label: "History" },
        { to: "/activity/blocked", label: "Blocked" }, { to: "/activity/packs", label: "Packs" },
      ]} />
    </>
  );
}

export function Queue() {
  const queue = useQuery({ queryKey: ["queue"], queryFn: () => api<Download[]>("/queue"), refetchInterval: 5000 });
  const [said, setSaid] = useState<string | null>(null);
  const act = useAction(
    (v: { id: number; action: "retry" | "block" | "stop"; title: string }) => {
      setSaid(null);
      return post(`/queue/${v.id}/${v.action}`).then((r) => setSaid(
        v.action === "block" ? `Blocked “${v.title}”. ${searchSummary(r as SearchResultCounts)}`
          : v.action === "retry" ? `Trying “${v.title}” again.` : `Stopped “${v.title}”.`));
    },
    [["queue"], ["notices"], ["blocked"], ["wanted"]],
  );
  const retryAll = useAction(() => post("/queue/retry-failed").then((r) => {
    const { retried, failed } = r as { retried: number; failed: number };
    setSaid(`Trying ${retried} again.${failed ? ` ${failed} could not be started; block them to try another release.` : ""}`);
  }), [["queue"], ["notices"]]);
  const failed = queue.data?.filter((d) => d.status === "failed") ?? [];
  const running = queue.data?.filter((d) => d.status === "pending") ?? [];

  const table = (rows: Download[]) => (
    <table className="stack w-full">
      <thead><tr><th>For</th><th>Release</th><th>Source</th><th>State</th><th /></tr></thead>
      <tbody>
        {rows.map((d) => (
          <tr key={d.id}>
            <td><Link className="font-medium hover:text-primary" to={`/series/${d.series_id}`}>{d.series}</Link>{d.target && ` ${d.target}`}</td>
            <td className="break-all">{d.title}{d.error && <div className="text-xs text-error">{d.error}</div>}</td>
            <td className="text-muted">{SOURCE[d.source] ?? d.source}</td>
            <td>
              {d.status === "failed" ? <Badge tone="bad">Failed</Badge> : <Badge tone="busy">{Math.round(d.progress * 100)}%</Badge>}
              {d.stuck && <div className="mt-1 text-xs text-warning">No progress for a day</div>}
            </td>
            <td className="space-x-1 whitespace-nowrap text-right">
              {d.status === "failed" && <Button disabled={act.isPending} onClick={() => act.mutate({ id: d.id, action: "retry", title: d.title })}>Retry</Button>}
              <Button disabled={act.isPending} title="Never use this release again, and look for another one now"
                onClick={() => act.mutate({ id: d.id, action: "block", title: d.title })}>Block, try another</Button>
              <Button tone="danger" disabled={act.isPending}
                onClick={() => {
                  if (confirm(`Stop “${d.title}”?\n\n${d.issues} issue(s) lose their tick, so they are not looked for again until you tick them.`)) act.mutate({ id: d.id, action: "stop", title: d.title });
                }}>Stop</Button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
  return (
    <>
      <ActivityTabs />
      <ErrorNote error={queue.error ?? act.error ?? retryAll.error} />
      {(act.isPending || retryAll.isPending) && <Loading>Working…</Loading>}
      {said && <p role="status" className="mb-3 text-sm text-muted">{said}</p>}
      {queue.isLoading && <Loading />}
      {queue.data?.length === 0 && (
        <Empty>Nothing is downloading. Downloads start when a wanted issue is found; <Link className="text-primary hover:underline" to="/wanted">Wanted</Link> lists what is missing.</Empty>
      )}
      {failed.length > 0 && (
        <section className="mb-6">
          <div className="flex items-center gap-2">
            <h2 className="!mt-0 flex-1">Failed ({failed.length})</h2>
            {failed.length > 1 && <Button disabled={retryAll.isPending} onClick={() => retryAll.mutate()}>Retry all</Button>}
          </div>
          {table(failed)}
        </section>
      )}
      {running.length > 0 && <section><h2 className="!mt-0">Downloading ({running.length})</h2>{table(running)}</section>}
    </>
  );
}

const EVENTS: Record<string, string> = {
  "": "Everything", import: "Imports", grab: "Downloads started", upgrade: "Replacements", blocked: "Blocked", error: "Errors", series: "Series",
};

export function History() {
  const [show, setShow] = useState("");
  const history = useQuery({ queryKey: ["history", show], queryFn: () => api<Event[]>(`/history${show ? `?event=${show}` : ""}`), refetchInterval: 15000 });
  return (
    <>
      <ActivityTabs />
      <label className="flex items-center gap-2 text-sm">Show
        <select value={show} onChange={(e) => setShow(e.target.value)}>
          {Object.entries(EVENTS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <ErrorNote error={history.error} />
      {history.isLoading && <Loading />}
      {history.data?.length === 0 && <div className="mt-3"><Empty>{show ? "Nothing of this kind has happened yet." : "Nothing has happened yet."}</Empty></div>}
      <ul className="mt-3 text-sm">
        {history.data?.map((h) => (
          <li key={h.id} className="flex gap-x-3 border-t border-line py-1 max-sm:flex-col">
            <span className="w-44 shrink-0 text-muted">{when(h.at)}</span>
            <span className={`min-w-0 break-words ${h.event === "error" ? "text-error" : ""}`}>{h.message}</span>
          </li>
        ))}
      </ul>
      {history.data?.length === 200 && <p className="mt-2 text-xs text-muted">The latest 200 are shown.</p>}
    </>
  );
}

export function Blocked() {
  const blocked = useQuery({ queryKey: ["blocked"], queryFn: () => api<BlockedRow[]>("/blocked") });
  const unblock = useAction((id: number) => api(`/blocked/${id}`, { method: "DELETE" }), [["blocked"], ["queue"]]);
  return (
    <>
      <ActivityTabs />
      <p className="mb-3 text-sm text-muted">Releases CorgArr does not use again: damaged ones, ones that stalled, and ones you blocked.</p>
      <ErrorNote error={blocked.error ?? unblock.error} />
      {blocked.isLoading && <Loading />}
      {blocked.data?.length === 0 && <Empty>Nothing is blocked.</Empty>}
      {!!blocked.data?.length && (
        <table className="stack w-full">
          <thead><tr><th>Release</th><th>Series</th><th>Reason</th><th>Since</th><th /></tr></thead>
          <tbody>
            {blocked.data.map((b) => (
              <tr key={b.id}>
                <td className="break-all">{b.title}</td>
                <td>{b.series_id && <Link className="hover:text-primary" to={`/series/${b.series_id}`}>{b.series}</Link>}</td>
                <td className="text-muted">{b.reason}</td>
                <td className="whitespace-nowrap text-muted">{when(b.created)}</td>
                <td className="text-right"><Button disabled={unblock.isPending} title="Allow this release to be chosen again" onClick={() => unblock.mutate(b.id)}>Unblock</Button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
