"""Bangun ulang PDF sintetis di ``demo/refs/`` (tanpa dependensi, deterministik).

Seluruh teks di bawah ditulis sendiri untuk demo ini dan bebas hak cipta. Sumber ini fiktif;
angka dan temuannya tidak mewakili penelitian nyata.

Jalankan dari akar repositori: ``python demo/make_demo_pdfs.py``
"""
from __future__ import annotations

import textwrap
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent / "refs"

LINE_HEIGHT = 14
PARAGRAPH_GAP = 14
TOP = 780
LEFT = 72
WRAP = 85

PAPERS: dict[str, list[list[str]]] = {
    "lee-2021.pdf": [
        [
            "Sleep Duration and Exam Performance in University Students",
            "Lee, M. (2021). Journal of Student Wellbeing, 8(2), 11-19.",
            "Abstract. This study examines the relationship between nightly sleep duration and "
            "final examination scores among university students. Data were collected from 240 "
            "students enrolled in introductory science courses during one academic term.",
            "Method. Students reported their average nightly sleep with a short questionnaire "
            "in week ten. Final examination scores were taken from official course records and "
            "anonymised before analysis.",
        ],
        [
            "Results. Students sleeping at least seven hours scored on average 8 points higher "
            "than students sleeping fewer than six hours on the final examination. The "
            "difference remained after adjusting for prior grades.",
            "Limitations. The association was observed only among first-year students and the "
            "design does not show that sleep causes better scores. Self-reported sleep may be "
            "inaccurate.",
        ],
    ],
    "park-2020.pdf": [
        [
            "Caffeine and Short-Term Memory Recall in Young Adults",
            "Park, J. (2020). Journal of Applied Cognition, 14(1), 45-52.",
            "Abstract. This randomised, double-blind study tested whether a single dose of "
            "caffeine changes short-term memory recall in young adults. Sixty participants "
            "received either 200 mg of caffeine or a placebo before a standard word-list "
            "recall task.",
            "Method. Recall was scored as the number of words remembered correctly after a ten "
            "minute delay. Participants avoided caffeine for twelve hours before testing.",
        ],
        [
            "Results. Caffeine intake of 200 mg did not improve short-term memory recall "
            "compared with placebo (p = 0.41). Mean recall was 11.2 words in the caffeine group "
            "and 11.0 words in the placebo group.",
            "Limitations. Only a single dose was tested and the participants were healthy young "
            "adults, so the findings may not apply to other groups.",
        ],
    ],
}


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _page_stream(paragraphs: list[str]) -> bytes:
    y = TOP
    parts: list[str] = []
    for paragraph in paragraphs:
        for line in textwrap.wrap(paragraph, WRAP) or [""]:
            parts.append(f"BT /F1 11 Tf 1 0 0 1 {LEFT} {y} Tm ({_escape(line)}) Tj ET")
            y -= LINE_HEIGHT
        y -= PARAGRAPH_GAP
    return "\n".join(parts).encode("latin-1")


def build_pdf(pages: list[list[str]]) -> bytes:
    """Bangun bytes PDF teks minimal (Helvetica 11 pt) dari daftar paragraf per halaman."""
    objects: list[bytes] = []
    page_ids = [4 + 2 * i for i in range(len(pages))]
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    for index, paragraphs in enumerate(pages):
        content_id = page_ids[index] + 1
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode()
        )
        stream = _page_stream(paragraphs)
        objects.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n"
    ).encode()
    return bytes(out)


def main() -> None:
    """Tulis semua PDF demo ke ``demo/refs/``."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, pages in PAPERS.items():
        (OUT_DIR / name).write_bytes(build_pdf(pages))
        print(f"ditulis: {OUT_DIR / name}")


if __name__ == "__main__":
    main()
