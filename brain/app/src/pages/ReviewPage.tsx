// «Разбор старого»: залежавшиеся задачи и темы, которые просятся слиться. База предлагает, решает человек;
// каждое действие можно вернуть. Спека: docs/superpowers/specs/2026-12-25-clean-picture-design.md.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Review, type ReviewAction, type ReviewGroup, type ReviewMerges } from "../api";
import type { ToastState } from "../components/Toast";
import { dm, message, words } from "../format";
import { FACTS } from "../labels";
import { topicHref } from "../route";

const ITEMS = ["пункт", "пункта", "пунктов"] as [string, string, string];
const TOPICS = ["тема", "темы", "тем"] as [string, string, string];
const DAYS = ["день", "дня", "дней"] as [string, string, string];
const LIMIT = 6;
const ACTIONS: { action: ReviewAction; label: string; title: string; done: string }[] = [
  { action: "done", label: "Сделано", title: "Дело сделано", done: "отмечено сделанным" },
  { action: "outdated", label: "Устарело", title: "Не сделано, но больше не важно: уйдёт в историю темы", done: "ушло в устаревшее" },
  { action: "keep", label: "Оставить", title: "Ещё актуально: вернётся в «В работе»", done: "осталось в работе" },
];
type Act = (ids: number[], action: ReviewAction) => void;

function Buttons({ ids, act, all, busy }: { ids: number[]; act: Act; all?: boolean; busy: boolean }) {
  return (
    <div className="rv-act" role="group" aria-label={all ? "Для всей темы" : "Что с этим"}>
      {all && <span className="hint">Все {ids.length}:</span>}
      {ACTIONS.map((a) => (
        <button key={a.action} type="button" className="btn sm" title={a.title} disabled={busy} data-act={a.action}
          onClick={() => act(ids, a.action)}>{a.label}</button>
      ))}
    </div>
  );
}

function Group({ group, act, busy }: { group: ReviewGroup; act: Act; busy: boolean }) {
  const [all, setAll] = useState(false);
  const shown = all ? group.facts : group.facts.slice(0, LIMIT);
  return (
    <section className="card glass rv-group" data-topic={group.topic}>
      <div className="card-head">
        <h3><a href={topicHref(group.topic)}>{group.topic}</a>{group.parent && <span className="hint"> · {group.parent}</span>}</h3>
        {group.facts.length > 1 && <Buttons ids={group.facts.map((f) => f.id)} act={act} all busy={busy} />}
      </div>
      {shown.map((f) => (
        <div className="rv-row" key={f.id} data-fact={f.id}>
          <div>
            <p>{f.text}</p>
            <div className="meta"><span>молчит {words(f.silent_days, DAYS)}</span>{f.type === "priority" && <span className="pill">приоритет</span>}</div>
          </div>
          <Buttons ids={[f.id]} act={act} busy={busy} />
        </div>
      ))}
      {group.facts.length > shown.length && (
        <button className="more" type="button" onClick={() => setAll(true)}>Показать ещё {group.facts.length - shown.length}</button>
      )}
    </section>
  );
}

function Merges({ group, merge, skip, busy }: {
  group: ReviewMerges; merge: (topics: string[], into: string) => void; skip: (topics: string[], into: string) => void; busy: boolean;
}) {
  const names = group.items.map((i) => i.topic);
  return (
    <section className="card glass rv-group" data-into={group.into}>
      <div className="card-head">
        <h3>Влить в «<a href={topicHref(group.into)}>{group.into}</a>»</h3>
        {names.length > 1 && (
          <div className="rv-act">
            <button className="btn sm" type="button" disabled={busy} data-act="mergeall" onClick={() => merge(names, group.into)}>Слить все {names.length}</button>
          </div>
        )}
      </div>
      {group.items.map((i) => (
        <div className="rv-row" key={i.topic} data-merge={i.topic}>
          <div>
            <p><a href={topicHref(i.topic)}>{i.topic}</a></p>
            <div className="meta">
              {i.reason === "same" ? <span className="pill soft">похоже, одно и то же</span> : <span className="pill">мелкая часть</span>}
              <span>{words(i.facts, FACTS)} · последнее — {dm(i.last)}</span>
            </div>
          </div>
          <div className="rv-act">
            <button className="btn sm" type="button" disabled={busy} data-act="merge" onClick={() => merge([i.topic], group.into)}>Слить</button>
            <button className="btn sm" type="button" disabled={busy} data-act="skip" onClick={() => skip([i.topic], group.into)}>Не предлагать</button>
          </div>
        </div>
      ))}
    </section>
  );
}

export function ReviewPage({ notify }: { notify: (t: ToastState) => void }) {
  const [data, setData] = useState<Review | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  // Уведомление гаснет за секунды, а действие могло быть над сотней пунктов: последнее можно вернуть, пока открыта страница.
  const [last, setLast] = useState<ToastState | null>(null);

  const load = useCallback(() => api.review().then((d) => { setData(d); setError(null); }).catch((e) => setError(message(e))), []);
  useEffect(() => { void load(); }, [load]);

  if (error) return <p className="banner" role="alert">{error}</p>;
  if (!data) return <div className="skel" style={{ height: 320, marginTop: 44 }} aria-busy="true" aria-label="Загрузка" />;

  // Действие → свежий список → уведомление с «Вернуть». Пока идёт одно, второе не начинаем.
  const run = async (action: () => Promise<ToastState>) => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    let toast: ToastState;
    try {
      toast = await action();
    } catch (e) {
      toast = { text: `Не получилось: ${message(e)}` };
    }
    await load();
    running.current = false;
    setBusy(false);
    setLast(toast.action ? toast : null);
    notify(toast);
  };
  const back = (undo: () => Promise<unknown>): ToastState["action"] => ({
    label: "Вернуть", run: () => { void run(async () => { await undo(); return { text: "Вернул как было" }; }); },
  });
  const act: Act = (ids, action) => void run(async () => {
    const { changed } = await api.reviewFacts(ids, action);
    if (!changed.length) return { text: "Эти пункты уже кто-то изменил — список обновлён" };
    return { text: `${words(changed.length, ITEMS)}: ${ACTIONS.find((a) => a.action === action)?.done}`, action: back(() => api.reviewFacts(changed, "undo")) };
  });
  const merge = (topics: string[], into: string) => void run(async () => {
    const res = await api.reviewMerge(topics, into);
    return { text: topics.length === 1 ? `«${topics[0]}» влита в «${res.into}»` : `${words(topics.length, TOPICS)} влито в «${res.into}»`,
      action: back(() => api.reviewUnmerge(res.merges)) };
  });
  const skip = (topics: string[], into: string) => void run(async () => {
    await api.reviewSkip(topics, into);
    return { text: "Больше не предложу" };
  });
  const everything = data.groups.flatMap((g) => g.facts.map((f) => f.id));

  return (
    <>
      <header className="phead rise">
        <p className="crumbs"><a href="#">Сегодня</a> / Разбор</p>
        <h1>Разобрать старое</h1>
        <p className="lede">
          То, о чём в записях не было ни слова дольше {data.stale_days} дней. Само ничего не закрывается: база предлагает,
          решаешь ты, и последнее действие можно вернуть.
        </p>
        {data.merges_total > 0 && everything.length > 0 && (
          <button className="more" type="button" id="rv-totopics"
            onClick={() => document.getElementById("rv-topics")?.scrollIntoView({ behavior: "smooth", block: "start" })}>
            Ниже — {words(data.merges_total, TOPICS)} на слияние ↓
          </button>
        )}
      </header>

      {last?.action && (
        <div className="rv-all rv-last glass" id="rv-last"><span>{last.text}</span>
          <button className="btn sm" type="button" disabled={busy} onClick={last.action.run}>Вернуть</button>
        </div>
      )}

      <div className="section rise" id="rv-facts">
        <div className="sec-head">
          <h2>Задачи без движения</h2>
          {everything.length > 0 && <span className="hint">{words(everything.length, ITEMS)}</span>}
        </div>
        {everything.length === 0 ? <p className="empty">Залежавшихся задач нет.</p> : (
          <>
            {data.groups.length > 1 && (
              <div className="rv-all glass"><span>Не хочешь разбирать по одному?</span>
                <button className="btn sm" type="button" id="rv-outdate" disabled={busy} onClick={() => act(everything, "outdated")}>
                  Всё старое — в устаревшее
                </button>
              </div>
            )}
            <div className="stack">{data.groups.map((g) => <Group key={g.topic} group={g} act={act} busy={busy} />)}</div>
          </>
        )}
      </div>

      <div className="section rise" id="rv-topics">
        <div className="sec-head">
          <h2>Темы, которые можно слить</h2>
          {data.merges_total > 0 && <span className="hint">{words(data.merges_total, TOPICS)}</span>}
        </div>
        {data.merges.length === 0 ? <p className="empty">Лишних тем не видно.</p>
          : <div className="stack">{data.merges.map((g) => <Merges key={g.into} group={g} merge={merge} skip={skip} busy={busy} />)}</div>}
      </div>
      <footer />
    </>
  );
}
