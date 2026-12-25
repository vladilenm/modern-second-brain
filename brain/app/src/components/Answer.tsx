// Ответ модели: абзацы, списки, жирный, код. Только текст — без HTML, картинок и внешних ссылок: в найденных записях
// бывает чужой текст, и ответ не должен ничего загружать или уводить наружу.
import type { ReactNode } from "react";
import type { AskSource } from "../api";
import { topicHref } from "../route";

type Cite = { sources: AskSource[]; open: (id: number) => void };

// [id 5], [№7, id 12], [id 5, 2026-12-20]: в скобках только номера; «[Договор №123 от 5 мая]» — обычный текст.
// То же правило на сервере: brain/ask.py, cited.
const CITE = /(\s*\[\s*(?:id|№)\s*\d[^[\]\n]*\])/gi;

function cited(group: string): { kind: AskSource["kind"]; id: number }[] | null {
  const inner = group.trim().slice(1, -1).replace(/\d{4}-\d\d-\d\d/g, "").replace(/продолжение/g, "");
  if (inner.replace(/(?:(?:id|№)\s*)?\d+/gi, "").replace(/[\s,;.и]/g, "")) return null;
  let kind: AskSource["kind"] = "record";
  return [...inner.matchAll(/(?:(id|№)\s*)?(\d+)/gi)].map((m) => {
    if (m[1]) kind = m[1] === "№" ? "fact" : "record";
    return { kind, id: Number(m[2]) };
  });
}

function Ref({ n, source, open }: { n: number; source: AskSource; open: (id: number) => void }) {
  return source.kind === "fact"
    ? <a className="cite" href={topicHref(source.topic ?? "")} title={source.title}>{n}</a>
    : <button className="cite" type="button" title={source.title} onClick={() => open(source.id)}>{n}</button>;
}

// Номер, которого в найденном не было, сервер в источники не включил — не показываем.
function inline(text: string, cite: Cite): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).flatMap((part, i): ReactNode[] => {
    if (/^\*\*.+\*\*$/.test(part)) return [<strong key={i}>{inline(part.slice(2, -2), cite)}</strong>];
    if (/^`.+`$/.test(part)) return [<code key={i}>{part.slice(1, -1)}</code>];
    return part.split(CITE).map((piece, k) => {
      const refs = /^\s*\[/.test(piece) ? cited(piece) : null;
      if (!refs) return piece;
      const found = refs.map((r) => cite.sources.findIndex((s) => s.id === r.id && s.kind === r.kind)).filter((n) => n >= 0);
      return <span key={`${i}-${k}`} className="cites">{[...new Set(found)].map((n) => <Ref key={n} n={n + 1} source={cite.sources[n]} open={cite.open} />)}</span>;
    });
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
export const plain = (text: string) => text.replace(CITE, (group) => (cited(group) ? "" : group)).replace(/\*\*/g, "");
