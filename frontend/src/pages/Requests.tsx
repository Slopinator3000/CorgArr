import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, REQUEST_STATUS, units, type RequestStatus } from "../api";
import { useUser } from "../main";
import { Badge, Button, Empty, ErrorNote, Loading, post, useAction } from "../ui";

type Request = {
  id: number; user: string; series_id: number; series: string; kind: string; target: string | null; issues: number; status: RequestStatus;
  created: string; detail: { have: number; of: number; downloading: number; kept: boolean; looking: boolean } | null;
};

/** How an approved request is going, in words that are true. */
function progress(r: Request) {
  if (!r.detail) return null;
  const { have, of, downloading, kept, looking } = r.detail;
  if (of === 0) return `No ${units(r.kind)} are known yet`;
  if (kept) return "All on disk as single issues, which this series’ format profile keeps";
  const parts = [`${have} of ${of} ${units(r.kind, of)} on disk`];
  parts.push(downloading ? `${downloading} downloading` : looking ? "nothing found yet for the rest"
    : "the rest is not being looked for at the moment");
  return parts.join(", ");
}

export default function Requests() {
  const admin = useUser().role === "admin";
  const requests = useQuery({ queryKey: ["requests"], queryFn: () => api<Request[]>("/requests"), refetchInterval: 15000 });
  const decide = useAction((v: { id: number; action: string }) => post(`/requests/${v.id}/${v.action}`), [["requests"], ["series"], ["notices"], ["discover"]]);
  return (
    <>
      <h1>Requests</h1>
      <ErrorNote error={requests.error ?? decide.error} />
      {requests.isLoading && <Loading />}
      {requests.data?.length === 0 && (
        <div className="mt-4"><Empty>No requests yet. Find a series on <Link className="text-primary hover:underline" to="/">Discover</Link> and request it.</Empty></div>
      )}
      {!!requests.data?.length && (
        <table className="stack mt-4 w-full">
          <thead><tr><th>Request</th>{admin && <th>By</th>}<th>Asked on</th><th>State</th><th /></tr></thead>
          <tbody>
            {requests.data.map((r) => (
              <tr key={r.id}>
                <td>
                  <Link className="font-medium hover:text-primary" to={`/series/${r.series_id}`}>{r.series}</Link>
                  <span className="text-muted">, {r.target ?? "whole series"}{r.issues > 1 && ` (${r.issues} ${units(r.kind)})`}</span>
                </td>
                {admin && <td data-label="By">{r.user}</td>}
                <td data-label="Asked on" className="text-muted">{new Date(r.created + "Z").toLocaleDateString()}</td>
                <td>
                  <Badge tone={REQUEST_STATUS[r.status].tone}>{REQUEST_STATUS[r.status].label}</Badge>
                  {progress(r) && <div className="mt-1 text-xs text-muted">{progress(r)}</div>}
                </td>
                <td className="space-x-1 text-right">
                  {admin && (r.status === "pending" || r.status === "denied") && (
                    <Button tone={r.status === "pending" ? "primary" : "plain"} disabled={decide.isPending}
                      onClick={() => {
                        if (r.issues < 50 || confirm(`Approve ${r.series}? CorgArr then looks for ${r.issues} ${units(r.kind, r.issues)}.`)) decide.mutate({ id: r.id, action: "approve" });
                      }}>{r.status === "denied" ? "Approve after all" : "Approve"}</Button>
                  )}
                  {admin && r.status === "pending" && (
                    <Button disabled={decide.isPending} onClick={() => decide.mutate({ id: r.id, action: "deny" })}>Deny</Button>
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
