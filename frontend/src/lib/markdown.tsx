import { createElement, type ReactNode } from "react";

/**
 * Renderizador de markdown mínimo y **seguro**: construye nodos React y NUNCA
 * inyecta HTML (no usa `dangerouslySetInnerHTML`), así que no hay superficie de
 * XSS aunque el texto llegara sin redactar. Cubre lo que el informe del revisor
 * necesita —títulos, listas, párrafos, negrita y código en línea— y trata
 * cualquier otra cosa como texto plano. No admite HTML embebido a propósito.
 */
function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let index = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith("**")) {
      nodes.push(<strong key={`${keyPrefix}-b${index}`}>{token.slice(2, -2)}</strong>);
    } else {
      nodes.push(<code key={`${keyPrefix}-c${index}`}>{token.slice(1, -1)}</code>);
    }
    lastIndex = match.index + token.length;
    index += 1;
  }
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}

export function renderMarkdown(markdown: string): ReactNode[] {
  const lines = markdown.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let listItems: string[] = [];
  let paragraph: string[] = [];
  let key = 0;

  const flushList = () => {
    if (listItems.length > 0) {
      const items = listItems;
      const listKey = `ul${key++}`;
      blocks.push(
        <ul key={listKey}>
          {items.map((item, itemIndex) => (
            <li key={itemIndex}>{renderInline(item, `${listKey}-${itemIndex}`)}</li>
          ))}
        </ul>,
      );
      listItems = [];
    }
  };

  const flushParagraph = () => {
    if (paragraph.length > 0) {
      const paragraphKey = `p${key++}`;
      const text = paragraph.join(" ");
      blocks.push(<p key={paragraphKey}>{renderInline(text, paragraphKey)}</p>);
      paragraph = [];
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading) {
      flushList();
      flushParagraph();
      const level = heading[1].length;
      const tag = level <= 1 ? "h3" : level === 2 ? "h4" : "h5";
      const headingKey = `h${key++}`;
      blocks.push(createElement(tag, { key: headingKey }, renderInline(heading[2], headingKey)));
      continue;
    }

    const listItem = /^\s*[-*]\s+(.*)$/.exec(line);
    if (listItem) {
      flushParagraph();
      listItems.push(listItem[1]);
      continue;
    }

    if (line.trim() === "") {
      flushList();
      flushParagraph();
      continue;
    }

    flushList();
    paragraph.push(line.trim());
  }

  flushList();
  flushParagraph();
  return blocks;
}
