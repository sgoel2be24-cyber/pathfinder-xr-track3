#!/usr/bin/env python3
"""
build_deck.py - fill the organisers' submission template with our content.

Usage:
  python tools/build_deck.py --team "TeamName" --college "CollegeName" \
      --members "Name 1|Name 2|Name 3" [--repo URL] [--video URL]

Reads results/bench_final.json and results/deck_data.json, writes
docs/<College>_<Team>.pptx. Speaker notes on every slide double as the
demo-video script.
"""
import argparse
import json
import os

from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG = RGBColor(0x0A, 0x0E, 0x1A)
PANEL = RGBColor(0x12, 0x1C, 0x36)
PANEL2 = RGBColor(0x0D, 0x1B, 0x3E)
CYAN = RGBColor(0x00, 0xB4, 0xD8)
BLUE = RGBColor(0x15, 0x65, 0xC0)
GREEN = RGBColor(0x00, 0xC9, 0xA7)
ORANGE = RGBColor(0xF5, 0x9E, 0x0B)
TEXT = RGBColor(0xE8, 0xED, 0xF5)
MUTED = RGBColor(0x9A, 0xA7, 0xBD)
GRID = RGBColor(0x2A, 0x36, 0x55)
BODY = "Calibri"
MONO = "Courier New"


def txt(slide, x, y, w, h, paras, size=14, color=TEXT, bold=False, font=BODY, align=PP_ALIGN.LEFT,
        anchor=MSO_ANCHOR.TOP, name=None, spacing=4):
    """paras: str | list of str | list of list of (text, {opts}) runs."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.03)
    tf.vertical_anchor = anchor
    if isinstance(paras, str):
        paras = [paras]
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(spacing)
        runs = para if isinstance(para, list) else [(para, {})]
        for t, o in runs:
            r = p.add_run()
            r.text = t
            f = r.font
            f.name = o.get("font", font)
            f.size = Pt(o.get("size", size))
            f.bold = o.get("bold", bold)
            f.italic = o.get("italic", False)
            f.color.rgb = o.get("color", color)
    return tb


def card(slide, x, y, w, h, fill=PANEL, name=None, radius=0.06):
    s = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    s.adjustments[0] = radius
    s.fill.solid()
    s.fill.fore_color.rgb = fill
    s.line.fill.background()
    s.shadow.inherit = False
    if name:
        s.name = name
    return s


def badge(slide, x, y, d, label, fill=CYAN, color=BG, size=14):
    s = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    s.fill.solid()
    s.fill.fore_color.rgb = fill
    s.line.fill.background()
    tf = s.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    r = p.add_run()
    r.text = label
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.name = BODY
    r.font.color.rgb = color
    return s


def box(slide, x, y, w, h, title, sub, accent):
    c = card(slide, x, y, w, h, PANEL)
    c.line.color.rgb = accent
    c.line.width = Pt(1.25)
    txt(slide, x + 0.05, y + 0.06, w - 0.1, 0.3, title, size=11, bold=True, color=TEXT, align=PP_ALIGN.CENTER)
    txt(slide, x + 0.05, y + 0.34, w - 0.1, h - 0.38, sub, size=9, color=MUTED, align=PP_ALIGN.CENTER, spacing=0)


def arrow(slide, x1, y1, x2, y2, color=CYAN):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.rgb = color
    c.line.width = Pt(1.75)
    ln = c.line._get_or_add_ln()
    from lxml import etree
    tail = etree.SubElement(ln, "{http://schemas.openxmlformats.org/drawingml/2006/main}tailEnd")
    tail.set("type", "triangle")
    tail.set("w", "med")
    tail.set("len", "med")
    return c


def code(slide, x, y, w, h, lines, size=9, color=TEXT):
    card(slide, x, y, w, h, RGBColor(0x05, 0x08, 0x12))
    return txt(slide, x + 0.12, y + 0.08, w - 0.24, h - 0.16, lines, size=size, color=color, font=MONO, spacing=0)


def style_axis(ax, size=9):
    ax.tick_labels.font.size = Pt(size)
    ax.tick_labels.font.color.rgb = MUTED
    ax.tick_labels.font.name = BODY
    ax.format.line.color.rgb = GRID


def no_frame(chart):
    """Remove the chart area's fill and border (dark slide background shows through)."""
    from lxml import etree
    from pptx.oxml.ns import qn
    cs = chart._chartSpace
    old = cs.find(qn("c:spPr"))
    if old is not None:
        cs.remove(old)
    sp = etree.Element(qn("c:spPr"))
    etree.SubElement(sp, qn("a:noFill"))
    ln = etree.SubElement(sp, qn("a:ln"))
    etree.SubElement(ln, qn("a:noFill"))
    cs.find(qn("c:chart")).addnext(sp)
    pa = cs.find(qn("c:chart")).find(qn("c:plotArea"))
    old = pa.find(qn("c:spPr"))
    if old is not None:
        pa.remove(old)
    sp2 = etree.Element(qn("c:spPr"))
    etree.SubElement(sp2, qn("a:noFill"))
    ln2 = etree.SubElement(sp2, qn("a:ln"))
    etree.SubElement(ln2, qn("a:noFill"))
    ext = pa.find(qn("c:extLst"))
    if ext is not None:
        ext.addprevious(sp2)
    else:
        pa.append(sp2)
    # rounded corners off (an explicit element keeps PowerPoint from adding them)
    rc = cs.find(qn("c:roundedCorners"))
    if rc is None:
        rc = etree.Element(qn("c:roundedCorners"))
        cs.insert(0, rc)
    rc.set("val", "0")


def notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text


def set_runs_text(shape, texts):
    """Replace text of each paragraph of a template shape, keeping its formatting."""
    paras = shape.text_frame.paragraphs
    for p, t in zip(paras, texts):
        if p.runs:
            p.runs[0].text = t
            for r in p.runs[1:]:
                r.text = ""


def find(slide, name):
    for s in slide.shapes:
        if s.name == name:
            return s
    raise KeyError(name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", default="TeamName")
    ap.add_argument("--college", default="CollegeName")
    ap.add_argument("--members", default="Member 1|Member 2|Member 3|Member 4")
    ap.add_argument("--repo", default="github.com/sgoel2be24-cyber/pathfinder-xr-track3")
    ap.add_argument("--video", default="<demo video link>")
    ap.add_argument("--template", default=os.path.join(ROOT, "docs", "Submission_template.pptx"))
    a = ap.parse_args()

    bench = json.load(open(os.path.join(ROOT, "results", "bench_final.json")))
    dd = json.load(open(os.path.join(ROOT, "results", "deck_data.json")))
    by = {(r["sc"], r["seq"]): r for r in bench}
    seqs = sorted({r["seq"] for r in bench})

    def mean(sc, k):
        v = [by[(sc, s)][k] for s in seqs]
        return sum(v) / len(v)
    ate_a, ate_b, const = mean("A", "ate"), mean("B", "ate"), mean("A", "trivial")
    blind_a = mean("A", "blind")
    peak = max(r.get("peak_mb", 0) for r in bench)
    ms_plain = dd.get("ms_per_s_plain", 3.0)
    gain_a = 1 - ate_a / const
    abl = dd["ablation"]
    deg = dd["degrade"]

    prs = Presentation(a.template)
    S = prs.slides

    # ---------------- 1. title ----------------
    s = S[0]
    set_runs_text(find(s, "Text 7"), ["TRACK 03"])
    set_runs_text(find(s, "Text 10"), [a.team, a.college])
    members = [m.strip() for m in a.members.split("|") if m.strip()]
    txt(s, 5.6, 2.85, 3.6, 1.3, members, size=13, color=TEXT, name="Members", spacing=1)
    txt(s, 0.55, 4.2, 8.6, 0.5, [[("Path Finder", {"bold": True, "color": CYAN, "size": 22}),
                                  ("  ·  6-DoF trajectory from a jammed IMU", {"color": TEXT, "size": 18})]],
        name="Project title")
    txt(s, 0.55, 4.72, 8.6, 0.5, "Trajectory Estimation Under Sensor Degradation  ·  "
        "pure-Python estimator, no dependencies", size=13, color=MUTED, name="Project subtitle")
    notes(s, f"Hi, we are team {a.team} from {a.college}. This is Path Finder, our Track 03 solution: "
             "a pure-Python estimator that reconstructs the full 6-DoF trajectory of an aircraft from a "
             "jammed, degrading IMU, including the final five seconds after the IMU dies.")

    # ---------------- 2. problem ----------------
    s = S[1]
    txt(s, 0.4, 1.1, 5.0, 0.4, "Navigate on a dying IMU", size=22, bold=True)
    txt(s, 0.4, 1.6, 5.0, 2.6, [
        "A GPS-denied aircraft flies its mission on an IMU alone. Jamming ramps up noise, bias drift, "
        "spikes, stuck readings and dropouts, until the IMU fails 5 s before the target.",
        "From the degraded CSV only, output a 6-DoF pose for every IMU frame: through 2-second "
        "dropouts and through the blind final 5 seconds.",
        [("Hard limits: ", {"bold": True, "color": CYAN}),
         ("≤ 8 MB peak RAM · ≤ 20 ms per IMU-second · 1 CPU thread · Python · offline", {})],
    ], size=14, spacing=10)
    # right: degradation stats
    card(s, 5.75, 1.1, 3.85, 3.95, PANEL)
    txt(s, 5.95, 1.2, 3.5, 0.35, f"What jamming did to {dd['overlay']['seq'].replace('_', ' ')}", size=12,
        bold=True, color=CYAN)
    stats = [
        (f"{deg['dropped_total']:,}", "rows dropped (incl. bursts)"),
        (f"{deg['stuck_samples']:,}", "stuck samples"),
        (f"{deg['spikes']:,} · {deg['duplicated_rows']}", "spikes · duplicated rows"),
        (f"{deg['failure_frames'] * deg['median_dt_s']:.0f} s", "blind tail, sensor dead"),
    ]
    for i, (big, small) in enumerate(stats):
        yy = 1.6 + i * 0.62
        txt(s, 5.95, yy, 1.6, 0.5, big, size=22, bold=True, color=TEXT)
        txt(s, 7.55, yy + 0.08, 1.95, 0.5, small, size=11, color=MUTED)
    naive = dd["overlay"]["naive_final_err_m"]
    txt(s, 5.95, 4.15, 3.5, 0.8, [[("Naive double integration ends ", {}),
                                   (f"{naive:,.0f} m", {"bold": True, "color": ORANGE}),
                                   (" off target on this flight.", {})]], size=12, color=TEXT)
    notes(s, "The problem: the aircraft only has an IMU, and jamming makes it worse over time: more noise, "
             "drifting bias, spikes, stuck values and dropped samples, until it dies five seconds before "
             "the target. We must still output a pose for every IMU frame, within 8 MB and 20 ms per second "
             f"of data. Integrating the accelerometer twice, the textbook approach, ends {naive:,.0f} metres "
             "off on this flight.")

    # ---------------- 3. solution ----------------
    s = S[2]
    items = [
        ("Clean & detect", "Auto-detects column order, units and time scale. Flags duplicate, stuck, spiky "
                           "and NaN rows; finds the blind tail."),
        ("Rest-anchored attitude", "Gyro bias from every rest period, gravity-aligned start, forward + backward "
                                   "Mahony filter: roll/pitch within a few degrees."),
        ("Rotor-drag velocity", "On a multirotor, sideways specific force ≈ −0.19 × body velocity: a drift-free "
                                "velocity sensor hidden in the accelerometer."),
        ("Bounded-motion smoother", "Kalman + RTS smoother with weak 'stays in its area' priors. Dropouts and "
                                    "the blind 5 s become damped dead reckoning."),
    ]
    for i, (t, d) in enumerate(items):
        cx = 0.4 + (i % 2) * 4.65
        cy = 1.15 + (i // 2) * 2.0
        card(s, cx, cy, 4.45, 1.8, PANEL)
        badge(s, cx + 0.22, cy + 0.25, 0.55, str(i + 1), fill=GREEN if i == 2 else CYAN)
        txt(s, cx + 0.95, cy + 0.22, 3.35, 0.4, t, size=16, bold=True)
        txt(s, cx + 0.95, cy + 0.65, 3.35, 1.1, d, size=12, color=MUTED, spacing=0)
    notes(s, "Our solution has four parts. One: clean the stream; we detect the column order and units "
             "ourselves and reject duplicates, stuck values, spikes and invalid rows. Two: attitude anchored "
             "on rest periods, which gives the gyro bias, then a forward and backward complementary filter. "
             "Three, the key idea: on a multirotor, the sideways accelerometer reading is proportional to "
             "velocity because of rotor drag, so the accelerometer secretly measures velocity. Four: a "
             "Kalman smoother with weak priors that the vehicle stays in its area, which turns dropouts and "
             "the blind tail into damped dead reckoning.")

    # ---------------- 4. architecture ----------------
    s = S[3]
    row1 = [("Input", "degraded\nimu0/data.csv"), ("Load", "columns, units,\nint64 ns"),
            ("Clean", "dup · stuck · spike\nNaN · blind tail"), ("20 ms blocks", "dropouts →\nempty blocks"),
            ("Rest detect", "gyro bias,\ngravity")]
    row2 = [("Attitude", "fwd + back\nMahony filter"), ("10 Hz features", "world accel,\nbody force"),
            ("Drag velocity", "f⊥ ≈ −k·v\nmotors-on only"), ("KF + RTS", "[p, v, b, c]\nper axis"),
            ("Output", "one TUM pose\nper input row")]
    bw, bh, gap = 1.62, 0.95, 0.27
    x0 = 0.4
    for i, (t, d) in enumerate(row1):
        x = x0 + i * (bw + gap)
        box(s, x, 1.25, bw, bh, t, d, CYAN if i else ORANGE)
        if i:
            arrow(s, x - gap + 0.02, 1.25 + bh / 2, x - 0.02, 1.25 + bh / 2)
    xr = x0 + 4 * (bw + gap) + bw / 2
    arrow(s, xr, 1.25 + bh + 0.02, xr, 2.65 - 0.02)
    for i, (t, d) in enumerate(row2):
        x = x0 + (4 - i) * (bw + gap)
        box(s, x, 2.65, bw, bh, t, d, GREEN if t in ("Drag velocity", "KF + RTS") else (ORANGE if t == "Output" else CYAN))
        if i:
            arrow(s, x + bw + gap - 0.02, 2.65 + bh / 2, x + bw + 0.02, 2.65 + bh / 2)
    chips = [(f"{peak:.1f} MB", "peak heap (limit 8)"), (f"{ms_plain:.1f} ms", "per IMU-second (limit 20)"),
             ("0", "dependencies · Python stdlib"), ("1", "CPU thread · offline")]
    for i, (big, small) in enumerate(chips):
        cx = 0.4 + i * 2.32
        card(s, cx, 4.0, 2.15, 1.1, PANEL2)
        txt(s, cx + 0.1, 4.05, 1.95, 0.55, big, size=24, bold=True, color=CYAN, align=PP_ALIGN.CENTER)
        txt(s, cx + 0.1, 4.6, 1.95, 0.45, small, size=11, color=MUTED, align=PP_ALIGN.CENTER)
    notes(s, "Here is the pipeline. Rows are parsed into compact arrays, cleaned, averaged into 20 millisecond "
             "blocks where dropouts simply become empty blocks, and rest periods are detected. Attitude runs "
             "forward and backward from the first rest. At 10 hertz we form world-frame acceleration and the "
             "drag velocity, and a Kalman plus Rauch-Tung-Striebel smoother per axis fuses everything. Finally "
             f"we interpolate a pose back onto every input timestamp. It is pure standard-library Python: "
             f"{peak:.1f} megabytes peak heap and about {ms_plain:.0f} milliseconds per second of IMU data.")

    # ---------------- 5. final output ----------------
    s = S[4]
    set_runs_text(find(s, "Text 2"), ["Track Final Output"])
    txt(s, 0.4, 1.05, 4.3, 0.35, "estimated_trajectory.txt (TUM)", size=13, bold=True, color=ORANGE)
    code(s, 0.4, 1.42, 4.3, 1.2, [
        "# timestamp tx ty tz qx qy qz qw",
        "1403636579.758555392 0.000 0.000 0.000",
        "      0.0271 -0.8138 0.0000 0.5805",
        "…  one pose per IMU row, incl. blind 5 s",
    ], size=9)
    txt(s, 0.4, 2.72, 4.3, 0.35, "team_name.zip", size=13, bold=True, color=ORANGE)
    code(s, 0.4, 3.09, 4.3, 1.95, [
        "team_name.zip",
        "├── estimated_trajectory.txt",
        "├── metadata.json   runtime · heap · CPU",
        "└── src/",
        "    ├── main.py     python3 main.py in out",
        "    └── README.md",
    ], size=9)
    # results table
    rows = len(seqs) + 2
    gfr = s.shapes.add_table(rows, 4, Inches(4.95), Inches(1.05), Inches(4.65), Inches(0.27 * rows))
    tbl = gfr.table
    from pptx.oxml.ns import qn
    sid = tbl._tbl.tblPr.find(qn("a:tableStyleId"))
    sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"   # "No Style, No Grid"
    for rr in tbl.rows:
        rr.height = Inches(0.26)
    tbl.columns[0].width = Inches(1.65)
    for c in range(1, 4):
        tbl.columns[c].width = Inches(1.0)
    hdr = ["EuRoC sequence", "constant", "ours A", "ours B"]

    def cell(r, c, t, bold=False, color=TEXT, fill=None, size=10.5):
        ce = tbl.cell(r, c)
        ce.text = ""
        ce.margin_left = ce.margin_right = Inches(0.06)
        ce.margin_top = ce.margin_bottom = Inches(0.01)
        p = ce.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.RIGHT
        run = p.add_run()
        run.text = t
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.name = BODY
        run.font.color.rgb = color
        ce.fill.solid()
        ce.fill.fore_color.rgb = fill or (PANEL if r % 2 else PANEL2)
        ce.vertical_anchor = MSO_ANCHOR.MIDDLE
    for c, h in enumerate(hdr):
        cell(0, c, h, bold=True, color=BG, fill=ORANGE)
    for i, sq in enumerate(seqs, 1):
        ra, rb = by[("A", sq)], by[("B", sq)]
        cell(i, 0, sq.replace("_", " "))
        cell(i, 1, f"{ra['trivial']:.2f}", color=MUTED)
        cell(i, 2, f"{ra['ate']:.2f}", bold=True)
        cell(i, 3, f"{rb['ate']:.2f}")
    cell(rows - 1, 0, "mean ATE [m]", bold=True, color=CYAN, fill=PANEL2)
    cell(rows - 1, 1, f"{const:.2f}", bold=True, color=MUTED, fill=PANEL2)
    cell(rows - 1, 2, f"{ate_a:.2f}", bold=True, color=CYAN, fill=PANEL2)
    cell(rows - 1, 3, f"{ate_b:.2f}", bold=True, color=CYAN, fill=PANEL2)
    txt(s, 4.95, 4.98, 4.65, 0.3, "ATE RMSE [m] after SE(3) alignment vs EuRoC ground truth. "
        "A/B: see brownie slide.", size=10, color=MUTED)
    notes(s, "Our output is exactly what the evaluator expects: a TUM file with one pose per IMU row, "
             "nanosecond timestamps converted exactly to seconds, and the zip bundle with metadata. On all "
             "eleven EuRoC sequences degraded with the organisers' script, mean absolute trajectory error is "
             f"{ate_a:.2f} metres, versus {const:.2f} for the best possible constant-position guess, a "
             f"{gain_a:.0%} reduction.")

    # ---------------- 6. differentiation ----------------
    s = S[5]
    bars = [("Constant position", abl["constant"], MUTED),
            ("Bounded priors only", abl["priors"], BLUE),
            ("+ Rotor drag (ours)", abl["full"], GREEN)]
    vmax = max(v for _, v, _ in bars) * 1.45
    bx, bwid = 0.4, 4.6
    lab_w = 1.75
    track = bwid - lab_w - 0.1
    for i, (lab, v, col) in enumerate(bars):
        yy = 1.62 + i * 0.85
        txt(s, bx, yy, lab_w, 0.55, lab, size=13, bold=(i == 2), color=TEXT if i == 2 else MUTED,
            anchor=MSO_ANCHOR.MIDDLE)
        card(s, bx + lab_w, yy + 0.06, track, 0.43, PANEL2, radius=0.15)
        bar = card(s, bx + lab_w, yy + 0.06, track * v / vmax, 0.43, col, radius=0.15)
        bar.name = f"bar {lab}"
        txt(s, bx + lab_w + track * v / vmax + 0.08, yy, 0.9, 0.55, f"{v:.2f} m", size=15, bold=True,
            color=TEXT, anchor=MSO_ANCHOR.MIDDLE)
    txt(s, 0.4, 1.05, 4.6, 0.4, "Mean ATE over 11 EuRoC flights (scenario A)", size=13, bold=True, color=GREEN)
    txt(s, 0.4, 4.3, 4.6, 0.8, [[("Plain double integration: ", {"bold": True, "color": ORANGE}),
                                  (f"{abl['naive']:.0f} m mean ATE, even with our cleaned attitude. Off this chart.", {})]],
        size=11, color=MUTED)
    diffs = [
        ("Velocity from physics", "Rotor drag turns the accelerometer into a drift-free velocity sensor "
                                  "(k = 0.19 s⁻¹, same on all 11 flights)."),
        ("Zero dependencies", f"Pure standard-library Python: {peak:.1f} MB heap, ~{ms_plain:.0f} ms per "
                              "IMU-second, 1 thread."),
        ("Survives the column trap", "degrade_imu.py assumes accel-first; EuRoC is gyro-first. We detect "
                                     "the accelerometer by |f| ≈ g and test both cases."),
        ("Format-exact output", "One pose per input row, duplicates and gaps included. 12/12 input-format "
                                "tests pass."),
    ]
    for i, (t, d) in enumerate(diffs):
        yy = 1.1 + i * 1.0
        badge(s, 5.3, yy + 0.08, 0.42, str(i + 1), fill=GREEN, size=12)
        txt(s, 5.85, yy, 3.75, 0.35, t, size=14, bold=True)
        txt(s, 5.85, yy + 0.33, 3.75, 0.65, d, size=11, color=MUTED, spacing=0)
    notes(s, "What makes this different. First, physics: rotor drag gives us velocity, and adding it cuts "
             f"error from {abl['priors']:.2f} to {abl['full']:.2f} metres on average. Second, zero dependencies "
             "and a tiny footprint. Third, we noticed the degradation script assumes accelerometer-first "
             "columns while EuRoC is gyro-first, so we detect the sensors ourselves and test both cases. "
             "Fourth, the output format is exact, and checked by twelve automated tests.")

    # ---------------- 7. demo & setup ----------------
    s = S[6]
    txt(s, 0.4, 1.05, 5.2, 0.35, "Run it (Python 3.8+, nothing to install)", size=13, bold=True, color=ORANGE)
    code(s, 0.4, 1.42, 5.2, 3.6, [
        f"git clone https://{a.repo}",
        f"cd {a.repo.rstrip('/').split('/')[-1]}",
        "",
        "# degraded IMU csv (or folder / zip) -> TUM",
        "python3 src/main.py imu0/data.csv \\",
        "        estimated_trajectory.txt --meta metadata.json",
        "",
        "# or with Docker",
        "docker build -t pathfinder .",
        "docker run --rm -v $PWD:/d pathfinder \\",
        "        /d/imu0/data.csv /d/estimated_trajectory.txt",
        "",
        "# reproduce the benchmark (tools need numpy, pandas)",
        "python3 tools/fetch_euroc.py && python3 tools/make_degraded.py",
        "python3 tools/bench.py --mem",
    ], size=9)
    card(s, 5.85, 1.05, 3.75, 3.97, PANEL)
    txt(s, 6.05, 1.15, 3.4, 0.35, "Demo video (≤ 3 min)", size=14, bold=True, color=CYAN)
    txt(s, 6.05, 1.55, 3.4, 0.4, a.video, size=11, color=TEXT)
    txt(s, 6.05, 2.0, 3.4, 0.35, "Code", size=14, bold=True, color=CYAN)
    txt(s, 6.05, 2.38, 3.4, 0.4, a.repo, size=11, color=TEXT)
    txt(s, 6.05, 2.85, 3.4, 0.35, "The video shows", size=14, bold=True, color=CYAN)
    txt(s, 6.05, 3.25, 3.4, 1.7, [
        "1  Degrading a EuRoC flight with the organisers' script",
        "2  One command → estimated_trajectory.txt in < 1 s",
        "3  Scoring vs ground truth: ATE, blind 5 s, dropouts",
        "4  Trajectory overlay and robustness tests",
    ], size=11, color=MUTED, spacing=4)
    notes(s, "Setup is one command: there is nothing to install beyond Python. Docker is provided too, and "
             "the tools folder reproduces every number in this deck from the public EuRoC data.")

    # ---------------- 8. brownie ----------------
    s = S[7]
    ov = dd["overlay"]
    fx, fy, fw, fh = 0.4, 1.45, 4.8, 3.6
    card(s, fx, fy, fw, fh, PANEL2)
    pts = ov["gt"] + ov["est"]
    xs = [q[0] for q in pts]
    ys = [q[1] for q in pts]
    pad = 0.25
    scale = min((fw - 2 * pad) / (max(xs) - min(xs)), (fh - 0.55 - 2 * pad) / (max(ys) - min(ys)))
    ox = fx + pad + ((fw - 2 * pad) - scale * (max(xs) - min(xs))) / 2 - scale * min(xs)
    oy = fy + pad + ((fh - 0.55 - 2 * pad) - scale * (max(ys) - min(ys))) / 2 + scale * max(ys)

    def to_slide(q):
        return Inches(ox + scale * q[0]), Inches(oy - scale * q[1])
    for series, col, wpt, nm in ((ov["gt"], MUTED, 1.5, "Ground truth path"), (ov["est"], GREEN, 2.25, "Path Finder path")):
        P = [to_slide(q) for q in series]
        fb = s.shapes.build_freeform(P[0][0], P[0][1], scale=1.0)
        fb.add_line_segments(P[1:], close=False)
        shp = fb.convert_to_shape()
        shp.name = nm
        shp.fill.background()
        shp.line.color.rgb = col
        shp.line.width = Pt(wpt)
    # legend + scale bar
    ly = fy + fh - 0.42
    for i, (lab, col) in enumerate((("Ground truth", MUTED), ("Path Finder", GREEN))):
        lx = fx + 0.3 + i * 1.6
        ln = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(lx), Inches(ly + 0.15), Inches(lx + 0.35), Inches(ly + 0.15))
        ln.line.color.rgb = col
        ln.line.width = Pt(2.5)
        txt(s, lx + 0.42, ly, 1.1, 0.3, lab, size=11, color=TEXT)
    sb = 5.0 * scale
    sx = fx + fw - 0.3 - sb
    ln = s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(sx), Inches(ly + 0.15), Inches(sx + sb), Inches(ly + 0.15))
    ln.line.color.rgb = TEXT
    ln.line.width = Pt(2)
    txt(s, sx, ly - 0.25, sb, 0.25, "5 m", size=10, color=TEXT, align=PP_ALIGN.CENTER)
    ra = by[("A", ov["seq"])]
    txt(s, 0.4, 1.05, 4.8, 0.4, f"{ov['seq'].replace('_', ' ')}, top view: ATE {ra['ate']:.2f} m "
        f"vs {ra['trivial']:.2f} m constant", size=12, bold=True, color=ORANGE)
    card(s, 5.45, 1.05, 4.15, 1.95, PANEL)
    txt(s, 5.6, 1.12, 3.9, 0.35, "Found: the column-order trap", size=14, bold=True, color=CYAN)
    txt(s, 5.6, 1.5, 3.9, 1.5, "degrade_imu.py documents accel-first columns; EuRoC's data.csv is gyro-first. "
        "Applied as-is (scenario B), the gyro receives accelerometer-sized noise and bias drift. We handle "
        f"both: mean ATE {ate_a:.2f} m (A) and {ate_b:.2f} m (B).", size=11, color=MUTED, spacing=0)
    card(s, 5.45, 3.1, 4.15, 1.95, PANEL)
    txt(s, 5.6, 3.17, 3.9, 0.35, "Honest limits", size=14, bold=True, color=CYAN)
    txt(s, 5.6, 3.55, 3.9, 1.5, [
        "Heading is unobservable from an IMU alone; under heavy gyro drift (B) it wanders late in the flight.",
        "Drag velocity needs a multirotor; it switches off for other platforms.",
        f"Blind 5 s position error: {blind_a:.2f} m mean (A).",
    ], size=11, color=MUTED, spacing=3)
    notes(s, "A few extras. This is a top view of one of the hardest flights, our estimate against ground "
             "truth. While testing we found that the degradation script's documented column order differs "
             "from EuRoC's; we handle both cases. And we are honest about limits: heading cannot be observed "
             "from an IMU alone, and the drag model assumes a multirotor.")

    # ---------------- 9. thank you ----------------
    notes(S[8], "Thank you. The code, benchmark and this deck are all in the repository.")

    os.makedirs(os.path.join(ROOT, "docs"), exist_ok=True)
    out = os.path.join(ROOT, "docs", f"{a.college}_{a.team}.pptx")
    prs.save(out)
    print(out)


if __name__ == "__main__":
    main()
