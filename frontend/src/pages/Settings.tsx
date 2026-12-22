import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { api, FORMAT_LABEL, type Profile, type User } from "../api";
import { Badge, Button, Empty, ErrorNote, Loading, post, Secret, useAction, useUnsaved } from "../ui";
import SourceSettings from "./SourceSettings";
import type { Source } from "./SuwayomiTab";

const FIELDS: { key: string; label: string; hint?: string; secret?: boolean; toggle?: boolean; group: string }[] = [
  { group: "qBittorrent", key: "qbit_url", label: "Web UI address", hint: "For example http://gluetun:8080. CorgArr only calls the Web API; qBittorrent does all transfers." },
  { group: "qBittorrent", key: "qbit_username", label: "Username" },
  { group: "qBittorrent", key: "qbit_password", label: "Password", secret: true },
  { group: "qBittorrent", key: "qbit_category", label: "Category for packs" },
  { group: "qBittorrent", key: "qbit_path_map", label: "Path mapping", hint: "Only needed when qBittorrent and CorgArr see the download folder under different paths. Write the qBittorrent path, =>, then the CorgArr path: /data/torrents=>/downloads. Separate several with ;" },
  { group: "Metadata", key: "comicvine_api_key", label: "ComicVine API key", secret: true },
  { group: "Metadata", key: "metron_username", label: "Metron username" },
  { group: "Metadata", key: "metron_password", label: "Metron password", secret: true },
  { group: "Suwayomi", key: "suwayomi_url", label: "Server address", hint: "The built-in server is at http://127.0.0.1:4567." },
  { group: "Suwayomi", key: "suwayomi_auto_link", label: "Find new series on the installed sources by itself, when torrents do not have what is missing", toggle: true },
  { group: "FlareSolverr", key: "flaresolverr_enabled", label: "Use FlareSolverr, so Suwayomi can reach sources behind Cloudflare's bot check", toggle: true },
  { group: "FlareSolverr", key: "flaresolverr_url", label: "FlareSolverr address", hint: "For example http://flaresolverr:8191. Run your own FlareSolverr; CorgArr does not include one." },
  { group: "FlareSolverr", key: "flaresolverr_timeout", label: "Timeout (seconds)" },
  { group: "Downloads", key: "indexer_auto_search", label: "Ask the indexers by itself, at most twice a day per series, when a wanted issue is in no loaded pack", toggle: true },
  { group: "Downloads", key: "ask_before_upgrade", label: "Ask before replacing files: better formats wait under Wanted, Upgrades until you start them", toggle: true },
  { group: "Downloads", key: "stall_minutes", label: "Give up on a stalled download after (minutes)", hint: "The release is blocked and another one is tried. 0 turns this off. If your VPN drops often, use a high number: everything stalls at once then." },
  { group: "Requests", key: "auto_approve", label: "Approve user requests automatically", toggle: true },
  { group: "Files", key: "convert_to_cbz", label: "Turn CBR, CB7, CBT, RAR and 7z files into CBZ, checking every page", toggle: true },
  { group: "Files", key: "recycle_superseded", label: "Move single issues to the .recycle folder when a collected edition replaces them", toggle: true },
];

/** One tab's settings: only its own fields are loaded into the form and saved. */
function SettingsForm({ groups, test }: { groups: string[]; test?: "qbittorrent" | "suwayomi" }) {
  const fields = FIELDS.filter((f) => groups.includes(f.group));
  const saved = useQuery({ queryKey: ["settings"], queryFn: () => api<Record<string, string>>("/settings") });
  const [form, setForm] = useState<Record<string, string>>({});
  useEffect(() => {
    if (saved.data) setForm(Object.fromEntries(fields.map((f) => [f.key, saved.data[f.key] ?? ""])));
  }, [saved.data]);
  const dirty = !!saved.data && fields.some((f) => form[f.key] !== undefined && form[f.key] !== (saved.data[f.key] ?? ""));
  useUnsaved(dirty);
  const save = useAction(async () => {
    const reload = async () => {
      const now = await api<Record<string, string>>("/settings");  // secrets come back masked
      setForm(Object.fromEntries(fields.map((f) => [f.key, now[f.key] ?? ""])));
    };
    try { await api("/settings", { method: "PUT", body: form }); }
    catch (e) { if ((e as Error).message.startsWith("Saved")) await reload(); throw e; }
    await reload();
  }, [["settings"], ["notices"], ["wanted"], ["releases"], ["discover"], ["discover-search"], ["sw-extensions"], ["sw-sources"]]);
  const check = useAction(() => post("/settings/test", form));  // what is on the screen, saved or not
  const results = test ? Object.entries((check.data as Record<string, string> | undefined) ?? {}).filter(([k]) => k === test || k.startsWith("flaresolverr")) : [];
  return (
    <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      {saved.isLoading && <Loading />}
      {!saved.isLoading && groups.map((group) => (
        <fieldset key={group}>
          {groups.length > 1 && <h2>{group}</h2>}
          <div className="grid max-w-3xl gap-4 sm:grid-cols-2">
            {fields.filter((f) => f.group === group).map((f) => f.toggle ? (
              <label key={f.key} className="flex items-start gap-2 text-sm sm:col-span-2">
                <input type="checkbox" className="mt-0.5" checked={form[f.key] === "true"}
                  onChange={(e) => setForm({ ...form, [f.key]: String(e.target.checked) })} />
                {f.label}
              </label>
            ) : f.secret ? (
              <Secret key={f.key} label={f.label} saved={saved.data?.[f.key] ?? ""} value={form[f.key] ?? saved.data?.[f.key] ?? ""}
                onChange={(v) => setForm({ ...form, [f.key]: v })} />
            ) : (
              <label key={f.key} className={`flex flex-col gap-1 text-sm ${f.hint ? "sm:col-span-2" : ""}`}>
                {f.label}
                <input type={f.key === "stall_minutes" || f.key === "flaresolverr_timeout" ? "number" : "text"} min={0} step={1} value={form[f.key] ?? ""} autoComplete="off"
                  onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                {f.hint && <span className="text-xs text-muted">{f.hint}</span>}
              </label>
            ))}
          </div>
        </fieldset>
      ))}
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <Button tone="primary" disabled={save.isPending}>Save</Button>
        {test && <Button type="button" disabled={check.isPending} onClick={() => check.mutate()}>{check.isPending ? "Testing…" : "Test connection"}</Button>}
        {dirty ? <span className="text-sm text-warning">Not saved yet</span> : save.isSuccess && <span role="status" className="text-sm text-success">Saved.</span>}
      </div>
      {results.length > 0 && (
        <ul className="mt-2 text-sm">
          {results.map(([name, value]) => (
            <li key={name}><span className="text-muted">{name}:</span>{" "}
              <span className={/^(OK|enabled)/.test(value) ? "text-success" : "text-error"}>{value}</span></li>
          ))}
        </ul>
      )}
      <ErrorNote error={saved.error ?? save.error ?? check.error} />
    </form>
  );
}

function ProfileEditor({ profile, onDirty }: { profile: Profile; onDirty: (id: number, dirty: boolean) => void }) {
  const [draft, setDraft] = useState(profile);
  const save = useAction(() => api(`/profiles/${profile.id}`, { method: "PUT", body: draft }), [["profiles"], ["series"], ["wanted"]]);
  const remove = useAction(() => api(`/profiles/${profile.id}`, { method: "DELETE" }), [["profiles"]]);
  const rules = (p: Profile) => JSON.stringify([p.ranking, p.cutoff, p.upgrade]);
  function submit() {
    // New rules apply to every series at once and can replace files.
    if (!draft.upgrade || !profile.series || rules(draft) === rules(profile)
      || confirm(`Save “${draft.name}”? ${profile.series} series use it. Files on disk may be replaced by formats that are better under the new rules.`)) save.mutate();
  }
  const dirty = JSON.stringify(draft) !== JSON.stringify(profile);
  useEffect(() => { onDirty(profile.id, dirty); }, [dirty]);
  function move(index: number, by: number) {
    const ranking = [...draft.ranking];
    [ranking[index], ranking[index + by]] = [ranking[index + by], ranking[index]];
    setDraft({ ...draft, ranking });
  }
  return (
    <div className="rounded border border-line p-3">
      <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} aria-label="Profile name" />
      <p className="mt-3 text-xs text-muted">Format order, best first. A better format replaces a worse one.</p>
      <ol className="mt-1">
        {[...draft.ranking].reverse().map((format) => {
          const index = draft.ranking.indexOf(format);
          return (
            <li key={format} className="flex items-center gap-2 border-t border-line py-1 text-sm">
              <span className="flex-1">{FORMAT_LABEL[format]}</span>
              {format === draft.cutoff && <Badge tone="good">Stop upgrading here</Badge>}
              <Button type="button" className="px-2" disabled={index === draft.ranking.length - 1} onClick={() => move(index, 1)} aria-label={`Move ${format} up`}>↑</Button>
              <Button type="button" className="px-2" disabled={index === 0} onClick={() => move(index, -1)} aria-label={`Move ${format} down`}>↓</Button>
            </li>
          );
        })}
      </ol>
      <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
        <label className="flex items-center gap-2">
          Stop upgrading at
          <select value={draft.cutoff} onChange={(e) => setDraft({ ...draft, cutoff: e.target.value })}>
            {draft.ranking.map((f) => <option key={f} value={f}>{FORMAT_LABEL[f]}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={draft.upgrade} onChange={(e) => setDraft({ ...draft, upgrade: e.target.checked })} />
          Replace files on disk with better formats
        </label>
        <Button tone="primary" disabled={save.isPending || !draft.name.trim()} onClick={submit}>Save profile</Button>
        {!profile.default && !profile.series && <Button type="button" tone="danger" disabled={remove.isPending} onClick={() => { if (confirm(`Delete the profile “${profile.name}”?`)) remove.mutate(undefined, { onSuccess: () => onDirty(profile.id, false) }); }}>Delete</Button>}
        <span className="text-muted">Used by {profile.series ?? 0} series</span>
        {dirty ? <span className="text-warning">Not saved yet</span> : save.isSuccess && <span role="status" className="text-success">Saved.</span>}
      </div>
      <ErrorNote error={save.error ?? remove.error} />
    </div>
  );
}

function Profiles() {
  const profiles = useQuery({ queryKey: ["profiles"], queryFn: () => api<Profile[]>("/profiles") });
  const [dirty, setDirty] = useState<Record<number, boolean>>({});
  const mark = useCallback((id: number, on: boolean) => setDirty((d) => ({ ...d, [id]: on })), []);
  useUnsaved(Object.values(dirty).some(Boolean));  // the router takes one question per page
  const add = useAction(() => post("/profiles", {
    name: Array.from({ length: 99 }, (_, i) => `Profile ${i + 2}`).find((n) => !profiles.data?.some((p) => p.name === n)), ranking: ["issue", "tpb", "volume", "hardcover", "omnibus"], cutoff: "omnibus", upgrade: true,
  }), [["profiles"]]);
  return (
    <>
      
      <ErrorNote error={profiles.error ?? add.error} />
      {profiles.isLoading && <Loading />}
      <div className="grid gap-3 lg:grid-cols-2">{profiles.data?.map((p) => <ProfileEditor key={p.id} profile={p} onDirty={mark} />)}</div>
      <Button className="mt-3" onClick={() => add.mutate()}>Add profile</Button>
    </>
  );
}

type IndexerRow = { id: number; name: string; kind: "torznab" | "nyaa"; url: string; api_key: string; categories: string; enabled: boolean };

function Indexers() {
  const blank = { name: "", kind: "torznab", url: "", api_key: "", categories: "7030", enabled: true };
  const [form, setForm] = useState(blank);
  const [tested, setTested] = useState<Record<number, string>>({});
  useUnsaved(!!form.api_key || !["", "Nyaa"].includes(form.name) || !["", "https://nyaa.si"].includes(form.url));
  const list = useQuery({ queryKey: ["indexers"], queryFn: () => api<IndexerRow[]>("/indexers") });
  const add = useAction(() => post("/indexers", form).then(() => setForm(blank)), [["indexers"], ["releases"]]);
  const remove = useAction((id: number) => api(`/indexers/${id}`, { method: "DELETE" }), [["indexers"], ["releases"]]);
  const toggle = useAction((i: IndexerRow) => api(`/indexers/${i.id}`, { method: "PUT", body: { ...i, enabled: !i.enabled } }), [["indexers"], ["releases"]]);
  const test = useAction((id: number) => post(`/indexers/${id}/test`)
    .then((r) => setTested((t) => ({ ...t, [id]: (r as { result: string }).result })))
    .catch((e: Error) => setTested((t) => ({ ...t, [id]: `Failed: ${e.message}` }))));
  const nyaa = form.kind === "nyaa";
  const addNyaa = useAction(
    () => (post("/indexers", { ...blank, kind: "nyaa", name: "Nyaa", url: "https://nyaa.si", categories: "3_1" }) as Promise<IndexerRow>)
      .then((i) => { test.mutate(i.id); }),
    [["indexers"], ["releases"]],
  );
  return (
    <>
      
      <p className="mb-2 text-sm text-muted">
        Indexers are the sites CorgArr searches for torrents. nyaa.si works by itself; others are added through Jackett or
        Prowlarr with the address and API key those show. A torrent found is loaded into qBittorrent with nothing
        downloading, and only the files that are needed are switched on.
      </p>
      <ErrorNote error={list.error ?? add.error ?? addNyaa.error ?? remove.error ?? toggle.error} />
      {list.isLoading && <Loading />}
      {list.data && !list.data.some((i) => i.kind === "nyaa") && (
        <p className="mb-3"><Button tone="primary" disabled={addNyaa.isPending} onClick={() => addNyaa.mutate()}>Add nyaa.si</Button></p>
      )}
      {list.data?.length === 0 && <Empty>No indexers yet.</Empty>}
      <ul className="text-sm">
        {list.data?.map((i) => (
          <li key={i.id} className="flex flex-wrap items-center gap-2 border-t border-line py-1.5">
            <span className="font-medium">{i.name}</span>
            <Badge tone="muted">{i.kind === "nyaa" ? "nyaa RSS" : "Torznab"}</Badge>
            <span className="min-w-0 flex-1 truncate text-muted">{i.url}</span>
            {tested[i.id] && <span className={tested[i.id].startsWith("OK") ? "text-success" : "text-error"}>{tested[i.id]}</span>}
            <label className="flex items-center gap-1"><input type="checkbox" checked={i.enabled} onChange={() => toggle.mutate(i)} /> On</label>
            <Button disabled={test.isPending} onClick={() => test.mutate(i.id)}>Test</Button>
            <Button tone="danger" onClick={() => { if (confirm(`Remove the indexer “${i.name}”?${i.api_key ? " Its API key is lost." : ""}`)) remove.mutate(i.id); }}>Remove</Button>
          </li>
        ))}
      </ul>
      <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <select value={form.kind} aria-label="Indexer type" onChange={(e) => setForm(e.target.value === "nyaa"
          ? { ...form, kind: "nyaa", name: form.name || "Nyaa", url: form.url || "https://nyaa.si", categories: "3_1" }
          : { ...form, kind: "torznab", name: form.name === "Nyaa" ? "" : form.name, url: form.url === "https://nyaa.si" ? "" : form.url, categories: "7030" })}>
          <option value="torznab">Torznab (Jackett, Prowlarr)</option>
          <option value="nyaa">nyaa.si RSS</option>
        </select>
        <input className="w-32" placeholder="Name" aria-label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
        <input className="min-w-64 flex-1" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })}
          aria-label="Address" placeholder={nyaa ? "https://nyaa.si" : "Torznab address, e.g. http://prowlarr:9696/1"} />
        {!nyaa && <input className="w-48" type="password" placeholder="API key" aria-label="API key" autoComplete="off" value={form.api_key}
          onChange={(e) => setForm({ ...form, api_key: e.target.value })} />}
        <input className="w-28" placeholder="Categories" aria-label="Categories" value={form.categories} title={nyaa ? "3_1 is Literature, English-translated" : "7030 is Comics"}
          onChange={(e) => setForm({ ...form, categories: e.target.value })} />
        <Button disabled={!form.name || !form.url || add.isPending}>Add indexer</Button>
      </form>
      <p className="mt-1 text-xs text-muted">
        {nyaa ? "Category 3_1 is Literature, English-translated. CorgArr reads the RSS feed itself; qBittorrent fetches the torrent."
          : "Jackett: use “Copy Torznab Feed”. Prowlarr: http://host:9696/<indexer id>. Category 7030 is Comics; leave empty for all."}
      </p>
    </>
  );
}

type Extension = { pkgName: string; name: string; lang: string; versionName: string; isInstalled: boolean; hasUpdate: boolean; isObsolete: boolean };

/** What each installed source is used for, so a comic is never offered a manga site and the reverse, and its own settings. */
function Sources() {
  const [open, setOpen] = useState<Source | null>(null);
  const sources = useQuery({ queryKey: ["sw-sources", "all"], queryFn: () => api<Source[]>("/suwayomi/sources"), retry: false });
  const set = useAction(
    (v: { id: string; kind: string }) => api(`/suwayomi/sources/${v.id}/kind`, { method: "PUT", body: { kind: v.kind } }),
    [["sw-sources"]],
  );
  return (
    <>
      <h2>Sources</h2>
      <p className="mb-2 text-sm text-muted">
        Each installed extension provides one or more sources. Say whether a source serves comics or manga; a series is
        then only offered the sources of its own kind. Some sources have settings of their own, such as a server address
        or a login.
      </p>
      <ErrorNote error={sources.error ?? set.error} />
      {sources.isLoading && <Loading />}
      {sources.data?.length === 0 && <Empty>No sources yet. Install an extension above.</Empty>}
      <ul className="max-w-2xl text-sm">
        {sources.data?.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center gap-2 border-t border-line py-1.5">
            <span className="min-w-0 flex-1 truncate max-sm:basis-full">{s.displayName}</span>
            <select value={s.kind} disabled={set.isPending} aria-label={`${s.displayName} is used for`}
              onChange={(e) => set.mutate({ id: s.id, kind: e.target.value })}>
              <option value="both">Comics and manga</option>
              <option value="comic">Comics only</option>
              <option value="manga">Manga only</option>
            </select>
            <span className="w-20 text-right">
              {s.isConfigurable && <Button aria-label={`Settings of ${s.displayName}`} onClick={() => setOpen(s)}>Settings</Button>}
            </span>
          </li>
        ))}
      </ul>
      {open && <SourceSettings source={open} onClose={() => setOpen(null)} />}
    </>
  );
}

function Extensions() {
  const [url, setUrl] = useState("");
  const [filter, setFilter] = useState("");
  const data = useQuery({
    queryKey: ["sw-extensions"],
    queryFn: () => api<{ stores: { indexUrl: string; name: string }[]; extensions: Extension[] }>("/suwayomi/extensions"),
    retry: false,
  });
  const keys = [["sw-extensions"], ["sw-sources"]];
  const addStore = useAction(() => post("/suwayomi/stores", { index_url: url.trim() }).then(() => setUrl("")), keys);
  const removeStore = useAction((u: string) => api(`/suwayomi/stores?index_url=${encodeURIComponent(u)}`, { method: "DELETE" }), keys);
  const act = useAction((v: { pkg: string; action: string }) => post("/suwayomi/extensions", { pkg_name: v.pkg, action: v.action }), keys);
  const text = filter.toLowerCase();
  const shown = data.data?.extensions
    .filter((e) => e.isInstalled || (text && `${e.name} ${e.lang}`.toLowerCase().includes(text)))
    .sort((a, b) => Number(b.isInstalled) - Number(a.isInstalled) || a.name.localeCompare(b.name))
    .slice(0, 100);
  return (
    <>
      <h2>Suwayomi extensions</h2>
      <p className="mb-2 text-sm text-muted">
        Suwayomi runs inside CorgArr without its own interface. It ships with no sources: add the index URL of an
        extension repository you trust, then install the extensions you want.
      </p>
      <ErrorNote error={data.error ?? addStore.error ?? removeStore.error ?? act.error} />
      {data.isLoading && <Loading />}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); addStore.mutate(); }}>
        <input className="flex-1" aria-label="Extension repository index URL" placeholder="Extension repository index URL (https://…/index.min.json)" value={url} onChange={(e) => setUrl(e.target.value)} />
        <Button disabled={!url.trim() || addStore.isPending}>Add repository</Button>
      </form>
      <ul className="mt-2 text-sm">
        {data.data?.stores.map((s) => (
          <li key={s.indexUrl} className="flex items-center gap-2 border-t border-line py-1">
            <span className="min-w-0 flex-1 truncate">{s.name || s.indexUrl}</span>
            <Button tone="danger" onClick={() => { if (confirm(`Remove the repository “${s.name || s.indexUrl}”? Installed extensions stay.`)) removeStore.mutate(s.indexUrl); }}>Remove</Button>
          </li>
        ))}
      </ul>
      {data.data && data.data.stores.length === 0 && <Empty>No extension repository added yet.</Empty>}
      {!!data.data?.extensions.length && (
        <>
          <input className="mt-3 w-full" placeholder="Find an extension by name or language" aria-label="Find an extension by name or language" value={filter} onChange={(e) => setFilter(e.target.value)} />
          <table className="stack mt-2 w-full">
            <tbody>
              {shown?.map((e) => (
                <tr key={e.pkgName}>
                  <td>{e.name}</td>
                  <td className="text-muted">{e.lang}</td>
                  <td className="text-muted">{e.versionName}</td>
                  <td>{e.isObsolete ? <Badge tone="bad">Obsolete</Badge> : e.isInstalled ? <Badge tone="good">Installed</Badge> : null}</td>
                  <td className="text-right">
                    {e.hasUpdate && <Button disabled={act.isPending} onClick={() => act.mutate({ pkg: e.pkgName, action: "update" })}>Update</Button>}{" "}
                    {e.isInstalled
                      ? <Button tone="danger" disabled={act.isPending} onClick={() => { if (confirm(`Uninstall ${e.name}? Series linked to it stop downloading.`)) act.mutate({ pkg: e.pkgName, action: "uninstall" }); }}>Uninstall</Button>
                      : <Button disabled={act.isPending} onClick={() => act.mutate({ pkg: e.pkgName, action: "install" })}>Install</Button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {shown?.length === 0 && <p className="mt-2 text-sm text-muted">Nothing installed. Type above to find an extension.</p>}
        </>
      )}
    </>
  );
}

function Users() {
  const users = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") });
  const [form, setForm] = useState({ username: "", password: "", role: "user" });
  useUnsaved(!!form.username || !!form.password);
  const add = useAction(() => post("/users", form).then(() => setForm({ username: "", password: "", role: "user" })), [["users"]]);
  const remove = useAction((id: number) => api(`/users/${id}`, { method: "DELETE" }), [["users"]]);
  return (
    <>
      
      <ErrorNote error={users.error ?? add.error ?? remove.error} />
      {users.isLoading && <Loading />}
      <ul className="text-sm">
        {users.data?.map((u) => (
          <li key={u.id} className="flex items-center gap-2 border-t border-line py-1">
            <span className="min-w-0 flex-1 break-all">{u.username}</span>
            <Badge tone={u.role === "admin" ? "good" : "muted"}>{u.role}</Badge>
            <Button tone="danger" onClick={() => { if (confirm(`Delete user "${u.username}" and their requests?`)) remove.mutate(u.id); }}>Delete</Button>
          </li>
        ))}
      </ul>
      <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <input placeholder="Username" aria-label="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} autoComplete="off" />
        <input placeholder="Password (8+ characters)" aria-label="Password (8+ characters)" type="password" value={form.password} autoComplete="new-password"
          onChange={(e) => setForm({ ...form, password: e.target.value })} />
        <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })} aria-label="Role">
          <option value="user">User</option>
          <option value="admin">Admin</option>
        </select>
        <Button disabled={!form.username || form.password.length < 8 || add.isPending}>Add user</Button>
      </form>
    </>
  );
}

const TABS: { id: string; label: string; about: string }[] = [
  { id: "general", label: "General", about: "How requests, searches and files are handled." },
  { id: "client", label: "Download client", about: "The qBittorrent that does all torrent transfers. CorgArr only calls its Web API." },
  { id: "indexers", label: "Indexers", about: "" },
  { id: "metadata", label: "Metadata", about: "Where series, issue and cover data come from. Manga uses AniList and needs no key." },
  { id: "suwayomi", label: "Suwayomi", about: "Suwayomi downloads single issues and chapters straight from websites, without torrents. It runs inside CorgArr." },
  { id: "profiles", label: "Format profiles", about: "Which formats you prefer. A series downloads the best one there is and, if you want, replaces it when a better one turns up." },
  { id: "users", label: "Users", about: "" },
];

export default function Settings() {
  const { hash } = useLocation();
  const tab = TABS.find((t) => t.id === hash.slice(1))?.id ?? "general";
  const current = TABS.find((t) => t.id === tab)!;
  return (
    <>
      <h1>Settings</h1>
      <nav aria-label="Settings" className="mt-3 flex flex-wrap gap-x-1 border-b border-line">
        {TABS.map((t) => (
          <Link key={t.id} to={`#${t.id}`} aria-current={t.id === tab ? "page" : undefined}
            className={`whitespace-nowrap border-b-2 px-3 py-2 text-sm ${
              t.id === tab ? "border-brand text-brand" : "border-transparent text-muted hover:text-ink"}`}>
            {t.label}
          </Link>
        ))}
      </nav>
      <div className="pt-4">
        {current.about && <p className="mb-4 text-sm text-muted">{current.about}</p>}
        {tab === "general" && <SettingsForm groups={["Requests", "Downloads", "Files"]} />}
        {tab === "client" && <SettingsForm groups={["qBittorrent"]} test="qbittorrent" />}
        {tab === "indexers" && <Indexers />}
        {tab === "metadata" && <SettingsForm groups={["Metadata"]} />}
        {tab === "suwayomi" && (<><SettingsForm groups={["Suwayomi", "FlareSolverr"]} test="suwayomi" /><Extensions /><Sources /></>)}
        {tab === "profiles" && <Profiles />}
        {tab === "users" && <Users />}
      </div>
    </>
  );
}
