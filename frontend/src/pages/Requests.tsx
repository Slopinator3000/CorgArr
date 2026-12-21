import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useUser } from "../main";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";

type Request = {
  id: number; user: string; series_id: number; series: string; issue_id: number | null;
  edition_id: number | null; status: "pending" | "approved" | "denied" | "available"; created: string;
};

const TONE = { pending: "busy", approved: "busy", available: "good", denied: "bad" } as const;
const LABEL = { pending: "Waiting for approval", approved: "Approved, searching", available: "Available", denied: "Denied" };

export default function Requests() {
  const admin = useUser().role === "admin";
  const requests = useQuery({ queryKey: ["requests"], queryFn: () => api<Request[]>("/requests"), refetchInterval: 15000 });
  const decide = useAction((v: { id: number; action: string }) => post(`/requests/${v.id}/${v.action}`), [["requests"], ["series"]]);
  return (
    <>
      <h1>Requests</h1>
      <ErrorNote error={requests.error ?? decide.error} />
      {requests.data?.length === 0 && <div className="mt-4"><Empty>No requests yet. Find a series on the Discover page and request it.</Empty></div>}
      {!!requests.data?.length && (
        <table className="mt-4 w-full">
          <thead><tr><th>Series</th><th>Scope</th>{admin && <th>User</th>}<th>Asked</th><th>Status</th><th /></tr></thead>
          <tbody>
            {requests.data.map((r) => (
              <tr key={r.id}>
                <td><Link className="hover:text-primary" to={`/series/${r.series_id}`}>{r.series}</Link></td>
                <td className="text-muted">{r.issue_id ? "One issue" : r.edition_id ? "One edition" : "Whole series"}</td>
                {admin && <td>{r.user}</td>}
                <td className="text-muted">{new Date(r.created + "Z").toLocaleDateString()}</td>
                <td><Badge tone={TONE[r.status]}>{LABEL[r.status]}</Badge></td>
                <td className="text-right">
                  {admin && r.status === "pending" && (
                    <>
                      <Button tone="primary" onClick={() => decide.mutate({ id: r.id, action: "approve" })}>Approve</Button>{" "}
                      <Button onClick={() => decide.mutate({ id: r.id, action: "deny" })}>Deny</Button>
                    </>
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
