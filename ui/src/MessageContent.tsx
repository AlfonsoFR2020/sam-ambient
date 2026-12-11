import type { ReactNode } from "react";

const INLINE_MARKUP = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*)/g;

function inline(text: string): ReactNode[] {
  let offset = 0;
  return text.split(INLINE_MARKUP).map((part) => {
    const start = offset;
    offset += part.length;
    if (part.startsWith("`") && part.endsWith("`"))
      return <code key={start}>{part.slice(1, -1)}</code>;
    if (part.startsWith("**") && part.endsWith("**"))
      return <strong key={`${start}:${part}`}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("*") && part.endsWith("*"))
      return <em key={`${start}:${part}`}>{part.slice(1, -1)}</em>;
    return part;
  });
}

const tableCells = (line: string): string[] => {
  const text = line.trim();
  if (!text.includes("|")) return [];
  return text
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((cell) => cell.trim());
};

/** A deliberately small, escaped subset for ordinary model prose. */
export function MessageContent({ text }: { text: string }) {
  const lines = text.split(/\r?\n/);
  const blocks: ReactNode[] = [];
  let index = 0;
  while (index < lines.length) {
    if (!lines[index].trim()) {
      index += 1;
      continue;
    }
    if (/^\s*```[\w+-]*\s*$/.test(lines[index])) {
      const start = index++;
      const code: string[] = [];
      while (index < lines.length && !/^\s*```\s*$/.test(lines[index])) code.push(lines[index++]);
      if (index < lines.length) index += 1;
      blocks.push(
        // biome-ignore lint/a11y/noNoninteractiveTabindex: Code can scroll horizontally using the keyboard.
        <section key={start} className="transcript__code" aria-label="Code block" tabIndex={0}>
          <pre>
            <code>{code.join("\n")}</code>
          </pre>
        </section>,
      );
      continue;
    }
    const heading = /^\s{0,3}#{1,6}[ \t]+(.+)$/.exec(lines[index]);
    if (heading) {
      blocks.push(<h3 key={index++}>{inline(heading[1])}</h3>);
      continue;
    }
    const cells = tableCells(lines[index]);
    const separator = tableCells(lines[index + 1] ?? "");
    if (
      cells.length > 1 &&
      cells.length === separator.length &&
      separator.every((cell) => /^:?-{3,}:?$/.test(cell))
    ) {
      const start = index;
      index += 2;
      const alignment = separator.map((cell) =>
        cell.endsWith(":") ? (cell.startsWith(":") ? "center" : "right") : undefined,
      );
      const body: ReactNode[] = [];
      while (index < lines.length) {
        const row = tableCells(lines[index]);
        if (row.length !== cells.length) break;
        body.push(
          <tr key={index++}>
            {row.map((cell, col) => (
              <td key={`${col}:${cell}`} data-align={alignment[col]}>
                {inline(cell)}
              </td>
            ))}
          </tr>,
        );
      }
      blocks.push(
        // biome-ignore lint/a11y/noNoninteractiveTabindex: Wide tables can scroll using the keyboard.
        <section key={start} className="transcript__table" aria-label="Table" tabIndex={0}>
          <table>
            <thead>
              <tr>
                {cells.map((cell, col) => (
                  <th scope="col" key={`${col}:${cell}`} data-align={alignment[col]}>
                    {inline(cell)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>{body}</tbody>
          </table>
        </section>,
      );
      continue;
    }
    const list = /^\s*(?:([-*])|(\d+)\.)\s+(.+)$/.exec(lines[index]);
    if (list) {
      const start = index;
      const ordered = Boolean(list[2]);
      const startNumber = Number(list[2]);
      const listStart =
        ordered && startNumber <= 2_147_483_647 && startNumber !== 1 ? startNumber : undefined;
      const items: ReactNode[] = [];
      while (index < lines.length) {
        const match = /^\s*(?:([-*])|(\d+)\.)\s+(.+)$/.exec(lines[index]);
        if (!match || Boolean(match[2]) !== ordered) break;
        items.push(<li key={`${index}:${match[3]}`}>{inline(match[3])}</li>);
        index += 1;
      }
      blocks.push(
        ordered ? (
          <ol key={`list:${start}`} start={listStart}>
            {items}
          </ol>
        ) : (
          <ul key={`list:${start}`}>{items}</ul>
        ),
      );
      continue;
    }
    const paragraph: string[] = [];
    const start = index;
    while (index < lines.length && lines[index].trim()) {
      if (paragraph.length && /^\s*(?:[-*]|\d+\.|#{1,6})\s+|^\s*```[\w+-]*\s*$/.test(lines[index]))
        break;
      if (
        paragraph.length &&
        tableCells(lines[index]).length > 1 &&
        tableCells(lines[index + 1] ?? "").every((cell) => /^:?-{3,}:?$/.test(cell)) &&
        tableCells(lines[index + 1] ?? "").length > 1
      )
        break;
      paragraph.push(lines[index].trim());
      index += 1;
    }
    blocks.push(<p key={`paragraph:${start}`}>{inline(paragraph.join(" "))}</p>);
  }
  return <div className="transcript__content">{blocks}</div>;
}
