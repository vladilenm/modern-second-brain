// Шаг 1 «Модель для пересказов»: SimpleClaw по умолчанию, ключ — в связку ключей, проверка списком моделей.
import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { api, type Check, type SetupModel } from "../api";
import { CheckResult, SavedSecret, SetupStep, type StepMark } from "./SetupParts";

export const SIMPLECLAW = "https://simple-claw.ru/v1";
const DEFAULT_MODEL = "gpt-6-luna";
const OWN = "own"; // «Свой адрес»: OpenAI-совместимый API

// Модель выбрана, и ключ есть там, где провайдер без него не работает.
export function modelReady(model: SetupModel): boolean {
  const current = model.providers.find((p) => p.base_url === model.base_url);
  return model.configured && (model.has_key || !current?.requires_key);
}

// mark считает страница: ключ сохранён, но проверка не прошла — шаг ещё не готов.
// pending — «сохранить введённый, но не проверенный ключ»: «Готово» вызывает его, чтобы ключ не потерялся.
export function ModelStep({ model, mark, onSaved, pending }: {
  model: SetupModel; mark: StepMark; onSaved: (model: SetupModel, check: Check) => void;
  pending: MutableRefObject<(() => Promise<Check>) | null>;
}) {
  const builtins = model.providers.filter((p) => !p.custom);
  const startsBuiltin = builtins.some((p) => p.base_url === model.base_url);
  const [choice, setChoice] = useState(startsBuiltin ? model.base_url : OWN);
  const [ownUrl, setOwnUrl] = useState(startsBuiltin ? "" : model.base_url);
  const [name, setName] = useState(model.model);
  const [key, setKey] = useState("");
  const [replace, setReplace] = useState(false);
  const [check, setCheck] = useState<Check | null>(null);
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(""); // модель, которую сейчас сохраняем из списка
  // Список моделей помнит свой адрес: у другого провайдера он не показывается.
  const [models, setModels] = useState<{ url: string; ids: string[] }>({ url: "", ids: [] });
  const latest = useRef(0); // ответ на устаревший запрос (ключ уже заменили) список не меняет
  // Экран открыт с уже сохранённой моделью: список — отдельным запросом, чтобы настройка не ждала сеть.
  const saved = modelReady(model);
  useEffect(() => {
    if (!saved) return;
    const mine = ++latest.current;
    api.setupModels().then((r) => {
      if (mine === latest.current) setModels({ url: model.base_url, ids: r.models });
    }).catch(() => undefined);
    return () => { if (mine === latest.current) latest.current++; };
  }, [saved, model.base_url]);

  const url = choice === OWN ? ownUrl.trim() : choice;
  const provider = model.providers.find((p) => p.base_url === url);
  const requiresKey = provider?.requires_key ?? false;
  const hasKey = provider?.has_key ?? false;
  const showInput = !hasKey || replace;
  const simple = url === SIMPLECLAW;
  const known = models.url === url ? models.ids : [];

  const pick = (value: string) => {
    setChoice(value);
    const next = model.providers.find((p) => p.base_url === value);
    setName(next?.model || (value === SIMPLECLAW ? DEFAULT_MODEL : ""));
    setKey("");
    setReplace(false);
    setCheck(null);
  };
  const save = async (): Promise<Check> => {
    setBusy(true);
    setCheck(null);
    latest.current++;
    try {
      const secret = key.trim();
      const result = await api.setupModel({ base_url: url, model: name.trim(), ...(secret ? { api_key: secret } : {}) });
      setCheck(result.check);
      setModels({ url: result.model.base_url, ids: result.models });
      setKey("");
      setReplace(false);
      onSaved(result.model, result.check);
      return result.check;
    } catch (e) {
      const failed = { ok: false, text: (e as Error).message };
      setCheck(failed);
      return failed;
    } finally {
      setBusy(false);
    }
  };
  const canSave = !busy && !!url && !!name.trim() && (!requiresKey || hasKey || !!key.trim());
  // Смена модели у SimpleClaw сохраняется сразу: ключ уже в связке ключей.
  const pickModel = async (next: string) => {
    if (busy) return;
    setPicking(next);
    setBusy(true);
    latest.current++;
    try {
      const result = await api.setupModel({ base_url: url, model: next });
      setCheck(result.check);
      setName(next);
      if (result.models.length) setModels({ url: result.model.base_url, ids: result.models });
      onSaved(result.model, result.check);
    } catch (e) {
      setCheck({ ok: false, text: (e as Error).message });
    } finally {
      setPicking("");
      setBusy(false);
    }
  };
  useEffect(() => { pending.current = key.trim() ? save : null; });
  // Рекомендуемая — первой; сохранённая остаётся в списке, даже если провайдер её больше не отдаёт.
  const options = [...new Set([DEFAULT_MODEL, model.model, ...known].filter(Boolean))];

  return (
    <SetupStep n={1} id="s-model" title="Модель для пересказов" mark={mark}
      lead="Модель пересказывает записи: название, суть, ключевые слова. Без неё поиск идёт по сырому тексту, а граф — без связей.">
      {simple && (
        <div className="su-provider">
          <b>SimpleClaw</b><span>доступ к моделям за рубли и без VPN</span><span className="hint">модель {name || "—"}</span>
        </div>
      )}
      <div className="su-field">
        <label htmlFor="mkey">Ключ API {provider?.name ?? "провайдера"}{requiresKey ? "" : " · необязательно"}</label>
        <div className="su-row">
          {showInput ? (
            <input id="mkey" className="su-inp mono grow" type="password" autoComplete="off" value={key}
              placeholder={simple ? "sk-…" : ""} onChange={(e) => setKey(e.target.value)} />
          ) : (
            <SavedSecret text="ключ сохранён в связке ключей" onReplace={() => setReplace(true)} />
          )}
          <button className="btn" id="mcheck" type="button" disabled={!canSave} onClick={() => { void save(); }}>
            {busy ? "Проверяю…" : "Проверить"}
          </button>
        </div>
        {simple && (
          <small><a className="su-link" href="https://simple-claw.ru" target="_blank" rel="noreferrer">Где взять ключ</a></small>
        )}
      </div>
      {simple && hasKey && model.base_url === url && known.length > 0 && (
        <div className="su-field">
          <label htmlFor="mpick">Модель</label>
          <select id="mpick" className="su-inp" value={picking || model.model} aria-busy={busy} onChange={(e) => { void pickModel(e.target.value); }}>
            {options.map((id) => (
              <option key={id} value={id}>{id === DEFAULT_MODEL ? `${id} — рекомендуем` : id}</option>
            ))}
          </select>
        </div>
      )}
      <CheckResult check={check} />
      <div className="su-privacy">
        <span aria-hidden="true">ⓘ</span>
        {simple ? (
          <div>
            Текст записей — твоя переписка, письма, разговоры с ИИ — уходит на пересказ в SimpleClaw, а оттуда внешним
            поставщикам моделей.
            <details>
              <summary>Что именно и куда</summary>
              <ul>
                <li>Отправляется только текст записи и просьба пересказать; база остаётся на этом компьютере.</li>
                <li>Запросы SimpleClaw идут через сервер в Эстонии к поставщикам моделей.</li>
                <li>Без модели поиск работает по сырому тексту — этот шаг можно пропустить.</li>
              </ul>
            </details>
          </div>
        ) : (
          <div>Текст записей уходит на пересказ провайдеру {provider?.name ?? "по этому адресу"}; база остаётся на этом компьютере.</div>
        )}
      </div>
      <details className="su-more" open={!simple}>
        <summary>Другой провайдер</summary>
        <div className="seg su-seg" role="group" aria-label="Провайдер">
          {builtins.map((p) => (
            <button key={p.base_url} type="button" aria-pressed={choice === p.base_url} onClick={() => pick(p.base_url)}>{p.name}</button>
          ))}
          <button type="button" aria-pressed={choice === OWN} onClick={() => pick(OWN)}>Свой адрес</button>
        </div>
        {choice === OWN && (
          <div className="su-field">
            <label htmlFor="murl">Адрес API</label>
            <input id="murl" className="su-inp mono" value={ownUrl} placeholder="http://localhost:1234/v1"
              onChange={(e) => setOwnUrl(e.target.value)} />
          </div>
        )}
        <div className="su-field">
          <label htmlFor="mname">Модель</label>
          <input id="mname" className="su-inp mono" value={name} list="mmodels" onChange={(e) => setName(e.target.value)} />
          <datalist id="mmodels">{known.map((id) => <option key={id} value={id} />)}</datalist>
        </div>
      </details>
    </SetupStep>
  );
}
