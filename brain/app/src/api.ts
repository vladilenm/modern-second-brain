// Запросы к серверу панели и формы его ответов (brain/views.py).
import type { BaseFilters } from "./route";
export type Fact = {
  id: number; topic: string; type: string; text: string; valid_from: string;
  due: string | null; overdue_days: number; age_days: number; records: number[];
};
export type Change = {
  id: number; topic: string; text: string; kind: "replaced" | "done" | "cancelled" | "decision";
  old_text: string | null; at: string;
};
export type Source = {
  source: string; title: string; about: string; records: number; week: number;
  error: string | null; silent_days: number | null;
};
export type Sync = {
  state: string; finished_at: string | null;
  progress: { done: number; total: number; current: string | null } | null;
  errors: { source: string; error: string }[];
  sources: string[];
  setup_needed: boolean;
  demo?: boolean;  // выдуманная база (brain demo)
  update?: { mode: "git" | "unknown" | "archive"; behind?: number };  // brain/update.py
};
export type Home = {
  generated_at: string;
  counts: { sources_on: number; sources_all: number; records: number; knowledge: number; facts: number; topics: number };
  attention: { overdue: Fact[]; open: Fact[]; stale: Fact[]; priorities: Fact[] };
  changes: { total: number; items: Change[] };
  work: { records: number; projects: number; items: { key: string; name: string; count: number; last_title: string; topic: string | null }[] };
  weekly: { week: string; count: number }[];
  sources: Source[];
  week_topics: string[];
  fact_types: { type: string; title: string; count: number }[];
  topics: { total: number; kinds: Record<string, number>; top: { name: string; kind: string; total: number }[] };
  sync: Sync;
};
export type Atom = { type: string; text: string };
export type SearchItem = {
  id: number; title: string; source: string; source_title: string; project: string; updated_at: string; atom: Atom | null;
};
export type SearchResult = { total: number; capped: boolean; items: SearchItem[] };
export type RecordCard = {
  id: number; source: string; source_title: string; title: string; project: { key: string; name: string } | null;
  location: string | null; started_at: string | null; updated_at: string; summary: string | null;
  questions: string[]; keywords: string[]; atoms: Atom[];
  facts: { id: number; topic: string; type: string; text: string; status: string }[];
  similar: { id: number; source: string; title: string; updated_at: string; score: number }[];
  preview: string; body_len: number;
  status: "card" | "wait" | "err"; error: string | null; source_url: string | null;
  artifacts: { links: { url: string; host: string; path: string }[]; files: string[]; commands: string[] };
};
export type SearchParams = { q: string; type: string; days: number; source: string };

// Раздел «Проекты» (brain/topic_views.py).
export type TopicCard = {
  name: string; kind: string; facts: number; open: number; overdue: number; parts: number; records: number;
  last: string; types: Record<string, number>;
};
export type TopicList = {
  topics: TopicCard[];
  all: { name: string; kind: string; facts: number; depth: number }[];
  folders: { total: number; linked: number; linked_records: number };
};
export type TopicFact = Fact & { part: string | null; stale: boolean; status: string; closed_at: string | null };
export type FolderLink = {
  key: string; name: string; origin: "manual" | "name" | "facts"; votes: [number, number] | null; records: number; topic: string;
};
export type RecordRow = { id: number; title: string; source: string; source_title: string; folder: string; updated_at: string };
export type TopicPage = {
  name: string; kind: string; aliases: string[]; parent: string | null;
  parts: { name: string; facts: number }[];
  facts: Record<string, TopicFact[]>;
  history: TopicFact[];
  folders: FolderLink[];
  records: { total: number; items: RecordRow[] };
  from_facts: number; last: string;
};
export type FreeFolder = { key: string; name: string; records: number; manual: boolean };
export type Edit = { ok: boolean; message: string; name: string | null; merge?: number };

// «Спросить» (brain/ask.py).
export type AskSource = { kind: "record" | "fact"; id: number; title: string; date: string; source?: string; topic?: string };
export type AskMessage = { id: number; role: "user" | "assistant"; text: string; sources?: AskSource[]; stopped?: boolean; cut?: string };
export type AskState = {
  configured: boolean; provider: string; model: string;
  chats: { id: number; title: string; topic: string | null; updated_at: string }[];
};
export type AskEvent = {
  step?: string; delta?: string; reset?: boolean; error?: string; stopped?: boolean; done?: { chat: number; message: AskMessage };
};

// «Сводка» (brain/digest.py).
export type DigestItem = { id: number; kind: string; word: string; text: string; was: string | null; part: string | null };
export type Digest = {
  kind: "day" | "week"; from: string; to: string; title: string; finished: boolean; fresh: boolean;
  prev: string; next: string | null; text: string | null; records: number;
  topics: { name: string; records: number; items: DigestItem[]; more: number }[]; topics_more: number;
  soon: { id: number; topic: string; text: string; due: string; late: boolean }[];
  stale: number; conflicts: { id: number; topic: string; text: string; note: string }[]; markdown: string;
};

// «Разбор старого» (brain/review.py).
export type ReviewAction = "done" | "outdated" | "keep";
export type ReviewGroup = { topic: string; parent: string | null; facts: (Fact & { silent_days: number })[] };
export type TopicRef = { id: number; name: string };
// Ответ действия: он же возвращается на сервер, чтобы отменить ровно это.
export type ReviewDone = { changed: number[]; action: ReviewAction; at: string; before: Record<string, string> };
export type ReviewMerges = { id: number; into: string; items: { id: number; topic: string; reason: "same" | "small"; facts: number; last: string }[] };
export type Review = {
  stale_days: number; facts_total: number; merges_total: number; groups: ReviewGroup[]; merges: ReviewMerges[];
};

// Раздел «База» (brain/base_views.py).
export type FeedItem = {
  id: number; title: string; source: string; source_title: string; folder: string; updated_at: string;
  topics: string[]; status: "card" | "wait" | "err"; atoms: Atom[]; atoms_total: number;
};
export type Feed = { total: number; knowledge: number; items: FeedItem[] };
export type SourceRow = {
  source: string; title: string; about: string; hint: string; records: number; week: number; nocard: number;
  waiting: number; skipped: number | null; ran: boolean; last_success: string | null; error: string | null;
  silent_days: number | null; usual_days: number | null; quiet: boolean;
};
export type Sources = { items: SourceRow[]; pending: number; batch_limit: number };

// Раздел «Граф» (brain/graph_views.py): записи и центры компактными массивами.
export type GraphHub = {
  key: string; label: string; kind: string; records: number; facts: number; last: string; by_source: [number, number][];
};
export type GraphData = {
  sources: { source: string; title: string }[];
  hubs: GraphHub[];
  hub_links: [number, number, number, number][];          // центр, центр, общие записи, похожие записи
  records: [number, string, number, string, number[]][];  // id, название, источник, дата, центры
  pairs: [number, number, number][];                       // id, id, сходство
};

// Экран «Настройка» (brain/setup_views.py). Секреты сервер не возвращает: только «сохранён» или нет.
export type Check = { ok: boolean; text: string; command?: string };
export type SetupField = {
  key: string; label: string; kind: "text" | "list" | "secret"; help: string; required: boolean;
  value?: string | string[]; saved?: boolean;
};
export type SetupSource = {
  source: string; title: string; enabled: boolean; detect: string | null; need: string; help: string; fields: SetupField[];
};
export type SetupProvider = {
  name: string; base_url: string; model: string; custom: boolean; requires_key: boolean; has_key: boolean;
};
export type SetupModel = {
  provider: string; base_url: string; model: string; has_key: boolean; configured: boolean; providers: SetupProvider[];
};
// Кто подключался по MCP (brain/clients.py).
export type McpClient = {
  name: string; title: string; version: string | null; connected_at: string; last_call_at: string | null; calls: number;
};
export type SetupMcp = { command: string; claude_code: string; codex: string; claude_desktop: string; clients: McpClient[] };
// «Проверить всё» (brain/check.py): step — id шага настройки, к которому прокрутить.
export type CheckItem = {
  key: string; title: string; state: "ok" | "warn" | "fail" | "off"; text: string;
  fix?: { text: string; step?: string; command?: string };
};
export type CheckReport = { ok: boolean; items: CheckItem[] };
export type SetupState = {
  needed: boolean; done: boolean; model: SetupModel; sources: SetupSource[];
  mcp: SetupMcp;
  autostart: { on: boolean; status: string };
  knowledge: { enabled: boolean; owner: string };
};
export type SourcePayload = {
  enabled: boolean; fields?: Record<string, string>; secrets?: Record<string, string>; force?: boolean;
};

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit, retry = true): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { credentials: "same-origin", ...init });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "Сервер остановлен. Открой базу из значка в меню.");
  }
  // База занята синхронизацией: одна повторная попытка.
  if (res.status === 503 && retry) {
    await new Promise((done) => setTimeout(done, 800));
    return request<T>(path, init, false);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, (data as { error?: string }).error || `Ошибка ${res.status}`);
  return data as T;
}

// Ответ модели приходит строками JSON по мере готовности.
async function askStream(body: { text: string; run: string; chat?: number; topic?: string }, on: (e: AskEvent) => void, signal: AbortSignal) {
  const res = await fetch("/api/ask", { method: "POST", credentials: "same-origin", signal,
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
    .catch((e: Error) => { throw e.name === "AbortError" ? e : new ApiError(0, "Сервер остановлен. Открой базу из значка в меню."); });
  if (!res.ok || !res.body) {
    const data = (await res.json().catch(() => ({}))) as { error?: string };
    throw new ApiError(res.status, data.error || `Ошибка ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  for (;;) {
    const { done, value } = await reader.read();
    rest += decoder.decode(value, { stream: !done });
    const lines = rest.split("\n");
    rest = lines.pop() ?? "";
    for (const line of lines) if (line) on(JSON.parse(line) as AskEvent);
    if (done) return;
  }
}

export const api = {
  ask: () => request<AskState>("/api/ask"),
  askChat: (id: number) => request<{ topic: string | null; messages: AskMessage[] }>(`/api/ask/${id}`),
  askStream,
  askStop: (run: string) => post<{ ok: boolean }>("/api/ask/stop", { run }),
  askModel: (model: string) => post<{ model: string }>("/api/ask/model", { model }),
  askDelete: (id: number) => post<{ ok: boolean }>(`/api/ask/${id}/delete`, {}),
  home: () => request<Home>("/api/home"),
  status: () => request<Sync>("/api/status"),
  search: (p: SearchParams, signal?: AbortSignal) => {
    const query = new URLSearchParams({ q: p.q });
    if (p.type) query.set("type", p.type);
    if (p.days) query.set("days", String(p.days));
    if (p.source) query.set("source", p.source);
    return request<SearchResult>(`/api/search?${query}`, { signal });
  },
  record: (id: number) => request<RecordCard>(`/api/records/${id}`),
  recordBody: (id: number) => request<{ body: string }>(`/api/records/${id}/body`),
  setStatus: (id: number, status: "done" | "active" | "outdated" | "wrong" | "dropped") =>
    post<{ ok: boolean; message: string }>(`/api/facts/${id}/status`, { status }),
  topics: () => request<TopicList>("/api/topics"),
  topic: (name: string) => request<TopicPage>(topicPath(name)),
  renameTopic: (name: string, to: string) => post<Edit>(topicPath(name, "rename"), { name: to }),
  setParent: (name: string, parent: string | null) => post<Edit>(topicPath(name, "parent"), { parent }),
  setKind: (name: string, kind: string) => post<Edit>(topicPath(name, "kind"), { kind }),
  mergeTopic: (name: string, into: string) => post<Edit>(topicPath(name, "merge"), { into }),
  moveFact: (id: number, topic: string) => post<Edit>(`/api/facts/${id}/move`, { topic }),
  digest: (kind: string, date: string) => request<Digest>(`/api/digest?${new URLSearchParams({ kind, ...(date && { date }) })}`),
  review: () => request<Review>("/api/review"),
  reviewFacts: (ids: number[], action: ReviewAction) => post<ReviewDone>("/api/review/facts", { ids, action }),
  reviewUndo: (done: ReviewDone) => post<{ changed: number[] }>("/api/review/undo", done),
  reviewMerge: (topics: TopicRef[], into: TopicRef) => post<{ merges: number[]; into: string }>("/api/review/merge", { topics, into }),
  reviewUnmerge: (ids: number[]) => post<{ ok: boolean }>("/api/review/unmerge", { ids }),
  reviewSkip: (topics: TopicRef[], into: TopicRef, on = true) => post<{ ok: boolean }>("/api/review/skip", { topics, into, on }),
  folders: () => request<{ items: FreeFolder[] }>("/api/folders"),
  linkFolder: (key: string, topic: string | null) => post<Edit>(`/api/folders/${encodeURIComponent(key)}`, { topic }),
  resetFolder: (key: string) => post<Edit>(`/api/folders/${encodeURIComponent(key)}`, { reset: true }),
  feed: (f: BaseFilters, offset = 0, signal?: AbortSignal) => request<Feed>(`/api/feed?${feedQuery(f, { offset })}`, { signal }),
  feedTypes: () => request<Record<string, number>>("/api/feed/types"),
  feedMarkdown: (f: BaseFilters) => request<{ markdown: string; total: number; truncated: boolean }>(`/api/feed/markdown?${feedQuery(f)}`),
  sources: () => request<Sources>("/api/sources"),
  startSync: () => post<{ ok: boolean; message: string }>("/api/sync", {}),
  graph: () => request<GraphData>("/api/graph"),
  setup: () => request<SetupState>("/api/setup"),
  setupModel: (body: { base_url: string; model: string; api_key?: string }) =>
    post<{ model: SetupModel; check: Check; models: string[] }>("/api/setup/model", body),
  setupModels: () => request<{ models: string[]; error?: string }>("/api/setup/models"),
  setupMcp: () => request<SetupMcp>("/api/setup/mcp"),
  check: () => post<CheckReport>("/api/check", {}),
  setupSource: (name: string, body: SourcePayload) =>
    post<{ source: SetupSource; check: Check | null }>(`/api/setup/sources/${name}`, body),
  setupAutostart: (on: boolean) => post<{ on: boolean; status: string; message: string }>("/api/setup/autostart", { on }),
  setupKnowledge: (body: { enabled: boolean; owner: string }) =>
    post<{ enabled: boolean; owner: string }>("/api/setup/knowledge", body),
  setupFinish: (body: { sources: Record<string, boolean>; autostart: boolean }) =>
    post<{ ok: boolean; message: string; autostart: string | null }>("/api/setup/finish", body),
};

function feedQuery(f: BaseFilters, extra: Record<string, number> = {}): string {
  const query = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...f, ...extra })) if (v) query.set(k, String(v));
  return query.toString();
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

const topicPath = (name: string, action?: string) => `/api/topics/${encodeURIComponent(name)}${action ? `/${action}` : ""}`;
