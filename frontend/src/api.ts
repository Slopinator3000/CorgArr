export async function api<T = any>(path: string, options: { method?: string; body?: unknown; form?: FormData } = {}): Promise<T> {
  const init: RequestInit = { method: options.method ?? (options.body || options.form ? "POST" : "GET"), credentials: "same-origin" };
  if (options.form) init.body = options.form;
  else if (options.body !== undefined) {
    init.body = JSON.stringify(options.body);
    init.headers = { "Content-Type": "application/json" };
  }
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const data = await response.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return response.json();
}

export type User = { id: number; username: string; role: "admin" | "user" };
export type Profile = { id: number; name: string; ranking: string[]; cutoff: string; upgrade: boolean; series?: number; default?: boolean };
export type SeriesSummary = {
  id: number; kind: "comic" | "manga"; title: string; year: number | null; publisher: string | null;
  cover_url: string | null; monitored: boolean; profile_id: number | null; provider: string;
  suwayomi_manga_id: number | null; issue_count: number; have_count: number;
};
export type Issue = {
  id: number; number: string; title: string | null; release_date: string | null;
  monitored: boolean; have: string | null; downloading: boolean;
};
export type Edition = { id: number; format: string; title: string; number: string | null; issue_ids: number[]; have: boolean; version: string | null; in_pack: boolean };
export type SourceLink = {
  state: "wanted" | "auto" | "hand" | "unsure" | "none" | "off" | null; looking: boolean; note: string | null;
  options: { source: string; manga_id: number; title: string; why: string; covers: number }[];
};
export type SeriesDetail = SeriesSummary & { description: string | null; profile: Profile; issues: Issue[]; editions: Edition[];
  monitor_new: boolean; file_count: number; refreshed: string | null; requests: OwnRequest[]; link: SourceLink | null;
};
export type RequestStatus = "pending" | "approved" | "denied" | "available";
export type OwnRequest = { id: number; status: RequestStatus; issue_id: number | null; edition_id: number | null };
export type Status = "available" | "partial" | "requested" | "pending" | "looking" | null;
export type SearchResult = {
  provider: string; provider_id: string; kind: string; title: string; year: number | null;
  publisher: string | null; cover_url: string | null; issue_count: number | null; series_id: number | null; status?: Status; description?: string | null;
  banner_url?: string | null; genres?: string[]; score?: number | null;
};
export type SearchAnswer = { results: SearchResult[]; errors: string[]; no_comics: boolean };

export const FORMAT_LABEL: Record<string, string> = {
  issue: "Single issue / chapter", tpb: "Trade paperback", volume: "Volume", hardcover: "Hardcover", omnibus: "Omnibus",
};

export type Tone = "good" | "busy" | "bad" | "muted";

export type RequestRow = {
  id: number; user: string; series_id: number; series: string; kind: string; target: string | null; issues: number; status: RequestStatus;
  cover_url: string | null; year: number | null;
  created: string; detail: { have: number; of: number; downloading: number; kept: boolean; looking: boolean } | null;
};

/** One wording per state, used on every page. */
export const STATUS: Record<Exclude<Status, null>, { label: string; tone: Tone }> = {
  available: { label: "Available", tone: "good" },
  partial: { label: "Partly available", tone: "good" },
  requested: { label: "Approved", tone: "busy" },
  pending: { label: "Waiting for approval", tone: "muted" },
  looking: { label: "Being looked for", tone: "busy" },
};
export const REQUEST_STATUS: Record<RequestStatus, { label: string; tone: Tone }> = {
  pending: STATUS.pending, approved: STATUS.requested, available: STATUS.available, denied: { label: "Denied", tone: "bad" },
};

export type Monitor = "all" | "new" | "none";
export const MONITOR_LABEL: Record<Monitor, string> = {
  all: "All issues", new: "Only new issues from now on", none: "Nothing yet",
};
export const when = (iso: string) => new Date(iso + "Z").toLocaleString();
export const units = (kind: string, n?: number) => (kind === "manga" ? "chapter" : "issue") + (n === 1 ? "" : "s");
