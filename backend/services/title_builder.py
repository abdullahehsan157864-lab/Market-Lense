"""
Market Lens — Intelligent eBay Title Builder Service
Strictly respects eBay's 80-character title limit.
Extracts high-signal keywords and bigrams from real eBay research titles
(live eBay Browse API results or user-supplied competitor titles) rather than random combinations.
"""
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from backend.config import DEFAULT_EBAY_FEE_CONFIG

EBAY_MAX_TITLE_CHARS = int(DEFAULT_EBAY_FEE_CONFIG["ebay_title_max_length"])

# Promotional spam & unnecessary filler words that hurt eBay Cassini SEO
FILLER_AND_SPAM_WORDS = {
    "wow", "look", "l@@k", "hot", "sale", "deal", "cheap", "best", "top", "new!",
    "free", "shipping", "fast", "ship", "usa", "seller", "authentic", "genuine",
    "brand", "quality", "high", "super", "nice", "great", "amazing", "awesome",
    "must", "have", "limited", "offer", "discount", "clearance", "bonus", "gift!",
    "the", "and", "for", "with", "from", "that", "this", "your", "our", "are",
    "very", "really", "just", "only", "now", "today", "buy", "item", "product",
}

# Useful short connectors preserved only when natural in mid-title
ALLOWED_SHORT_TOKENS = {"set", "kit", "pan", "pot", "lid", "cup", "mug", "jar", "mat", "bin", "led", "usb", "bpa", "oz", "qt", "pc", "pcs", "in", "ft"}


def _clean_text(text: str) -> str:
    # Remove promotional punctuation and symbols disallowed/penalized by eBay SEO
    text = re.sub(r"[!@#$%^&*+=~`|\\<>?]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _tokenize(text: str) -> List[str]:
    cleaned = _clean_text(text)
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\./'\"]*", cleaned)
    return [t.strip(".,;:'\"-") for t in tokens if t.strip(".,;:'\"-")]


def _title_case_token(tok: str) -> str:
    upper_acronyms = {"LED", "USB", "BPA", "BBQ", "DIY", "HD", "XL", "XXL", "UV", "AC", "DC", "HEPA", "NONSTICK"}
    if tok.upper() in upper_acronyms:
        return tok.upper() if tok.upper() != "NONSTICK" else "Nonstick"
    if re.match(r"^\d+(oz|qt|ml|l|in|ft|pc|pcs|pk|w|v)$", tok, re.IGNORECASE):
        return tok.upper() if tok.lower().endswith(("oz", "qt", "ml", "l")) else tok
    return tok[0].upper() + tok[1:].lower() if tok else tok


def _fit_within_80(tokens: List[str]) -> str:
    out: List[str] = []
    current_len = 0
    seen_lower = set()
    for raw_tok in tokens:
        low = raw_tok.lower()
        if low in seen_lower:
            continue
        formatted = _title_case_token(raw_tok)
        added_len = len(formatted) + (1 if out else 0)
        if current_len + added_len <= EBAY_MAX_TITLE_CHARS:
            out.append(formatted)
            seen_lower.add(low)
            current_len += added_len
    return " ".join(out)


def analyze_and_build_titles(
    seed_input: str,
    corpus_titles: List[str],
    data_source_label: str,
    max_variations: int = 5,
) -> Dict[str, Any]:
    """
    Analyze research titles, extract high-frequency keywords/bigrams,
    strip filler/spam from seed_input, and generate multiple SEO-optimized <=80 char titles.
    """
    seed_tokens = _tokenize(seed_input)
    removed_words: List[str] = []
    core_seed_tokens: List[str] = []

    for tok in seed_tokens:
        low = tok.lower()
        if low in FILLER_AND_SPAM_WORDS:
            if tok not in removed_words:
                removed_words.append(tok)
        elif len(low) >= 2 or low.isdigit():
            core_seed_tokens.append(tok)

    if not core_seed_tokens:
        core_seed_tokens = seed_tokens[:6]

    # Analyze corpus titles for real marketplace keyword frequency & bigrams
    unigram_counts: Counter = Counter()
    bigram_counts: Counter = Counter()
    corpus_size = len(corpus_titles)

    for title in corpus_titles:
        toks = [
            t.lower()
            for t in _tokenize(title)
            if t.lower() not in FILLER_AND_SPAM_WORDS and (len(t) >= 3 or t.lower() in ALLOWED_SHORT_TOKENS or any(c.isdigit() for c in t))
        ]
        # Count document frequency per title so one spammy title doesn't skew weights
        unique_toks = list(dict.fromkeys(toks))
        for t in unique_toks:
            unigram_counts[t] += 1
        seen_bg = set()
        for i in range(len(toks) - 1):
            bg = f"{toks[i]} {toks[i + 1]}"
            if bg not in seen_bg and toks[i] != toks[i + 1]:
                bigram_counts[bg] += 1
                seen_bg.add(bg)

    seed_lower = {t.lower() for t in core_seed_tokens}
    ranked_keywords: List[Dict[str, Any]] = []
    for kw, freq in unigram_counts.most_common(30):
        ranked_keywords.append({
            "keyword": _title_case_token(kw),
            "frequency": freq,
            "coverage_percent": round((freq / corpus_size) * 100.0, 1) if corpus_size > 0 else 0.0,
            "in_seed": kw in seed_lower,
        })

    top_bigrams = [
        {"phrase": " ".join(_title_case_token(w) for w in bg.split()), "frequency": freq}
        for bg, freq in bigram_counts.most_common(12)
        if freq >= 2 or corpus_size <= 5
    ]

    # High-value enrichment keywords discovered in research corpus (excluding words already in seed)
    enrichment_tokens = [
        kw for kw, _ in unigram_counts.most_common(25)
        if kw not in seed_lower and kw not in FILLER_AND_SPAM_WORDS
    ]

    # Build distinct, structured SEO title variations (all <= 80 chars)
    candidates: List[Tuple[str, str]] = []

    # Variation 1: Front-loaded Core Product + Top Research Modifiers
    v1 = _fit_within_80(core_seed_tokens + enrichment_tokens[:8])
    candidates.append((v1, "Front-Loaded Primary Keyword + High-Frequency Buyer Modifiers"))

    # Variation 2: High-Frequency Bigram Lead + Core Specs
    if top_bigrams:
        bg_words = top_bigrams[0]["phrase"].split()
        v2 = _fit_within_80(bg_words + core_seed_tokens + enrichment_tokens[2:10])
        candidates.append((v2, "Top Marketplace Phrase Lead + Core Attributes"))

    # Variation 3: Concise Clean Rewrite (Zero Filler, High Readability)
    v3 = _fit_within_80(core_seed_tokens + enrichment_tokens[:4])
    candidates.append((v3, "Clean High-Conversion Core Title"))

    # Variation 4: Kitchen/Home Use-Case & Attribute Expansion
    use_case_tokens = [t for t in enrichment_tokens if len(t) >= 4]
    v4 = _fit_within_80(core_seed_tokens[:4] + use_case_tokens[1:9] + core_seed_tokens[4:])
    candidates.append((v4, "Attribute-Rich Search Visibility Variant"))

    # Variation 5: Long-Tail Keyword Coverage (Maximizes 80-char real estate)
    v5 = _fit_within_80(core_seed_tokens + enrichment_tokens[3:12] + enrichment_tokens[:3])
    candidates.append((v5, "Maximum 80-Character Long-Tail Coverage"))

    # Deduplicate variations while scoring each
    suggestions: List[Dict[str, Any]] = []
    seen_titles = set()
    for title_text, strategy in candidates:
        if not title_text or title_text.lower() in seen_titles:
            continue
        seen_titles.add(title_text.lower())
        char_len = len(title_text)
        # Score based on character utilization (sweet spot 65-80), keyword match with corpus, and cleanliness
        util_score = 40.0 if 65 <= char_len <= 80 else (30.0 if 50 <= char_len < 65 else 20.0)
        t_words = {w.lower() for w in _tokenize(title_text)}
        top_10_corpus = {k["keyword"].lower() for k in ranked_keywords[:10]}
        overlap = len(t_words & top_10_corpus)
        kw_score = min(45.0, overlap * 7.5) if top_10_corpus else 35.0
        clean_score = 15.0 if not (t_words & FILLER_AND_SPAM_WORDS) else 5.0
        seo_score = round(min(100.0, util_score + kw_score + clean_score), 1)

        suggestions.append({
            "title": title_text,
            "character_count": char_len,
            "remaining_chars": EBAY_MAX_TITLE_CHARS - char_len,
            "within_ebay_limit": char_len <= EBAY_MAX_TITLE_CHARS,
            "strategy": strategy,
            "seo_score": seo_score,
        })
        if len(suggestions) >= max_variations:
            break

    suggestions.sort(key=lambda x: x["seo_score"], reverse=True)

    return {
        "seed_input": seed_input,
        "seed_character_count": len(seed_input),
        "ebay_max_character_limit": EBAY_MAX_TITLE_CHARS,
        "analyzed_titles_count": corpus_size,
        "data_source": data_source_label,
        "removed_unnecessary_words": removed_words,
        "top_keywords": ranked_keywords[:15],
        "top_phrases": top_bigrams[:8],
        "suggestions": suggestions,
    }
