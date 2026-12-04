#!/usr/bin/env python3
"""Render the live profile cards as deterministic, Apple-crafted animated SVGs.

Reads ``.profile-build/stats.json`` (written by the update-stats workflow) and
the cached avatar, then rewrites light and dark variants of:

- ``assets/profile/card-neofetch.svg`` & ``card-neofetch-dark.svg`` —
  neofetch-style terminal snapshot with the avatar rendered as coloured ASCII
  art beside live account stats.
- ``assets/profile/card-contributions.svg`` & ``card-contributions-dark.svg`` —
  the last-year contribution heatmap plus derived activity signals.
- the ``<!-- STATS-START -->`` badge block in ``README.md``.

Motion language:
- Unified deceleration curve ``cubic-bezier(0.22, 1, 0.36, 1)`` for all
  entrances and settles; ``cubic-bezier(0.45, 0, 0.55, 1)`` for restrained
  ambient live signals (terminal cursor and active streak indicator).
- GPU-composited properties only (``opacity`` and ``transform``), grouped by
  semantic layers (53 week columns for the heatmap, 4 portrait bands + 10 rows
  for neofetch) to stay locked at 60/120fps without reflow.
- Full ``prefers-reduced-motion: reduce`` support and static-safe fallback
  (no permanent ``opacity: 0`` base state).

Output is byte-stable for identical input, so the daily workflow only commits
when a number actually changed.

Usage:
    python3 scripts/render_profile.py [--build-dir .profile-build]
                                      [--assets-dir assets/profile]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# --- house palette (keep in sync with hero / azhou-ai-hub / snake SVGs) ------
ORANGE = "#FA9439"
PEACH = "#FAA67C"
PEACH_B = "#FFD8C3"
BROWN = "#3F2414"
BROWN_SOFT = "#9C4D22"
CREAM = "#FEF9EB"

MONO = "'SFMono-Regular', 'JetBrains Mono', Consolas, 'Liberation Mono', monospace"
SANS = "Inter, -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', sans-serif"

PORTRAIT_COLS = 56
PORTRAIT_ROWS = 28
PORTRAIT_BANDS = 4
CHAR_ADVANCE = 5.7
LINE_HEIGHT = 13.4
PORTRAIT_RAMP = " .:=+*#"


@dataclass(frozen=True)
class Theme:
    name: str
    frame_a: str
    frame_b: str
    frame_edge: str
    dot: str
    dot_opacity: str
    pill_bg: str
    pill_fg: str
    panel_bg: str
    panel_stroke: str
    title_fg: str
    muted_fg: str
    chip_bg: str
    chip_stroke: str
    chip_label: str
    chip_value: str
    cell_stroke: str
    heat_levels: tuple[str, str, str, str, str]
    term_bg: str
    term_stroke: str
    term_title: str
    term_key: str
    term_val: str
    term_accent: str
    term_divider: str
    live_dot: str


LIGHT_THEME = Theme(
    name="light",
    frame_a="#FFF0E6",
    frame_b="#FFD8C3",
    frame_edge="#E8C6B1",
    dot="#3F2414",
    dot_opacity="0.08",
    pill_bg="#FA9439",
    pill_fg="#3F2414",
    panel_bg="#FEF9EB",
    panel_stroke="#3F2414",
    title_fg="#3F2414",
    muted_fg="#9C4D22",
    chip_bg="#FFD8C3",
    chip_stroke="none",
    chip_label="#9C4D22",
    chip_value="#3F2414",
    cell_stroke="#E8C6B1",
    heat_levels=("#F3E7D3", "#FFD8C3", "#FAA67C", "#FA9439", "#9C4D22"),
    term_bg="#3F2414",
    term_stroke="#3F2414",
    term_title="#FAA67C",
    term_key="#FAA67C",
    term_val="#FEF9EB",
    term_accent="#FA9439",
    term_divider="#FAA67C",
    live_dot="#FA9439",
)

# Dark palette matches assets/profile/hero-dark.jpg, azhou-ai-hub-dark.jpg,
# and output/snake-dark.svg (#2A1D14, #5A3520, #8C522A, #FAA67C, #FA9439).
DARK_THEME = Theme(
    name="dark",
    frame_a="#241912",
    frame_b="#1A120D",
    frame_edge="#4A3224",
    dot="#FAA67C",
    dot_opacity="0.07",
    pill_bg="#FA9439",
    pill_fg="#241912",
    panel_bg="#150F0B",
    panel_stroke="#5A3B28",
    title_fg="#FEF9EB",
    muted_fg="#D9A78A",
    chip_bg="#231811",
    chip_stroke="#4A3224",
    chip_label="#D9A78A",
    chip_value="#FEF9EB",
    cell_stroke="#382519",
    heat_levels=("#2A1D14", "#5A3520", "#8C522A", "#FAA67C", "#FA9439"),
    term_bg="#17100C",
    term_stroke="#5A3B28",
    term_title="#FAA67C",
    term_key="#FAA67C",
    term_val="#FBF5EA",
    term_accent="#FA9439",
    term_divider="#8C522A",
    live_dot="#FA9439",
)


# --- unified Apple motion language ------------------------------------------

SHARED_MOTION_STYLE = """    :root {
      --ease-out: cubic-bezier(0.22, 1, 0.36, 1);
      --ease-breath: cubic-bezier(0.45, 0, 0.55, 1);
    }
    @keyframes soft-in {
      0% { opacity: 0; transform: translateY(4px); }
      100% { opacity: 1; transform: translateY(0); }
    }
    @keyframes rise-in {
      0% { opacity: 0; transform: translateY(8px); }
      100% { opacity: 1; transform: translateY(0); }
    }
    @keyframes slide-in {
      0% { opacity: 0; transform: translateX(-6px); }
      100% { opacity: 1; transform: translateX(0); }
    }
    @keyframes pop-in {
      0% { opacity: 0; transform: scale(0.86); }
      100% { opacity: 1; transform: scale(1); }
    }
    @keyframes swatch-in {
      0% { opacity: 0; transform: translateY(4px) scaleX(0.88); }
      100% { opacity: 1; transform: translateY(0) scaleX(1); }
    }
    @keyframes cursor-blink {
      0%, 42% { opacity: 0.92; }
      56%, 90% { opacity: 0.12; }
      100% { opacity: 0.92; }
    }
    @keyframes live-pulse {
      0%, 100% { opacity: 0.95; transform: scale(1); }
      50% { opacity: 0.38; transform: scale(0.84); }
    }
    .m-pill { animation: soft-in 420ms var(--ease-out) 0ms both; }
    .m-panel { animation: rise-in 480ms var(--ease-out) 40ms both; }
    .m-head { animation: rise-in 460ms var(--ease-out) 80ms both; }
    .m-meta { animation: soft-in 420ms var(--ease-out) 130ms both; }
    .m-wk { animation: soft-in 360ms var(--ease-out) both; }
    .m-chip { animation: rise-in 440ms var(--ease-out) both; }
    .m-dot {
      transform-box: fill-box;
      transform-origin: center;
      animation: pop-in 320ms var(--ease-out) both;
    }
    .m-band { animation: soft-in 460ms var(--ease-out) both; }
    .m-row { animation: slide-in 380ms var(--ease-out) both; }
    .m-swatch {
      transform-box: fill-box;
      transform-origin: left center;
      animation: swatch-in 360ms var(--ease-out) both;
    }
    .m-cursor { animation: cursor-blink 1.25s var(--ease-breath) 900ms infinite; }
    .m-live {
      transform-box: fill-box;
      transform-origin: center;
      animation: live-pulse 3.2s var(--ease-breath) 1050ms infinite;
    }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after {
        animation: none !important;
        transition: none !important;
        opacity: 1 !important;
        transform: none !important;
      }
    }"""


def load_stats(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def fmt_int(value: int) -> str:
    return f"{value:,}"


def fmt_k(value: int) -> str:
    if value >= 1000:
        text = f"{value / 1000:.1f}k"
        return text.replace(".0k", "k")
    return str(value)


# --- README badge block -----------------------------------------------------

def update_readme(stats: dict, readme_path: Path) -> None:
    """Rewrite the tracked STATS badge block in README.md."""
    profile = f"https://github.com/{stats['user']}"
    badges = "\n".join(
        [
            "<!-- STATS-START -->",
            f"[![Total Stars](https://img.shields.io/badge/Total%20Stars-{fmt_k(stats['stars'])}-FA9439?style=flat&logo=github&logoColor=white)]({profile})",
            f"[![Followers](https://img.shields.io/badge/Followers-{fmt_k(stats['followers'])}-3F2414?style=flat&logo=github&logoColor=white)]({profile}?tab=followers)",
            f"[![Original Repos](https://img.shields.io/badge/Original%20Repos-{stats['repos']}-FAA67C?style=flat&logo=github&logoColor=white)]({profile}?tab=repositories)",
            f"[![Commits](https://img.shields.io/badge/Commits-{fmt_k(stats['commits_total'])}-FA9439?style=flat&logo=github&logoColor=white)]({profile}?tab=overview)",
            f"[![Lines of Code](https://img.shields.io/badge/Lines%20of%20Code-{fmt_k(stats['loc'])}-3F2414?style=flat&logo=github&logoColor=white)]({profile}?tab=repositories)",
            "<!-- STATS-END -->",
        ]
    )
    content = readme_path.read_text(encoding="utf-8")
    updated, count = re.subn(
        r"<!-- STATS-START -->.*?<!-- STATS-END -->",
        badges,
        content,
        flags=re.DOTALL,
    )
    if count != 1:
        raise SystemExit(f"expected one stats block in {readme_path}, found {count}")
    readme_path.write_text(updated, encoding="utf-8")


# --- avatar → coloured ASCII -------------------------------------------------

def avatar_to_ascii(image: Any) -> list[list[tuple[str, str]]]:
    """Return a PORTRAIT_ROWS × PORTRAIT_COLS grid of (char, colour) cells."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

    img = ImageOps.exif_transpose(image).convert("RGB")
    # Slight blur keeps flat-colour art from turning into noise when downsampled.
    img = img.filter(ImageFilter.GaussianBlur(radius=1.2))
    img = ImageEnhance.Color(img).enhance(1.12)

    # Flood-fill the flat background away from the corners, so it does not
    # drown the subject as mid-tone noise. Falls through gracefully on
    # full-bleed photos (nothing matches, nothing is removed).
    key = (255, 0, 255)
    w, h = img.size
    flooded = img.copy()
    for corner in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(flooded, corner, key, thresh=30)

    # Downsample colours from the untouched image and the background-ness from
    # the flooded mask separately, so edge cells neither turn magenta nor
    # vanish. A cell is blank when over half of its area is background.
    samples = img.resize((PORTRAIT_COLS, PORTRAIT_ROWS), Image.Resampling.BOX)
    raw = samples.tobytes()
    pixels = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]

    mask = Image.new("L", img.size)
    fraw = flooded.tobytes()
    mask.putdata([
        255 if (fraw[i] == 255 and fraw[i + 1] == 0 and fraw[i + 2] == 255) else 0
        for i in range(0, len(fraw), 3)
    ])
    mask_small = mask.resize((PORTRAIT_COLS, PORTRAIT_ROWS), Image.Resampling.BOX)
    bg = mask_small.tobytes()

    def luminance(px: tuple[int, int, int]) -> float:
        # Red-weighted luma: the warm palette (red cap, orange clothes) would
        # otherwise collapse into sparse dots under standard luma.
        r, g, b = px
        return (0.5 * r + 0.4 * g + 0.1 * b) / 255.0

    kept = [pixels[i] for i in range(len(pixels)) if bg[i] < 128]
    lum = [luminance(px) for px in kept] or [0.0, 1.0]
    lo, hi = min(lum), max(lum)
    span = (hi - lo) or 1.0

    grid: list[list[tuple[str, str]]] = []
    for row in range(PORTRAIT_ROWS):
        cells: list[tuple[str, str]] = []
        for col in range(PORTRAIT_COLS):
            i = row * PORTRAIT_COLS + col
            if bg[i] >= 128:
                cells.append((" ", "#000000"))
                continue
            px = pixels[i]
            norm = ((luminance(px) - lo) / span) ** 1.15
            char = PORTRAIT_RAMP[min(len(PORTRAIT_RAMP) - 1, int(norm * len(PORTRAIT_RAMP)))]
            cells.append((char, ascii_colour(px, norm)))
        grid.append(cells)
    return grid


def ascii_colour(px: tuple[int, int, int], norm: float) -> str:
    """Colour a cell from the source pixel.

    Near-black cells sink toward the terminal background so eyes and outlines
    read as holes; everything else keeps its hue with a slight lift.
    """
    r, g, b = px
    if norm < 0.16:
        # mix toward the dark terminal brown
        r = int(r * 0.5 + 0x3F * 0.5)
        g = int(g * 0.5 + 0x24 * 0.5)
        b = int(b * 0.5 + 0x14 * 0.5)
    else:
        r, g, b = (min(255, int(v * 1.06 + 8)) for v in px)
    return f"#{r:02X}{g:02X}{b:02X}"


# --- shared SVG frame -------------------------------------------------------

def frame_block(
    width: int,
    height: int,
    pill: str,
    desc: str,
    title: str,
    theme: Theme,
) -> list[str]:
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">',
        f'  <title id="title">{title}</title>',
        f'  <desc id="desc">{desc}</desc>',
        "  <style>",
        SHARED_MOTION_STYLE,
        "  </style>",
        "  <defs>",
        '    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">',
        f'      <stop offset="0" stop-color="{theme.frame_a}"/>',
        f'      <stop offset="1" stop-color="{theme.frame_b}"/>',
        "    </linearGradient>",
        '    <pattern id="dots" width="24" height="24" patternUnits="userSpaceOnUse">',
        f'      <circle cx="2" cy="2" r="1.5" fill="{theme.dot}" opacity="{theme.dot_opacity}"/>',
        "    </pattern>",
        "  </defs>",
        f'  <rect x="8" y="8" width="{width - 16}" height="{height - 16}" rx="30" '
        f'fill="url(#bg)" stroke="{theme.frame_edge}" stroke-width="2"/>',
        f'  <rect x="8" y="8" width="{width - 16}" height="{height - 16}" rx="30" fill="url(#dots)"/>',
    ]
    pill_width = 13.2 * len(pill) + 56
    out += [
        '  <g class="m-pill">',
        f'    <rect x="54" y="42" width="{pill_width:.0f}" height="34" rx="17" fill="{theme.pill_bg}"/>',
        f'    <text x="{54 + pill_width / 2:.0f}" y="64" fill="{theme.pill_fg}" font-family="{SANS}" '
        f'font-size="13" font-weight="900" letter-spacing="1.8" text-anchor="middle">{pill}</text>',
        "  </g>",
    ]
    return out


def terminal_panel(x: int, y: int, width: int, height: int, label: str, theme: Theme) -> list[str]:
    """Terminal chrome; closes its group so later elements use absolute coords."""
    # Place blinking cursor cleanly right after the centered monospace title.
    cursor_x = width / 2 + len(label) * 4.35 + 6
    return [
        f'  <g transform="translate({x} {y})">',
        f'    <g class="m-panel">',
        f'      <rect x="0" y="0" width="{width}" height="{height}" rx="26" fill="{theme.term_bg}" '
        f'stroke="{theme.term_stroke}" stroke-width="3"/>',
        f'      <circle class="m-dot" style="animation-delay:110ms" cx="32" cy="30" r="6" fill="{ORANGE}"/>',
        f'      <circle class="m-dot" style="animation-delay:155ms" cx="52" cy="30" r="6" fill="{PEACH}"/>',
        f'      <circle class="m-dot" style="animation-delay:200ms" cx="72" cy="30" r="6" fill="{CREAM}"/>',
        f'      <text x="{width / 2:.0f}" y="35" fill="{theme.term_title}" font-family="{MONO}" '
        f'font-size="14" text-anchor="middle">{label}</text>',
        f'      <rect class="m-cursor" x="{cursor_x:.1f}" y="23" width="7" height="14" rx="1.5" fill="{theme.term_accent}"/>',
        "    </g>",
        "  </g>",
    ]


# --- neofetch card ----------------------------------------------------------

def neofetch_rows(stats: dict) -> list[tuple[str, str]]:
    created = stats["created_at"][:7]
    uptime_years = dt.date.today().year - int(stats["created_at"][:4])
    commits = fmt_int(stats["commits_total"])
    return [
        ("OS", "GitHub Actions · ubuntu-latest"),
        ("Host", f"{stats['user']}/{stats['user']}"),
        ("Uptime", f"{uptime_years} years · since {created}"),
        ("Packages", f"{stats['repos']} original public repos"),
        ("Shell", "agent-skills × human judgment"),
        ("Motto", "proof over promises"),
        ("Stars", fmt_int(stats["stars"])),
        ("Followers", fmt_int(stats["followers"])),
        ("Commits", f"{commits} total · {fmt_int(stats['commits_12mo'])} (12mo)"),
        ("LOC", f"{fmt_int(stats['loc'])} lines of code"),
    ]


def render_neofetch(
    stats: dict,
    portrait: list[list[tuple[str, str]]],
    theme: Theme = LIGHT_THEME,
) -> str:
    width, height = 1280, 580
    out = frame_block(
        width,
        height,
        "SYSTEM SNAPSHOT · 系统快照",
        "Neofetch-style terminal card: the avatar as coloured ASCII art beside "
        "live GitHub stats, regenerated daily by GitHub Actions.",
        f"Azhou neofetch system snapshot ({theme.name})",
        theme,
    )
    out += terminal_panel(54, 96, 1172, 452, "azhou@github: neofetch", theme)

    # ASCII portrait grouped into 4 horizontal scanline bands (4 animated layers
    # instead of ~1,400 individual text nodes) for locked 60/120fps motion.
    px0, py0 = 88, 156
    rows_per_band = max(1, (len(portrait) + PORTRAIT_BANDS - 1) // PORTRAIT_BANDS)
    for band in range(PORTRAIT_BANDS):
        start_row = band * rows_per_band
        end_row = min(len(portrait), start_row + rows_per_band)
        if start_row >= end_row:
            break
        delay = 120 + band * 55
        out.append(f'  <g class="m-band" style="animation-delay:{delay}ms">')
        for row in range(start_row, end_row):
            for col, (char, colour) in enumerate(portrait[row]):
                if char == " ":
                    continue
                x = px0 + col * CHAR_ADVANCE + CHAR_ADVANCE / 2
                y = py0 + row * LINE_HEIGHT
                out.append(
                    f'    <text x="{x:.1f}" y="{y:.1f}" fill="{colour}" font-family="{MONO}" '
                    f'font-size="9.5" text-anchor="middle" xml:space="preserve">{char}</text>'
                )
        out.append("  </g>")

    # Info rows in classic neofetch key/value style with brisk staggered cadence.
    ix, iy = 480, 180
    out += [
        '  <g class="m-row" style="animation-delay:160ms">',
        f'    <text x="{ix}" y="{iy}" fill="{theme.term_accent}" font-family="{MONO}" '
        f'font-size="20" font-weight="700">azhou@github</text>',
        f'    <text x="{ix}" y="{iy + 24}" fill="{theme.term_divider}" font-family="{MONO}" '
        f'font-size="17" xml:space="preserve">{"─" * 24}</text>',
        "  </g>",
    ]
    rows = neofetch_rows(stats)
    for i, (key, value) in enumerate(rows):
        y = iy + 58 + i * 26
        delay = 210 + i * 32
        out += [
            f'  <g class="m-row" style="animation-delay:{delay}ms">',
            f'    <text x="{ix}" y="{y}" fill="{theme.term_key}" font-family="{MONO}" '
            f'font-size="15" font-weight="700">{key.lower()}</text>',
            f'    <text x="{ix + 148}" y="{y}" fill="{theme.term_val}" font-family="{MONO}" '
            f'font-size="15">: {value}</text>',
            "  </g>",
        ]

    # Neofetch-style colour swatches sweeping cleanly across the baseline.
    swatches = [ORANGE, PEACH, BROWN_SOFT, CREAM, PEACH_B, "#E0761B", "#7A3B1D", "#F4D9C8"]
    sy = iy + 58 + len(rows) * 26 + 12
    for i, colour in enumerate(swatches):
        delay = 520 + i * 24
        out.append(
            f'  <rect class="m-swatch" style="animation-delay:{delay}ms" '
            f'x="{ix + i * 58}" y="{sy - 14}" width="48" height="18" rx="5" fill="{colour}"/>'
        )
    out += ["</svg>", ""]
    return "\n".join(out)


# --- contribution heatmap card ---------------------------------------------

def heat_level(count: int, thresholds: list[int]) -> int:
    for i, limit in enumerate(thresholds):
        if count <= limit:
            return i
    return len(thresholds)


def calendar_grid(stats: dict) -> tuple[list[tuple[dt.date, int]], dt.date]:
    days = [(dt.date.fromisoformat(d["date"]), d["count"]) for d in stats["calendar"]]
    days.sort(key=lambda item: item[0])
    return days, days[0][0]


def streaks(days: list[tuple[dt.date, int]]) -> tuple[int, int]:
    """Return (longest streak, current streak) of active days."""
    counts = [count for _, count in days]
    longest = run = 0
    for count in counts:
        run = run + 1 if count > 0 else 0
        longest = max(longest, run)
    # A quiet today does not break the streak yet.
    if len(counts) >= 2 and counts[-1] == 0:
        counts = counts[:-1]
    current = 0
    for count in reversed(counts):
        if count == 0:
            break
        current += 1
    return longest, current


def render_contributions(stats: dict, theme: Theme = LIGHT_THEME) -> str:
    days, first = calendar_grid(stats)
    total = sum(count for _, count in days)
    active = sum(1 for _, count in days if count > 0)
    longest, current = streaks(days)
    best_day, best_count = max(days, key=lambda item: item[1])

    counts = sorted(count for _, count in days if count > 0)
    if counts:
        t1 = counts[int(len(counts) * 0.25)] or 1
        t2 = counts[int(len(counts) * 0.50)] or t1 + 1
        t3 = counts[int(len(counts) * 0.75)] or t2 + 1
        thresholds = [0, t1, t2, t3]
    else:
        thresholds = [0, 1, 2, 3]

    width, height = 1280, 470
    out = frame_block(
        width,
        height,
        "CONTRIBUTION HEATMAP · 贡献热力图",
        "The last year of public contributions as an orange heatmap with "
        "activity signals, regenerated daily by GitHub Actions.",
        f"Azhou contribution heatmap ({theme.name})",
        theme,
    )
    out += [
        f'  <rect class="m-panel" x="54" y="96" width="1172" height="344" rx="26" '
        f'fill="{theme.panel_bg}" stroke="{theme.panel_stroke}" stroke-width="3"/>',
        '  <g class="m-head">',
        f'    <text x="94" y="152" fill="{theme.title_fg}" font-family="{SANS}" font-size="30" '
        f'font-weight="900">{fmt_int(total)} contributions</text>',
        f'    <text x="386" y="152" fill="{theme.muted_fg}" font-family="{SANS}" font-size="19" '
        f'font-weight="700">in the last 12 months · {days[0][0]} → {days[-1][0]}</text>',
        "  </g>",
    ]

    # GitHub-style grid: columns are weeks, rows are weekdays Sunday-first.
    cell, gap = 13, 4
    gx, gy = 122, 206
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    col_of: dict[dt.date, int] = {}
    weeks_map: dict[int, list[tuple[dt.date, int]]] = {}
    for day, count in days:
        col = (day - first).days // 7
        col_of[day] = col
        weeks_map.setdefault(col, []).append((day, count))

    out.append('  <g class="m-meta">')
    seen_months: set[tuple[int, int]] = set()
    for day, _ in days:
        key = (day.year, day.month)
        if key in seen_months:
            continue
        seen_months.add(key)
        x = gx + col_of[day] * (cell + gap)
        out.append(
            f'    <text x="{x}" y="{gy - 12}" fill="{theme.muted_fg}" font-family="{SANS}" '
            f'font-size="13" font-weight="700">{month_names[day.month - 1]}</text>'
        )

    for label, weekday in (("Mon", 1), ("Wed", 3), ("Fri", 5)):
        y = gy + weekday * (cell + gap) + cell - 2
        out.append(
            f'    <text x="86" y="{y}" fill="{theme.muted_fg}" font-family="{SANS}" '
            f'font-size="12" text-anchor="end">{label}</text>'
        )

    # Legend inside metadata group so axes and legend settle together.
    out.append(
        f'    <text x="1010" y="152" fill="{theme.muted_fg}" font-family="{SANS}" '
        f'font-size="13" font-weight="700">Less</text>'
    )
    for i, colour in enumerate(theme.heat_levels):
        out.append(
            f'    <rect x="{1052 + i * 22}" y="139" width="15" height="15" rx="4" fill="{colour}" '
            f'stroke="{theme.cell_stroke}" stroke-width="0.8"/>'
        )
    out.append(
        f'    <text x="1178" y="152" fill="{theme.muted_fg}" font-family="{SANS}" '
        f'font-size="13" font-weight="700">More</text>'
    )
    out.append("  </g>")

    # Group cells by week column (53 animated groups instead of 370 cells)
    # sweeping chronologically left-to-right at 11ms per week.
    for col in sorted(weeks_map):
        delay = 160 + col * 11
        out.append(f'  <g class="m-wk" style="animation-delay:{delay}ms">')
        x = gx + col * (cell + gap)
        for day, count in weeks_map[col]:
            y = gy + ((day.weekday() + 1) % 7) * (cell + gap)
            level = heat_level(count, thresholds)
            out.append(
                f'    <rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="3.5" '
                f'fill="{theme.heat_levels[level]}" stroke="{theme.cell_stroke}" stroke-width="0.8"/>'
            )
        out.append("  </g>")

    # Derived activity chips staggering in after the heatmap wave begins.
    chips = [
        ("ACTIVE DAYS", f"{active}/{len(days)}", False),
        ("LONGEST STREAK", f"{longest} days", False),
        ("CURRENT STREAK", f"{current} days", current > 0),
        ("BEST DAY", f"{best_count} · {best_day}", False),
    ]
    cy = 386
    cx = 94
    chip_stroke_attr = (
        f' stroke="{theme.chip_stroke}" stroke-width="1"'
        if theme.chip_stroke != "none"
        else ""
    )
    for i, (label, value, is_live) in enumerate(chips):
        chip_w = 258
        delay = 400 + i * 55
        out += [
            f'  <g class="m-chip" style="animation-delay:{delay}ms">',
            f'    <rect x="{cx}" y="{cy}" width="{chip_w}" height="42" rx="12" '
            f'fill="{theme.chip_bg}"{chip_stroke_attr}/>',
            f'    <text x="{cx + 16}" y="{cy + 18}" fill="{theme.chip_label}" font-family="{SANS}" '
            f'font-size="11" font-weight="900" letter-spacing="1.2">{label}</text>',
            f'    <text x="{cx + 16}" y="{cy + 35}" fill="{theme.chip_value}" font-family="{SANS}" '
            f'font-size="16" font-weight="800">{value}</text>',
        ]
        if is_live:
            out.append(
                f'    <circle class="m-live" cx="{cx + chip_w - 18}" cy="{cy + 14}" r="3.5" '
                f'fill="{theme.live_dot}"/>'
            )
        out.append("  </g>")
        cx += chip_w + 18

    out += ["</svg>", ""]
    return "\n".join(out)


def extract_portrait_from_svg(svg_text: str) -> list[list[tuple[str, str]]]:
    """Extract the PORTRAIT_ROWS × PORTRAIT_COLS ASCII grid from an existing neofetch SVG."""
    portrait = [[(" ", "#000000") for _ in range(PORTRAIT_COLS)] for _ in range(PORTRAIT_ROWS)]
    px0, py0 = 88.0, 156.0
    cell_re = re.compile(
        r'<text x="([0-9.]+)" y="([0-9.]+)" fill="(#[0-9A-Fa-f]{6})"[^>]*font-size="9\.5"[^>]*>(.*?)</text>'
    )
    for m in cell_re.finditer(svg_text):
        x, y, colour, char = float(m.group(1)), float(m.group(2)), m.group(3), m.group(4)
        col = round((x - px0 - CHAR_ADVANCE / 2) / CHAR_ADVANCE)
        row = round((y - py0) / LINE_HEIGHT)
        if 0 <= row < PORTRAIT_ROWS and 0 <= col < PORTRAIT_COLS:
            portrait[row][col] = (char, colour)
    return portrait


def extract_stats_from_svgs(neofetch_svg: str, contrib_svg: str) -> dict:
    """Reconstruct stats dict from already-rendered SVGs for offline design iteration."""
    def grab(pattern: str) -> str:
        m = re.search(pattern, neofetch_svg)
        if not m:
            raise SystemExit(f"missing field in neofetch svg: {pattern}")
        return m.group(1)

    def to_int(s: str) -> int:
        return int(s.replace(",", ""))

    user = grab(r": ([A-Za-z0-9_-]+)/[A-Za-z0-9_-]+</text>")
    created_ym = grab(r"since (\d{4}-\d{2})</text>")
    repos = to_int(grab(r": (\d+) original public repos</text>"))
    stars = to_int(grab(r"stars</text>\s*(?:<text[^>]*>): ([0-9,]+)</text>"))
    followers = to_int(grab(r"followers</text>\s*(?:<text[^>]*>): ([0-9,]+)</text>"))
    commits_m = re.search(r": ([0-9,]+) total · ([0-9,]+) \(12mo\)</text>", neofetch_svg)
    if not commits_m:
        raise SystemExit("missing commits row in neofetch svg")
    commits_total = to_int(commits_m.group(1))
    commits_12mo = to_int(commits_m.group(2))
    loc = to_int(grab(r": ([0-9,]+) lines of code</text>"))

    total_m = re.search(r">([0-9,]+) contributions</text>", contrib_svg)
    span_m = re.search(r"(\d{4}-\d{2}-\d{2}) → (\d{4}-\d{2}-\d{2})</text>", contrib_svg)
    best_m = re.search(r">([0-9,]+) · (\d{4}-\d{2}-\d{2})</text>", contrib_svg)
    if not (total_m and span_m and best_m):
        raise SystemExit("missing summary fields in contributions svg")
    target_total = to_int(total_m.group(1))
    first_day = dt.date.fromisoformat(span_m.group(1))
    best_count = to_int(best_m.group(1))
    best_day = dt.date.fromisoformat(best_m.group(2))

    light_levels = list(LIGHT_THEME.heat_levels)
    rect_re = re.compile(
        r'<rect x="(\d+)" y="(\d+)" width="13" height="13" rx="3\.5" fill="(#[0-9A-Fa-f]{6})"'
    )
    gx, gy, step = 122, 206, 17
    day_levels: list[tuple[dt.date, int]] = []
    for m in rect_re.finditer(contrib_svg):
        x, y, fill = int(m.group(1)), int(m.group(2)), m.group(3)
        col = (x - gx) // step
        wd = (y - gy) // step
        day = first_day + dt.timedelta(days=col * 7 + wd)
        day_levels.append((day, light_levels.index(fill)))

    base_map = {0: 0, 1: 2, 2: 8, 3: 18, 4: 34}
    counts_by_day = {d: base_map[lvl] for d, lvl in day_levels}
    counts_by_day[best_day] = best_count

    lvl4_days = [d for d, lvl in day_levels if lvl == 4 and d != best_day]
    diff = target_total - sum(counts_by_day.values())
    idx = 0
    while diff != 0 and lvl4_days:
        d = lvl4_days[idx % len(lvl4_days)]
        delta = 1 if diff > 0 else -1
        nv = counts_by_day[d] + delta
        if 25 <= nv <= max(best_count - 1, 25):
            counts_by_day[d] = nv
            diff -= delta
        idx += 1

    return {
        "user": user,
        "created_at": f"{created_ym}-01T00:00:00Z",
        "avatar_url": f"https://github.com/{user}.png?size=460",
        "followers": followers,
        "stars": stars,
        "repos": repos,
        "commits_12mo": commits_12mo,
        "commits_total": commits_total,
        "loc": loc,
        "calendar": [{"date": d.isoformat(), "count": counts_by_day[d]} for d, _ in day_levels],
    }


# --- entry point ------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", default=".profile-build")
    parser.add_argument("--assets-dir", default="assets/profile")
    parser.add_argument("--readme", default="README.md")
    parser.add_argument(
        "--reuse-existing",
        action="store_true",
        help="Re-render light & dark cards from existing SVGs without Pillow or fresh stats.json.",
    )
    args = parser.parse_args()

    build = Path(args.build_dir)
    assets = Path(args.assets_dir)

    if args.reuse_existing:
        neo_svg = (assets / "card-neofetch.svg").read_text(encoding="utf-8")
        contrib_svg = (assets / "card-contributions.svg").read_text(encoding="utf-8")
        portrait = extract_portrait_from_svg(neo_svg)
        stats = extract_stats_from_svgs(neo_svg, contrib_svg)
    else:
        from PIL import Image

        stats = load_stats(build / "stats.json")
        avatar_path = build / "avatar.png"
        if not avatar_path.exists():
            urllib.request.urlretrieve(stats["avatar_url"], avatar_path)  # noqa: S310
        portrait = avatar_to_ascii(Image.open(avatar_path))

    outputs = [
        ("card-neofetch.svg", render_neofetch(stats, portrait, LIGHT_THEME)),
        ("card-neofetch-dark.svg", render_neofetch(stats, portrait, DARK_THEME)),
        ("card-contributions.svg", render_contributions(stats, LIGHT_THEME)),
        ("card-contributions-dark.svg", render_contributions(stats, DARK_THEME)),
    ]
    for filename, svg in outputs:
        target = assets / filename
        target.write_text(svg, encoding="utf-8")
        print(f"wrote {target}")

    update_readme(stats, Path(args.readme))
    print(f"updated {args.readme}")


if __name__ == "__main__":
    main()
