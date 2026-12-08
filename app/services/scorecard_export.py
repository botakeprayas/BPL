"""Scorecard as a PDF (reportlab) and as an image (Pillow, WhatsApp friendly). Both take the plain dict
built by app.services.scorecard.export_data(), so they never touch the database.

Fonts: the built-in PDF font and Pillow's default font cover English/Latin names. Names in Devanagari
(Marathi) need a font file: set PDF_FONT_PATH / IMAGE_FONT_PATH. Complex-script shaping is not done, so
write names in English letters for the cleanest result."""
from __future__ import annotations

import io
import re
import threading
from collections import OrderedDict
from datetime import datetime
from xml.sax.saxutils import escape

# ------------------------------------------------------------------ small helpers shared by both formats


def safe_filename(title: str, when: datetime | None, ext: str, suffix: str = "scorecard") -> str:
    """'BPL_Alpha_v_Bravo_2027-01-10_scorecard.pdf' - letters, digits and underscores only."""
    base = re.sub(r"[^A-Za-z0-9]+", "_", title).strip("_") or "match"
    day = when.strftime("%Y-%m-%d") if when else ""
    return "_".join(p for p in ("BPL", base, day, suffix) if p) + f".{ext}"


def _f1(x) -> str:
    return "-" if x is None else f"{x:.1f}"


def _f2(x) -> str:
    return "-" if x is None else f"{x:.2f}"


def _extras_text(ex: dict) -> str:
    bits = [f"wd {ex['wides']}", f"nb {ex['noballs']}", f"b {ex['byes']}", f"lb {ex['leg_byes']}"]
    if ex["penalty"]:
        bits.append(f"pen {ex['penalty']}")
    return f"Extras {ex['total']}  ({', '.join(bits)})"


def _total_text(c: dict) -> str:
    rr = f", RR {c['rr']:.2f}" if c["rr"] is not None else ""
    return f"Total {c['runs']}/{c['wickets']}  ({c['overs']} ov{rr})"


def _subtitle(data: dict) -> str:
    bits = [data.get("season"), data.get("stage") if data.get("stage") not in (None, "league") else None,
            data.get("venue"), data["when"].strftime("%d %b %Y") if data.get("when") else None]
    return "  |  ".join(str(b) for b in bits if b)


def _status_line(data: dict) -> str:
    if data.get("result"):
        return data["result"]
    return {"live": "Match in progress", "innings_break": "Innings break", "scheduled": "Not started yet",
            "toss": "Not started yet", "abandoned": "Match abandoned"}.get(data.get("status"), "")


def _top_bat(b: dict) -> str:
    return f"{b['name']}  {b['runs']}{'*' if b['not_out'] else ''} ({b['balls']})"


def _top_bowl(b: dict) -> str:
    return f"{b['name']}  {b['wickets']}/{b['runs']} ({b['overs']})"


# ================================================================== PDF
def render_pdf(data: dict, *, font_path: str | None = None, bold_font_path: str | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    regular, bold, unicode_ok = "Helvetica", "Helvetica-Bold", False
    if font_path:
        pdfmetrics.registerFont(TTFont("BPLFont", font_path))
        regular = bold = "BPLFont"
        unicode_ok = True
        if bold_font_path:
            pdfmetrics.registerFont(TTFont("BPLFont-Bold", bold_font_path))
            bold = "BPLFont-Bold"

    def t(text) -> str:  # text safe for the chosen font, and escaped for Paragraph markup
        s = str(text)
        if not unicode_ok:
            s = s.encode("latin-1", "replace").decode("latin-1")
        return escape(s)

    green, light, ink, muted = colors.HexColor("#0b5d3b"), colors.HexColor("#e7f3ec"), colors.HexColor("#10261c"), colors.HexColor("#51655a")
    st = lambda name, **kw: ParagraphStyle(name, fontName=kw.pop("font", regular), textColor=kw.pop("color", ink), **kw)  # noqa: E731
    title_s = st("title", font=bold, fontSize=19, leading=23)
    sub_s = st("sub", fontSize=9.5, leading=12, color=muted)
    result_s = st("result", font=bold, fontSize=13, leading=16, color=green, spaceBefore=4)
    line_s = st("line", fontSize=11, leading=14)
    h_s = st("h", font=bold, fontSize=12, leading=15, color=colors.white)
    cell = st("cell", fontSize=8.8, leading=10.5)
    cell_b = st("cellb", font=bold, fontSize=8.8, leading=10.5)
    small = st("small", fontSize=8.5, leading=11)
    note_s = st("note", fontSize=8.5, leading=11, color=colors.HexColor("#8a4b00"))

    W = A4[0] - 24 * mm
    story: list = [Paragraph(t(data["title"]), title_s)]
    if _subtitle(data):
        story.append(Paragraph(t(_subtitle(data)), sub_s))
    if _status_line(data):
        story.append(Paragraph(t(_status_line(data)), result_s))
    story.append(Spacer(1, 3 * mm))
    for l in data["lines"]:
        story.append(Paragraph(f"<b>{t(l['team'])}</b>  {l['runs']}/{l['wickets']}  ({l['overs']} ov)"
                               + (" - super over" if l["super"] else ""), line_s))
    meta = [m for m in (data.get("toss"), f"Player of the match: {data['pom']}" if data.get("pom") else None) if m]
    for m in meta:
        story.append(Paragraph(t(m), small))
    top = data.get("top") or {}
    if top.get("batters") or top.get("bowlers"):
        story.append(Spacer(1, 3 * mm))
        bats = [Paragraph(t(_top_bat(b)) + f" <font color='#51655a'>{t(b['team'])}</font>", small) for b in top["batters"]]
        bowls = [Paragraph(t(_top_bowl(b)) + f" <font color='#51655a'>{t(b['team'])}</font>", small) for b in top["bowlers"]]
        n = max(len(bats), len(bowls))
        rows = [[Paragraph("<b>Top batters</b>", small), Paragraph("<b>Top bowlers</b>", small)]]
        rows += [[bats[i] if i < len(bats) else "", bowls[i] if i < len(bowls) else ""] for i in range(n)]
        tt = Table(rows, colWidths=[W / 2, W / 2])
        tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), light), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 2)]))
        story.append(tt)

    cell_r = ParagraphStyle("cellr", parent=cell, alignment=2)

    def grid(head, body, widths, right_from):
        rows = [[Paragraph(f"<b>{h}</b>", cell_r if i >= right_from else cell) for i, h in enumerate(head)]] + body
        tbl = Table(rows, colWidths=[w * W for w in widths], repeatRows=1)
        style = [("BACKGROUND", (0, 0), (-1, 0), light), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9d6ce")),
                 ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                 ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5), ("FONTNAME", (right_from, 0), (-1, -1), regular),
                 ("FONTSIZE", (right_from, 0), (-1, -1), 8.8), ("ALIGN", (right_from, 0), (-1, -1), "RIGHT")]
        tbl.setStyle(TableStyle(style))
        return tbl

    for c in data["cards"]:
        head = Table([[Paragraph(t(c["title"]), h_s), Paragraph(f"{c['runs']}/{c['wickets']}  ({c['overs']} ov)", ParagraphStyle(
            "hr", parent=h_s, alignment=2))]], colWidths=[W * 0.62, W * 0.38])
        head.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), green), ("TOPPADDING", (0, 0), (-1, -1), 4),
                                  ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LEFTPADDING", (0, 0), (-1, -1), 6),
                                  ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
        bat = grid(["Batter", "Dismissal", "R", "B", "4s", "6s", "SR"],
                   [[Paragraph(t(b["name"]), cell_b), Paragraph(t(b["how"]), cell), str(b["runs"]), str(b["balls"]),
                     str(b["fours"]), str(b["sixes"]), _f1(b["sr"])] for b in c["batters"]],
                   [0.25, 0.33, 0.08, 0.08, 0.08, 0.08, 0.10], 2)
        bowl = grid([t(c["bowling_team"]) + " bowling", "O", "M", "R", "W", "Econ", "Wd", "Nb"],
                    [[Paragraph(t(b["name"]), cell_b), b["overs"], str(b["maidens"]), str(b["runs"]), str(b["wickets"]),
                      _f2(b["econ"]), str(b["wides"]), str(b["noballs"])] for b in c["bowlers"]],
                    [0.34, 0.1, 0.08, 0.09, 0.08, 0.11, 0.1, 0.1], 1)
        block = [Spacer(1, 5 * mm), head, bat, Spacer(1, 1.5 * mm), Paragraph(t(_extras_text(c["extras"])), small),
                 Paragraph(f"<b>{t(_total_text(c))}</b>", small)]
        if c.get("target"):
            block.append(Paragraph(f"Target {c['target']}", small))
        if c.get("revision"):
            block.append(Paragraph(t(c["revision"]), note_s))
        if c["did_not_bat"]:
            block.append(Paragraph("Did not bat: " + t(", ".join(c["did_not_bat"])), small))
        if c["fow"]:
            block.append(Paragraph("<b>Fall of wickets:</b> " + t(", ".join(c["fow"])), small))
        block += [Spacer(1, 2 * mm), bowl]
        if c["partnerships"]:
            ords = lambda n: f"{n}{'st' if n == 1 else 'nd' if n == 2 else 'rd' if n == 3 else 'th'}"  # noqa: E731
            txt = "; ".join(f"{ords(p['wicket_no'])} wkt {p['names']} {p['runs']}({p['balls']}){'*' if p['active'] else ''}"
                            for p in c["partnerships"])
            block += [Spacer(1, 1.5 * mm), Paragraph("<b>Partnerships:</b> " + t(txt), small)]
        story.append(KeepTogether(block[:5]))
        story.extend(block[5:])

    stamp = data["generated_at"].strftime("%d %b %Y %H:%M")

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(regular, 7.5)
        canvas.setFillColor(muted)
        canvas.drawString(12 * mm, 8 * mm, f"BPL Box Cricket - generated {stamp}")
        canvas.drawRightString(A4[0] - 12 * mm, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm, bottomMargin=15 * mm,
                      title=f"{data['title']} - scorecard", author="BPL Box Cricket").build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# ================================================================== image
GREEN, GREEN_LIGHT, INK, MUTED = (11, 93, 59), (231, 243, 236), (16, 38, 28), (81, 101, 90)
RED, AMBER, WHITE, ZEBRA, LINE = (179, 38, 30), (245, 166, 35), (255, 255, 255), (247, 250, 248), (201, 214, 206)
_REGULAR = ("arial.ttf", "Arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/Library/Fonts/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf", "LiberationSans-Regular.ttf")
_BOLD = ("arialbd.ttf", "Arial Bold.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/Library/Fonts/Arial Bold.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "LiberationSans-Bold.ttf")


class _Fonts:
    def __init__(self, regular: str | None, bold: str | None):
        self.regular = ((regular,) if regular else ()) + _REGULAR
        self.bold = ((bold,) if bold else (regular,) if regular else ()) + _BOLD
        self.cache: dict = {}

    def get(self, size: int, bold: bool = False):
        from PIL import ImageFont
        key = (size, bold)
        if key not in self.cache:
            font = None
            for path in (self.bold if bold else self.regular):
                try:
                    font = ImageFont.truetype(path, size)
                    break
                except OSError:
                    continue
            if font is None:
                try:
                    font = ImageFont.load_default(size=size)  # Pillow 10.1+: a scalable built-in font
                except TypeError:
                    font = ImageFont.load_default()
            self.cache[key] = font
        return self.cache[key]


def _fit(d, text: str, font, max_w: float) -> str:
    if d.textlength(text, font=font) <= max_w:
        return text
    while text and d.textlength(text + "...", font=font) > max_w:
        text = text[:-1]
    return text + "..."


def _wrap(d, text: str, font, max_w: float) -> list[str]:
    lines, cur = [], ""
    for word in text.split(" "):
        trial = (cur + " " + word).strip()
        if cur and d.textlength(trial, font=font) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + ([cur] if cur else [])


def _png(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def render_png(data: dict, card: str = "full", *, font_path: str | None = None, bold_font_path: str | None = None) -> bytes:
    """card='full': a tall scorecard (1080 px wide). card='summary': a 1200x630 result card, which is also
    the size WhatsApp, Facebook and Telegram use for link previews."""
    from PIL import Image, ImageDraw

    fonts = _Fonts(font_path, bold_font_path)
    return _summary_png(data, fonts, Image, ImageDraw) if card == "summary" else _full_png(data, fonts, Image, ImageDraw)


def _summary_png(data, fonts, Image, ImageDraw) -> bytes:
    W, H = 1200, 630
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 150], fill=GREEN)
    d.text((48, 26), _fit(d, data["title"], fonts.get(54, True), W - 96), font=fonts.get(54, True), fill=WHITE)
    d.text((48, 100), _fit(d, _subtitle(data) or "BPL Box Cricket", fonts.get(26), W - 96), font=fonts.get(26), fill=(214, 236, 223))
    y = 172
    status = _status_line(data)
    if status:
        d.text((48, y), _fit(d, status, fonts.get(40, True), W - 96), font=fonts.get(40, True), fill=GREEN)
        y += 62
    size = 38 if len(data["lines"]) <= 2 else 30
    for l in data["lines"]:
        text = f"{l['team']}   {l['runs']}/{l['wickets']}   ({l['overs']} ov)" + ("  super over" if l["super"] else "")
        d.text((48, y), _fit(d, text, fonts.get(size, True), W - 96), font=fonts.get(size, True), fill=INK)
        y += size + 12
    top = data.get("top") or {}
    y = max(y + 14, 350)
    if top.get("batters") or top.get("bowlers"):
        half = (W - 96) // 2
        for col, (head, rows, fmt) in enumerate((("Top batters", top.get("batters", []), _top_bat),
                                                 ("Top bowlers", top.get("bowlers", []), _top_bowl))):
            x = 48 + col * (half + 0)
            d.text((x, y), head, font=fonts.get(26, True), fill=MUTED)
            for i, row in enumerate(rows[:3]):
                d.text((x, y + 40 + i * 40), _fit(d, fmt(row), fonts.get(30), half - 24), font=fonts.get(30), fill=INK)
    foot = "Player of the match: " + data["pom"] if data.get("pom") else ""
    if foot:
        d.text((48, H - 92), _fit(d, foot, fonts.get(30, True), W - 96), font=fonts.get(30, True), fill=RED)
    d.rectangle([0, H - 44, W, H], fill=GREEN_LIGHT)
    d.text((48, H - 38), "BPL Box Cricket", font=fonts.get(24, True), fill=GREEN)
    when = data["generated_at"].strftime("%d %b %Y %H:%M")
    d.text((W - 48 - d.textlength(when, font=fonts.get(22)), H - 36), when, font=fonts.get(22), fill=MUTED)
    return _png(img)


def _full_png(data, fonts, Image, ImageDraw) -> bytes:
    W, M = 1080, 30
    rows_est = sum(len(c["batters"]) + len(c["bowlers"]) for c in data["cards"])
    H = 520 + rows_est * 52 + len(data["cards"]) * (330 + 40 * 4)
    img = Image.new("RGB", (W, H), WHITE)
    d = ImageDraw.Draw(img)
    inner = W - 2 * M

    def table(y, widths, head, rows, right_from, size=25):
        row_h = 46
        d.rectangle([M, y, M + inner, y + row_h - 4], fill=GREEN_LIGHT)
        x = M
        for i, (w, h) in enumerate(zip(widths, head)):
            tx = x + w - 10 - d.textlength(h, font=fonts.get(size - 3, True)) if i >= right_from else x + 10
            d.text((tx, y + 7), h, font=fonts.get(size - 3, True), fill=GREEN)
            x += w
        y += row_h
        for r, row in enumerate(rows):
            if r % 2:
                d.rectangle([M, y, M + inner, y + row_h - 2], fill=ZEBRA)
            x = M
            for i, (w, cellv) in enumerate(zip(widths, row)):
                bold = i == 0
                font = fonts.get(size, bold)
                if i >= right_from:
                    d.text((x + w - 10 - d.textlength(str(cellv), font=font), y + 7), str(cellv), font=font, fill=INK)
                else:
                    color = INK if i == 0 else MUTED
                    d.text((x + 10, y + 7), _fit(d, str(cellv), font, w - 18), font=font, fill=color)
                x += w
            d.line([M, y + row_h - 2, M + inner, y + row_h - 2], fill=LINE, width=1)
            y += row_h
        return y

    # ---- header
    d.rectangle([0, 0, W, 170], fill=GREEN)
    d.text((M, 22), _fit(d, data["title"], fonts.get(48, True), inner), font=fonts.get(48, True), fill=WHITE)
    d.text((M, 88), _fit(d, _subtitle(data) or "BPL Box Cricket", fonts.get(24), inner), font=fonts.get(24), fill=(214, 236, 223))
    y = 190
    status = _status_line(data)
    if status:
        for line in _wrap(d, status, fonts.get(34, True), inner):
            d.text((M, y), line, font=fonts.get(34, True), fill=GREEN)
            y += 44
    for l in data["lines"]:
        text = f"{l['team']}   {l['runs']}/{l['wickets']}  ({l['overs']} ov)" + ("  super over" if l["super"] else "")
        d.text((M, y), _fit(d, text, fonts.get(32, True), inner), font=fonts.get(32, True), fill=INK)
        y += 42
    for line in [m for m in (data.get("toss"), f"Player of the match: {data['pom']}" if data.get("pom") else None) if m]:
        d.text((M, y), _fit(d, line, fonts.get(25), inner), font=fonts.get(25), fill=MUTED)
        y += 34
    y += 10
    # ---- innings
    for c in data["cards"]:
        d.rectangle([0, y, W, y + 58], fill=GREEN)
        d.text((M, y + 10), _fit(d, c["title"], fonts.get(30, True), inner - 260), font=fonts.get(30, True), fill=WHITE)
        right = f"{c['runs']}/{c['wickets']}  ({c['overs']} ov)"
        d.text((W - M - d.textlength(right, font=fonts.get(30, True)), y + 10), right, font=fonts.get(30, True), fill=WHITE)
        y += 66
        y = table(y, [270, 330, 80, 80, 70, 70, 120][:7], ["Batter", "Dismissal", "R", "B", "4s", "6s", "SR"],
                  [[b["name"], b["how"], b["runs"], b["balls"], b["fours"], b["sixes"], _f1(b["sr"])] for b in c["batters"]], 2)
        y += 8
        d.text((M + 10, y), _extras_text(c["extras"]), font=fonts.get(23), fill=INK)
        y += 32
        d.text((M + 10, y), _total_text(c), font=fonts.get(26, True), fill=INK)
        y += 40
        if c.get("revision"):
            d.text((M + 10, y), _fit(d, c["revision"], fonts.get(22), inner - 20), font=fonts.get(22), fill=(138, 75, 0))
            y += 30
        if c["did_not_bat"]:
            for line in _wrap(d, "Did not bat: " + ", ".join(c["did_not_bat"]), fonts.get(22), inner - 20):
                d.text((M + 10, y), line, font=fonts.get(22), fill=MUTED)
                y += 28
        if c["fow"]:
            for i, line in enumerate(_wrap(d, "Fall of wickets: " + ", ".join(c["fow"]), fonts.get(22), inner - 20)):
                d.text((M + 10, y), line, font=fonts.get(22), fill=INK)
                y += 28
        y += 8
        y = table(y, [320, 90, 80, 100, 80, 130, 110, 110], [c["bowling_team"] + " bowling", "O", "M", "R", "W", "Econ", "Wd", "Nb"],
                  [[b["name"], b["overs"], b["maidens"], b["runs"], b["wickets"], _f2(b["econ"]), b["wides"], b["noballs"]]
                   for b in c["bowlers"]], 1)
        y += 24
    d.text((M, y), f"BPL Box Cricket  |  generated {data['generated_at'].strftime('%d %b %Y %H:%M')}", font=fonts.get(22), fill=MUTED)
    y += 50
    return _png(img.crop((0, 0, W, min(y, H))))


# ================================================================== a small cache for generated files
class ExportCache:
    """Remembers the last few generated files so 50 phones asking for the final scorecard cost one render."""

    def __init__(self, max_items: int = 32):
        self.max_items, self._items, self._lock = max_items, OrderedDict(), threading.Lock()

    def get(self, key):
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
        return None

    def put(self, key, value: bytes) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


export_cache = ExportCache()