import { cn } from "@/lib/utils";
import { Fragment, type ReactNode } from "react";

const INLINE_TOKEN_RE =
  /(\*\*[^*\n]+\*\*|`[^`\n]+`|\*[^*\s][^*\n]*?\*)/g;

const TABLE_SEP_RE =
  /^\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/;

function splitTableCells(line: string): string[] {
  let clean = line.trim();
  if (clean.startsWith("|")) clean = clean.slice(1);
  if (clean.endsWith("|")) clean = clean.slice(0, -1);
  return clean.split("|").map((c) => c.trim());
}

function renderInline(text: string): ReactNode[] {
  const parts = text.split(INLINE_TOKEN_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-foreground">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={idx}
          className="rounded bg-secondary/80 px-1 py-0.5 font-mono text-[0.88em] text-foreground"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      return (
        <em key={idx} className="italic text-foreground/90">
          {part.slice(1, -1)}
        </em>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

export function MarkdownText({
  text,
  streaming = false,
  className,
}: {
  text: string;
  streaming?: boolean;
  className?: string;
}) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];

  let i = 0;
  let blockKey = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const trimmed = raw.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block
    if (trimmed.startsWith("```")) {
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push(
        <pre
          key={`b-${blockKey++}`}
          className="overflow-x-auto rounded-md border bg-secondary/50 p-2.5 font-mono text-xs leading-relaxed text-foreground"
        >
          <code>{codeLines.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    // Horizontal rule
    if (/^(?:---|\*\*\*|___)$/.test(trimmed)) {
      blocks.push(
        <hr key={`b-${blockKey++}`} className="my-2 border-border/70" />,
      );
      i += 1;
      continue;
    }

    // GFM Markdown table
    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      TABLE_SEP_RE.test(lines[i + 1].trim())
    ) {
      const headers = splitTableCells(trimmed);
      i += 2; // skip header + separator
      const rows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim().includes("|") &&
        !lines[i].trim().startsWith("```")
      ) {
        rows.push(splitTableCells(lines[i]));
        i += 1;
      }
      blocks.push(
        <div
          key={`b-${blockKey++}`}
          className="my-2 overflow-x-auto rounded-md border border-border/80 bg-background/60"
        >
          <table className="w-full border-collapse text-left text-xs leading-relaxed">
            <thead>
              <tr className="border-b border-border bg-secondary/50 text-foreground">
                {headers.map((h, hi) => (
                  <th
                    key={hi}
                    className="px-3 py-2 font-medium whitespace-nowrap"
                  >
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {rows.map((r, ri) => (
                <tr
                  key={ri}
                  className="transition-smooth hover:bg-secondary/30"
                >
                  {headers.map((_, ci) => (
                    <td
                      key={ci}
                      className="px-3 py-2 align-top text-foreground/90"
                    >
                      {renderInline(r[ci] ?? "")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const content = headingMatch[2];
      blocks.push(
        <div
          key={`b-${blockKey++}`}
          className={cn(
            "font-medium text-foreground",
            level <= 2 ? "mt-2 text-[14px]" : "mt-1.5 text-[13px]",
          )}
        >
          {renderInline(content)}
        </div>,
      );
      i += 1;
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={`b-${blockKey++}`}
          className="border-l-2 border-primary/60 pl-3 text-xs leading-relaxed text-muted-foreground"
        >
          {quoteLines.map((ql, qi) => (
            <div key={qi} className={qi > 0 ? "mt-1" : undefined}>
              {renderInline(ql)}
            </div>
          ))}
        </blockquote>,
      );
      continue;
    }

    // Unordered list
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*•]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul
          key={`b-${blockKey++}`}
          className="list-disc space-y-1 pl-4 text-[13px] leading-relaxed text-foreground/95"
        >
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    // Ordered list
    if (/^\d+[.)]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+[.)]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ol
          key={`b-${blockKey++}`}
          className="list-decimal space-y-1 pl-4 text-[13px] leading-relaxed text-foreground/95"
        >
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // Paragraph (merge consecutive plain lines)
    const paraLines: string[] = [trimmed];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !/^(?:```|#{1,4}\s+|>|[-*•]\s+|\d+[.)]\s+|---|\*\*\*|___)/.test(
        lines[i].trim(),
      )
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }

    blocks.push(
      <p
        key={`b-${blockKey++}`}
        className="text-[13px] leading-relaxed text-foreground/95"
      >
        {paraLines.map((pl, pi) => (
          <Fragment key={pi}>
            {pi > 0 && <br />}
            {renderInline(pl)}
          </Fragment>
        ))}
      </p>,
    );
  }

  return (
    <div className={cn("space-y-2 break-words", className)}>
      {blocks}
      {streaming && (
        <span className="ml-0.5 inline-block h-3.5 w-[2px] translate-y-0.5 bg-primary animate-stream-caret" />
      )}
    </div>
  );
}
