# docs/pitch/build_pitch.py
# Builds the 5-slide Stage 2 pitch deck: docs/OrderFlow_Sentinel_Pitch.pptx
#
#   py docs/pitch/build_pitch.py            (or: py docs/pitch/build_pitch.py other.pptx)
#
# One function per slide; shared colours and helpers at the top, so the look
# stays consistent as slides are added.

import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

OUT = Path(__file__).resolve().parent.parent / "OrderFlow_Sentinel_Pitch.pptx"

# Palette: deep navy dominates, emerald = "recovered / healthy", coral = "failed hop"
NAVY = RGBColor(0x0B, 0x12, 0x20)
CARD = RGBColor(0x16, 0x21, 0x35)
LINE = RGBColor(0x33, 0x41, 0x55)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
MUTED = RGBColor(0x94, 0xA3, 0xB8)
SOFT = RGBColor(0xCB, 0xD5, 0xE1)
EMERALD = RGBColor(0x10, 0xB9, 0x81)
CORAL = RGBColor(0xF8, 0x71, 0x71)
AMBER = RGBColor(0xF5, 0x9E, 0x0B)     # "a person decides"
SKY = RGBColor(0x38, 0xBD, 0xF8)       # "undone" (compensation)

HEAD = "Arial"
BODY = "Calibri"

TEAM = "Team Power House"
MEMBERS = [("T. Jaswanth Kumar Reddy", "JR"), ("Sk. Sana Saniya Banu", "SB"),
           ("A. Lakshmi Sindhura", "LS"), ("A. Rajeshwari", "AR")]


# ── helpers ──────────────────────────────────────────────────────────────────
def name_width(t, size, font="calibrib.ttf"):
    """Width of bold Calibri text in inches (Windows font; estimate elsewhere)."""
    try:
        from PIL import ImageFont
        f = ImageFont.truetype(font, size * 10)
        return f.getlength(t) / 10 / 72
    except Exception:
        return len(t) * size * 0.52 / 72


# ──────────────────────────────────────────────────────────────────
def background(slide, color):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def text(slide, x, y, w, h, runs, size=16, color=WHITE, font=BODY, bold=False,
         align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, spacing=None, name=None):
    """A text box with no inner padding. `runs` is a string or [(text, {overrides})]."""
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        box.name = name
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = align
    for t, o in ([(runs, {})] if isinstance(runs, str) else runs):
        r = p.add_run()
        r.text = t
        f = r.font
        f.name = o.get("font", font)
        f.size = Pt(o.get("size", size))
        f.bold = o.get("bold", bold)
        f.color.rgb = o.get("color", color)
        sp = o.get("spacing", spacing)
        if sp is not None:           # character spacing in 1/100 pt
            r._r.get_or_add_rPr().set("spc", str(sp))
    return box


def shape(slide, kind, x, y, w, h, fill=None, line=None, line_w=1.0, name=None):
    s = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        s.name = name
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(line_w)
    s.shadow.inherit = False
    return s


# ── animations ───────────────────────────────────────────────────────────────
# python-pptx has no animation API, so the click sequence is written as the
# slide's <p:timing> XML. Each click is a list of steps:
#   (shape, effect, delay_ms, duration_ms)
#   effect: "fade" | "float" | "wipe" (left to right) | "wipe_down" (top to bottom)
# Animated shapes start hidden in the slide show; the editing view shows the
# final state of the slide.
_PRESET = {"fade": (10, 0), "float": (42, 0), "wipe": (22, 8), "wipe_down": (22, 1)}
_FILTER = {"wipe": "wipe(left)", "wipe_down": "wipe(down)"}


def _effect_xml(ids, spid, effect, delay, dur, node):
    pid, sub = _PRESET[effect]
    tgt = f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
    parts = [f'<p:set><p:cBhvr><p:cTn id="{next(ids)}" dur="1" fill="hold"><p:stCondLst>'
             f'<p:cond delay="0"/></p:stCondLst></p:cTn>{tgt}<p:attrNameLst>'
             f'<p:attrName>style.visibility</p:attrName></p:attrNameLst></p:cBhvr>'
             f'<p:to><p:strVal val="visible"/></p:to></p:set>']
    flt = _FILTER.get(effect, "fade")
    parts.append(f'<p:animEffect transition="in" filter="{flt}"><p:cBhvr>'
                 f'<p:cTn id="{next(ids)}" dur="{dur}"/>{tgt}</p:cBhvr></p:animEffect>')
    if effect == "float":                       # drift up into place while fading in
        for attr, frm in (("ppt_x", "#ppt_x"), ("ppt_y", "#ppt_y+.06")):
            parts.append(
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr><p:cTn id="{next(ids)}" '
                f'dur="{dur}" fill="hold"/>{tgt}<p:attrNameLst><p:attrName>{attr}</p:attrName>'
                f'</p:attrNameLst></p:cBhvr><p:tavLst><p:tav tm="0"><p:val><p:strVal val="{frm}"/>'
                f'</p:val></p:tav><p:tav tm="100000"><p:val><p:strVal val="#{attr}"/></p:val>'
                f'</p:tav></p:tavLst></p:anim>')
    return (f'<p:par><p:cTn id="{next(ids)}" presetID="{pid}" presetClass="entr" '
            f'presetSubtype="{sub}" fill="hold" grpId="0" nodeType="{node}"><p:stCondLst>'
            f'<p:cond delay="{delay}"/></p:stCondLst><p:childTnLst>{"".join(parts)}'
            f'</p:childTnLst></p:cTn></p:par>')


def animate(slide, clicks):
    """Write the click-by-click entrance sequence for this slide."""
    from itertools import count
    from lxml import etree
    ids = count(3)
    out, built = [], []
    for steps in clicks:
        inner = []
        for n, (shp, effect, delay, dur) in enumerate(steps):
            node = "clickEffect" if n == 0 else "withEffect"
            inner.append(_effect_xml(ids, shp.shape_id, effect, delay, dur, node))
            if not hasattr(shp, "begin_x"):      # connectors have no build entry
                built.append(shp.shape_id)
        out.append(f'<p:par><p:cTn id="{next(ids)}" fill="hold"><p:stCondLst>'
                   f'<p:cond delay="indefinite"/></p:stCondLst><p:childTnLst>'
                   f'<p:par><p:cTn id="{next(ids)}" fill="hold"><p:stCondLst><p:cond delay="0"/>'
                   f'</p:stCondLst><p:childTnLst>{"".join(inner)}</p:childTnLst></p:cTn></p:par>'
                   f'</p:childTnLst></p:cTn></p:par>')
    bld = "".join(f'<p:bldP spid="{i}" grpId="0" animBg="1"/>' for i in dict.fromkeys(built))
    xml = (f'<p:timing xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
           f'<p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">'
           f'<p:childTnLst><p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" '
           f'nodeType="mainSeq"><p:childTnLst>{"".join(out)}</p:childTnLst></p:cTn>'
           f'<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl>'
           f'</p:cond></p:prevCondLst><p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl>'
           f'<p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst></p:seq></p:childTnLst></p:cTn>'
           f'</p:par></p:tnLst><p:bldLst>{bld}</p:bldLst></p:timing>')
    slide._element.append(etree.fromstring(xml))


def no_margins(tf):
    for m in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, m, 0)


# ── slide 1: title ───────────────────────────────────────────────────────────
def slide_title(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])        # blank
    background(s, NAVY)

    # Event line
    event = text(s, 0.7, 0.6, 8.0, 0.3,
         "JATAYU SEASON 6   ·   STAGE 2   ·   USE CASE 1",
         size=13, color=EMERALD, bold=True, spacing=200, name="Event")

    # Team name: the thing to remember
    by = text(s, 0.7, 1.15, 7.6, 0.35, "PRESENTED BY", size=12, color=MUTED,
         bold=True, spacing=300, name="Team label")
    team = text(s, 0.7, 1.45, 7.6, 1.0, TEAM, size=58, font=HEAD, bold=True,
         name="Team name")

    # Product title + tagline
    title = text(s, 0.7, 2.75, 7.6, 0.6, "OrderFlow Sentinel", size=32, font=HEAD,
         bold=True, color=EMERALD, name="Title")
    tagline = text(s, 0.7, 3.35, 7.6, 0.45, "Self-healing AI for order and API failures",
         size=20, color=SOFT, name="Tagline")

    # Problem card
    cx, cy, cw, ch = 8.55, 0.6, 4.1, 2.85
    card = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, cx, cy, cw, ch, fill=CARD, name="Problem card")
    card.adjustments[0] = 0.06
    plabel = text(s, cx + 0.35, cy + 0.32, cw - 0.7, 0.3, "THE PROBLEM", size=12,
         color=CORAL, bold=True, spacing=300, name="Problem label")
    pbody = text(s, cx + 0.35, cy + 0.72, cw - 0.7, 1.9,
         "Every order passes through six connected systems. When one API call "
         "fails, slows down or is rejected, the order stalls silently. Teams find "
         "out hours later and fix it by hand, while revenue leaks and SLAs are missed.",
         size=15, color=SOFT, name="Problem statement")

    # The order journey: six hops across the slide, one failing
    hops = ["Gateway API", "Order Management Service", "Inventory", "Payment",
            "Provisioning / Shipping", "Notification"]
    failing = "Payment"
    size, d, py = 12, 0.4, 4.3
    widths = [name_width(h, size, "calibri.ttf") + 0.15 for h in hops]
    first, last = 0.7 + widths[0] / 2, 12.65 - widths[-1] / 2   # outer labels on the margins
    step = (last - first) / (len(hops) - 1)
    assert all(step - (a + b) / 2 > 0.15 for a, b in zip(widths, widths[1:])),         "pipeline labels would overlap"
    cy_line, th = py + d / 2, 0.035                     # line centre, line thickness
    base_line = shape(s, MSO_SHAPE.RECTANGLE, first, cy_line - th / 2, last - first, th,
                      fill=LINE, name="Journey line")
    centres = [first + i * step for i in range(len(hops))]
    base = []                                            # (dot, label) per hop
    for i, hop in enumerate(hops):
        x, lw = centres[i], widths[i]
        dot = shape(s, MSO_SHAPE.OVAL, x - d / 2, py, d, d, fill=NAVY, line=EMERALD,
                    line_w=2, name=f"Hop {hop}")
        lab = text(s, x - lw / 2, py + d + 0.12, lw, 0.3, hop, size=size, color=SOFT,
                   align=PP_ALIGN.CENTER, name=f"Hop label {hop}")
        base.append((dot, lab))

    # The walk: one click per hop until the failing one. Each step lights the line
    # up to the hop, fills its dot and highlights its label (covering the plain one).
    walk = []
    for i, hop in enumerate(hops[:hops.index(failing) + 1]):
        bad = hop == failing
        col = CORAL if bad else EMERALD
        x, lw = centres[i], widths[i]
        seg = None
        if i:
            seg = shape(s, MSO_SHAPE.RECTANGLE, centres[i - 1] + d / 2, cy_line - th * 0.8,
                        x - centres[i - 1] - d, th * 1.6, fill=col, name=f"Walk line {hop}")
        lit = shape(s, MSO_SHAPE.OVAL, x - d / 2, py, d, d, fill=col, line=col, line_w=2,
                    name=f"Walk dot {hop}")
        if bad:
            no_margins(lit.text_frame)
            lit.text_frame.text = "!"
            lit.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
            r = lit.text_frame.paragraphs[0].runs[0]
            r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(15), True, NAVY, HEAD
        hl = text(s, x - lw / 2 - 0.05, py + d + 0.12, lw + 0.1, 0.3, hop, size=size,
                  color=col, bold=True, align=PP_ALIGN.CENTER, name=f"Walk label {hop}")
        hl.fill.solid()
        hl.fill.fore_color.rgb = NAVY
        walk.append((seg, lit, hl))

    # Team members: one row, each name on one line, even gaps between them
    mlabel = text(s, 0.7, 5.6, 6.0, 0.3, "TEAM MEMBERS", size=12, color=MUTED, bold=True,
         spacing=300, name="Members label")
    badge, pad, size = 0.62, 0.16, 15
    widths = [name_width(n, size) + 0.1 for n, _ in MEMBERS]
    gap = (12.65 - 0.7 - sum(widths) - len(MEMBERS) * (badge + pad)) / (len(MEMBERS) - 1)
    x, members = 0.7, []
    for i, ((name, initials), w) in enumerate(zip(MEMBERS, widths)):
        c = shape(s, MSO_SHAPE.OVAL, x, 6.0, badge, badge, fill=CARD, line=EMERALD,
                  line_w=1.5, name=f"Member {i + 1} badge")
        tf = c.text_frame
        for m in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
            setattr(tf, m, 0)
        tf.text = initials
        tf.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = tf.paragraphs[0].runs[0]
        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(14), True, EMERALD, HEAD
        nm = text(s, x + badge + pad, 6.0, w, badge, name, size=size, color=WHITE,
             bold=True, anchor=MSO_ANCHOR.MIDDLE, name=f"Member {i + 1} name")
        members.append((c, nm))
        x += badge + pad + w + gap

    # Click sequence (the slide starts empty)
    clicks = [
        [(event, "float", 0, 700)],                                         # 1 event
        [(by, "float", 0, 600), (team, "float", 250, 900)],                 # 2 team name
        [(title, "float", 0, 700), (tagline, "float", 300, 700)],           # 3 title
        [(card, "fade", 0, 600), (plabel, "fade", 200, 500),                # 4 problem
         (pbody, "fade", 450, 900)],
        [(base_line, "wipe", 0, 900)]                                       # 5 pipeline
        + [st for i, (dot, lab) in enumerate(base)
           for st in ((dot, "fade", 150 * i, 400), (lab, "fade", 150 * i + 100, 400))],
    ]
    for seg, lit, hl in walk:                                               # 6-9 the walk
        steps = [(seg, "wipe", 0, 500)] if seg else []
        start = 450 if seg else 0
        clicks.append(steps + [(lit, "fade", start, 400), (hl, "fade", start, 400)])
    clicks.append([(mlabel, "float", 0, 600)])                              # 10 members
    for c, nm in members:                                                   # 11-14 one each
        clicks.append([(c, "float", 0, 600), (nm, "float", 150, 600)])
    animate(s, clicks)

    s.notes_slide.notes_text_frame.text = (
        "CLICKS: 1 event · 2 team name · 3 title · 4 problem · 5 order journey · "
        "6 Gateway API · 7 Order Management · 8 Inventory · 9 Payment fails · "
        "10 Team members · 11-14 one member each.\n\n"
        "Good morning. We are Team Power House, and this is OrderFlow Sentinel, "
        "our solution for Use case 1 of Jatayu Season 6. "
        "The problem: every order passes through six connected systems, and when one "
        "of them fails, slows down or rejects the order, nobody notices until the "
        "customer calls.\n\n"
        "Take a customer buying a laptop. The order comes in through the gateway API, "
        "the order management service records it, inventory reserves the laptop, "
        "and then the payment call fails. The order stops there: nothing is shipped, "
        "no confirmation is sent, and the customer does not know whether they paid. "
        "Today someone finds this hours later and fixes it by hand.\n\n"
        "We are four: [introduce each member as they appear].")


# ── slide 2: how Sentinel works + the 21 problems ────────────────────────────
STEPS = [
    ("Detect", "Every service reports each step. A failed call, a rejection or a "
               "stuck stage is caught in 0.07 s, while the order is still running."),
    ("Diagnose", "The AI reads the order's timeline and names the failing hop, the "
                 "cause, the evidence and how confident it is."),
    ("Decide", "The policy engine, not the AI, decides by risk: fix it, fix it and "
               "inform the owner, or ask a person one YES/NO question."),
    ("Recover", "Retry, reroute, refresh a login, fix the address, use another "
                "warehouse or rebook the install, through the services' own APIs."),
    ("Verify", "Confirms the order completed and tells the customer and the owner. "
               "Only very risky cases wait for a person's YES."),
]

# The scenarios, in business-value order, with their business names: read from the
# dashboard's own catalogue (simulator/scenarios.py) so the slide never drifts from it.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from simulator.scenarios import SCENARIOS  # noqa: E402

OUTCOME_LEVEL = {"auto": "auto", "inform": "inform", "approve": "ask"}
PROBLEMS = [(sc["short"], sc["response"], OUTCOME_LEVEL[sc["outcome"]], sc["value"])
            # (name, response, level, value tier)
            for sc in sorted(SCENARIOS, key=lambda x: x["value_rank"])]
LEVEL_COLOUR = {"auto": EMERALD, "inform": SKY, "ask": AMBER}



def slide_how(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, NAVY)

    eyebrow = text(s, 0.7, 0.6, 8.0, 0.3, "HOW IT WORKS", size=13, color=EMERALD,
                   bold=True, spacing=200, name="Eyebrow")
    title = text(s, 0.7, 0.9, 12.0, 0.65, "How Sentinel heals an order", size=34,
                 font=HEAD, bold=True, name="Title")

    # ── left: the five steps as a vertical pipeline ──
    lx, top, pitch, d = 0.7, 2.05, 0.98, 0.42
    sub_l = text(s, lx, 1.72, 5.5, 0.3, "FIVE STEPS, ABOUT 3 SECONDS", size=12,
                 color=MUTED, bold=True, spacing=300, name="Steps label")
    cx = lx + d / 2
    th = 0.035
    rail = shape(s, MSO_SHAPE.RECTANGLE, cx - th / 2, top + d / 2, th,
                 pitch * (len(STEPS) - 1), fill=LINE, name="Steps line")
    nodes, lit, segs, expl = [], [], [], []
    for i, (name, how) in enumerate(STEPS):
        y = top + i * pitch
        n = shape(s, MSO_SHAPE.OVAL, lx, y, d, d, fill=NAVY, line=EMERALD, line_w=2,
                  name=f"Step {name}")
        lab = text(s, lx + d + 0.25, y - 0.03, 4.6, 0.3, name, size=18, font=HEAD,
                   bold=True, name=f"Step name {name}")
        nodes.append((n, lab))
        if i:
            segs.append(shape(s, MSO_SHAPE.RECTANGLE, cx - th * 0.8, y - pitch + d,
                              th * 1.6, pitch - d, fill=EMERALD, name=f"Step line {name}"))
        else:
            segs.append(None)
        on = shape(s, MSO_SHAPE.OVAL, lx, y, d, d, fill=EMERALD, line=EMERALD, line_w=2,
                   name=f"Step lit {name}")
        no_margins(on.text_frame)
        on.text_frame.text = str(i + 1)
        on.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = on.text_frame.paragraphs[0].runs[0]
        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(14), True, NAVY, HEAD
        lit.append(on)
        expl.append(text(s, lx + d + 0.25, y + 0.3, 4.75, 0.6, how, size=13, color=SOFT,
                         name=f"Step how {name}"))

    # ── right: the problems, 2 columns (an odd last one spans both) ──
    rx, rw, gx = 6.85, 5.8, 0.12
    cw = (rw - gx) / 2
    sub_r = text(s, rx, 1.72, 2.6, 0.3, "BY BUSINESS VALUE", size=12, color=MUTED,
                 bold=True, spacing=300, name="Problems label")
    count = {lv: sum(1 for _, _, x, _ in PROBLEMS if x == lv) for lv in LEVEL_COLOUR}
    legend = text(s, rx + 2.3, 1.72, rw - 2.3, 0.3,
                  [("●  ", {"color": EMERALD}), (f"Fixes ({count['auto']})", {}),
                   ("    ●  ", {"color": SKY}), (f"Fixes + informs ({count['inform']})", {}),
                   ("    ●  ", {"color": AMBER}), (f"Asks ({count['ask']})", {})],
                  size=11, color=SOFT, align=PP_ALIGN.RIGHT, name="Legend")
    # Grouped by value tier, biggest value at the top: each tier is a 2-column block
    # (an odd last card spans both), Critical cards are taller, a label sits at the left.
    tiers = []
    for k, item in enumerate(PROBLEMS):
        if not tiers or tiers[-1][0] != item[3]:
            tiers.append((item[3], []))
        tiers[-1][1].append(k)
    tw = cw - 0.5
    big = {"Critical"}
    def size_of(tier):                                      # (title, response) point sizes
        return (13, 11) if tier in big else (11, 9.5)
    for t, a, _, tier in PROBLEMS:
        ts, rs = size_of(tier)
        assert name_width(t, ts) <= tw and name_width(a, rs, "calibri.ttf") <= tw, t
    row_h = {"Critical": 0.44}
    gap_row, gap_tier, gy = 0.04, 0.12, 2.06
    tier_colour = {"Critical": CORAL, "High": SOFT, "Medium": MUTED, "Low": MUTED}
    cards, tier_marks, y = [], {}, gy
    for tier, ks in tiers:
        ch = row_h.get(tier, 0.36)
        nrows = (len(ks) + 1) // 2
        block_h = nrows * ch + (nrows - 1) * gap_row
        # label: a thin bracket line plus the tier name turned on its side
        bx = rx - 0.13
        bar = shape(s, MSO_SHAPE.RECTANGLE, bx, y, 0.03, block_h, fill=tier_colour[tier],
                    name=f"Tier {tier} line")
        lab = text(s, bx - 0.04 - block_h / 2 - 0.14, y + block_h / 2 - 0.14, block_h, 0.28,
                   tier.upper(), size=9 if block_h > 0.5 else 8, color=tier_colour[tier],
                   bold=True, spacing=150, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE,
                   name=f"Tier {tier} label")
        lab.rotation = 270
        tier_marks[ks[0]] = (bar, lab)
        ts, rs = size_of(tier)
        for j, k in enumerate(ks):
            prob, act, lv, _ = PROBLEMS[k]
            row, col = divmod(j, 2)
            x, yy = rx + col * (cw + gx), y + row * (ch + gap_row)
            wide = len(ks) % 2 == 1 and j == len(ks) - 1
            c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, yy, rw if wide else cw, ch,
                      fill=CARD, line=CORAL if tier in big else None, line_w=1,
                      name=f"Problem {k + 1} card")
            c.adjustments[0] = 0.14
            num = text(s, x + 0.12, yy, 0.32, ch, f"{k + 1:02d}", size=11 if tier in big else 10,
                       color=LEVEL_COLOUR[lv], bold=True, anchor=MSO_ANCHOR.MIDDLE,
                       name=f"Problem {k + 1} number")
            body = s.shapes.add_textbox(Inches(x + 0.45), Inches(yy), Inches(tw), Inches(ch))
            body.name = f"Problem {k + 1} text"
            tf = body.text_frame
            tf.word_wrap = True
            no_margins(tf)
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            for i, (t, sz, colr, b) in enumerate(((prob, ts, WHITE, True), (act, rs, MUTED, False))):
                para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                run = para.add_run()
                run.text = t
                run.font.name, run.font.size, run.font.bold = BODY, Pt(sz), b
                run.font.color.rgb = colr
            cards.append((k, c, num, body))
        y += block_h + gap_tier
    assert y - gap_tier <= 6.98, y

    # ── click sequence (the slide starts empty) ──
    clicks = [
        [(eyebrow, "float", 0, 600), (title, "float", 200, 800)],          # 1 title
        [(sub_l, "fade", 0, 400), (rail, "wipe_down", 0, 900)]              # 2 the steps
        + [st for i, (n, lab) in enumerate(nodes)
           for st in ((n, "fade", 150 * i, 400), (lab, "fade", 150 * i + 100, 400))],
    ]
    for seg, on, ex in zip(segs, lit, expl):                                # 3-7 each step
        steps = [(seg, "wipe_down", 0, 400)] if seg else []
        start = 350 if seg else 0
        clicks.append(steps + [(on, "fade", start, 400), (ex, "float", start + 150, 600)])
    clicks.append([(sub_r, "fade", 0, 400), (legend, "fade", 200, 500)])   # 8 problems
    for k, c, num, body in cards:                                           # 9+ one each
        step = [(c, "float", 0, 500), (num, "float", 0, 500), (body, "float", 0, 500)]
        if k in tier_marks:                          # a tier's label comes with its first card
            bar, lab = tier_marks[k]
            step = [(bar, "wipe_down", 0, 400), (lab, "fade", 0, 400)] + step
        clicks.append(step)
    animate(s, clicks)

    s.notes_slide.notes_text_frame.text = (
        "CLICKS: 1 title · 2 the five steps · 3 Detect · 4 Diagnose · 5 Decide · "
        f"6 Recover · 7 Verify · 8 the {len(PROBLEMS)} problems · 9-{8 + len(PROBLEMS)} one problem each (a tier label comes with its first card).\n\n"
        "Back to the laptop order that failed at payment.\n"
        "Detect: payment's own event says it returned a 504; Sentinel sees it in under a "
        "tenth of a second.\n"
        "Diagnose: the AI reads that order's timeline: payment timed out, nothing was "
        "charged twice, it is a temporary blip.\n"
        "Decide: the policy engine checks the rules: a retry is safe, because every "
        "retry carries the same idempotency key.\n"
        "Recover: Sentinel retries; the payment goes through.\n"
        "Verify: the order reaches shipping and notification, and every step is in the "
        "audit trail. About three seconds in total.\n\n"
        "The same loop handles 21 scenarios, ranked by business value and grouped in four tiers: "
        "Critical at the top, then High, Medium and Low. Number 1 puts the most "
        "money or customer trust at risk. Green ones "
        "Sentinel simply fixes. Blue ones it fixes and then tells the person responsible, "
        "like a good operator would. Amber are the only cases it stops for: a large credit "
        "overage (a credit limit breach), where Finance gets one clear YES/NO question with a "
        "recommendation; and number 5, an unclassified exception: an error nobody planned for. "
        "Sentinel still catches it, the AI explains it, but with "
        "no rule and no policy it never guesses: the on-call engineer gets one YES/NO question.")


# ── slide 3: the architecture, walked through one laptop order ───────────────
def card(s, x, y, w, h, head, sub, head_size=12.5, sub_size=10.5, fill=CARD, name=""):
    """Rounded card with a bold heading and a muted line under it."""
    c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, fill=fill, line=LINE,
              line_w=0.75, name=f"{name} card")
    c.adjustments[0] = 0.14
    box = s.shapes.add_textbox(Inches(x + 0.12), Inches(y + 0.04), Inches(w - 0.24),
                               Inches(h - 0.08))
    box.name = f"{name} text"
    tf = box.text_frame
    tf.word_wrap = True
    no_margins(tf)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    lines = ((head, head_size, WHITE, True),) + (((sub, sub_size, MUTED, False),) if sub else ())
    for j, (t, sz, col, bold) in enumerate(lines):
        para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
        para.alignment = PP_ALIGN.CENTER
        run = para.add_run()
        run.text = t
        run.font.name, run.font.size, run.font.bold = BODY, Pt(sz), bold
        run.font.color.rgb = col
    return c, box


def outline(s, x, y, w, h, color, name, adj=0.14):
    """A coloured border laid over a card: the highlight used in the walk-through."""
    o = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, line=color, line_w=2.75, name=name)
    o.adjustments[0] = adj
    return o


def arrow(s, x1, y1, x2, y2, color=MUTED, dashed=False, head=True, name=None):
    c = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1),
                               Inches(x2), Inches(y2))
    c.line.color.rgb = color
    c.line.width = Pt(1.5)
    if dashed:
        c.line.dash_style = MSO_LINE.DASH
    if head:
        from lxml import etree
        ln = c.line._get_or_add_ln()
        ln.append(etree.fromstring('<a:tailEnd xmlns:a="http://schemas.openxmlformats.org/'
                                   'drawingml/2006/main" type="triangle" w="med" len="med"/>'))
    if name:
        c.name = name
    return c


# (part lit on the left, colour, status, what happens, technology)
WALK = [
    ("gateway", EMERALD, "Gateway API", "✓  Order placed",
     "A customer buys a laptop for ₹72,000. The gateway accepts the order, gives it an "
     "order id and tells Sentinel, so the order's timeline starts.",
     "FastAPI · POST /orders · an idempotency key derived from the order id"),
    ("oms", EMERALD, "Order Management", "✓  Order recorded",
     "The order is saved as 'processing' and passed on. Sentinel knows how long each stage "
     "normally takes, so it starts watching the clock.",
     "POST /order · stage-started and completed events · learned timing baselines"),
    ("stockpay", EMERALD, "Inventory + Payment", "✓  Laptop reserved  ·  ₹72,000 charged",
     "One laptop is reserved at the Mumbai warehouse and the card is charged. Both are now "
     "locked to this order.",
     "POST /check · POST /charge · the payment ledger records the charge against the key"),
    ("ship", CORAL, "Provisioning / Shipping", "✗  No courier this week",
     "A courier strike: nothing can collect the laptop this week. The customer has paid, "
     "the laptop is locked, and the order is stuck.",
     "POST /activate returns a rejection · the event reaches Sentinel"),
    ("sentinel", EMERALD, "Sentinel diagnoses", "Caught in 0.07 s",
     "Sentinel flags it at once. A retry won't help, so it tries to book a later courier "
     "pickup, as an operator would. Nothing is free within 3 days: a refund it is.",
     "Failure detector · Claude → Gemini → rules · courier pickup calendar"),
    ("sentinel", AMBER, "Finance: YES or NO?", "Finance taps YES",
     "₹72,000 is above the automatic refund limit, so Finance gets one question: refund "
     "and cancel, YES or NO? No answer in 15 minutes keeps it on hold. Smaller refunds "
     "need no question.",
     "Risk-based policy · notification centre · safe default"),
    ("undo", SKY, "Undo, in reverse", "↩  Refund  ·  release stock  ·  cancel order",
     "Sentinel undoes the order step by step: refunds ₹72,000, puts the laptop back in "
     "stock, and cancels the order in order management.",
     "Each service's own API, with the same idempotency key, so nothing is refunded twice"),
    ("notify", SKY, "Notification", "✉  Customer told",
     "The customer gets an SMS and an email: order cancelled, ₹72,000 back in 3–5 days. "
     "No call to support, no guessing.",
     "POST /send · Finance and the warehouse informed · all in the audit trail"),
]
TECH = ["Python + FastAPI", "Async HTTP", "Idempotency keys", "Claude → Gemini → rules",
        "Policy engine", "SQLite audit", "HTML/JS dashboard", "Docker"]


def slide_arch(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, NAVY)

    eyebrow = text(s, 0.7, 0.55, 5.4, 0.3, "ARCHITECTURE", size=13, color=EMERALD,
                   bold=True, spacing=200, name="Eyebrow")
    title = text(s, 0.7, 0.82, 5.6, 0.65, "One order, end to end", size=30, font=HEAD,
                 bold=True, name="Title")

    # ── left: the pipeline, top to bottom, with Sentinel beside it ──
    px, pw = 0.7, 3.45                       # pipeline column
    mid = px + pw / 2
    bh, g = 0.56, 0.27                       # box height, vertical gap (arrows)
    ys = [1.75 + i * (bh + g) for i in range(5)]
    sw_ = 2.5                                # single-box width
    half = (pw - 0.2) / 2
    boxes = {
        "gateway": (mid - sw_ / 2, ys[0], sw_, "Gateway API", "POST /orders"),
        "oms": (mid - sw_ / 2, ys[1], sw_, "Order Management", "POST /order"),
        "stock": (px, ys[2], half, "Inventory", "POST /check"),
        "pay": (px + half + 0.2, ys[2], half, "Payment", "POST /charge"),
        "ship": (mid - sw_ / 2, ys[3], sw_, "Provisioning / Shipping", "POST /activate"),
        "notify": (mid - sw_ / 2, ys[4], sw_, "Notification", "POST /send"),
    }
    drawn = {}
    for k, (x, y, w, head, sub) in boxes.items():
        drawn[k] = card(s, x, y, w, bh, head, sub, head_size=12.5, sub_size=10.5, name=k)

    def bottom(k):
        x, y, w, *_ = boxes[k]
        return x + w / 2, y + bh

    def top(k):
        x, y, w, *_ = boxes[k]
        return x + w / 2, y

    links = [("gateway", "oms"), ("oms", "stock"), ("oms", "pay"),
             ("stock", "ship"), ("pay", "ship"), ("ship", "notify")]
    arrows = [arrow(s, *bottom(a), *top(b), name=f"Arrow {a}-{b}") for a, b in links]

    # Sentinel, beside the pipeline: events in, fixes back out
    sx, sw = 4.75, 1.55
    sy, sh = ys[0], ys[4] + bh - ys[0]
    sent = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, sx, sy, sw, sh, fill=CARD, line=EMERALD,
                 line_w=1.5, name="Sentinel")
    sent.adjustments[0] = 0.08
    sent_txt = s.shapes.add_textbox(Inches(sx + 0.12), Inches(sy + 0.14), Inches(sw - 0.24),
                                    Inches(sh - 0.28))
    sent_txt.name = "Sentinel text"
    tf = sent_txt.text_frame
    tf.word_wrap = True
    no_margins(tf)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    parts = [("SENTINEL", 14, EMERALD, True)] + [
        (t, 12.5, SOFT, False) for t in ("Telemetry", "Detector", "AI diagnosis",
                                          "Policy engine", "Recovery", "Notifications",
                                          "Audit trail", "Dashboard")]
    for j, (t, sz, col, bold) in enumerate(parts):
        para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
        para.alignment = PP_ALIGN.CENTER
        para.space_after = Pt(16 if j == 0 else 11)
        run = para.add_run()
        run.text = t
        run.font.name, run.font.size, run.font.bold = BODY, Pt(sz), bold
        run.font.color.rgb = col
    taps = []
    for k in ("gateway", "oms", "pay", "ship", "notify"):
        x, y, w, *_ = boxes[k]
        taps.append(arrow(s, x + w + 0.05, y + bh / 2, sx - 0.05, y + bh / 2, color=LINE,
                          dashed=True, head=False, name=f"Tap {k}"))
    tap_lab = text(s, px + pw + 0.05, ys[2] - 0.29, sx - px - pw - 0.1, 0.25,
                   "events ⇄ fixes", size=10, color=MUTED, align=PP_ALIGN.CENTER,
                   name="Tap label")

    # how we built it: chips that wrap
    tl = text(s, 0.7, 5.88, 5.6, 0.25, "HOW WE BUILT IT", size=11, color=MUTED, bold=True,
              spacing=300, name="Tech label")
    chips, cx, cy = [], 0.7, 6.16
    for t in TECH:
        w = name_width(t, 10.5, "calibri.ttf") + 0.26
        if cx + w > 6.45:
            cx, cy = 0.7, cy + 0.36
        c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, cx, cy, w, 0.28, fill=CARD, line=LINE,
                  line_w=0.75, name=f"Tech {t}")
        c.adjustments[0] = 0.5
        no_margins(c.text_frame)
        c.text_frame.text = t
        c.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = c.text_frame.paragraphs[0].runs[0]
        r.font.size, r.font.color.rgb, r.font.name = Pt(10.5), SOFT, BODY
        chips.append(c)
        cx += w + 0.1
    assert cy + 0.28 <= 6.9, "tech chips run off the slide"

    # ── right: the laptop story, one step per click ──
    rx, rw = 6.75, 12.65 - 6.75
    scen = text(s, rx, 0.55, rw, 0.3, "SCENARIO  ·  A LAPTOP ORDER THAT CAN'T BE DELIVERED",
                size=12, color=AMBER, bold=True, spacing=150, name="Scenario label")
    hook = text(s, rx, 0.86, rw, 0.6, "No courier can deliver it this week. Watch every part "
                "of the system play its role.", size=15, color=SOFT, name="Scenario hook")

    # progress: one dot per step
    n = len(WALK)
    dd, dy = 0.34, 1.75
    dstep = (rw - dd) / (n - 1)
    rail = shape(s, MSO_SHAPE.RECTANGLE, rx + dd / 2, dy + dd / 2 - 0.0175, rw - dd, 0.035,
                 fill=LINE, name="Progress line")
    dots, lit_dots = [], []
    for i in range(n):
        x = rx + i * dstep
        dots.append(shape(s, MSO_SHAPE.OVAL, x, dy, dd, dd, fill=NAVY, line=LINE,
                          line_w=1.5, name=f"Progress {i + 1}"))
        col = WALK[i][1]
        on = shape(s, MSO_SHAPE.OVAL, x, dy, dd, dd, fill=col, line=col, line_w=1.5,
                   name=f"Progress lit {i + 1}")
        no_margins(on.text_frame)
        on.text_frame.text = str(i + 1)
        on.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        r = on.text_frame.paragraphs[0].runs[0]
        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(12), True, NAVY, HEAD
        lit_dots.append(on)

    # step cards: each covers the one before
    ky, kh = 2.35, 4.45
    cards = []
    for i, (part, col, name, status, what, tech) in enumerate(WALK):
        c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, rx, ky, rw, kh, fill=CARD, line=col,
                  line_w=1.5, name=f"Step {i + 1} card")
        c.adjustments[0] = 0.05
        box = s.shapes.add_textbox(Inches(rx + 0.45), Inches(ky + 0.3), Inches(rw - 0.9),
                                   Inches(kh - 0.6))
        box.name = f"Step {i + 1} text"
        tf = box.text_frame
        tf.word_wrap = True
        no_margins(tf)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        rows = [
            (f"STEP {i + 1} OF {n}",
             12, MUTED, True, 6, 300),
            (name, 28, col, True, 4, None),
            (status, 17, WHITE, True, 20, None),
            ("WHAT HAPPENS", 11, MUTED, True, 4, 250),
            (what, 17, SOFT, False, 20, None),
            ("TECHNOLOGY", 11, MUTED, True, 4, 250),
            (tech, 15, EMERALD, False, 0, None),
        ]
        for j, (t, sz, colr, bold, after, sp) in enumerate(rows):
            para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            para.space_after = Pt(after)
            run = para.add_run()
            run.text = t
            run.font.name = HEAD if j == 1 else BODY
            run.font.size, run.font.bold = Pt(sz), bold
            run.font.color.rgb = colr
            if sp:
                run._r.get_or_add_rPr().set("spc", str(sp))
        cards.append((c, box))

    # the highlight on the left for each step
    def lit_box(k, col, tag):
        x, y, w, *_ = boxes[k]
        return outline(s, x, y, w, bh, col, f"{tag} {k}")

    lights = []
    for i, (part, col, *_rest) in enumerate(WALK):
        tag = f"Lit {i + 1}"
        if part == "stockpay":
            lights.append([lit_box("stock", col, tag), lit_box("pay", col, tag)])
        elif part == "sentinel":
            lights.append([outline(s, sx, sy, sw, sh, col, f"{tag} sentinel", adj=0.08)])
        elif part == "undo":
            lights.append([lit_box(k, col, tag) for k in ("pay", "stock", "oms")])
        else:
            lights.append([lit_box(part, col, tag)])

    # ── click sequence (the slide starts empty) ──
    order = ["gateway", "oms", "stock", "pay", "ship", "notify"]
    pipe = []
    for i, k in enumerate(order):
        c, t = drawn[k]
        pipe += [(c, "float", 150 * i, 500), (t, "float", 150 * i, 500)]
    arr = [(a, "fade", 300 + 150 * i, 400) for i, a in enumerate(arrows)]
    clicks = [
        [(eyebrow, "float", 0, 600), (title, "float", 200, 800)] + pipe + arr,     # 1
        [(sent, "fade", 0, 500), (sent_txt, "fade", 200, 500), (tap_lab, "fade", 400, 400)]
        + [(t, "fade", 300 + 100 * i, 400) for i, t in enumerate(taps)],           # 2
        [(tl, "fade", 0, 400)] + [(c, "float", 80 * i, 400) for i, c in enumerate(chips)],  # 3
        [(scen, "fade", 0, 400), (hook, "fade", 200, 500), (rail, "wipe", 300, 700)]  # 4
        + [(d, "fade", 300 + 80 * i, 300) for i, d in enumerate(dots)],
    ]
    for i, (c, box) in enumerate(cards):                                        # 5-12
        step = [(c, "fade", 0, 450), (box, "fade", 0, 450), (lit_dots[i], "fade", 0, 400)]
        step += [(o, "fade", 150 * j, 400) for j, o in enumerate(lights[i])]
        clicks.append(step)
    animate(s, clicks)

    s.notes_slide.notes_text_frame.text = (
        "CLICKS: 1 the order pipeline · 2 Sentinel beside it · 3 how we built it · "
        "4 the scenario · 5-12 the eight steps of the laptop order.\n\n"
        "Left: an order enters at the gateway API, order management records it, inventory "
        "reserves the item and payment charges the card, then provisioning or shipping "
        "delivers it and notification tells the customer. Each is its own FastAPI service "
        "with its own API. Sentinel sits beside them, not in the path: every service sends "
        "it an event for each step, and Sentinel acts only through the services' own APIs. "
        "(In our POC inventory is checked before payment; the diagram shows them side by "
        "side because both lock something for the order.)\n\n"
        "Right: walk the laptop order step by step, reading what happens and the technology "
        "behind it. No courier can deliver this week; Sentinel tries to rebook first, finds "
        "nothing within 3 days, and so the "
        "refund is above the automatic limit, so Finance gets one YES/NO question and taps "
        "YES; Sentinel undoes the order in reverse and the customer is told. A smaller refund "
        "would happen with no question at all, and Finance would simply be informed. "
        "Everything on this slide runs today.")


# ── slide 4: what it saves ───────────────────────────────────────────────────
# Measured (evaluation run of 10 Dec 2026, 136 orders, scored against ground truth)
AUTO_FIXED = 0.844            # share of recoverable failures fixed with no person
# Measured (Stress Test, 10 Dec 2026): 1,000 orders sent at once, 3 random faults
BURST_ORDERS, BURST_FAILURES, BURST_AI_CALLS = 1_000, 932, 7
STRESS_ORDERS = 3_500         # all stress-test orders scored that day (1,000 + 2,000 + 500)
# Assumptions for the money model: change them here and rebuild
ORDERS_PER_MONTH = 100_000
FAILURE_RATE = 0.02           # orders that hit a failure
MANUAL_MIN = 20               # minutes a person spends on one failed order
AGENT_RS_PER_HOUR = 300
ABANDON_RATE = 0.10           # failed orders the customer would otherwise abandon
AVG_ORDER_RS = 2_500
RS_PER_USD = 88
TOKENS_IN, TOKENS_OUT = 1_300, 200          # one diagnosis, measured from our prompts
PRICES = {"Claude Opus 5.5": (4.0, 20.0),   # USD per million tokens, list, Dec 2026
          "Gemini 3.5 Flash-Lite": (0.30, 2.50)}


def rs(n):
    """Indian-style rupees: ₹1.57 lakh, ₹1,620, ₹0.81."""
    if n >= 100_000:
        return f"₹{n / 100_000:.2f} lakh"
    if n >= 100:
        return f"₹{n:,.0f}"
    return f"₹{n:.2f}"


def money_model():
    failed = ORDERS_PER_MONTH * FAILURE_RATE
    fixed = failed * AUTO_FIXED
    hours = fixed * MANUAL_MIN / 60
    agent_rs = hours * AGENT_RS_PER_HOUR
    revenue_rs = fixed * ABANDON_RATE * AVG_ORDER_RS
    ai = {m: failed * (TOKENS_IN * i + TOKENS_OUT * o) / 1e6 * RS_PER_USD
          for m, (i, o) in PRICES.items()}     # upper bound: one AI call per failure
    return failed, fixed, hours, agent_rs, revenue_rs, ai


def slide_value(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, NAVY)
    failed, fixed, hours, agent_rs, revenue_rs, ai = money_model()

    eyebrow = text(s, 0.7, 0.55, 6.0, 0.3, "BUSINESS VALUE", size=13, color=EMERALD,
                   bold=True, spacing=200, name="Eyebrow")
    title = text(s, 0.7, 0.82, 12.0, 0.65, "What it saves: time, money, and almost no AI cost",
                 size=30, font=HEAD, bold=True, name="Title")

    # ── left: time, measured ──
    lx, lw = 0.7, 5.65
    tlab = text(s, lx, 1.72, lw, 0.25, "TIME  ·  MEASURED", size=11, color=MUTED, bold=True,
                spacing=300, name="Time label")
    rows = [("Spotting a broken order", "Hours later, often when the customer calls",
             "0.07 s, while it happens"),
            ("Fixing a routine failure", "An agent re-keys or resubmits by hand",
             "3.1 s, automatically"),
            ("A stage running slow", "Noticed after the SLA is missed",
             "Warned 5.8 s before the breach"),
            (f"{BURST_ORDERS:,} orders at once", "Systems and staff swamped",
             f"{BURST_FAILURES} of {BURST_FAILURES} caught · 0 double charges")]
    time_rows = []
    for i, (what, before, after) in enumerate(rows):
        y = 2.02 + i * 1.12
        c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, lx, y, lw, 0.98, fill=CARD, name=f"Time {i + 1} card")
        c.adjustments[0] = 0.1
        box = s.shapes.add_textbox(Inches(lx + 0.3), Inches(y + 0.1), Inches(lw - 0.6),
                                   Inches(0.78))
        box.name = f"Time {i + 1} text"
        tf = box.text_frame
        tf.word_wrap = True
        no_margins(tf)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        for j, runs in enumerate([[(what, 15, WHITE, True)],
                                  [("Today:  ", 13, MUTED, False), (before, 13, CORAL, False)],
                                  [("Sentinel:  ", 13, MUTED, False), (after, 14, EMERALD, True)]]):
            para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            para.space_after = Pt(3)
            for t, sz, col, b in runs:
                r = para.add_run()
                r.text = t
                r.font.name, r.font.size, r.font.bold = BODY, Pt(sz), b
                r.font.color.rgb = col
        time_rows.append((c, box))

    # ── right: money, per 1 lakh orders a month ──
    rx, rw = 6.85, 12.65 - 6.85
    mlab = text(s, rx, 1.72, rw, 0.25,
                f"MONEY  ·  PER {ORDERS_PER_MONTH // 100_000} LAKH ORDERS A MONTH",
                size=11, color=MUTED, bold=True, spacing=300, name="Money label")
    tw, th, tg = (rw - 0.15) / 2, 0.98, 0.15
    tiles_data = [(f"{fixed:,.0f}", f"of {failed:,.0f} failed orders fixed with no person"),
                  (f"{hours:,.0f} h", "of agent time saved every month"),
                  (rs(agent_rs), "agent cost saved every month"),
                  (rs(revenue_rs), "of sales protected from abandonment")]
    tiles = []
    for i, (big, cap) in enumerate(tiles_data):
        r_, c_ = divmod(i, 2)
        x, y = rx + c_ * (tw + tg), 2.02 + r_ * (th + 0.14)
        c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, tw, th, fill=CARD, name=f"Tile {i + 1}")
        c.adjustments[0] = 0.1
        box = s.shapes.add_textbox(Inches(x + 0.25), Inches(y + 0.08), Inches(tw - 0.4),
                                   Inches(th - 0.16))
        box.name = f"Tile {i + 1} text"
        tf = box.text_frame
        tf.word_wrap = True
        no_margins(tf)
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        for j, (t, sz, col, b) in enumerate(((big, 26, EMERALD, True), (cap, 12, SOFT, False))):
            para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            r = para.add_run()
            r.text = t
            r.font.name = HEAD if j == 0 else BODY
            r.font.size, r.font.bold = Pt(sz), b
            r.font.color.rgb = col
        tiles.append((c, box))

    # AI cost vs what it saves, as bars on one scale
    ay = 4.42
    alab = text(s, rx, ay, rw, 0.25, "AI COST vs AGENT TIME SAVED  ·  PER MONTH", size=11,
                color=MUTED, bold=True, spacing=300, name="AI label")
    claude, gemini = ai["Claude Opus 5.5"], ai["Gemini 3.5 Flash-Lite"]
    bars_data = [("Agent time saved", agent_rs, EMERALD),
                 ("AI on Claude Opus 5.5", claude, AMBER),
                 ("AI on Gemini 3.5 Flash-Lite", gemini, SKY)]
    bars = []
    for i, (lab, val, col) in enumerate(bars_data):
        y = ay + 0.34 + i * 0.47
        t = text(s, rx, y, rw, 0.24, [(lab, {}), (f"   {rs(val)}", {"bold": True, "color": col})],
                 size=12.5, color=SOFT, name=f"Bar {i + 1} label")
        w = max(0.05, rw * val / agent_rs)
        b = shape(s, MSO_SHAPE.RECTANGLE, rx, y + 0.27, w, 0.13, fill=col, name=f"Bar {i + 1}")
        bars.append((t, b))
    ratio = agent_rs / claude
    punch = text(s, rx, ay + 1.74, rw, 0.4,
                 [("Every ₹1 spent on AI saves ", {}), (f"₹{ratio:,.0f}+", {"color": EMERALD}),
                  (" in agent time alone.", {})],
                 size=15, color=WHITE, bold=True, name="Punchline")
    proof = text(s, rx, ay + 2.1, rw, 0.3,
                 [("Measured: ", {"color": MUTED}),
                  (f"{BURST_AI_CALLS} AI calls", {"color": SKY, "bold": True}),
                  (f" covered all {BURST_FAILURES} failures of a {BURST_ORDERS:,}-order burst.",
                   {})],
                 size=12.5, color=SOFT, name="Proof")

    foot = text(s, 0.7, 6.82, 11.95, 0.4,
                f"Time: measured, 136 scenario orders and {STRESS_ORDERS:,} stress-test orders "
                f"(up to {BURST_ORDERS:,} at once), scored against each service's own failure log.  "
                f"Money: illustrative assumptions: {FAILURE_RATE:.0%} of orders fail · "
                f"{MANUAL_MIN} min each by hand · ₹{AGENT_RS_PER_HOUR}/h · {ABANDON_RATE:.0%} "
                f"abandoned · ₹{AVG_ORDER_RS:,} average order · ₹{RS_PER_USD} = $1 · "
                f"~{TOKENS_IN:,} + {TOKENS_OUT} tokens per diagnosis at list prices, one AI call "
                f"per failure at most (caching makes it fewer).",
                size=10, color=MUTED, name="Footnote")

    clicks = [[(eyebrow, "float", 0, 600), (title, "float", 200, 800)]]          # 1
    for i, (c, box) in enumerate(time_rows):                                    # 2-5 time
        step = [(c, "float", 0, 500), (box, "float", 0, 500)]
        clicks.append(([(tlab, "fade", 0, 400)] if i == 0 else []) + step)
    for i, (c, box) in enumerate(tiles):                                        # 6-9 money
        step = [(c, "float", 0, 500), (box, "float", 0, 500)]
        clicks.append(([(mlab, "fade", 0, 400)] if i == 0 else []) + step)
    clicks.append([(alab, "fade", 0, 400)]                                      # 10 AI cost
                  + [st for i, (t, b) in enumerate(bars)
                     for st in ((t, "fade", 250 * i, 400), (b, "wipe", 250 * i + 150, 700))])
    clicks.append([(punch, "float", 0, 700), (proof, "fade", 500, 600),        # 11
                   (foot, "fade", 900, 500)])
    animate(s, clicks)

    s.notes_slide.notes_text_frame.text = (
        "CLICKS: 1 title · 2-5 time, one row each · 6-9 money, one tile each · 10 AI cost "
        "vs savings · 11 punchline and assumptions.\n\n"
        "Time first, and these are measured: a broken order is found in 0.07 seconds "
        "instead of hours, a routine failure is fixed in about 3.1 seconds instead of by an agent, "
        "slow stages are flagged before the SLA is missed. And it holds at volume: we sent "
        f"{BURST_ORDERS:,} orders at once with three services failing, and Sentinel caught all "
        f"{BURST_FAILURES} failures, diagnosed every one correctly and never charged a customer "
        "twice. We can run that live in the Stress Test tab.\n\n"
        f"Money, for a business with {ORDERS_PER_MONTH:,} orders a month. If {FAILURE_RATE:.0%} "
        f"fail, that is {failed:,.0f} orders. Sentinel fixed {AUTO_FIXED:.1%} of recoverable "
        f"failures in our tests, so about {fixed:,.0f} need nobody. At {MANUAL_MIN} minutes "
        f"each, that is {hours:,.0f} agent hours, about {rs(agent_rs)} a month, plus about "
        f"{rs(revenue_rs)} of sales that would otherwise be abandoned. These are assumptions; "
        "we can rerun them with any client's numbers. What we measured directly: of 83 test "
        "orders a failure stopped, Sentinel saved 62, and SLA misses fell from 83 to 21.\n\n"
        f"And the AI? One diagnosis is about {TOKENS_IN + TOKENS_OUT:,} tokens. Even if every "
        f"failure needed its own call, that is {rs(claude)} a month on Claude Opus and "
        f"{rs(gemini)} on Gemini Flash-Lite. In practice it is far less: in the "
        f"{BURST_ORDERS:,}-order burst, {BURST_AI_CALLS} AI calls covered all {BURST_FAILURES} "
        "failures, because one outage is diagnosed once and the answer reused. Today our POC runs on Gemini's free tier.")


# ── slide 5: what's next, then thank you ─────────────────────────────────────
ROADMAP = [
    ("NOW  ·  STAGE 2", "Working POC", EMERALD, [
        "21 live scenarios, one unplanned",
        "Fixes, informs; asks only when risky",
        "Learns: stops a fix that keeps failing",
        "100% detected · 0 unsafe actions",
        "Tested at 1,000 orders at once",
        "SLA misses cut 75%: 83 → 21",
        "Claude → Gemini → rules, all audited"]),
    ("STAGE 3  ·  8 WEEKS", "Make it smarter", SKY, [
        "21 → 40+ scenarios: returns, partial shipments, address changes, fraud holds, "
        "split orders",
        "Learns more: picks the fix that worked before",
        "Real email, SMS and Slack for every notification",
        "Tougher tests: replay a real client's order traffic"]),
    ("INDUSTRIALISE", "Production-grade", AMBER, [
        "Kafka event stream · PostgreSQL",
        "Kubernetes, many servers, monitoring",
        "Company login (SSO) with roles",
        "Connectors: SAP, Salesforce, Shopify",
        "A pilot with one real client"]),
]


def bullets(tf, items, size=14, color=SOFT, bullet_color=MUTED):
    """Append one bulleted paragraph per item (real bullets, not a typed '•')."""
    from lxml import etree
    ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    for t in items:
        para = tf.add_paragraph()
        para.space_after = Pt(8)
        pPr = para._p.get_or_add_pPr()
        pPr.set("marL", str(Inches(0.22)))
        pPr.set("indent", str(-Inches(0.22)))
        clr = etree.SubElement(pPr, f"{{{ns}}}buClr")
        etree.SubElement(clr, f"{{{ns}}}srgbClr", val=str(bullet_color))
        etree.SubElement(pPr, f"{{{ns}}}buChar", char="•")
        r = para.add_run()
        r.text = t
        r.font.name, r.font.size = BODY, Pt(size)
        r.font.color.rgb = color


def slide_next(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    background(s, NAVY)

    eyebrow = text(s, 0.7, 0.55, 6.0, 0.3, "WHAT'S NEXT", size=13, color=EMERALD, bold=True,
                   spacing=200, name="Eyebrow")
    title = text(s, 0.7, 0.82, 12.0, 0.65, "From POC to production", size=30, font=HEAD,
                 bold=True, name="Title")

    # roadmap: three stops on one line
    L, R, gap = 0.7, 12.65, 0.3
    cw = (R - L - 2 * gap) / 3
    d, dy = 0.42, 1.85
    centres = [L + i * (cw + gap) + 0.3 for i in range(3)]
    rail = shape(s, MSO_SHAPE.RECTANGLE, centres[0], dy + d / 2 - 0.0175, centres[2] - centres[0],
                 0.035, fill=LINE, name="Roadmap line")
    stops = []
    for i, (tag, head, col, items) in enumerate(ROADMAP):
        x = L + i * (cw + gap)
        dot = shape(s, MSO_SHAPE.OVAL, centres[i] - d / 2 + 0.0, dy, d, d,
                    fill=col if i == 0 else NAVY, line=col, line_w=2.5, name=f"Stop {i + 1}")
        if i == 0:
            no_margins(dot.text_frame)
            dot.text_frame.text = "✓"
            dot.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
            r = dot.text_frame.paragraphs[0].runs[0]
            r.font.size, r.font.bold, r.font.color.rgb = Pt(15), True, NAVY
        c = shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, 2.55, cw, 3.85, fill=CARD, line=col,
                  line_w=1.25, name=f"Stop {i + 1} card")
        c.adjustments[0] = 0.06
        box = s.shapes.add_textbox(Inches(x + 0.3), Inches(2.8), Inches(cw - 0.6), Inches(3.4))
        box.name = f"Stop {i + 1} text"
        tf = box.text_frame
        tf.word_wrap = True
        no_margins(tf)
        for j, (t, sz, colr, font, after, sp) in enumerate(((tag, 12, col, BODY, 4, 200),
                                                            (head, 22, WHITE, HEAD, 12, None))):
            para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
            para.space_after = Pt(after)
            r = para.add_run()
            r.text = t
            r.font.name, r.font.size, r.font.bold = font, Pt(sz), True
            r.font.color.rgb = colr
            if sp:
                r._r.get_or_add_rPr().set("spc", str(sp))
        bullets(tf, items, bullet_color=col)
        stops.append((dot, c, box))
    note = text(s, 0.7, 6.6, 11.95, 0.3,
                "The principle stays the same at every stage: the AI recommends, the policy "
                "decides, and every step is audited.", size=13, color=MUTED, name="Principle")

    # ── the thank-you: a full-slide cover, then the slide 1 pipeline, all green ──
    cover = shape(s, MSO_SHAPE.RECTANGLE, 0, 0, 13.333, 7.5, fill=NAVY, name="Cover")
    hops = ["Gateway API", "Order Management Service", "Inventory", "Payment",
            "Provisioning / Shipping", "Notification"]
    size, dd, py = 12, 0.4, 1.6
    widths = [name_width(h, size, "calibri.ttf") + 0.15 for h in hops]
    first, last = 0.7 + widths[0] / 2, 12.65 - widths[-1] / 2
    step = (last - first) / (len(hops) - 1)
    base = shape(s, MSO_SHAPE.RECTANGLE, first, py + dd / 2 - 0.0175, last - first, 0.035,
                 fill=LINE, name="End line")
    green_line = shape(s, MSO_SHAPE.RECTANGLE, first, py + dd / 2 - 0.028, last - first, 0.056,
                       fill=EMERALD, name="End line lit")
    ends, greens = [], []
    for i, h in enumerate(hops):
        x = first + i * step
        o = shape(s, MSO_SHAPE.OVAL, x - dd / 2, py, dd, dd, fill=NAVY, line=EMERALD,
                  line_w=2, name=f"End hop {i + 1}")
        lab = text(s, x - widths[i] / 2, py + dd + 0.12, widths[i], 0.3, h, size=size,
                   color=SOFT, align=PP_ALIGN.CENTER, name=f"End label {i + 1}")
        g_ = shape(s, MSO_SHAPE.OVAL, x - dd / 2, py, dd, dd, fill=EMERALD, line=EMERALD,
                   line_w=2, name=f"End lit {i + 1}")
        no_margins(g_.text_frame)
        g_.text_frame.text = "✓"
        g_.text_frame.paragraphs[0].alignment = PP_ALIGN.CENTER
        rr = g_.text_frame.paragraphs[0].runs[0]
        rr.font.size, rr.font.bold, rr.font.color.rgb = Pt(13), True, NAVY
        ends.append((o, lab))
        greens.append(g_)
    delivered = text(s, 0.7, 2.55, 11.95, 0.35, "✓  ORDER DELIVERED", size=14, color=EMERALD,
                     bold=True, spacing=300, align=PP_ALIGN.CENTER, name="Delivered")
    thanks = text(s, 0.7, 3.0, 11.95, 1.2, "Thank you!", size=72, font=HEAD, bold=True,
                  align=PP_ALIGN.CENTER, name="Thank you")
    quip = text(s, 0.7, 4.45, 11.95, 0.55,
                [("Questions? ", {"color": WHITE, "bold": True}),
                 ("Sentinel detects them in 0.07 s.", {"color": EMERALD, "bold": True})],
                size=26, align=PP_ALIGN.CENTER, name="Quip")
    quip2 = text(s, 0.7, 5.05, 11.95, 0.4, "Our answers may take slightly longer.", size=18,
                 color=MUTED, align=PP_ALIGN.CENTER, name="Quip 2")
    sign = text(s, 0.7, 6.25, 11.95, 0.35,
                [("TEAM POWER HOUSE", {"color": WHITE, "bold": True, "spacing": 300}),
                 ("   ·   " + "   ·   ".join(m for m, _ in MEMBERS), {"color": MUTED})],
                size=13, align=PP_ALIGN.CENTER, name="Sign-off")

    clicks = [[(eyebrow, "float", 0, 600), (title, "float", 200, 800)]]          # 1
    for i, (dot, c, box) in enumerate(stops):                                   # 2-4 stops
        step_ = [(dot, "fade", 0, 400), (c, "float", 200, 600), (box, "float", 200, 600)]
        if i == 0:
            step_ = [(rail, "wipe", 0, 900)] + step_
        clicks.append(step_)
    clicks[-1].append((note, "fade", 800, 600))
    clicks.append([(cover, "fade", 0, 700), (base, "wipe", 500, 800)]           # 5 closing
                  + [st for i, (o, lab) in enumerate(ends)
                     for st in ((o, "fade", 500 + 120 * i, 300), (lab, "fade", 550 + 120 * i, 300))])
    clicks.append([(green_line, "wipe", 0, 1500)]                               # 6 all green
                  + [(g_, "fade", 250 * i, 300) for i, g_ in enumerate(greens)]
                  + [(delivered, "fade", 1600, 500), (thanks, "float", 1800, 900)])
    clicks.append([(quip, "float", 0, 700), (quip2, "float", 900, 700),         # 7 the joke
                   (sign, "fade", 1600, 700)])
    animate(s, clicks)

    s.notes_slide.notes_text_frame.text = (
        "CLICKS: 1 title · 2 now · 3 Stage 3 · 4 industrialise · 5 the closing pipeline · "
        "6 every hop turns green, thank you · 7 questions.\n\n"
        "Today we have a working POC: 21 scenarios, including an error nobody planned for, every failure detected, no unsafe "
        "action, and it holds up with 1,000 orders arriving at once. It already learns: a fix that keeps failing stops running and a person is "
        "asked instead. In our tests it saved 62 of 83 stopped orders and cut SLA misses by "
        "three quarters. In Stage 3 we make it smarter: more than 40 scenarios, choosing the fix "
        "that worked before, real email, SMS and Slack for every notification, and tests on a real client's order traffic. Then we "
        "industrialise: an event stream, PostgreSQL, Kubernetes, company login, connectors "
        "to SAP, Salesforce and Shopify, and a pilot with a real client. The principle never "
        "changes: the AI recommends, the policy decides, and everything is audited.\n\n"
        "[Click] Remember the laptop order from the start? This time every hop goes green. "
        "[Click] Thank you. Questions? Sentinel detects them in 0.07 seconds; our answers may "
        "take slightly longer.")


def build(out=OUT):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    prs.core_properties.title = "OrderFlow Sentinel — Stage 2 pitch"
    prs.core_properties.author = TEAM
    slide_title(prs)
    slide_how(prs)
    slide_arch(prs)
    slide_value(prs)
    slide_next(prs)
    prs.save(out)
    print("Saved", out)


if __name__ == "__main__":
    import sys
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)   # optional: another output path
