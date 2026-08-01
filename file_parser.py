"""
file_parser.py — Rich metadata extraction from movie/series filenames & captions.

Handles real-world filenames like:
  Rao.Bahadur.2026.1080p.10bit.DS4K.NF.WEBRip.Hindi-Telugu.DDP5.1.x265.HEVC-Ospreay.mkv
  Chum (2026) 720p WEBRip x264 [Hindi AMZN DDP 2.0 ~ 224Kbps + English AAC 2.0] ESub
  Batman: Caped Crusader (2026) S02 COMBiNED 1080p AMZN WEB-DL x265 HEVC DUAL [Hindi + English]
  Bahubali: the Torchbearer (2026) S01 COMBiNED 720p NF WEB-DL x264 DUAL

Extracts:
  • quality      — 4K / 2160p / 1080p / 720p / 480p / 360p
  • hdr          — 10bit / HDR / HDR10 / Dolby Vision / DS4K
  • codec        — x265 / HEVC / x264 / AV1
  • source       — NF / AMZN / ZEE5 / DS4K / WEBRip / WEB-DL / BluRay / HDTS …
  • audio        — DDP5.1 / DDP2.0 / AAC / DTS / DD+ / Atmos / EAC3
  • languages    — Hindi / Telugu / Tamil / English / Dual / Multi …
  • season       — S01 / Season 1
  • episodes     — E01 / E01-E10 / COMBINED (all episodes in one)
  • subtitle     — ESub / Sub / Hardsub
  • year         — 2026
  • clean_title  — everything else stripped
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional, List

# ── Regex building blocks ────────────────────────────────────────────────────

_YEAR_RE    = re.compile(r'\b((?:19|20)\d{2})\b')
_QUALITY_RE = re.compile(
    r'\b(4K|2160p?|1080p?|720p?|480p?|360p?|240p?)\b', re.I
)
_HDR_RE = re.compile(
    r'\b(10[- ]?bit|12[- ]?bit|HDR10\+?|HDR|Dolby[.\s]?Vision|DV|DS4K|HLG|WCG)\b', re.I
)
_CODEC_RE = re.compile(
    r'\b(x265|x264|x266|H\.?265|H\.?264|HEVC|AVC|AV1|VP9|XVID|DIVX)\b', re.I
)
_SOURCE_RE = re.compile(
    r'\b(WEB[.\s-]?DL|WEBRip|WEB|DS4K|BluRay|BDRip|BRRip|HDTV|HDTS|HDCAM|'
    r'CAMRip|DVDRip|DVDScr|PDVD|HC|PreDVD|HDTC)\b', re.I
)
_PLATFORM_RE = re.compile(
    r'\b(NF|Netflix|AMZN|Amazon|ZEE5|ZEE|JioCinema|JIO|SonyLIV|SONY|'
    r'HOTSTAR|Disney\+?|Hulu|HBO|MAX|APPLE|AppleTV\+?|PEACOCK|PARAMOUNT\+?|'
    r'ULLU|PRIMEPLAY|ALTBALAJI|VOOT|MXPlayer)\b', re.I
)
_AUDIO_RE = re.compile(
    r'\b(DDP?[\s.]?(?:5[\s.]1|7[\s.]1|2[\s.]0|Atmos)|DD\+?[\s.]?(?:5[\s.]1|7[\s.]1|2[\s.]0)?|'
    r'DTS[.\s-]?(?:HD|MA|X|ES)?|EAC3|AC3|AAC[\s.]?(?:5[\s.]1|7[\s.]1|2[\s.]0)?|'
    r'TrueHD[\s.]?(?:Atmos)?|Atmos|FLAC|MP3|OPUS)\b', re.I
)
# Language — spelled out OR abbreviated (Hin, Tel, Tam, Eng, etc.)
_LANG_RE = re.compile(
    r'\b(Hindi|Hin|Telugu|Tel|Tamil|Tam|English|Eng|Kannada|Kan|Malayalam|Mal|'
    r'Bengali|Ben|Marathi|Mar|Punjabi|Pun|Gujarati|Guj|Urdu|Urd|'
    r'Korean|Kor|Japanese|Jpn|Chinese|Chi|Spanish|Spa|French|Fra|German|Ger|'
    r'Arabic|Ara|Russian|Rus|Italian|Ita|Portuguese|Por)\b', re.I
)
# Dual / Multi audio markers
_MULTI_RE = re.compile(r'\b(Dual[\s.]?Audio|Multi[\s.]?Audio|DUAL|MULTI)\b', re.I)

# Season  — S01 / Season 1 / S1
_SEASON_RE = re.compile(
    r'\b(?:S|Season\s*)0*(\d{1,2})\b', re.I
)
# Episode range  — E01 / E01-E13 / E01E13 / Ep01
_EP_RANGE_RE = re.compile(
    r'\b(?:E|Ep|Episode\s*)0*(\d{1,3})(?:[.\s-]*(?:to|[-–])?\s*(?:E|Ep)?0*(\d{1,3}))?\b',
    re.I
)
# COMBINED / COMPLETE  → all episodes packed in one file
_COMBINED_RE = re.compile(
    r'\b(COMBINED|COMPLETE|FULL\s*SEASON|ALL\s*EPISODES?)\b', re.I
)
# Subtitles
_ESUB_RE = re.compile(r'\b(ESub|E\.?Sub|Hardsub|Hard\.?Sub|Sub(?:bed)?)\b', re.I)

# Normalise language abbreviations → full name
_LANG_MAP = {
    'hin': 'Hindi',   'tel': 'Telugu',   'tam': 'Tamil',
    'eng': 'English', 'kan': 'Kannada',  'mal': 'Malayalam',
    'ben': 'Bengali', 'mar': 'Marathi',  'pun': 'Punjabi',
    'guj': 'Gujarati','urd': 'Urdu',     'kor': 'Korean',
    'jpn': 'Japanese','chi': 'Chinese',  'spa': 'Spanish',
    'fra': 'French',  'ger': 'German',   'ara': 'Arabic',
    'rus': 'Russian', 'ita': 'Italian',  'por': 'Portuguese',
}

# Tokens to strip when cleaning the title
_JUNK_RE = re.compile(
    r'\b(?:4K|2160p?|1080p?|720p?|480p?|360p?|240p?|'
    r'10[- ]?bit|12[- ]?bit|HDR10\+?|HDR|Dolby[.\s]?Vision|DV|DS4K|HLG|WCG|'
    r'x265|x264|x266|H\.?265|H\.?264|HEVC|AVC|AV1|XVID|DIVX|'
    r'WEB[.\s-]?DL|WEBRip|WEB|BluRay|BDRip|BRRip|HDTV|HDTS|HDCAM|CAMRip|DVDRip|DVDScr|'
    r'NF|Netflix|AMZN|Amazon|ZEE5?|JioCinema|JIO|SonyLIV|SONY|HOTSTAR|Disney\+?|Hulu|HBO|MAX|'
    r'DDP?[\s.]?(?:5\.1|7\.1|2\.0|Atmos)?|DD\+?|DTS[\s.\-]?(?:HD|MA|X|ES)?|EAC3|AC3|'
    r'AAC[\s.]?(?:5\.1|7\.1|2\.0)?|TrueHD|Atmos|FLAC|MP3|OPUS|'
    r'ESub|E\.?Sub|Hardsub|Sub(?:bed)?|'
    r'COMBINED|COMPLETE|DUAL|MULTI|'
    r'Ospreay|YTS|YIFY|RARBG|EFX|LSSJBroly|Immortal|'
    r'\d{3,4}Kbps|kbps)\b',
    re.I
)


# ── Dataclass ────────────────────────────────────────────────────────────────

@dataclass
class FileMeta:
    clean_title: str            = ""
    year:        Optional[str]  = None
    quality:     Optional[str]  = None        # "1080p"
    hdr:         Optional[str]  = None        # "10bit", "HDR10"
    codec:       Optional[str]  = None        # "x265 HEVC"
    source:      Optional[str]  = None        # "WEB-DL"
    platform:    Optional[str]  = None        # "NF", "AMZN"
    audio:       List[str]      = field(default_factory=list)
    languages:   List[str]      = field(default_factory=list)
    is_multi:    bool           = False
    season:      Optional[int]  = None        # 1
    ep_start:    Optional[int]  = None        # 1
    ep_end:      Optional[int]  = None        # 13  (None if single episode)
    is_combined: bool           = False       # COMBINED / all eps in one file
    has_esub:    bool           = False

    # ── Derived display helpers ──────────────────────────────────────────────

    def episode_str(self) -> str:
        """Human-readable episode tag: E01, E01-E13, COMBINED, etc."""
        if self.is_combined:
            if self.ep_start and self.ep_end:
                return f"E{self.ep_start:02d}-E{self.ep_end:02d} [COMBINED]"
            return "COMBINED"
        if self.ep_start is None:
            return ""
        if self.ep_end and self.ep_end != self.ep_start:
            return f"E{self.ep_start:02d}-E{self.ep_end:02d}"
        return f"E{self.ep_start:02d}"

    def season_str(self) -> str:
        return f"S{self.season:02d}" if self.season else ""

    def series_tag(self) -> str:
        """e.g.  S02 E01-E05 [COMBINED]  or  S01 E03"""
        parts = [p for p in [self.season_str(), self.episode_str()] if p]
        return " ".join(parts)

    def lang_str(self) -> str:
        if self.is_multi:
            return "Multi"
        if not self.languages:
            return ""
        return " + ".join(self.languages[:3])

    def badge(self) -> str:
        """
        Compact one-line badge for button labels / captions.
        e.g.  1080p | NF WEB-DL | Hindi+Telugu | S02 COMBINED | 10bit x265
        """
        parts = []
        if self.quality:
            parts.append(self.quality)
        plat = " ".join(filter(None, [self.platform, self.source]))
        if plat:
            parts.append(plat)
        lang = self.lang_str()
        if lang:
            parts.append(lang)
        st = self.series_tag()
        if st:
            parts.append(st)
        extras = " ".join(filter(None, [self.hdr, self.codec]))
        if extras:
            parts.append(extras)
        return " | ".join(parts)


# ── Main parser ──────────────────────────────────────────────────────────────

def parse_file(text: str) -> FileMeta:
    """
    Parse a filename or caption and return a FileMeta dataclass.

    Accepts both dotted (Rao.Bahadur.2026.1080p...) and spaced
    (Chum (2026) 720p WEBRip...) formats, and mixed.
    """
    meta = FileMeta()

    # Normalise separators for easier matching, keep original for title extraction
    normalised = re.sub(r'[\._]+', ' ', text)

    # ── Year ──────────────────────────────────────────────────────────────────
    ym = _YEAR_RE.search(normalised)
    if ym:
        meta.year = ym.group(1)

    # ── Quality ───────────────────────────────────────────────────────────────
    qm = _QUALITY_RE.search(normalised)
    if qm:
        q = qm.group(1).upper()
        # normalise DS4K → 4K
        meta.quality = "4K" if q in ("4K", "2160P", "2160") else q.replace("P", "p") if q.endswith("P") else q

    # ── HDR / bit-depth ───────────────────────────────────────────────────────
    hm = _HDR_RE.search(normalised)
    if hm:
        meta.hdr = hm.group(1)

    # ── Codec ─────────────────────────────────────────────────────────────────
    codecs = list(dict.fromkeys(m.group(1) for m in _CODEC_RE.finditer(normalised)))
    if codecs:
        # prefer x265/x264 over HEVC/AVC as they're more descriptive
        ordered = sorted(codecs, key=lambda c: (0 if re.match(r'x2\d\d', c, re.I) else 1))
        meta.codec = " ".join(ordered[:2])

    # ── Source ────────────────────────────────────────────────────────────────
    sm = _SOURCE_RE.search(normalised)
    if sm:
        src = sm.group(1)
        # normalise variants → canonical forms
        src_up = src.upper()
        if re.match(r'WEB[\s.]?DL', src, re.I):
            meta.source = 'WEB-DL'
        elif re.match(r'WEBRIP', src, re.I):
            meta.source = 'WEBRip'
        else:
            meta.source = src

    # ── Platform ──────────────────────────────────────────────────────────────
    pm = _PLATFORM_RE.search(normalised)
    if pm:
        p = pm.group(1).upper()
        _plat_map = {
            'NETFLIX': 'NF', 'AMAZON': 'AMZN', 'ZEE': 'ZEE5',
            'JIOCINEMAJIO': 'JioCinema', 'SONYLIV': 'SonyLIV',
        }
        meta.platform = _plat_map.get(p, p)

    # ── Audio ──────────────────────────────────────────────────────────────────
    meta.audio = list(dict.fromkeys(
        m.group(1) for m in _AUDIO_RE.finditer(normalised)
    ))

    # ── Languages ────────────────────────────────────────────────────────────
    if _MULTI_RE.search(normalised):
        meta.is_multi = True

    raw_langs = [m.group(1) for m in _LANG_RE.finditer(normalised)]
    seen: set = set()
    cleaned_langs: List[str] = []
    for l in raw_langs:
        norm = _LANG_MAP.get(l.lower(), l.title())
        if norm.lower() not in seen:
            seen.add(norm.lower())
            cleaned_langs.append(norm)
    meta.languages = cleaned_langs

    # ── Season ────────────────────────────────────────────────────────────────
    season_m = _SEASON_RE.search(normalised)
    if season_m:
        meta.season = int(season_m.group(1))

    # ── Episodes ──────────────────────────────────────────────────────────────
    if _COMBINED_RE.search(normalised):
        meta.is_combined = True

    ep_matches = list(_EP_RANGE_RE.finditer(normalised))
    if ep_matches:
        first = ep_matches[0]
        meta.ep_start = int(first.group(1))
        if first.group(2):
            meta.ep_end = int(first.group(2))
        elif len(ep_matches) > 1:
            # multiple E tokens — take last as ep_end
            meta.ep_end = int(ep_matches[-1].group(1))
        else:
            meta.ep_end = meta.ep_start

    # ── Subtitles ─────────────────────────────────────────────────────────────
    meta.has_esub = bool(_ESUB_RE.search(normalised))

    # ── Clean title ───────────────────────────────────────────────────────────
    meta.clean_title = _build_clean_title(normalised, meta)

    return meta


def _build_clean_title(normalised: str, meta: FileMeta) -> str:
    """Strip everything after (and including) the year or the first
    technical token, leaving just the movie / series name."""
    s = normalised

    # Cut at year
    if meta.year:
        idx = s.find(meta.year)
        if idx > 0:
            s = s[:idx]

    # Cut at first quality/source/codec/platform token if no year cut
    if meta.year is None:
        cut = _JUNK_RE.search(s)
        if cut:
            s = s[:cut.start()]

    # Cut at season marker (e.g. " S02 ")
    if meta.season:
        season_pat = re.compile(r'\bS0*' + str(meta.season) + r'\b', re.I)
        sm = season_pat.search(s)
        if sm:
            s = s[:sm.start()]

    # Strip leftover brackets, punctuation, short noise tokens
    s = re.sub(r'[\[\](){}~^]', ' ', s)
    s = re.sub(r'\s*[-–:]\s*$', '', s)      # trailing dash/colon
    s = re.sub(r'\s{2,}', ' ', s)
    s = s.strip(' .-_')

    # Capitalise words
    return ' '.join(w.capitalize() for w in s.split()) if s else ""
