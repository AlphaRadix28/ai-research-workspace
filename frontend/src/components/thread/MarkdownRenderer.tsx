import { useEffect, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import type { Citation } from "@/lib/types";
import { formatLocatorLabel } from "./CitationDrawer";

interface MarkdownRendererProps {
  content: string;
  citations: Citation[];
  onSelectCitation: (citation: Citation) => void;
}

type ShikiWebHighlighter = Awaited<
  ReturnType<(typeof import("shiki/bundle/web"))["createHighlighter"]>
>;

let highlighterPromise: Promise<ShikiWebHighlighter> | null = null;
const loadedLangs = new Set<string>(["text", "plaintext"]);

async function getHighlighterForLang(lang: string): Promise<ShikiWebHighlighter | null> {
  try {
    const shiki = await import("shiki/bundle/web");
    if (!highlighterPromise) {
      highlighterPromise = shiki.createHighlighter({
        themes: ["github-dark-default"],
        langs: ["javascript", "typescript", "python", "json", "bash", "markdown"],
      });
      for (const base of ["javascript", "typescript", "python", "json", "bash", "markdown"]) {
        loadedLangs.add(base);
      }
    }
    const hl = await highlighterPromise;
    const normalized = lang.toLowerCase().trim();
    if (normalized && !loadedLangs.has(normalized)) {
      if (normalized in shiki.bundledLanguages) {
        await hl.loadLanguage(normalized as keyof typeof shiki.bundledLanguages);
        loadedLangs.add(normalized);
      } else {
        return hl;
      }
    }
    return hl;
  } catch {
    return null;
  }
}

interface HighlightedCodeBlockProps {
  language: string;
  code: string;
}

function HighlightedCodeBlock({ language, code }: HighlightedCodeBlockProps) {
  const [lines, setLines] = useState<Array<Array<{ content: string; color?: string }>> | null>(
    null,
  );

  useEffect(() => {
    let active = true;
    const targetLang = language || "text";
    void getHighlighterForLang(targetLang).then((hl) => {
      if (!active || !hl) return;
      const effectiveLang = loadedLangs.has(targetLang.toLowerCase())
        ? targetLang.toLowerCase()
        : "text";
      try {
        const res = hl.codeToTokens(code, {
          lang: effectiveLang as Parameters<typeof hl.codeToTokens>[1]["lang"],
          theme: "github-dark-default",
        });
        if (active) {
          setLines(
            res.tokens.map((line) =>
              line.map((tok) => ({ content: tok.content, color: tok.color })),
            ),
          );
        }
      } catch {
        // keep plain fallback
      }
    });
    return () => {
      active = false;
    };
  }, [language, code]);

  return (
    <div className="my-2.5 overflow-hidden rounded-xl border border-[#2f2e29] bg-[#141413]">
      <div className="flex items-center justify-between border-b border-[#2f2e29] px-3 py-1.5 font-mono text-[11px] text-[#9c998f]">
        <span>{language || "code"}</span>
      </div>
      <pre className="scroller overflow-x-auto p-3 text-xs leading-relaxed">
        <code>
          {lines
            ? lines.map((line, lineIdx) => (
                <div key={lineIdx}>
                  {line.length === 0 ? "\n" : null}
                  {line.map((tok, tokIdx) => (
                    <span
                      key={tokIdx}
                      style={tok.color ? { color: tok.color } : undefined}
                    >
                      {tok.content}
                    </span>
                  ))}
                </div>
              ))
            : code}
        </code>
      </pre>
    </div>
  );
}

function isAllowedHref(rawHref: string | undefined): string | null {
  if (!rawHref) return null;
  if (rawHref.startsWith("#cite-")) return rawHref;
  const trimmed = rawHref.trim();
  if (!/^(https?:\/\/|mailto:)/i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    if (
      parsed.protocol === "http:" ||
      parsed.protocol === "https:" ||
      parsed.protocol === "mailto:"
    ) {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

function transformCitationsToLinks(markdown: string): string {
  // Rewrite [S12] outside fenced code blocks and inline code spans into #cite-S12 links
  const parts = markdown.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  return parts
    .map((part, idx) => {
      if (idx % 2 === 1) {
        return part;
      }
      return part.replace(/\[S(\d+)\]/g, (_match, num: string) => `[S${num}](#cite-S${num})`);
    })
    .join("");
}

export function MarkdownRenderer({
  content,
  citations,
  onSelectCitation,
}: MarkdownRendererProps) {
  const citationMap = useMemo(() => {
    const map = new Map<string, Citation>();
    for (const cit of citations) {
      map.set(cit.sid, cit);
    }
    return map;
  }, [citations]);

  const preparedMarkdown = useMemo(() => transformCitationsToLinks(content), [content]);

  return (
    <div className="space-y-2 text-sm leading-relaxed text-[#ecebe6] break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          h1: ({ children }) => (
            <h1 className="mt-3 text-base font-semibold text-[#ecebe6]">{children}</h1>
          ),
          h2: ({ children }) => (
            <h2 className="mt-3 text-sm font-semibold text-[#ecebe6]">{children}</h2>
          ),
          h3: ({ children }) => (
            <h3 className="mt-2 text-sm font-medium text-[#ecebe6]">{children}</h3>
          ),
          p: ({ children }) => <p className="leading-relaxed">{children}</p>,
          ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
          ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
          li: ({ children }) => <li className="leading-relaxed">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-[#d97757]/60 pl-3 text-[#c8c5bc]">
              {children}
            </blockquote>
          ),
          table: ({ children }) => (
            <div className="scroller my-2 overflow-x-auto rounded-lg border border-[#2f2e29]">
              <table className="w-full border-collapse text-left text-xs">{children}</table>
            </div>
          ),
          th: ({ children }) => (
            <th className="border-b border-[#2f2e29] bg-[#282723] px-3 py-1.5 font-medium text-[#ecebe6]">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-b border-[#2f2e29]/60 px-3 py-1.5 text-[#c8c5bc]">
              {children}
            </td>
          ),
          pre: ({ children }) => <>{children}</>,
          code: ({ className, children }) => {
            const match = /language-([\w-]+)/.exec(className || "");
            const raw = String(children).replace(/\n$/, "");
            if (match || raw.includes("\n")) {
              return <HighlightedCodeBlock language={match?.[1] ?? "text"} code={raw} />;
            }
            return (
              <code className="rounded bg-[#282723] px-1.5 py-0.5 font-mono text-xs text-[#ecebe6]">
                {children}
              </code>
            );
          },
          a: ({ href, children }: { href?: string; children?: ReactNode }) => {
            if (href?.startsWith("#cite-")) {
              const sid = href.slice("#cite-".length);
              const target = citationMap.get(sid);
              // Hide unknown/unverified citation IDs from UI
              if (!target) {
                return null;
              }
              return (
                <button
                  type="button"
                  onClick={() => onSelectCitation(target)}
                  title={`${target.title} · ${formatLocatorLabel(target.locator)}`}
                  className="mx-0.5 inline-flex items-center rounded border border-[#d97757]/40 bg-[#d97757]/15 px-1.5 py-0.5 align-baseline font-mono text-[11px] font-medium text-[#d97757] transition-colors hover:bg-[#d97757]/25"
                >
                  {sid}
                </button>
              );
            }

            const safe = isAllowedHref(href);
            if (!safe) {
              return <span className="text-[#9c998f]">{children}</span>;
            }
            return (
              <a
                href={safe}
                target="_blank"
                rel="noopener noreferrer"
                className="text-[#d97757] underline decoration-[#d97757]/50 underline-offset-2 hover:text-[#e3886a]"
              >
                {children}
              </a>
            );
          },
        }}
      >
        {preparedMarkdown}
      </ReactMarkdown>
    </div>
  );
}
