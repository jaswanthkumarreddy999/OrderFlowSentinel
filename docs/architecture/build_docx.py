# docs/architecture/build_docx.py
# Builds docs/OrderFlow_Sentinel_Architecture_Document.docx from architecture.html,
# writing the Word file directly (no Microsoft Word needed, so nothing can hang).
#
#   py docs/architecture/build_docx.py
#
# Redraw the diagrams first if they changed:   py docs/architecture/diagrams.py
#
# Understands the small HTML subset architecture.html uses: h1-h3, p, b/i, br, ul/li,
# tables (class grid = data table, plain/story/warn = coloured note box) and img.
# "[[TOC]]" becomes the table of contents. Its page numbers are read from the PDF copy
# (docs/OrderFlow_Sentinel_Architecture_Document.pdf), which Word exports with the
# contents filled in: run export_pdf.ps1 after a content change, then this again.

import re
import struct
import zipfile
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
SRC = HERE / "architecture.html"
OUT = HERE.parent / "OrderFlow_Sentinel_Architecture_Document.docx"

PAGE_W, MARGIN = 11906, 1134                 # A4 width, 2 cm margins (twentieths of a point)
TEXT_W = PAGE_W - 2 * MARGIN                 # 9638 twips
EMU_PER_PX = 9525                            # at 96 dpi
BOX = {"plain": ("F0FDF4", "86EFAC"), "story": ("EFF6FF", "93C5FD"),
       "warn": ("FFFBEB", "FCD34D")}
INK, GREEN, MUTED = "0F172A", "064E3B", "64748B"


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])


def run(text, bold=False, italic=False, color=None, size=None, font=None):
    props = ""
    if font:
        props += f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:cs="{font}"/>'
    if bold:
        props += "<w:b/>"
    if italic:
        props += "<w:i/>"
    if color:
        props += f'<w:color w:val="{color}"/>'
    if size:
        props += f'<w:sz w:val="{int(size * 2)}"/><w:szCs w:val="{int(size * 2)}"/>'
    rpr = f"<w:rPr>{props}</w:rPr>" if props else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def toc_from_pdf(pdf):
    """Contents entries (level, title, page) from a PDF Word exported with the TOC filled."""
    import subprocess
    try:
        text = subprocess.run(["pdftotext", "-enc", "UTF-8", "-layout", "-f", "3", "-l", "6",
                               str(pdf), "-"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace").stdout or ""
    except (OSError, ValueError):
        return []
    entries = []
    for line in text.splitlines():
        m = re.match(r"^(\s*)(\S.*?)\s*\.{3,}\s*(\d+)\s*$", line)
        if m:
            title = m.group(2).strip()   # "4 System ..." or "Appendix" = level 1
            level = 1 if re.match(r"^\d+ \D", title) or title == "Appendix" else 2
            entries.append((level, m.group(2).strip(), int(m.group(3))))
    return entries


def toc_xml(entries):
    """A TOC field whose shown result is already filled in (Word can update it later)."""
    begin = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve">'
             r' TOC \o "1-2" \h \z \u </w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')
    end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    if not entries:
        return (f"<w:p>{begin}" + run("Right-click here and choose Update Field.", italic=True,
                                      color=MUTED) + f"{end}</w:p>")
    paras = []
    for i, (level, title, page) in enumerate(entries):
        body = run(title) + "<w:r><w:tab/></w:r>" + run(str(page))
        if i == 0:
            body = begin + body
        if i == len(entries) - 1:
            body += end
        paras.append(f'<w:p><w:pPr><w:pStyle w:val="TOC{level}"/></w:pPr>{body}</w:p>')
    return "".join(paras)


TOC_ENTRIES = toc_from_pdf(HERE.parent / "OrderFlow_Sentinel_Architecture_Document.pdf")


class Doc(HTMLParser):
    """Walks the HTML and emits WordprocessingML body XML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.body, self.media, self.rels = [], [], []
        self.runs, self.fmt = [], []              # current paragraph runs, inline format stack
        self.block = None                         # ("p"|"h1"|.., attrs)
        self.list_depth = 0
        self.table = None                         # {"cls", "rows": [[cell xml, ...]], "th": bool}
        self.cell = None                          # list of paragraphs in the current cell
        self.cell_is_th = False
        self.pending_break = False
        self.skip = 0                             # inside <style>/<title>

    # ── helpers ──
    def _fmt(self):
        f = {"bold": False, "italic": False, "color": None, "size": None, "font": None}
        for tag, attrs in self.fmt:
            cls = attrs.get("class", "")
            if tag == "b":
                f["bold"] = True
            elif tag == "i":
                f["italic"] = True
            elif tag == "span" and cls in ("tag", "story-tag", "warn-tag"):
                f["bold"] = True
                f["color"] = {"tag": "047857", "story-tag": "1D4ED8", "warn-tag": "B45309"}[cls]
            elif "font-size:16pt" in attrs.get("style", ""):
                f["size"], f["bold"], f["font"] = 16, True, "Arial"
        return f

    def _flush(self):
        if self.block is None:
            return
        tag, attrs = self.block
        cls = attrs.get("class", "")
        style = attrs.get("style", "")
        text = "".join(self.runs)
        self.runs, self.block = [], None
        ppr = ""
        if tag in ("h1", "h2", "h3"):
            ppr += f'<w:pStyle w:val="Heading{tag[1]}"/>'
        if "page-break-before" in style or (tag == "h1" and self.pending_break is not None):
            ppr += "<w:pageBreakBefore/>"
        if tag == "li":
            ppr += '<w:pStyle w:val="ListBullet"/>'
        if cls in ("fig", "cap"):
            ppr += '<w:jc w:val="center"/>'
        if cls == "fig":
            ppr += "<w:keepNext/>"
        if re.sub(r"<[^>]+>", "", text).strip() == "[[TOC]]":
            self._emit(toc_xml(TOC_ENTRIES))
            return
        if cls == "cap":
            text = text.replace("<w:rPr>", "<w:rPr><w:color w:val=\"64748B\"/><w:sz w:val=\"19\"/>", )
            text = text.replace("<w:r><w:t", "<w:r><w:rPr><w:color w:val=\"64748B\"/>"
                                "<w:sz w:val=\"19\"/></w:rPr><w:t")
        if cls == "cover-title":
            text = text.replace("<w:r><w:t", '<w:r><w:rPr><w:rFonts w:ascii="Arial" '
                                'w:hAnsi="Arial"/><w:b/><w:sz w:val="56"/></w:rPr><w:t')
        if cls in ("cover-eyebrow", "cover-sub"):
            size = 22 if cls == "cover-eyebrow" else 28
            col = "047857" if cls == "cover-eyebrow" else "475569"
            text = text.replace("<w:r><w:t", f'<w:r><w:rPr><w:color w:val="{col}"/>'
                                f'<w:sz w:val="{size}"/></w:rPr><w:t')
        self._emit(f"<w:p><w:pPr>{ppr}</w:pPr>{text}</w:p>")

    def _emit(self, xml):
        if self.cell is not None:
            self.cell.append(xml)
        else:
            self.body.append(xml)

    def _image(self, src, width_px):
        path = HERE / src
        w, h = png_size(path)
        cx = int(width_px) * EMU_PER_PX
        cy = int(cx * h / w)
        n = len(self.media) + 1
        name = f"image{n}.png"
        self.media.append((name, path.read_bytes()))
        rid = f"rIdImg{n}"
        self.rels.append(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/'
                         f'officeDocument/2006/relationships/image" Target="media/{name}"/>')
        return (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
                f'<wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{n}" name="Picture {n}"/>'
                f'<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                f'<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                f'<pic:nvPicPr><pic:cNvPr id="{n}" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr>'
                f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch>'
                f'</pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" '
                f'cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
                f'</pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>')

    # ── parser callbacks ──
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("style", "title", "head"):
            self.skip += 1
            return
        if tag in ("p", "h1", "h2", "h3", "li"):
            self._flush()
            self.block = (tag, attrs)
        elif tag in ("b", "i", "span"):
            self.fmt.append((tag, attrs))
        elif tag == "br":
            if self.block is None:
                self.block = ("p", {})
            self.runs.append("<w:r><w:br/></w:r>")
        elif tag == "img":
            if self.block is None:
                self.block = ("p", {"class": "fig"})
            self.runs.append(self._image(attrs["src"], attrs.get("width", "620")))
        elif tag == "table":
            self._flush()
            self.table = {"cls": attrs.get("class", ""), "rows": []}
        elif tag == "tr":
            self.table["rows"].append([])
        elif tag in ("td", "th"):
            self.cell, self.cell_is_th = [], tag == "th"
            self.block = ("p", {})
            if tag == "th":
                self.fmt.append(("b", {}))

    def handle_endtag(self, tag):
        if tag in ("style", "title", "head"):
            self.skip -= 1
            return
        if tag in ("p", "h1", "h2", "h3", "li"):
            self._flush()
        elif tag in ("b", "i", "span"):
            for k in range(len(self.fmt) - 1, -1, -1):
                if self.fmt[k][0] == tag:
                    del self.fmt[k]
                    break
        elif tag in ("td", "th"):
            self._flush()
            if tag == "th":
                self.fmt.pop()
            self.table["rows"][-1].append((self.cell_is_th, self.cell or ["<w:p/>"]))
            self.cell = None
        elif tag == "table":
            self._table()
            self.table = None

    def handle_data(self, data):
        if self.skip:
            return
        if not data.strip():
            if self.runs and data:
                self.runs.append(run(" "))
            return
        if self.block is None:
            self.block = ("p", {})
        f = self._fmt()
        txt = " ".join(unescape(data).split())
        if data[:1].isspace():
            txt = " " + txt
        if data[-1:].isspace():
            txt += " "
        self.runs.append(run(txt, **f))

    def _table(self):
        cls, rows = self.table["cls"], self.table["rows"]
        ncols = max(len(r) for r in rows)
        border = "CBD5E1"
        fill_head = "ECFDF5"
        if cls in BOX:
            fill, border = BOX[cls]
        widths = [TEXT_W // ncols] * ncols
        if cls == "grid" and ncols >= 3:
            # first column narrower, the rest share the remainder
            first = int(TEXT_W * (0.08 if ncols == 5 else 0.24))
            rest = (TEXT_W - first) // (ncols - 1)
            widths = [first] + [rest] * (ncols - 1)
        grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
        b = "".join(f'<w:{s} w:val="single" w:sz="6" w:color="{border}"/>'
                    for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        out = [f'<w:tbl><w:tblPr><w:tblW w:w="{TEXT_W}" w:type="dxa"/><w:tblBorders>{b}'
               f'</w:tblBorders><w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="70" '
               f'w:type="dxa"/><w:left w:w="110" w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/>'
               f'<w:right w:w="110" w:type="dxa"/></w:tblCellMar></w:tblPr>'
               f'<w:tblGrid>{grid}</w:tblGrid>']
        for r in rows:
            header = all(th for th, _ in r)
            out.append("<w:tr>" + ("<w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>" if header
                                   else "<w:trPr><w:cantSplit/></w:trPr>"))
            for i, (th, paras) in enumerate(r):
                shade = fill_head if th else (BOX[cls][0] if cls in BOX else None)
                shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>' if shade else ""
                w = widths[i] if i < len(widths) else widths[-1]
                body = "".join(paras).replace("<w:pPr></w:pPr>",
                                              '<w:pPr><w:spacing w:after="40"/></w:pPr>')
                if cls == "grid":
                    body = body.replace('<w:t xml:space="preserve">',
                                        '<w:t xml:space="preserve">').replace(
                        "<w:r><w:t", '<w:r><w:rPr><w:sz w:val="19"/></w:rPr><w:t')
                out.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{shd}</w:tcPr>'
                           f'{body}</w:tc>')
            out.append("</w:tr>")
        out.append("</w:tbl>")
        self.body.append("".join(out))
        self.body.append('<w:p><w:pPr><w:spacing w:after="60"/></w:pPr></w:p>')


STYLES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/>
<w:color w:val="{INK}"/><w:sz w:val="22"/><w:szCs w:val="22"/><w:lang w:val="en-IN"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/>
<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/>
<w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:b/>
<w:color w:val="{GREEN}"/><w:sz w:val="36"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/>
<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="80"/>
<w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:b/>
<w:color w:val="{INK}"/><w:sz w:val="27"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/>
<w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="160" w:after="60"/>
<w:outlineLvl w:val="2"/></w:pPr><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:b/>
<w:color w:val="334155"/><w:sz w:val="23"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/><w:basedOn w:val="Normal"/>
<w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr><w:spacing w:after="40"/>
<w:ind w:left="360" w:hanging="260"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="TOC1"><w:name w:val="toc 1"/><w:basedOn w:val="Normal"/>
<w:pPr><w:tabs><w:tab w:val="right" w:leader="dot" w:pos="9638"/></w:tabs><w:spacing w:before="80" w:after="40"/></w:pPr><w:rPr><w:b/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="TOC2"><w:name w:val="toc 2"/><w:basedOn w:val="Normal"/>
<w:pPr><w:tabs><w:tab w:val="right" w:leader="dot" w:pos="9638"/></w:tabs><w:spacing w:after="30"/><w:ind w:left="240"/></w:pPr></w:style>
<w:style w:type="table" w:default="1" w:styleId="TableNormal"><w:name w:val="Normal Table"/>
<w:tblPr><w:tblCellMar><w:left w:w="108" w:type="dxa"/><w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style>
</w:styles>'''

NUMBERING = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>
<w:lvlText w:val="•"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="360" w:hanging="260"/></w:pPr>
<w:rPr><w:color w:val="047857"/></w:rPr></w:lvl></w:abstractNum>
<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'''

FOOTER = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:pPr><w:jc w:val="center"/></w:pPr>
<w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="18"/></w:rPr><w:t xml:space="preserve">OrderFlow Sentinel · Architecture Document v2.3 · page </w:t></w:r>
<w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="begin"/></w:r>
<w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="18"/></w:rPr><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>
<w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="separate"/></w:r>
<w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="18"/></w:rPr><w:t>1</w:t></w:r>
<w:r><w:rPr><w:color w:val="64748B"/><w:sz w:val="18"/></w:rPr><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>'''

SETTINGS = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
</w:settings>'''


def build():
    d = Doc()
    d.feed(SRC.read_text(encoding="utf-8"))
    d._flush()
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
          'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
          'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
    sect = (f'<w:sectPr><w:footerReference w:type="default" r:id="rIdFooter"/>'
            f'<w:pgSz w:w="{PAGE_W}" w:h="16838"/><w:pgMar w:top="{MARGIN}" w:right="{MARGIN}" '
            f'w:bottom="{MARGIN}" w:left="{MARGIN}" w:header="567" w:footer="567" w:gutter="0"/>'
            f'</w:sectPr>')
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}>'
                f'<w:body>{"".join(d.body)}{sect}</w:body></w:document>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns='
            '"http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/styles" Target="styles.xml"/>'
            '<Relationship Id="rIdNum" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/numbering" Target="numbering.xml"/>'
            '<Relationship Id="rIdSettings" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/settings" Target="settings.xml"/>'
            '<Relationship Id="rIdFooter" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/footer" Target="footer1.xml"/>' + "".join(d.rels) +
            "</Relationships>")
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns='
             '"http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
             'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
             '<Default Extension="png" ContentType="image/png"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.'
             'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.'
             'openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             '<Override PartName="/word/numbering.xml" ContentType="application/vnd.'
             'openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
             '<Override PartName="/word/settings.xml" ContentType="application/vnd.'
             'openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
             '<Override PartName="/word/footer1.xml" ContentType="application/vnd.'
             'openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
             '<Override PartName="/docProps/core.xml" ContentType="application/vnd.'
             'openxmlformats-package.core-properties+xml"/></Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns='
                 '"http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
                 '2006/relationships/officeDocument" Target="word/document.xml"/>'
                 '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/'
                 'relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                 '</Relationships>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>OrderFlow Sentinel: '
            'Architecture Document</dc:title><dc:creator>Team Power House</dc:creator>'
            '</cp:coreProperties>')
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("word/document.xml", document)
        z.writestr("word/_rels/document.xml.rels", rels)
        z.writestr("word/styles.xml", STYLES)
        z.writestr("word/numbering.xml", NUMBERING)
        z.writestr("word/settings.xml", SETTINGS)
        z.writestr("word/footer1.xml", FOOTER)
        for name, data in d.media:
            z.writestr(f"word/media/{name}", data)
    print(f"Saved {OUT} ({len(d.media)} pictures)")


if __name__ == "__main__":
    build()
