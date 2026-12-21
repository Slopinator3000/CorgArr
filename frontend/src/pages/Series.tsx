import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, FORMAT_LABEL, type Edition, type Profile, type SeriesDetail } from "../api";
import { useUser } from "../main";
import { Badge, Button, Empty, ErrorNote, post, useAction } from "../ui";
import ReleasePicker, { searchSummary } from "./Releases";

function SuwayomiLink({ series }: { series: SeriesDetail }) {
  const keys = [["series", String(series.id)]];
  const [source, setSource] = useState("");
  const [text, setText] = useState(series.title);
  const [query, setQuery] = useState<string | null>(null);
  const sources = useQuery({ queryKey: ["sw-sources"], queryFn: () => api<{ id: string; displayName: string }[]>("/suwayomi/sources") });
  const found = useQuery({
    queryKey: ["sw-search", source, query],
    queryFn: () => api<{ id: number; title: string }[]>(`/suwayomi/search?source=${source}&q=${encodeURIComponent(query!)}`),
    enabled: !!query && !!source,
  });
  const link = useAction((id: number) => api(`/series/${series.id}`, { method: "PATCH", body: { suwayomi_manga_id: id } }), keys);
  const unlink = useAction(() => api(`/series/${series.id}`, { method: "PATCH", body: { unlink_suwayomi: true } }), keys);

  if (series.suwayomi_manga_id) {
    return (
      <p className="flex items-center gap-2 text-sm">
        <Badge tone="good">Linked</Badge> Missing chapters download from Suwayomi (manga {series.suwayomi_manga_id}).
        <Button onClick={() => unlink.mutate()}>Unlink</Button>
      </p>
    );
  }
  const usable = sources.data?.filter((s) => s.id !== "0") ?? [];
  return (
    <div>
      <ErrorNote error={sources.error ?? found.error ?? link.error} />
      {sources.data && usable.length === 0
        ? <p className="text-sm text-muted">No sources installed. Install an extension under Settings first.</p>
        : (
          <form className="flex gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); setQuery(text); }}>
            <select value={source} onChange={(e) => setSource(e.target.value)} aria-label="Source">
              <option value="">Choose a source</option>
              {usable.map((s) => <option key={s.id} value={s.id}>{s.displayName}</option>)}
            </select>
            <input className="flex-1" value={text} onChange={(e) => setText(e.target.value)} aria-label="Title on the source" />
            <Button disabled={!source || !text}>Find on source</Button>
          </form>
        )}
      {found.isFetching && <p className="mt-2 text-sm text-muted">Searching the source…</p>}
      {found.data?.length === 0 && <p className="mt-2 text-sm text-muted">The source has no match for “{query}”.</p>}
      <ul className="mt-2">
        {found.data?.map((m) => (
          <li key={m.id} className="flex items-center justify-between border-t border-line py-1 text-sm">
            {m.title} <Button onClick={() => link.mutate(m.id)}>Link</Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function EditionForm({ series }: { series: SeriesDetail }) {
  const manga = series.kind === "manga";
  const blank = { format: manga ? "volume" : "tpb", title: "", number: "", first: "", last: "" };
  const [form, setForm] = useState(blank);
  const set = (key: keyof typeof blank) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  const create = useAction(
    () => post(`/series/${series.id}/editions`, {
      format: form.format, title: form.title, number: form.number || null,
      first_issue: form.first ? Number(form.first) : null, last_issue: form.last ? Number(form.last) : null,
    }).then(() => setForm(blank)),
    [["series", String(series.id)]],
  );
  const unit = manga ? "chapter" : "issue";
  return (
    <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate(); }}>
      <select value={form.format} onChange={set("format")} aria-label="Format">
        {["tpb", "volume", "hardcover", "omnibus"].map((f) => <option key={f} value={f}>{FORMAT_LABEL[f]}</option>)}
      </select>
      <input className="w-48" placeholder="Title" value={form.title} onChange={set("title")} />
      <input className="w-20" placeholder="Number" value={form.number} onChange={set("number")} />
      <input className="w-28" placeholder={`First ${unit}`} value={form.first} onChange={set("first")} inputMode="decimal" />
      <input className="w-28" placeholder={`Last ${unit}`} value={form.last} onChange={set("last")} inputMode="decimal" />
      <Button disabled={!form.title || create.isPending}>Add edition</Button>
      <ErrorNote error={create.error} />
    </form>
  );
}

function EditionRow({ edition, series, admin }: { edition: Edition; series: SeriesDetail; admin: boolean }) {
  const keys = [["series", String(series.id)]];
  const inside = series.issues.filter((i) => edition.issue_ids.includes(i.id));
  const [first, setFirst] = useState(inside[0]?.number ?? "");
  const [last, setLast] = useState(inside[inside.length - 1]?.number ?? "");
  const save = useAction(() => api(`/editions/${edition.id}`, {
    method: "PUT",
    body: { format: edition.format, title: edition.title, number: edition.number, first_issue: Number(first), last_issue: Number(last) },
  }), keys);
  const remove = useAction(() => api(`/editions/${edition.id}`, { method: "DELETE" }), keys);
  // A single issue that was filed as a collected edition by mistake can be put right in one step.
  const toIssue = useAction(() => post(`/editions/${edition.id}/to-issue`), [...keys, ["series"]]);
  const isIssue = !!edition.number && series.issues.some((i) => Number(i.number) === Number(edition.number));
  const request = useAction(() => post("/requests", { series_id: series.id, edition_id: edition.id }), [...keys, ["requests"]]);
  return (
    <tr>
      <td>{edition.title}</td>
      <td>{FORMAT_LABEL[edition.format]}</td>
      <td>
        {admin ? (
          <span className="flex items-center gap-1">
            <input className="w-16" value={first} onChange={(e) => setFirst(e.target.value)} aria-label="First" />
            to
            <input className="w-16" value={last} onChange={(e) => setLast(e.target.value)} aria-label="Last" />
            <Button disabled={!first || !last || save.isPending} onClick={() => save.mutate()}>Set</Button>
          </span>
        ) : inside.length ? `${inside[0].number} to ${inside[inside.length - 1].number}` : ""}
        {inside.length === 0 && <span className="ml-1 text-xs text-warning">Contents not set: cannot be used as an upgrade</span>}
        <ErrorNote error={save.error ?? remove.error ?? request.error ?? toIssue.error} />
      </td>
      <td>{edition.have ? <Badge tone="good">On disk</Badge> : <Badge tone="muted">Missing</Badge>}</td>
      <td className="text-right">
        {!edition.have && inside.length > 0 && <Button onClick={() => request.mutate()}>Request</Button>}{" "}
        {admin && edition.have && isIssue && (
          <Button disabled={toIssue.isPending} title="The file is renamed to the issue's name and this edition is removed"
            onClick={() => toIssue.mutate()}>It is issue {edition.number}</Button>
        )}{" "}
        {admin && !edition.have && <Button tone="danger" onClick={() => remove.mutate()}>Delete</Button>}
      </td>
    </tr>
  );
}

export default function Series() {
  const { id } = useParams();
  const navigate = useNavigate();
  const admin = useUser().role === "admin";
  const keys = [["series", id!], ["series"]];
  const series = useQuery({
    queryKey: ["series", id], queryFn: () => api<SeriesDetail>(`/series/${id}`),
    refetchInterval: (q) => (q.state.data?.issues.some((i) => i.downloading) ? 5000 : false),
  });
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: () => api<Profile[]>("/profiles") });
  const patch = useAction((body: object) => api(`/series/${id}`, { method: "PATCH", body }), keys);
  const refresh = useAction(() => post(`/series/${id}/refresh`), keys);
  const monitor = useAction((v: { ids: number[]; on: boolean }) => post("/issues/monitor", { issue_ids: v.ids, monitored: v.on }), keys);
  const request = useAction((body: object) => post("/requests", body), [...keys, ["requests"]]);
  const remove = useAction(() => api(`/series/${id}`, { method: "DELETE" }).then(() => navigate("/")), [["series"]]);
  // Search: automatic picks the best release itself; interactive lists them all to choose from.
  const [picking, setPicking] = useState<"series" | { id: number; number: string } | null>(null);
  const [found, setFound] = useState<string | null>(null);
  const [searching, setSearching] = useState<number | "series" | null>(null);
  const search = useAction(
    (issueId: number | void) => {
      setSearching(issueId ?? "series");
      return post(issueId ? `/issues/${issueId}/search` : `/series/${id}/search`)
        .then((r) => setFound(searchSummary(r as Parameters<typeof searchSummary>[0])))
        .finally(() => setSearching(null));
    },
    [...keys, ["queue"], ["wanted"]],
  );

  if (series.error) return <ErrorNote error={series.error} />;
  const s = series.data;
  if (!s) return null;
  const unit = s.kind === "manga" ? "Chapter" : "Issue";

  return (
    <>
      <div className="flex gap-4">
        {s.cover_url && <img src={s.cover_url} alt="" className="h-48 rounded" />}
        <div className="min-w-0 flex-1">
          <h1>{s.title} {s.year && <span className="font-normal text-muted">({s.year})</span>}</h1>
          <p className="text-sm text-muted">
            {[s.publisher, `${s.have_count} of ${s.issue_count} on disk`, `Profile: ${s.profile.name}`].filter(Boolean).join(" · ")}
          </p>
          <p className="mt-2 line-clamp-4 text-sm text-ink/85">{s.description}</p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {admin ? (
              <>
                <Button tone={s.monitored ? "plain" : "primary"} onClick={() => patch.mutate({ monitored: !s.monitored })}>
                  {s.monitored ? "Stop monitoring" : "Monitor all"}
                </Button>
                <select value={s.profile.id} onChange={(e) => patch.mutate({ profile_id: Number(e.target.value) })} aria-label="Format profile">
                  {profiles.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
                <Button disabled={searching !== null} title="Find and download the best release for every monitored issue"
                  onClick={() => search.mutate()}>{searching === "series" ? "Searching…" : "Search monitored"}</Button>
                <Button title="List every available release and choose by hand" onClick={() => setPicking(picking === "series" ? null : "series")}>
                  Interactive search
                </Button>
                <Button disabled={refresh.isPending} onClick={() => refresh.mutate()}>{refresh.isPending ? "Refreshing…" : "Refresh metadata"}</Button>
                <Button tone="danger" onClick={() => { if (confirm(`Remove "${s.title}" from CorgArr? Files on disk stay.`)) remove.mutate(); }}>
                  Remove
                </Button>
              </>
            ) : (
              <Button tone="primary" onClick={() => request.mutate({ series_id: s.id })}>Request whole series</Button>
            )}
          </div>
          <ErrorNote error={patch.error ?? refresh.error ?? monitor.error ?? request.error ?? remove.error ?? search.error} />
          {found && <p className="mt-2 text-sm text-muted">{found}</p>}
          {request.isSuccess && <p className="mt-2 text-sm text-success">Request sent.</p>}
        </div>
      </div>

      {admin && picking && (
        <ReleasePicker key={picking === "series" ? "series" : picking.id} seriesId={s.id}
          issue={picking === "series" ? undefined : picking} onClose={() => setPicking(null)} />
      )}

      {admin && s.kind === "manga" && (<><h2>Suwayomi source</h2><SuwayomiLink series={s} /></>)}

      <h2>Collected editions</h2>
      {s.editions.length === 0
        ? <Empty>No collected editions yet.{admin && " Add one below so packs with trades or volumes can be matched."}</Empty>
        : (
          <table className="w-full">
            <thead><tr><th>Title</th><th>Format</th><th>Contains</th><th>Status</th><th /></tr></thead>
            <tbody>{s.editions.map((e) => <EditionRow key={e.id} edition={e} series={s} admin={admin} />)}</tbody>
          </table>
        )}
      {admin && <EditionForm series={s} />}

      <h2>{unit}s</h2>
      {s.issues.length === 0
        ? <Empty>The metadata source lists no {unit.toLowerCase()}s for this series.</Empty>
        : (
          <table className="w-full">
            <thead><tr><th>{unit}</th><th>Title</th><th>Released</th><th>Status</th><th>{admin ? "Monitored" : ""}</th>{admin && <th>Search</th>}</tr></thead>
            <tbody>
              {s.issues.map((i) => (
                <tr key={i.id}>
                  <td>{i.number}</td>
                  <td className="text-ink/85">{i.title}</td>
                  <td className="text-muted">{i.release_date}</td>
                  <td>
                    {i.have ? <Badge tone="good">{FORMAT_LABEL[i.have] ?? i.have}</Badge> : <Badge tone="muted">Missing</Badge>}
                    {i.downloading && <> <Badge tone="busy">{i.have ? "Upgrading" : "Downloading"}</Badge></>}
                  </td>
                  <td>
                    {admin
                      ? <input type="checkbox" checked={i.monitored} aria-label={`Monitor ${i.number}`}
                          onChange={(e) => monitor.mutate({ ids: [i.id], on: e.target.checked })} />
                      : !i.have && !i.monitored && <Button onClick={() => request.mutate({ series_id: s.id, issue_id: i.id })}>Request</Button>}
                  </td>
                  {admin && (
                    <td className="whitespace-nowrap">
                      <Button disabled={searching !== null} title={`Find and download the best release for ${unit.toLowerCase()} ${i.number}`}
                        aria-label={`Automatic search for ${i.number}`} onClick={() => search.mutate(i.id)}>
                        {searching === i.id ? "…" : "Auto"}
                      </Button>{" "}
                      <Button title={`List releases for ${unit.toLowerCase()} ${i.number} and choose by hand`} aria-label={`Interactive search for ${i.number}`}
                        onClick={() => { setPicking({ id: i.id, number: i.number }); window.scrollTo({ top: 0, behavior: "smooth" }); }}>
                        Pick
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
    </>
  );
}
