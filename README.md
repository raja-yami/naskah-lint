# NaskahLint — Evidence-First Academic Writing & Citation Auditor

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-1006%20passing%20(96%25%20cov)-brightgreen.svg)](tests/)

> **Bahasa Indonesia:** Dokumentasi lengkap berbahasa Indonesia (termasuk panduan rinci dan riwayat versi) tersedia di [docs/README.id.md](docs/README.id.md).

**NaskahLint** (*naskah* = *manuscript* in Indonesian) is an **ESLint-style diagnostic coach for academic writing** (theses, term papers, and lab reports) built for the **AI + Education** track at **ForgeHacks December 2026**.

Instead of rewriting paragraphs for students—which erases their voice and risks hallucinated citations—NaskahLint combines deterministic citation/source checks with an **evidence-first AI Socratic coach** that cites exact PDF pages and explicitly **abstains (`ABSTAIN`)** when evidence is missing or ambiguous.

---

## ForgeHacks December 2026: Existing Base vs. Built Here

To stay transparent with the hackathon rules, here is the exact split between our pre-existing foundation and what was built during ForgeHacks:

| Scope | What's Included |
| --- | --- |
| **Pre-Existing Base (`v0.3.0`)** | Deterministic CLI (`naskah-lint`), YAML rule profiles (`skripsi`, `makalah`, `laporan_praktikum`), bilingual ID/EN style rules, Markdown/DOCX/text-PDF parsers, Crossref & OpenAlex DOI verification with SQLite cache, incremental local PDF indexer (SQLite FTS5 + BM25 fallback), and 1,006 unit tests (96% line coverage, clean `ruff` & `mypy`). |
| **Built at ForgeHacks Dec 2026** | Activated `ClaimAuditor` (`--semantic`) orchestration with remote LLM Socratic coaching and calibrated `ABSTAIN` fallback; bundled `rules/` via `importlib.resources` (fixing wheel distribution outside the repo); added explicit coverage warnings for textless PDFs; added English HTML report output and a reproducible English demo fixture. |

<!-- TODO(Kiro): Sesuaikan baris "Built at ForgeHacks Dec 2026" di atas agar 100% cocok dengan fitur/UI yang benar-benar jadi di-merge sebelum submit. -->

---

## Quickstart (Run in 60 Seconds)

### 1. Install
Requires **Python 3.11+**.

```bash
git clone https://github.com/raja-yami/naskah-lint.git
cd naskah-lint
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\Activate.ps1
pip install -e .
```

### 2. Run a Deterministic Audit (100% Offline)
Checks style patterns, citation–bibliography sync (`CITE-*`), and uncited empirical claims (`GROUND-001`) on `.md`, `.docx`, or text-based `.pdf` files:

```bash
naskah-lint check tests/fixtures/sample_slop.md --profile makalah --html report.html
```

### 3. Run Full Evidence-First Audit + AI Socratic Coach (`--semantic`)
Indexes your local reference PDFs into SQLite (FTS5/BM25), verifies quotes/numbers against source PDFs, and runs the AI Socratic coach on cited claims:

<!-- TODO(Kiro): Ganti path fixture demo, nama flag (--report-lang en / --semantic / --max-claims), dan environment variable API remote sesuai implementasi final. -->
```bash
export NASKAH_LINT_LLM_API_KEY="your-api-key"
naskah-lint check demo/sample_paper_en.md \
  --refs-dir demo/refs \
  --semantic \
  --report-lang en \
  --html demo_report.html \
  --json demo_report.json
```

**Expected Output:**
- Terminal summary (`Rich`) listing `ERROR`, `WARNING`, `INFO`, and `ABSTAIN` items with exact line/paragraph/page locations.
- Standalone `demo_report.html` showing side-by-side claim cards, retrieved PDF page snippets, and Socratic revision questions.

---

## Why Evidence-First AI? (Handling Model Failures)

Most AI writing assistants force confident answers even when they have no access to the underlying source. During our earlier local pilot with `Qwen3` (`cjv3` JSON contract), we measured a critical gap between **format compliance** and **factual accuracy**:

- **Structured Output Validity:** $81.7\%$
- **Verdict Accuracy on $V_{\text{real}}$:** $0 / 10$

Rather than hiding this failure, NaskahLint's architecture treats abstention as a first-class feature:

```text
Manuscript (.md/.docx/.pdf)
   │
   ├─► Layer 1 (Deterministic): Citation Sync (CITE-*), Style Rules, DOI Check (Crossref/OpenAlex)
   ├─► Layer 2 (Local Retrieval): SQLite FTS5 / BM25 over ./refs/*.pdf (Quotes & Numbers)
   └─► Layer 3 (AI Socratic Coach, --semantic):
          ├─ Weak retrieval / ambiguous PDF? ──► Explicit ABSTAIN (never guesses)
          └─ Candidate pages found? ───────────► Page-cited Socratic revision questions
```

---

## Feature Status Matrix

| Feature | Command / Flag | Network | Status |
| --- | --- | --- | --- |
| Style, Citation Sync & Self-Audit (`CITE-*`, `GROUND-001`, `SIM-001`) | `naskah-lint check <file>` | Offline | Active |
| DOI & Metadata Verification (`BIB-*`) | `check --online` / `verify-refs --online` | Crossref & OpenAlex (metadata only) | Active |
| Local PDF Indexing & Grounding (`GROUND-003`, `GROUND-004`, `SIM-002`) | `index-refs` / `check --refs-dir <dir>` | Offline | Active |
| AI Evidence-First Socratic Coach (`CLAIM-*` + `ABSTAIN`) | `check --refs-dir <dir> --semantic` | Remote LLM (opt-in) | Active (ForgeHacks) |
| OCR for Scanned PDFs, Full LaTeX Parser, Formula Verification | — | — | Roadmap |

<!-- TODO(Kiro): Pastikan status & nama flag di tabel ini sinkron dengan output `naskah-lint --help`. -->

---

## Project Structure & Documentation

```text
naskah-lint/
├── docs/               # Architecture, limitations, and full Indonesian README
├── src/naskah_lint/rules/  # Bundled YAML style & grounding rules (id/, en/, profiles/), shipped as package data
├── src/naskah_lint/    # Parsers, analyzers, SQLite FTS5/BM25 storage, LLM client, reporters
├── scripts/            # Evaluation & multi-corpus helper scripts
└── tests/              # 1,006+ unit tests & fixtures
```

- [Architecture & Data Contracts](docs/architecture.md)
- [Known Limitations & Calibration](docs/limitations.md)
- [Full Indonesian Documentation](docs/README.id.md)
- [Contributing Guide](CONTRIBUTING.md)

## License

MIT License — see [LICENSE](LICENSE) for details.