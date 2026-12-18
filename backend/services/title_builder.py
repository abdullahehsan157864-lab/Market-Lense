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

ALLOWED_SHORT_TOKENS = {"set", "kit", "pan", "pot", "lid", "cup", "mug", "jar", "mat", "bin", "led", "usb", "bpa", "oz", "qt", "pc", "pcs", "in", "ft", "mm", "cm", "ml", "lb", "lbs"}


def _clean_text(text: str) -> str:
    text = re.sub(r"[!@#$%^&*+=~`|\\<>?]+", " ", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _tokenize(text: str) -> List[str]:
    cleaned = _clean_text(text)
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-\./'\"]*", cleaned)
    return [t.strip(".,;:'\"-") for t in tokens if t.strip(".,;:'\"-")]


def _title_case_token(tok: str) -> str:
    upper_acronyms = {"LED", "USB", "BPA", "BBQ", "DIY", "HD", "XL", "XXL", "UV", "AC", "DC", "HEPA", "NONSTICK", "LCD", "RGB", "IPX7", "IP65"}
    up = tok.upper()
    if up in upper_acronyms:
        return "Nonstick" if up == "NONSTICK" else up
    if re.match(r"^\d+(oz|qt|ml|l|in|ft|pc|pcs|pk|w|v|mm|cm|lb|lbs)$", tok, re.IGNORECASE):
        return tok.upper() if tok.lower().endswith(("oz", "qt", "ml", "l")) else tok.lower() if tok.lower() in {"in", "ft", "mm", "cm"} else tok
    if any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok):
        return tok.upper() if len(tok) <= 6 else tok[0].upper() + tok[1:]
    return tok[0].upper() + tok[1:].lower() if tok else tok


def _normalize_for_match(tok: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(tok or "").lower())


def _fit_within_80(tokens: List[str]) -> str:
    out: List[str] = []
    current_len = 0
    seen_lower = set()
    for raw_tok in tokens:
        if not raw_tok:
            continue
        low = _normalize_for_match(raw_tok)
        if not low or low in seen_lower:
            continue
        formatted = _title_case_token(raw_tok)
        added_len = len(formatted) + (1 if out else 0)
        if current_len + added_len <= EBAY_MAX_TITLE_CHARS:
            out.append(formatted)
            seen_lower.add(low)
            current_len += added_len
    return " ".join(out)


def _dedupe_tokens(tokens: List[str]) -> List[str]:
    seen = set()
    out = []
    for t in tokens:
        low = _normalize_for_match(t)
        if not low or low in seen:
            continue
        seen.add(low)
        out.append(t)
    return out


def _split_keywords(values: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    for v in (values or []):
        for part in re.split(r"[,/|]+", str(v or "")):
            part = part.strip()
            if part:
                out.extend(_tokenize(part))
    return _dedupe_tokens(out)


def _collect_input_tokens(*values: Optional[str]) -> List[str]:
    toks: List[str] = []
    for v in values:
        if v:
            toks.extend(_tokenize(v))
    return _dedupe_tokens(toks)


def analyze_and_build_titles(
    seed_input: str,
    corpus_titles: List[str],
    data_source_label: str,
    max_variations: int = 5,
    primary_keyword: str = "",
    secondary_keywords: Optional[List[str]] = None,
    brand: str = "",
    product_type: str = "",
    key_features: Optional[List[str]] = None,
    material: str = "",
    size: str = "",
    color: str = "",
    target_buyer: str = "",
) -> Dict[str, Any]:
    """
    Analyze real marketplace titles + user customization inputs to generate eBay-safe,
    keyword-rich title variations (<=80 chars). Never invents product specs.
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

    primary_tokens = _collect_input_tokens(primary_keyword)
    secondary_tokens = _split_keywords(secondary_keywords)
    brand_tokens = _collect_input_tokens(brand)
    type_tokens = _collect_input_tokens(product_type)
    feature_tokens = _split_keywords(key_features)
    material_tokens = _collect_input_tokens(material)
    size_tokens = _collect_input_tokens(size)
    color_tokens = _collect_input_tokens(color)
    buyer_tokens = _collect_input_tokens(target_buyer)

    # Corpus keyword/bigram extraction (real marketplace signal).
    unigram_counts: Counter = Counter()
    bigram_counts: Counter = Counter()
    corpus_size = len(corpus_titles)
    for title in corpus_titles:
        toks = [
            t.lower()
            for t in _tokenize(title)
            if t.lower() not in FILLER_AND_SPAM_WORDS and (len(t) >= 3 or t.lower() in ALLOWED_SHORT_TOKENS or any(c.isdigit() for c in t))
        ]
        unique_toks = list(dict.fromkeys(toks))
        for t in unique_toks:
            unigram_counts[t] += 1
        seen_bg = set()
        for i in range(len(toks) - 1):
            bg = f"{toks[i]} {toks[i + 1]}"
            if bg not in seen_bg and toks[i] != toks[i + 1]:
                bigram_counts[bg] += 1
                seen_bg.add(bg)

    explicit_seed_lower = {_normalize_for_match(t) for t in (primary_tokens + secondary_tokens + core_seed_tokens + type_tokens)}
    ranked_keywords: List[Dict[str, Any]] = []
    for kw, freq in unigram_counts.most_common(30):
        ranked_keywords.append({
            "keyword": _title_case_token(kw),
            "frequency": freq,
            "coverage_percent": round((freq / corpus_size) * 100.0, 1) if corpus_size > 0 else 0.0,
            "in_seed": _normalize_for_match(kw) in explicit_seed_lower,
        })
    top_bigrams = [
        {"phrase": " ".join(_title_case_token(w) for w in bg.split()), "frequency": freq}
        for bg, freq in bigram_counts.most_common(12)
        if freq >= 2 or corpus_size <= 5
    ]

    user_priority = _dedupe_tokens(primary_tokens + type_tokens + brand_tokens + material_tokens + size_tokens + color_tokens + feature_tokens + secondary_tokens + buyer_tokens)
    user_priority_lower = {_normalize_for_match(t) for t in user_priority}
    enrichment_tokens = [
        kw for kw, _ in unigram_counts.most_common(25)
        if _normalize_for_match(kw) not in user_priority_lower and kw not in FILLER_AND_SPAM_WORDS
    ]

    base_core = _dedupe_tokens(primary_tokens + type_tokens + core_seed_tokens)
    attr_tokens = _dedupe_tokens(brand_tokens + material_tokens + color_tokens + size_tokens + feature_tokens)
    long_tail_tokens = _dedupe_tokens(secondary_tokens + buyer_tokens + enrichment_tokens)

    # Build distinct, structured SEO title variations (all <= 80 chars).
    candidates: List[Tuple[str, str]] = []
    v1 = _fit_within_80(base_core + attr_tokens + long_tail_tokens[:6])
    candidates.append((v1, "Primary Keyword + Product Type + Key Attributes"))
    if top_bigrams:
        bg_words = top_bigrams[0]["phrase"].split()
        v2 = _fit_within_80(bg_words + base_core + attr_tokens + long_tail_tokens[:4])
        candidates.append((v2, "Marketplace Phrase Lead + Buyer-Intent Modifiers"))
    v3 = _fit_within_80(base_core + secondary_tokens[:4] + attr_tokens[:4] + enrichment_tokens[:3])
    candidates.append((v3, "High-Intent Keyword-Rich Variant"))
    v4 = _fit_within_80(base_core[:4] + attr_tokens + buyer_tokens + enrichment_tokens[:5] + secondary_tokens[:2])
    candidates.append((v4, "Feature/Use-Case Long-Tail Coverage"))
    v5 = _fit_within_80(base_core + attr_tokens + long_tail_tokens + enrichment_tokens[:4])
    candidates.append((v5, "Maximum 80-Character SEO Coverage"))

    suggestions: List[Dict[str, Any]] = []
    seen_titles = set()
    top_10_corpus = {_normalize_for_match(k["keyword"]) for k in ranked_keywords[:10]}
    for title_text, strategy in candidates:
        if not title_text:
            continue
        title_key = title_text.lower()
        if title_key in seen_titles:
            continue
        seen_titles.add(title_key)
        char_len = len(title_text)
        t_words = {_normalize_for_match(w) for w in _tokenize(title_text)}
        # Score: length utilization + corpus relevance + explicit user-keyword coverage + cleanliness.
        util_score = 38.0 if 65 <= char_len <= 80 else (30.0 if 55 <= char_len < 65 else 20.0)
        overlap = len(t_words & top_10_corpus)
        corpus_score = min(25.0, overlap * 4.0) if top_10_corpus else 18.0
        explicit_total = len(user_priority_lower) or 1
        explicit_hit = len(t_words & user_priority_lower)
        explicit_score = min(27.0, (explicit_hit / explicit_total) * 27.0)
        clean_score = 10.0 if not (t_words & {_normalize_for_match(w) for w in FILLER_AND_SPAM_WORDS}) else 3.0
        seo_score = round(min(100.0, util_score + corpus_score + explicit_score + clean_score), 1)
        suggestions.append({
            "title": title_text,
            "character_count": char_len,
            "remaining_chars": EBAY_MAX_TITLE_CHARS - char_len,
            "within_ebay_limit": char_len <= EBAY_MAX_TITLE_CHARS,
            "strategy": strategy,
            "seo_score": seo_score,
            "important_keywords_used": [k["keyword"] for k in ranked_keywords[:10] if _normalize_for_match(k["keyword"]) in t_words][:8],
        })
        if len(suggestions) >= max_variations:
            break

    suggestions.sort(key=lambda x: (x["seo_score"], x["character_count"]), reverse=True)
    return {
        "seed_input": seed_input,
        "seed_character_count": len(seed_input),
        "ebay_max_character_limit": EBAY_MAX_TITLE_CHARS,
        "analyzed_titles_count": corpus_size,
        "data_source": data_source_label,
        "removed_unnecessary_words": removed_words,
        "top_keywords": ranked_keywords[:15],
        "top_phrases": top_bigrams[:8],
        "customization_used": {
            "primary_keyword": primary_keyword.strip(),
            "secondary_keywords": [str(s).strip() for s in (secondary_keywords or []) if str(s).strip()],
            "brand": brand.strip(),
            "product_type": product_type.strip(),
            "key_features": [str(s).strip() for s in (key_features or []) if str(s).strip()],
            "material": material.strip(),
            "size": size.strip(),
            "color": color.strip(),
            "target_buyer": target_buyer.strip(),
        },
        "suggestions": suggestions,
    }
