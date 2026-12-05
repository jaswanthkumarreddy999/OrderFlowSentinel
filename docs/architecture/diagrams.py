# docs/architecture/diagrams.py
# Draws the architecture document's diagrams as PNG files in docs/architecture/images/.
#
#   py docs/architecture/diagrams.py
#
# Each diagram is described as boxes and arrows, written out as an HTML page with
# inline SVG, and photographed by headless Microsoft Edge at 2x resolution.
# Light colours, so the diagrams print well.

import html
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "images"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

INK, MUTED, LINE, CARD = "#0f172a", "#64748b", "#94a3b8", "#f8fafc"
KIND = {  # border, fill, title colour
    "box":    ("#cbd5e1", "#ffffff", INK),
    "svc":    ("#93c5fd", "#eff6ff", "#1e3a8a"),
    "core":   ("#34d399", "#ecfdf5", "#065f46"),
    "ai":     ("#c4b5fd", "#f5f3ff", "#5b21b6"),
    "data":   ("#fcd34d", "#fffbeb", "#92400e"),
    "person": ("#fda4af", "#fff1f2", "#9f1239"),
    "ext":    ("#cbd5e1", "#f1f5f9", "#334155"),
    "good":   ("#10b981", "#d1fae5", "#065f46"),
    "bad":    ("#ef4444", "#fee2e2", "#991b1b"),
    "warn":   ("#f59e0b", "#fef3c7", "#92400e"),
}
ARROW = {"solid": ("#475569", ""), "dash": ("#64748b", "6 5"), "green": ("#059669", ""),
         "red": ("#dc2626", "6 5"), "amber": ("#d97706", ""), "blue": ("#0284c7", "")}

CSS = """
*{box-sizing:border-box;margin:0}
body{width:%dpx;height:%dpx;background:#fff;font-family:'Segoe UI',Calibri,Arial,sans-serif;
     color:#0f172a;position:relative;overflow:hidden}
.n{position:absolute;border:2px solid;border-radius:14px;display:flex;flex-direction:column;
   align-items:center;justify-content:center;text-align:center;padding:8px 12px}
.n.round{border-radius:999px}
.t{font-weight:700;font-size:20px;line-height:1.2}
.s{font-size:15px;color:#475569;margin-top:4px;line-height:1.3}
.i{font-size:28px;line-height:1;margin-bottom:6px}
.g{position:absolute;border:2px dashed #94a3b8;border-radius:18px}
.gl{position:absolute;font-weight:700;font-size:15px;letter-spacing:2px;text-transform:uppercase}
.lbl{position:absolute;transform:translate(-50%%,-50%%);background:#fff;padding:2px 8px;
     font-size:15px;color:#334155;border-radius:6px;white-space:nowrap}
.cap{position:absolute;font-size:16px;color:#64748b}
svg{position:absolute;left:0;top:0}
"""


class D:
    """One diagram: boxes, groups, arrows, free text."""

    def __init__(self, name, w, h):
        self.name, self.w, self.h = name, w, h
        self.nodes, self.groups, self.edges, self.texts = {}, [], [], []

    def box(self, id_, x, y, w, h, title, sub="", kind="box", icon="", round_=False):
        self.nodes[id_] = dict(x=x, y=y, w=w, h=h, title=title, sub=sub, kind=kind,
                               icon=icon, round=round_)
        return self

    def group(self, x, y, w, h, label, color="#475569"):
        self.groups.append((x, y, w, h, label, color))
        return self

    def arrow(self, a, b, label="", style="solid", src=None, dst=None, via=None, both=False,
              lpos=0.5):
        self.edges.append(dict(a=a, b=b, label=label, style=style, src=src, dst=dst, via=via,
                               both=both, lpos=lpos))
        return self

    def text(self, x, y, t, size=16, color=MUTED, bold=False, w=None, align="left"):
        self.texts.append((x, y, t, size, color, bold, w, align))
        return self

    def _anchor(self, n, side):
        x, y, w, h = n["x"], n["y"], n["w"], n["h"]
        return {"l": (x, y + h / 2), "r": (x + w, y + h / 2), "t": (x + w / 2, y),
                "b": (x + w / 2, y + h)}[side]

    def _sides(self, a, b):
        ax, ay = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
        bx, by = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
        dx, dy = bx - ax, by - ay
        if abs(dx) * (a["h"] + b["h"]) > abs(dy) * (a["w"] + b["w"]):
            return ("r", "l") if dx > 0 else ("l", "r")
        return ("b", "t") if dy > 0 else ("t", "b")

    def render(self):
        parts = [f"<style>{CSS % (self.w, self.h)}</style>"]
        for x, y, w, h, label, color in self.groups:
            parts.append(f'<div class="g" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
                         f'border-color:{color}"></div>'
                         f'<div class="gl" style="left:{x + 18}px;top:{y + 12}px;color:{color}">'
                         f'{html.escape(label)}</div>')
        svg = [f'<svg width="{self.w}" height="{self.h}"><defs>']
        for k, (col, _) in ARROW.items():
            svg.append(f'<marker id="m{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
                       f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
                       f'fill="{col}"/></marker>')
        svg.append("</defs>")
        labels = []
        for e in self.edges:
            a, b = self.nodes[e["a"]], self.nodes[e["b"]]
            sa, sb = self._sides(a, b)
            p1 = e["src"] if isinstance(e["src"], tuple) else self._anchor(a, e["src"] or sa)
            p2 = e["dst"] if isinstance(e["dst"], tuple) else self._anchor(b, e["dst"] or sb)
            pts = [p1] + (e["via"] or []) + [p2]
            col, dash = ARROW[e["style"]]
            d = " ".join(f"{'M' if i == 0 else 'L'}{x:.0f},{y:.0f}" for i, (x, y) in enumerate(pts))
            start = f'marker-start="url(#m{e["style"]})"' if e["both"] else ""
            svg.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2.5" '
                       f'stroke-dasharray="{dash}" marker-end="url(#m{e["style"]})" {start}/>')
            if e["label"]:
                seg = len(pts) // 2 - 1 if len(pts) > 2 else 0
                (x1, y1), (x2, y2) = pts[seg], pts[seg + 1]
                t = e["lpos"]
                labels.append(f'<div class="lbl" style="left:{x1 + (x2 - x1) * t:.0f}px;'
                              f'top:{y1 + (y2 - y1) * t:.0f}px">{html.escape(e["label"])}</div>')
        svg.append("</svg>")
        parts += svg
        for n in self.nodes.values():
            border, fill, tcol = KIND[n["kind"]]
            icon = f'<div class="i">{n["icon"]}</div>' if n["icon"] else ""
            sub = f'<div class="s">{n["sub"]}</div>' if n["sub"] else ""
            parts.append(f'<div class="n{" round" if n["round"] else ""}" style="left:{n["x"]}px;'
                         f'top:{n["y"]}px;width:{n["w"]}px;height:{n["h"]}px;border-color:{border};'
                         f'background:{fill}">{icon}<div class="t" style="color:{tcol}">'
                         f'{n["title"]}</div>{sub}</div>')
        parts += labels
        for x, y, t, size, color, bold, w, align in self.texts:
            wid = f"width:{w}px;" if w else ""
            parts.append(f'<div class="cap" style="left:{x}px;top:{y}px;{wid}font-size:{size}px;'
                         f'color:{color};font-weight:{700 if bold else 400};text-align:{align}">'
                         f'{t}</div>')
        return "<!doctype html><meta charset=utf-8><body>" + "".join(parts) + "</body>"


def shoot(name, page, w, h):
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"{name}.html"
        src.write_text(page, encoding="utf-8")
        out = OUT / f"{name}.png"
        subprocess.run([EDGE, "--headless", "--disable-gpu", "--hide-scrollbars",
                        "--force-device-scale-factor=2", f"--window-size={w},{h}",
                        f"--screenshot={out}", src.as_uri()],
                       check=True, capture_output=True)
    print("drew", out.name)


# ── the diagrams ─────────────────────────────────────────────────────────────
def big_picture():
    d = D("fig_big_picture", 1600, 720)
    d.box("cust", 40, 70, 170, 130, "Customer", "buys a laptop", "person", "🧑‍💻")
    names = [("gw", "Gateway API", "takes the order", "🚪"),
             ("oms", "Order Management", "records it", "📋"),
             ("inv", "Inventory", "reserves stock", "📦"),
             ("pay", "Payment", "charges the card", "💳"),
             ("ship", "Provisioning / Shipping", "delivers it", "🚚"),
             ("notif", "Notification", "tells the customer", "✉️")]
    for i, (k, t, s, ic) in enumerate(names):
        d.box(k, 260 + i * 218, 60, 190, 150, t, s, "svc", ic)
    d.arrow("cust", "gw")
    for (a, *_), (b, *_) in zip(names, names[1:]):
        d.arrow(a, b)
    d.group(245, 30, 1325, 200, "The order pipeline: 6 separate services", "#1d4ed8")
    d.box("sent", 420, 330, 900, 150, "OrderFlow Sentinel",
          "watches every step  ·  explains what broke  ·  fixes what is safe  ·  "
          "asks a person about the rest", "core", "🛡️")
    for k in ("gw", "inv", "pay", "notif"):
        d.arrow(k, "sent", style="dash", both=True)
    d.text(1335, 262, "events go down ↓<br>fixes come back up ↑", 15, MUTED)
    d.box("ai", 40, 330, 300, 150, "AI helpers", "Claude, Gemini<br>(they only recommend)",
          "ai", "🤖")
    d.box("post", 40, 540, 300, 130, "India Post API", "the real pincode for an address",
          "ext", "📮")
    d.box("op", 1380, 330, 190, 150, "People", "informed; asked only if very risky", "person", "👩‍💼")
    d.box("dash", 900, 550, 420, 120, "Dashboard + audit trail", "everything Sentinel saw, "
          "decided and did", "data", "📊")
    d.arrow("sent", "ai", both=True)
    d.arrow("sent", "post", style="dash", src="b", dst="r", via=[(560, 605)])
    d.arrow("sent", "op", both=True)
    d.arrow("sent", "dash", src="b", dst="t", via=[(1110, 480)])
    return d


def tiers():
    d = D("fig_tiers", 1600, 860)
    bands = [(40, "1 · USER INTERFACE", "#be123c"), (300, "2 · BUSINESS SERVICES", "#047857"),
             (600, "3 · DATA", "#b45309")]
    for y, lab, col in bands:
        d.group(40, y, 1520, 230 if y != 300 else 270, lab, col)
    d.box("dash", 120, 95, 560, 140, "Operator dashboard  ·  port 3000",
          "plain HTML + JavaScript, refreshes every 2 s", "person", "🖥️")
    d.box("api", 760, 95, 720, 140, "Interactive API docs  ·  /docs",
          "generated by FastAPI for every service", "ext", "📖")
    d.box("core", 120, 360, 560, 180, "Sentinel core  ·  port 9000",
          "detect · diagnose · decide · recover · record", "core", "🛡️")
    d.box("pipe", 760, 360, 400, 180, "Order pipeline", "6 FastAPI services<br>ports 8001–8006"
          "<br>+ spare warehouse 8013", "svc", "⚙️")
    d.box("inj", 1200, 360, 280, 180, "Fault injector", "port 8010<br>switches faults on, "
          "runs scenarios", "warn", "🎛️")
    d.box("db", 120, 655, 440, 140, "SQLite database", "incidents + append-only audit trail",
          "data", "🗄️")
    d.box("mem", 600, 655, 440, 140, "In memory", "order timelines, learned stage timings",
          "data", "🧠")
    d.box("llm", 1080, 655, 400, 140, "Saved AI answers", "data/llm_memory.json", "data", "💾")
    d.arrow("dash", "core", "reads views, sends decisions")
    d.arrow("pipe", "core", "events", style="dash", src="l", dst="r")
    d.arrow("inj", "pipe", "faults", src="l", dst="r")
    d.arrow("core", "db", src=(250, 540), dst="t", via=[(250, 600), (340, 600)])
    d.arrow("core", "mem", src=(400, 540), dst="t", via=[(400, 585), (820, 585)])
    d.arrow("core", "llm", src=(550, 540), dst="t", via=[(550, 570), (1280, 570)])
    return d


def logical():
    d = D("fig_logical", 1600, 860)
    d.group(30, 30, 1540, 800, "Inside Sentinel core", "#047857")
    d.box("col", 70, 110, 250, 140, "Telemetry collector", "one timeline per order id",
          "core", "📥")
    d.box("det", 400, 80, 260, 110, "Failure detector", "errors, rejections", "core", "🚨")
    d.box("wat", 400, 220, 260, 110, "Stage watcher", "stuck or slow stages", "core", "⏱️")
    d.box("rca", 740, 110, 280, 160, "Root-cause agent", "AI first, rules as back-up:<br>"
          "hop · cause · evidence · confidence", "ai", "🔎")
    d.box("pol", 1100, 110, 230, 160, "Policy engine", "may this run<br>by itself?", "warn", "⚖️")
    d.box("rec", 1100, 420, 230, 160, "Recovery actions", "11 actions, always with the "
          "order's idempotency key", "good", "🔧")
    d.box("esc", 1380, 110, 160, 160, "Inform or ask", "owners told; YES/NO if risky",
          "person", "🙋")
    d.box("ver", 740, 420, 280, 160, "Verify", "did the order really complete?", "core", "✅")
    d.box("sto", 400, 420, 260, 160, "Storage + audit", "SQLite, append-only", "data", "🗄️")
    d.box("clu", 70, 420, 250, 160, "Incident clustering", "500 orders, one outage = "
          "1 incident", "core", "🧩")
    d.box("fb", 400, 660, 260, 120, "Feedback store", "which fixes worked", "data", "📈")
    d.box("ui", 740, 660, 280, 120, "Dashboard views", "what operators see", "person", "🖥️")
    d.arrow("col", "det")
    d.arrow("col", "wat")
    d.arrow("det", "rca")
    d.arrow("wat", "rca")
    d.arrow("rca", "pol")
    d.arrow("pol", "rec", "fix it", style="green", lpos=0.3)
    d.arrow("pol", "esc", "too risky", style="amber")
    d.arrow("rec", "ver")
    d.arrow("ver", "sto")
    d.arrow("sto", "clu")
    d.arrow("sto", "fb")
    d.arrow("sto", "ui", src="b", dst="t", via=[(530, 620), (880, 620)])
    d.arrow("esc", "sto", src="b", dst="r", via=[(1460, 360), (700, 360), (700, 500)])
    return d


def use_cases():
    d = D("fig_use_cases", 1600, 1060)
    d.group(330, 30, 940, 820, "OrderFlow Sentinel", "#047857")
    rows = [90, 240, 390, 540, 690]
    left, right = 380, 830
    uc = {"u1": (left, 0, "Place an order"), "u6": (left, 2, "Answer a YES/NO question"),
          "u7": (left, 3, "Get a warning before an SLA breach"),
          "u2": (right, 0, "Detect a failure"), "u3": (right, 1, "Diagnose the cause"),
          "u4": (right, 2, "Fix it automatically"), "u5": (right, 3, "Inform owners and customer"),
          "u8": (left, 4, "Run a scenario / inject a fault"),
          "u9": (right, 4, "Score against ground truth")}
    for k, (x, r, t) in uc.items():
        d.box(k, x, rows[r], 390, 100, t, "", "core" if k in ("u2", "u3", "u4", "u5") else "box",
              round_=True)
    d.box("cust", 40, 65, 240, 150, "Order channel", "customer, app, website", "person", "🧑‍💻")
    d.box("op", 40, 400, 240, 150, "Operator", "watches, decides", "person", "👩‍💼")
    d.box("sys", 1330, 260, 230, 150, "Sentinel", "acts by itself", "core", "🛡️")
    d.box("eval", 690, 900, 230, 140, "Evaluator", "presenter or test harness", "person", "🧪")
    d.arrow("cust", "u1", src="r", dst="l")
    d.arrow("op", "u6", src="r", dst="l")
    d.arrow("op", "u7", src="r", dst="l")
    for k in ("u2", "u3", "u4", "u5"):
        d.arrow("sys", k, style="dash", src="l", dst="r")
    d.arrow("eval", "u8", src="t", dst="b")
    d.arrow("eval", "u9", src="t", dst="b")
    return d


def code_map():
    d = D("fig_code_map", 1600, 760)
    d.box("sen", 60, 80, 700, 420, "sentinel/  ·  THE PRODUCT",
          "config · api/ · pipeline · state<br>telemetry/ · detection/ · analysis/<br>"
          "resolution/ (policy, actions) · feedback/<br>llm.py · llm_memory.py · storage.py",
          "core", "🛡️")
    d.box("sim", 900, 80, 640, 200, "simulator/  ·  DEMO ENVIRONMENT",
          "6 services · fault injector · 18 scenarios", "svc", "🎛️")
    d.box("ev", 900, 330, 640, 170, "evaluation/", "runs scenarios, scores against ground "
          "truth", "warn", "🧪")
    d.box("dash", 60, 570, 340, 140, "dashboard/", "one HTML file, no build step", "person",
          "🖥️")
    d.box("tests", 440, 570, 320, 140, "tests/", "88 unit tests + architecture guard", "box",
          "✔️")
    d.box("ops", 900, 570, 640, 140, "run.py · Dockerfile · CI", "one command, one container, "
          "checks on every push", "ext", "🚀")
    d.arrow("sim", "sen", "events over HTTP", style="dash", src="l", dst=(760, 180))
    d.arrow("ev", "sim", src="t", dst="b")
    d.arrow("dash", "sen", "HTTP", src="t", dst=(230, 500))
    d.text(60, 28, "✗  sentinel/ never imports simulator/ or evaluation/: it only talks "
           "HTTP, so it can watch any real pipeline (a unit test checks this rule)", 18,
           "#dc2626", True, w=1480)
    return d


def deployment():
    d = D("fig_deployment", 1600, 820)
    d.group(40, 40, 1080, 740, "One computer (or one Docker container)", "#1d4ed8")
    d.box("run", 90, 100, 980, 90, "py run.py  or  docker compose up --build",
          "starts every process below with one command", "ext", "▶️")
    procs = [("Sentinel core", "9000", "core"), ("Gateway", "8001", "svc"),
             ("Order Mgmt", "8002", "svc"), ("Inventory", "8003", "svc"),
             ("Inventory spare", "8013", "svc"), ("Payment", "8004", "svc"),
             ("Shipping", "8005", "svc"), ("Notification", "8006", "svc"),
             ("Fault injector", "8010", "warn"), ("Dashboard", "3000", "person")]
    for i, (t, port, kind) in enumerate(procs):
        r, c = divmod(i, 5)
        d.box(f"p{i}", 90 + c * 196, 240 + r * 170, 180, 140, t, f"port {port}", kind)
    d.box("data", 90, 600, 980, 130, "./data folder", "sentinel.db (incidents + audit) · "
          "llm_memory.json · mounted as a volume in Docker", "data", "🗄️")
    d.box("browser", 1200, 100, 360, 150, "Your browser", "localhost:3000", "person", "🌐")
    d.group(1180, 330, 400, 450, "Internet · only Sentinel", "#64748b")
    d.box("cl", 1220, 390, 320, 100, "Claude API", "Anthropic", "ai", "")
    d.box("ge", 1220, 520, 320, 100, "Gemini API", "Google AI Studio", "ai", "")
    d.box("ip", 1220, 650, 320, 100, "India Post API", "pincode lookup", "ext", "")
    d.arrow("browser", "p9", src="b", dst="r", via=[(1380, 300), (1140, 300), (1140, 480)])
    d.arrow("p0", "ge", "HTTPS", style="dash", src="t", dst="l",
            via=[(180, 215), (1165, 215), (1165, 570)], lpos=0.85)
    return d


def policy_flow():
    d = D("fig_policy", 1600, 660)
    d.text(40, 24, "Sentinel acts like an experienced operator: it fixes what it can, tells the "
           "owner, and asks only when the risk is high.", 22, INK, True, w=1520)
    d.text(40, 66, "The policy engine is plain rules, not AI. The thresholds are settings, e.g. "
           "refunds up to 500 and credit up to 10% over are handled without asking.", 18, MUTED,
           w=1520)
    d.box("start", 40, 300, 220, 150, "A failure is diagnosed", "e.g. no courier", "box", "🔎")
    d.box("q1", 310, 280, 280, 190, "Is there a playbook, and is the AI at least 50% sure?", "",
          "warn")
    d.box("q2", 650, 280, 260, 190, "How risky is it?",
          "money at stake · can it be undone · orders affected", "warn")
    d.box("low", 980, 140, 580, 130, "Low: fix it",
          "retry · reroute · new login · fix the address", "good", "🔧")
    d.box("mid", 980, 300, 580, 150, "Medium: fix it, then inform the owner",
          "other warehouse · rebooked install or delivery · duplicate closed · slow order seen "
          "through · refund within the limit", "svc", "📣")
    d.box("high", 980, 480, 580, 150, "High: ask one YES/NO question",
          "big refund · big credit overage · a fix that did not work · safe default if "
          "nobody answers", "warn", "🙋")
    d.arrow("start", "q1")
    d.arrow("q1", "q2", "yes", style="green")
    d.arrow("q1", "high", "no", style="amber", src="b", dst="l", via=[(450, 555)])
    d.arrow("q2", "low", style="green", src="r", dst="l", via=[(945, 375), (945, 205)])
    d.arrow("q2", "mid", style="blue", src="r", dst="l")
    d.arrow("q2", "high", style="amber", src="r", dst="l", via=[(945, 375), (945, 555)])
    d.arrow("low", "high", style="amber", src="r", dst="r", via=[(1585, 205), (1585, 555)])
    return d


def idempotency():
    d = D("fig_idempotency", 1600, 700)
    d.text(40, 30, "The same key on every try = the customer is charged once", 24, INK, True)
    d.box("try1", 40, 120, 330, 160, "Try 1: charge ₹72,000", "key: idem-ORD-42-payment",
          "svc", "💳")
    d.box("led", 640, 120, 400, 160, "Payment ledger", "remembers every key it has charged",
          "data", "📒")
    d.box("lost", 1180, 120, 380, 160, "Reply lost on the way back", "the customer sees an "
          "error, but the money was taken", "bad", "📡")
    d.box("try2", 40, 420, 330, 160, "Try 2 (Sentinel retries)", "same key: "
          "idem-ORD-42-payment", "svc", "🔁")
    d.box("seen", 640, 420, 400, 160, "\"I have seen this key\"", "returns the first result "
          "instead of charging again", "data", "🧠")
    d.box("ok", 1180, 420, 380, 160, "Order completes", "exactly one charge: 0 double "
          "charges in 111 orders", "good", "✅")
    d.arrow("try1", "led", "charged ✓")
    d.arrow("led", "lost")
    d.arrow("lost", "try2", "Sentinel sees the timeout", style="dash", src="b", dst="t",
            via=[(1370, 350), (205, 350)])
    d.arrow("try2", "seen")
    d.arrow("seen", "ok")
    return d


def ai_chain():
    d = D("fig_ai_chain", 1600, 470)
    d.text(40, 30, "Who answers \"what went wrong?\" The first one that can.", 24, INK, True)
    steps = [("cl", "Claude", "tried first", "ai", "🤖"),
             ("ge", "Gemini", "if Claude is busy,<br>out of credit or slow", "ai", "✨"),
             ("sv", "Saved AI answer", "the answer an AI gave<br>for the same failure", "data",
              "💾"),
             ("ru", "Rule engine", "always answers,<br>works offline", "core", "📏")]
    for i, (k, t, s, kind, ic) in enumerate(steps):
        d.box(k, 40 + i * 400, 110, 300, 200, t, s, kind, ic)
    for (a, *_), (b, *_) in zip(steps, steps[1:]):
        d.arrow(a, b, "no answer", style="dash")
    d.text(40, 350, "Every answer is checked before anyone acts on it: it must match a fixed "
           "format, name a real service and a real action, and give a confidence score. A slow "
           "AI is cut off after 12 seconds, so recovery never waits on it.", 18, MUTED, w=1520)
    return d


def sequence():
    """Sequence diagram for the payment-timeout recovery (process view)."""
    W, H = 1760, 1020
    lanes = [("Customer", "🧑‍💻"), ("Gateway", "🚪"), ("Payment", "💳"), ("Sentinel", "🛡️"),
             ("AI (Gemini)", "🤖"), ("Policy engine", "⚖️"), ("Audit trail", "🗄️")]
    xs = [110 + i * 230 for i in range(len(lanes))]
    msgs = [  # (from, to, text, style, time)
        (0, 1, "place a laptop order", "solid", ""),
        (1, 2, "POST /charge  (key idem-ORD-42-payment)", "solid", ""),
        (2, 3, "event: 504 gateway timeout", "dash", "0.00 s"),
        (3, 3, "detect: a failure!", "solid", "0.07 s"),
        (3, 4, "here is the order's timeline: what went wrong?", "solid", ""),
        (4, 3, "temporary timeout · retry · 92% sure", "dash", "~1 s"),
        (3, 5, "may a retry run by itself?", "solid", ""),
        (5, 3, "yes: safe, same key, no double charge", "dash", ""),
        (3, 2, "retry POST /charge  (same key)", "green", "~2 s"),
        (2, 3, "charged once ✓", "dash", ""),
        (3, 6, "record every step: who, what, why", "solid", "≈ 3 s"),
    ]
    parts = [f"<style>{CSS % (W, H)}</style>"]
    svg = [f'<svg width="{W}" height="{H}"><defs>']
    for k, (col, _) in ARROW.items():
        svg.append(f'<marker id="m{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
                   f'markerHeight="7" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="{col}"/>'
                   f'</marker>')
    svg.append("</defs>")
    top, bot = 140, H - 40
    for x in xs:
        svg.append(f'<line x1="{x}" y1="{top}" x2="{x}" y2="{bot}" stroke="#cbd5e1" '
                   f'stroke-width="2" stroke-dasharray="4 6"/>')
    labels = []
    for i, (a, b, t, style, tm) in enumerate(msgs):
        y = top + 50 + i * 74
        col, dash = ARROW[style]
        if a == b:
            x = xs[a]
            svg.append(f'<path d="M{x},{y - 14} h60 v28 h-56" fill="none" stroke="{col}" '
                       f'stroke-width="2.5" marker-end="url(#m{style})"/>')
            labels.append(f'<div class="lbl" style="left:{x + 160}px;top:{y}px;font-weight:600">'
                          f'{html.escape(t)}</div>')
        else:
            x1, x2 = xs[a], xs[b]
            off = 8 if x2 > x1 else -8
            svg.append(f'<line x1="{x1}" y1="{y}" x2="{x2 - off}" y2="{y}" stroke="{col}" '
                       f'stroke-width="2.5" stroke-dasharray="{dash}" '
                       f'marker-end="url(#m{style})"/>')
            labels.append(f'<div class="lbl" style="left:{(x1 + x2) / 2}px;top:{y - 16}px">'
                          f'{html.escape(t)}</div>')
        if tm:
            labels.append(f'<div class="cap" style="left:{W - 115}px;top:{y - 11}px;'
                          f'font-weight:700;color:#059669">{tm}</div>')
    svg.append("</svg>")
    parts += svg
    for x, (name, ic) in zip(xs, lanes):
        kind = "core" if name == "Sentinel" else "ai" if name.startswith("AI") else \
            "warn" if name.startswith("Policy") else "data" if name.startswith("Audit") else "svc"
        border, fill, tcol = KIND[kind]
        parts.append(f'<div class="n" style="left:{x - 100}px;top:30px;width:200px;height:100px;'
                     f'border-color:{border};background:{fill}"><div class="i">{ic}</div>'
                     f'<div class="t" style="color:{tcol};font-size:18px">{name}</div></div>')
    parts += labels
    parts.append(f'<div class="cap" style="left:{W - 130}px;top:150px;font-weight:700">TIME</div>')
    page = "<!doctype html><meta charset=utf-8><body>" + "".join(parts) + "</body>"
    shoot("fig_sequence", page, W, H)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for make in (big_picture, tiers, logical, use_cases, code_map, deployment, policy_flow,
                 idempotency, ai_chain):
        d = make()
        shoot(d.name, d.render(), d.w, d.h)
    sequence()
