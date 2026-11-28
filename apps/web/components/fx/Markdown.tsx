/**
 * A deliberately small Markdown renderer for the weekly FX brief.
 *
 * Builds React elements rather than HTML strings, so nothing in a brief —
 * which quotes web pages a scheduled job searched — can inject markup. Covers
 * what the brief uses: headings, paragraphs, bullet and numbered lists,
 * blockquotes, rules, **bold**, `code` and [links](https://…). Anything else
 * shows as plain text.
 */

import { Fragment, type ReactNode } from 'react';

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\))/g;

function inline(text: string, keyBase: string): ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    const key = `${keyBase}-${i}`;
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return <strong key={key} className="font-semibold">{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return <code key={key} className="px-1 rounded bg-gray-100 dark:bg-gray-700 text-[0.9em]">{part.slice(1, -1)}</code>;
    }
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
    if (link) {
      const href = link[2];
      if (/^https?:\/\//.test(href)) {
        return (
          <a key={key} href={href} target="_blank" rel="noopener noreferrer"
             className="text-blue-600 dark:text-blue-400 hover:underline">{link[1]}</a>
        );
      }
      return <Fragment key={key}>{link[1]}</Fragment>;
    }
    return <Fragment key={key}>{part}</Fragment>;
  });
}

type Block =
  | { kind: 'h'; level: number; text: string }
  | { kind: 'p'; text: string }
  | { kind: 'ul' | 'ol'; items: string[] }
  | { kind: 'quote'; text: string }
  | { kind: 'hr' };

function parse(src: string): Block[] {
  const blocks: Block[] = [];
  let para: string[] = [];
  const flush = () => {
    if (para.length) blocks.push({ kind: 'p', text: para.join(' ') });
    para = [];
  };
  for (const raw of src.replace(/\r\n/g, '\n').split('\n')) {
    const line = raw.trimEnd();
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    const ul = /^\s*[-*]\s+(.*)$/.exec(line);
    const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    const q = /^>\s?(.*)$/.exec(line);
    if (!line.trim()) {
      flush();
    } else if (/^(-{3,}|\*{3,})$/.test(line.trim())) {
      flush();
      blocks.push({ kind: 'hr' });
    } else if (h) {
      flush();
      blocks.push({ kind: 'h', level: h[1].length, text: h[2] });
    } else if (ul || ol) {
      flush();
      const kind = ul ? 'ul' : 'ol';
      const text = (ul ?? ol)![1];
      const last = blocks[blocks.length - 1];
      if (last && last.kind === kind) last.items.push(text);
      else blocks.push({ kind, items: [text] });
    } else if (q) {
      flush();
      const last = blocks[blocks.length - 1];
      if (last && last.kind === 'quote') last.text += ' ' + q[1];
      else blocks.push({ kind: 'quote', text: q[1] });
    } else {
      para.push(line.trim());
    }
  }
  flush();
  return blocks;
}

/**
 * Split a brief into its lead (everything before the first `## `) and its
 * `## ` sections, so each section can be a tab.
 */
export function splitSections(src: string): { lead: string; sections: { title: string; body: string }[] } {
  const lines = src.replace(/\r\n/g, '\n').split('\n');
  const sections: { title: string; body: string }[] = [];
  const lead: string[] = [];
  for (const line of lines) {
    const h = /^##\s+(.+?)\s*$/.exec(line);
    if (h) sections.push({ title: h[1], body: '' });
    else if (sections.length) sections[sections.length - 1].body += line + '\n';
    else lead.push(line);
  }
  return {
    lead: lead.join('\n').trim(),
    sections: sections.map((s) => ({ ...s, body: s.body.trim() })).filter((s) => s.body),
  };
}

const HEADING = ['', 'text-lg font-bold', 'text-base font-semibold', 'text-sm font-semibold', 'text-sm font-medium'];

export default function Markdown({ source }: { source: string }) {
  return (
    <div className="space-y-3 text-sm leading-relaxed text-gray-800 dark:text-gray-200">
      {parse(source).map((b, i) => {
        const key = `b${i}`;
        switch (b.kind) {
          case 'h':
            return <div key={key} className={`${HEADING[b.level]} dark:text-white pt-1`}>{inline(b.text, key)}</div>;
          case 'p':
            return <p key={key}>{inline(b.text, key)}</p>;
          case 'ul':
            return (
              <ul key={key} className="list-disc pl-5 space-y-1">
                {b.items.map((it, j) => <li key={j}>{inline(it, `${key}-${j}`)}</li>)}
              </ul>
            );
          case 'ol':
            return (
              <ol key={key} className="list-decimal pl-5 space-y-1">
                {b.items.map((it, j) => <li key={j}>{inline(it, `${key}-${j}`)}</li>)}
              </ol>
            );
          case 'quote':
            return (
              <blockquote key={key} className="border-l-4 border-gray-300 dark:border-gray-600 pl-3 text-gray-600 dark:text-gray-400">
                {inline(b.text, key)}
              </blockquote>
            );
          case 'hr':
            return <hr key={key} className="border-gray-200 dark:border-gray-700" />;
        }
      })}
    </div>
  );
}
