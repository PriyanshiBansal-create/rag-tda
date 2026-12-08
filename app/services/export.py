"""Exports: DOCX (university question-paper layout), Markdown, and Anki-compatible CSV."""
from __future__ import annotations

import csv
import io
import re

BLOOM_CODE = {"Remember": "L1", "Understand": "L2", "Apply": "L3", "Analyze": "L4", "Evaluate": "L5", "Create": "L6"}


def _plain(text: str) -> str:
    """Strip light Markdown/LaTeX delimiters for Word output."""
    text = re.sub(r"\$\$(.+?)\$\$", r"\1", text, flags=re.S)
    text = re.sub(r"\$(.+?)\$", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    return text


def _qlabel(q: dict) -> str:
    return f"{q['number']}{('(' + q['alt'] + ')') if q.get('alt') else ''}"


# ----------------------------------------------------------------- markdown

def exam_markdown(paper: dict, with_key: bool = False) -> str:
    c = paper["course"]
    out = [f"# {paper['exam_name']}", f"**{c.get('code', '')} {c.get('name', '')}**".strip(),
           f"Duration: {paper['duration']} · Maximum marks: {paper['total_marks']:g}", ""]
    if paper.get("instructions"):
        out += ["**Instructions:**"] + [f"{i}. {t}" for i, t in enumerate(paper["instructions"], 1)] + [""]
    for sec in paper["sections"]:
        out.append(f"## {sec['name']} — {sec.get('title', '')} ({sec['count']} × {sec['marks']:g} = {sec['count'] * sec['marks']:g} marks)")
        for q in sec["questions"]:
            if q.get("alt") == "b":
                out.append("\n**OR**\n")
            tags = " · ".join(x for x in [f"{q['marks']:g}M", q.get("co", ""), BLOOM_CODE.get(q["bloom"], "")] if x)
            out.append(f"**Q{_qlabel(q)}.** {q['text']}  _[{tags}]_")
            for p in q.get("sub_parts", []):
                out.append(f"   - ({p.get('label', '')}) {p['text']} _[{p['marks']:g}M]_")
            if with_key:
                out.append(f"\n> **Answer key:** {q.get('answer_key', '')}")
                for m in q.get("marking_scheme", []):
                    out.append(f"> - {m['point']} — {m['marks']:g}M")
                if q.get("citations"):
                    out.append("> Source: " + "; ".join(f"{s['filename']} {s['unit_label']} {s['pages']}" for s in q["citations"]))
            out.append("")
    return "\n".join(out)


def mcq_markdown(title: str, payload: dict) -> str:
    out = [f"# {title}", ""]
    letters = "ABCD"
    for i, q in enumerate(payload["questions"], 1):
        out.append(f"**{i}. {q['question']}**")
        out += [f"   {letters[j]}. {o}" for j, o in enumerate(q["options"])]
        out.append("")
    out += ["---", "## Answer key", ""]
    for i, q in enumerate(payload["questions"], 1):
        out.append(f"{i}. **{letters[q['answer_index']]}** — {q.get('explanation', '')}")
    return "\n".join(out)


# ----------------------------------------------------------------- docx

def exam_docx(paper: dict, with_key: bool = False) -> bytes:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(11)
    c = paper["course"]

    def centered(text: str, size: int = 12, bold: bool = True) -> None:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        r.bold, r.font.size = bold, Pt(size)

    centered(paper["exam_name"].upper() + (" — ANSWER KEY & MARKING SCHEME" if with_key else ""), 14)
    centered(f"{c.get('code', '')}  {c.get('name', '')}".strip(), 12)
    meta = doc.add_table(rows=1, cols=2)
    meta.rows[0].cells[0].text = f"Duration: {paper['duration']}"
    meta.rows[0].cells[1].text = f"Max. Marks: {paper['total_marks']:g}"
    meta.rows[0].cells[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if paper.get("instructions"):
        p = doc.add_paragraph()
        p.add_run("Instructions to candidates:").bold = True
        for i, t in enumerate(paper["instructions"], 1):
            doc.add_paragraph(f"{i}. {t}")

    for sec in paper["sections"]:
        h = doc.add_paragraph()
        h.alignment = WD_ALIGN_PARAGRAPH.CENTER
        h.add_run(f"{sec['name']}: {sec.get('title', '')}  ({sec['count']} × {sec['marks']:g} = "
                  f"{sec['count'] * sec['marks']:g} marks)").bold = True
        table = doc.add_table(rows=1, cols=5)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for cell, label in zip(table.rows[0].cells, ["Q.No", "Question", "Marks", "CO", "BL"]):
            cell.text = ""
            cell.paragraphs[0].add_run(label).bold = True
        for q in sec["questions"]:
            if q.get("alt") == "b":
                row = table.add_row().cells
                merged = row[0].merge(row[4])
                merged.text = "OR"
                merged.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            row = table.add_row().cells
            row[0].text = _qlabel(q)
            body = _plain(q["text"])
            for p in q.get("sub_parts", []):
                body += f"\n({p.get('label', '')}) {_plain(p['text'])} [{p['marks']:g}]"
            if with_key:
                body += "\n\nAnswer: " + _plain(q.get("answer_key", ""))
                for m in q.get("marking_scheme", []):
                    body += f"\n • {_plain(m['point'])} — {m['marks']:g}"
            row[1].text = body
            row[2].text = f"{q['marks']:g}"
            row[3].text = q.get("co", "")
            row[4].text = BLOOM_CODE.get(q["bloom"], "")
        doc.add_paragraph()
    doc.add_paragraph("BL: Bloom's taxonomy level (L1 Remember … L6 Create). CO: course outcome.").runs[0].italic = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def markdown_docx(title: str, markdown: str) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_heading(title, level=0)
    for line in markdown.splitlines():
        s = line.rstrip()
        if not s:
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            doc.add_heading(_plain(m.group(2)), level=min(len(m.group(1)), 3))
        elif re.match(r"^\s*[-*]\s+", s):
            doc.add_paragraph(_plain(re.sub(r"^\s*[-*]\s+", "", s)), style="List Bullet")
        elif re.match(r"^\s*\d+\.\s+", s):
            doc.add_paragraph(_plain(re.sub(r"^\s*\d+\.\s+", "", s)), style="List Number")
        else:
            doc.add_paragraph(_plain(s))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def flashcards_csv(cards: list[dict]) -> bytes:
    """Anki imports this directly (File → Import, fields: Front, Back, Tags)."""
    buf = io.StringIO()
    w = csv.writer(buf)
    for c in cards:
        w.writerow([c["front"], c["back"], (c.get("topic") or "").replace(" ", "_")])
    return buf.getvalue().encode("utf-8")
