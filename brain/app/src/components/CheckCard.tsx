// «Всё ли работает»: одна кнопка проверяет ключ, источники, синхронизацию, подключение и версию.
// Те же пункты отдаёт команда brain check (brain/check.py).
import { useState } from "react";
import { api, type CheckItem, type CheckReport } from "../api";
import { CopyButton } from "./SetupParts";

const DOT: Record<CheckItem["state"], string> = { ok: "dot", warn: "dot warn", fail: "dot err", off: "dot off" };

function summary(report: CheckReport): string {
  if (!report.ok) return "Есть что починить";
  return report.items.some((i) => i.state === "warn") ? "Работает, но есть на что посмотреть" : "Всё работает";
}

export function CheckCard() {
  const [report, setReport] = useState<CheckReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async () => {
    setBusy(true);
    setError("");
    try {
      setReport(await api.check());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const toStep = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });

  return (
    <section className="su-check glass" id="s-check">
      <div className="su-check-head">
        <div>
          <h2>Всё ли работает</h2>
          <p className="hint">{report ? summary(report) : "Ключ модели, источники, синхронизация, подключение к нейронкам и версия."}</p>
        </div>
        <button className="btn" type="button" id="checkall" disabled={busy} onClick={run}>
          {busy ? "Проверяю…" : "Проверить всё"}
        </button>
      </div>
      {error && <p className="su-res bad" role="alert">✕ {error}</p>}
      {report && (
        <ul className="su-check-list" id="checklist">
          {report.items.map((item) => (
            <li key={item.key} data-state={item.state}>
              <span className={DOT[item.state]} />
              <div>
                <b>{item.title}</b> <span>{item.text}</span>
                {item.fix && (
                  <div className="su-fix">
                    <span>{item.fix.text}</span>
                    {item.fix.step && (
                      <button className="btn sm" type="button" onClick={() => toStep(item.fix!.step!)}>К шагу</button>
                    )}
                    {item.fix.command && (
                      <span className="su-cmd"><code>{item.fix.command}</code><CopyButton text={item.fix.command} /></span>
                    )}
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
