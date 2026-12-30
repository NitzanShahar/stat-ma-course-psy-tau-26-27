#!/usr/bin/env python3
"""Build the course site from the lecturer's slides folder.

The slides folder is READ-ONLY: this script only reads from it and copies files into this repository.

One run builds two versions from the same code:
  - the public version (repo root): only items listed in site/site.json -> "published";
  - the full version (repo/<staff_dir>/, "גרסת מתרגלים"): every week and everything students will eventually get.
    Its folder name is the TA password. The lecturer also uses it as his own local view.
Lecturer-only material never reaches either version ("דף למרצה" etc.: extra links are private unless listed in "more_public").
Files are copied only when they changed; files no longer needed are removed.

Usage:
  python3 site/build.py --slides <path to slides folder>
  python3 site/build.py --slides <path> --publish-week 3        # add all of week 3's items to "published", then build
  python3 site/build.py --slides <path> --today 2026-11-20      # build as if today were that date
"""
import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path
from urllib.parse import quote, unquote

REPO = Path(__file__).resolve().parent.parent
SITE = REPO / 'site'
CONFIG = SITE / 'site.json'

# Unit colors: main (text, icons, rule) · line (bars) · tint (small surfaces). Source of truth: the course map, "הגדרות צבעים".
UNIT_COLORS = {
    '0': ('#6a737d', '#dfe2e6', '#f3f4f5'),
    'א': ('#185fa5', '#9fbbd9', '#eaf1f9'),
    'ב': ('#2e7440', '#a9cdb3', '#ebf5ee'),
    'ג': ('#94670f', '#dcc596', '#f8f1e2'),
    'ד': ('#6a47a0', '#c3b2de', '#f2edf9'),
    'ה': ('#9b3d55', '#e0b3bd', '#f9ecef'),
}
UNIT_SHORT = {'א': 'מהמודל המייצר אל הפרמטר', 'ב': 'פאקטוריאלי', 'ג': 'רציפים', 'ד': 'הסקה', 'ה': 'הרחבות'}
DAYS = ['שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת', 'ראשון']  # date.weekday(): Monday = 0
MONTHS = ['ינואר', 'פברואר', 'מרץ', 'אפריל', 'מאי', 'יוני', 'יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר', 'נובמבר', 'דצמבר']
NEVER_KINDS = {'M'}  # 'הודעת וואטסאפ לסטודנטים' — never on any version of the site
# Subtitle under a document link (outside the f-string, so build.py also runs on Python < 3.12)
ORIG_TEXT_SUB = '<span class="ms">טקסט מקורי</span>'
SELF_LABEL = 'תרגול עצמי (לא להגשה)'  # a B item whose title opens with 'תרגול עצמי': practice without submission or deadline
TITLE_PREFIXES = ['התנסות בכיתה — ', 'התנסות — ', 'תרגול: ', 'היסטוריה: ']

ICON_DECK = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="2.5" y="3.5" width="15" height="10" rx="1.5"/><path d="M10 13.5v3M7 16.5h6"/></svg>'
ICON_DOC = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M5 2.5h7l3.5 3.5v11.5H5z"/><path d="M12 2.5V6h3.5M7.5 10h5M7.5 13h5"/></svg>'
ICON_ACT = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="10" cy="10" r="7"/><circle cx="10" cy="10" r="2.5"/></svg>'
ICON_HAND = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7.2 10.5V4.6a1.2 1.2 0 0 1 2.4 0V9.5M9.6 9.5V3.4a1.2 1.2 0 0 1 2.4 0v6.1M12 9.6V4.4a1.2 1.2 0 0 1 2.4 0v6M14.4 10.4V7a1.2 1.2 0 0 1 2.4 0v5.2c0 3.3-2.4 5.6-5.5 5.6-2.1 0-3.6-.9-4.8-2.7l-2.6-4a1.2 1.2 0 0 1 2-1.4l1.3 1.8"/></svg>'
ICON_READ = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M10 5.5C8.5 4.2 6.3 3.5 3 3.5v11c3.3 0 5.5.7 7 2 1.5-1.3 3.7-2 7-2v-11c-3.3 0-5.5.7-7 2z"/><path d="M10 5.5v11"/></svg>'
ICON_PENCIL = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.6 3.4l3 3-9.2 9.2-3.9.9.9-3.9z"/><path d="M11.8 5.2l3 3"/></svg>'
ICON_VIDEO = '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="2.5" y="4" width="15" height="12" rx="2"/><path d="M8.5 7.5v5l4-2.5z"/></svg>'
ICON_BOOK = '<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M10 5.5C8.5 4.2 6.3 3.5 3 3.5v11c3.3 0 5.5.7 7 2 1.5-1.3 3.7-2 7-2v-11c-3.3 0-5.5.7-7 2z"/><path d="M10 5.5v11"/></svg>'
ICON_HW = '<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M5 2.5h7l3.5 3.5v11.5H5z"/><path d="M12 2.5V6h3.5M7.5 10h5M7.5 13h3"/></svg>'
_UI = '<svg width="34" height="22" viewBox="0 0 34 22" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{}</svg>'
UNIT_ICONS = {
    'א': _UI.format('<path d="M17 11c-2.6-3.6-4.6-5.4-7-5.4a5.4 5.4 0 0 0 0 10.8c2.4 0 4.4-1.8 7-5.4s4.6-5.4 7-5.4a5.4 5.4 0 0 1 0 10.8c-2.4 0-4.4-1.8-7-5.4z"/>'),
    'ב': _UI.format('<path d="M5 20h24"/><path d="M11 4v3M11 14v3M8.5 4h5M8.5 17h5"/><rect x="7.5" y="7" width="7" height="7" rx=".6"/><path d="M7.5 10.5h7"/>'
                    '<path d="M23 2v2.5M23 10v3M20.5 2h5M20.5 13h5"/><rect x="19.5" y="4.5" width="7" height="5.5" rx=".6"/><path d="M19.5 7h7"/>'),
    'ד': _UI.format('<circle cx="17" cy="4.5" r="2.6"/><circle cx="6.5" cy="17" r="2.6"/><circle cx="27.5" cy="17" r="2.6"/>'
                    '<path d="M15.3 6.5l-6.4 7.6M18.7 6.5l6.4 7.6M9.4 17h14.6M21.9 15.3l2.1 1.7-2.1 1.7M7.6 11.6l1.3 2.5 2.6-1M24.9 11.3l.2 2.8-2.7.6"/>'),
    'ג': _UI.format('<path d="M6 2v18h24"/><g fill="currentColor" stroke="none"><circle cx="10" cy="16" r="1.2"/><circle cx="13" cy="13.5" r="1.2"/><circle cx="15" cy="15" r="1.2"/><circle cx="17.5" cy="10.5" r="1.2"/><circle cx="20" cy="11.5" r="1.2"/><circle cx="22.5" cy="7.5" r="1.2"/><circle cx="25.5" cy="6" r="1.2"/><circle cx="27" cy="8.5" r="1.2"/></g>'),
    'ה': _UI.format('<path d="M3.0 18.95L3.5 18.94 4.0 18.93 4.5 18.91 5.0 18.89 5.5 18.87 6.0 18.84 6.5 18.80 7.0 18.76 7.5 18.70 8.0 18.63 8.5 18.55 9.0 18.45 9.5 18.33 10.0 18.18 10.5 18.00 11.0 17.79 11.5 17.53 12.0 17.23 12.5 16.87 13.0 16.46 13.5 15.98 14.0 15.44 14.5 14.83 15.0 14.15 15.5 13.42 16.0 12.64 16.5 11.83 17.0 11.00 17.5 10.17 18.0 9.36 18.5 8.58 19.0 7.85 19.5 7.17 20.0 6.56 20.5 6.02 21.0 5.54 21.5 5.13 22.0 4.77 22.5 4.47 23.0 4.21 23.5 4.00 24.0 3.82 24.5 3.67 25.0 3.55 25.5 3.45 26.0 3.37 26.5 3.30 27.0 3.24 27.5 3.20 28.0 3.16 28.5 3.13 29.0 3.11 29.5 3.09 30.0 3.07 30.5 3.06 31.0 3.05"/><g fill="currentColor" stroke="none"><circle cx="4" cy="21" r="1"/><circle cx="7.5" cy="21" r="1"/><circle cx="11" cy="21" r="1"/><circle cx="14.5" cy="21" r="1"/><circle cx="19.5" cy="1" r="1"/><circle cx="23" cy="1" r="1"/><circle cx="26.5" cy="1" r="1"/><circle cx="30" cy="1" r="1"/></g>'),
}
CHEV_BACK = '<svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M8 5l5 5-5 5"/></svg>'
CHEV_FWD = '<svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M12 5l-5 5 5 5"/></svg>'


PILL_PLAY = ('<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
             '<rect x="2" y="5.5" width="11" height="9" rx="2"/><path d="M13 9l5-3v8l-5-3z"/></svg>')
PILL_AUDIO = '<svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M3.5 12V10a6.5 6.5 0 0 1 13 0v2"/><rect x="3" y="11.5" width="3.5" height="5" rx="1"/><rect x="13.5" y="11.5" width="3.5" height="5" rx="1"/></svg>'
PILL_DOWNLOAD = '<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 3v9.5M6 8.5l4 4 4-4M3.5 13.5v3h13v-3"/></svg>'
PILL_DOC = '<svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M5 2.5h7l3.5 3.5v11.5H5z"/></svg>'


def track_tag(cfg, p, ctx='', week=None):
    """The anonymous statistics script (site/track.js), when "tracking" is on in site.json. Off = no tag anywhere."""
    t = cfg.get('tracking', {})
    if not t.get('on'):
        return ''
    attrs = f' data-ctx="{ctx}"' if ctx else ''
    attrs += f' data-week="{week}"' if week else ''
    return f'<script src="{p}assets/track.js" data-url="{esc(t["url"])}" data-key="{esc(t["key"])}"{attrs} defer></script>'


def weeks_json(data):
    """Lecture dates per week (already public on the site) and the exam date, for the stats dashboard."""
    weeks = [{'n': w['n'], 'lecture': w['lecture']} for w in data['weeks'] if w.get('lecture')]
    return json.dumps({'weeks': weeks, 'exam': data['course'].get('exam')}, ensure_ascii=False) + '\n'


PILL_SURVEY = '<svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="3.5" width="12" height="14" rx="2"/><path d="M7.5 3.5v-1h5v1M7.5 9l1.3 1.3L11.5 7.5M7.5 14h5"/></svg>'
PILL_GAME = '<svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="16" height="9" rx="4.5"/><path d="M6 10.5h3M7.5 9v3"/><circle cx="12.8" cy="9.8" r=".6"/><circle cx="14.8" cy="11.2" r=".6"/></svg>'
PILL_AI = '<svg width="14" height="14" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true"><path d="M10 2.5c.6 4.2 2.8 6.4 7 7-4.2.6-6.4 2.8-7 7-.6-4.2-2.8-6.4-7-7 4.2-.6 6.4-2.8 7-7z"/></svg>'
PILL_SOLUTION = '<svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M6.8 10.2l2.2 2.2 4.2-4.6"/></svg>'
PILL_DEMO = '<svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 3.5l9.5 6-4.3 1 2.6 4.8-1.8 1-2.6-4.8-3.4 3z"/></svg>'  # a silent demo: where to click
PILL_DATA = '<svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3.5" width="14" height="13" rx="1.5"/><path d="M3 8h14M3 12.3h14M8 3.5v13"/></svg>'  # a data file (csv)
PILL_BOX = '<svg width="15" height="15" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6.5L10 3l7 3.5v7L10 17l-7-3.5z"/><path d="M3 6.5l7 3.5 7-3.5M10 10v7"/></svg>'  # a delivery
LABEL_ICONS = {'קבלת משלוח 1': PILL_GAME, 'קבלת משלוח 2': PILL_GAME, 'בוט המטלה': PILL_AI, 'סקר': PILL_SURVEY, 'משחק': PILL_GAME, 'Gemini': PILL_AI, 'בוט Bayesian': PILL_AI, 'בוט Frequentist': PILL_AI, 'הטלת מטבע': PILL_GAME, 'פתרון': PILL_SOLUTION}  # extra links shown as a round button by their label


def pill_icon(h, lbl=''):
    h = h.lower()
    if lbl in LABEL_ICONS:
        return LABEL_ICONS[lbl]
    if lbl.startswith('הדגמה'):  # a silent screen demo, not a lecturer explaining a deck
        return PILL_DEMO
    if lbl == 'נתונים':
        return PILL_DATA
    return PILL_PLAY if (h.endswith(('.mp4', '.webm', '.mov')) or 'youtu' in h or 'vimeo' in h) else PILL_AUDIO if h.endswith(('.mp3', '.m4a', '.wav', '.ogg')) else PILL_DOC


def is_media(h, lbl=''):
    """Audio/video (local or YouTube/Vimeo) -> a round button; anything else (a PDF...) gets a row of its own."""
    return pill_icon(h, lbl) != PILL_DOC


def split_more(more, aliases=None):
    """Extra links -> (media buttons for the item's own row, [(doc label, doc link, its media buttons)]).
    Media whose label names a document goes on that document's row: 'הקראה: Laplace' -> the 'Laplace 1814' row.
    aliases (site.json more_attach) maps a name to a document: {"Price": "Bayes 1763"}."""
    docs = [(lbl, h, []) for lbl, h in more if not is_media(h, lbl)]
    own = []
    for lbl, h in more:
        if is_media(h, lbl):
            rest = lbl.split(':', 1)[1].split() if ':' in lbl else []
            w = rest[0] if rest else ''
            w = (aliases or {}).get(lbl) or (aliases or {}).get(w, w)
            d = next((d for d in docs if w and (d[0] == w or w in d[0].split())), None)
            (d[2] if d else own).append((lbl, h))
    return own, docs


def short_label(lbl):
    """'הקראה: הקטעים הסגולים' -> 'הקטעים הסגולים' (the headphones icon already says it is audio)."""
    m = re.match(r'הקראה:\s*(.+)', lbl)
    return m.group(1) if m else lbl


def pill(lbl, h, ctx='', p='', tone=''):
    """A round icon-only media button (the label goes into the tooltip / screen reader).
    Local audio/video opens in the site's own player page, in the same tab; external links open in a new tab.
    tone: a colour for the button (site.json doc_tones colours the read-alouds of an original text)."""
    if lbl in LABEL_ICONS:  # survey / game / AI helper: opens in a new tab
        h = h if re.match(r'https?://', h) else h
        return f'<a class="pill" href="{h}" target="_blank" rel="noopener" title="{esc(lbl)}" aria-label="{esc(lbl)}">{LABEL_ICONS[lbl]}</a>'
    if lbl == 'נתונים':  # a data file: downloaded, not opened
        return f'<a class="pill" href="{h}" download title="{esc(lbl)}" aria-label="{esc(lbl)}">{PILL_DATA}</a>'
    tone = ' ' + tone if tone else ' purple' if 'סגול' in lbl else ' yellow' if 'צהוב' in lbl else ''
    if re.match(r'https?://', h):
        return f'<a class="pill{tone}" href="{h}" target="_blank" rel="noopener" title="{esc(lbl)}" aria-label="{esc(lbl)}">{pill_icon(h)}</a>'
    if h.lower().endswith(('.mp4', '.webm', '.mov', '.mp3', '.m4a', '.wav', '.ogg')):
        src = h[len(p):] if p and h.startswith(p) else h
        title = f'{ctx} · {lbl}' if ctx else lbl
        h = f'{p}play.html?src={quote(src, safe="")}&t={quote(title, safe="")}'
    return f'<a class="pill{tone}" href="{h}" title="{esc(lbl)}" aria-label="{esc(lbl)}">{pill_icon(h if "play.html" not in h else src, lbl)}</a>'


def br(s):
    """Escape, keeping intended line breaks (written as \\n in site.json titles)."""
    return esc(s).replace('\n', '<br>')


def wl(w):
    """The week's label: a double week (lecture2) is shown as e.g. '6-7'."""
    return str(w.get('label') or w['n'])


def esc(s):
    return html.escape(str(s or ''), quote=True)


def d(s):
    return dt.date.fromisoformat(s) if s else None


def dm(s):
    x = d(s)
    return f'{x.day}.{x.month}' if x else ''


def day_dm(s):
    x = d(s)
    return f'{DAYS[x.weekday()]} {x.day}.{x.month}' if x else ''


def span(a, b):
    a, b = d(a), d(b)
    if not a:
        return ''
    if not b:
        return f'{a.day} ב{MONTHS[a.month - 1]}'
    if a.month == b.month:
        return f'{a.day}–{b.day} ב{MONTHS[a.month - 1]}'
    return f'{a.day}.{a.month}–{b.day}.{b.month}'


def href(path):
    return quote(path.replace(os.sep, '/'))


SQUEEZE = ('.mp4', '.mov', '.webm', '.mp3', '.m4a', '.wav', '.pdf')


def squeeze(src, tmpdir):
    """Make a smaller copy of a video, audio or PDF file for the site, without visible/audible loss for this use
    (screen recordings and speech). Returns the new file, or None to keep the original."""
    ext = src.suffix.lower()
    out = Path(tmpdir) / ('out' + ('.mp4' if ext in ('.mp4', '.mov', '.webm') else ext))
    if ext in ('.mp4', '.mov', '.webm'):
        # screen recordings: 720p, 24 fps, CRF 28, mono speech — tested on W1V1: ~1.1 MB per minute, no visible loss
        cmd = ['ffmpeg', '-y', '-v', 'error', '-i', str(src), '-vf', "scale=-2:'min(720,ih)',fps=24", '-c:v', 'libx264', '-preset', 'medium',
               '-crf', '28', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '64k', '-ac', '1', '-movflags', '+faststart', str(out)]
    elif ext in ('.mp3', '.m4a', '.wav'):
        out = out.with_suffix('.mp3') if ext == '.wav' else out
        cmd = ['ffmpeg', '-y', '-v', 'error', '-i', str(src), '-vn', '-ac', '1', '-c:a', 'libmp3lame', '-b:a', '64k', str(out)] if ext != '.m4a' else \
              ['ffmpeg', '-y', '-v', 'error', '-i', str(src), '-vn', '-ac', '1', '-c:a', 'aac', '-b:a', '64k', str(out)]
    elif ext == '.pdf':
        cmd = ['gs', '-q', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=1.5', '-dPDFSETTINGS=/ebook', '-dNOPAUSE', '-dBATCH',
               '-dColorImageResolution=200', '-dGrayImageResolution=200', '-dMonoImageResolution=400', f'-sOutputFile={out}', str(src)]
    else:
        return None
    try:
        subprocess.run(cmd, check=True, timeout=3600, capture_output=True)
    except Exception:
        return None
    return out if out.exists() and out.stat().st_size < 0.85 * src.stat().st_size else None


def find_chrome():
    for n in ('google-chrome', 'chromium', 'chromium-browser', 'chrome', 'msedge'):
        if shutil.which(n):
            return shutil.which(n)
    for p in (r'C:\Program Files\Google\Chrome\Application\chrome.exe', r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
              '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'):
        if Path(p).is_file():
            return p
    return None


# Printing to PDF flattens 3D: the hidden back of a flip card (rotateY(180deg) + backface-visibility: hidden) would show
# through, mirrored. Before printing, hide every such face that is turned away from the viewer.
PRINT_FIX = """<script>
addEventListener('load', function () { setTimeout(function () {
  document.querySelectorAll('*').forEach(function (el) {
    if (getComputedStyle(el).backfaceVisibility !== 'hidden') return;
    var T = function (x) { var t = getComputedStyle(x).transform; return new DOMMatrix(t && t !== 'none' ? t : undefined); };
    var m = T(el), e = el.parentElement;  // its own turn, times the turns of the parents that share its 3D space
    while (e && getComputedStyle(e).transformStyle === 'preserve-3d') { m = T(e).multiply(m); e = e.parentElement; }
    if (m.m33 < 0) el.style.visibility = 'hidden';
  });
}, 1500); });
</script>"""


def deck_to_pdf(deck, out, tmpdir):
    """Print a reveal.js deck (the copy in the repo) to PDF with headless Chrome (reveal's ?print-pdf view: one slide per page,
    every fragment shown). Prints a temporary copy next to the deck, with PRINT_FIX added. Returns True on success."""
    chrome = find_chrome()
    if not chrome:
        return False
    text = deck.read_text(encoding='utf-8')
    i = text.rindex('</body>') if '</body>' in text else len(text)
    tmp_deck = deck.with_name('_print_' + deck.name)  # same folder, so the deck's relative links still work
    tmp_deck.write_text(text[:i] + PRINT_FIX + '\n' + text[i:], encoding='utf-8')
    cmd = [chrome, '--headless=new', '--disable-gpu', '--no-pdf-header-footer', '--run-all-compositor-stages-before-draw',
           '--virtual-time-budget=20000', f'--user-data-dir={Path(tmpdir) / "profile"}', f'--print-to-pdf={out}', tmp_deck.resolve().as_uri() + '?print-pdf']
    try:
        subprocess.run(cmd, timeout=180, capture_output=True)
    except Exception:
        return False
    finally:
        tmp_deck.unlink(missing_ok=True)
    return out.exists() and out.stat().st_size > 0


PLAYER = """<!doctype html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<link rel="icon" type="image/png" sizes="32x32" href="assets/img/favicon-32.png"><link rel="icon" type="image/png" sizes="192x192" href="assets/img/favicon.png">
<title>נגן</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Frank+Ruhl+Libre:wght@500;700;900&amp;family=Assistant:wght@400;500;600;700&amp;display=swap">
<link rel="stylesheet" href="assets/site.css">
</head>
<body>
<div class="wrap">
<header class="hdr"><a class="home" href="index.html" aria-label="לדף הבית"><img class="logo" src="assets/img/tau-logo.png" alt="אוניברסיטת תל אביב"></a></header>
<main class="sheet card player">
<a class="back" id="back" href="index.html"><svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M8 5l5 5-5 5"/></svg>חזרה</a>
<h1 class="fr ptitle" id="t"></h1>
<div id="m"></div>
</main>
</div>
<script>
(function(){
  var q=new URLSearchParams(location.search), src=q.get('src')||'', t=q.get('t')||'';
  // only files that belong to this site
  if(!/^(files|decks)\\//.test(src) || src.indexOf('..')>=0){ document.getElementById('t').textContent='הקובץ לא נמצא'; return; }
  document.title=t||'נגן'; document.getElementById('t').textContent=t;
  var video=/\\.(mp4|webm|mov)$/i.test(src), el=document.createElement(video?'video':'audio');
  el.src=src; el.controls=true; el.preload='metadata'; el.autoplay=true;
  el.setAttribute('controlsList','nodownload'); el.setAttribute('disablePictureInPicture','');
  el.addEventListener('contextmenu',function(e){e.preventDefault()});
  document.getElementById('m').appendChild(el);
  var back=document.getElementById('back'), from=q.get('back')||document.referrer||'';
  try{ var u=new URL(from,location.href);
    if(u.origin===location.origin){ back.href=u.href;
      if(/\\/mylab\\//.test(u.pathname)){ document.querySelector('.hdr .home').href='mylab/index.html'; }
      back.addEventListener('click',function(e){ if(history.length>1&&document.referrer){ e.preventDefault(); history.back(); } }); } }catch(e){}
})();
</script>
<!--TRACK-->
</body>
</html>
"""


class Files:
    """Copies what the pages need into the repo, only when changed, and removes what is no longer needed."""
    def __init__(self, repo):
        self.repo = repo
        self.need = set()
        self.changed = 0
        self.libs = {}
        self.squeezed = []
        self.placed = {}  # source file -> where it went: a file linked from two items (Laplace 1814 in W2.H1 and W3.H1) is uploaded once

    def _mark(self, rel):
        if rel in self.need:
            return None
        self.need.add(rel)
        return self.repo / rel

    def copy(self, src, rel):
        dest = self._mark(rel)
        if dest is None:
            return
        if src.suffix.lower() in SQUEEZE:
            # media and PDFs go up compressed; the copy carries the source's time, so it is redone only when the source changes
            if dest.exists() and abs(dest.stat().st_mtime - src.stat().st_mtime) < 2:
                return
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory() as tmp:
                small = squeeze(src, tmp)
                shutil.copyfile(small or src, dest)
            t = src.stat().st_mtime
            os.utime(dest, (t, t))
            self.changed += 1
            if dest.stat().st_size < src.stat().st_size:
                self.squeezed.append((rel, src.stat().st_size, dest.stat().st_size))
            return
        if dest.exists():
            a, b = src.stat(), dest.stat()
            if a.st_size == b.st_size and a.st_mtime <= b.st_mtime + 2:
                return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        self.changed += 1

    def tree(self, src_dir, rel_dir):
        for p in src_dir.rglob('*'):
            if p.is_file():
                self.copy(p, f'{rel_dir}/{p.relative_to(src_dir).as_posix()}')

    def write(self, text, rel):
        dest = self._mark(rel)
        if dest is None:
            return
        if dest.exists() and dest.read_text(encoding='utf-8') == text:
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding='utf-8')
        self.changed += 1

    def prune(self, roots, root_globs):
        removed = 0
        for r in roots:
            base = self.repo / r
            if not base.exists():
                continue
            for p in sorted(base.rglob('*'), key=lambda x: len(x.parts), reverse=True):
                rel = p.relative_to(self.repo).as_posix()
                if p.is_file() and rel not in self.need:
                    p.unlink()
                    removed += 1
                elif p.is_dir() and not any(p.iterdir()):
                    try:
                        p.rmdir()
                    except PermissionError:  # OneDrive sometimes holds an empty folder; git ignores it anyway
                        pass
        for g in root_globs:
            for p in self.repo.glob(g):
                if p.is_file() and p.name not in self.need:
                    p.unlink()
                    removed += 1
        return removed


class Site:
    def __init__(self, slides, cfg, data, files, published, folder='', staff=False, today=None):
        self.today = today or dt.date.today()
        self.slides = slides
        self.cfg = cfg
        self.data = data
        self.files = files
        self.folder = folder                      # '' = repo root (public) or the staff folder
        self.p = '../' if folder else ''          # prefix from a page to the shared assets/, decks/, files/
        self.staff = staff
        self.cur = None
        self.decks_dir = slides / 'כלים' / 'צפייה'
        self.weeks = [w for w in self.data['weeks'] if w.get('lecture')]
        self.units = {u['id']: u for u in self.data['units']}
        self.published = published
        self.warnings = []
        self._pdf = None

    # ---------- files ----------
    def copy_file(self, src_rel, dest_dir):
        """Copy a file from the slides folder (relative path) into the repo at dest_dir. Returns the href from a page."""
        src = self.slides / src_rel
        if not src.is_file():
            self.warnings.append(f'missing file: {src_rel}')
            return None
        rel = self.files.placed.setdefault(src, f'{dest_dir}/{src.name}')
        self.files.copy(src, rel)
        return self.p + href(rel)

    def deck_for(self, code):
        p = self.decks_dir / (code.replace('.', '_') + '.html')
        return p if p.is_file() else None

    def copy_deck(self, code):
        deck = self.deck_for(code)
        text = deck.read_text(encoding='utf-8')
        if f'decks/{deck.name}' not in self.files.need:
            out = text
            tag = track_tag(self.cfg, '../')
            if tag and '</body>' in out:  # decks are shared by both versions; the script skips tabs that came from the staff version
                i = out.rindex('</body>')
                out = out[:i] + tag + '\n' + out[i:]
            fdir = deck.with_name(deck.stem + '_files')
            if fdir.is_dir():
                libs = fdir / 'libs'
                for c in fdir.iterdir():  # everything except libs (walking libs on a synced drive is slow)
                    if c.name == 'libs':
                        continue
                    if c.is_dir():
                        self.files.tree(c, f'decks/{fdir.name}/{c.name}')
                    else:
                        self.files.copy(c, f'decks/{fdir.name}/{c.name}')
                if libs.is_dir():
                    # Quarto gives every deck its own identical copy of reveal.js etc. (~6MB): keep one shared copy per version.
                    # Signature = the lib files the deck loads, with their sizes (cheap, and changes when Quarto's libs change).
                    used = sorted(set(re.findall(re.escape(fdir.name) + r'/libs/([^"\'?#\s)]+)', text)))
                    sizes = [(libs / unquote(u)).stat().st_size if (libs / unquote(u)).is_file() else None for u in used]
                    sig = hashlib.sha1('\n'.join(f'{u}:{z}' for u, z in zip(used, sizes)).encode()).hexdigest()[:10]
                    if None in sizes and self.files.libs:
                        # the deck's own libs are incomplete (a render that did not finish): borrow a complete copy
                        self.warnings.append(f'{deck.name}: its _files/libs folder is incomplete in the slides folder; using the shared copy')
                        sig = next(iter(self.files.libs))
                    elif sig not in self.files.libs:
                        self.files.libs[sig] = True
                        self.files.tree(libs, f'decks/_libs/{sig}')
                    for name in {fdir.name, quote(fdir.name)}:
                        out = out.replace(f'{name}/libs/', f'_libs/{sig}/')
            self.files.write(out, f'decks/{deck.name}')
            # Shared resources the deck refers to by name (images, the design folder).
            refs = {unquote(v) for v in re.findall(r'(?:src|href|data-background-image|data-src|data-audio)="([^"#?]+)', text)}
            refs |= {unquote(v) for v in re.findall(r'url\(["\']?([^"\')]+)', text)}
            for p in self.decks_dir.iterdir():
                if p.suffix == '.html' or p.name.endswith('_files'):
                    continue
                if p.name in refs or any(r.startswith(p.name + '/') for r in refs):
                    if p.is_dir():
                        self.files.tree(p, f'decks/{p.name}')
                    else:
                        self.files.copy(p, f'decks/{p.name}')
        def grab(pat):
            m = re.search(pat, text, re.S)
            t = html.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip() if m else ''
            return re.sub(r'^[A-Z]\d+\.[A-Z]+\d+\s*[—:\-–]\s*', '', t)  # never show resource codes
        link = self.p + href(f'decks/{deck.name}')
        return link, grab(r'<h1 class="title"[^>]*>(.*?)</h1>'), grab(r'<p class="subtitle"[^>]*>(.*?)</p>')

    def deck_pdf(self, code):
        """Every deck (not a class activity) of the current and earlier weeks gets a PDF, in both versions: printed from the copy in the repo.
        Redone only when the deck in the slides folder changes (the PDF carries its time). Returns the href, or None."""
        m = re.match(r'W(\d+)\.', code)
        if not m or int(m.group(1)) > (self.cur or 0):  # weeks not yet current get theirs when they become current
            return None
        src = self.deck_for(code)
        name = code.replace('.', '_')
        rel = f'files/{name}/{name} מצגת.pdf'
        dest = self.files._mark(rel)
        if dest is not None and not (dest.exists() and abs(dest.stat().st_mtime - src.stat().st_mtime) < 2):
            with tempfile.TemporaryDirectory() as tmp:
                raw = Path(tmp) / 'deck.pdf'
                if deck_to_pdf(self.files.repo / 'decks' / src.name, raw, tmp):
                    small = squeeze(raw, tmp)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(small or raw, dest)
                    t = src.stat().st_mtime
                    os.utime(dest, (t, t))
                    self.files.changed += 1
                else:
                    self.warnings.append(f'{src.name}: could not print a PDF (Chrome not found or failed)' + ('; keeping the old one' if dest.exists() else ''))
        return self.p + href(rel) if (self.files.repo / rel).exists() else None

    # ---------- items ----------
    def kind(self, it):
        m = re.match(r'W\d+\.([A-Z])\d+$', it.get('code', ''))
        return m.group(1) if m else ''

    def clean_title(self, it):
        t = self.cfg.get('titles', {}).get(it['code'], it.get('title', ''))
        for p in TITLE_PREFIXES:
            if t.startswith(p):
                t = t[len(p):]
        return t

    def split_title(self, t):
        """'Main: rest' / 'Question? rest' -> (main, rest), only when the main part has 2+ words."""
        m = re.match(r'(.+?)(:|\?)\s+(.+)$', t)
        if m and len(m.group(1).split()) >= 2:
            return m.group(1) + ('?' if m.group(2) == '?' else ''), m.group(3)
        return t, ''

    def resolve(self, it):
        """Main link, subtitle, icon and extra links for an item."""
        k0 = self.kind(it)
        link, sub, icon, pdf = None, '', {'K': ICON_HAND, 'H': ICON_READ, 'R': ICON_READ, 'B': ICON_PENCIL}.get(k0, ICON_ACT), None
        title, rest = self.split_title(self.clean_title(it))
        if k0 == 'K' and title.startswith('דף עבודה') and rest:  # 'דף עבודה: שליפת כדורים' -> the activity's name first
            title, rest = rest, 'דף עבודה לכיתה'
        if self.deck_for(it['code']):
            link, dtitle, dsub = self.copy_deck(it['code'])
            if k0 == 'K':  # a class activity keeps its own name and the hand icon, even when it comes as a deck
                sub = rest or 'דף עבודה לכיתה'
            else:
                icon, sub = ICON_DECK, dsub
                if it['code'] not in self.cfg.get('titles', {}):
                    title = dtitle or title
                pdf = self.deck_pdf(it['code'])
        elif it.get('link'):
            folder = 'files/' + it['code'].replace('.', '_')
            # an external link (e.g. the class survey form) is kept as it is
            link = it['link'] if re.match(r'https?://', it['link']) else self.copy_file(it['link'], folder)
            icon = ICON_VIDEO if it['link'].lower().endswith('.mp4') else {'K': ICON_HAND, 'H': ICON_READ, 'R': ICON_READ, 'B': ICON_PENCIL}.get(k0, ICON_DOC)
        if not sub:
            sub = rest
        k = self.kind(it)
        if not sub:
            sub = {'K': 'דף עבודה לכיתה' if link else '', 'H': 'דף היסטוריה', 'B': 'תרגיל להגשה'}.get(k, '')
        sub = self.cfg.get('subtitles', {}).get(it['code'], sub)
        more = []
        public_more = set(self.cfg.get('more_public', []))
        if self.staff:  # labels listed in more_staff reach the staff version only
            public_more |= set(self.cfg.get('more_staff', []))
        for m in it.get('more', []):
            lbl = m.get('label') or ''
            if m.get('href') and (lbl in public_more or lbl.split(':')[0].strip() in public_more):  # 'הקראה: ...' counts as 'הקראה'  # extra links are private unless their label is listed
                folder = 'files/' + it['code'].replace('.', '_')
                h = m['href'] if re.match(r'https?://', m['href']) else self.copy_file(m['href'], folder)
                if h:
                    more.append((m['label'], h))
        # recordings the lecturer put in the item's own folder (e.g. משאבים/W1_V1 …/W1V1.mp4) appear as a video button
        known = {Path(m.get('href') or '').name for m in it.get('more', [])} | {Path(it.get('link') or '').name}
        for vid in self.item_videos(it['code']):
            if vid.name not in known:
                rel = vid.relative_to(self.slides).as_posix()
                h = self.copy_file(rel, 'files/' + it['code'].replace('.', '_'))
                if h:
                    more.append(('הקלטה', h))
        self._pdf = pdf  # a deck's PDF: a download button on the deck's row
        return link, title, sub, icon, more

    def item_videos(self, code):
        prefix = code.replace('.', '_') + ' '
        if not hasattr(self, '_resdirs'):
            self._resdirs = [d_ for d_ in (self.slides / 'משאבים').iterdir() if d_.is_dir()]
        out = []
        for d_ in self._resdirs:
            if d_.is_dir() and d_.name.startswith(prefix):
                # a video the deck itself plays (named in its .qmd, e.g. W5_V1 לוח גלטון פיזי.mp4) is not a recording
                used = ''.join(q.read_text(encoding='utf-8', errors='ignore') for q in d_.glob('*.qmd'))
                out += sorted(p for p in d_.iterdir() if p.is_file() and p.suffix.lower() in ('.mp4', '.mov', '.webm')
                              and 'למרצה' not in p.name and p.name not in used)
        return out

    def mat_row(self, it, kicker=None):
        link, title, sub, icon, more = self.resolve(it)
        raw_title = title.replace('\n', ' ')
        title = br(title)
        if kicker:
            sub = sub if self.kind(it) != 'B' else ''
            if self.kind(it) == 'B':
                m = re.match(r'(תרגיל להגשה מספר \d+)\s*—\s*(.+)', self.clean_title(it))
                if m:
                    title, sub = esc(m.group(1)), m.group(2)
                elif self.is_self(it) and '—' in raw_title:  # the heading above already says it is self practice
                    title = esc(raw_title.split('—', 1)[1].strip())
            icon = ICON_READ if self.kind(it) in ('H', 'R') else ICON_PENCIL
        thumb = self.cfg.get('thumbs', {}).get(it['code'])
        ic = (f'<span class="ic thumb"><img src="{self.p}assets/img/{href(thumb)}" alt=""></span>' if thumb
              else f'<span class="ic">{icon}</span>')
        # extra media (explainer video, read-aloud audio, ...) as small buttons at the row's far (left) end;
        # extra documents (e.g. the original texts behind a history page) as rows of their own, like a reading item
        own, docs = split_more(more, self.cfg.get('more_attach'))
        pills = ''.join(pill(lbl, h, raw_title, self.p) for lbl, h in own)
        if self._pdf:
            fn = re.sub(r'[\/:*?"<>|]', '', raw_title).strip() + '.pdf'
            pills += (f'<a class="pill" href="{self._pdf}" download="{esc(fn)}" title="הורדת המצגת (PDF)" '
                      f'aria-label="הורדת המצגת (PDF)">{PILL_DOWNLOAD}</a>')
        subhtml = f'<span class="ms">{esc(sub)}</span>' if sub else ''
        target = '' if link and 'decks/' in link else ' target="_blank" rel="noopener"'
        body = f'<span class="mt">{title}</span>{subhtml}'
        main = f'<a class="mlink" href="{link}"{target}>{ic}<span>{body}</span></a>' if link else f'<span class="mlink">{ic}<span>{body}</span></span>'
        tones = self.cfg.get('doc_tones', {})
        rows = ''.join(f'<div class="mat"><a class="mlink" href="{h}" target="_blank" rel="noopener"><span class="ic">{icon}</span>'
                       f'<span><span class="mt">{esc(lbl)}</span>{"" if lbl == "פתרון לדוגמא" else ORIG_TEXT_SUB}</span></a>'
                       + (f'<span class="pills">{"".join(pill(ml, mh, lbl, self.p, tones.get(lbl)) for ml, mh in dm_)}</span>' if dm_ else '') + '</div>'
                       for lbl, h, dm_ in docs)
        return f'<div class="mat">{main}' + (f'<span class="pills">{pills}</span>' if pills else '') + '</div>' + rows

    # ---------- weeks ----------
    def open_weeks(self):
        return [w for w in self.weeks if any(it['code'] in self.published for it in w.get('items', []))]

    def is_self(self, it):
        return self.kind(it) == 'B' and it['title'].startswith('תרגול עצמי')

    def split(self, w):
        lesson, practice, reading, hw, notes, self_practice = [], [], [], [], [], []
        for it in w.get('items', []):
            if it['code'] not in self.published or it['code'] == 'TO.DO':
                continue
            k = self.kind(it)
            if k in NEVER_KINDS:
                continue
            if k == 'Q':
                notes.append(it)
            elif k in ('H', 'R'):
                reading.append(it)
            elif self.is_self(it):
                self_practice.append(it)
            elif k == 'B':
                hw.append(it)
            elif k == 'T' or it.get('phase') == 'practice' or (it.get('release') and w.get('practice') and it['release'] >= self.practice_of(w, it['release']) and it.get('phase') != 'class'):
                practice.append(it)
            else:
                lesson.append(it)
        # what is handed out in class / in the practice session also appears there, at the end
        given_lesson = [(it, 'קריאה') for it in reading]
        given_practice = [(it, 'מטלת הגשה') for it in hw] + [(it, SELF_LABEL) for it in self_practice]  # self practice: no task card, so not in hw
        return lesson, practice, reading, hw, notes, given_lesson, given_practice

    @staticmethod
    def practice_of(w, release):
        """The practice day of the session an item belongs to: a double week (lecture2) has a second lecture and practice."""
        if w.get('lecture2') and release >= w['lecture2']:
            return w.get('practice2') or w['practice']
        if w.get('lecture2') and release >= w['practice']:
            return w['practice']
        return w['practice']

    @staticmethod
    def days2(w, a, b):
        """'שני 23.11' or, in a double week, 'שני 23.11 · 30.11'."""
        return day_dm(w.get(a)) + (f' · {dm(w[b])}' if w.get(b) else '')

    def next_lecture(self, w):
        later = [x for x in self.weeks if x['n'] > w['n']]
        return later[0]['lecture'] if later else None

    # ---------- page parts ----------
    def header(self):
        gen = ''.join(f'<a href="{h}"{t}>{esc(lbl)}</a>' for lbl, h, t in self.general_links())
        mob = ''.join(f'<a href="{h}"{t}>{esc(lbl)}</a>' for lbl, h, t in self.general_links())
        menu = (f'<details class="mmenu"><summary aria-label="צוות, סילבוס ומידע על הקורס">'
                f'<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="#1c2a31" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M3.5 6h13M3.5 10h13M3.5 14h13"/></svg>'
                f'</summary><nav aria-label="מידע כללי">{mob}</nav></details>') if mob else ''
        c = self.data['course']
        badge = ' · <b class="badge">גרסת מתרגלים</b>' if self.staff else ''
        return (f'<header class="hdr"><a class="home" href="index.html" aria-label="לדף הבית"><img class="logo" src="{self.p}assets/img/tau-logo.png" alt="אוניברסיטת תל אביב"></a>'
                f'<span class="sep"></span><a class="ttl home" href="index.html"><span class="fr ttl1">{esc(c["title"])}</span>'
                f'<span class="ttl2">{esc(c["year"])} · {esc(c["lecturer"])}{badge}</span></a>'
                f'<nav class="gen" aria-label="מידע כללי">{gen}</nav>{menu}</header>')

    def general_links(self):
        out = []
        labels = self.cfg.get('general_labels', {})
        shown = self.cfg.get('header_general')  # which general items get a header link (None = all published)
        for g in self.data.get('general', []):
            code = g.get('code')
            if not code or (shown is not None and code not in shown):
                continue
            h = self.general_href(code)
            if h:
                out.append((labels.get(code, g['title']), h, '' if h.endswith('.html') else ' target="_blank" rel="noopener"'))
        ap = self.cfg.get('admin_page')
        if ap:
            out.append((ap['label'], ap['file'], ''))
        return out

    def general_href(self, code):
        """Copy a published general item (G0 staff page, G2 syllabus...) into files/ and return its href, or None."""
        g = next((x for x in self.data.get('general', []) if x.get('code') == code), None)
        if not g or code not in self.published or not g.get('link'):
            return None
        h = self.copy_file(g['link'], 'files/' + code)
        if code == 'G0':  # the staff page is an html page with its own images next to it
            src_dir = (self.slides / g['link']).parent
            for p in src_dir.iterdir():
                if p.is_file() and p.name != Path(g['link']).name:
                    self.files.copy(p, f'files/{code}/{p.name}')
        return h

    def admin_page(self, ap):
        """'מנהלות הקורס': one page of short sections (syllabus, how to hand in the reading, office hours)."""
        secs = ''
        for s in ap.get('sections', []):
            intro = s.get('intro', '')
            paras = ''.join(f'<p>{esc(t)}</p>' for t in ([intro] if isinstance(intro, str) else intro) if t)
            steps = ''.join(f'<li>{esc(t)}</li>' for t in s.get('steps', []))
            url = self.general_href(s['general']) if s.get('general') else s.get('url')
            if s.get('doc'):  # a file of the site itself, kept in site/docs (not in the slides folder)
                self.files.copy(SITE / 'docs' / s['doc'], f'files/admin/{s["doc"]}')
                url = self.p + href(f'files/admin/{s["doc"]}')
            if s.get('general') and not url:
                continue  # not published in this version
            btns = ([(url, s.get('button', 'לטופס'))] if url else []) + [(x['url'], x['button']) for x in s.get('links', [])]
            btn = ''.join(f'<a class="go" href="{esc(u)}" target="_blank" rel="noopener">{esc(t)}</a>' for u, t in btns)
            btn = f'<div class="gos">{btn}</div>' if btn else ''
            pre = f'<p class="pre">{esc(s["button_intro"])}</p>' if url and s.get('button_intro') else ''
            secs += (f'<section><h2 class="fr">{esc(s["title"])}</h2>{paras}'
                     + (f'<ol class="steps">{steps}</ol>' if steps else '') + f'{pre}{btn}</section>')
        return (f'<article class="week"><header class="hero noimg"><div>'
                f'<h1 class="h1 fr">{esc(ap["label"])}</h1></div></header><div class="info adm">{secs}</div></article>')

    def menu(self, sel_n, cur_n, open_ns):
        # Desktop: all units in one row. Phone: one unit at a time, big arrows to page between units,
        # swipe also pages (RTL: finger to the right = forward). The exam is the last page.
        units = []
        focus = sel_n or cur_n
        ulist = [u for u in self.data['units'] if u['id'] in UNIT_COLORS and u['id'] != '0'
                 and any(w['unit'] == u['id'] for w in self.weeks)]
        for i, u in enumerate(ulist):
            uw = [w for w in self.weeks if w['unit'] == u['id']]
            line, ink = UNIT_COLORS[u['id']][1], UNIT_COLORS[u['id']][0]
            on = any(w['n'] == focus for w in uw) or (focus is None and i == 0)
            wks = []
            for w in uw:
                n = w['n']
                face = wl(w)
                cls = ['wk']
                if n in open_ns:
                    cls.append('cur' if n == cur_n else 'past')
                    if n == sel_n:
                        cls.append('sel')
                    label = 'השבוע' if n == cur_n else dm(w['lecture'])
                    aria = f'שבוע {wl(w)}' + (', השבוע' if n == cur_n else '')
                    cur = ' aria-current="page"' if n == sel_n else ''
                    wks.append(f'<a class="{" ".join(cls)}" href="week-{n}.html" style="--u: {line};" aria-label="{aria}"{cur}><span class="c">{face}</span><span class="wl">{label}</span></a>')
                else:
                    wks.append(f'<span class="wk" style="--u: {line};"><span class="c f">{wl(w)}</span><span class="wl">{dm(w["lecture"])}</span></span>')
            name = esc(u['name'].replace('יחידה ', ''))
            units.append(f'<div class="unit{" on" if on else ""}" data-i="{i}" style="--u: {line}; --ui: {ink};">'
                         f'<span class="ul"><span class="un">יחידה </span>{name} · <span class="ush">{esc(UNIT_SHORT.get(u["id"], u["title"]))}</span><span class="ufull">{esc(u["title"])}</span><span class="uic">{UNIT_ICONS.get(u["id"], "")}</span></span>'
                         f'<div class="wks">{"".join(wks)}</div></div>')
        exam = self.data['course'].get('exam')
        if exam:
            x = d(exam)
            units.append(f'<div class="unit xu" data-i="{len(units)}" style="--u: #c6ced2; --ui: #56656d;"><span class="ul">בחינה</span><div class="wks"><span class="wk exam" style="--u: transparent;"><span class="c">{dm(exam)}</span><span class="wl">{x.year}</span></span></div></div>')
        prev = f'<button type="button" class="mpg mprev" aria-label="היחידה הקודמת">{CHEV_BACK}</button>'
        nxt = f'<button type="button" class="mpg mnext" aria-label="היחידה הבאה">{CHEV_FWD}</button>'
        return f'<nav class="menu" aria-label="שבועות הסמסטר"><div class="mpager">{prev}<div class="mrow">{"".join(units)}</div>{nxt}</div></nav>'

    def week_article(self, w, open_ns):
        n = w['n']
        extra = self.cfg.get('weeks', {}).get(str(n), {})
        parts = [p.strip() for p in w['topic'].split('·')]
        h1, sub = parts[0], ' · '.join(parts[1:])
        sub = extra.get('sub', sub)  # the line under the week's title can be set in site.json
        u = self.units[w['unit']]
        img = ''
        if extra.get('image'):
            cap = '<figcaption>' + esc(extra.get('caption', '')).replace(', ', '<br>', 1) + '</figcaption>' if extra.get('caption') else ''
            egg = extra.get('egg')
            if egg and egg.get('frames'):  # drawn sneeze frames, shown in turn (paths relative to this page)
                egg = dict(egg, frames=[f'{self.p}assets/img/{href(f)}' for f in egg['frames']])
            if egg and egg.get('gestures'):  # other drawn moments: frames + a line
                egg = dict(egg, gestures=[dict(g, frames=[f'{self.p}assets/img/{href(f)}' for f in g['frames']]) for g in egg['gestures']])
            eggattr = (f' data-egg="{esc(json.dumps(egg, ensure_ascii=False))}" role="button" tabindex="0" aria-label="{esc(extra.get("caption", ""))}"' if egg else '')
            over = f'<img class="sneeze" src="{self.p}assets/img/{href(egg["overlay"])}" alt="">' if egg and egg.get('overlay') else ''
            img = f'<figure class="eng{" egg" if egg else ""}"{eggattr}><span class="port"><img src="{self.p}assets/img/{href(extra["image"])}" alt="{esc(extra.get("caption", ""))}">{over}</span>{cap}</figure>'
        hero = (f'<header class="hero{"" if img else " noimg"}"><div><p class="eyebrow">שבוע {wl(w)} · {span(w["lecture"], w.get("practice2") or w.get("practice"))}</p>'
                f'<h1 class="h1 fr">{esc(h1)}</h1>' + (f'<p class="fr sub">{esc(sub)}</p>' if sub else '') +
                f'<p class="unitline">{esc(u["name"])} · {esc(u["title"])}</p></div>{img}</header>')
        lesson, practice, reading, hw, notes, given_lesson, given_practice = self.split(w)
        if not practice and given_practice:
            given_lesson, given_practice = given_lesson + given_practice, []
        def note_text(it):
            t = it['title']
            m = re.match(r'שאלת חובה ב-Moodle\s*—\s*(.+)', t)
            if m:
                t = f'פותחים בשאלת חובה ב-Moodle על {m.group(1)}'
            mins = re.match(r'(\d+)\s*דק', it.get('load') or '')
            return t + (f', {mins.group(1)} דקות' if mins else '') + '.'
        notes_html = ''.join(f'<p class="note">{esc(note_text(it))}</p>' for it in notes)
        def given(items):
            if not items:
                return ''
            head = 'מטלת קריאה' if items[0][1] == 'קריאה' else items[0][1]
            return f'<h3 class="msub">{head}</h3>' + ''.join(self.mat_row(it, k) for it, k in items)
        gl = ''.join(given([x for x in given_lesson if x[1] == lab]) for lab in ('קריאה', 'מטלת הגשה', SELF_LABEL))
        rt = self.cfg.get('reading_tasks', {}).get(str(w['n'])) if not reading else None
        if rt:  # a reading task given in class that is not a history page: a survey link of its own
            gl = (f'<h3 class="msub">מטלת קריאה</h3><div class="mat"><a class="mlink" href="{esc(rt["url"])}" target="_blank" rel="noopener">'
                  f'<span class="ic">{PILL_SURVEY}</span><span><span class="mt">{esc(rt.get("title", rt["text"]))}</span>'
                  f'<span class="ms">{esc(rt.get("sub", ""))}</span></span></a></div>') + gl
        gp = ''.join(given([x for x in given_practice if x[1] == lab]) for lab in ('קריאה', 'מטלת הגשה', SELF_LABEL))
        k_items = [it for it in lesson if self.kind(it) == 'K']
        d_items = [it for it in lesson if self.kind(it) != 'K']
        decks = ('<h3 class="msub">מצגות</h3>' + ''.join(self.mat_row(it) for it in d_items)) if d_items else ''
        pdecks = ('<h3 class="msub">מצגות</h3>' + ''.join(self.mat_row(it) for it in practice)) if practice else ''
        acts = ('<h3 class="msub">התנסות בכיתה</h3>' + ''.join(self.mat_row(it) for it in k_items)) if k_items else ''
        cols = ''
        if lesson or notes or given_lesson or rt:
            cols += (f'<section class="mcard" aria-label="שיעור"><div class="mh"><h2 class="fr">שיעור</h2><span>{self.days2(w, "lecture", "lecture2")}</span></div>'
                     f'{notes_html}{decks}{acts}{gl}</section>')
        if practice:
            cols += (f'<section class="mcard" aria-label="תרגול"><div class="mh"><h2 class="fr">תרגול</h2><span>{self.days2(w, "practice", "practice2")}</span></div>'
                     f'{pdecks}{gp}</section>')
        elif w.get('practice') and any(self.kind(it) in ('T', 'B') and it['code'] not in self.published for it in w.get('items', [])):
            # the practice session's materials are not published yet: keep its place
            cols += (f'<section class="mcard" aria-label="תרגול"><div class="mh"><h2 class="fr">תרגול</h2><span>{self.days2(w, "practice", "practice2")}</span></div>'
                     f'<p class="ms soonp">החומרים יפורסמו בקרוב</p></section>')
        cols = f'<div class="cols">{cols}</div>' if cols else ''
        nxt = ''
        prev = [x for x in self.weeks if x['n'] < n and x['n'] in open_ns]
        later = [x for x in self.weeks if x['n'] > n]
        nav = ''
        if prev:
            p = prev[-1]
            nav += f'<a href="week-{p["n"]}.html">{CHEV_BACK}שבוע {wl(p)} · {esc(p["topic"].split("·")[0].strip())}</a>'
        else:
            nav += '<i></i>'
        if later:
            q = later[0]
            if q['n'] in open_ns:
                nav += f'<a href="week-{q["n"]}.html">שבוע {wl(q)} · {esc(q["topic"].split("·")[0].strip())}{CHEV_FWD}</a>'
            else:
                nav += f'<span>שבוע {wl(q)} ייפתח ב-{dm(q["lecture"])}{CHEV_FWD}</span>'
        return f'<article class="week">{hero}{cols}{nxt}<nav class="nav" aria-label="מעבר בין שבועות">{nav}</nav></article>'

    def tasks(self, w, mode='cur'):
        """'מטלות קרובות': what is due next, taken from the current week — the same on every page, outside the week sheet.
        Staff version: one card per week page, heading 'מטלות לשבוע N'; mode 'future' = week whose tasks are not yet given."""
        if not w or (not self.staff and not self.cfg.get('tasks_public', True)):
            return ''
        if mode == 'future':
            labels = ['מטלת קריאה שבועית', 'מטלת תרגול שבועית']
            cards = ''.join(f'<div class="np"><div class="nph"><span class="nk">{l}</span></div><p class="ttext soonp">פרטים בקרוב</p></div>' for l in labels)
            return (f'<section class="tasks card future" aria-label="מטלות קרובות"><h2 class="fr tasksh">מטלות קרובות</h2>'
                    f'<div class="ng">{cards}</div></section>')
        _l, _p, reading, hw, _n, _gl, _gp = self.split(w)
        nl = self.cfg.get('task_due', {}).get(str(w['n']), {}).get('reading') or self.next_lecture(w)  # site.json can fix the reading deadline (e.g. a week that became a double week after it was set)
        cards = []
        def row(it, icon, title=None, sub=''):
            link, rtitle, _s, _i, more = self.resolve(it)
            t = br(title or rtitle)
            t = f'<a class="mt" href="{link}" target="_blank" rel="noopener">{t}</a>' if link else f'<span class="mt">{t}</span>'
            if sub:
                t = f'<span>{t}<span class="ms">{esc(sub)}</span></span>'
            tones = self.cfg.get('doc_tones', {})
            own, dl = split_more(more, self.cfg.get('more_attach'))
            pills = ''.join(pill(lbl, h, rtitle.replace('\n', ' '), self.p) for lbl, h in own)
            docs = ''.join(f'<li><span class="ic">{icon}</span><span class="tli"><span><a class="mt" href="{h}" target="_blank" rel="noopener">{esc(lbl)}</a>'
                           f'<span class="ms">טקסט מקורי</span></span>'
                           + (f'<span class="tpills">{"".join(pill(ml, mh, lbl, self.p, tones.get(lbl)) for ml, mh in dm_)}</span>' if dm_ else '') + '</span></li>'
                           for lbl, h, dm_ in dl)
            return f'<li><span class="ic">{icon}</span><span class="tli">{t}' + (f'<span class="tpills">{pills}</span>' if pills else '') + '</span></li>' + docs
        texts = self.cfg.get('task_texts', {}).get(str(w['n']), {})
        if reading:
            names = ' ו'.join(self.split_title(self.clean_title(it))[0] for it in reading)
            text = texts.get('reading') or f'השלמת הקריאה: {names}.'
            x = d(nl)
            at = self.cfg.get('reading_due_time', '10:00')
            due = self.cfg.get('task_notes', {}).get('reading') or (
                f'תאריך אחרון להגשה: יום {DAYS[x.weekday()]} {x.day}.{x.month} ב-{at}' if x else '')
            url = self.cfg.get('task_links', {}).get(str(w['n']), {}).get('reading')
            note = [esc(due)] if due else []
            if url:
                note.append(f'הגשה מקוונת: <a class="ln" href="{esc(url)}" target="_blank" rel="noopener">טופס ההגשה</a>')
            cards.append(self.task_card('מטלת קריאה שבועית', '', text, note, nl, frm=w.get('lecture')))
        sx = self.cfg.get('reading_tasks', {}).get(str(w['n'])) if not reading else None
        if sx and nl:  # a reading task that is not a history page (site.json reading_tasks), e.g. a survey
            x = d(nl)
            at = self.cfg.get('reading_due_time', '10:00')
            note = [esc(f'תאריך אחרון להגשה: יום {DAYS[x.weekday()]} {x.day}.{x.month} ב-{at}'),
                    f'הגשה מקוונת: <a class="ln" href="{esc(sx["url"])}" target="_blank" rel="noopener">טופס ההגשה</a>']
            cards.append(self.task_card('מטלת קריאה שבועית', '', sx['text'], note, nl, frm=w.get('lecture')))
        for it in hw:
            m = re.match(r'תרגיל להגשה מספר (\d+)\s*—\s*(.+)', self.clean_title(it))
            text = texts.get('hw') or (f'הגשת תרגיל מספר {m.group(1)}: {m.group(2)}.' if m else f'{self.clean_title(it)}.')
            due_s = self.cfg.get('task_due', {}).get(str(w['n']), {}).get('hw') or it.get('due')  # site.json can move the deadline
            y = d(due_s)
            hw_at = self.cfg.get('hw_due_time')  # no time given: the date alone
            hw_note = []
            if y:
                hw_note.append(esc(f'תאריך אחרון להגשה: יום {DAYS[y.weekday()]} {y.day}.{y.month}' + (f' ב-{hw_at}' if hw_at else '')))
            hw_note.append(esc(self.cfg.get('task_hw_note', {}).get(str(w['n'])) or self.cfg.get('task_notes', {}).get('hw', 'הגשה מקוונת: צילום או סריקה דרך ה-Moodle')))
            sol = next((m['href'] for m in it.get('more', []) if m.get('label') == 'פתרון לדוגמא' and m.get('href')), None)
            if sol:  # the example solution, linked from the weekly practice task card
                sh = self.copy_file(sol, 'files/' + it['code'].replace('.', '_'))
                if sh:
                    hw_note.append(f'<a class="ln" href="{esc(sh)}" target="_blank" rel="noopener">פתרון לדוגמא</a>')
            bot = next((m['href'] for m in it.get('more', []) if m.get('label') == 'Gemini' and m.get('href')), None)
            if bot:  # the assignment's Gemini bot, linked from the card
                hw_note.append(f'בוט המטלה: <a class="ln" href="{esc(bot)}" target="_blank" rel="noopener">לינק לבוט המטלה</a>')
            cards.append(self.task_card('מטלת תרגול שבועית', '', text, hw_note, due_s, frm=self.cfg.get('task_from', {}).get(str(w['n']), {}).get('hw') or w.get('practice') or w.get('lecture')))
        # a task that exists in the week but is not published yet: "details soon" (hw is handed out in the practice session)
        live = [it for it in w.get('items', []) if it['code'] != 'TO.DO' and self.kind(it) not in NEVER_KINDS]
        soon_card = lambda label: (f'<div class="np"><div class="nph"><span class="nk">{label}</span></div><p class="ttext soonp">פרטים בקרוב</p></div>')
        if not reading and any(self.kind(it) in ('H', 'R') for it in live):
            cards.insert(0, soon_card('מטלת קריאה שבועית'))
        if not hw and any(self.kind(it) == 'B' and not self.is_self(it) for it in live):
            cards.append(soon_card('מטלת תרגול שבועית'))
        if not cards:
            return ''
        return (f'<section class="tasks card" aria-label="מטלות לשבוע {wl(w)}">'
                f'<h2 class="fr tasksh">מטלות לשבוע {wl(w)}</h2><div class="ng">{"".join(cards)}</div></section>')

    def task_card(self, label, when, text, note, due, go='', frm=None):
        """One upcoming task: label and date, a large countdown (filled in by the page's script), one sentence."""
        x = d(due)
        dl = f'<span class="dl" data-due="{x.isoformat()}"><span></span><b>{x.day}.{x.month}</b></span>' if x else ''
        lines = [esc(note)] if isinstance(note, str) else note  # a list holds lines that are already html
        note_html = f'<p class="ms tnote">{"<br>".join(lines)}</p>' if lines and any(lines) else ''
        fa = f' data-from="{frm}"' if frm else ''  # not handed out before this date: the page shows "details soon"
        return (f'<div class="np"{fa}><div class="nph"><span class="nk">{esc(label)}{" · " + esc(when) if when else ""}</span>{dl}</div>'
                f'<p class="ttext">{esc(text)}</p>{go}{note_html}</div>')

    def np_card(self, link, pic, label, title, sub, when):
        tag, attr = ('a', f' href="{link}" target="_blank" rel="noopener"') if link else ('div', '')
        sub_html = f'<span class="ms">{esc(sub)}</span>' if sub else ''
        return (f'<{tag} class="np"{attr}>{pic}<span class="npt"><span class="nk">{label}</span>'
                f'<span class="mt">{esc(title)}</span>{sub_html}{when}</span></{tag}>')

    def welcome(self):
        c = self.data['course']
        return (f'<article class="week"><header class="hero noimg"><div><p class="eyebrow">{esc(c["year"])}</p>'
                f'<h1 class="h1 fr">{esc(c["title"])}</h1>'
                f'<p class="fr sub">השיעור הראשון: {day_dm(c["firstLecture"])}, {esc(c["lecture"].split(",")[-1].strip())}</p>'
                f'<p class="unitline">חומרי הקורס יופיעו כאן שבוע אחרי שבוע.</p></div></header></article>')

    def page(self, title, unit, body, tasks='', week=None):
        ink, line, tint = UNIT_COLORS.get(unit, UNIT_COLORS['0'])
        c = self.data['course']
        robots = '<meta name="robots" content="noindex, nofollow">\n' if self.staff else ''
        if self.staff:
            gate = '<a class="ln" href="../index.html">לגרסה של הסטודנטים</a>'
        else:
            gate = ('<details class="tlog"><summary>כניסת מתרגלים</summary><form class="tlogf">'
                    '<input type="password" autocomplete="off" aria-label="סיסמה" placeholder="סיסמה">'
                    '<button type="submit">כניסה</button><span class="terr" hidden>סיסמה שגויה</span></form></details>')
        # statistics: public pages only; a staff page marks its tab so the decks and player opened from it are not counted
        track = ("<script>try{sessionStorage.setItem('cv_staff','1')}catch(e){}</script>" if self.staff
                 else track_tag(self.cfg, self.p, 'site', week))
        # a passed deadline says so (the card stays) instead of the countdown
        tjs1 = "if(n<0){ b.textContent='תאריך ההגשה עבר'; s.textContent=''; el.classList.add('over'); return; }"
        lic = 'חומרי הקורס ברישיון <a class="ln" href="https://creativecommons.org/licenses/by-nc-sa/4.0/" rel="license">CC BY-NC-SA 4.0</a>'
        return f'''<!doctype html>
<html lang="he" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" type="image/png" sizes="32x32" href="{self.p}assets/img/favicon-32.png"><link rel="icon" type="image/png" sizes="192x192" href="{self.p}assets/img/favicon.png">
<title>{esc(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Frank+Ruhl+Libre:wght@500;700;900&amp;family=Assistant:wght@400;500;600;700&amp;display=swap">
{robots}<link rel="stylesheet" href="{self.p}assets/site.css">
<style>:root{{--u-ink:{ink};--u-line:{line};--u-tint:{tint}}}</style>
</head>
<body>
<div class="wrap">
{self.header()}
<div class="sheet card">
{body}
</div>
{tasks}
<footer class="foot"><img src="{self.p}assets/img/tau-logo.png" alt="" class="flogo"><span>{esc(c["title"])} · {esc(c["year"])}</span><span>{lic}</span>{gate}</footer>
</div>
<script>
document.querySelectorAll('.menu').forEach(function(m){{
  var us=[].slice.call(m.querySelectorAll('.unit[data-i]'));
  var pv=m.querySelector('.mprev'), nx=m.querySelector('.mnext'), pg=m.querySelector('.mpager');
  var i=Math.max(0,us.findIndex(function(u){{return u.classList.contains('on')}}));
  function show(j,dir){{ if(j<0||j>=us.length) return; i=j;
    us.forEach(function(u,k){{u.classList.toggle('on',k===i); u.classList.remove('in-f','in-b')}});
    if(dir){{ void us[i].offsetWidth; us[i].classList.add(dir>0?'in-f':'in-b'); }}
    pv.disabled=i===0; nx.disabled=i===us.length-1; }}
  pv.onclick=function(){{show(i-1,-1)}}; nx.onclick=function(){{show(i+1,1)}};
  var x0=null,y0=0;
  pg.addEventListener('touchstart',function(e){{x0=e.touches[0].clientX;y0=e.touches[0].clientY}},{{passive:true}});
  pg.addEventListener('touchend',function(e){{ if(x0===null) return;
    var dx=e.changedTouches[0].clientX-x0, dy=e.changedTouches[0].clientY-y0; x0=null;
    if(Math.abs(dx)>40&&Math.abs(dx)>1.5*Math.abs(dy)){{ dx>0?show(i+1,1):show(i-1,-1); }} }},{{passive:true}});
  show(i);
}});
// A task is handed out on its session's day (reading: the lecture, homework: the practice); before that, "details soon".
document.querySelectorAll('.np[data-from]').forEach(function(c){{
  var p=c.dataset.from.split('-'), t=new Date(); t.setHours(0,0,0,0);
  if(t<new Date(+p[0],+p[1]-1,+p[2])) c.innerHTML='<div class="nph"><span class="nk">'+c.querySelector('.nk').textContent+'</span></div><p class="ttext soonp">פרטים בקרוב</p>';
}});
// Upcoming tasks: a large countdown to each deadline (computed in the reader's browser, so it is always current).
document.querySelectorAll('.dl[data-due]').forEach(function(el){{
  var p=el.dataset.due.split('-'), due=new Date(+p[0],+p[1]-1,+p[2]), t=new Date(); t.setHours(0,0,0,0);
  var n=Math.round((due-t)/864e5), b=el.querySelector('b'), s=el.querySelector('span');
  {tjs1}
  else if(n===0){{ b.textContent='היום'; s.textContent=''; el.classList.add('soon'); }}
  else if(n===1){{ b.textContent='מחר'; s.textContent=''; el.classList.add('soon'); }}
  else {{ s.textContent='עוד'; b.textContent=n+' ימים'; if(n<=3) el.classList.add('soon'); }}
}});
// A hidden toy: click the portrait. With probability p he sneezes (a Bernoulli trial, of course); otherwise he yawns and says something.
document.querySelectorAll('.eng.egg').forEach(function(fig){{
  var cfg=JSON.parse(fig.dataset.egg), n=0, k=0, last=-1, timer=null, ft=[], bub=document.createElement('div');
  var pic=fig.querySelector('.port>img'), orig=pic.getAttribute('src');
  var all=(cfg.frames||[]).slice(); (cfg.gestures||[]).forEach(function(g){{ all=all.concat(g.frames); }});
  all.forEach(function(f){{ var i=new Image(); i.src=f; }});   // preload
  function play(fr,d){{ ft.forEach(clearTimeout); ft=[]; fr=fr||cfg.frames||[]; d=d||[380,900]; var t=0;
    fr.forEach(function(f,i){{ ft.push(setTimeout(function(){{ pic.src=f; }},t)); t+=d[i]||500; }});
    ft.push(setTimeout(function(){{ pic.src=orig; }},t)); }}
  bub.className='bubble'; bub.setAttribute('role','status'); fig.appendChild(bub);
  function go(){{
    n++; var sneeze=Math.random()<(cfg.p||0.3), html;
    fig.classList.remove('sneezing','yawning'); void fig.offsetWidth;
    if(sneeze){{ k++; fig.classList.add('sneezing'); if(cfg.frames) play(); html='<b>'+cfg.sneeze+'</b><small>התעטשויות עד עכשיו: '+k+'/'+n+'</small>'; }}
    else {{ var opts=cfg.quotes.concat(cfg.gestures||[]), q; do {{ q=Math.floor(Math.random()*opts.length); }} while(opts.length>1&&q===last); last=q;
      var o=opts[q];
      if(typeof o==='string'){{ fig.classList.add('yawning'); html='<span>'+o+'</span>'; }}
      else {{ play(o.frames,[350,1300]); html='<span>'+o.text+'</span>'; }} }}
    bub.innerHTML=html; bub.classList.add('on'); clearTimeout(timer); timer=setTimeout(function(){{bub.classList.remove('on'); fig.classList.remove('sneezing','yawning');}},(typeof o==='object'&&!sneeze)?2000:1700);
  }}
  fig.addEventListener('click',function(e){{ e.stopPropagation(); go(); }});
  document.addEventListener('click',function(){{ bub.classList.remove('on'); fig.classList.remove('sneezing','yawning'); }});
  fig.addEventListener('keydown',function(e){{ if(e.key==='Enter'||e.key===' '){{ e.preventDefault(); go(); }} }});
}});
// Media buttons: tell the player which page to return to.
document.querySelectorAll('a[href*="play.html?"]').forEach(function(a){{
  a.addEventListener('click',function(){{ if(a.href.indexOf('&back=')<0) a.href+='&back='+encodeURIComponent(location.href); }});
}});
// TA sign-in: the password is the name of the full version's folder.
document.querySelectorAll('.tlogf').forEach(function(f){{
  f.addEventListener('submit',function(e){{ e.preventDefault();
    var v=f.querySelector('input').value.trim().toLowerCase().replace(/[^a-z0-9_-]/g,''), er=f.querySelector('.terr');
    if(!v) return;
    if(location.protocol==='file:'){{ location.href=v+'/index.html'; return; }}
    fetch(v+'/index.html',{{method:'HEAD',cache:'no-store'}}).then(function(r){{ if(r.ok) location.href=v+'/'; else er.hidden=false; }}).catch(function(){{er.hidden=false}});
  }});
}});
</script>
{track}
</body>
</html>
'''

    # ---------- build ----------
    def build(self):
        pre = f'{self.folder}/' if self.folder else ''
        opened = self.open_weeks()
        open_ns = [w['n'] for w in opened]
        # "This week": the latest open week whose lecture is at most 6 days away; before that, the first open week.
        soon = [w['n'] for w in opened if d(w['lecture']) <= self.today + dt.timedelta(days=6)]
        cur = soon[-1] if soon else (open_ns[0] if open_ns else None)
        self.cur = cur
        course = self.data['course']['title']
        tasks = self.tasks(next((x for x in opened if x['n'] == cur), None))
        for w in opened:
            body = self.menu(w['n'], cur, open_ns) + self.week_article(w, open_ns)
            wt = tasks
            if cur:  # the tasks of the week being viewed
                wt = self.tasks(w, 'future' if w['n'] > cur else 'cur')
            self.files.write(self.page(f'שבוע {wl(w)} · {course}', w['unit'], body, wt, w['n']), f'{pre}week-{w["n"]}.html')
        if cur:
            w = next(x for x in opened if x['n'] == cur)
            body = self.menu(cur, cur, open_ns) + self.week_article(w, open_ns)
            unit = w['unit']
        else:
            body = self.menu(None, None, []) + self.welcome()
            unit = '0'
        self.files.write(self.page(course, unit, body, tasks, cur), f'{pre}index.html')
        ap = self.cfg.get('admin_page')
        if ap:
            self.files.write(self.page(f'{ap["label"]} · {course}', unit, self.admin_page(ap), tasks), f'{pre}{ap["file"]}')
        print(f'{"full" if self.staff else "public"}: {len(opened)} week page(s) in /{self.folder}; current week: {cur}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--slides', help='path to the slides folder (read-only)')
    ap.add_argument('--publish-week', type=int, action='append', help='add every item of this week to "published" in site.json')
    ap.add_argument('--today', help='pretend today is YYYY-MM-DD (to see the site as it will look on that day)')
    a = ap.parse_args()
    cfg = json.loads(CONFIG.read_text(encoding='utf-8'))
    slides = Path(a.slides or os.environ.get('SLIDES_DIR') or cfg.get('slides', ''))
    if not (slides / 'משאבים' / 'מבנה הקורס.json').is_file():
        sys.exit(f'slides folder not found: {slides}')
    data = json.loads((slides / 'משאבים' / 'מבנה הקורס.json').read_text(encoding='utf-8'))
    if a.publish_week:
        pub = list(cfg.get('published', []))
        for w in data['weeks']:
            if w['n'] in a.publish_week:
                pub += [it['code'] for it in w.get('items', []) if it.get('code') not in pub and it.get('code') != 'TO.DO'
                        and not re.match(r'W\d+\.M\d+$', it.get('code', ''))]
        cfg['published'] = pub
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('published now:', ', '.join(pub))
    hide_items, hide_more = set(cfg.get('hide_items', [])), cfg.get('hide_more', {})
    for w in data['weeks']:  # items / extra links the lecturer's file has but that do not exist (site.json hide_items, hide_more)
        w['items'] = [dict(it, more=[m for m in it.get('more', []) if m.get('label') not in hide_more.get(it.get('code'), [])])
                      for it in w.get('items', []) if it.get('code') not in hide_items]
    today = d(a.today) if a.today else None
    files = Files(REPO)
    files.copy(SITE / 'site.css', 'assets/site.css')
    for p in (SITE / 'img').iterdir():
        if p.is_file():
            files.copy(p, f'assets/img/{p.name}')
    staff_dir = cfg.get('staff_dir', 'mylab')
    everything = {it['code'] for w in data['weeks'] if w.get('lecture') for it in w.get('items', [])
                  if it.get('code') != 'TO.DO' and not re.match(r'W\d+\.M\d+$', it.get('code', ''))}
    everything |= {g.get('code') for g in data.get('general', []) if g.get('code')}
    sites = [Site(slides, cfg, data, files, set(cfg.get('published', [])), today=today),
             Site(slides, cfg, data, files, everything, folder=staff_dir, staff=True, today=today)]
    for s in sites:
        s.build()
    if cfg.get('tracking', {}).get('on'):
        files.copy(SITE / 'track.js', 'assets/track.js')
    files.write(PLAYER.replace('<!--TRACK-->', track_tag(cfg, '')), 'play.html')
    files.write(weeks_json(data), 'assets/weeks.json')  # the stats dashboard labels each day with its semester week
    removed = files.prune(['assets', 'decks', 'files', staff_dir], ['week-*.html'])  # play.html is always rewritten
    print(f'files written or updated: {files.changed}; removed: {removed}')
    for rel, a_, b_ in files.squeezed:
        print(f'compressed: {rel}  {a_ / 1e6:.1f}MB -> {b_ / 1e6:.1f}MB')
    for x in sorted({w for s in sites for w in s.warnings}):
        print('warning:', x)
    if cfg.get('tracking', {}).get('on'):  # the statistics script must be on every public page, deck and the player
        pages = [REPO / 'index.html', REPO / 'play.html', *REPO.glob('week-*.html'), *(REPO / 'decks').glob('*.html'),
                 *([REPO / cfg['admin_page']['file']] if cfg.get('admin_page') else [])]
        bare = [p.relative_to(REPO).as_posix() for p in pages if 'assets/track.js' not in p.read_text(encoding='utf-8')]
        if bare:
            print(f'WARNING: statistics script missing in {len(bare)} page(s): {", ".join(bare)}')


if __name__ == '__main__':
    main()
