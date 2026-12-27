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

<!-- TODO(sprint): Milestone 4 mengganti contoh keluaran dengan keluaran nyata dari demo/. -->
Reproducible demo (English draft + two synthetic source PDFs in `demo/`; see `demo/README.md`):

```bash
naskah-lint check demo/sample_paper_en.md --profile makalah --refs-dir demo/refs \
  --semantic --semantic-model llama3.1:8b --report-lang en --html demo_report.html
```

Local model (default, nothing leaves your machine):

```bash
naskah-lint check my_paper.md --refs-dir refs --semantic --semantic-model llama3.1:8b
```

Remote OpenAI-compatible endpoint (explicit opt-in; claim sentences and PDF excerpts are sent to that server):

```bash
export NASKAH_LINT_LLM_API_KEY="your-api-key"   # read from the environment only, never from an argument
naskah-lint check my_paper.md --refs-dir refs --semantic \
  --semantic-provider openai --semantic-model <model> \
  --semantic-base-url https://api.example.com/v1 --semantic-allow-remote \
  --max-claims 10 --semantic-timeout 30 \
  --html report.html --json report.json
```

`--semantic` options: `--semantic-provider` (`ollama` default, or `openai`), `--semantic-model`, `--semantic-base-url`, `--semantic-allow-remote` (required for any non-localhost endpoint), `--max-claims` (default 10), `--semantic-timeout` (seconds per call, default 30), `--semantic-db`. `--report-lang en` (default `id`) switches the terminal and HTML report to English and makes the judge answer in English (prompt variant `cjv3-en`, cached separately from the Indonesian `cjv3`). Without `--semantic` there are zero LLM calls. Findings: `CLAIM-001` contradicted (WARNING), `CLAIM-002` unsupported (INFO), `CLAIM-003` partially supported (INFO), `CLAIM-000` `ABSTAIN (Insufficient Evidence)` (INFO; also used for ambiguous sources, timeouts and endpoint failures). Each finding carries the source file, page range, a verbatim source quote when available, and a Socratic question that asks you to check the source yourself.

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