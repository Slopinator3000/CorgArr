import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
import { useUser } from "../main";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";

type Grab = { id: number; source: string; title: string; format: string; status: "pending" | "done" | "failed"; progress: number; error: string | null };
type Event = { id: number; at: string; event: string; message: string };

const SOURCE: Record<string, string> = { pack: "Torrent pack", suwayomi: "Suwayomi" };

export default function Queue() {
  const admin = useUser().role === "admin";
  const queue = useQuery({ queryKey: ["queue"], queryFn: () => api<Grab[]>("/queue"), refetchInterval: 5000 });
  const history = useQuery({ queryKey: ["history"], queryFn: () => api<Event[]>("/history"), enabled: admin, refetchInterval: 15000 });
  const task = useAction((name: string) => post(`/tasks/${name}`), [["queue"], ["history"], ["series"]]);
  const retry = useAction((id: number) => post(`/queue/${id}/retry`), [["queue"]]);
  return (
    <>
      <div className="flex items-center gap-2">
        <h1 className="flex-1">Queue</h1>
        {admin && (
          <>
            <Button disabled={task.isPending} onClick={() => task.mutate("search")}>Search for wanted now</Button>
            <Button disabled={task.isPending} onClick={() => task.mutate("scan")}>Scan library folder</Button>
          </>
        )}
      </div>
      <ErrorNote error={queue.error ?? task.error ?? retry.error} />
      {queue.data?.length === 0 && <div className="mt-4"><Empty>No downloads yet. They appear here when a monitored issue is found in a source.</Empty></div>}
      {!!queue.data?.length && (
        <table className="mt-4 w-full">
          <thead><tr><th>Release</th><th>Source</th><th>Format</th><th>Status</th><th /></tr></thead>
          <tbody>
            {queue.data.map((g) => (
              <tr key={g.id}>
                <td className="break-all">{g.title}{g.error && <div className="text-xs text-error">{g.error}</div>}</td>
                <td className="text-muted">{SOURCE[g.source] ?? g.source}</td>
                <td className="text-muted">{g.format}</td>
                <td>
                  {g.status === "done" ? <Badge tone="good">Imported</Badge>
                    : g.status === "failed" ? <Badge tone="bad">Failed</Badge>
                    : <Badge tone="busy">{Math.round(g.progress * 100)}%</Badge>}
                </td>
                <td className="text-right">{admin && g.status === "failed" && <Button onClick={() => retry.mutate(g.id)}>Retry</Button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {admin && (
        <>
          <h2>History</h2>
          <ErrorNote error={history.error} />
          {history.data?.length === 0 && <Empty>Nothing has happened yet.</Empty>}
          <ul className="text-sm">
            {history.data?.map((h) => (
              <li key={h.id} className="flex gap-3 border-t border-line py-1">
                <span className="w-36 shrink-0 text-muted">{new Date(h.at + "Z").toLocaleString()}</span>
                <span className={h.event === "error" ? "text-error" : ""}>{h.message}</span>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}
