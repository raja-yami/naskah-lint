"""Anti-AI slop linter driven by community YAML rules and burstiness metrics."""

from __future__ import annotations

import bisect
import re
from pathlib import Path
from typing import Any

from naskah_lint.config import ProfileConfig, SlopRule, load_profile, load_rule_file
from naskah_lint.models.schemas import (
    Document,
    Issue,
    IssueCategory,
    Paragraph,
    SourceLocation,
)
from naskah_lint.parsers.base import PREAMBLE_TITLE
from naskah_lint.textutils import (
    count_words,
    make_excerpt,
    sentence_length_stats,
    split_sentences,
)

_QUOTED = re.compile(r"\u201c[^\u201d]{3,}\u201d|\"[^\"]{3,}\"")
# Butir daftar (bullet/penomoran) bukan prosa; kalimatnya tidak ikut statistik burstiness.
_LIST_ITEM = re.compile(
    r"^\s*(?:[-*\u2022\u25aa\u25cf\u25e6\u2013]|\(?\d{1,3}[.)]|\(?[a-zA-Z][.)]|\([ivxIVX]+\))\s+"
)
MIN_BURSTINESS_WORDS = 4
"""Kalimat lebih pendek dari ini (judul tabel, label, sisa potongan) tidak dihitung."""
_MIN_ALPHA_RATIO = 0.55
"""Kalimat dengan huruf < 55% dari karakter non-spasi dianggap rumus/simbol."""


def _is_burstiness_prose(sentence: str) -> bool:
    """False for equation text, corrupt PDF glyphs "(cid:..)", and very short fragments."""
    if "(cid:" in sentence or count_words(sentence) < MIN_BURSTINESS_WORDS:
        return False
    compact = re.sub(r"\s+", "", sentence)
    letters = sum(1 for ch in compact if ch.isalpha())
    return bool(compact) and letters / len(compact) >= _MIN_ALPHA_RATIO


class SlopLinter:
    """Detects AI-cliche phrases, rigid transitions, formatting signals, and low burstiness.

    Aturan dibaca dari file YAML yang tercantum di `enabled_rule_files` profil. Frasa di
    dalam blockquote, kutipan langsung bertanda petik, heading, dan daftar pustaka tidak
    diperiksa. Kunci `exceptions` pada YAML masih berupa dokumentasi untuk manusia.
    """

    def __init__(self, rules_dir: Path = Path("rules")) -> None:
        self.rules_dir = rules_dir

    # ---- public API --------------------------------------------------------------

    def load_rules(self, profile: ProfileConfig, language: str = "auto") -> list[SlopRule]:
        """Load rules from the profile's enabled files, filtered by language if given."""
        rules: list[SlopRule] = []
        seen: dict[str, str] = {}
        for relative in profile.enabled_rule_files:
            rule_file = load_rule_file(self.rules_dir / relative)
            if language not in {"auto", ""} and rule_file.language != language:
                continue
            for rule in rule_file.rules:
                if rule.id in seen:
                    raise ValueError(
                        f"ID aturan duplikat '{rule.id}' di {relative} dan {seen[rule.id]}"
                    )
                seen[rule.id] = relative
                rules.append(rule)
        return rules

    def analyze(
        self,
        document: Document,
        profile: str | ProfileConfig = "skripsi",
        language: str = "auto",
    ) -> list[Issue]:
        """Run YAML-defined slop rules and sentence variation checks on a Document."""
        config = (
            profile if isinstance(profile, ProfileConfig) else load_profile(profile, self.rules_dir)
        )
        rules = self.load_rules(config, language)
        prose = self._prose_paragraphs(document)
        issues: list[Issue] = []
        for rule in rules:
            if rule.match_type == "phrase":
                issues.extend(self._phrase_issues(rule, document, prose))
            elif rule.match_type == "regex":
                issues.extend(self._regex_issues(rule, document))
            elif rule.match_type == "sentence_start_cluster":
                issues.extend(self._transition_issues(rule, document, config))
            elif rule.match_type == "burstiness":
                issues.extend(self._burstiness_issues(rule, document, config))
        return issues

    def compute_metrics(self, document: Document) -> dict[str, Any]:
        """Sentence-length statistics (burstiness) for the document and each section."""
        by_section = self._sentences_by_section(document, burstiness=True)
        all_sentences = [s for _title, sentences in by_section for _p, s in sentences]
        return {
            "sentence_length": {
                "document": self._stats_dict(all_sentences),
                "sections": [
                    {"title": title, **self._stats_dict([s for _p, s in sentences])}
                    for title, sentences in by_section
                ],
            }
        }

    # ---- helpers -----------------------------------------------------------------

    @staticmethod
    def _stats_dict(sentences: list[str]) -> dict[str, Any]:
        count, mean, std = sentence_length_stats(sentences)
        return {"sentences": count, "mean_words": round(mean, 2), "std_words": round(std, 2)}

    @staticmethod
    def _prose_paragraphs(document: Document) -> list[Paragraph]:
        bib = document.bibliography_paragraph_indices()
        return [
            p for p in document.paragraphs if not (p.is_heading or p.is_quote or p.index in bib)
        ]

    def _sentences_by_section(
        self, document: Document, *, burstiness: bool = False
    ) -> list[tuple[str, list[tuple[Paragraph, str]]]]:
        """Group sentences by section.

        Dengan ``burstiness=True`` butir daftar, teks sampul (bagian pembuka sebelum heading
        pertama), rumus/simbol, "(cid:...)", dan kalimat < 4 kata dibuang dari statistik.
        """
        has_headings = any(p.is_heading for p in document.paragraphs)
        grouped: dict[str, list[tuple[Paragraph, str]]] = {}
        for paragraph in self._prose_paragraphs(document):
            if burstiness and (
                (has_headings and paragraph.section == PREAMBLE_TITLE)
                or _LIST_ITEM.match(paragraph.text)
            ):
                continue
            title = paragraph.section or "(Tanpa bagian)"
            for sentence in split_sentences(paragraph.text):
                if burstiness and not _is_burstiness_prose(sentence):
                    continue
                grouped.setdefault(title, []).append((paragraph, sentence))
        return list(grouped.items())

    @staticmethod
    def _location(document: Document, paragraph: Paragraph, offset: int | None) -> SourceLocation:
        source = bool(document.metadata.get("line_numbers_are_source", True))
        return SourceLocation(
            section=paragraph.section,
            paragraph_index=paragraph.index,
            line_number=document.paragraph_line(paragraph.index) if source else None,
            page_number=paragraph.page_number,
            char_offset=offset,
        )

    @staticmethod
    def _make_issue(
        rule: SlopRule,
        message: str,
        location: SourceLocation | None,
        excerpt: str | None,
        evidence: dict[str, Any],
    ) -> Issue:
        return Issue(
            rule_id=rule.id,
            category=IssueCategory.SLOP,
            severity=rule.severity,
            message=message,
            location=location,
            excerpt=excerpt,
            suggestion=rule.suggestion.strip() if rule.suggestion else None,
            evidence=evidence,
        )

    # ---- phrase rules ------------------------------------------------------------

    def _phrase_issues(
        self, rule: SlopRule, document: Document, prose: list[Paragraph]
    ) -> list[Issue]:
        alternatives = "|".join(
            r"\s+".join(re.escape(word) for word in pattern.split()) for pattern in rule.patterns
        )
        regex = re.compile(
            rf"(?<!\w)(?:{alternatives})(?!\w)", 0 if rule.case_sensitive else re.IGNORECASE
        )
        issues: list[Issue] = []
        for paragraph in prose:
            quoted = [m.span() for m in _QUOTED.finditer(paragraph.text)]
            for match in regex.finditer(paragraph.text):
                if any(lo <= match.start() < hi for lo, hi in quoted):
                    continue
                issues.append(
                    self._make_issue(
                        rule,
                        rule.description.strip() or f"Frasa terdeteksi: {match.group(0)}",
                        self._location(document, paragraph, match.start()),
                        make_excerpt(paragraph.text, match.start(), match.end()),
                        {"matched": match.group(0), "match_type": "phrase"},
                    )
                )
        return issues

    # ---- regex rules -------------------------------------------------------------

    def _regex_issues(self, rule: SlopRule, document: Document) -> list[Issue]:
        assert rule.pattern is not None
        flags = re.MULTILINE | (0 if rule.case_sensitive else re.IGNORECASE)
        regex = re.compile(rule.pattern, flags)
        matches = list(regex.finditer(document.raw_text))
        if not matches:
            return []

        words = max(count_words(document.raw_text), 1)
        evidence: dict[str, Any] = {"match_type": "regex", "count": len(matches), "words": words}

        if rule.max_allowed_per_1000_words is not None:
            allowed = max(1.0, rule.max_allowed_per_1000_words * words / 1000)
            evidence["allowed"] = round(allowed, 2)
            if len(matches) <= allowed:
                return []
            return [self._regex_issue(rule, document, matches[0], evidence, aggregate=len(matches))]

        if rule.min_cluster_count is not None:
            if len(matches) < rule.min_cluster_count:
                return []
            return [self._regex_issue(rule, document, matches[0], evidence, aggregate=len(matches))]

        return [self._regex_issue(rule, document, m, {**evidence, "count": 1}) for m in matches]

    def _regex_issue(
        self,
        rule: SlopRule,
        document: Document,
        match: re.Match[str],
        evidence: dict[str, Any],
        aggregate: int | None = None,
    ) -> Issue:
        text = document.raw_text
        line = text.count("\n", 0, match.start()) + 1
        starts = sorted(document.metadata.get("paragraph_lines", {}).items(), key=lambda kv: kv[1])
        paragraph: Paragraph | None = None
        if starts:
            position = bisect.bisect_right([ln for _i, ln in starts], line) - 1
            if position >= 0:
                paragraph = document.paragraphs[int(starts[position][0])]
        source = bool(document.metadata.get("line_numbers_are_source", True))
        location = SourceLocation(
            section=paragraph.section if paragraph else None,
            paragraph_index=paragraph.index if paragraph else None,
            line_number=line if source else None,
            char_offset=match.start(),
        )
        message = rule.description.strip()
        if aggregate:
            message = f"{message} (ditemukan {aggregate} kali; lokasi menunjuk kemunculan pertama.)"
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        line_end = len(text) if line_end == -1 else line_end
        return self._make_issue(
            rule,
            message,
            location,
            make_excerpt(
                text[line_start:line_end], match.start() - line_start, match.end() - line_start
            ),
            {**evidence, "matched": match.group(0).strip() or match.group(0)},
        )

    # ---- rigid transitions -------------------------------------------------------

    def _transition_issues(
        self, rule: SlopRule, document: Document, profile: ProfileConfig
    ) -> list[Issue]:
        starts = tuple(p.lower() for p in rule.patterns)
        min_run = rule.min_consecutive_or_density or 3
        max_ratio = profile.thresholds.get("max_rigid_transition_ratio")
        issues: list[Issue] = []

        for title, sentences in self._sentences_by_section(document):
            flags = [s.lower().startswith(starts) for _p, s in sentences]
            run_issue_found = False
            run_start = 0
            for position in range(len(flags) + 1):
                if position < len(flags) and flags[position]:
                    continue
                run_length = position - run_start
                if run_length >= min_run:
                    run_issue_found = True
                    paragraph, first = sentences[run_start]
                    offset = paragraph.text.find(first)
                    issues.append(
                        self._make_issue(
                            rule,
                            f"{run_length} kalimat berturut-turut diawali kata hubung formal. "
                            + rule.description.strip(),
                            self._location(document, paragraph, max(offset, 0)),
                            make_excerpt(
                                paragraph.text, max(offset, 0), max(offset, 0) + len(first)
                            ),
                            {
                                "match_type": "sentence_start_cluster",
                                "kind": "consecutive",
                                "run_length": run_length,
                                "section": title,
                            },
                        )
                    )
                run_start = position + 1

            hits = sum(flags)
            if (
                not run_issue_found
                and isinstance(max_ratio, int | float)
                and hits >= min_run
                and hits / len(flags) > max_ratio
            ):
                paragraph, first = next(
                    pair for pair, flag in zip(sentences, flags, strict=True) if flag
                )
                offset = max(paragraph.text.find(first), 0)
                issues.append(
                    self._make_issue(
                        rule,
                        f"{hits} dari {len(flags)} kalimat di bagian ini diawali kata "
                        "hubung formal "
                        f"(rasio {hits / len(flags):.2f}, ambang profil {max_ratio}). "
                        + rule.description.strip(),
                        self._location(document, paragraph, offset),
                        make_excerpt(paragraph.text, offset, offset + len(first)),
                        {
                            "match_type": "sentence_start_cluster",
                            "kind": "density",
                            "ratio": round(hits / len(flags), 3),
                            "section": title,
                        },
                    )
                )

            if not run_issue_found:
                seen_paragraphs: list[Paragraph] = []
                for p, _s in sentences:
                    if not seen_paragraphs or seen_paragraphs[-1].index != p.index:
                        seen_paragraphs.append(p)
                para_flags = [p.text.lstrip().lower().startswith(starts) for p in seen_paragraphs]
                p_start = 0
                for pos in range(len(para_flags) + 1):
                    if pos < len(para_flags) and para_flags[pos]:
                        continue
                    p_run = pos - p_start
                    if p_run >= min_run:
                        first_para = seen_paragraphs[p_start]
                        first_sent = split_sentences(first_para.text)[0]
                        issues.append(
                            self._make_issue(
                                rule,
                                f"{p_run} paragraf berturut-turut diawali kata hubung/enumerasi "
                                "formal. " + rule.description.strip(),
                                self._location(document, first_para, 0),
                                make_excerpt(first_para.text, 0, len(first_sent)),
                                {
                                    "match_type": "sentence_start_cluster",
                                    "kind": "consecutive_paragraphs",
                                    "run_length": p_run,
                                    "section": title,
                                },
                            )
                        )
                    p_start = pos + 1
        return issues

    # ---- burstiness --------------------------------------------------------------

    def _burstiness_issues(
        self, rule: SlopRule, document: Document, profile: ProfileConfig
    ) -> list[Issue]:
        min_sentences = rule.min_sentences or 8
        threshold = float(
            profile.thresholds.get("min_sentence_burstiness_std", rule.min_std_dev_words or 0.0)
        )
        by_section = self._sentences_by_section(document, burstiness=True)

        scopes: list[tuple[str, list[tuple[Paragraph, str]]]] = [
            (title, sentences) for title, sentences in by_section if len(sentences) >= min_sentences
        ]
        scope_label = "bagian"
        if not scopes:
            everything = [pair for _title, sentences in by_section for pair in sentences]
            if len(everything) >= min_sentences:
                scopes, scope_label = [("seluruh dokumen", everything)], "dokumen"

        issues: list[Issue] = []
        for title, sentences in scopes:
            count, mean, std = sentence_length_stats([s for _p, s in sentences])
            if std >= threshold:
                continue
            paragraph = sentences[0][0]
            issues.append(
                self._make_issue(
                    rule,
                    f"Variasi panjang kalimat rendah pada {scope_label} '{title}': simpangan baku "
                    f"{std:.2f} kata (rata-rata {mean:.1f} kata, {count} kalimat, "
                    f"ambang {threshold}). "
                    + rule.description.strip(),
                    self._location(document, paragraph, 0),
                    None,
                    {
                        "match_type": "burstiness",
                        "std_words": round(std, 2),
                        "mean_words": round(mean, 2),
                        "sentences": count,
                        "threshold": threshold,
                        "scope": title,
                    },
                )
            )
        return issues
