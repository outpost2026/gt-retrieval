"""
GT Postmortem Retrieval Engine
BM25 + SequenceMatcher + RRF Fusion pipeline.

Použití:
    from mcp_retrieval.retrieval import GTRetriever
    retriever = GTRetriever()
    results = retriever.search("timeout v MCP serveru")

Design notes:
  * freshness guard — data files are re-read when their mtime/size changes,
    so a running MCP server never serves a stale snapshot
  * abstention — a query with zero lexical overlap returns matched=False
    instead of the first N entries in catalog order
"""

import hashlib
import json
import math
import os
import re
import threading
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

# --- retrieval configuration (single source of truth) -----------------------
BM25_K1 = 1.5
BM25_B = 0.75
RRF_K = 60
# Fuzzy is a ranking signal only. A zero-similarity document is not evidence;
# excluding zeros keeps weak fuzzy matches from receiving RRF points.
MIN_FUZZY_SCORE = 0.0
RESULT_FIELD_LIMIT = 200

# Retrieval behaviour defaults (also exposed as GTRetriever switches for
# ablation runs in mcp_retrieval.eval).
NORMALIZE_DIACRITICS = True
INCLUDE_ALIASES = True
INCLUDE_ID = True
INCLUDE_PROVENANCE = False
DEDUPE_EXPANSION = True
EXCLUDE_ZERO_FUZZY = True
USE_EXPANSION = True
# Two BM25 rank lists (original + expanded) keep keyword weight stable even
# when no synonym was added. Skipping the identical list changes the BM25 vs
# fuzzy weight and measured slightly worse recall@5/hits@5 on the golden set.
SKIP_UNCHANGED_EXPANSION = False
# Exact token matching is primary; normalized (diacritics-stripped) index is
# used only when exact lexical matching finds nothing.
DIACRITICS_FALLBACK = True
# Bilingual CZ/EN concept expansion and a bounded, lower-weight P-rule signal
# (separate BM25 index; never opens the abstention gate on its own).
USE_CONCEPTS = True
USE_RULE_SIGNAL = True
RULE_SIGNAL_TOP = 10
RULE_SIGNAL_RRF_K = 120

# Reasons returned when the engine refuses to answer.
REASON_EMPTY_QUERY = "empty_query"
REASON_NO_TOKEN_OVERLAP = "no_token_overlap"
REASON_NO_FILTER_MATCH = "no_filter_match"


def fold_text(text):
    """Lowercase and strip combining marks so Czech queries match either form."""
    text = unicodedata.normalize("NFKD", str(text).lower())
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def tokenize(text, normalize=NORMALIZE_DIACRITICS):
    text = str(text).lower()
    if normalize:
        text = fold_text(text)
    text = re.sub(r"[^a-z0-9à-ž\-_]+", " ", text)
    return [t for t in text.split() if len(t) >= 2]


class BM25:
    def __init__(self, k1=BM25_K1, b=BM25_B, normalize=NORMALIZE_DIACRITICS):
        self.k1 = k1
        self.b = b
        self.normalize = normalize

    def fit(self, documents):
        self.docs = documents
        self.doc_tokens = [tokenize(doc, normalize=self.normalize) for doc in documents]
        self.doc_lens = [len(d) for d in self.doc_tokens]
        self.avg_dl = sum(self.doc_lens) / len(self.doc_lens) if self.doc_lens else 1
        self.N = len(documents)
        self.df = Counter()
        self.inverted_index = defaultdict(list)
        for i, tokens in enumerate(self.doc_tokens):
            for t in set(tokens):
                self.df[t] += 1
                tf = tokens.count(t)
                self.inverted_index[t].append((i, tf))
        return self

    def _idf(self, term):
        if term not in self.df:
            return 0
        df = self.df[term]
        return math.log((self.N - df + 0.5) / (df + 0.5) + 1)

    def _score_doc(self, query_tokens, doc_idx):
        score = 0.0
        dl = self.doc_lens[doc_idx]
        for term in query_tokens:
            if term not in self.inverted_index:
                continue
            for idx, tf in self.inverted_index[term]:
                if idx == doc_idx:
                    idf = self._idf(term)
                    numerator = tf * (self.k1 + 1)
                    denominator = tf + self.k1 * (
                        1 - self.b + self.b * dl / self.avg_dl
                    )
                    score += idf * numerator / denominator
                    break
        return score

    def search(self, query, top_k=5, allowed=None):
        if isinstance(query, list):
            query_tokens = query
        else:
            query_tokens = tokenize(query, normalize=self.normalize)
        doc_indices = range(self.N) if allowed is None else sorted(allowed)
        scores = [(i, self._score_doc(query_tokens, i)) for i in doc_indices]
        scores.sort(key=lambda x: (-x[1], x[0]))
        if top_k is None:
            return scores
        return scores[:top_k]

    def max_score(self, query, allowed=None):
        """Best BM25 score for a query (0.0 == no lexical overlap at all)."""
        tokens = (
            query
            if isinstance(query, list)
            else tokenize(query, normalize=self.normalize)
        )
        if not tokens or self.N == 0:
            return 0.0
        doc_indices = range(self.N) if allowed is None else allowed
        return max((self._score_doc(tokens, i) for i in doc_indices), default=0.0)


SYNONYM_MAP = {
    "timeout": ["deadlock", "zaseknuti", "time-out", "hang"],
    "cache": ["invalidace", "vyprseni", "stale"],
    "encoding": ["kodovani", "utf-8", "cp1250"],
    "error": ["chyba", "exception", "selhani"],
    "server": ["sluzba", "service", "daemon"],
    "config": ["konfigurace", "nastaveni", "settings"],
    "memory": ["pamet", "ram", "spotreba"],
    "network": ["sit", "pripojeni", "connection"],
    "browser": ["prohlizec", "chromium", "playwright"],
    "git": ["verzovani", "repozitar", "repository"],
    "docker": ["kontejner", "container", "image"],
    "test": ["testovani", "testing", "overeni"],
}

# Bilingual CZ/EN domain-concept groups. GT entries are predominantly Czech
# while queries arrive in both languages; these groups bridge concept vocabulary
# (not per-query hacks) without opening the out-of-domain abstention gate.
CONCEPT_GROUPS = [
    [
        "paralelizace",
        "paralelni",
        "parallelization",
        "parallel",
        "threadpool",
        "threadpoolexecutor",
        "vlakna",
        "concurrent",
    ],
    [
        "kognitivni",
        "cognitive",
        "pretizeni",
        "overload",
        "zatez",
        "vycerpani",
        "reset",
    ],
    ["debugovani", "debugging", "debug", "ladani"],
    ["vykon", "performance", "rychlost", "latence", "optimalizace", "pomaly"],
    ["opakovane", "repeated", "rerun", "znovu", "cache", "cacheovat", "caching"],
    [
        "getattr",
        "attr",
        "default",
        "defaulty",
        "maskuje",
        "skryva",
        "atributy",
    ],
    ["salary", "platy", "mzda", "platba", "odmena"],
]
CONCEPT_SYNONYMS = {}
for _group in CONCEPT_GROUPS:
    for _term in _group:
        CONCEPT_SYNONYMS[_term] = [x for x in _group if x != _term]

CONCEPT_EXPANSION_LIMIT = 6


def expand_query(
    query,
    normalize=NORMALIZE_DIACRITICS,
    dedupe=DEDUPE_EXPANSION,
    use_concepts=USE_CONCEPTS,
):
    tokens = tokenize(query, normalize=normalize)
    expanded = list(tokens)
    for t in tokens:
        if t in SYNONYM_MAP:
            expanded.extend(SYNONYM_MAP[t][:2])
        elif use_concepts and t in CONCEPT_SYNONYMS:
            expanded.extend(CONCEPT_SYNONYMS[t][:CONCEPT_EXPANSION_LIMIT])
    if dedupe:
        expanded = list(dict.fromkeys(expanded))
    return expanded


def _field_text(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return " ".join(str(x) for x in value)
    return str(value)


def build_rule_text(entry, rules_by_id=None):
    """Title + text of the entry's primary and secondary P-rules."""
    if not rules_by_id:
        return ""
    parts = []
    for rule_id in [entry.get("rule")] + list(entry.get("rules_secondary") or []):
        rule = rules_by_id.get(rule_id)
        if rule:
            parts.append(_field_text(rule.get("title", "")))
            parts.append(_field_text(rule.get("text", "")))
    return " ".join(parts)


def build_searchable_text(
    entry,
    include_aliases=INCLUDE_ALIASES,
    include_id=INCLUDE_ID,
    include_provenance=INCLUDE_PROVENANCE,
    include_rule_text=False,
    rules_by_id=None,
):
    parts = []
    keys = []
    if include_id:
        keys.append("id")
    if include_aliases:
        keys.extend(["aliases", "aliases_secondary"])
    if include_provenance:
        keys.append("provenance")
    keys.extend(
        [
            "symptom",
            "root_cause",
            "fix",
            "server",
            "status",
            "typ",
            "tags",
            "rule",
        ]
    )
    for key in keys:
        parts.append(_field_text(entry.get(key, "")))
    if include_rule_text:
        parts.append(build_rule_text(entry, rules_by_id))
    return " ".join(parts)


def fuzzy_score(query, text, normalize=NORMALIZE_DIACRITICS):
    q = str(query).lower()
    t = str(text).lower()
    if normalize:
        q = fold_text(q)
        t = fold_text(t)
    if q in t:
        return 1.0
    words = q.split()
    if len(words) > 1:
        keyword_score = sum(1 for w in words if w in t) / len(words)
    else:
        keyword_score = 0.0
    seq_score = SequenceMatcher(None, q, t[:300]).ratio()
    return max(keyword_score, seq_score)


def search_fuzzy(
    query,
    texts,
    top_k=5,
    min_score=MIN_FUZZY_SCORE,
    allowed=None,
    normalize=NORMALIZE_DIACRITICS,
    exclude_zero=EXCLUDE_ZERO_FUZZY,
):
    indices = range(len(texts)) if allowed is None else sorted(allowed)
    scores = []
    for i in indices:
        score = fuzzy_score(query, texts[i], normalize=normalize)
        if score < min_score:
            continue
        if exclude_zero and score <= 0.0:
            continue
        scores.append((i, score))
    scores.sort(key=lambda x: (-x[1], x[0]))
    return scores[:top_k]


def rrf_fusion(results_list, k=RRF_K):
    scores = defaultdict(float)
    for results in results_list:
        for rank, (doc_idx, _) in enumerate(results, 1):
            scores[doc_idx] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def _sha256(path):
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _file_signature(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


class GTRetriever:
    """GT Postmortem retrieval engine."""

    def __init__(
        self,
        data_dir=None,
        k1=BM25_K1,
        b=BM25_B,
        rrf_k=RRF_K,
        min_fuzzy_score=MIN_FUZZY_SCORE,
        normalize_diacritics=NORMALIZE_DIACRITICS,
        diacritics_fallback=DIACRITICS_FALLBACK,
        include_aliases=INCLUDE_ALIASES,
        include_id=INCLUDE_ID,
        include_provenance=INCLUDE_PROVENANCE,
        dedupe_expansion=DEDUPE_EXPANSION,
        exclude_zero_fuzzy=EXCLUDE_ZERO_FUZZY,
        use_expansion=USE_EXPANSION,
        skip_unchanged_expansion=SKIP_UNCHANGED_EXPANSION,
        use_concepts=USE_CONCEPTS,
        include_rule_text=False,
        use_rule_signal=USE_RULE_SIGNAL,
        rule_signal_top=RULE_SIGNAL_TOP,
        rule_signal_rrf_k=RULE_SIGNAL_RRF_K,
        max_field_chars=RESULT_FIELD_LIMIT,
    ):
        self.data_dir = data_dir or DATA_DIR
        self.k1 = k1
        self.b = b
        self.rrf_k = rrf_k
        self.min_fuzzy_score = min_fuzzy_score
        self.normalize_diacritics = normalize_diacritics
        self.diacritics_fallback = bool(normalize_diacritics and diacritics_fallback)
        self._primary_normalized = bool(
            normalize_diacritics and not self.diacritics_fallback
        )
        self.include_aliases = include_aliases
        self.include_id = include_id
        self.include_provenance = include_provenance
        self.dedupe_expansion = dedupe_expansion
        self.exclude_zero_fuzzy = exclude_zero_fuzzy
        self.use_expansion = use_expansion
        self.skip_unchanged_expansion = skip_unchanged_expansion
        self.use_concepts = use_concepts
        self.include_rule_text = include_rule_text
        self.use_rule_signal = use_rule_signal
        self.rule_signal_top = max(int(rule_signal_top), 1)
        self.rule_signal_rrf_k = max(int(rule_signal_rrf_k), RRF_K)
        self.max_field_chars = max_field_chars

        self.entries = []
        self.texts = []
        self.fuzzy_texts = []
        self.fuzzy_texts_fallback = []
        self.bm25 = None
        self.bm25_fallback = None
        self.rule_texts = []
        self.rule_bm25 = None
        self.id_to_entry = {}
        self.rules = []
        self.rules_by_id = {}
        self.meta = {}
        self._loaded = False
        self._signature = None
        self._loaded_at = None
        self._hashes = {}
        self._fallback_lock = threading.Lock()

    def retrieval_config(self):
        """Retrieval switches that affect measured results."""
        return {
            "k1": self.k1,
            "b": self.b,
            "rrf_k": self.rrf_k,
            "min_fuzzy_score": self.min_fuzzy_score,
            "normalize_diacritics": self.normalize_diacritics,
            "diacritics_fallback": self.diacritics_fallback,
            "include_aliases": self.include_aliases,
            "include_id": self.include_id,
            "include_provenance": self.include_provenance,
            "dedupe_expansion": self.dedupe_expansion,
            "exclude_zero_fuzzy": self.exclude_zero_fuzzy,
            "use_expansion": self.use_expansion,
            "skip_unchanged_expansion": self.skip_unchanged_expansion,
            "use_concepts": self.use_concepts,
            "include_rule_text": self.include_rule_text,
            "use_rule_signal": self.use_rule_signal,
            "rule_signal_top": self.rule_signal_top,
            "rule_signal_rrf_k": self.rule_signal_rrf_k,
            "max_field_chars": self.max_field_chars,
        }

    # -- paths ------------------------------------------------------------
    @property
    def jsonl_path(self):
        return os.path.join(self.data_dir, "gt_full.jsonl")

    @property
    def rules_path(self):
        return os.path.join(self.data_dir, "gt_rules.json")

    @property
    def meta_path(self):
        return os.path.join(self.data_dir, "gt_meta.json")

    def _current_signature(self):
        return {
            p: _file_signature(p)
            for p in (self.jsonl_path, self.rules_path, self.meta_path)
        }

    # -- loading ----------------------------------------------------------
    def _ensure_fresh(self):
        """Reload when the data files changed on disk (freshness guard)."""
        if not self._loaded:
            self.load()
            return
        if self._current_signature() != self._signature:
            self.load()

    def _ensure_loaded(self):
        self._ensure_fresh()

    def reload(self):
        """Force a reload regardless of file signature."""
        self._loaded = False
        return self.load()

    def load(self, jsonl_path=None):
        path = jsonl_path or self.jsonl_path

        entries = []
        id_to_entry = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    entry = json.loads(line)
                    entries.append(entry)
                    id_to_entry[entry["id"]] = entry

        self.entries = entries
        self.id_to_entry = id_to_entry

        if os.path.exists(self.rules_path):
            with open(self.rules_path, encoding="utf-8") as f:
                self.rules = json.load(f)
        else:
            self.rules = []
        self.rules_by_id = {r["id"]: r for r in self.rules}

        self.texts = [
            build_searchable_text(
                e,
                include_aliases=self.include_aliases,
                include_id=self.include_id,
                include_provenance=self.include_provenance,
                include_rule_text=self.include_rule_text,
                rules_by_id=self.rules_by_id,
            )
            for e in self.entries
        ]
        self.fuzzy_texts = [
            fold_text(text) if self._primary_normalized else text.lower()
            for text in self.texts
        ]
        self.bm25 = BM25(k1=self.k1, b=self.b, normalize=self._primary_normalized).fit(
            self.texts
        )
        self.bm25_fallback = None
        self.fuzzy_texts_fallback = []

        self.rule_texts = [build_rule_text(e, self.rules_by_id) for e in self.entries]
        # Rule texts carry Czech diacritics while concept expansion is ASCII;
        # fold both sides so the rule signal is language-symmetric.
        self.rule_bm25 = (
            BM25(k1=self.k1, b=self.b, normalize=True).fit(self.rule_texts)
            if self.use_rule_signal
            else None
        )

        if os.path.exists(self.meta_path):
            with open(self.meta_path, encoding="utf-8") as f:
                self.meta = json.load(f)
        else:
            self.meta = {}

        self._hashes = {
            "dataset_sha256": _sha256(self.jsonl_path),
            "rules_sha256": _sha256(self.rules_path),
        }
        self._loaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._signature = self._current_signature()
        self._loaded = True
        return self

    # -- query ------------------------------------------------------------
    def _rule_ref(self, rule_id):
        rule = self.rules_by_id.get(rule_id)
        if not rule:
            return {"id": rule_id, "title": None, "text": None}
        return {"id": rule_id, "title": rule.get("title"), "text": rule.get("text")}

    @staticmethod
    def _field_documented(entry, field):
        status_key = f"{field}_status"
        status = entry.get(status_key, "documented")
        return status != "not_documented" and bool(
            _field_text(entry.get(field)).strip()
        )

    @classmethod
    def _evidence_status(cls, entry):
        root_ok = cls._field_documented(entry, "root_cause")
        fix_ok = cls._field_documented(entry, "fix")
        if root_ok and fix_ok:
            return "complete"
        if root_ok or fix_ok:
            return "partial"
        return "missing"

    def _allowed_indices(
        self,
        server=None,
        complexity=None,
        status=None,
        root_cause_documented=None,
        fix_documented=None,
    ):
        server_key = fold_text(server).strip() if server else None
        complexity_key = fold_text(complexity).strip() if complexity else None
        status_key = fold_text(status).strip() if status else None
        active = {}
        if server_key:
            active["server"] = server_key
        if complexity_key:
            active["complexity"] = complexity_key
        if status_key:
            active["status"] = status_key
        if root_cause_documented is not None:
            active["root_cause_documented"] = bool(root_cause_documented)
        if fix_documented is not None:
            active["fix_documented"] = bool(fix_documented)
        if not active:
            return None, {}

        allowed = set()
        for idx, entry in enumerate(self.entries):
            if (
                server_key is not None
                and fold_text(entry.get("server", "")).strip() != server_key
            ):
                continue
            if (
                complexity_key is not None
                and fold_text(entry.get("complexity", "")).strip() != complexity_key
            ):
                continue
            if (
                status_key is not None
                and fold_text(entry.get("status", "")).strip() != status_key
            ):
                continue
            if root_cause_documented is not None and self._field_documented(
                entry, "root_cause"
            ) != bool(root_cause_documented):
                continue
            if fix_documented is not None and self._field_documented(
                entry, "fix"
            ) != bool(fix_documented):
                continue
            allowed.add(idx)
        return allowed, active

    def _lexical_candidates(self, query, allowed, index, normalize):
        query_tokens = tokenize(query, normalize=normalize)
        expanded = (
            expand_query(
                query,
                normalize=normalize,
                dedupe=self.dedupe_expansion,
                use_concepts=self.use_concepts,
            )
            if self.use_expansion
            else list(query_tokens)
        )
        has_extra_terms = expanded != query_tokens
        include_expansion = self.use_expansion and (
            has_extra_terms or not self.skip_unchanged_expansion
        )
        res_bm25 = [
            (i, s) for i, s in index.search(query, top_k=None, allowed=allowed) if s > 0
        ]
        res_bm25_exp = []
        if include_expansion:
            res_bm25_exp = [
                (i, s)
                for i, s in index.search(expanded, top_k=None, allowed=allowed)
                if s > 0
            ]
        return res_bm25, res_bm25_exp

    def _ensure_diacritics_fallback(self):
        if self.bm25_fallback is not None:
            return
        with self._fallback_lock:
            if self.bm25_fallback is None:
                self.bm25_fallback = BM25(k1=self.k1, b=self.b, normalize=True).fit(
                    self.texts
                )
                self.fuzzy_texts_fallback = [fold_text(text) for text in self.texts]

    def _rule_candidates(self, query, allowed, index, normalize):
        query_tokens = tokenize(query, normalize=normalize)
        expanded = (
            expand_query(
                query,
                normalize=normalize,
                dedupe=self.dedupe_expansion,
                use_concepts=self.use_concepts,
            )
            if self.use_expansion
            else list(query_tokens)
        )
        terms = (
            expanded if expanded != query_tokens or self.use_expansion else query_tokens
        )
        return [
            (i, s)
            for i, s in index.search(terms, top_k=self.rule_signal_top, allowed=allowed)
            if s > 0
        ]

    def _candidates(self, query, allowed=None):
        normalized = self._primary_normalized
        fuzzy_texts = self.fuzzy_texts
        res_bm25, res_bm25_exp = self._lexical_candidates(
            query, allowed, self.bm25, normalized
        )
        if not res_bm25 and not res_bm25_exp and self.diacritics_fallback:
            self._ensure_diacritics_fallback()
            normalized = True
            fuzzy_texts = self.fuzzy_texts_fallback
            res_bm25, res_bm25_exp = self._lexical_candidates(
                query, allowed, self.bm25_fallback, normalized
            )
        fuzzy_query = fold_text(query) if normalized else query.lower()
        res_seq = search_fuzzy(
            fuzzy_query,
            fuzzy_texts,
            top_k=None,
            min_score=self.min_fuzzy_score,
            allowed=allowed,
            normalize=False,
            exclude_zero=self.exclude_zero_fuzzy,
        )
        res_rule = []
        if self.use_rule_signal:
            res_rule = self._rule_candidates(query, allowed, self.rule_bm25, True)
        return res_bm25, res_bm25_exp, res_seq, res_rule

    def _clip(self, value):
        text = _field_text(value)
        limit = self.max_field_chars
        if limit is None or len(text) <= limit:
            return text, False
        return text[:limit], True

    def _result_item(self, entry, score):
        symptom, symptom_clipped = self._clip(entry.get("symptom", ""))
        root_cause, root_clipped = self._clip(entry.get("root_cause", ""))
        fix, fix_clipped = self._clip(entry.get("fix", ""))
        provenance, provenance_clipped = self._clip(entry.get("provenance", ""))
        truncated_fields = [
            name
            for name, clipped in (
                ("symptom", symptom_clipped),
                ("root_cause", root_clipped),
                ("fix", fix_clipped),
                ("provenance", provenance_clipped),
            )
            if clipped
        ]
        root_status = entry.get("root_cause_status")
        if root_status is None:
            root_status = (
                "documented"
                if self._field_documented(entry, "root_cause")
                else "not_documented"
            )
        fix_status = entry.get("fix_status")
        if fix_status is None:
            fix_status = (
                "documented"
                if self._field_documented(entry, "fix")
                else "not_documented"
            )
        return {
            "id": entry["id"],
            "score": round(score, 4),
            "symptom": symptom,
            "root_cause": root_cause,
            "root_cause_status": root_status,
            "root_cause_ref": entry.get("root_cause_ref"),
            "fix": fix,
            "fix_status": fix_status,
            "fix_ref": entry.get("fix_ref"),
            "provenance": provenance or None,
            "evidence_status": self._evidence_status(entry),
            "server": entry.get("server", ""),
            "tags": entry.get("tags", []),
            "rule": entry.get("rule", ""),
            "rule_title": (self.rules_by_id.get(entry.get("rule", "")) or {}).get(
                "title"
            ),
            "truncated_fields": truncated_fields,
        }

    def search(
        self,
        query,
        top_k=5,
        server=None,
        complexity=None,
        status=None,
        root_cause_documented=None,
        fix_documented=None,
    ):
        """Search the catalog.

        Returns a dict:
            matched  — False when nothing shares a token with the query
            reason   — machine-readable abstention reason (None when matched)
            query    — echo of the query
            filters  — active metadata/evidence filters
            count    — number of returned results
            results  — list of hits (empty when abstained)
        """
        self._ensure_loaded()
        query = (query or "").strip()
        top_k = min(max(int(top_k), 1), 20)

        if not query:
            return {
                "matched": False,
                "reason": REASON_EMPTY_QUERY,
                "query": query,
                "filters": {},
                "count": 0,
                "results": [],
            }

        allowed, filters = self._allowed_indices(
            server=server,
            complexity=complexity,
            status=status,
            root_cause_documented=root_cause_documented,
            fix_documented=fix_documented,
        )
        if allowed is not None and not allowed:
            return {
                "matched": False,
                "reason": REASON_NO_FILTER_MATCH,
                "query": query,
                "filters": filters,
                "count": 0,
                "results": [],
            }

        res_bm25, res_bm25_exp, res_seq, res_rule = self._candidates(
            query, allowed=allowed
        )

        # Abstention gate: no lexical overlap at all -> say so instead of
        # returning the first N entries in catalog order (1/(60+rank) noise).
        # Rule-text signal never opens the gate on its own.
        if not res_bm25 and not res_bm25_exp:
            return {
                "matched": False,
                "reason": REASON_NO_TOKEN_OVERLAP,
                "query": query,
                "filters": filters,
                "count": 0,
                "results": [],
            }

        signals = [res_bm25]
        if res_bm25_exp:
            signals.append(res_bm25_exp)
        signals.append(res_seq)
        fused = rrf_fusion(signals, k=self.rrf_k)
        if res_rule:
            rule_fused = rrf_fusion([res_rule], k=self.rule_signal_rrf_k)
            fused = rrf_fusion(
                [
                    [
                        (idx, 1.0 / (self.rrf_k + rank))
                        for rank, (idx, _) in enumerate(fused, 1)
                    ],
                    [
                        (idx, 1.0 / (self.rule_signal_rrf_k + rank))
                        for rank, (idx, _) in enumerate(rule_fused, 1)
                    ],
                ],
                k=0,
            )

        results = [
            self._result_item(self.entries[idx], score) for idx, score in fused[:top_k]
        ]

        return {
            "matched": bool(results),
            "reason": None,
            "query": query,
            "filters": filters,
            "count": len(results),
            "results": results,
        }

    def get_entry(self, entry_id):
        self._ensure_loaded()
        entry = self.id_to_entry.get(entry_id)
        if entry is None:
            return {"error": f"Entry {entry_id} not found"}

        detail = dict(entry)
        rule_ids = [entry.get("rule")] + list(entry.get("rules_secondary", []) or [])
        detail["rule_details"] = [self._rule_ref(r) for r in rule_ids if r]
        return detail

    def _sorted_rules(self):
        self._ensure_loaded()
        counts = Counter(e.get("rule", "unknown") for e in self.entries)
        out = []
        for rule in self.rules:
            item = dict(rule)
            item["count"] = counts.get(rule["id"], rule.get("count", 0))
            out.append(item)
        out.sort(key=lambda r: (-r.get("count", 0), _rule_sort_key(r["id"])))
        return out

    def list_rules(self):
        """Full rule catalog: text, title and usage count per rule."""
        return self._sorted_rules()

    def list_rules_page(self, limit=15, offset=0, include_text=True):
        """Paginated rule catalog for bounded MCP responses."""
        rules = self._sorted_rules()
        limit = min(max(int(limit), 1), 100)
        offset = max(int(offset), 0)
        page = rules[offset : offset + limit]
        items = []
        for rule in page:
            item = dict(rule)
            if not include_text:
                text = str(item.pop("text", ""))
                item["text_chars"] = len(text)
            items.append(item)
        next_offset = offset + len(items) if offset + len(items) < len(rules) else None
        return {
            "total": len(rules),
            "offset": offset,
            "limit": limit,
            "returned": len(items),
            "has_more": next_offset is not None,
            "next_offset": next_offset,
            "rules": items,
        }

    def stats(self):
        self._ensure_loaded()
        servers = Counter(e.get("server", "unknown") for e in self.entries)
        root_documented = sum(
            1 for e in self.entries if self._field_documented(e, "root_cause")
        )
        fix_documented = sum(
            1 for e in self.entries if self._field_documented(e, "fix")
        )
        provenance_documented = sum(
            1 for e in self.entries if str(e.get("provenance") or "").strip()
        )
        evidence = Counter(self._evidence_status(e) for e in self.entries)
        return {
            "total_entries": len(self.entries),
            "servers": dict(servers),
            "unique_rules": len({e.get("rule") for e in self.entries}),
            "rules_catalog": len(self.rules),
            "entries_with_root_cause": root_documented,
            "entries_root_cause_not_documented": len(self.entries) - root_documented,
            "entries_with_fix": fix_documented,
            "fixes_not_documented": len(self.entries) - fix_documented,
            "entries_with_provenance": provenance_documented,
            "entries_missing_provenance": len(self.entries) - provenance_documented,
            "evidence_complete": evidence.get("complete", 0),
            "evidence_partial": evidence.get("partial", 0),
            "evidence_missing": evidence.get("missing", 0),
            "data_version": self.data_version(),
        }

    def data_version(self):
        """Identity of the data currently in memory — quote this with any metric."""
        self._ensure_loaded()
        return {
            "entries": len(self.entries),
            "rules": len(self.rules),
            "source_version": self.meta.get("source_version"),
            "dataset_sha256": self._hashes.get("dataset_sha256"),
            "rules_sha256": self._hashes.get("rules_sha256"),
            "loaded_at": self._loaded_at,
        }


def _rule_sort_key(rule_id):
    m = re.match(r"^P(?:-GCP-)?(\d+)$", rule_id)
    if not m:
        return (1, 0, rule_id)
    return (0 if not rule_id.startswith("P-GCP") else 1, int(m.group(1)), "")
