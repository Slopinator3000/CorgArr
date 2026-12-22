import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api, FORMAT_LABEL, type Edition, type Profile, type SeriesDetail } from "../api";
import { useUser } from "../main";
import { Badge, Button, Dialog, Empty, ErrorNote, post, useAction } from "../ui";
import ReleasePicker, { searchSummary } from "./Releases";
import SuwayomiTab from "./SuwayomiTab";

function EditionForm({ series }: { series: SeriesDetail }) {
  const manga = series.kind === "manga";
  const blank = { format: manga ? "volume" : "tpb", title: "", number: "", version: "", first: "", last: "" };
  const [form, setForm] = useState(blank);
  const set = (key: keyof typeof blank) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  const create = useAction(
    () => post(`/series/${series.id}/editions`, {
      format: form.format, title: form.title, number: form.number || null, version: form.version || null,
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
      <input className="w-36" placeholder="Version, e.g. 2-in-1" value={form.version} onChange={set("version")} />
      <input className="w-28" placeholder={`First ${unit}`} value={form.first} onChange={set("first")} inputMode="decimal" />
      <input className="w-28" placeholder={`Last ${unit}`} value={form.last} onChange={set("last")} inputMode="decimal" />
      <Button disabled={!form.title || create.isPending}>Add edition</Button>
      <ErrorNote error={create.error} />
    </form>
  );
}

/** All volume contents in one go: the last chapter of each volume, in order. */
function VolumeContents({ series }: { series: SeriesDetail }) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const ends = text.split(/[\s,;]+/).filter(Boolean).map(Number);
  const bad = ends.some((n) => Number.isNaN(n)) || ends.some((n, i) => i > 0 && n <= ends[i - 1]);
  const save = useAction(
    () => post(`/series/${series.id}/editions/contents`, { last_chapters: ends }).then(() => { setOpen(false); setText(""); }),
    [["series", String(series.id)]],
  );
  const unset = series.editions.filter((e) => e.issue_ids.length === 0).length;
  if (!unset && !open) return null;
  return (
    <div className="mb-3 rounded border border-line bg-dark/60 p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 text-muted">
          {unset} edition(s) have no contents. Refresh metadata fills them where MangaDex knows the volumes; otherwise set them all here.
        </span>
        <Button onClick={() => setOpen(!open)}>{open ? "Cancel" : "Set all volumes"}</Button>
      </div>
      {open && (
        <form className="mt-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
          <label className="block text-muted">
            Last chapter of volume 1, 2, 3 and so on, in order. For example “5, 16, 21” means vol. 1 is 1 to 5, vol. 2 is 6 to 16, vol. 3 is 17 to 21.
            <textarea className="mt-1 block w-full" rows={2} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <div className="mt-2 flex items-center gap-2">
            <Button tone="primary" disabled={!ends.length || bad || save.isPending}>Set {ends.length || ""} volume(s)</Button>
            {bad && <span className="text-error">Each number must be higher than the one before.</span>}
          </div>
          <p className="mt-2 text-xs text-muted">
            2-in-1 books get their contents from these. If the series is monitored and its profile upgrades, volumes in loaded packs then
            download and the chapters they replace move to .recycle.
          </p>
        </form>
      )}
      <ErrorNote error={save.error} />
    </div>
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
      <td>{FORMAT_LABEL[edition.format]}{edition.version && <> <Badge tone="muted">{edition.version}</Badge></>}</td>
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
      <td>{edition.have ? <Badge tone="good">On disk</Badge> : <Badge tone="muted">Missing</Badge>}
        {!edition.have && edition.in_pack && <div className="mt-1 text-xs text-muted">In a loaded pack</div>}
      </td>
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
  const [removing, setRemoving] = useState<null | "keep" | "recycle" | "delete">(null);  // the open removal choice
  const remove = useAction(() => api(`/series/${id}?files=${removing ?? "keep"}`, { method: "DELETE" }).then(() => navigate("/library")), [["series"]]);
  // Search: automatic picks the best release itself; interactive lists them all to choose from.
  const [tab, setTab] = useState<"issues" | "editions">("issues");
  const [picking, setPicking] = useState<"series" | { id: number; number: string } | null>(null);  // the open torrent search
  const [linking, setLinking] = useState(false);  // the open Suwayomi dialog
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
                <Button title="List torrent releases and choose by hand" onClick={() => setPicking("series")}>Interactive search</Button>
                <Button title="Link this series to a Suwayomi source, or download from the linked one" onClick={() => setLinking(true)}>
                  {s.suwayomi_manga_id ? "Suwayomi (linked)" : "Link Suwayomi"}
                </Button>
                <Button disabled={refresh.isPending} onClick={() => refresh.mutate()}>{refresh.isPending ? "Refreshing…" : "Refresh metadata"}</Button>
                <Button tone="danger" onClick={() => setRemoving(removing ? null : "keep")}>Remove</Button>
              </>
            ) : (
              <Button tone="primary" onClick={() => request.mutate({ series_id: s.id })}>Request whole series</Button>
            )}
          </div>
          <ErrorNote error={patch.error ?? refresh.error ?? monitor.error ?? request.error ?? remove.error ?? search.error} />
          {found && <p className="mt-2 text-sm text-muted">{found}</p>}
          {admin && removing && (
            <div className="mt-3 max-w-xl rounded border border-error-fill bg-error-fill/10 p-3 text-sm">
              <p className="font-medium">Remove “{s.title}” from CorgArr?</p>
              <p className="mt-1 text-muted">Its {s.have_count} file(s) in the library:</p>
              {([
                ["keep", "Keep them where they are"],
                ["recycle", "Move them to the library’s .recycle folder"],
                ["delete", "Delete them permanently. This cannot be undone."],
              ] as const).map(([value, label]) => (
                <label key={value} className="mt-1 flex items-center gap-2">
                  <input type="radio" name="remove-files" checked={removing === value} onChange={() => setRemoving(value)} />
                  <span className={value === "delete" ? "text-error" : ""}>{label}</span>
                </label>
              ))}
              <p className="mt-2 text-xs text-muted">Downloads in qBittorrent are not touched either way.</p>
              <div className="mt-3 flex gap-2">
                <Button tone="danger" disabled={remove.isPending} onClick={() => remove.mutate()}>
                  {remove.isPending ? "Removing…" : removing === "delete" ? "Remove series and delete files" : "Remove series"}
                </Button>
                <Button onClick={() => setRemoving(null)}>Cancel</Button>
              </div>
            </div>
          )}
          {request.isSuccess && <p className="mt-2 text-sm text-success">Request sent.</p>}
        </div>
      </div>

      {picking && (
        <Dialog title={picking === "series" ? `Torrents: ${s.title}` : `Torrents: ${s.title} #${picking.number}`} onClose={() => setPicking(null)}>
          <ReleasePicker key={picking === "series" ? "series" : picking.id} seriesId={s.id} issue={picking === "series" ? undefined : picking}
            onClose={picking === "series" ? undefined : () => setPicking("series")} />
        </Dialog>
      )}
      {linking && (
        <Dialog title={`Suwayomi: ${s.title}`} onClose={() => setLinking(false)}><SuwayomiTab series={s} /></Dialog>
      )}

      <div role="tablist" className="mt-5 flex gap-1 overflow-x-auto overflow-y-hidden border-b border-line">
        {([["issues", `${unit}s (${s.issues.length})`], ["editions", `Collected editions (${s.editions.length})`]] as const).map(([key, label]) => (
          <button key={key} role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${tab === key ? "border-brand text-brand" : "border-transparent text-muted hover:text-ink"}`}>
            {label}
          </button>
        ))}
      </div>

      {tab === "editions" && (<div className="pt-3">
      {admin && s.kind === "manga" && <VolumeContents series={s} />}
      {s.editions.length === 0
        ? <Empty>No collected editions yet.{admin && " Add one below so packs with trades or volumes can be matched."}</Empty>
        : (
          <table className="w-full">
            <thead><tr><th>Title</th><th>Format</th><th>Contains</th><th>Status</th><th /></tr></thead>
            <tbody>{s.editions.map((e) => <EditionRow key={`${e.id}|${e.issue_ids.length}`} edition={e} series={s} admin={admin} />)}</tbody>
          </table>
        )}
      {admin && <EditionForm series={s} />}
      </div>)}

      {tab === "issues" && (<div className="pt-3">
      {s.issues.length === 0
        ? <Empty>The metadata source lists no {unit.toLowerCase()}s for this series.</Empty>
        : (
          <table className="w-full">
            <thead><tr><th>{unit}</th><th>Title</th><th>Released</th><th>Status</th><th>{admin ? "Monitored" : ""}</th>{admin && <th>Torrent search</th>}</tr></thead>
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
                        onClick={() => { setPicking({ id: i.id, number: i.number }); }}>
                        Pick
                      </Button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>)}
    </>
  );
}
