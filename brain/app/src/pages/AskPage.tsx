// «Спросить»: разговор с моделью по своей базе. Ищет панель, модели уходит только найденное.
// Спека: docs/superpowers/specs/2026-12-25-ask-design.md.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type AskMessage, type AskState } from "../api";
import { Answer, plain } from "../components/Answer";
import { Confirm } from "../components/Dialog";
import { CopyButton } from "../components/SetupParts";
import type { ToastState } from "../components/Toast";
import { dm, message } from "../format";
import { go, toHash, topicHref } from "../route";

const EXAMPLES = ["На чём я остановился и что делать дальше?", "Что я решил за последнюю неделю и почему?",
  "Собери короткий статус по главному проекту для партнёра", "Какие обещания другим людям я ещё не выполнил?"];
const TOPIC_EXAMPLES = ["Введи меня в курс дела", "Что здесь уже решено, а что открыто?", "Напиши статус проекта для партнёра"];

type Draft = { question: string; text: string; step: string };

export function AskPage({ chat, topic, notify, openRecord }: {
  chat: number | null; topic: string; notify: (t: ToastState) => void; openRecord: (id: number) => void;
}) {
  const [state, setState] = useState<AskState | null>(null);
  const [models, setModels] = useState<string[]>([]);
  const [messages, setMessages] = useState<AskMessage[]>([]);
  const [about, setAbout] = useState(topic);
  const [text, setText] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<number | null>(null);
  const shown = useRef<number | null>(null);        // разговор, который уже на экране: после ответа адрес меняется, грузить нечего
  const abort = useRef<AbortController | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);

  const load = useCallback(() => api.ask().then(setState).catch((e) => setError(message(e))), []);
  useEffect(() => { void load(); }, [load]);
  const configured = state?.configured ?? false;
  useEffect(() => { if (configured) api.setupModels().then((r) => setModels(r.models)).catch(() => undefined); }, [configured]);

  useEffect(() => {
    if (chat !== null && chat === shown.current) return;
    abort.current?.abort(); // другой разговор: недописанный ответ останавливаем, сервер сохранит, что пришло
    abort.current = null;
    shown.current = chat;
    setMessages([]); setDraft(null); setError(null); setAbout(topic);
    if (chat === null) { field.current?.focus(); return; }
    api.askChat(chat).then((c) => { if (shown.current === chat) { setMessages(c.messages); setAbout(c.topic ?? ""); } })
      .catch((e) => { if (shown.current === chat) setError(message(e)); });
  }, [chat, topic]);
  useEffect(() => () => abort.current?.abort(), []);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [messages.length, draft?.question, draft?.step]);

  const send = async (question: string) => {
    if (!question.trim() || abort.current) return;
    const control = new AbortController();
    abort.current = control;
    const mine = () => abort.current === control;
    setText(""); setError(null); setDraft({ question, text: "", step: "Ищу в базе" });
    const fail = (reason: string) => { setDraft(null); setText(question); setError(reason); };
    try {
      let finished = false;
      await api.askStream({ text: question, ...(chat !== null ? { chat } : topic ? { topic } : {}) }, (event) => {
        if (!mine()) return;
        if (event.step) setDraft((d) => d && { ...d, step: event.step! });
        if (event.delta) setDraft((d) => d && { ...d, text: d.text + event.delta });
        if (event.reset) setDraft((d) => d && { ...d, text: "" });
        if (event.error) { finished = true; fail(event.error); }
        if (event.done) {
          finished = true;
          const done = event.done;
          setMessages((list) => [...list, { id: -done.message.id, role: "user", text: question }, done.message]);
          setDraft(null);
          shown.current = done.chat;
          if (chat === null) go(toHash({ page: "ask", chat: done.chat, topic: "" }));
        }
      }, control.signal);
      if (!finished && mine()) fail("Ответ оборвался. Попробуй ещё раз");
    } catch (e) {
      if (mine()) fail(message(e));
    }
    if (mine()) abort.current = null;
    void load();
  };
  // «Стоп»: что успело прийти, остаётся на экране; сервер сохраняет то же самое в разговор.
  const stop = () => {
    abort.current?.abort();
    abort.current = null;
    if (draft?.text) {
      setMessages((list) => [...list, { id: -Date.now(), role: "user", text: draft.question },
        { id: -Date.now() - 1, role: "assistant", text: draft.text, stopped: true }]);
    } else if (draft) setText(draft.question);
    setDraft(null);
    // Новый разговор сервер завёл сам — его номер узнаём из списка.
    setTimeout(() => void api.ask().then((s) => {
      setState(s);
      const saved = s.chats[0];
      if (chat === null && draft?.text && shown.current === null && !abort.current && saved) {
        go(toHash({ page: "ask", chat: saved.id, topic: "" }));
      }
    }).catch(() => undefined), 600);
  };
  const pickModel = (model: string) => {
    api.askModel(model).then(() => { setState((s) => s && { ...s, model }); notify({ text: `Отвечает ${model}` }); })
      .catch((e) => notify({ text: `Не получилось: ${message(e)}` }));
  };
  const remove = (id: number) => {
    setRemoving(null);
    api.askDelete(id).then(() => { if (id === chat) go("#ask"); return load(); })
      .catch((e) => notify({ text: `Не получилось: ${message(e)}` }));
  };

  if (!state) {
    return error ? <p className="banner" role="alert">{error}</p>
      : <div className="skel" style={{ height: 320, marginTop: 44 }} aria-busy="true" aria-label="Загрузка" />;
  }
  if (!state.configured && state.chats.length === 0) {
    return (
      <header className="phead rise">
        <h1>Спросить</h1>
        <p className="lede">Чтобы отвечать по твоей базе, нужна модель. <a href="#setup">Подключить в «Настройках»</a></p>
      </header>
    );
  }
  const options = models.includes(state.model) ? models : [state.model, ...models];
  const empty = messages.length === 0 && !draft;

  return (
    <div className="ask">
      <section className="ask-main">
        <header className="phead rise">
          {about && <p className="crumbs"><a href={topicHref(about)}>{about}</a> / Разговор</p>}
          <h1>Спросить</h1>
          {empty && <p className="lede">Ответ — по твоим записям и фактам, со ссылками, откуда что взято.</p>}
        </header>
        {empty && !error && state.configured && (
          <div className="ask-examples" id="ask-examples">
            {(about ? TOPIC_EXAMPLES : EXAMPLES).map((q) => <button key={q} type="button" className="btn" onClick={() => void send(q)}>{q}</button>)}
          </div>
        )}
        <div className="ask-log" id="ask-log">
          {messages.map((m) => m.role === "user" ? <p key={m.id} className="ask-q">{m.text}</p> : (
            <article key={m.id} className="ask-a">
              <Answer text={m.text} sources={m.sources ?? []} open={openRecord} />
              {m.stopped && <p className="hint">Ответ остановлен.</p>}
              {(m.sources?.length ?? 0) > 0 && (
                <ol className="ask-src">
                  {m.sources!.map((s) => (
                    <li key={`${s.kind}${s.id}`}>
                      {s.kind === "fact" ? <a href={topicHref(s.topic ?? "")}>{s.topic}: {s.title}</a>
                        : <button type="button" onClick={() => openRecord(s.id)}>{s.title}</button>}
                      <span>{dm(s.date)}</span>
                    </li>
                  ))}
                </ol>
              )}
              <CopyButton text={plain(m.text)} />
            </article>
          ))}
          {draft && (
            <>
              <p className="ask-q">{draft.question}</p>
              <article className="ask-a" aria-busy="true">
                {draft.text ? <Answer text={draft.text} sources={[]} open={openRecord} /> : <p className="ask-step" role="status">{draft.step}…</p>}
              </article>
            </>
          )}
        </div>
        {error && <p className="banner" role="alert">{error}</p>}
        {!state.configured && <p className="empty">Чтобы продолжить разговор, нужна модель: она подключается в «Настройках» своей базы.</p>}
        {state.configured && <form className="ask-form glass" onSubmit={(e) => { e.preventDefault(); void send(text); }}>
          <textarea id="ask-text" ref={field} rows={2} maxLength={4000} value={text} aria-label="Вопрос"
            placeholder={about ? `Спроси о «${about}»` : "Спроси о своих проектах, решениях, договорённостях"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(text); } }} />
          <div className="ask-bar">
            <select id="ask-model" aria-label="Модель" value={state.model} onChange={(e) => pickModel(e.target.value)}>
              {options.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
            {draft ? <button className="btn" type="button" id="ask-stop" onClick={stop}>Стоп</button>
              : <button className="btn primary" type="submit" id="ask-send" disabled={!text.trim()}>Спросить</button>}
          </div>
        </form>}
        {state.configured && <p className="hint ask-note">Вопрос и найденные записи уходят в {state.provider}. Из разговора в базе ничего не меняется.</p>}
        <div ref={end} />
      </section>
      <aside className="ask-chats" aria-label="Разговоры">
        <div className="sec-head"><h2>Разговоры</h2></div>
        <a className="btn sm" href="#ask" id="ask-new">Новый разговор</a>
        {state.chats.map((c) => (
          <div key={c.id} className="ask-chat" data-chat={c.id} aria-current={c.id === chat || undefined}>
            <a href={toHash({ page: "ask", chat: c.id, topic: "" })}>{c.title}<span>{c.topic ? `${c.topic} · ` : ""}{dm(c.updated_at)}</span></a>
            <button type="button" aria-label={`Удалить разговор «${c.title}»`} title="Удалить" onClick={() => setRemoving(c.id)}>×</button>
          </div>
        ))}
      </aside>
      {removing !== null && (
        <Confirm title="Удалить разговор?" text="Вернуть его не получится. Записи и факты базы останутся." ok="Удалить"
          onOk={() => remove(removing)} onClose={() => setRemoving(null)} />
      )}
    </div>
  );
}
