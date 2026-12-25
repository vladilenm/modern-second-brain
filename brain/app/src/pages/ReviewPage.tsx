// «Разбор старого»: залежавшиеся задачи и темы, которые просятся слиться. База предлагает, решает человек;
// каждое действие можно вернуть. Спека: docs/superpowers/specs/2026-12-25-clean-picture-design.md.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Review, type ReviewAction, type ReviewGroup, type ReviewMerges, type TopicRef } from "../api";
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
  group: ReviewMerges; merge: (topics: TopicRef[], into: TopicRef) => void; skip: (topics: TopicRef[], into: TopicRef) => void; busy: boolean;
}) {
  const into = { id: group.id, name: group.into };
  const refs = group.items.map((i) => ({ id: i.id, name: i.topic }));
  return (
    <section className="card glass rv-group" data-into={group.into}>
      <div className="card-head">
        <h3>Влить в «<a href={topicHref(group.into)}>{group.into}</a>»</h3>
        {refs.length > 1 && (
          <div className="rv-act">
            <button className="btn sm" type="button" disabled={busy} data-act="mergeall" onClick={() => merge(refs, into)}>Слить все {refs.length}</button>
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
            <button className="btn sm" type="button" disabled={busy} data-act="merge" onClick={() => merge([{ id: i.id, name: i.topic }], into)}>Слить</button>
            <button className="btn sm" type="button" disabled={busy} data-act="skip" onClick={() => skip([{ id: i.id, name: i.topic }], into)}>Не предлагать</button>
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
  const queue = useRef<Promise<void>>(Promise.resolve());
  // Уведомление гаснет за секунды, а действие могло быть над сотней пунктов: последнее можно вернуть, пока открыта страница.
  const [last, setLast] = useState<ToastState | null>(null);

  const load = useCallback(() => api.review().then((d) => { setData(d); setError(null); }).catch((e) => setError(message(e))), []);
  useEffect(() => { void load(); }, [load]);

  const banner = error && (
    <p className="banner" role="alert">{error} <button className="btn sm" type="button" onClick={() => void load()}>Повторить</button></p>
  );
  if (!data && banner) return banner;
  if (!data) return <div className="skel" style={{ height: 320, marginTop: 44 }} aria-busy="true" aria-label="Загрузка" />;

  // Действие → свежий список → уведомление с «Вернуть». Действия идут по очереди: «Вернуть» из уведомления можно
  // нажать, пока выполняется другое. Не получилось — прошлая плашка «Вернуть» остаётся.
  const run = (action: () => Promise<ToastState>) => {
    queue.current = queue.current.then(async () => {
      setBusy(true);
      let toast: ToastState;
      try {
        toast = await action();
        if (toast.action) setLast(toast);
      } catch (e) {
        toast = { text: `Не получилось: ${message(e)}` };
      }
      await load();
      setBusy(false);
      notify(toast);
    });
  };
  const back = (undo: () => Promise<string | void>): ToastState["action"] => {
    const action = { label: "Вернуть", run: () => run(async () => {
      const text = (await undo()) || "Вернул как было";
      setLast((now) => (now?.action === action ? null : now)); // плашка более нового действия остаётся
      return { text };
    }) };
    return action;
  };
  const act: Act = (ids, action) => run(async () => {
    const done = await api.reviewFacts(ids, action);
    if (!done.changed.length) return { text: "Эти пункты уже кто-то изменил — список обновлён" };
    const passed = ids.length - done.changed.length;
    return {
      text: `${words(done.changed.length, ITEMS)}: ${ACTIONS.find((a) => a.action === action)?.done}${passed ? `. Пропущено ${passed}: изменились или снова в работе` : ""}`,
      action: back(async () => {
        const { changed } = await api.reviewUndo(done);
        const lost = done.changed.length - changed.length;
        if (lost) return `Вернул ${changed.length} из ${done.changed.length}: остальные с тех пор изменились`;
      }),
    };
  });
  const merge = (topics: TopicRef[], into: TopicRef) => run(async () => {
    const res = await api.reviewMerge(topics, into);
    return { text: topics.length === 1 ? `«${topics[0].name}» влита в «${res.into}»` : `${words(topics.length, TOPICS)} влито в «${res.into}»`,
      action: back(async () => { await api.reviewUnmerge(res.merges); }) };
  });
  const skip = (topics: TopicRef[], into: TopicRef) => run(async () => {
    await api.reviewSkip(topics, into);
    return { text: "Больше не предложу", action: back(async () => { await api.reviewSkip(topics, into, false); }) };
  });
  const everything = data.groups.flatMap((g) => g.facts.map((f) => f.id));

  return (
    <>
      {banner}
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
