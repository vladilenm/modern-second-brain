// Ответ модели: абзацы, списки, жирный, код. Только текст — без HTML, картинок и внешних ссылок: в найденных записях
// бывает чужой текст, и ответ не должен ничего загружать или уводить наружу.
import type { ReactNode } from "react";
import type { AskSource } from "../api";
import { topicHref } from "../route";

type Cite = { sources: AskSource[]; open: (id: number) => void };

const find = (sources: AskSource[], mark: string, id: number) =>
  sources.findIndex((s) => s.id === id && s.kind === (mark === "№" ? "fact" : "record"));

function Ref({ n, source, open }: { n: number; source: AskSource; open: (id: number) => void }) {
  return source.kind === "fact"
    ? <a className="cite" href={topicHref(source.topic ?? "")} title={source.title}>{n}</a>
    : <button className="cite" type="button" title={source.title} onClick={() => open(source.id)}>{n}</button>;
}

// [id 5, №7] → номера источников; номер, которого в найденном не было, сервер в источники не включил — не показываем.
function inline(text: string, cite: Cite): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\s*\[[^[\]]*(?:id|№)\s*\d+[^[\]]*\])/g).map((part, i) => {
    if (/^\*\*.+\*\*$/.test(part)) return <strong key={i}>{inline(part.slice(2, -2), cite)}</strong>;
    if (/^`.+`$/.test(part)) return <code key={i}>{part.slice(1, -1)}</code>;
    if (!/^\s*\[.*(?:id|№)\s*\d+.*\]$/.test(part)) return part;
    const found = [...part.matchAll(/(id|№)\s*(\d+)/g)].map((m) => find(cite.sources, m[1], Number(m[2]))).filter((n) => n >= 0);
    return <span key={i} className="cites">{[...new Set(found)].map((n) => <Ref key={n} n={n + 1} source={cite.sources[n]} open={cite.open} />)}</span>;
  });
}

export function Answer({ text, sources, open }: { text: string } & Cite) {
  const cite = { sources, open };
  const out: ReactNode[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length;) {
    const line = lines[i];
    const key = i;
    if (/^\s*```/.test(line)) {
      const code: string[] = [];
      for (i++; i < lines.length && !/^\s*```/.test(lines[i]); i++) code.push(lines[i]);
      i++;
      out.push(<pre key={key}>{code.join("\n")}</pre>);
      continue;
    }
    const item = /^\s*(?:[-*•]|(\d+)[.)])\s+/;
    const first = item.exec(line);
    if (first) {
      const ordered = first[1] !== undefined;
      const items: string[] = [];
      for (; i < lines.length; i++) {
        const m = item.exec(lines[i]);
        if (m && (m[1] !== undefined) === ordered) items.push(lines[i].slice(m[0].length));
        else if (!m && lines[i].trim() && /^\s{2,}/.test(lines[i])) items[items.length - 1] += ` ${lines[i].trim()}`;
        else break;
      }
      const rows = items.map((t, n) => <li key={n}>{inline(t, cite)}</li>);
      out.push(ordered ? <ol key={key} start={Number(first[1])}>{rows}</ol> : <ul key={key}>{rows}</ul>);
      continue;
    }
    i++;
    const head = /^#{1,6}\s+(.*)$/.exec(line);
    if (head) { out.push(<h3 key={key}>{inline(head[1], cite)}</h3>); continue; }
    if (!line.trim()) continue;
    const para = [line];
    while (i < lines.length && lines[i].trim() && !item.test(lines[i]) && !/^\s*(```|#{1,6}\s)/.test(lines[i])) para.push(lines[i++]);
    out.push(<p key={key}>{para.map((t, n) => <span key={n}>{n > 0 && <br />}{inline(t, cite)}</span>)}</p>);
  }
  return <div className="answer">{out}</div>;
}

// Текст для копирования — без номеров источников.
export const plain = (text: string) => text.replace(/\s*\[[^[\]]*(?:id|№)\s*\d+[^[\]]*\]/g, "").replace(/\*\*/g, "");
