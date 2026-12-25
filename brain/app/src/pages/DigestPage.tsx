// «Сводка»: что сдвинулось за день или неделю, что решено и что скоро.
// Списки собирает сервер из фактов, абзац «Главное» пишет модель. Спека: docs/superpowers/specs/2026-12-25-digest-design.md.
import { useEffect, useState } from "react";
import { SegmentedControl } from "glisse";
import { api, type Digest, type DigestItem } from "../api";
import { CopyButton } from "../components/SetupParts";
import { dm, message, plural, RECORDS, words } from "../format";
import { go, toHash, topicHref, type DigestState } from "../route";

const TONE: Record<string, string> = { decision: "soft", done: "ok" };

function Row({ item }: { item: DigestItem }) {
  return (
    <div className="item" data-kind={item.kind}>
      <div>
        <p>{item.text}</p>
        <div className="meta">
          <span className={`pill ${TONE[item.kind] ?? ""}`.trim()}>{item.word}</span>
          {item.part && <a className="topic" href={topicHref(item.part)}>{item.part}</a>}
          {item.was && <span>было: {item.was}</span>}
        </div>
      </div>
    </div>
  );
}

export function DigestPage({ state }: { state: DigestState }) {
  const [data, setData] = useState<Digest | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { kind, date } = state;

  useEffect(() => {
    let alive = true; // ответ за прошлый период не должен перекрыть новый
    api.digest(kind, date).then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError(message(e)); });
    return () => { alive = false; };
  }, [kind, date]);

  const open = (next: DigestState) => go(toHash({ page: "digest", digest: next }));
  const bar = (
    <div className="ptools">
      <SegmentedControl className="gseg" size="md" aria-label="Период" value={kind}
        onValueChange={(v) => open({ kind: v === "week" ? "week" : "day", date: "" })}
        items={[{ value: "day", label: "День" }, { value: "week", label: "Неделя" }]} />
      {data && !error && (
        <>
          <button className="btn sm" type="button" id="dg-prev" aria-label="Раньше" onClick={() => open({ kind, date: data.prev })}>←</button>
          <button className="btn sm" type="button" id="dg-next" aria-label="Позже" disabled={!data.next}
            onClick={() => data.next && open({ kind, date: data.next })}>→</button>
          <CopyButton text={data.markdown} />
        </>
      )}
    </div>
  );
  if (error) return <><header className="phead"><h1>Сводка</h1></header>{bar}<p className="banner" role="alert">{error}</p></>;
  if (!data) return <div className="skel" style={{ height: 320, marginTop: 44 }} aria-busy="true" aria-label="Загрузка" />;

  return (
    <>
      <header className="phead rise">
        <p className="crumbs">Сводка</p>
        <h1 id="dg-title">{data.title}</h1>
        {data.text ? <p className="lede" id="dg-text">{data.text}</p> : (
          <p className="lede">{words(data.records, RECORDS)} в базе за это время{data.topics.length > 0 && ". Ниже — что из них сдвинуло дела"}.</p>
        )}
      </header>
      {bar}

      {data.soon.length > 0 && (
        <div className="section rise">
          <div className="sec-head"><h2>Скоро</h2></div>
          <div className="card glass" id="dg-soon">
            {data.soon.map((s) => (
              <div className="item" key={s.id}>
                <div>
                  <p>{s.text}</p>
                  <div className="meta">
                    <span className={`pill ${s.late ? "bad" : ""}`.trim()}>{s.late ? "просрочено, " : ""}{dm(s.due)}</span>
                    <a className="topic" href={topicHref(s.topic)}>{s.topic}</a>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="section rise">
        <div className="sec-head"><h2>По проектам</h2></div>
        {data.topics.length === 0 ? <p className="empty">{data.records ? "Новых фактов за это время нет." : "Записей за это время нет."}</p> : (
          <div className="dg-grid" id="dg-topics">
            {data.topics.map((t) => (
              <section className="card glass" key={t.name} data-topic={t.name}>
                <div className="card-head">
                  <h3><a href={topicHref(t.name)}>{t.name}</a></h3>
                  {t.records > 0 && <span className="hint">{words(t.records, RECORDS)}</span>}
                </div>
                {t.items.map((i) => <Row key={`${i.kind}-${i.id}`} item={i} />)}
                {t.more > 0 && <a className="more" href={topicHref(t.name)}>Ещё {t.more} — на странице темы</a>}
              </section>
            ))}
          </div>
        )}
        {data.topics_more > 0 && <p className="empty">И ещё {data.topics_more} {plural(data.topics_more, ["тема", "темы", "тем"])} по мелочи.</p>}
      </div>

      {(data.stale > 0 || data.conflicts.length > 0) && (
        <div className="section rise">
          <div className="sec-head"><h2>Ждёт твоего решения</h2></div>
          <div className="card glass" id="dg-decide">
            {data.conflicts.map((c) => (
              <div className="item" key={c.id}><div><p>{c.text}</p><div className="meta">
                <a className="topic" href={topicHref(c.topic)}>{c.topic}</a><span>{c.note}</span>
              </div></div></div>
            ))}
            {data.stale > 0 && (
              <div className="item"><div><p>
                {words(data.stale, ["пункт", "пункта", "пунктов"])} без движения. <a href="#review">Разобрать старое</a>
              </p></div></div>
            )}
          </div>
        </div>
      )}
      <footer />
    </>
  );
}

// Плашка на «Сегодня»: вчерашний абзац «Главное», а без него — о чём сводка.
export function DigestTeaser({ version }: { version: string }) {
  const [data, setData] = useState<Digest | null>(null);
  useEffect(() => { api.digest("day", "").then(setData).catch(() => undefined); }, [version]);
  if (!data || data.topics.length === 0) return null;
  return (
    <a className="dg-teaser glass rise" id="dg-teaser" href="#digest">
      <b>{data.title}</b>
      <span>{data.text ?? `Сдвинулось: ${data.topics.slice(0, 3).map((t) => t.name).join(", ")}`}</span>
      <em>Вся сводка →</em>
    </a>
  );
}
