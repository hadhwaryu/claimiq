"""Render the canonical technical Markdown with print-friendly diagrams."""

from html import escape
from pathlib import Path
from xml.sax.saxutils import quoteattr

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

DOCS = Path(__file__).resolve().parents[1] / "docs"
INK = colors.HexColor("#162B38")
ACCENT = colors.HexColor("#176F65")
PALE = colors.HexColor("#E7F4F0")
DIAGRAMS = {
    "System architecture": ["Streamlit", "Temporal", "Activities", "AI / MCP / SQLite"],
    "Insurance data model": ["Policy and claims", "Documents", "Analysis", "Review and audit"],
    "OpenAI inference, tools and evidence": ["Analysis activity", "Responses", "MCP tools", "Typed result"],
    "Retrieval and embeddings": ["Policy wording", "Vector store", "Scoped search", "Cited evidence"],
    "Temporal workflow and human review": ["Start workflow", "Save analysis", "Wait for review", "Record decision"],
    "Failure recovery and observability": ["Activity", "Commit", "Retry after loss", "Reuse result"],
}


def diagram(labels):
    drawing = Drawing(468, 63)
    for index, label in enumerate(labels):
        left = 120 * index
        drawing.add(Rect(left, 14, 106, 36, rx=5, ry=5, fillColor=PALE, strokeColor=ACCENT))
        drawing.add(String(left + 53, 28, label, fontName="Helvetica-Bold",
                           fontSize=8.5, fillColor=INK, textAnchor="middle"))
        if index < len(labels) - 1:
            for x1, y1, x2, y2 in ((107, 32, 118, 32), (114, 35, 118, 32), (114, 29, 118, 32)):
                drawing.add(Line(left + x1, y1, left + x2, y2, strokeColor=ACCENT))
    return drawing


def page(canvas, document):
    width, height = document.pagesize
    canvas.setStrokeColor(ACCENT)
    canvas.line(54, height - 52, width - 54, height - 52)
    canvas.setFillColor(ACCENT)
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(54, height - 43, "CLAIMIQ   /   ENGINEERING REFERENCE")
    canvas.setFillColor(INK)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(54, 37, "SYNTHETIC — ENGINEERING DEMONSTRATION ONLY")
    canvas.drawRightString(width - 54, 37, f"{document.page:02d}")


def main():
    styles = getSampleStyleSheet()
    body = ParagraphStyle("ClaimIQBody", parent=styles["BodyText"], textColor=INK,
                          fontSize=11, leading=17, spaceAfter=11)
    title = ParagraphStyle("ClaimIQTitle", parent=styles["Heading1"], textColor=INK,
                           fontSize=30, leading=35, spaceAfter=15)
    section = ParagraphStyle("ClaimIQSection", parent=styles["Heading2"], textColor=ACCENT,
                             fontSize=19, leading=24, spaceAfter=16)
    source = (DOCS / "technical.md").read_text()
    blocks = source.strip().split("\n## ")
    story = [Paragraph(escape(blocks[0].removeprefix("# ").strip()), title),
             Paragraph("Enterprise AI &amp; Durable Claims Intelligence", body), Spacer(1, 17)]
    for index, block in enumerate(blocks[1:]):
        if index:
            story.append(PageBreak())
        heading, content = block.split("\n", 1)
        story.append(Paragraph(escape(heading), section))
        for item in content.strip().split("\n\n"):
            if item.startswith("```mermaid"):
                story.append(diagram(DIAGRAMS[heading]))
            elif item.startswith("- "):
                for line in item.splitlines():
                    label, url = line[2:].split(" — ", 1)
                    story.append(Paragraph(f"<link href={quoteattr(url)} color='#176F65'>{escape(label)}</link>", body))
            else:
                story.append(Paragraph(escape(item), body))
    file = DOCS / "claimiq-technical.pdf"
    SimpleDocTemplate(str(file), title="ClaimIQ technical reference", author="ClaimIQ",
                      leftMargin=54, rightMargin=54, topMargin=75, bottomMargin=61).build(
        story, onFirstPage=page, onLaterPages=page,
    )
    print(file)


if __name__ == "__main__":
    main()
