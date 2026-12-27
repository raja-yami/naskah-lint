# Demo fixture (English)

A small, copyright-free fixture for a 3-minute demo. Everything here is fictional and written for this repository.

- `sample_paper_en.md`: a short English draft with exactly four things to find.
  1. **Citation problem (`CITE-001`)**: `Nguyen, 2019` is cited but missing from the references.
  2. **Verified quote and number**: Lee (2021) is quoted exactly and the sample size (240) is found in the PDF, so nothing is flagged (see "Numbers found lexically" in the summary).
  3. **Contradicted claim (`CLAIM-001`)**: the draft says Park (2020) found that caffeine *improved* memory recall; the source reports it did **not**.
  4. **ABSTAIN (`CLAIM-000`)**: a claim attributed to Lee (2021) about remote tutoring that the source never discusses, so no relevant passage is found and the checker declines to judge. This case needs no LLM call.
- `refs/lee-2021.pdf`, `refs/park-2020.pdf`: synthetic text PDFs. Rebuild them with `python demo/make_demo_pdfs.py` (standard library only; output is byte-for-byte reproducible).

## Run

Offline (no LLM; shows `CITE-001` and the lexical number/quote check):

```bash
naskah-lint check demo/sample_paper_en.md --profile makalah --refs-dir demo/refs --report-lang en
```

With the AI Socratic coach against a local Ollama model:

```bash
naskah-lint check demo/sample_paper_en.md --profile makalah --refs-dir demo/refs \
  --semantic --semantic-model llama3.1:8b --report-lang en --html demo_report.html
```

With a remote OpenAI-compatible endpoint (PowerShell). Claim sentences and PDF excerpts are sent to that server, which is why `--semantic-allow-remote` is required:

```powershell
$env:NASKAH_LINT_LLM_API_KEY = "<API_KEY>"
naskah-lint check demo/sample_paper_en.md `
  --profile makalah --refs-dir demo/refs `
  --semantic --semantic-provider openai --semantic-model "<MODEL>" `
  --semantic-base-url "https://<HOST>/v1" --semantic-allow-remote `
  --report-lang en --max-claims 10 --semantic-timeout 30 `
  --html demo_report.html --json demo_report.json
```

The endpoint must support OpenAI-style `/chat/completions` with `response_format` JSON schema. If it does not, claims fall back to `ABSTAIN` instead of failing the run.
