// «Настройка»: первый запуск (пять шагов и «Готово — забрать данные») и «Настройки» потом (сохраняется сразу).
// Спека: docs/superpowers/specs/2026-12-03-setup-in-panel-design.md, макет data/mockups/setup-v1.html.
import { useCallback, useEffect, useRef, useState } from "react";
import { Switch } from "glisse";
import { api, type Check, type SetupMcp, type SetupSource, type SetupState } from "../api";
import type { ToastState } from "../components/Toast";
import { CheckCard } from "../components/CheckCard";
import { McpStep } from "../components/McpStep";
import { ModelStep, modelReady } from "../components/ModelStep";
import { CheckResult, SetupStep, showStep, type StepMark } from "../components/SetupParts";
import { SourcesStep, ready } from "../components/SourcesStep";
import { plural } from "../format";

export function SetupPage({ notify, onStep, onDone }: {
  notify: (toast: ToastState) => void; onStep: (step: number) => void; onDone: () => void;
}) {
  const [state, setState] = useState<SetupState | null>(null);
  const [error, setError] = useState("");
  const [on, setOn] = useState<Record<string, boolean>>({});
  const [auto, setAuto] = useState(true);
  const [autoCheck, setAutoCheck] = useState<Check | null>(null);
  const [owner, setOwner] = useState("");
  const [modelCheck, setModelCheck] = useState<Check | null>(null);
  const [finishing, setFinishing] = useState(false);
  const pendingKey = useRef<(() => Promise<Check>) | null>(null);

  const load = useCallback(() => {
    setError("");
    api.setup().then((s) => {
      setState(s);
      setOn(Object.fromEntries(s.sources.map((x) => [x.source, x.enabled])));
      setAuto(s.needed ? true : s.autostart.on); // на первом запуске автозапуск предложен включённым
      setOwner(s.knowledge.owner);
    }).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => { load(); }, [load]);
  const updateMcp = useCallback((mcp: SetupMcp) => setState((cur) => cur && { ...cur, mcp }), []);

  const first = state?.needed ?? false;
  const count = state ? state.sources.filter((s) => on[s.source] && ready(s)).length : 0;
  const modelOk = !!state && modelReady(state.model) && modelCheck?.ok !== false;
  const marks: StepMark[] = state ? [
    modelOk ? "done" : "need",
    count > 0 ? "done" : "need",
    "opt",
    auto ? "done" : "skip",
    state.knowledge.enabled ? "done" : "opt",
  ] : [];
  const step = marks.indexOf("need") + 1;
  useEffect(() => { onStep(step); }, [step, onStep]);

  if (!state) {
    return (
      <div className="setup">
        {error ? (
          <div className="su-error glass" role="alert">
            <p>Сервер панели не отвечает: {error}</p>
            <button className="btn" type="button" onClick={load}>Повторить</button>
          </div>
        ) : <p className="hint">Загружаю настройки…</p>}
      </div>
    );
  }

  const saveSource = (source: SetupSource) => {
    setState((cur) => cur && { ...cur, sources: cur.sources.map((s) => (s.source === source.source ? source : s)) });
    setOn((prev) => ({ ...prev, [source.source]: source.enabled }));
  };
  const toggleAuto = async (next: boolean) => {
    setAuto(next);
    setAutoCheck(null);
    if (first) return; // на первом запуске — по «Готово»
    try {
      const result = await api.setupAutostart(next);
      setState((cur) => cur && { ...cur, autostart: { on: result.on, status: result.status } });
      setAuto(result.on);
    } catch (e) {
      setAuto(!next);
      setAutoCheck({ ok: false, text: (e as Error).message });
    }
  };
  const saveKnowledge = (enabled: boolean, name: string) => {
    api.setupKnowledge({ enabled, owner: name })
      .then((knowledge) => setState((s) => (s ? { ...s, knowledge } : s)))
      .catch((e: Error) => notify({ text: e.message }));
  };
  const finish = async () => {
    setFinishing(true);
    // Ключ вставлен, но «Проверить» не нажато: сохраняем сами. Не подошёл — показываем причину; повторное «Готово» пройдёт.
    const key = await pendingKey.current?.();
    if (key && !key.ok) {
      notify({ text: "Ключ модели не прошёл проверку. Исправь его или нажми «Готово» ещё раз — продолжим без пересказов." });
      showStep("s-model");
      setFinishing(false);
      return;
    }
    try {
      const result = await api.setupFinish({
        sources: Object.fromEntries(state.sources.map((s) => [s.source, !!on[s.source] && ready(s)])),
        autostart: auto,
      });
      notify({ text: result.autostart ? `Автозапуск не включился: ${result.autostart}` : result.message });
      onDone();
    } catch (e) {
      notify({ text: (e as Error).message });
      setFinishing(false);
    }
  };

  return (
    <div className="setup">
      <header className="phead rise">
        <p className="crumbs">{first ? "Первый запуск" : "Настройки"}</p>
        <h1>{first ? "Настроим второй мозг" : "Настройки"}</h1>
        <p className="lede">
          {first
            ? "Пять шагов, каждый можно пропустить и вернуться позже. Ключи и пароли вводятся только здесь: страница открыта на твоём компьютере, секреты сразу уходят в связку ключей macOS — в файлы и чаты они не попадают."
            : "Изменения сохраняются сразу. Секреты хранятся в связке ключей macOS и сюда не возвращаются — их можно только заменить."}
        </p>
      </header>

      {!first && <CheckCard />}

      <div className="su-steps">
        <ModelStep model={state.model} mark={marks[0]} pending={pendingKey} onSaved={(model, check) => {
          setState((cur) => cur && { ...cur, model });
          setModelCheck(check);
        }} />
        <SourcesStep sources={state.sources} on={on} first={first} onSaved={saveSource}
          onToggle={(name, next) => setOn((prev) => ({ ...prev, [name]: next }))} />

        <McpStep mcp={state.mcp} onUpdate={updateMcp} />

        <SetupStep n={4} id="s-auto" title="Автозапуск" mark={marks[3]}>
          <label className="su-row su-switch">
            <Switch aria-label="Автозапуск" checked={auto} onCheckedChange={(next) => { void toggleAuto(next); }} />
            <span>Синхронизировать каждые 15 минут в фоне</span>
          </label>
          <p className="hint su-note" id="autostate">
            {first ? "Включится, когда нажмёшь «Готово». Работает, пока Mac не спит; панель открывать не нужно." : state.autostart.status}
          </p>
          <CheckResult check={autoCheck} />
        </SetupStep>

        <SetupStep n={5} id="s-know" title={<>Слой знаний <span className="pill soft">бета</span></>} mark={marks[4]}
          lead="Модель вытаскивает из записей факты — решения, задачи, договорённости — и сводит их по темам. Из них строятся «Проекты» и темы на графе, а нейронки узнают, что верно сейчас.">
          <label className="su-row su-switch">
            <Switch aria-label="Слой знаний" checked={state.knowledge.enabled}
              onCheckedChange={(next) => saveKnowledge(next, owner)} />
            <span>Включить слой знаний</span>
          </label>
          <div className="su-field su-indent">
            <label htmlFor="owner">Как тебя зовут в записях</label>
            <input id="owner" className="su-inp" value={owner} disabled={!state.knowledge.enabled} placeholder="Например, Иван Петров"
              onChange={(e) => setOwner(e.target.value)}
              onBlur={() => { if (owner !== state.knowledge.owner) saveKnowledge(true, owner); }} />
            <small>Факты о тебе пойдут в тему «я», а не в тему-человека.</small>
          </div>
          <div className="su-warn su-indent">
            Бета: одна тема иногда дробится на несколько, а факты могут устаревать. Пересказ фактов расходует ключ модели
            примерно вдвое больше.
          </div>
        </SetupStep>
      </div>

      {first && (
        <div className="su-finish">
          <div className="in glass">
            <div className="sum">
              {count > 0 ? (
                <>
                  <b>{count} {plural(count, ["источник", "источника", "источников"])}</b>
                  {" · "}{modelOk ? "модель готова" : "без модели"}
                  {" · "}{auto ? "автозапуск включится" : "без автозапуска"}
                  <span className="long"><br />Первый прогон почты и GitHub за 2 года долгий — пользоваться панелью можно сразу.</span>
                </>
              ) : "Включи хотя бы один источник, чтобы забрать данные."}
            </div>
            <button className="btn primary" type="button" id="finish" disabled={!count || finishing} onClick={finish}>
              {finishing ? "Забираю…" : "Готово — забрать данные"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
