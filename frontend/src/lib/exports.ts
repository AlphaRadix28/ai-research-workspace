import type { Citation, SlideItemData, TableRowData } from "./types";

function triggerDownload(filename: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function exportMarkdown(filename: string, markdown: string) {
  triggerDownload(filename, markdown, "text/markdown;charset=utf-8");
}

function escapeCsvCell(value: string): string {
  const safe = value.replace(/\r?\n/g, " ");
  if (/[",]/.test(safe)) {
    return `"${safe.replace(/"/g, '""')}"`;
  }
  return safe;
}

export function buildCsvString(columns: string[], rows: TableRowData[]): string {
  const header = columns.map(escapeCsvCell).join(",");
  const lines = rows.map((row) =>
    columns.map((_, idx) => escapeCsvCell(row.cells[idx] ?? "")).join(","),
  );
  return `${[header, ...lines].join("\n")}\n`;
}

export function exportTableCsv(filename: string, columns: string[], rows: TableRowData[]) {
  triggerDownload(filename, buildCsvString(columns, rows), "text/csv;charset=utf-8");
}

function sanitizeBibtexKey(raw: string): string {
  return raw.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 32) || "source";
}

function escapeBibtexVal(raw: string): string {
  return raw.replace(/[{}]/g, "").replace(/\s+/g, " ").trim();
}

export function citationsToBibtex(citations: Citation[]): string {
  const seenUrls = new Set<string>();
  const entries: string[] = [];

  citations.forEach((cit, idx) => {
    const cleanUrl = (cit.url ?? "").trim();
    const dedupe = `${cit.source_type}:${cit.title}:${cleanUrl}`;
    if (seenUrls.has(dedupe)) return;
    seenUrls.add(dedupe);

    const key = `${sanitizeBibtexKey(cit.title)}_${idx + 1}`;
    const arxivMatch = cleanUrl.match(/arxiv\.org\/(?:abs|pdf)\/([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)/i);
    if (arxivMatch || cit.source_type === "arxiv") {
      const eprint = arxivMatch?.[1] ?? cit.sid.toLowerCase();
      entries.push(
        [
          `@article{${key},`,
          `  title = {${escapeBibtexVal(cit.title)}},`,
          `  eprint = {${eprint}},`,
          `  archivePrefix = {arXiv},`,
          cleanUrl ? `  url = {${cleanUrl}},` : null,
          `}`,
        ]
          .filter(Boolean)
          .join("\n"),
      );
    } else if (cleanUrl) {
      entries.push(
        [
          `@misc{${key},`,
          `  title = {${escapeBibtexVal(cit.title)}},`,
          `  howpublished = {\\url{${cleanUrl}}},`,
          `  note = {${cit.source_type}},`,
          `}`,
        ].join("\n"),
      );
    } else {
      entries.push(
        [
          `@misc{${key},`,
          `  title = {${escapeBibtexVal(cit.title)}},`,
          `  note = {Workspace ${cit.source_type}},`,
          `}`,
        ].join("\n"),
      );
    }
  });

  return `${entries.join("\n\n")}\n`;
}

export function exportCitationsBibtex(filename: string, citations: Citation[]) {
  triggerDownload(filename, citationsToBibtex(citations), "application/x-bibtex;charset=utf-8");
}

export async function exportSlidesPptx(
  filename: string,
  deckTitle: string,
  slides: SlideItemData[],
): Promise<void> {
  const { default: PptxGenJS } = await import("pptxgenjs");
  const pptx = new PptxGenJS();
  pptx.layout = "LAYOUT_WIDE";
  pptx.title = deckTitle;

  slides.forEach((slideItem, idx) => {
    const slide = pptx.addSlide();
    slide.background = { color: "141413" };

    slide.addText(`${idx + 1} / ${slides.length}`, {
      x: 11.4,
      y: 0.35,
      w: 1.4,
      h: 0.3,
      fontSize: 10,
      color: "9C998F",
      align: "right",
    });

    slide.addText(slideItem.title, {
      x: 0.7,
      y: 0.45,
      w: 10.6,
      h: 0.75,
      fontSize: 24,
      bold: true,
      color: "ECEBE6",
    });

    const bulletLines = slideItem.bullets.map((b) => ({
      text: b,
      options: { bullet: true, color: "C8C5BC", fontSize: 15, breakLine: true },
    }));
    slide.addText(bulletLines, {
      x: 0.85,
      y: 1.45,
      w: 11.6,
      h: 4.8,
      valign: "top",
    });

    if (slideItem.citations.length > 0) {
      slide.addText(`Sources: ${slideItem.citations.map((s) => `[${s}]`).join(" ")}`, {
        x: 0.7,
        y: 6.75,
        w: 11.8,
        h: 0.35,
        fontSize: 11,
        color: "D97757",
      });
    }

    if (slideItem.notes) {
      slide.addNotes(slideItem.notes);
    }
  });

  await pptx.writeFile({ fileName: filename });
}
