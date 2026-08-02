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
_LANG_RE = re.compile(
    r'\b(Hindi|Hin|Telugu|Tel|Tamil|Tam|English|Eng|Kannada|Kan|Malayalam|Mal|'
    r'Bengali|Ben|Marathi|Mar|Punjabi|Pun|Gujarati|Guj|Urdu|Urd|'
    r'Korean|Kor|Japanese|Jpn|Chinese|Chi|Spanish|Spa|French|Fra|German|Ger|'
    r'Arabic|Ara|Russian|Rus|Italian|Ita|Portuguese|Por)\b', re.I
)
_MULTI_RE = re.compile(r'\b(Dual[\s.]?Audio|Multi[\s.]?Audio|DUAL|MULTI)\b', re.I)

# Season: S01 / Season 1 / S1  — must be followed by non-digit or end
_SEASON_RE = re.compile(
    r'\b(?:S|Season\s*)0*(\d{1,2})(?!\d)', re.I
)
# Episode: E01 / e10 / Ep01 — also catches SxxExx glued together
# Matches single: E10  or range: E01-E13 / E01E13 / E01 to E13
_EP_SINGLE_RE = re.compile(
    r'(?:^|[\s.\-_])E0*(\d{1,3})(?!\d)', re.I
)
_EP_RANGE_RE = re.compile(
    r'E0*(\d{1,3})(?:[.\s_-]*(?:to|[-–])\s*E?0*(\d{1,3})|\s*E0*(\d{1,3}))',
    re.I
)
# Glued SxxExx pattern e.g. S06E10 or S06e10
_SXEX_RE = re.compile(
    r'\bS0*(\d{1,2})E0*(\d{1,3})(?:[.\s_-]*(?:E0*(\d{1,3})|to\s*E?0*(\d{1,3})))?\b',
    re.I
)
_COMBINED_RE = re.compile(
    r'\b(COMBINED|COMPLETE|FULL[\s.]?SEASON|ALL[\s.]?EPISODES?)\b', re.I
)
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
        """Human-readable: Episode 10, Episode 1-13, Combined (E01-E13)"""
        if self.is_combined:
            if self.ep_start and self.ep_end and self.ep_end != self.ep_start:
                return f"Combined (E{self.ep_start:02d}-E{self.ep_end:02d})"
            return "Combined"
        if self.ep_start is None:
            return ""
        if self.ep_end and self.ep_end != self.ep_start:
            return f"Episode {self.ep_start}-{self.ep_end}"
        return f"Episode {self.ep_start}"

    def season_str(self) -> str:
        return f"Season {self.season}" if self.season else ""

    def lang_str(self) -> str:
        if self.is_multi:
            return "Multi"
        if not self.languages:
            return ""
        return " + ".join(self.languages[:3])

    def badge(self) -> str:
        """
        Format: Name | Season X | Episode Y | 720p | NF WEB-DL | Hindi+Telugu | 10bit x265
        (Name excluded here — added by caller)
        """
        parts = []
        if self.season_str():
            parts.append(self.season_str())
        ep = self.episode_str()
        if ep:
            parts.append(ep)
        if self.quality:
            parts.append(self.quality)
        plat_src = " ".join(filter(None, [self.platform, self.source]))
        if plat_src:
            parts.append(plat_src)
        lang = self.lang_str()
        if lang:
            parts.append(lang)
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

    # ── Season + Episode (handle glued S06E10 first) ─────────────────────────
    sxex = _SXEX_RE.search(normalised)
    if sxex:
        meta.season   = int(sxex.group(1))
        meta.ep_start = int(sxex.group(2))
        # range end can be group 3 or 4
        end = sxex.group(3) or sxex.group(4)
        meta.ep_end   = int(end) if end else meta.ep_start
    else:
        season_m = _SEASON_RE.search(normalised)
        if season_m:
            meta.season = int(season_m.group(1))

        ep_matches = list(_EP_RANGE_RE.finditer(normalised))
        if not ep_matches:
            ep_matches = list(_EP_SINGLE_RE.finditer(normalised))
            if ep_matches:
                meta.ep_start = int(ep_matches[0].group(1))
                meta.ep_end   = int(ep_matches[-1].group(1)) if len(ep_matches) > 1 else meta.ep_start
        else:
            first = ep_matches[0]
            meta.ep_start = int(first.group(1))
            end = first.group(2) or first.group(3)
            meta.ep_end   = int(end) if end else meta.ep_start

    # ── COMBINED ──────────────────────────────────────────────────────────────
    if _COMBINED_RE.search(normalised):
        meta.is_combined = True

    # ── Subtitles ─────────────────────────────────────────────────────────────
    meta.has_esub = bool(_ESUB_RE.search(normalised))

    # ── Clean title ───────────────────────────────────────────────────────────
    meta.clean_title = _build_clean_title(normalised, meta)

    return meta


def _build_clean_title(normalised: str, meta: FileMeta) -> str:
    """
    Strip everything from the first technical token onward, leaving the title.
    Priority cut points: year → SxxExx → season marker → first junk token.
    """
    s = normalised

    # 1. Cut at year (most reliable boundary)
    if meta.year:
        idx = s.lower().find(meta.year)
        if idx > 2:
            s = s[:idx]

    # 2. Cut at glued SxxExx  (e.g.  "Cobra Kai S06E10 ...")
    sxex_m = _SXEX_RE.search(s)
    if sxex_m and sxex_m.start() > 0:
        s = s[:sxex_m.start()]

    # 3. Cut at standalone season marker  "S01" / "Season 1"
    elif meta.season:
        season_pat = re.compile(
            r'(?:^|[\s.\-_(])(?:S|Season\s*)0*' + str(meta.season) + r'(?!\d)',
            re.I
        )
        sm = season_pat.search(s)
        if sm and sm.start() > 0:
            s = s[:sm.start()]

    # 4. Cut at the first technical junk token (quality/source/platform/codec)
    junk_m = _JUNK_RE.search(s)
    if junk_m and junk_m.start() > 0:
        s = s[:junk_m.start()]

    # Clean up brackets, punctuation, trailing noise
    s = re.sub(r'[\[\](){}~^]', ' ', s)
    s = re.sub(r'\s*[-–:]\s*$', '', s)
    s = re.sub(r'\s{2,}', ' ', s)
    s = s.strip(' .-_')

    # Title-case
    return ' '.join(w.capitalize() for w in s.split()) if s else ""
