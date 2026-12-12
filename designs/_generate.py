# -*- coding: utf-8 -*-
"""Generate 5 SVG design mockups for the workshop UI (Arabic, RTL)."""
import math
import os

W, H = 960, 640
FONT_MAIN = "'Rubik','Noto Kufi Arabic','Segoe UI',Tahoma,sans-serif"
FONT_MONO = "'JetBrains Mono','Cascadia Code',Consolas,monospace"


def rtl(x, y, txt, size=15, fill="#fff", weight="600", family=FONT_MAIN,
        anchor="end", extra=""):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" '
            f'font-weight="{weight}" font-family="{family}" '
            f'text-anchor="{anchor}" direction="rtl" {extra}>{txt}</text>')


def ctr(x, y, txt, size=15, fill="#fff", weight="700", family=FONT_MAIN):
    return rtl(x, y, txt, size, fill, weight, family, "middle")


# ============ 1) PIXEL (refined current default) ============
def build_pixel():
    defs = ('<pattern id="pgrid" width="24" height="24" patternUnits="userSpaceOnUse">'
            '<rect width="4" height="4" fill="#141726"/></pattern>')
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           f'<defs>{defs}</defs>',
           f'<rect width="{W}" height="{H}" fill="#1a1c2c"/>',
           f'<rect width="{W}" height="{H}" fill="url(#pgrid)"/>',
           '<rect x="16" y="16" width="928" height="56" fill="#29366f" stroke="#0d0f1c" stroke-width="4"/>',
           rtl(920, 52, "⚒ ورشة — workshop", 22, "#ffd75e"),
           rtl(60, 52, "Theme: Pixel ▦", 13, "#8b9bb4", "600", FONT_MONO, "start"),
           '<rect x="330" y="88" width="590" height="34" fill="#0d0f1c" stroke="#5a6988" stroke-width="3"/>',
           rtl(900, 111, "اكتب مهمتك هنا…", 14, "#8b9bb4"),
           '<rect x="196" y="88" width="126" height="34" fill="#f4a259" stroke="#0d0f1c" stroke-width="4"/>',
           ctr(259, 111, "إرسال المهمة ▶", 14, "#0d0f1c")]

    cards = [
        ("اكتب سكربت يحوّل الصور إلى PNG", "مكتملة", "#38b764", "gemini", "محفوظة في Drive ✔", 1.0),
        ("لخّص ملفات المستودع وارفع النتيجة", "قيد التنفيذ", "#ffd75e", "cloudflare", "بانتظار الحفظ", 0.7),
        ("ولّد خريطة بكسل للعبة", "في الانتظار", "#8b9bb4", "—", "—", 0.0),
    ]
    cy = 128
    for title, st, col, ex, drv, prog in cards:
        out += [f'<rect x="330" y="{cy}" width="590" height="118" fill="#29366f" stroke="#0d0f1c" stroke-width="4"/>',
                f'<rect x="334" y="{cy+4}" width="582" height="110" fill="none" stroke="#5a6988" stroke-width="2"/>',
                rtl(904, cy + 30, title, 17, "#ffffff"),
                f'<rect x="754" y="{cy+44}" width="150" height="26" fill="{col}" stroke="#0d0f1c" stroke-width="3"/>',
                ctr(829, cy + 63, st, 14, "#0d0f1c"),
                rtl(898, cy + 96, f"المنفّذ: {ex}", 13, "#f4a259"),
                rtl(560, cy + 96, drv, 13, "#8b9bb4"),
                f'<rect x="344" y="{cy+86}" width="180" height="12" fill="#141726" stroke="#0d0f1c" stroke-width="2"/>',
                f'<rect x="346" y="{cy+88}" width="{int(176*prog)}" height="8" fill="#38b764"/>']
        cy += 134

    out += ['<rect x="24" y="88" width="286" height="446" fill="#29366f" stroke="#0d0f1c" stroke-width="4"/>',
            rtl(296, 118, "فريق الورشة", 16, "#ffd75e"),
            rtl(296, 152, "المنسّق: Cohere", 13, "#8b9bb4"),
            rtl(296, 186, "الحرفيّون:", 13, "#8b9bb4")]
    providers = [("gemini", "#38b764", "جاهز"),
                 ("cloudflare", "#38b764", "جاهز"),
                 ("openrouter", "#ffd75e", "تبريد")]
    py = 200
    for name, col, stt in providers:
        out += [rtl(296, py + 18, name, 13, "#ffffff", "600", FONT_MONO),
                f'<rect x="40" y="{py+6}" width="120" height="12" fill="#141726" stroke="#0d0f1c" stroke-width="2"/>',
                f'<rect x="42" y="{py+8}" width="114" height="8" fill="{col}"/>',
                rtl(52, py + 17, stt, 11, "#0d0f1c", "700", FONT_MAIN, "start")]
        py += 34
    out += [rtl(296, py + 30, "Google Drive: متصل ✔", 13, "#38b764"),
            rtl(296, py + 56, "بيئة التنفيذ: عامل واحد متصل", 13, "#8b9bb4"),
            "</svg>"]
    return "\n".join(out)


# ============ 2) QUEST BOARD ============
def build_quest():
    wood = []
    for i, x in enumerate(range(0, W, 96)):
        col = "#5b3a1e" if i % 2 == 0 else "#523319"
        wood.append(f'<rect x="{x}" y="0" width="90" height="{H}" fill="{col}"/>')
        wood.append(f'<circle cx="{x+45}" cy="30" r="2" fill="#3b2512"/>')
        wood.append(f'<circle cx="{x+45}" cy="{H-30}" r="2" fill="#3b2512"/>')
    quests = [
        ("اكتب سكربت يحوّل الصور إلى PNG", "منفّذ: gemini • مكافأة: نتيجة + Drive", "مكتملة", "#3f6b3a", -2),
        ("لخّص ملفات المستودع وارفع النتيجة", "منفّذ: cloudflare • رفع إلى GitHub", "قيد التنفيذ", "#8a6d1f", 1.5),
        ("ولّد خريطة بكسل للعبة", "بانتظار حرفيّ متاح…", "في الانتظار", "#6b6b6b", -1),
    ]
    cards = []
    for i, (title, sub, st, seal, rot) in enumerate(quests):
        qx = 130 + (i * 260)
        qy = 200 if i != 1 else 380
        if i == 1:
            qx = 400
        sym = "✓" if st == "مكتملة" else "⚑"
        cards += [f'<g transform="rotate({rot} {qx+145} {qy+90})">',
                  f'<rect x="{qx}" y="{qy}" width="290" height="180" rx="3" fill="#f1e0c0" stroke="#c9b28a" stroke-width="3"/>',
                  f'<rect x="{qx+8}" y="{qy+8}" width="274" height="164" rx="2" fill="none" stroke="#b89a6a" stroke-width="1.5" stroke-dasharray="6 4"/>',
                  f'<circle cx="{qx+145}" cy="{qy+26}" r="16" fill="{seal}"/>',
                  f'<circle cx="{qx+145}" cy="{qy+26}" r="16" fill="none" stroke="#00000033" stroke-width="2"/>',
                  ctr(qx + 145, qy + 31, sym, 14, "#f1e0c0"),
                  rtl(qx + 270, qy + 72, title, 14.5, "#3b2a14", "700"),
                  rtl(qx + 270, qy + 98, sub, 12, "#6b5433", "500"),
                  f'<line x1="{qx+40}" y1="{qy+118}" x2="{qx+250}" y2="{qy+118}" stroke="#b89a6a" stroke-width="1"/>',
                  f'<rect x="{qx+95}" y="{qy+132}" width="100" height="26" rx="13" fill="{seal}"/>',
                  ctr(qx + 145, qy + 150, st, 12.5, "#f7ecd7"),
                  '</g>']
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">']
    out += wood
    out += ['<path d="M 80 60 L 880 60 L 860 110 L 100 110 Z" fill="#6e4423" stroke="#3b2512" stroke-width="4"/>',
            ctr(480, 94, "📜 لوحة مهام الورشة", 24, "#f7ecd7"),
            '<rect x="150" y="128" width="660" height="42" rx="4" fill="#f1e0c0" stroke="#c9b28a" stroke-width="3"/>',
            ctr(480, 155, "اكتب مهمتك… ✒", 15, "#8a7147")]
    out += cards
    out += ['<rect x="150" y="570" width="660" height="44" rx="4" fill="#6e4423" stroke="#3b2512" stroke-width="3"/>',
            ctr(480, 598, "المنسّق: Cohere • الحرفيّون: gemini / cloudflare / openrouter • Drive متصل ✔",
                13.5, "#f7ecd7"),
            "</svg>"]
    return "\n".join(out)


# ============ 3) CRT TERMINAL ============
def build_term():
    lines = [
        ("workshop@vps:~$ tail -f tasks.log", "#33ff66", "700", 16),
        ("[12:04:01] QUEUED  #a3f2  ولّد خريطة بكسل للعبة", "#33ff66", "400", 13.5),
        ("[12:04:03] ROUTE   coordinator=cohere → gemini ✔ (free)", "#9dffb0", "400", 13.5),
        ("[12:04:05] RUN     #b7c1  لخّص ملفات المستودع", "#ffd75e", "400", 13.5),
        ("           └─ cloudflare ▓▓▓▓▓▓▓░░░ 70%  retry=0/3", "#ffd75e", "400", 13.5),
        ("[12:03:44] OK      #98d0  سكربت تحويل الصور", "#33ff66", "400", 13.5),
        ("           └─ gemini 1.8s • drive=saved ✔ github=pushed ✔", "#9dffb0", "400", 13.5),
        ("[SANDBOX] worker online: cloudshell-01 (no secrets)", "#6fe3ff", "400", 13.5),
        ("[SANDBOX] claimed job #j41 → exit 0 → 42 bytes out", "#6fe3ff", "400", 13.5),
        ("[SANDBOX] output: مرحبا من بيئة التنفيذ", "#6fe3ff", "400", 13.5),
        ("workshop@vps:~$ ▌", "#33ff66", "700", 15),
    ]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           '<defs><pattern id="scan" width="4" height="4" patternUnits="userSpaceOnUse">'
           '<rect width="4" height="2" fill="#0a0f0a"/><rect y="2" width="4" height="2" fill="#0c120c"/></pattern></defs>',
           f'<rect width="{W}" height="{H}" fill="url(#scan)"/>',
           '<rect x="24" y="24" width="912" height="592" fill="#050805" stroke="#33ff66" stroke-width="2"/>',
           '<rect x="24" y="24" width="912" height="36" fill="#0f1a0f"/>',
           rtl(908, 48, "● ● ●  الطرفية", 13, "#33ff66", "600", FONT_MONO),
           rtl(52, 48, "workshop — terminal", 13, "#1f5a2b", "600", FONT_MONO, "start")]
    ly = 100
    for txt, col, wt, sz in lines:
        out.append(rtl(908, ly, txt, sz, col, wt, FONT_MONO))
        ly += 40
    out.append("</svg>")
    return "\n".join(out)


# ============ 4) BLUEPRINT ============
def build_bp():
    grid = []
    for x in range(0, W + 1, 24):
        grid.append(f'<line x1="{x}" y1="0" x2="{x}" y2="{H}" stroke="#1b4d75" stroke-width="0.5"/>')
    for y in range(0, H + 1, 24):
        grid.append(f'<line x1="0" y1="{y}" x2="{W}" y2="{y}" stroke="#1b4d75" stroke-width="0.5"/>')
    specs = [
        ("TASK-014", "سكربت تحويل الصور", "STATUS: DONE • EXEC: gemini", 90, 300, "#2fd27d"),
        ("TASK-015", "تلخيص المستودع", "STATUS: RUN • EXEC: cloudflare", 370, 300, "#ffd75e"),
        ("TASK-016", "خريطة بكسل", "STATUS: QUEUED • EXEC: —", 650, 300, "#9db6c9"),
    ]
    cards = []
    for code, title, spec, x, y, col in specs:
        cards += [f'<rect x="{x}" y="{y}" width="220" height="150" fill="none" stroke="{col}" stroke-width="1.5"/>',
                  f'<path d="M {x} {y+14} L {x+14} {y} M {x+206} {y} L {x+220} {y+14} '
                  f'M {x} {y+136} L {x+14} {y+150} M {x+206} {y+150} L {x+220} {y+136}" '
                  f'stroke="{col}" stroke-width="1.5" fill="none"/>',
                  rtl(x + 208, y + 30, code, 13, col, "700", FONT_MONO),
                  rtl(x + 208, y + 58, title, 14, "#dff1ff", "600"),
                  rtl(x + 208, y + 84, spec, 10.5, "#9db6c9", "500", FONT_MONO),
                  f'<line x1="{x+12}" y1="{y+110}" x2="{x+208}" y2="{y+110}" stroke="#9db6c9" stroke-width="0.5" stroke-dasharray="3 3"/>',
                  rtl(x + 208, y + 132, "budget: 12000 chars", 10, "#6f93ad", "400", FONT_MONO)]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           f'<rect width="{W}" height="{H}" fill="#0f3a5c"/>']
    out += grid
    out += ['<rect x="30" y="30" width="900" height="580" fill="none" stroke="#dff1ff" stroke-width="1.5" stroke-dasharray="10 6"/>',
            rtl(900, 70, "الورشة — مخطط تدفّق المهام", 21, "#dff1ff", "700"),
            rtl(900, 96, "REV C • SCALE 1:1 • FREE-TIER ONLY", 11, "#9db6c9", "500", FONT_MONO),
            '<line x1="60" y1="220" x2="900" y2="220" stroke="#2fd27d" stroke-width="1" stroke-dasharray="8 5"/>',
            rtl(480, 213, "طابور → منسّق (Cohere) → منفّذون مجانيون", 12, "#9db6c9", "500", FONT_MONO, "middle"),
            '<rect x="330" y="480" width="300" height="110" fill="none" stroke="#dff1ff" stroke-width="1.5"/>',
            ctr(480, 512, "بيئة التنفيذ (Sandbox)", 14, "#dff1ff", "700"),
            ctr(480, 538, "worker: cloudshell-01", 11.5, "#9db6c9", "500", FONT_MONO),
            ctr(480, 560, "no secrets • timeout 300s", 11.5, "#6fe3ff", "500", FONT_MONO),
            '<line x1="200" y1="535" x2="330" y2="535" stroke="#dff1ff" stroke-width="1"/>',
            '<path d="M 322 531 L 330 535 L 322 539 Z" fill="#dff1ff"/>',
            '<line x1="630" y1="535" x2="760" y2="535" stroke="#dff1ff" stroke-width="1"/>',
            '<path d="M 752 531 L 760 535 L 752 539 Z" fill="#dff1ff"/>',
            rtl(320, 527, "سكربت", 11, "#9db6c9", "500", FONT_MONO),
            ctr(800, 528, "Drive / GitHub", 11.5, "#9db6c9", "500", FONT_MONO),
            '<rect x="620" y="550" width="250" height="52" fill="none" stroke="#dff1ff" stroke-width="1"/>',
            rtl(856, 572, "المشروع: workshop", 12, "#dff1ff", "600"),
            rtl(856, 590, "الورقة: 04 • التصميم: مخطط", 10.5, "#9db6c9", "400", FONT_MONO)]
    out += cards
    out.append("</svg>")
    return "\n".join(out)


# ============ 5) SCI-FI HUD ============
def gauge(cx, cy, r, frac, col):
    a0, a1 = 135, 405
    a = a0 + (a1 - a0) * frac
    x0, y0 = cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0))
    x1, y1 = cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))
    large = 1 if (a1 - a0) * frac > 180 else 0
    return (f'<path d="M {x0:.1f} {y0:.1f} A {r} {r} 0 {large} 1 {x1:.1f} {y1:.1f}" '
            f'fill="none" stroke="{col}" stroke-width="7" stroke-linecap="round"/>'
            f'<path d="M {cx - r} {y0:.1f} A {r} {r} 0 1 1 {cx + r} {y0:.1f}" '
            f'fill="none" stroke="#12303a" stroke-width="7" stroke-linecap="round"/>')


def build_hud():
    feed = [
        ("#a3f2 خريطة بكسل", "في الانتظار — بانتظار حرفيّ", "#ff9e00", 0.0),
        ("#b7c1 تلخيص المستودع", "قيد التنفيذ — cloudflare", "#00e5ff", 0.7),
        ("#98d0 تحويل الصور", "مكتملة — gemini • Drive ✔", "#37ff8b", 1.0),
    ]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           '<defs><radialGradient id="glow" cx="50%" cy="40%" r="70%">'
           '<stop offset="0%" stop-color="#0a2430"/><stop offset="100%" stop-color="#05070d"/>'
           '</radialGradient></defs>',
           f'<rect width="{W}" height="{H}" fill="url(#glow)"/>',
           ctr(480, 56, "◆ WORKSHOP // مركز التحكم", 22, "#7fe9ff", "700", FONT_MONO),
           '<line x1="120" y1="76" x2="840" y2="76" stroke="#123f4d" stroke-width="1"/>']
    gauges = [("2/3", 200, 0.66, "#00e5ff", "معالجات نشطة", "#7fe9ff"),
              ("90%", 380, 0.9, "#37ff8b", "نسبة النجاح", "#a8ffc9"),
              ("1", 560, 0.33, "#ff9e00", "بيئات تنفيذ", "#ffd9a8")]
    for val, cy, frac, col, label, tcol in gauges:
        out += [gauge(180, cy, 72, frac, col),
                ctr(180, cy - 8, val, 24, tcol, "700", FONT_MONO),
                ctr(180, cy + 16, label, 12, "#4d7f8f", "500")]
    fy = 130
    for title, sub, col, p in feed:
        out += [f'<rect x="330" y="{fy}" width="590" height="86" rx="10" fill="#0a1620" stroke="{col}" stroke-width="1"/>',
                f'<rect x="330" y="{fy}" width="590" height="86" rx="10" fill="none" stroke="{col}" stroke-width="4" opacity="0.12"/>',
                rtl(904, fy + 30, title, 15, "#dff6ff", "700", FONT_MONO),
                rtl(904, fy + 56, sub, 12, col, "500"),
                f'<rect x="344" y="{fy+66}" width="180" height="8" rx="4" fill="#12303a"/>',
                f'<rect x="344" y="{fy+66}" width="{int(180*p)}" height="8" rx="4" fill="{col}"/>']
        fy += 100
    out += ['<rect x="330" y="460" width="590" height="42" rx="21" fill="#0a1620" stroke="#123f4d" stroke-width="1.5"/>',
            rtl(894, 487, "اكتب مهمتك…", 13, "#4d7f8f"),
            '<rect x="344" y="466" width="110" height="30" rx="15" fill="#00e5ff" opacity="0.9"/>',
            ctr(399, 487, "إرسال ▶", 13, "#05070d", "700"),
            "</svg>"]
    return "\n".join(out)


os.makedirs("/workspace/github__Hamody44__Taskmesh/designs", exist_ok=True)
base = "/workspace/github__Hamody44__Taskmesh/designs/"
files = {
    "01-pixel-refined.svg": build_pixel(),
    "02-quest-board.svg": build_quest(),
    "03-crt-terminal.svg": build_term(),
    "04-blueprint.svg": build_bp(),
    "05-scifi-hud.svg": build_hud(),
}
for name, content in files.items():
    with open(base + name, "w", encoding="utf-8") as fh:
        fh.write(content)
    print(name, os.path.getsize(base + name), "bytes")
