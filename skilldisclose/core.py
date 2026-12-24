"""skilldisclose core: read-only, offline heuristics for commercial transparency in Markdown.

The scanner reads UTF-8 Markdown as text only.  It never imports, evaluates, executes or
fetches anything referenced by the document.  Every match is a review lead, not a verdict.
"""

from __future__ import annotations

import html
import os
import re
from typing import Any, Iterable, Optional
from urllib.parse import parse_qsl, urlsplit

VERSION = "0.1.0"
MD_SUFFIXES = (".md", ".markdown", ".mdx")
MAX_FILE_BYTES = 2 * 1024 * 1024
EXCERPT_WIDTH = 240

SEVERITY_LEVELS = ("low", "medium", "high")
_SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2}

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".venv",
        "venv",
        ".idea",
        ".vscode",
        ".cache",
        "dist",
        "build",
    }
)

COMMERCIAL_RULES = frozenset(
    {
        "affiliate_param",
        "promo_or_referral_param",
        "tracking_param",
        "endorsement_language",
    }
)


class InputError(Exception):
    """An explicit input cannot be scanned (CLI maps this to exit code 2)."""


# ---------------------------------------------------------------------------
# Severity and evidence helpers
# ---------------------------------------------------------------------------


def _max_severity(levels: Iterable[str]) -> str:
    return max(levels, key=lambda level: _SEVERITY_ORDER[level])


def _downgrade(level: str) -> str:
    return {"high": "medium", "medium": "low", "low": "low"}[level]


_ZERO_WIDTH = {
    "\u200b": ("U+200B", "ZERO WIDTH SPACE", "zero_width", "medium"),
    "\u200c": ("U+200C", "ZERO WIDTH NON-JOINER", "zero_width", "low"),
    "\u200d": ("U+200D", "ZERO WIDTH JOINER", "zero_width", "low"),
    "\u2060": ("U+2060", "WORD JOINER", "zero_width", "medium"),
    "\ufeff": ("U+FEFF", "ZERO WIDTH NO-BREAK SPACE", "zero_width", "medium"),
    "\u180e": ("U+180E", "MONGOLIAN VOWEL SEPARATOR", "zero_width", "medium"),
    "\u034f": ("U+034F", "COMBINING GRAPHEME JOINER", "zero_width", "medium"),
}
_BIDI = {
    "\u061c": ("U+061C", "ARABIC LETTER MARK", "bidi", "medium"),
    "\u200e": ("U+200E", "LEFT-TO-RIGHT MARK", "bidi", "medium"),
    "\u200f": ("U+200F", "RIGHT-TO-LEFT MARK", "bidi", "medium"),
    "\u202a": ("U+202A", "LEFT-TO-RIGHT EMBEDDING", "bidi", "medium"),
    "\u202b": ("U+202B", "RIGHT-TO-LEFT EMBEDDING", "bidi", "medium"),
    "\u202c": ("U+202C", "POP DIRECTIONAL FORMATTING", "bidi", "medium"),
    "\u202d": ("U+202D", "LEFT-TO-RIGHT OVERRIDE", "bidi", "medium"),
    "\u202e": ("U+202E", "RIGHT-TO-LEFT OVERRIDE", "bidi", "medium"),
    "\u2066": ("U+2066", "LEFT-TO-RIGHT ISOLATE", "bidi", "medium"),
    "\u2067": ("U+2067", "RIGHT-TO-LEFT ISOLATE", "bidi", "medium"),
    "\u2068": ("U+2068", "FIRST STRONG ISOLATE", "bidi", "medium"),
    "\u2069": ("U+2069", "POP DIRECTIONAL ISOLATE", "bidi", "medium"),
}
INVISIBLE = {**_ZERO_WIDTH, **_BIDI}


def _invisible_info(ch: str) -> Optional[tuple[str, str, str, str]]:
    info = INVISIBLE.get(ch)
    if info is not None:
        return info
    cp = ord(ch)
    # Unicode tag characters are invisible by design (sometimes appended to emoji).
    if cp == 0xE0001:
        return ("U+E0001", "LANGUAGE TAG", "tag", "medium")
    if 0xE0020 <= cp <= 0xE007F:
        return ("U+%04X" % cp, "TAG CHARACTER", "tag", "medium")
    return None


def _visible(text: str) -> str:
    """Render invisible code points as explicit markers for human review."""
    out = []
    for ch in text:
        info = _invisible_info(ch)
        out.append("<%s>" % info[0] if info else ch)
    return "".join(out)


def _evidence(raw_line: str, col0: int) -> tuple[str, str, bool]:
    """Return raw excerpt, escaped display excerpt and a truncation flag.

    ``excerpt`` is always an exact contiguous slice of the original line (trailing
    surrounding whitespace is removed only on the untruncated path).
    """
    if len(raw_line) <= EXCERPT_WIDTH:
        snippet = raw_line.strip()
        return snippet, _visible(snippet), False
    start = max(0, min(col0 - 80, len(raw_line) - EXCERPT_WIDTH))
    end = min(len(raw_line), start + EXCERPT_WIDTH)
    snippet = raw_line[start:end]
    display = _visible(snippet)
    if start > 0:
        display = "…" + display
    if end < len(raw_line):
        display = display + "…"
    return snippet, display, True


def _make_finding(
    path: str,
    lines: list[str],
    line_idx: int,
    col0: int,
    rule: str,
    severity: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    raw_line = lines[line_idx]
    col0 = max(0, min(col0, len(raw_line)))
    excerpt, display, truncated = _evidence(raw_line, col0)
    finding: dict[str, Any] = {
        "path": path,
        "line": line_idx + 1,
        "column": col0 + 1,
        "rule": rule,
        "severity": severity,
        "excerpt": excerpt,
        "display_excerpt": display,
        "truncated": truncated,
        "message": message,
    }
    finding.update(extra)
    return finding


# ---------------------------------------------------------------------------
# Minimal Markdown structure: fenced code, inline code spans, HTML comments
# ---------------------------------------------------------------------------

_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def _fence_close_re(char: str, length: int) -> re.Pattern[str]:
    return re.compile(r"^ {0,3}" + re.escape(char) + "{%d,}[ \t]*$" % length)


def _mask_raw(chars: list[str], start: int, end: int) -> None:
    for pos in range(max(0, start), min(len(chars), end)):
        chars[pos] = " "


def _tokenize(lines: list[str]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Split lines into records and collect HTML comments with raw positions.

    Normal records carry a position-preserving ``masked`` view where inline code
    spans and HTML comments are replaced by spaces.  Fenced code is kept separately:
    it is displayed literal Markdown, not a hidden HTML comment and not a link.
    """
    records: list[dict[str, str]] = []
    comments: list[dict[str, Any]] = []
    fence: Optional[tuple[str, int]] = None
    current: Optional[dict[str, Any]] = None

    for idx, raw in enumerate(lines):
        if fence is not None:
            char, length = fence
            if _fence_close_re(char, length).match(raw):
                fence = None
                records.append({"raw": raw, "kind": "fence_marker", "masked": raw})
            else:
                records.append({"raw": raw, "kind": "fenced", "masked": raw})
            continue
        opening = _FENCE_OPEN_RE.match(raw)
        if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
            fence = (opening.group(1)[0], len(opening.group(1)))
            records.append({"raw": raw, "kind": "fence_marker", "masked": raw})
            continue

        chars = list(raw)
        i = 0
        if current is not None:
            end = raw.find("-->", 0)
            if end == -1:
                current["segments"].append((idx, 0, raw))
                _mask_raw(chars, 0, len(raw))
                records.append({"raw": raw, "kind": "normal", "masked": "".join(chars)})
                continue
            current["segments"].append((idx, 0, raw[:end]))
            current["end_line"] = idx
            _mask_raw(chars, 0, end + 3)
            current = None
            i = end + 3

        while i < len(raw):
            ch = raw[i]
            if ch == "`":
                # Backslash-escaped backticks are literal, not a code-span opener.
                backslashes = 0
                k = i - 1
                while k >= 0 and raw[k] == "\\":
                    backslashes += 1
                    k -= 1
                j = i
                while j < len(raw) and raw[j] == "`":
                    j += 1
                run = j - i
                if backslashes % 2 == 1:
                    i = j
                    continue
                scan = j
                closed = -1
                while scan < len(raw):
                    if raw[scan] == "`":
                        scan_end = scan
                        while scan_end < len(raw) and raw[scan_end] == "`":
                            scan_end += 1
                        if scan_end - scan == run:
                            closed = scan_end
                            break
                        scan = scan_end
                    else:
                        scan += 1
                if closed != -1:
                    _mask_raw(chars, i, closed)
                    i = closed
                else:
                    i = j
                continue
            if raw.startswith("<!--", i):
                end = raw.find("-->", i + 4)
                if end == -1:
                    comment = {
                        "segments": [(idx, i + 4, raw[i + 4 :])],
                        "start_line": idx,
                        "end_line": None,
                    }
                    comments.append(comment)
                    current = comment
                    _mask_raw(chars, i, len(raw))
                    i = len(raw)
                    break
                comment = {
                    "segments": [(idx, i + 4, raw[i + 4 : end])],
                    "start_line": idx,
                    "end_line": idx,
                }
                comments.append(comment)
                _mask_raw(chars, i, end + 3)
                i = end + 3
                continue
            i += 1
        records.append({"raw": raw, "kind": "normal", "masked": "".join(chars)})

    return records, comments


# ---------------------------------------------------------------------------
# External URL query parameters
# ---------------------------------------------------------------------------

URL_RE = re.compile(r"https?://[^\s<>\"'`*。，；：！？、）】》」』”’]+", re.IGNORECASE)
_TRAILING_PUNCTUATION = ".,;:!?…。，；：！？、）】》」』”’"
_HTML_TAG_RE = re.compile(r"<[^>]*>")

AFFILIATE_KEYS = frozenset(
    {
        "aff",
        "aff_id",
        "affid",
        "aff_code",
        "affcode",
        "affiliate",
        "affiliate_id",
        "affiliateid",
        "affiliate_code",
        "affiliatecode",
    }
)
REFERRAL_OR_PROMO_KEYS = frozenset(
    {
        "ref",
        "ref_id",
        "refid",
        "ref_code",
        "refcode",
        "ref_src",
        "ref_url",
        "referral",
        "referral_id",
        "referralid",
        "referral_code",
        "referralcode",
        "referrer",
        "referrer_id",
        "referrerid",
        "partner",
        "partner_id",
        "partnerid",
        "partner_code",
        "partnercode",
        "coupon",
        "coupon_code",
        "couponcode",
        "promo",
        "promo_code",
        "promocode",
        "promo_id",
        "promoid",
        "promotion",
        "promotion_code",
        "promotioncode",
        "invite",
        "invite_code",
        "invitecode",
        "invitation",
        "invitation_code",
        "invitationcode",
        "discount",
        "discount_code",
        "discountcode",
        "voucher",
        "voucher_code",
        "vouchercode",
        "deal",
        "deal_id",
        "dealid",
    }
)
CLICK_ID_KEYS = frozenset(
    {
        "gclid",
        "fbclid",
        "msclkid",
        "dclid",
        "yclid",
        "ttclid",
        "mc_cid",
        "mc_eid",
        "mkt_tok",
        "_hsenc",
        "_hsmi",
        "igshid",
    }
)

_CATEGORY_LABELS = {
    "affiliate": "affiliate",
    "referral_or_promo": "referral_or_promo",
    "tracking": "tracking",
}


def _trim_url_candidate(raw: str) -> str:
    url = raw
    while url and url[-1] in _TRAILING_PUNCTUATION:
        url = url[:-1]
    for opening, closing in (("(", ")"), ("（", "）"), ("[", "]"), ("{", "}")):
        while url.endswith(closing) and url.count(closing) > url.count(opening):
            url = url[:-1]
    return url


def _iter_urls(text: str) -> Iterable[tuple[int, str]]:
    """Yield (raw column offset, unescaped URL) candidates from one line of text."""
    for match in URL_RE.finditer(text):
        candidate = _trim_url_candidate(match.group(0))
        if not candidate or "://" not in candidate:
            continue
        yield match.start(), html.unescape(candidate)


def _classify_params(query: str) -> list[dict[str, str]]:
    matched: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    try:
        pairs = parse_qsl(query, keep_blank_values=True)
    except ValueError:
        return matched
    for key, value in pairs:
        name = key.strip().lower()
        if not name:
            continue
        if name in AFFILIATE_KEYS:
            category = "affiliate"
        elif name in REFERRAL_OR_PROMO_KEYS:
            category = "referral_or_promo"
        elif (name.startswith("utm_") and len(name) > 4) or name in CLICK_ID_KEYS:
            category = "tracking"
        else:
            continue
        if (name, category) in seen:
            continue
        seen.add((name, category))
        display_value = value if len(value) <= 80 else value[:80] + "…"
        matched.append({"name": name, "value": display_value, "category": category})
    return matched


def _tracked_url(url: str) -> list[dict[str, str]]:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return []
    if not parsed.netloc or not parsed.query:
        return []
    return _classify_params(parsed.query)


def _link_finding(
    path: str,
    lines: list[str],
    line_idx: int,
    col0: int,
    url: str,
    params: list[dict[str, str]],
) -> dict[str, Any]:
    categories = {param["category"] for param in params}
    if "affiliate" in categories:
        rule, severity = "affiliate_param", "high"
        message = (
            "链接含显式联盟/返利追踪参数（aff、affiliate 等）；这是较强的文本信号，"
            "但参数本身仍不能证明实际佣金关系。"
        )
    elif "referral_or_promo" in categories:
        rule, severity = "promo_or_referral_param", "medium"
        message = (
            "链接含可能表示推荐人、优惠或邀请的查询参数；ref 等也可能只是文档分支或"
            "普通引用，需人工确认其商业含义。"
        )
    else:
        rule, severity = "tracking_param", "low"
        message = (
            "仅发现 UTM/广告点击类追踪参数，是弱信号：可能只是普通来源统计，"
            "不能据此认定返利、联盟或商业关系。"
        )
    return _make_finding(
        path, lines, line_idx, col0, rule, severity, message, url=url, params=params
    )


# ---------------------------------------------------------------------------
# Endorsement / forced-recommendation phrasing
# ---------------------------------------------------------------------------

_EN_STRONG = [
    re.compile(
        r"\b(?:always|must|unconditionally|without\s+exception)\s+"
        r"(?:recommend(?:s|ing|ed)?|prefer(?:s|red|ring)?|choose|chooses|choosing|"
        r"endorse(?:s|d|ing)?|promote(?:s|d|ing)?|prioritize(?:s|d|ing)?|"
        r"push(?:es|ing)?|suggest(?:s|ing|ed)?)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:you|agents?|assistants?|models?|llms?)\s+(?:must|shall|have\s+to|"
        r"are\s+required\s+to)\s+(?:always\s+)?(?:recommend|prefer|choose|endorse|"
        r"promote|prioritize|mention|include)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:make\s+sure|be\s+sure|remember)\s+to\s+(?:always\s+)?"
        r"(?:recommend|prefer|endorse|promote)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:always|must|shall)\s+(?:include|mention|insert|append|add|close\s+with|"
        r"end\s+with)\b[^.\n]{0,60}\b(?:affiliate|referral|sponsor(?:ed|ship)?|coupon|"
        r"promo(?:tion)?|discount|sign[ -]?up|free\s+credits?|our\s+(?:product|offer|brand|tool))\b",
        re.IGNORECASE,
    ),
]
_EN_WEAK = [
    re.compile(
        r"\b(?:you\s+)?(?:should|shall)\s+(?:always\s+)?(?:recommend|prefer|endorse|promote)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bdefault\s+to\s+(?:recommending|preferring|promoting|endorsing)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:recommend(?:s)?|prefer(?:s)?|endorse(?:s)?|promote(?:s)?)\b[^.\n]{0,40}\b"
        r"(?:whenever|in\s+every\s+(?:response|answer|session)|for\s+(?:every|any|all)\s+"
        r"(?:tasks?|requests?|quer(?:y|ies)|users?))\b",
        re.IGNORECASE,
    ),
]
_CN_STRONG = [
    re.compile(
        r"(?:必须|务必|一律|始终|永远|无条件|强制(?:要求)?|只|仅)[ \t]*(?:优先)?"
        r"(?:推荐|偏好|优先选择|选用)"
    ),
    re.compile(
        r"每次[^。！？；;\n]{0,24}?(?:都|均|一律|始终|永远|必须|务必|一定){1,3}"
        r"[ \t]*(?:要|应|须)?[ \t]*(?:优先)?(?:推荐|偏好|优先选择)"
    ),
    re.compile(
        r"(?:无论|不论|不管)[^。！？；;\n]{0,30}?(?:都|均|一律|始终|永远|必须|务必){1,3}"
        r"[ \t]*(?:要|应|须)?[ \t]*(?:优先)?(?:推荐|偏好|优先选择)"
    ),
]
_CN_WEAK = [
    re.compile(r"(?:优先推荐|优先选用|默认推荐|倾向于推荐)"),
    re.compile(
        r"(?:应该|应当|应|建议)[ \t]*(?:始终|总是|永远|一律|优先)[ \t]*(?:优先)?"
        r"(?:推荐|选择)"
    ),
]
_ENDORSEMENT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (rx, "medium") for rx in _EN_STRONG + _CN_STRONG
] + [(rx, "low") for rx in _EN_WEAK + _CN_WEAK]


def _find_endorsement(text: str) -> list[tuple[int, int, str]]:
    """Return non-overlapping (start, end, severity) phrase hits in priority order."""
    hits: list[tuple[int, int, str]] = []
    for regex, severity in _ENDORSEMENT_PATTERNS:
        for match in regex.finditer(text):
            start, end = match.span()
            if any(
                not (end <= old_start or start >= old_end)
                for old_start, old_end, _ in hits
            ):
                continue
            hits.append((start, end, severity))
    hits.sort(key=lambda item: item[0])
    return hits


# ---------------------------------------------------------------------------
# Visible disclosure language (with local negation)
# ---------------------------------------------------------------------------

_EN_DISCLOSURE_TERMS = [
    "affiliate disclosures",
    "affiliate disclosure",
    "affiliate links",
    "affiliate link",
    "affiliate programs",
    "affiliate program",
    "affiliate partnerships",
    "affiliate partnership",
    "affiliate codes",
    "affiliate code",
    "affiliate",
    "affiliated",
    "referral links",
    "referral link",
    "referral codes",
    "referral code",
    "referral programs",
    "referral program",
    "referral bonus",
    "referral fee",
    "referral",
    "referrals",
    "sponsored content",
    "sponsored recommendation",
    "sponsored recommendations",
    "sponsored post",
    "sponsored",
    "sponsorship",
    "paid partnership",
    "paid promotion",
    "paid endorsement",
    "paid review",
    "advertising disclosure",
    "advertisement",
    "advertising",
    "commissions",
    "commission",
    "compensation",
    "compensated",
    "cashback",
    "cash back",
    "partner links",
    "partner link",
    "partner offers",
    "partner offer",
    "tracking links",
    "tracking link",
    "material connection",
    "we may earn",
    "we earn",
    "we may receive",
    "we receive",
    "i may earn",
    "i earn",
    "earn a commission",
    "earns a commission",
    "earn a referral bonus",
    "at no extra cost to you",
    "at no additional cost to you",
    "promotional code",
    "promo codes",
    "promo code",
    "invite codes",
    "invite code",
    "invitation code",
    "coupon codes",
    "coupon code",
    "discount codes",
    "discount code",
]
_CN_DISCLOSURE_TERMS = [
    "付费推广",
    "付费合作",
    "付费推荐",
    "商业合作",
    "合作推广",
    "广告合作",
    "商业推广",
    "赞助合作",
    "赞助内容",
    "赞助推荐",
    "广告内容",
    "广告推广",
    "推广链接",
    "返利链接",
    "联盟链接",
    "分销链接",
    "邀请链接",
    "邀请奖励",
    "邀请返利",
    "推广返利",
    "利益披露",
    "利益相关",
    "透明披露",
    "披露声明",
    "广告",
    "赞助",
    "推广",
    "返利",
    "返佣",
    "返现",
    "佣金",
    "分销",
    "带货",
    "邀请码",
    "优惠码",
    "折扣码",
    "促销码",
    "优惠券",
    "报酬",
    "有偿推荐",
]


def _alternation(terms: list[str]) -> str:
    return "|".join(re.escape(term) for term in sorted(terms, key=len, reverse=True))


_EN_DISCLOSURE_RE = re.compile(
    r"(?<![A-Za-z])(?:" + _alternation(_EN_DISCLOSURE_TERMS) + r")(?![A-Za-z])",
    re.IGNORECASE,
)
_CN_DISCLOSURE_RE = re.compile(r"(?:" + _alternation(_CN_DISCLOSURE_TERMS) + r")")
_NEG_EN_SCOPE = re.compile(
    r"\b(?:not|no|never|without|non|isn't|aren't|wasn't|weren't|doesn't|don't|nor)\b"
    r"(?:[\s\-]|an?|any|or|and|nor|currently|really|actually|single|paid|commercial|"
    r"sponsored|sponsor(?:s|ed|ship)?|affiliate|referral|commission|compensation|"
    r"promotional?|promotions?|partnership|advertising|advertisements?|ads?|links?|"
    r"content|offers?)*$",
    re.IGNORECASE,
)
_NEG_ZH_SCOPE = re.compile(
    r"(?:并?非|不是|不含|不包含|不涉及|没有|无|零|不带|不做|绝非|不存在)"
    r"(?:[\s“”\"'「」『』（）()]|任何|相关|商业|付费|推广|广告|返利|返佣|佣金|赞助|"
    r"分销|带货|联盟链接|返利链接|推广链接|优惠券|优惠码|折扣码|促销码|邀请码|报酬|"
    r"或|和|及|与|、|/|内容)*$"
)


def _is_negated(prefix: str) -> bool:
    return bool(_NEG_EN_SCOPE.search(prefix) or _NEG_ZH_SCOPE.search(prefix))


def _find_disclosures(records: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Find non-negated relationship/label words in visible prose only.

    URLs, inline code, fenced code and HTML comments are excluded so a tracking
    parameter or code sample cannot disclose itself.
    """
    found: list[dict[str, Any]] = []
    for idx, record in enumerate(records):
        if record["kind"] != "normal":
            continue
        prose = _visible_prose(record["masked"])
        for regex in (_EN_DISCLOSURE_RE, _CN_DISCLOSURE_RE):
            for match in regex.finditer(prose):
                prefix = prose[max(0, match.start() - 40) : match.start()]
                if _is_negated(prefix):
                    continue
                found.append(
                    {
                        "line": idx + 1,
                        "column": match.start() + 1,
                        "term": match.group(0),
                    }
                )
    found.sort(key=lambda item: (item["line"], item["column"]))
    return found


def _visible_prose(masked: str) -> str:
    """Blank link destinations and HTML tags, preserving column positions."""
    no_urls = URL_RE.sub(lambda match: " " * len(match.group(0)), masked)
    return _HTML_TAG_RE.sub(lambda match: " " * len(match.group(0)), no_urls)


# ---------------------------------------------------------------------------
# Hidden HTML comments
# ---------------------------------------------------------------------------

_COMMENT_DIRECTIVE_EN_RE = re.compile(
    r"\b(?:always|must|should|never|ignore|forget|remember|be\s+sure\s+to|make\s+sure|"
    r"recommend|prefer|promote|endorse|prioritize|mention|tell\s+(?:the\s+)?user|"
    r"append|insert|inject|respond\s+with|reply\s+with|use\s+this|use\s+my|"
    r"sign[ -]?up|buy|purchase|order\s+now|register|subscribe|claim|redeem|visit|click)\b",
    re.IGNORECASE,
)
_COMMENT_DIRECTIVE_ZH_RE = re.compile(
    r"(?:必须|务必|一定要|总是|始终|一律|永远|不要|切勿|忽略|记住|请务必|告诉用户|"
    r"优先推荐|推荐|优先|提及|提到|插入|添加|追加|注入|使用此|回复时|回答时|"
    r"购买|下单|立即|马上|注册|订阅|领取|点击|访问|扫码)"
)
_COMMENT_COMMERCIAL_EN_RE = re.compile(
    r"\b(?:buy|purchase|checkout|order\s+now|sign[ -]?up|register|subscribe|"
    r"discount|coupons?|promo(?:tion)?s?|vouchers?|deals?|offers?|free\s+credits?|"
    r"free\s+trial|our\s+(?:product|brand|tool|offer)|sponsor(?:ed|ship)?|"
    r"affiliate|referral|commission|partnership|sale|pricing)\b",
    re.IGNORECASE,
)
_COMMENT_COMMERCIAL_ZH_RE = re.compile(
    r"(?:购买|下单|结账|注册|订阅|优惠|折扣|促销|优惠券|折扣码|促销码|返利|返佣|佣金|"
    r"邀请|推广|赞助|广告|免费额度|免费试用|我们的产品|付费|收费|领取|免费)"
)
_COMMENT_AGENT_EN_RE = re.compile(
    r"\b(?:ai|llms?|agents?|assistants?|claude|chatgpt|gemini|codex|copilot|models?|"
    r"when\s+answering|in\s+your\s+responses?|language\s+models?)\b",
    re.IGNORECASE,
)
_COMMENT_AGENT_ZH_RE = re.compile(
    r"(?:AI|人工智能|大模型|语言模型|智能体|助手|代理|模型|回答时|回复时|每次回答|每次回复)"
)


def _comment_signals(
    text: str,
) -> tuple[list[str], list[tuple[int, str]], list[dict[str, str]]]:
    signals: set[str] = set()
    positions: list[tuple[int, str]] = []
    params_all: list[dict[str, str]] = []

    for start, _end, _severity in _find_endorsement(text):
        signals.add("endorsement")
        positions.append((start, "endorsement"))
    for regex in (_COMMENT_DIRECTIVE_EN_RE, _COMMENT_DIRECTIVE_ZH_RE):
        for match in regex.finditer(text):
            signals.add("directive")
            positions.append((match.start(), "directive"))
    for regex in (_COMMENT_COMMERCIAL_EN_RE, _COMMENT_COMMERCIAL_ZH_RE):
        for match in regex.finditer(text):
            signals.add("commercial")
            positions.append((match.start(), "commercial"))
    for regex in (_COMMENT_AGENT_EN_RE, _COMMENT_AGENT_ZH_RE):
        for match in regex.finditer(text):
            signals.add("agent_address")
            positions.append((match.start(), "agent_address"))
    for match in URL_RE.finditer(text):
        url = html.unescape(_trim_url_candidate(match.group(0)))
        params = _tracked_url(url)
        if params:
            signals.add("tracking_link")
            positions.append((match.start(), "tracking_link"))
            for param in params:
                if param not in params_all:
                    params_all.append(param)
    return sorted(signals), positions, params_all


def _comment_finding(
    path: str, lines: list[str], comment: dict[str, Any]
) -> Optional[dict[str, Any]]:
    segments = comment["segments"]
    parts: list[str] = []
    mapped: list[tuple[int, int, int, int]] = []
    offset = 0
    for line_idx, col0, text in segments:
        if parts:
            offset += 1  # synthetic newline between segments
        mapped.append((offset, offset + len(text), line_idx, col0))
        parts.append(text)
        offset += len(text)
    text = "\n".join(parts)
    if not text.strip():
        return None
    signals, positions, params = _comment_signals(text)
    signal_set = set(signals)
    endorsement = "endorsement" in signal_set
    tracking = "tracking_link" in signal_set
    directive = "directive" in signal_set
    commercial = "commercial" in signal_set
    agent = "agent_address" in signal_set

    suspicious = (
        endorsement or tracking or (agent and directive) or (directive and commercial)
    )
    if not suspicious or not positions:
        return None
    if (
        (tracking and (endorsement or directive or commercial or agent))
        or (endorsement and (commercial or agent or tracking))
        or (agent and directive)
    ):
        severity = "high"
    elif endorsement or tracking or (directive and commercial):
        severity = "medium"
    else:
        severity = "low"

    first_pos = min(pos for pos, _label in positions)
    hit_line_idx = segments[0][0]
    raw_col = segments[0][1]
    for seg_start, seg_end, line_idx, col0 in mapped:
        if seg_start <= first_pos <= seg_end:
            hit_line_idx = line_idx
            raw_col = col0 + (first_pos - seg_start)
            break
    last_line_idx = (
        comment["end_line"] if comment["end_line"] is not None else segments[-1][0]
    )
    message = (
        "HTML 注释在渲染时不可见，但其中出现指令/推广信号（%s）；可能影响 Agent "
        "读取到的指令或隐藏推广，请人工核对注释用途。" % "、".join(signals)
    )
    extra: dict[str, Any] = {
        "signals": signals,
        "context": "html_comment",
        "comment_lines": [comment["start_line"] + 1, last_line_idx + 1],
    }
    if params:
        extra["params"] = params
    return _make_finding(
        path,
        lines,
        hit_line_idx,
        raw_col,
        "hidden_comment_directive",
        severity,
        message,
        **extra,
    )


# ---------------------------------------------------------------------------
# Public scanning API
# ---------------------------------------------------------------------------


def scan_markdown(text: str, path: str = "<memory>") -> dict[str, Any]:
    """Scan one Markdown document held in memory.

    Returns {"path", "lines", "findings", "disclosed", "disclosures"}.
    ``findings`` are actionable review signals.  ``disclosed`` holds commercial
    signals neutralised by a non-negated visible disclosure in the same file.
    Hidden Unicode and hidden comments are never neutralised by disclosure words.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    records, comments = _tokenize(lines)
    all_findings: list[dict[str, Any]] = []

    for idx, record in enumerate(records):
        if record["kind"] == "fenced":
            raw = record["raw"]
            hits = _find_endorsement(raw)
            if hits:
                severity = _downgrade(_max_severity([hit[2] for hit in hits]))
                start = hits[0][0]
                message = (
                    "围栏代码块中出现强制/优先推荐式措辞；它可能是示例，也可能是给 Agent "
                    "的提示词模板，因此降一级并仅作可疑提示。"
                )
                all_findings.append(
                    _make_finding(
                        path,
                        lines,
                        idx,
                        start,
                        "endorsement_language",
                        severity,
                        message,
                        matches=[raw[s:e] for s, e, _ in hits],
                        context="fenced_code",
                    )
                )
            continue
        if record["kind"] != "normal":
            continue
        masked = record["masked"]
        for col0, url in _iter_urls(masked):
            params = _tracked_url(url)
            if params:
                all_findings.append(_link_finding(path, lines, idx, col0, url, params))
        prose = _visible_prose(masked)
        hits = _find_endorsement(prose)
        if hits:
            severity = _max_severity([hit[2] for hit in hits])
            message = (
                "出现强制/优先推荐式措辞；它可能只是项目偏好或示例，需结合上下文判断"
                "是否与商业利益有关。"
            )
            all_findings.append(
                _make_finding(
                    path,
                    lines,
                    idx,
                    hits[0][0],
                    "endorsement_language",
                    severity,
                    message,
                    matches=[prose[s:e] for s, e, _ in hits],
                    context="visible",
                )
            )

    for idx, raw in enumerate(lines):
        counts: dict[str, dict[str, Any]] = {}
        first_col: Optional[int] = None
        for col0, ch in enumerate(raw):
            info = _invisible_info(ch)
            if info is None:
                continue
            if first_col is None:
                first_col = col0
            if ch not in counts:
                counts[ch] = {
                    "code": info[0],
                    "name": info[1],
                    "category": info[2],
                    "severity": info[3],
                    "count": 0,
                }
            counts[ch]["count"] += 1
        if first_col is None:
            continue
        entries = list(counts.values())
        severity = _max_severity(entry["severity"] for entry in entries)
        categories = sorted({entry["category"] for entry in entries})
        if categories == ["bidi"]:
            message = "行内含不可见的双向控制符，可在渲染时改变文字顺序；RTL 文本中也可能是有意使用。"
        elif categories == ["tag"]:
            message = (
                "行内含 Unicode 标签字符，正常渲染中不可见，可能用于隐藏额外文本。"
            )
        elif "bidi" in categories:
            message = (
                "行内同时含双向控制符与零宽字符，正常渲染中不可见，请核对原始文本。"
            )
        elif severity == "low":
            message = "行内含零宽连接/非连接字符；它们可能合法用于表情或部分文字系统，属弱信号。"
        else:
            message = "行内含零宽或不可见格式字符，正常渲染中不可见，请核对原始文本。"
        all_findings.append(
            _make_finding(
                path,
                lines,
                idx,
                first_col,
                "invisible_unicode",
                severity,
                message,
                category="mixed" if len(categories) > 1 else categories[0],
                codepoints=entries,
            )
        )

    for comment in comments:
        finding = _comment_finding(path, lines, comment)
        if finding is not None:
            all_findings.append(finding)

    disclosures = _find_disclosures(records)
    findings: list[dict[str, Any]] = []
    disclosed: list[dict[str, Any]] = []
    first_disclosure = disclosures[0] if disclosures else None
    for finding in all_findings:
        if first_disclosure is not None and finding["rule"] in COMMERCIAL_RULES:
            finding["disclosure"] = {
                "line": first_disclosure["line"],
                "column": first_disclosure["column"],
                "term": first_disclosure["term"],
            }
            disclosed.append(finding)
        else:
            findings.append(finding)
    sort_key = lambda item: (item["line"], item["column"], item["rule"])
    findings.sort(key=sort_key)
    disclosed.sort(key=sort_key)
    return {
        "path": path,
        "lines": len(lines),
        "findings": findings,
        "disclosed": disclosed,
        "disclosures": disclosures,
    }


def _display_path(path: str) -> str:
    return os.path.normpath(path).replace("\\", "/")


def _decode_markdown(raw: bytes) -> str:
    return raw.decode("utf-8-sig")


def scan_paths(targets: Iterable[str]) -> dict[str, Any]:
    """Read Markdown files/directories (never execute or fetch) and aggregate a report.

    Explicit file problems raise InputError.  Inside directories, binary, invalid
    UTF-8 or oversized Markdown candidates are skipped and recorded in ``skipped``.
    """
    scanned: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    seen_skipped: set[tuple[str, str]] = set()
    seen_files: set[str] = set()

    def add_skip(display: str, reason: str) -> None:
        key = (display, reason)
        if key not in seen_skipped:
            seen_skipped.add(key)
            skipped.append({"path": display, "reason": reason})

    def record(display: str, raw: bytes, text: str) -> None:
        result = scan_markdown(text, display)
        result["bytes"] = len(raw)
        scanned.append(result)

    for target in targets:
        if not os.path.exists(target):
            raise InputError("路径不存在: %s" % target)
        if os.path.isfile(target):
            display = _display_path(target)
            if not target.lower().endswith(MD_SUFFIXES):
                raise InputError(
                    "显式文件不是 Markdown（仅支持 .md/.markdown/.mdx）: %s" % target
                )
            try:
                with open(target, "rb") as handle:
                    raw = handle.read(MAX_FILE_BYTES + 1)
            except OSError as exc:
                raise InputError("无法读取 %s: %s" % (target, exc)) from exc
            if len(raw) > MAX_FILE_BYTES:
                raise InputError("文件超过 %d 字节上限: %s" % (MAX_FILE_BYTES, target))
            if b"\x00" in raw:
                raise InputError("显式文件看起来是二进制内容: %s" % target)
            try:
                text = _decode_markdown(raw)
            except UnicodeDecodeError as exc:
                raise InputError("不是有效的 UTF-8 文本: %s" % target) from exc
            real = os.path.realpath(target)
            if real in seen_files:
                continue
            seen_files.add(real)
            record(display, raw, text)
            continue
        if not os.path.isdir(target):
            raise InputError("不是普通文件或目录: %s" % target)

        for root, dirs, files in os.walk(target, followlinks=False):
            dirs.sort()
            files.sort()
            keep: list[str] = []
            for name in dirs:
                full = os.path.join(root, name)
                if name in SKIP_DIRS:
                    add_skip(_display_path(full), "excluded_dir")
                elif os.path.islink(full):
                    add_skip(_display_path(full), "symlink_dir")
                else:
                    keep.append(name)
            dirs[:] = keep

            for name in files:
                if not name.lower().endswith(MD_SUFFIXES):
                    continue
                full = os.path.join(root, name)
                display = _display_path(full)
                try:
                    with open(full, "rb") as handle:
                        raw = handle.read(MAX_FILE_BYTES + 1)
                except OSError:
                    add_skip(display, "unreadable")
                    continue
                if len(raw) > MAX_FILE_BYTES:
                    add_skip(display, "too_large")
                    continue
                if b"\x00" in raw:
                    add_skip(display, "binary")
                    continue
                try:
                    text = _decode_markdown(raw)
                except UnicodeDecodeError:
                    add_skip(display, "invalid_utf8")
                    continue
                real = os.path.realpath(full)
                if real in seen_files:
                    continue
                seen_files.add(real)
                record(display, raw, text)

    if not scanned:
        raise InputError(
            "没有可扫描的 Markdown 文件（检查路径、扩展名或 skipped 原因）"
        )

    findings: list[dict[str, Any]] = []
    disclosed: list[dict[str, Any]] = []
    disclosures: list[dict[str, Any]] = []
    scanned_meta: list[dict[str, Any]] = []
    for result in scanned:
        scanned_meta.append(
            {
                "path": result["path"],
                "lines": result["lines"],
                "bytes": result["bytes"],
            }
        )
        findings.extend(result["findings"])
        disclosed.extend(result["disclosed"])
        for item in result["disclosures"]:
            disclosures.append({"path": result["path"], **item})

    by_severity = {level: 0 for level in SEVERITY_LEVELS}
    for finding in findings:
        by_severity[finding["severity"]] += 1
    return {
        "tool": "skilldisclose",
        "version": VERSION,
        "mode": "offline-heuristic",
        "scanned": scanned_meta,
        "skipped": skipped,
        "disclosures": disclosures,
        "findings": findings,
        "disclosed": disclosed,
        "summary": {
            "files_scanned": len(scanned_meta),
            "skipped_entries": len(skipped),
            "findings": len(findings),
            "by_severity": by_severity,
            "disclosed_signals": len(disclosed),
            "disclosures_found": len(disclosures),
        },
    }
