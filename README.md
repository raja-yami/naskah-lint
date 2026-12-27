# NaskahLint — Evidence-First Academic Writing & Citation Auditor

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-1062%20passing%20(96%25%20cov)-brightgreen.svg)](tests/)

> **Bahasa Indonesia:** Dokumentasi lengkap berbahasa Indonesia (termasuk panduan rinci dan riwayat versi) tersedia di [docs/README.id.md](docs/README.id.md).

**NaskahLint** (*naskah* = *manuscript* in Indonesian) is an **ESLint-style diagnostic coach for academic writing** (theses, term papers, and lab reports) built for the **AI + Education** track at **ForgeHacks December 2026**.

Instead of rewriting paragraphs for students—which erases their voice and risks hallucinated citations—NaskahLint combines deterministic citation/source checks with an **evidence-first AI Socratic coach** that cites exact PDF pages and explicitly **abstains (`ABSTAIN`)** when evidence is missing or ambiguous.

---

## ForgeHacks December 2026: Existing Base vs. Built Here

To stay transparent with the hackathon rules, here is the exact split between our pre-existing foundation and what was built during ForgeHacks:

| Scope | What's Included |
| --- | --- |
| **Pre-Existing Base (`v0.3.0`)** | Deterministic CLI (`naskah-lint`), YAML rule profiles (`skripsi`, `makalah`, `laporan_praktikum`), bilingual ID/EN style rules, Markdown/DOCX/text-PDF parsers, Crossref & OpenAlex DOI verification with SQLite cache, incremental local PDF indexer (SQLite FTS5 + BM25 fallback), and 1,007 unit tests (clean `ruff` & `mypy`). |
| **Built at ForgeHacks Dec 2026** | `ClaimAuditor` wired to `check --semantic` (claim triage, page-cited local retrieval, LLM judge) with `CLAIM-001/002/003` findings, Socratic revision questions, and an `ABSTAIN (Insufficient Evidence)` fallback for missing evidence, ambiguous sources, timeouts and endpoint failures; opt-in remote OpenAI-compatible endpoints (`--semantic-allow-remote`, API key from the environment only) next to local Ollama; an English judge prompt variant `cjv3-en` (cached separately from `cjv3`); `--report-lang en` for terminal and HTML reports with `CLAIM-*` cards; default YAML rules bundled in the package via `importlib.resources` (fixes installs outside the repo); a reproducible English `demo/` fixture; 55 new tests (1062 total). |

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
Indexes your local reference PDFs into SQLite (FTS5/BM25), verifies quotes/numbers against source PDFs, and runs the AI Socratic coach on cited claims. The repository ships a small, fictional, copyright-free fixture in `demo/` (an English draft plus two synthetic source PDFs; see [demo/README.md](demo/README.md)).

#### 3a. Offline run on the demo (no LLM, nothing leaves your machine)

```bash
naskah-lint check demo/sample_paper_en.md --profile makalah --refs-dir demo/refs --report-lang en
```

This reports the citation problem (`CITE-001` for `Nguyen, 2019`) and confirms the quoted passage and sample size of Lee (2021) against the PDF ("Numbers found lexically"). It makes no `CLAIM-*` findings because `--semantic` is off.

#### 3b. With the AI Socratic coach (real run on a remote OpenAI-compatible endpoint)

```bash
export NASKAH_LINT_LLM_API_KEY="<your-api-key>"   # environment only, never passed as an argument
naskah-lint check demo/sample_paper_en.md --profile makalah --refs-dir demo/refs \
  --semantic --semantic-provider openai --semantic-model "gpt-oss-120b" \
  --semantic-base-url https://api.cerebras.ai/v1 --semantic-allow-remote \
  --report-lang en --html demo_report.html --json demo_report.json
```

(PowerShell version: [demo/README.md](demo/README.md).) The run below used the Cerebras OpenAI-compatible endpoint with `gpt-oss-120b` and prompt `cjv3-en`; no API key is stored in the report or the cache. Claim sentences and the retrieved PDF excerpts were sent to that server, which is why `--semantic-allow-remote` is required. The HTML report footer reflects this: it says the report was generated locally with no manuscript text sent only for local runs, and states that excerpts were sent to a remote model provider when `semantic_remote` is true (`id` and `en`).

Actual result (4 findings: 1 `ERROR`, 1 `WARNING`, 2 `ABSTAIN`):

| # | Rule | Location | What the report said |
| --- | --- | --- | --- |
| 1 | `CITE-001` (ERROR) | line 13 | Citation `Nguyen, 2019` appears in the text but is not in the bibliography. |
| 2 | `CLAIM-001` (WARNING, `[CONTRADICTED by source]`) | line 9, `park-2020.pdf` pp. 1-2 | Reason: "The source states caffeine did not improve recall, opposite of the claim." Quote: "Caffeine intake of 200 mg did not improve short-term memory recall compared with placebo (p = 0.41", plus a Socratic question asking the author to check the direction of the effect in the source. |
| 3 | `CLAIM-000` (ABSTAIN) | line 7, `lee-2021.pdf` | "The model or endpoint failed to answer." (fallback after an endpoint/model failure) |
| 4 | `CLAIM-000` (ABSTAIN) | line 11, `lee-2021.pdf` | "No sufficiently relevant source passage was found to compare against." (`no_evidence`, no LLM call) |

Metrics: `semantic_claims_selected` 3, `semantic_contradicted` 1, `semantic_abstained` 2, `semantic_supported` 0, `semantic_llm_calls` 1, `semantic_cache_hits` 2, `semantic_llm_errors` 1, `semantic_model` `gpt-oss-120b`, `semantic_prompt_version` `cjv3-en`.

How to read this honestly:
- **ABSTAIN #4 is the designed behaviour.** The sentence about remote tutoring has no relevant passage in the cited PDF, so the tool declines to judge it without calling the model.
- **ABSTAIN #3 is a failure fallback, not a judgment.** The sentence at line 7 is the claim we expected to be judged `supported`. The model or endpoint did not answer for it in this run (`semantic_llm_errors` 1), so it was reported as ABSTAIN instead of being guessed. The report does not record the underlying cause, and this run therefore did not demonstrate a `supported` verdict.
- **Part of this report came from the local cache.** Two verdict reads were served from `.naskah-lint/semantic.sqlite` (same claim, evidence, model and prompt version as an earlier run), so only one live model call is counted (`semantic_llm_calls` 1, `semantic_cache_hits` 2).
- This is one run on a three-claim synthetic fixture. It shows the pipeline end to end and the contradiction case; it is not an accuracy evaluation, and a re-run or another model can give different verdicts.

Local model (default, nothing leaves your machine):

```bash
naskah-lint check my_paper.md --refs-dir refs --semantic --semantic-model llama3.1:8b
```

`--semantic` options: `--semantic-provider` (`ollama` default, or `openai`), `--semantic-model`, `--semantic-base-url`, `--semantic-allow-remote` (required for any non-localhost endpoint), `--max-claims` (default 10), `--semantic-timeout` (seconds per call, default 30), `--semantic-db`. `--report-lang en` (default `id`) switches the terminal and HTML report to English and makes the judge answer in English (prompt variant `cjv3-en`, cached separately from the Indonesian `cjv3`). Without `--semantic` there are zero LLM calls. Findings: `CLAIM-001` contradicted (WARNING), `CLAIM-002` unsupported (INFO), `CLAIM-003` partially supported (INFO), `CLAIM-000` `ABSTAIN (Insufficient Evidence)` (INFO; also used for ambiguous sources, timeouts and endpoint failures). Each finding carries the source file, page range, a verbatim source quote when available, and a Socratic question that asks you to check the source yourself.

**What you get:**
- Terminal summary (`Rich`) listing `ERROR`, `WARNING`, `INFO`, and `ABSTAIN` items with line/paragraph locations and, for `CLAIM-*`, the source file and page range.
- Standalone `demo_report.html`: one card per `CLAIM-*` finding with your sentence, the source evidence (file, pages, quote), the model's reason, and the Socratic question.
- `--report-lang en` translates the report UI, `CLAIM-*`, `CITE-001..003` and the most common run notes; other analyzers keep their original language (see [docs/limitations.md](docs/limitations.md)).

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
| AI Evidence-First Socratic Coach (`CLAIM-*` + `ABSTAIN`) | `check --refs-dir <dir> --semantic [--semantic-provider ollama\|openai] [--semantic-allow-remote]` | Local Ollama by default; remote LLM only with opt-in | Active (ForgeHacks) |
| English report UI and judge prompt (`cjv3-en`) | `check --report-lang en` | Offline | Active (ForgeHacks) |
| OCR for Scanned PDFs, Full LaTeX Parser, Formula Verification | — | — | Roadmap |

---

## Project Structure & Documentation

```text
naskah-lint/
├── docs/               # Architecture, limitations, and full Indonesian README
├── src/naskah_lint/rules/  # Bundled YAML style & grounding rules (id/, en/, profiles/), shipped as package data
├── src/naskah_lint/    # Parsers, analyzers, SQLite FTS5/BM25 storage, LLM client, reporters
├── demo/               # Reproducible English demo: draft + synthetic source PDFs
├── scripts/            # Evaluation & multi-corpus helper scripts
└── tests/              # 1062 unit tests & fixtures
```

- [Architecture & Data Contracts](docs/architecture.md)
- [Known Limitations & Calibration](docs/limitations.md)
- [Full Indonesian Documentation](docs/README.id.md)
- [Contributing Guide](CONTRIBUTING.md)

## License

MIT License — see [LICENSE](LICENSE) for details.