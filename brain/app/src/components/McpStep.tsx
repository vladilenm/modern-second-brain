// Шаг 3 «Подключить к нейронкам»: команды и строка «кто уже подключён». Состояние опрашивается, пока экран
// открыт: человек выполняет команду в соседнем окне и видит, как строка меняется.
import { useEffect, useState } from "react";
import { api, type McpClient, type SetupMcp } from "../api";
import { dm, hm } from "../format";
import { CopyButton, SetupStep } from "./SetupParts";

const TABS = [["claude_code", "Claude Code"], ["codex", "Codex"], ["claude_desktop", "Claude Desktop"]] as const;
type Tab = (typeof TABS)[number][0];
const POLL_MS = 15000;

const when = (iso: string) => `${dm(iso)}, ${hm(iso)}`;
export function clientLine(c: McpClient): string {
  return c.last_call_at
    ? `${c.title} подключён · последний запрос ${when(c.last_call_at)}`
    : `${c.title} подключён ${when(c.connected_at)} · запросов ещё не было`;
}

export function McpStep({ mcp, onUpdate }: { mcp: SetupMcp; onUpdate: (mcp: SetupMcp) => void }) {
  const [tab, setTab] = useState<Tab>("claude_code");
  useEffect(() => {
    const timer = setInterval(() => { api.setupMcp().then(onUpdate).catch(() => undefined); }, POLL_MS);
    return () => clearInterval(timer);
  }, [onUpdate]);

  return (
    <SetupStep n={3} id="s-mcp" title="Подключить к нейронкам" mark={mcp.clients.length ? "done" : "opt"}
      lead="Чтобы Claude и Codex искали по твоей истории и знали, что верно сейчас. Скопируй команду в терминал или настройки программы и перезапусти её.">
      <ul className="su-clients" id="mcpclients">
        {mcp.clients.length ? mcp.clients.map((c) => (
          <li key={c.name}><span className="dot" />{clientLine(c)}</li>
        )) : (
          <li><span className="dot off" />Пока никто не подключался. Выполни команду и перезапусти программу.</li>
        )}
      </ul>
      <div className="seg su-seg" role="group" aria-label="Программа">
        {TABS.map(([id, label]) => (
          <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>
      <div className="su-code" id="mcpcode"><pre>{mcp[tab]}</pre><CopyButton text={mcp[tab]} /></div>
      <p className="hint su-note">
        {tab === "claude_desktop"
          ? "Вставь в ~/Library/Application Support/Claude/claude_desktop_config.json и перезапусти Claude Desktop."
          : "Выполни в терминале и перезапусти программу: инструменты читаются при запуске."}
      </p>
    </SetupStep>
  );
}
