"""Retriever leksikal untuk klaim (``claim_retrieval``).

Fase 2b v0.4: blok bangun internal, belum terhubung ke CLI/pipeline; tidak ada LLM dan tidak
ada vonis. Parameter default adalah nilai awal yang akan dikalibrasi.

``LexicalRetriever`` mengambil bukti dari PDF sumber (``RefsIndex``) untuk satu klaim:
kueri dari penanda netral bahasa (angka, akronim, nama diri) dan istilah konten, fusi peringkat
RRF, gerbang relevansi, serta penalti peringkat untuk potongan back matter / mirip daftar
pustaka. Status hasil hanya ``ok``/``empty``/``error``. Nilai ``reason``: "", "no_sources",
"no_query", "no_hits", "below_relevance", "cross_lingual_no_query", "index_error".
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from naskah_lint.analyzers.abstract_grounding import excluded_name_words, neutral_markers
from naskah_lint.analyzers.claim_triage import ClaimCandidate
from naskah_lint.analyzers.similarity import merge_chunk_texts
from naskah_lint.langdetect import AUTO, detect_language
from naskah_lint.storage.refs_index import ChunkHit, RefsIndex, StoredChunk
from naskah_lint.textutils import normalize_ws, search_tokens

_PAREN_CITE = re.compile(r"\([^()]*\d{4}[^()]*\)")
_NUM_CITE = re.compile(r"\[\d[\d,\s\-]*\]")
_NUMERIC = re.compile(r"^\d[\d.,]*$")
_DECIMAL = re.compile(r"^(\d+)([.,])(\d+)$")
_INTEGER = re.compile(r"^\d+$")

_STOPWORDS: frozenset[str] = frozenset(
    {
        # Indonesia
        "yang", "dan", "dari", "untuk", "dengan", "pada", "adalah", "ini", "itu", "tidak",
        "dalam", "atau", "akan", "juga", "oleh", "sebagai", "karena", "dapat", "bahwa", "serta",
        "telah", "para", "antara", "lebih", "sudah", "saat", "sehingga", "terhadap", "tersebut",
        "merupakan", "dilakukan", "menjadi", "masih", "bagi", "hanya", "setiap",
        "secara", "sangat", "banyak", "beberapa", "namun", "tetapi", "ketika", "setelah",
        "sebelum", "melalui", "yaitu", "yakni", "seperti", "maka", "lain",
        # English
        "that", "this", "with", "from", "have", "been", "were", "which", "their", "these",
        "those", "than", "also", "such", "between", "into", "when", "where", "while", "there",
        "about", "more", "most", "some", "other", "only", "both", "each", "will", "would",
        "could", "should", "being", "they", "them", "then", "what", "who", "whom", "does",
        "your", "over", "under", "after", "before", "because", "however", "although",
    }
)  # fmt: skip

_BACK_TITLE = (
    r"references|bibliography|daftar\s+pustaka|daftar\s+rujukan|acknowledg(?:e?ments?)|"
    r"ucapan\s+terima\s+kasih|credit\s+authorship\s+contribution\s+statement|"
    r"declaration\s+of\s+competing\s+interests?|declaration\s+of\s+interests?|"
    r"conflicts?\s+of\s+interests?|funding|data\s+availability(?:\s+statement)?|"
    r"lampiran|appendices|appendix"
)
_BACK_HEADING = re.compile(
    r"^[ \t]*(?:(?:\d{1,2}\.?|[IVX]{1,4}\.)[ \t]*)?(?P<title>" + _BACK_TITLE + r")\b(?P<rest>.*)$",
    re.IGNORECASE,
)
_BACK_PUNCT_ONLY = re.compile(r"^[\s:.\-–]*$")
_APPENDIX_TITLE = re.compile(r"^(?:lampiran|appendices|appendix)$", re.IGNORECASE)
# Pengenal lampiran (peka huruf besar/kecil): satu huruf kapital, 1-2 digit, atau angka Romawi
# kapital; opsional tanda baca, lalu judul pendek (<= 40 karakter) yang tidak diawali huruf kecil.
_APPENDIX_REST = re.compile(
    r"^\s+(?:[A-Z]|\d{1,2}|[IVXLCDM]+)(?![A-Za-z0-9])[\s:.\-–)]*(?P<name>.{0,40})$"
)
_CAP_WORD = r"[A-ZÀ-ÖØ-Þ][^\W\d_]*(?:['’\-][^\W\d_]+)*"
_NARRATIVE_CITE = re.compile(
    r"(?<![^\W\d_])(?P<names>"
    + _CAP_WORD
    + r"(?:(?:[ \t]+(?:dan|and|&)[ \t]+|[ \t]+)"
    + _CAP_WORD
    + r"){0,2}"
    + r"(?:,?[ \t]+(?:et[ \t]+al\.?|dkk\.?))?)"
    + r",?[ \t]*\(\d{4}[a-z]?\)"
)
_KEY_YEAR = re.compile(r"\d{4}[a-z]?$")
_REF_PATTERNS = re.compile(
    r"doi\.org|doi:|(?:19|20)\d\d[a-z]?[).,]|et al\.|\bpp\.|\bvol\.",
    re.IGNORECASE,
)

Flag = Literal["back_matter", "reference_like"]
_MAX_CHUNK_CACHE = 16


@dataclass(frozen=True)
class Evidence:
    """Satu bukti: jendela teks di sekitar potongan yang cocok, dengan skor setelah penalti."""

    doc_id: int
    chunk_id: int
    ord: int
    path: str
    page_start: int | None
    page_end: int | None
    text: str
    score: float
    flags: tuple[str, ...]


@dataclass(frozen=True)
class RetrievalResult:
    """Hasil pengambilan bukti. ``reason`` kosong bila ``status == "ok"``."""

    status: Literal["ok", "empty", "error"]
    reason: str
    evidence: tuple[Evidence, ...]
    queries: tuple[str, ...]
    warnings: tuple[str, ...]


class Retriever(Protocol):
    """Antarmuka pengambil bukti."""

    name: str

    def retrieve(
        self, claim: ClaimCandidate, doc_ids: Sequence[int], *, top_k: int
    ) -> RetrievalResult:
        """Ambil bukti untuk ``claim`` dari dokumen ``doc_ids``."""
        ...


class QueryTranslator(Protocol):
    """Penerjemah kueri untuk kasus lintas bahasa (belum ada implementasi)."""

    def translate(self, text: str, target_lang: str) -> str | None:
        """Terjemahkan ``text`` ke ``target_lang``; ``None``/kosong bila tidak bisa."""
        ...


def rrf_fuse(rankings: Sequence[Sequence[int]], *, k: int = 60) -> dict[int, float]:
    """Reciprocal Rank Fusion: skor = jumlah ``1/(k + peringkat_berbasis_1)`` per daftar."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for position, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + position)
    return scores


def query_number_variants(raw: str) -> tuple[str, ...]:
    """Varian penulisan angka: pemisah desimal titik/koma dan pemisah ribuan (bilangan >= 1000)."""
    variants: list[str] = [raw]
    decimal = _DECIMAL.match(raw)
    if decimal:
        other = "." if decimal.group(2) == "," else ","
        variants.append(f"{decimal.group(1)}{other}{decimal.group(3)}")
    elif _INTEGER.match(raw) and int(raw) >= 1000:
        dotted = f"{int(raw):,}".replace(",", ".")
        variants.extend([dotted, f"{int(raw):,}"])
    return tuple(dict.fromkeys(variants))


def reference_density(text: str) -> float:
    """Jumlah pola referensi per 1000 karakter (DOI, tahun, ``et al.``, ``pp.``, ``vol.``)."""
    if not text:
        return 0.0
    return len(_REF_PATTERNS.findall(text)) * 1000.0 / len(text)


def find_back_matter_heading(
    chunks: Sequence[StoredChunk], *, min_fraction: float
) -> tuple[int, str] | None:
    """``(ord, baris judul)`` potongan pertama (di/setelah ``min_fraction``) berjudul back matter.

    Judul harus di awal baris (potongan tanpa newline tidak menghasilkan anchor). Sisa baris
    setelah judul harus kosong/hanya tanda baca, atau (khusus Appendix/Lampiran) berupa pengenal
    pendek dengan judul pendek yang tidak diawali huruf kecil, atau kata judulnya seluruhnya huruf
    kapital (mis. ``REFERENCES [1] A. Author``). Baris judul dipangkas maksimal 80 karakter.
    """
    total = len(chunks)
    for index, chunk in enumerate(chunks):
        if index < min_fraction * total or "\n" not in chunk.text:
            continue
        for line in chunk.text.split("\n"):
            match = _BACK_HEADING.match(line)
            if match is None:
                continue
            if _is_heading_line(line, match):
                return chunk.ord, line.strip()[:80]
    return None


def find_back_matter_anchor(chunks: Sequence[StoredChunk], *, min_fraction: float) -> int | None:
    """``ord`` potongan pertama dengan judul back matter (aturan: ``find_back_matter_heading``)."""
    found = find_back_matter_heading(chunks, min_fraction=min_fraction)
    return None if found is None else found[0]


def _sample_chunks(chunks: Sequence[StoredChunk], sample_chars: int) -> str:
    """Gabungkan teks potongan (dipisah spasi) berurutan sampai ``sample_chars``, lalu potong."""
    if sample_chars <= 0:
        return ""
    parts: list[str] = []
    length = 0
    for chunk in chunks:
        if parts:
            length += 1
        parts.append(chunk.text)
        length += len(chunk.text)
        if length >= sample_chars:
            break
    return " ".join(parts)[:sample_chars]


def detect_document_language(
    chunks: Sequence[StoredChunk],
    *,
    sample_chars: int = 6000,
    min_words: int = 20,
    anchor_min_fraction: float = 0.4,
) -> str:
    """Deteksi bahasa dokumen dari isi tubuh, bukan halaman awal atau daftar pustaka.

    Halaman awal jurnal Indonesia sering memuat abstrak dwibahasa (EN+ID) yang membuat detektor
    berbasis halaman awal menghasilkan ``"auto"``, sedangkan bagian akhir (daftar pustaka/back
    matter) kerap didominasi judul rujukan berbahasa Inggris. Fungsi ini mengurutkan potongan
    menurut ``ord``, membuang potongan di/setelah anchor back matter, menyampel pita tengah
    tubuh terlebih dahulu, lalu jatuh ke seluruh tubuh dari awal bila pita tengah ``"auto"``.
    """
    ordered = sorted(chunks, key=lambda chunk: chunk.ord)
    if not ordered:
        return AUTO
    anchor = find_back_matter_heading(ordered, min_fraction=anchor_min_fraction)
    body = [chunk for chunk in ordered if chunk.ord < anchor[0]] if anchor is not None else ordered
    if not body:
        return AUTO
    total = len(body)
    start = total // 4
    end = max(start + 1, (3 * total + 3) // 4)
    middle = detect_language(_sample_chunks(body[start:end], sample_chars), min_words=min_words)
    if middle != AUTO:
        return middle
    return detect_language(_sample_chunks(body, sample_chars), min_words=min_words)


def _is_heading_line(line: str, match: re.Match[str]) -> bool:
    """Apakah baris dengan judul back matter ``match`` berdiri sebagai judul (bukan kalimat)."""
    rest = match.group("rest")
    if _BACK_PUNCT_ONLY.match(rest):
        return True
    if match.group("title").isupper():
        return True
    if _APPENDIX_TITLE.match(match.group("title")):
        appendix = _APPENDIX_REST.match(rest.rstrip())
        if appendix is not None:
            name = appendix.group("name").strip()
            return not name or not name[0].islower()
    return False


def _key_names(keys: Sequence[str]) -> set[str]:
    """Nama penulis dari kunci sitasi (``sari2020`` -> ``sari``); kunci tak beralfabet diabaikan."""
    names: set[str] = set()
    for key in keys:
        base = _KEY_YEAR.sub("", key.strip().lower())
        if len(base) >= 2 and base.isalpha():
            names.update(excluded_name_words({base}))
    return names


def _narrative_names(text: str) -> set[str]:
    """Nama kapital tepat sebelum ``(YYYY)``: "Sari (2020)", "Sari dan Putra (2020)", dst."""
    names: set[str] = set()
    for match in _NARRATIVE_CITE.finditer(text):
        names.update(excluded_name_words({match.group("names")}))
    return names


def _strip_citations(text: str) -> tuple[str, set[str]]:
    """Hapus sitasi; kembalikan teks bersih dan kata-kata nama di dalam sitasi kurung."""
    names: set[str] = set()
    for match in _PAREN_CITE.finditer(text):
        names.update(excluded_name_words({match.group(0).strip("()")}))
    cleaned = _NUM_CITE.sub(" ", _PAREN_CITE.sub(" ", text))
    return normalize_ws(cleaned), names


def _content_terms(text: str, limit: int, exclude: frozenset[str] = frozenset()) -> list[str]:
    """Istilah konten unik (>= 4 huruf, bukan stopword/angka/``exclude``), maksimal ``limit``."""
    seen: dict[str, None] = {}
    for token in search_tokens(text):
        if len(token) < 4 or token in _STOPWORDS or token in exclude or _NUMERIC.match(token):
            continue
        seen.setdefault(token, None)
        if len(seen) >= limit:
            break
    return list(seen)


def claim_language(claim: ClaimCandidate) -> str:
    """Bahasa efektif klaim untuk ``LexicalRetriever`` dan alat ukur.

    Mendeteksi bahasa dari teks klaim tanpa sitasi (``min_words=4``); bila hasilnya
    ``"auto"`` dan ``claim.lang`` adalah ``"id"``/``"en"``, memakai ``claim.lang`` sebagai
    hint tanpa menimpa deteksi tegas.
    """
    stripped, _ = _strip_citations(claim.text)
    detected = detect_language(stripped, min_words=4)
    if detected == AUTO and claim.lang in {"id", "en"}:
        return claim.lang
    return detected


def neutral_query_tokens(claim: ClaimCandidate) -> list[str]:
    """Token kueri netral bahasa untuk ``LexicalRetriever`` dan alat ukur.

    Mengecualikan nama penulis dari sitasi kurung, kunci sitasi, dan sitasi naratif; angka
    diperluas ke varian pemisah desimal/ribuan, akronim dipertahankan, nama diri ditokenisasi,
    lalu dideduplikasi berurutan secara deterministik.
    """
    stripped, cite_names = _strip_citations(claim.text)
    cite_names = cite_names | _key_names(claim.keys) | _narrative_names(claim.text)
    neutral: list[str] = []
    for marker in sorted(neutral_markers(stripped, cite_names)):
        kind, _, value = marker.partition(":")
        if kind == "num":
            neutral.extend(query_number_variants(value))
        elif kind == "acr":
            neutral.append(value)
        elif kind == "name":
            neutral.extend(search_tokens(value))
    return list(dict.fromkeys(neutral))


class LexicalRetriever:
    """Retriever leksikal 100% lokal di atas ``RefsIndex`` (tanpa LLM, tanpa vonis).

    Default parameter adalah nilai awal yang akan dikalibrasi: ``back_matter_penalty=0.3``,
    ``anchor_min_fraction=0.4``, ``rrf_k=60``, ``candidate_multiplier=3``, ``window_radius=1``,
    ``max_window_chars=4000``, ``min_content_overlap=2``, ``ref_density_threshold=6.0`` (pola
    per 1000 karakter), ``max_content_terms=24``, ``doc_lang_sample_chars=6000``. Bahasa klaim
    dideteksi per klaim terlebih dahulu; bila hasilnya ``"auto"``, ``claim.lang``
    (``"id"``/``"en"``) dipakai sebagai hint tanpa pernah menimpa deteksi tegas.
    """

    name = "lexical"

    def __init__(
        self,
        index: RefsIndex,
        *,
        translator: QueryTranslator | None = None,
        back_matter_penalty: float = 0.3,
        anchor_min_fraction: float = 0.4,
        rrf_k: int = 60,
        candidate_multiplier: int = 3,
        window_radius: int = 1,
        max_window_chars: int = 4000,
        min_content_overlap: int = 2,
        ref_density_threshold: float = 6.0,
        max_content_terms: int = 24,
        doc_lang_sample_chars: int = 6000,
        use_anchor: bool = True,
    ) -> None:
        if not 0.0 <= back_matter_penalty <= 1.0:
            raise ValueError("back_matter_penalty harus berada di antara 0.0 dan 1.0")
        self.index = index
        self.translator = translator
        self.back_matter_penalty = back_matter_penalty
        self.anchor_min_fraction = anchor_min_fraction
        self.rrf_k = rrf_k
        self.candidate_multiplier = candidate_multiplier
        self.window_radius = window_radius
        self.max_window_chars = max_window_chars
        self.min_content_overlap = min_content_overlap
        self.ref_density_threshold = ref_density_threshold
        self.max_content_terms = max_content_terms
        self.doc_lang_sample_chars = doc_lang_sample_chars
        self.use_anchor = use_anchor
        self._doc_lang: dict[int, str] = {}
        self._chunk_cache: dict[int, list[StoredChunk]] = {}

    # ---- bantuan internal ------------------------------------------------------------------
    def _doc_language(self, doc_id: int) -> str:
        if doc_id not in self._doc_lang:
            self._doc_lang[doc_id] = detect_document_language(
                self._chunks(doc_id),
                sample_chars=self.doc_lang_sample_chars,
                anchor_min_fraction=self.anchor_min_fraction,
            )
        return self._doc_lang[doc_id]

    def _chunks(self, doc_id: int) -> list[StoredChunk]:
        cached = self._chunk_cache.get(doc_id)
        if cached is None:
            cached = self.index.chunks_for_doc(doc_id)
            if len(self._chunk_cache) >= _MAX_CHUNK_CACHE:
                self._chunk_cache.pop(next(iter(self._chunk_cache)))
            self._chunk_cache[doc_id] = cached
        return cached

    def _flags(self, doc_id: int) -> tuple[int | None, dict[int, Flag]]:
        chunks = self._chunks(doc_id)
        anchor = (
            find_back_matter_anchor(chunks, min_fraction=self.anchor_min_fraction)
            if self.use_anchor
            else None
        )
        flags: dict[int, Flag] = {}
        for chunk in chunks:
            if anchor is not None:
                if chunk.ord >= anchor:
                    flags[chunk.chunk_id] = "back_matter"
            elif reference_density(chunk.text) >= self.ref_density_threshold:
                flags[chunk.chunk_id] = "reference_like"
        return anchor, flags

    def _window(self, hit: ChunkHit) -> tuple[str, int | None, int | None]:
        window = self.index.chunk_window(hit.doc_id, hit.ord, radius=self.window_radius)
        if not window:
            return hit.text[: self.max_window_chars], hit.page_start, hit.page_end
        text = merge_chunk_texts(window)[: self.max_window_chars]
        starts = [c.page_start for c in window if c.page_start is not None]
        ends = [c.page_end for c in window if c.page_end is not None]
        return text, (min(starts) if starts else None), (max(ends) if ends else None)

    # ---- API publik ------------------------------------------------------------------------
    def retrieve(
        self, claim: ClaimCandidate, doc_ids: Sequence[int], *, top_k: int
    ) -> RetrievalResult:
        """Ambil hingga ``top_k`` bukti per dokumen; tidak pernah melempar karena galat indeks."""
        if not doc_ids:
            return RetrievalResult("empty", "no_sources", (), (), ())
        warnings: list[str] = []
        queries: list[str] = []
        try:
            return self._retrieve(claim, sorted(set(doc_ids)), top_k, queries, warnings)
        except Exception as exc:  # galat indeks tidak boleh keluar sebagai exception
            warnings.append(f"index_error: {type(exc).__name__}: {exc}")
            return RetrievalResult(
                "error", "index_error", (), tuple(dict.fromkeys(queries)), tuple(warnings)
            )

    def _retrieve(
        self,
        claim: ClaimCandidate,
        doc_ids: list[int],
        top_k: int,
        queries: list[str],
        warnings: list[str],
    ) -> RetrievalResult:
        stripped, cite_names = _strip_citations(claim.text)
        cite_names = cite_names | _key_names(claim.keys) | _narrative_names(claim.text)
        claim_lang = claim_language(claim)
        neutral = neutral_query_tokens(claim)
        content = _content_terms(stripped, self.max_content_terms, frozenset(cite_names))

        translations: dict[str, list[str]] = {}
        # per dokumen: (daftar kueri, istilah konten untuk gerbang)
        plans: dict[int, tuple[list[str], list[str]]] = {}
        cross_seen = False
        for doc_id in doc_ids:
            doc_lang = self._doc_language(doc_id)
            cross = AUTO not in (claim_lang, doc_lang) and claim_lang != doc_lang
            if not cross:
                parts = neutral + [t for t in content if t not in neutral]
                plans[doc_id] = ([" ".join(parts)] if parts else [], content)
                continue
            cross_seen = True
            if doc_lang not in translations:
                translations[doc_lang] = self._translate(stripped, doc_lang, warnings)
            terms = translations[doc_lang]
            doc_queries = [q for q in (" ".join(neutral), " ".join(terms)) if q]
            plans[doc_id] = (list(dict.fromkeys(doc_queries)), terms)

        for doc_queries, _ in plans.values():
            queries.extend(doc_queries)
        if not any(doc_queries for doc_queries, _ in plans.values()):
            reason = "cross_lingual_no_query" if cross_seen else "no_query"
            return RetrievalResult("empty", reason, (), (), tuple(warnings))

        neutral_set = set(neutral)
        any_hit = False
        evidence: list[Evidence] = []
        for doc_id in doc_ids:
            doc_queries, terms = plans[doc_id]
            if not doc_queries:
                continue
            limit = self.candidate_multiplier * top_k
            rankings: list[list[int]] = []
            hits: dict[int, ChunkHit] = {}
            for query in doc_queries:
                found = self.index.search(query, limit=limit, doc_ids=[doc_id])
                rankings.append([h.chunk_id for h in found])
                for hit in found:
                    hits.setdefault(hit.chunk_id, hit)
            if not hits:
                continue
            any_hit = True
            fused = rrf_fuse(rankings, k=self.rrf_k)
            term_set = set(terms)
            passed = []
            for chunk_id, hit in hits.items():
                tokens = set(search_tokens(hit.text))
                if tokens & neutral_set or len(tokens & term_set) >= self.min_content_overlap:
                    passed.append(chunk_id)
            if not passed:
                continue
            _, flags = self._flags(doc_id)
            scored: list[tuple[float, int]] = []
            for chunk_id in passed:
                penalty = self.back_matter_penalty if chunk_id in flags else 1.0
                scored.append((fused[chunk_id] * penalty, chunk_id))
            scored.sort(key=lambda item: (-item[0], item[1]))
            for score, chunk_id in scored[:top_k]:
                hit = hits[chunk_id]
                text, page_start, page_end = self._window(hit)
                flag = flags.get(chunk_id)
                evidence.append(
                    Evidence(
                        doc_id=doc_id,
                        chunk_id=chunk_id,
                        ord=hit.ord,
                        path=hit.path,
                        page_start=page_start,
                        page_end=page_end,
                        text=text,
                        score=score,
                        flags=(flag,) if flag else (),
                    )
                )

        unique_queries = tuple(dict.fromkeys(queries))
        if not any_hit:
            return RetrievalResult("empty", "no_hits", (), unique_queries, tuple(warnings))
        if not evidence:
            return RetrievalResult("empty", "below_relevance", (), unique_queries, tuple(warnings))
        return RetrievalResult("ok", "", tuple(evidence), unique_queries, tuple(warnings))

    def _translate(self, text: str, target_lang: str, warnings: list[str]) -> list[str]:
        if self.translator is None:
            return []
        try:
            translated = self.translator.translate(text, target_lang)
        except Exception as exc:  # penerjemah gagal: lanjut dengan kueri netral
            warnings.append(f"translator_error: {type(exc).__name__}: {exc}")
            return []
        if not translated or not translated.strip():
            return []
        tokens = [t for t in search_tokens(translated) if t not in _STOPWORDS]
        return list(dict.fromkeys(tokens))[: self.max_content_terms]
