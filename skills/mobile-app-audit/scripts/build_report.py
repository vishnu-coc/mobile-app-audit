#!/usr/bin/env python3
"""Builds the PDF report from the ledger. Every number is computed here; nothing is typed in by hand.

  build_report.py [--run RUN] [--draft]      needs: pip install reportlab pillow

If 'audit.py validate' finds errors the report is only built with --draft, and every page then says DRAFT.
"""
import argparse, json, re, sys
from pathlib import Path
from xml.sax.saxutils import escape
sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import (CATEGORIES, OUT, scope_note, SEC, SEC_CATEGORIES, SEVS, RANK, OPEN_STATES, category_status, counts, decision,
                   open_bugs, problems, score, security_decision)
from export_fixes import done_when, export
from common import COMPILED, die, find_run, now, redact
try:
    from PIL import Image as PILImage
    from reportlab.graphics.shapes import Drawing, Rect, String, Line
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle as PS
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, Image, KeepTogether, NextPageTemplate, PageBreak,
                                    PageTemplate, Paragraph, Spacer, Table, TableStyle)
    from reportlab.platypus.tableofcontents import TableOfContents
except ImportError as e:
    die(f"{e}. Run: python -m pip install reportlab pillow   (PDF export is pending until then; the ledger is safe)")

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
pdfmetrics.registerFont(TTFont("R", str(FONTS / "SourceSans3_400Regular.ttf")))
pdfmetrics.registerFont(TTFont("B", str(FONTS / "SourceSans3_600SemiBold.ttf")))
pdfmetrics.registerFontFamily("R", normal="R", bold="B", italic="R", boldItalic="B")
GLYPHS = pdfmetrics.getFont("R").face.charToGlyph

INK, SOFT, LINE, WASH, ACCENT = (colors.HexColor(c) for c in ("#14202b", "#5b6875", "#dfe3e8", "#f5f7f9", "#0f4c5c"))
GOOD, WARN, SERIOUS, CRIT, GREY = (colors.HexColor(c) for c in ("#0aac23", "#fbb315", "#f18a59", "#dc3c3d", "#b4bcc5"))
STATUS_COL = {"PASS": GOOD, "FAIL": CRIT, "PARTIAL": WARN, "BLOCKED": SERIOUS, "NOT_TESTED": GREY, "NA": LINE,
              "PASS WITH WARNINGS": WARN, "NOT TESTED": GREY, "NOT APPLICABLE": LINE, "NOT_VERIFIED": GREY, "INFO": GREY}
SEV_COL = {"critical": CRIT, "high": SERIOUS, "medium": WARN, "low": colors.HexColor("#7d9bb5"), "informational": GREY}
LABEL = {"PASS": "Passed", "FAIL": "Failed", "PARTIAL": "Partial", "BLOCKED": "Blocked", "NOT_TESTED": "Not tested",
         "NA": "Not applicable", "NOT_VERIFIED": "Not verified"}
W = A4[0] - 36 * mm
base = PS("b", fontName="R", fontSize=9.6, leading=13.6, textColor=INK)
S = dict(body=base, small=PS("s", base, fontSize=8.4, leading=11.4), soft=PS("so", base, textColor=SOFT, fontSize=8.8, leading=12),
         cell=PS("c", base, fontSize=8.4, leading=11), head=PS("h", base, fontName="B", fontSize=8.4, leading=11, textColor=SOFT),
         h1=PS("h1", base, fontName="B", fontSize=17, leading=22, textColor=ACCENT, spaceBefore=4, spaceAfter=8),
         h2=PS("h2", base, fontName="B", fontSize=11.5, leading=15, spaceBefore=11, spaceAfter=5),
         code=PS("co", base, fontName="Courier", fontSize=7.6, leading=9.8), cap=PS("cap", base, fontSize=7.8, leading=10, textColor=SOFT),
         verdict=PS("v", base, fontName="B", fontSize=14, leading=18))
SWAP = {"\u2011": "-", "\u00a0": " ", "\t": "    ", "\u2713": "yes", "\u2717": "no", "\u2192": "->", "\u2265": ">=", "\u2264": "<="}


def T(v):
    """Redact, drop glyphs the font lacks, escape. All ledger text passes through here."""
    if isinstance(v, (list, tuple)):
        v = "\n".join(f"{i}. {x}" if len(v) > 1 else str(x) for i, x in enumerate(v, 1))
    s = redact(v)
    s = "".join(c if ord(c) in GLYPHS or c == "\n" else SWAP.get(c, "\u25a1" if 0x25a1 in GLYPHS else "?") for c in s)
    s = re.sub(r"\S{38,}", lambda m: re.sub(r"(.{34})", "\\1\u200b", m[0]) if 0x200b in GLYPHS else re.sub(r"([/_.\-:,&?=]|.{34})", "\\1 ", m[0]), s)
    return escape(s).replace("\n", "<br/>")


def CODE(v, n=40):
    out = []
    for line in redact(v).splitlines()[:n]:
        line = line.encode("latin-1", "replace").decode("latin-1")
        for i in range(0, max(1, len(line)), 108):
            out.append(Paragraph(escape(line[i:i + 108]).replace("  ", "&nbsp;&nbsp;") or "&nbsp;", S["code"]))
    return out


def ranges(ids):
    """CALL-01, CALL-02, CALL-03, CALL-07 -> CALL-01 to 03, CALL-07"""
    out, run = [], []
    for i in [*ids, None]:
        m = i and re.match(r"(.+)-(\d+)$", i)
        if run and m and m[1] == run[-1][0] and int(m[2]) == run[-1][1] + 1:
            run.append((m[1], int(m[2]), m[2]))
            continue
        if run:
            out.append(f"{run[0][0]}-{run[0][2]}" + ("" if len(run) == 1 else f"{' to ' if len(run) > 2 else ', ' + run[0][0] + '-'}{run[-1][2]}"))
        run = [(m[1], int(m[2]), m[2])] if m else []
    return ", ".join(out)


def P(v, st="body", raw=False):
    return Paragraph(v if raw else T(v), S[st])


def trunc(v, n):
    v = " ".join(v) if isinstance(v, list) else str(v or "")
    return v if len(v) <= n else v[:n - 1].rstrip() + "\u2026"


class Dot(Table):
    """A status: coloured square plus its word, so colour never carries the meaning alone."""
    def __init__(self, text, col, width):
        d = Drawing(7, 7)
        d.add(Rect(0, 0, 7, 7, rx=1.5, ry=1.5, fillColor=col, strokeColor=None))
        super().__init__([[d, P(text, "cell")]], colWidths=[10, width - 10])
        self.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                                  ("BOTTOMPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (0, 0), 3)]))


def grid(head, rows, widths, st="cell", empty="None recorded."):
    if not rows:
        return P(empty, "soft")
    tot = sum(widths)
    cw = [W * w / tot for w in widths]
    conv = lambda c, w: Dot(c[0], c[1], w - 10) if isinstance(c, tuple) else c if not isinstance(c, (str, int, float, type(None))) else P("" if c is None else c, st)
    t = Table([[P(h, "head") for h in head]] + [[conv(c, cw[i]) for i, c in enumerate(r)] for r in rows], colWidths=cw, repeatRows=1, splitInRow=1)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.9, SOFT), ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
                           ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def kv(pairs, w=(30, 70)):
    t = Table([[P(k, "head"), v if hasattr(v, "wrap") else P(v or "Not recorded", "small")] for k, v in pairs], colWidths=[W * w[0] / 100, W * w[1] / 100], splitInRow=1)
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                           ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]))
    return t


def bars(title, items, unit=""):
    """One horizontal bar per item, value written beside it. items = (label, value, colour)"""
    h, top = 19, 24
    d = Drawing(W, top + h * len(items) + 4)
    H = d.height
    d.add(String(0, H - 11, title, fontName="B", fontSize=10, fillColor=INK))
    mx, x0, room = max([v for _, v, _ in items] + [1]), 96, W - 96 - 60
    for i, (l, v, c) in enumerate(items):
        y = H - top - h * (i + 1) + 6
        d.add(String(0, y + 2, l, fontName="R", fontSize=8.8, fillColor=INK))
        if v:
            d.add(Rect(x0, y, max(2.5, room * v / mx), 10, rx=2, ry=2, fillColor=c, strokeColor=None))
        d.add(String(x0 + (max(2.5, room * v / mx) if v else 0) + 6, y + 1.5, f"{v}{unit}", fontName="B", fontSize=8.8, fillColor=INK))
    d.add(Line(x0, 2, x0, H - top + 2, strokeColor=GREY, strokeWidth=0.7))
    return d


def module_chart(L):
    order = ["PASS", "PARTIAL", "FAIL", "BLOCKED", "NOT_TESTED"]
    rows = []
    for m in L["modules"]:
        cs = [c for c in L["cases"] if c["module"] == m["key"] and c["status"] not in OUT]
        if cs:
            rows.append((m["name"], [sum(c["status"] == s for c in cs) for s in order], len(cs)))
    sec = [s for s in L["security"] if s["status"] != "NA"]
    if sec:
        n = lambda s: sum(x["status"] == s for x in sec)
        rows.append(("Security checks", [n("PASS"), 0, n("FAIL"), 0, n("NOT_VERIFIED")], len(sec)))
    h, top = 17, 40
    d = Drawing(W, top + h * len(rows) + 2)
    H = d.height
    d.add(String(0, H - 11, "Module-wise quality: share of applicable cases by result", fontName="B", fontSize=10, fillColor=INK))
    x = 0
    for s in order:
        d.add(Rect(x, H - 28, 8, 8, rx=1.5, ry=1.5, fillColor=STATUS_COL[s], strokeColor=None))
        d.add(String(x + 11, H - 27, LABEL[s], fontName="R", fontSize=8.4, fillColor=INK))
        x += 22 + pdfmetrics.stringWidth(LABEL[s], "R", 8.4)
    x0, room = 142, W - 142 - 74
    for i, (name, vals, tot) in enumerate(rows):
        y, x = H - top - h * (i + 1) + 5, x0
        d.add(String(0, y + 1.5, trunc(name, 32), fontName="R", fontSize=8.8, fillColor=INK))
        for s, v in zip(order, vals):
            if v:
                w = room * v / tot
                d.add(Rect(x, y, max(1, w - 1.5), 9.5, fillColor=STATUS_COL[s], strokeColor=None))
                x += w
        d.add(String(x0 + room + 8, y + 1.5, f"{vals[0]} of {tot} passed", fontName="R", fontSize=8.4, fillColor=INK))
    return d


class Doc(BaseDocTemplate):
    def __init__(self, path, meta):
        super().__init__(path, pagesize=A4, title=meta["title"], author="mobile-app-audit", subject="Production readiness audit",
                         leftMargin=18 * mm, rightMargin=18 * mm, topMargin=20 * mm, bottomMargin=18 * mm)
        self.meta = meta
        f = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="f", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([PageTemplate("cover", [f]), PageTemplate("main", [f])])

    def afterFlowable(self, fl):
        if isinstance(fl, Paragraph) and fl.style.name == "h1":
            key = f"s{self.seq.nextf('h')}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(fl.getPlainText(), key, 0, closed=True)
            self.notify("TOCEntry", (0, escape(fl.getPlainText()), self.page, key))


def numbered(meta):
    class C(canvas.Canvas):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.saved = []

        def showPage(self):
            self.saved.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            for st in self.saved:
                self.__dict__.update(st)
                if meta["draft"]:
                    self.saveState()
                    self.setFont("B", 9)
                    self.setFillColor(CRIT)
                    self.drawCentredString(A4[0] / 2, A4[1] - 9 * mm, "DRAFT - THE AUDIT RECORD IS INCOMPLETE - NOT FOR RELEASE DECISIONS")
                    self.restoreState()
                if self._pageNumber > 1:
                    self.setStrokeColor(LINE)
                    self.line(18 * mm, 13 * mm, A4[0] - 18 * mm, 13 * mm)
                    self.setFont("R", 8)
                    self.setFillColor(SOFT)
                    self.drawString(18 * mm, 8.5 * mm, meta["foot"])
                    self.drawRightString(A4[0] - 18 * mm, 8.5 * mm, f"Page {self._pageNumber} of {len(self.saved)}")
                super().showPage()
            super().save()
    return C


def picture(run, e, maxw, maxh):
    p = run / e["path"]
    if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        return None
    try:
        with PILImage.open(p) as im:
            w, h = im.size
            scale = min(maxw / w, maxh / h)
            # shrink to about 200 dpi so a report with many phone screenshots stays small enough to e-mail
            tw = int(min(w, w * scale / 72 * 200))
            out = run / ".thumbs" / (e["sha256"][:16] + f"-{tw}.jpg")
            if not out.is_file():
                out.parent.mkdir(exist_ok=True)
                im.convert("RGB").resize((max(1, tw), max(1, int(h * tw / w)))).save(out, quality=84)
        return Image(str(out), w * scale, h * scale)
    except (OSError, ValueError):
        return None


def gallery(run, items, per=4, maxh=78 * mm):
    cells = []
    for cap, e in items:
        im = picture(run, e, W / per - 8, maxh)
        if im:
            cells.append([im, P(cap, "cap")])
    out = []
    for i in range(0, len(cells), per):
        row = cells[i:i + per]
        t = Table([row + [""] * (per - len(row))], colWidths=[W / per] * per)
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        out.append(t)
    return out


def ev_text(evs):
    if not evs:
        return "None"
    return "\n".join(f"{e['path']} (sha256 {e['sha256'][:10]})" + (f": {e['caption']}" if e.get("caption") else "") for e in evs)


def bug_card(run, L, b):
    head = Table([[P(f"<b>{b['id']}</b>&nbsp;&nbsp;{T(b['title'])}", "body", raw=True), Dot(b["severity"].capitalize(), SEV_COL[b["severity"]], W * .16)]], colWidths=[W * .82, W * .18])
    head.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), WASH), ("LINEABOVE", (0, 0), (-1, 0), 1.4, SEV_COL[b["severity"]]), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    pics = gallery(run, [(e.get("caption") or e["path"].split("/")[-1], e) for e in b["evidence"]][:4], maxh=62 * mm)
    ex = [e["excerpt"] for e in b["evidence"] if e.get("excerpt")]
    first = [("Module, screen", f"{b['module']}, {b['screen'] or 'no screen'}"), ("Environment, device", f"{b['environment']}, {b['device']}"),
             ("Steps to reproduce", b["steps"])]
    rest = [("Expected", b["expected"]), ("Actual", b["actual"]), ("Root cause", b["root_cause"] or "Not determined"), ("Belongs to", b["layer"].capitalize()),
            ("Recommended fix", b["fix"])] + ([("Files to change", "\n".join(b["files"]) if isinstance(b["files"], list) else b["files"])] if b["files"] else []) + [
            ("Done when", "\n".join(done_when(L, b))), ("Evidence", ev_text(b["evidence"])),
            ("Verification status", f"{b['confidence'].capitalize()}, {b['state'].replace('_', ' ').lower()}" + (f"; linked cases {', '.join(b['cases'])}" if b["cases"] else ""))]
    return [KeepTogether([head, kv(first, (20, 80))]), kv(rest, (20, 80))] + [y for x in ex[:2] for y in [Spacer(1, 4), *CODE(x, 14)]] + [Spacer(1, 5)] + pics + [Spacer(1, 9)]


def latest(c):
    return c["history"][-1] if c["history"] else {}


def questions(L, dec):
    st = {c: category_status(L, c) for c in CATEGORIES}

    def ans(cats, yes, no):
        ss = [st[c] for c in cats if st[c]["status"] != "NOT APPLICABLE"]
        f = [s["name"] for s in ss if s["status"] == "FAIL"]
        n = [s["name"] for s in ss if s["status"] == "NOT TESTED"]
        w = [s["name"] for s in ss if s["status"] == "PASS WITH WARNINGS"]
        if f:
            return ("No", CRIT), no + " " + ", ".join(f) + (f". Not fully verified: {', '.join(n)}" if n else "") + "."
        if n or not ss:
            return ("Not verified", GREY), "Not fully verified: " + (", ".join(n) or "no applicable module") + "."
        return (("Yes, with warnings", WARN), "Warnings in " + ", ".join(w) + ".") if w else (("Yes", GOOD), yes)
    has = lambda *cats: any(st[c]["status"] != "NOT APPLICABLE" for c in cats)
    func = [c for c in CATEGORIES if c not in ("Security", "Performance", "Code quality", "Automated test coverage", "Backend APIs", "Database")]
    sd, sw = security_decision(L)
    rows = [("Does the entire application work correctly?", *ans(func, "All applicable functional modules passed.", "Failures in")),
            ("Are all frontend screens functioning?", *ans(["Frontend UI/UX"], "All frontend cases passed.", "Failures in")),
            ("Are all backend APIs returning correct responses?", *ans(["Backend APIs"], "All API cases passed.", "Failures in")),
            ("Is the database storing the correct information?", *ans(["Database"], "All database cases passed.", "Failures in")),
            ("Are all user journeys working?", *ans([c for c in func if c not in ("Stability", "Frontend UI/UX")], "All journeys passed.", "Failures in")),
            *([("Are real-time features stable?", *ans(["Chat", "Audio/video calls", "Notifications"], "Realtime cases passed.", "Failures in"))] if has("Chat", "Audio/video calls", "Notifications") else [])]
    found = sd == "NOT SECURE" or any(s["status"] == "FAIL" for s in L["security"])
    rows += [("Are there security vulnerabilities?", ("Yes", CRIT) if found else ("Not verified", GREY) if sd == "NOT VERIFIED" else ("None found in scope", GOOD), sw),
             ("Are there performance issues?", *{"FAIL": (("Yes", CRIT), st["Performance"]["why"]), "NOT TESTED": (("Not verified", GREY), st["Performance"]["why"]),
              "PASS": (("None found in scope", GOOD), "All performance cases passed.")}.get(st["Performance"]["status"], (("Minor", WARN), st["Performance"]["why"]))),
             ("What needs to be fixed before release?", (f"{len(open_bugs(L, 'high'))} blocking bug(s)", CRIT if open_bugs(L, "high") else GOOD), "See the prioritised action plan."),
             ("Can we confidently release to production?", ("Yes" if dec["code"] == 1 else "After minor fixes" if dec["code"] == 2 else "No", GOOD if dec["code"] == 1 else WARN if dec["code"] == 2 else CRIT), dec["why"][0])]
    return rows


def plan(L):
    rows = []
    for b in sorted(open_bugs(L), key=lambda b: RANK[b["severity"]]):
        rows.append((f"P{min(RANK[b['severity']], 3)}", b["id"], b["fix"], b["layer"].capitalize(), b["effort"] or "Not estimated"))
    un = {}
    for c in L["cases"]:
        if c["status"] == "BLOCKED":
            un.setdefault(latest(c).get("unblock", ""), []).append(c)
    for how, cs in un.items():
        p = "P1" if any(c["priority"] == "critical" for c in cs) else "P2"
        rows.append((p, ranges(c["id"] for c in cs), "Unblock and test: " + how, "Test access", "Not estimated"))
    nt = [c["id"] for c in L["cases"] if c["priority"] == "critical" and c["status"] in ("NOT_TESTED", "PARTIAL")]
    if nt:
        rows.append(("P1", ranges(nt), "Complete these critical cases before deciding on a release.", "QA", "Not estimated"))
    nv = [s["id"] for s in L["security"] if s["status"] == "NOT_VERIFIED"]
    if nv:
        rows.append(("P1", ranges(nv), "Verify the remaining security checks.", "Security", "Not estimated"))
    return sorted(rows, key=lambda r: r[0])


def build(run, draft):
    L = json.loads((run / "ledger.json").read_text(encoding="utf-8"))
    env, acc, dec, sc, cnt = L["environment"], L["access"], decision(L), score(L), counts(L)
    sd, sw = security_decision(L)
    date = now()[:10]
    ver = f"{env.get('app_version', 'unknown')} (build {env.get('build', 'unknown')})"
    out = run / f"Mobile_App_Production_Readiness_Audit_Report{'-DRAFT' if draft else ''}.pdf"
    meta = dict(title=f"{redact(env['app_name'])} production readiness audit", draft=draft, foot=f"{trunc(redact(env['app_name']), 40)}  |  {trunc(ver, 40)}  |  Audit of {date}")
    dcol = {1: GOOD, 2: WARN, 3: SERIOUS, 4: CRIT}[dec["code"]]
    X, n = [], [0]

    def sec(title, lead=None, brk=False):
        n[0] += 1
        X.append(PageBreak() if brk else CondPageBreak(60 * mm))
        if not brk and n[0] > 1:
            X.append(Spacer(1, 12))
        X.append(Paragraph(f"{n[0]}. {title}", S["h1"]))
        if lead:
            X.append(P(lead, "soft"))
            X.append(Spacer(1, 5))

    # cover
    cov = lambda t, size, col=INK, font="B", after=6: Paragraph(T(t), PS("x", base, fontName=font, fontSize=size, leading=size * 1.2, textColor=col, spaceAfter=after))
    X += [Spacer(1, 52 * mm), cov("Mobile application audit", 13, SOFT, "R", 8), cov(env["app_name"], 34, ACCENT, after=8), cov("Production readiness, quality and security report", 15, INK, "R", 26)]
    box = Table([[P("Final assessment", "head")], [Paragraph(T(dec["label"]), S["verdict"])], [P((dec.get("qualifier", "").capitalize() + ". " if dec.get("qualifier") else "") + dec["why"][0], "small")]], colWidths=[W])
    box.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 5, dcol), ("BACKGROUND", (0, 0), (-1, -1), WASH), ("LEFTPADDING", (0, 0), (-1, -1), 14), ("TOPPADDING", (0, 0), (-1, 0), 10), ("BOTTOMPADDING", (0, -1), (-1, -1), 12)]))
    X += [box, Spacer(1, 16), kv([("Application version", ver), ("Application id", env.get("app_id")), ("Date of audit", date), ("Environment", env.get("name")), ("Device and OS", f"{env.get('device', '')}, {env.get('os', '')}"),
                                  ("Readiness score", f"{sc['score']} of 100, with {sc['coverage']}% of the weighted test scope executed"), ("Security decision", sd), ("Audit run", L["run_id"])]),
          NextPageTemplate("main"), PageBreak()]
    X.append(Paragraph("Table of contents", PS("toch", S["h1"])))
    toc = TableOfContents(dotsMinLevel=0)
    toc.levelStyles = [PS("t", base, fontSize=10, leading=17)]
    X += [toc]

    # 1
    sec("Executive summary", brk=True)
    X.append(P(f"<b>{T(dec['label'])}</b>" + (f" ({T(dec['qualifier'])})" if dec.get("qualifier") else "") + ". " + " ".join(T(w if w.endswith(".") else w + ".") for w in dec["why"]), raw=True))
    if env.get("auditor_note"):
        X += [Spacer(1, 5), P(env["auditor_note"])]
    top = sorted(open_bugs(L), key=lambda b: (RANK[b["severity"]], b["id"]))[:6]
    if top:
        X += [Paragraph("Fix these first", S["h2"]), grid(["Bug", "Problem", "Severity", "Where", "Effort"], [[b["id"], b["title"], (b["severity"].capitalize(), SEV_COL[b["severity"]]),
              trunc(", ".join(b["files"]) if isinstance(b["files"], list) and b["files"] else b["files"] or b["screen"] or b["layer"], 70), b["effort"] or "Not estimated"] for b in top], (11, 35, 13, 27, 14))]
        X.append(P("DEVELOPER_FIX_LIST.md, next to this file, holds every open bug as a checklist with steps, cause, fix and test.", "soft"))
    X += [Spacer(1, 8), grid(["Metric", "Result"], [["Total test cases (applicable)", cnt["total"]], ["Passed", cnt["PASS"]], ["Failed", cnt["FAIL"]], ["Partially executed", cnt["PARTIAL"]], ["Blocked", cnt["BLOCKED"]],
          ["Not tested", cnt["NOT_TESTED"]]] + [[f"{s.capitalize()} bugs, open and confirmed", cnt["bugs"][s]] for s in SEVS[:4]] +
          [["Suspected issues, not confirmed", cnt["suspected"]], ["Security checks passed / failed / not verified", f"{cnt['security']['PASS']} / {cnt['security']['FAIL']} / {cnt['security']['NOT_VERIFIED']}"]], (70, 30)),
          Spacer(1, 12), bars("Test execution distribution, number of cases", [(LABEL[s], cnt[s], STATUS_COL[s]) for s in ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_TESTED")]),
          Paragraph("Questions this audit answers", S["h2"]), grid(["Question", "Answer", "Basis"], [list(r) for r in questions(L, dec)], (37, 21, 42)), Spacer(1, 12), KeepTogether([module_chart(L)])]

    sec("Project overview")
    known = {"name", "app_name", "app_id", "app_version", "build", "device", "os", "auditor_note", "tools"}
    X.append(kv([("Application", env["app_name"]), ("Application id", env["app_id"])] + [(k.replace("_", " ").capitalize(), str(v)) for k, v in env.items() if k not in known]))
    sec("Testing environment")
    yn = lambda v: "Yes" if v else "No"
    X.append(kv([("Environment", env["name"]), ("API reachable", yn(acc.get("api"))), ("Database readable", yn(acc.get("db"))), ("Backend source available", yn(acc.get("backend_source"))), ("Devices or sessions used", str(acc.get("devices", 0))),
                 ("Physical devices", str(acc.get("physical_devices", 0))), ("Access notes", acc.get("notes")), ("Tools", env.get("tools")), ("Fixes authorised", yn(L["config"].get("allow_fixes")))]))
    if not acc.get("physical_devices"):
        X += [Spacer(1, 6), P("No physical phone was used. Emulator results do not prove behaviour on real phone hardware or mobile networks.", "soft")]
    sec("Device and OS information")
    X.append(kv([("Device", env.get("device")), ("Operating system", env.get("os"))]))
    sec("Application version and build number")
    X.append(kv([("Version", env.get("app_version")), ("Build number", env.get("build")), ("Source commit", env.get("commit"))]))
    sec("Feature inventory", "Features found in the project before testing started.")
    X.append(grid(["Module", "Feature", "Screens", "Endpoints", "Found in"], [[i[k] for k in ("module", "feature", "screens", "endpoints", "source")] for i in L["inventory"]], (11, 25, 20, 22, 22)))

    sec("Complete test case summary")
    rows = []
    for m in L["modules"]:
        cs = [c for c in L["cases"] if c["module"] == m["key"] and c["status"] not in OUT]
        if cs:  # features the app does not have never appear in the report
            f = lambda s: sum(c["status"] == s for c in cs)
            rows.append([m["name"]] + [f(s) for s in ("PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_TESTED")])
    X.append(grid(["Module", "Passed", "Failed", "Partial", "Blocked", "Not tested"], rows, (40, 12, 12, 12, 12, 12)))
    ex = lambda *s: [c for c in L["cases"] if c["status"] in s]
    X += [Spacer(1, 8), P(f"Executed in full: {cnt['PASS'] + cnt['FAIL']}. Partially executed: {cnt['PARTIAL']}. Not executed: {cnt['NOT_TESTED']}. Blocked by missing access: {cnt['BLOCKED']}.")]
    sec("Passed test cases", "Each pass has recorded evidence. The evidence index lists the files.")
    lay = lambda r: " + ".join(x for x in ("ui", "api", "db", "media", "log", "perf") if x in r["layers"]) + (" (database not verified)" if r.get("unverified") else "")
    devs = {latest(c)["device"] for c in ex("PASS")}
    if len(devs) == 1:
        X.append(P(f"All of them ran on: {next(iter(devs))}.", "small"))
    many = len(devs) > 1
    X.append(grid(["Case", "Title", "Observed", "Verified"] + ["Device"] * many, [[c["id"], c["title"], trunc(latest(c)["actual"], 170), lay(latest(c))] + [trunc(latest(c)["device"], 60)] * many for c in ex("PASS")],
                  (11, 25, 32, 13, 19) if many else (12, 29, 45, 14), empty="No case has passed."))
    sec("Failed test cases")
    X.append(grid(["Case", "Title", "Expected", "Actual", "Bug"], [[c["id"], c["title"], trunc(latest(c)["expected"], 170), trunc(latest(c)["actual"], 200), ", ".join([latest(c)["bug"]] if isinstance(latest(c)["bug"], str) else latest(c)["bug"])] for c in ex("FAIL")], (12, 22, 28, 28, 10), empty="No case failed."))
    sec("Partial, blocked and untested cases", "None of these count as passed." + (" " + scope_note(L)["qualifier"].capitalize() + "." if scope_note(L) else ""))
    for s, t in (("PARTIAL", "Partially executed"), ("BLOCKED", "Blocked by missing access"), ("NOT_TESTED", "Not tested")):
        cs = ex(s)
        if not cs:
            continue
        X += [CondPageBreak(45 * mm), Paragraph(f"{t} ({len(cs)})", S["h2"])]
        groups = {}
        for c in cs:
            r = latest(c)
            why = r.get("reason", "No reason recorded.") + (f" Tried: {r['tried']}" if r.get("tried") else "")
            groups.setdefault((why, r.get("unblock", "")), []).append(c)
        X.append(grid(["Cases", "Reason", "What is needed"], [[ranges(c["id"] for c in g) + (f"\n{g[0]['title']}" if len(g) == 1 else ""), k[0], k[1]] for k, g in groups.items()], (34, 40, 26)))

    conf = sorted([b for b in L["bugs"] if b["confidence"] == "CONFIRMED"], key=lambda b: (RANK[b["severity"]], b["id"]))
    sec("Frontend defects", brk=True)
    fe = [b for b in conf if b["layer"] == "frontend"]
    X += [y for b in fe for y in bug_card(run, L, b)] or [P("No confirmed frontend defect.", "soft")]
    sec("Backend and integration defects")
    be = [b for b in conf if b["layer"] != "frontend"]
    X += [y for b in be for y in bug_card(run, L, b)] or [P("No confirmed backend or integration defect.", "soft")]
    sus = [b for b in L["bugs"] if b["confidence"] == "SUSPECTED"]
    if sus:
        X += [Paragraph("Suspected issues, not confirmed", S["h2"]), P("Listed for follow-up. They are not counted as bugs.", "soft"),
              grid(["Id", "Issue", "Why it is suspected", "State"], [[b["id"], b["title"], trunc(b["actual"], 300), b["state"].replace("_", " ").lower()] for b in sus], (11, 28, 46, 15))]

    sec("API testing results")
    X.append(grid(["Endpoint", "Auth", "Status", "Time", "Validation", "Authorisation", "Result", "Notes"], [[f"{e['method']} {e['path']}", e["auth"], str(e["http_status"]), f"{e['ms']} ms" if e["ms"] != "" else "", e["validation"], e["authorization"],
                  (LABEL[e["status"]], STATUS_COL[e["status"]]), trunc(e["notes"], 160)] for e in L["endpoints"]], (22, 9, 9, 9, 12, 13, 12, 18), empty="No endpoint was exercised."))
    dbc = [c for c in L["cases"] if "db" in c["needs"] and c["status"] not in OUT]
    ver_db = [c for c in dbc if "db" in latest(c).get("layers", []) and c["status"] in ("PASS", "FAIL", "PARTIAL")]
    sec("Database validation results", f"Stored data was checked directly for {len(ver_db)} of {len(dbc)} cases that write or depend on it." + ("" if acc.get("db") else " The database was not readable in this audit, so storage is not verified."))
    if ver_db:
        X.append(grid(["Case", "Title", "Observed", "Result"], [[c["id"], c["title"], trunc(latest(c)["actual"], 220), (LABEL[c["status"]], STATUS_COL[c["status"]])] for c in ver_db], (12, 28, 45, 15)))
    sec("Authentication and security findings", f"Security decision: {sd}. {sw} Section 27 holds all 20 checks in full.")
    sf = [s for s in L["security"] if s["status"] == "FAIL"]
    X.append(grid(["Check", "Finding", "Severity", "Remediation"], [[f"{s['id']} {s['requirement']}", trunc(s["actual"], 260), (s["severity"].capitalize(), SEV_COL.get(s["severity"], GREY)), trunc(s["remediation"], 260)] for s in sf], (20, 34, 13, 33), empty="No security check failed. Checks that were not verified are listed in section 27."))
    af = [c for c in L["cases"] if c["module"] == "AUTH" and c["status"] in ("FAIL", "PARTIAL")]
    if af:
        X += [Paragraph("Authentication cases that did not pass", S["h2"]), grid(["Case", "Title", "Observed"], [[c["id"], c["title"], trunc(latest(c)["actual"], 240)] for c in af], (12, 30, 58))]
    sec("Performance findings", "Functional tests run in a debug build. Speed is measured only in a profile or release build, because debug builds are slow by design."
        + ("" if acc.get("physical_devices") else " No physical phone was used: emulator figures show change between two builds, not the speed a user will feel."))
    X.append(grid(["Measurement", "Value", "Target", "Condition", "Build", "Samples", "Verdict"], [[m["name"], f"{m['value']} {m['unit']}", str(m["target"] or "None set"), m["condition"], m["build"], str(m["samples"]), ({"PASS": "Within target", "FAIL": "Missed", "INFO": "Informational"}[m["verdict"]], STATUS_COL[m["verdict"]])] for m in L["metrics"]],
                  (22, 12, 12, 20, 9, 9, 16), empty="No performance measurement was recorded."))
    opt = L.get("optimizations", [])
    if opt:
        X += [CondPageBreak(50 * mm), Paragraph("Optimizations, before and after", S["h2"]),
              P("A change counts as better only when every run after it beats every run before it, by at least 10 percent.", "soft")]
        col = {"better": GOOD, "worse": CRIT, "no clear change": GREY, "too few frames": GREY}
        for o in opt:
            X.append(KeepTogether([P(f"<b>{T(o['title'])}</b>" + (f" ({T(o['bug'])})" if o["bug"] else ""), raw=True),
                                   P(f"{o['change']} {'Kept.' if o['kept'] else 'Not kept.'} Measured in a {o['build']} build on {'an emulator' if o['emulator'] else 'a phone'}."
                                     + ("" if o["enough"] else " Fewer than 5 runs on a side, so treat this as a hint."), "small"),
                                   grid(["Measure", "Before", "After", "Result"], [[m["name"], f"{m['before']} {m['unit']}", f"{m['after']} {m['unit']}", (m["result"].capitalize(), col[m["result"]])] for m in o["rows"]], (40, 18, 18, 24)), Spacer(1, 8)]))
    sec("Crash and stability findings")
    st = [c for c in L["cases"] if (c["module"] == "LIFE" or c["id"] in ("PERF-14", "PERF-13", "PERF-09")) and c["status"] in ("PASS", "FAIL", "PARTIAL")]
    X.append(grid(["Case", "Title", "Observed", "Result"], [[c["id"], c["title"], trunc(latest(c)["actual"], 220), (LABEL[c["status"]], STATUS_COL[c["status"]])] for c in st], (12, 28, 45, 15), empty="No stability case was executed."))

    load = L.get("load", [])
    if load:
        sec("Load and resilience", "What happened under a crowd and against a single fast client. Staging only; a successful load test can slow the server, so it is never run against production.")
        VLABEL = {"PASS": "Held", "FAIL": "Failed", "INFO": "Measured"}
        rows = [[d["mode"], trunc((d["request"].get("method", "") + " " + d["request"].get("url", "")).strip(), 52),
                 (VLABEL.get(d["verdict"], d["verdict"]), STATUS_COL.get(d["verdict"], GREY)), trunc(d["finding"], 150)] for d in load]
        X.append(grid(["Test", "Endpoint", "Result", "Finding"], rows, (12, 26, 12, 50)))
        crashed = [d for d in load if d.get("server_crashed")]
        if crashed:
            X += [Spacer(1, 6), P("The server stopped answering under load in: " + ", ".join(d["mode"] for d in crashed) + ". A crowd could take the app down.", "body")]
        ramp = next((d for d in load if d.get("steps")), None)
        if ramp and any(r.get("p99_ms") for r in ramp["steps"]):
            pts = [(f"{r['concurrency']}", r.get("p99_ms") or 0, CRIT if r.get("errors") or r.get("server_went_down") else ACCENT) for r in ramp["steps"]]
            X += [Spacer(1, 10), KeepTogether([bars("Capacity: 99th percentile response time as the crowd grows (users at once \u2192 ms)", pts, " ms")])]
            if ramp.get("capacity_limit"):
                X.append(P(f"Errors or runaway latency began around {ramp['capacity_limit']} users at once.", "soft"))
        for d in load:
            if d.get("status_spread"):
                X += [Spacer(1, 6), P(f"<b>{T(d['mode'])}</b> response spread: " + T(", ".join(f"{k} \u00d7 {v}" for k, v in d["status_spread"].items()))
                                      + (f"; latency p99 {d['latency_ms']['p99']} ms" if d.get("latency_ms", {}).get("p99") else ""), raw=True)]

    review = L.get("review", [])
    if review:
        sec("Senior developer review",
            "A static read of the source, the way a lead would review it before release: build hardening, dependencies, data handling, permissions and code health. It runs no code and contacts no server.")
        TITLES = {"build": "Release build hardening", "logging": "Debug logging left in", "deps": "Dependencies",
                  "licenses": "Dependency licences", "storage": "Secure data at rest", "perms": "Permission hygiene",
                  "errors": "Error handling & crash reporting", "arch": "Architecture smells", "analyze": "Static analyzer"}

        def rlabel(d):
            if d["verdict"] == "FAIL":
                return "Issues", STATUS_COL["FAIL"]
            if d["verdict"] == "INFO":
                return "Not assessed", GREY
            return ("Minor notes", SEV_COL["medium"]) if d.get("findings") else ("Clean", STATUS_COL["PASS"])
        rows = [[TITLES.get(d["area"], d["area"]), rlabel(d), trunc(d["finding"], 160)] for d in review]
        X.append(grid(["Area", "Result", "What a reviewer would note"], rows, (24, 12, 64)))
        flagged = [(d, f) for d in review for f in d.get("findings", []) if f.get("severity") in ("critical", "high", "medium")]
        flagged.sort(key=lambda t: SEVS.index(t[1]["severity"]) if t[1]["severity"] in SEVS else 9)
        if flagged:
            X += [Spacer(1, 8), P("<b>Findings worth a developer's attention</b>", raw=True)]
            frows = [[(f["severity"].capitalize(), SEV_COL.get(f["severity"], GREY)), TITLES.get(d["area"], d["area"]),
                      trunc(f.get("at", ""), 34), trunc(f.get("what", ""), 90)] for d, f in flagged[:40]]
            X.append(grid(["Severity", "Area", "Where", "Finding"], frows, (12, 18, 26, 44)))
            if len(flagged) > 40:
                X.append(P(f"{len(flagged) - 40} more in the evidence files under evidence/review/.", "soft"))

    sec("Screenshots and evidence", "One screenshot per executed case. All evidence files stay in the run folder.")
    pics = []
    for c in L["cases"]:
        for e in latest(c).get("evidence", []):
            if e["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                pics.append((f"{c['id']} {LABEL[c['status']]}: {e.get('caption') or c['title']}", e))
                break
    X += gallery(run, pics[:60]) or [P("No screenshot was recorded.", "soft")]
    if len(pics) > 60:
        X.append(P(f"{len(pics) - 60} more screenshots are in the evidence index.", "soft"))
    sec("Bug severity distribution")
    X.append(KeepTogether([bars("Open confirmed bugs by severity", [(s.capitalize(), cnt["bugs"][s], SEV_COL[s]) for s in SEVS])]))
    closed = [b for b in L["bugs"] if b["state"] not in OPEN_STATES]
    X.append(P(f"{len(closed)} bug(s) are closed and not shown in the chart." if closed else "No bug has been closed yet.", "soft"))
    sec("Root-cause analysis")
    X.append(grid(["Bug", "Severity", "Root cause", "Belongs to"], [[b["id"], (b["severity"].capitalize(), SEV_COL[b["severity"]]), b["root_cause"], b["layer"].capitalize()] for b in conf], (10, 14, 60, 16)))
    sec("Recommended code changes")
    cc = [b for b in conf if b["files"] or b["code"]]
    for b in cc:
        X.append(P(f"<b>{b['id']}</b> {T(', '.join(b['files']) if isinstance(b['files'], list) else b['files'])}", raw=True))
        X.append(P(b["fix"], "small"))
        if b["code"]:
            X += CODE(b["code"])
        X.append(Spacer(1, 7))
    if not cc:
        X.append(P("No file-level change was recorded. The fixes are in the defect cards.", "soft"))
    if L["changes"]:
        X += [Paragraph("Changes made during this audit", S["h2"]), grid(["When", "Bug", "Files", "Change", "Authorised by"], [[c["at"][:16].replace("T", " "), c["bug"], c["files"], c["summary"], c["authorized_by"]] for c in L["changes"]], (16, 10, 26, 32, 16))]
    sec("Regression testing results")
    rr = []
    for c in L["cases"]:
        runs = [h for h in c["history"] if h["status"] in ("PASS", "FAIL", "PARTIAL")]
        if len(runs) > 1:
            rr.append([c["id"], c["title"], " then ".join(LABEL[h["status"]].lower() for h in runs), (LABEL[c["status"]], STATUS_COL[c["status"]])])
    X.append(grid(["Case", "Title", "Results in order", "Now"], rr, (12, 38, 34, 16), empty="No case was run again after a change in this audit."))
    sec("Outstanding issues")
    X.append(grid(["Bug", "Issue", "Severity", "State"], [[b["id"], b["title"], (b["severity"].capitalize(), SEV_COL[b["severity"]]), b["state"].replace("_", " ").lower()] for b in sorted(open_bugs(L), key=lambda b: RANK[b["severity"]])], (11, 55, 16, 18), empty="No confirmed bug is open."))

    sec("Production readiness score")
    X += [Paragraph(f"{sc['score']} of 100", PS("sc", base, fontName="B", fontSize=26, leading=32, textColor=dcol)),
          P(f"{sc['coverage']}% of the weighted scope was executed. " + (f"The uncapped score is {sc['raw']}, {sc['cap']}." if sc["cap"] else "No cap applies.")),
          P("How it is computed: every applicable case and security check carries a weight (critical 5, high 3, medium 2, low 1). A pass earns the full weight, a partial result half, and anything failed, blocked or untested earns nothing. An open critical issue caps the score at 40, an open high-severity issue at 70. The score never overrides the release recommendation.", "soft"),
          Spacer(1, 6), grid(["Category", "Status", "Executed", "Basis"], [[c["name"], (c["status"].capitalize(), STATUS_COL[c["status"]]), f"{c['run']} of {c['total']}" if c["total"] else "", trunc(c["why"], 260)] for c in (category_status(L, k) for k in CATEGORIES) if c["status"] != "NOT APPLICABLE"], (22, 20, 11, 47))]
    sec("Final release recommendation")
    b2 = Table([[Paragraph(T(dec["label"]), S["verdict"])]] + [[P(w, "body")] for w in dec["why"]], colWidths=[W])
    b2.setStyle(TableStyle([("LINEBEFORE", (0, 0), (0, -1), 5, dcol), ("BACKGROUND", (0, 0), (-1, -1), WASH), ("LEFTPADDING", (0, 0), (-1, -1), 14)]))
    X += [b2, Spacer(1, 6), P("The recommendation follows fixed rules: any open critical issue gives option 4; any open high-severity issue, failed critical case, unverified critical function or unresolved suspicion of a serious bug gives option 3; remaining medium issues or non-critical gaps give option 2.", "soft")]
    sec("Prioritised action plan", "P0 before anything else, P1 before release, P2 next release, P3 when convenient.")
    X.append(grid(["Priority", "Item", "Action", "Area", "Effort"], [list(r) for r in plan(L)], (9, 18, 47, 13, 13), empty="Nothing is outstanding."))

    sec("APPLICATION SECURITY & PRODUCTION HARDENING AUDIT", brk=True)
    X += [P(f"<b>Final security decision: {T(sd)}.</b> {T(sw)}", raw=True), Paragraph("Security scorecard", S["h2"])]
    rows = []
    for cat in SEC_CATEGORIES:
        ss = [s for s in L["security"] if s["category"] == cat]
        live = [s for s in ss if s["status"] != "NA"]
        r = "NA" if not live else "FAIL" if any(s["status"] == "FAIL" for s in live) else "NOT_VERIFIED" if any(s["status"] == "NOT_VERIFIED" for s in live) else "PASS"
        rows.append([cat, (LABEL[r], STATUS_COL[r]), ", ".join(f"{s['id']} {LABEL[s['status']].lower()}" for s in ss)])
    X += [grid(["Security category", "Status", "Checks"], rows, (28, 18, 54)), Paragraph("The 20 checks", S["h2"])]
    for s in L["security"]:
        hd = Table([[P(f"<b>{s['id']}</b>&nbsp;&nbsp;{T(s['requirement'])}", raw=True), Dot(LABEL[s["status"]], STATUS_COL[s["status"]], W * .18)]], colWidths=[W * .8, W * .2])
        hd.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), WASH), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        if s["status"] in ("PASS", "FAIL"):
            f = [("Verification method", s["method"].replace("_", " ").capitalize()), ("Test performed", s["test"]), ("Expected", s["expected"]), ("Actual", s["actual"]), ("Evidence", ev_text(s["evidence"]))]
            f += [("Risk severity", s["severity"].capitalize()), ("Root cause", s["root_cause"]), ("Remediation", s["remediation"])] if s["status"] == "FAIL" else []
            f += [("Regression test", s["regression"])]
        else:
            f = [("Reason", s.get("reason") or "No result was recorded."), ("Risk if absent", SEC[s["id"]][2].capitalize())]
        X += [KeepTogether([hd, kv(f[:3], (20, 80))])] + ([kv(f[3:], (20, 80))] if f[3:] else []) + [Spacer(1, 8)]

    sec("Evidence index", "Hashes show whether a file changed after it was recorded.")
    idx = {}
    for coll in ("cases", "bugs", "security", "endpoints", "metrics", "optimizations", "load", "review"):
        for x in L.get(coll, []):
            for r in (x["history"] if coll == "cases" else [x]):
                for e in r.get("evidence", []):
                    label = x.get("id") or x.get("name") or x.get("title") or x.get("mode") or x.get("area") or f"{x.get('method', '')} {x.get('path', '')}".strip()
                    idx.setdefault((e["path"], e["sha256"]), set()).add(label or "evidence")
    X.append(grid(["File", "SHA-256", "Supports"], [[p, h[:16], ", ".join(sorted(u))] for (p, h), u in sorted(idx.items())], (48, 20, 32), "small"))

    sec("Appendix: every test case")
    X.append(grid(["Case", "Title", "Module", "Priority", "Result"], [[c["id"], c["title"], next(m["name"] for m in L["modules"] if m["key"] == c["module"]), c["priority"].capitalize(), (LABEL[c["status"]], STATUS_COL[c["status"]])] for c in L["cases"] if c["status"] not in OUT], (12, 42, 20, 10, 16)))

    doc = Doc(str(out), meta)
    doc.multiBuild(X, canvasmaker=numbered(meta))
    return out


def leak_check(pdf):
    try:
        from pypdf import PdfReader
    except ImportError:
        return print("note: install pypdf to let the builder scan the finished PDF for credentials")
    r = PdfReader(str(pdf))
    text = "\n".join(p.extract_text() or "" for p in r.pages)
    hits = {n for n, _, rx in COMPILED for m in rx.finditer(text) if "REDACTED" not in m.group(0)}
    if hits:
        pdf.unlink()
        die("the report contained something that looks like a credential, so it was deleted: " + ", ".join(sorted(hits)))
    print(f"{len(r.pages)} pages, no credential pattern in the text. Screenshots cannot be scanned: look at them yourself")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run")
    ap.add_argument("--draft", action="store_true")
    a = ap.parse_args()
    run = find_run(a.run)
    err, warn = problems(run, json.loads((run / "ledger.json").read_text(encoding="utf-8")))
    for w in warn:
        print("warning: " + w)
    if err and not a.draft:
        die("the record is incomplete, so no final report was built:\n  " + "\n  ".join(err) + "\nFix these, or use --draft for an interim copy")
    out = build(run, bool(err))
    leak_check(out)
    if not err:
        (run / ".tokens.json").unlink(missing_ok=True)
    print(out)
    for f in export(run, json.loads((run / "ledger.json").read_text(encoding="utf-8"))):
        print(run / f)


if __name__ == "__main__":
    main()
