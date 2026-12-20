"""CitationExtractor tests: APA, Harvard, IEEE, narrative, and bibliography parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from naskah_lint.models.schemas import Document, DocumentFormat, Paragraph
from naskah_lint.parsers.citation_extractor import (
    CitationExtractor,
    is_bibliography_title,
    is_regulation_entry,
    make_key,
)
from naskah_lint.parsers.markdown_parser import MarkdownParser

EX = CitationExtractor()


def keys(text: str) -> list[str | None]:
    return [c.citation_key for _o, c in EX.find_citations(text)]


def test_apa_parenthetical_multiple_and_suffix() -> None:
    assert keys("Lihat (Putra & Lee, 2019; Sari et al., 2020a, hlm. 4).") == [
        "putra2019",
        "sari2020a",
    ]


def test_harvard_and_indonesian_connectors() -> None:
    assert keys("Hal ini diuji (Sari 2020) dan (Putra dan Lee, 2019).") == ["sari2020", "putra2019"]


def test_narrative_forms() -> None:
    assert keys("Menurut Sari dkk. (2020) serta Putra dan Lee (2019) hasilnya beda.") == [
        "sari2020",
        "putra2019",
    ]


def test_ieee_numeric_with_list_and_range() -> None:
    assert keys("Lihat [1], [2, 4] dan [6-8].") == ["1", "2", "4", "6", "7", "8"]


def test_false_positives_are_ignored() -> None:
    assert keys("Pada (tahun 2020) dan (Gambar 2020) serta Tabel (2020) tidak relevan.") == []
    assert keys("Sejak (2020) saja tanpa penulis.") == []


def test_particle_surname_key() -> None:
    assert keys("Seperti ditunjukkan (van der Berg, 2018).") == ["berg2018"]
    assert make_key("Kementerian Kesehatan RI", "2020") == "kementeriankesehatan2020"


@pytest.mark.parametrize(
    ("entry", "key", "year"),
    [
        ("Sari, D. (2020). Judul. Jurnal, 1(1), 1-2.", "sari2020", 2020),
        ("Putra, A., & Lee, C. (2019a). Judul lain. Jurnal.", "putra2019a", 2019),
        ("Sari, D. and Putra, A. 2020. Judul Harvard. Penerbit.", "sari2020", 2020),
        ('[3] A. B. Sari, C. Putra, "Judul IEEE," J. Kimia, 2021.', "3", 2021),
        ('12. B. Wijaya, "Judul bernomor," Penerbit, 2015.', "12", 2015),
        ("3. Sari, D. (2020). Judul APA dalam daftar bernomor.", "sari2020", 2020),
        ("Kementerian Kesehatan RI. (2020). Pedoman. Jakarta.", "kementeriankesehatan2020", 2020),
    ],
)
def test_parse_reference(entry: str, key: str, year: int) -> None:
    parsed = EX.parse_reference(entry)
    assert parsed.citation_key == key
    assert parsed.year == year
    assert parsed.is_bibliography_entry


def test_parse_reference_unreadable_has_no_key() -> None:
    assert EX.parse_reference("Catatan kuliah minggu ketiga tanpa pola").citation_key is None


def test_ieee_title_and_doi() -> None:
    parsed = EX.parse_reference('[1] A. Sari, "Judul IEEE," 2020. doi:10.5555/abc.123.')
    assert parsed.title == "Judul IEEE"
    assert parsed.doi == "10.5555/abc.123"


def test_bibliography_title_matching() -> None:
    for title in (
        "Daftar Pustaka",
        "DAFTAR PUSTAKA",
        "References",
        "Bab 6 Daftar Pustaka",
        "7. Referensi",
    ):
        assert is_bibliography_title(title), title
    assert not is_bibliography_title("Referensi silang antarbagian dibahas nanti")


def test_rejects_glued_alphanumeric_code_as_citation() -> None:
    extractor = CitationExtractor()
    assert extractor.find_citations("Kode sistem (WI2006) dan (ISO2022) bukan sitasi.") == []
    assert [c.citation_key for _o, c in extractor.find_citations("Lihat (Sari, 2020).")] == [
        "sari2020"
    ]


def test_parses_old_style_author_year_and_ditto_dash_entries() -> None:
    from pathlib import Path

    from naskah_lint.models.schemas import Document, DocumentFormat, Paragraph

    extractor = CitationExtractor()
    e1 = extractor.parse_reference(
        "A. Gunawan Setiardja. 1993. Hak-hak Asasi Manusia. Yogyakarta: Kanisius."
    )
    assert e1.citation_key == "setiardja1993"
    assert e1.year == 1993

    e2 = extractor.parse_reference(
        "Darji Darmodihardjo dan Sidharta.1996. Penjabaran Nilai-nilai Pancasila. Jakarta: Raja."
    )
    assert e2.citation_key == "darmodihardjo1996"
    assert e2.year == 1996

    doc = Document(
        path=Path("x.pdf"),
        format=DocumentFormat.PDF,
        paragraphs=[
            Paragraph(index=0, text="Daftar Pustaka", is_heading=True),
            Paragraph(index=1, text="Bismar Siregar. 1983. Berbagai Segi Hukum. Bandung: Alumni."),
            Paragraph(
                index=2,
                text="------------------1998. Hukum Acara Pidana Dalam Praktik. Jakarta: Djambatan.",
            ),
        ],
        metadata={"bibliography_paragraph_indices": [1, 2]},
    )
    entries = extractor.extract_bibliography(doc)
    assert [e.citation_key for e in entries] == ["siregar1983", "siregar1998"]
    assert entries[1].authors == ["Bismar Siregar"]
    assert entries[1].year == 1998


# ---- v0.2a.1 Tahap 2 / Langkah 1a: kalibrasi sitasi in-text ------------------------------


def test_multi_year_and_letter_suffix_lists_expand_to_one_citation_each() -> None:
    assert keys("(Hansen, 2018a,b)") == ["hansen2018a", "hansen2018b"]
    assert keys("(Hansen, 1999, 2000)") == ["hansen1999", "hansen2000"]
    assert keys("(Hansen 2019a, 2019b)") == ["hansen2019a", "hansen2019b"]
    assert keys("Hansen (1999, 2000) menulis.") == ["hansen1999", "hansen2000"]


def test_page_locators_are_not_read_as_extra_years() -> None:
    assert keys("(Sari, 2020, hlm. 4)") == ["sari2020"]
    assert keys("(Sari 2020, p. 4)") == ["sari2020"]


def test_possessive_narrative_uses_plain_surname() -> None:
    assert keys("Menurut Hansen's (1999) model, hasilnya naik.") == ["hansen1999"]
    assert make_key("Hansen's", "1999") == "hansen1999"


def test_narrative_with_ampersand_and_comma_before_year() -> None:
    assert keys("Fam & Fam (2024) meninjau strategi.") == ["fam2024"]
    assert keys("Seperti Agénor, (2024) dan Radise et al., (2023) tunjukkan.") == [
        "agenor2024",
        "radise2023",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Sumber: Data Diolah (2025)",
        "Sumber: Peneliti (2025)",
        "Penulis (2025) menyusun tabel ini.",
        "Gambar 3 (Peneliti, 2025)",
        "Keterangan: Data Diolah (2025)",
    ],
)
def test_table_and_figure_source_labels_are_not_citations(text: str) -> None:
    assert keys(text) == []


def test_real_citation_after_sumber_prefix_is_kept() -> None:
    assert keys("Sumber: Sari (2020)") == ["sari2020"]


@pytest.mark.parametrize(
    "text",
    [
        "Longsor di TPA Leuwigajah (2005) menewaskan warga.",
        "Tragedi Leuwigajah (2005) dikenang.",
        "Di Kota Bandung (2024) timbulan naik.",
        "Bencana longsor Sarimukti (2023) terjadi.",
    ],
)
def test_place_marker_before_name_skips_narrative_citation(text: str) -> None:
    assert keys(text) == []


def test_bare_di_and_ke_are_not_place_markers() -> None:
    """v0.2b: "di"/"ke" dihapus dari penanda tempat; penanda spesifik tetap."""
    assert keys("Warga di Cimahi (2020) mengeluh.") == ["cimahi2020"]
    assert keys("Dikirim ke Surya (2021) kemarin.") == ["surya2021"]


def test_place_guard_does_not_swallow_ordinary_narrative() -> None:
    assert keys("Menurut Sari (2020) dan Putra (2019) hasilnya sama.") == ["sari2020", "putra2019"]


def test_n_d_and_t_t_share_one_year_key_in_text() -> None:
    assert keys("(RRI, n.d.)") == ["rrind"]
    assert keys("(RRI, t.t.)") == ["rrind"]


# ---- v0.2a.1 Tahap 2 / Langkah 1b: kalibrasi entri pustaka --------------------------------


def bib_key(entry: str) -> str | None:
    return EX.parse_reference(entry).citation_key


@pytest.mark.parametrize(
    ("entry", "key"),
    [
        ("Ardiansyah HI. 2017. Judul Skripsi [skripsi]. Bogor (ID): IPB.", "ardiansyah2017"),
        (
            "Garrett JJ. 2012. The Elements of User Experience. Berkeley (US): New Riders.",
            "garrett2012",
        ),
        ("Wong J. 2010. Internet Marketing. Jakarta (ID): Elex.", "wong2010"),
        (
            "Marpaung H, Herman B. 2002. Pengantar Pariwisata. Bandung (ID): Alfabeta.",
            "marpaung2002",
        ),
        ("Kemenkes RI. 2020. Pedoman Gizi. Jakarta (ID): Kemenkes.", "ri2020"),
        (
            "Youd T.L., dan Idriss, I.M, 2001, Liquefaction Resistance of Soils, Penerbit, Kota.",
            "youd2001",
        ),
        (
            "Das, B.M, and Ramana, G.V., 2010, Principles of Soil Dynamics, Cengage, Boston.",
            "das2010",
        ),
    ],
)
def test_initials_styles_key_comes_from_first_author(entry: str, key: str) -> None:
    assert bib_key(entry) == key


def test_first_author_is_listed_first_for_youd_idriss() -> None:
    parsed = EX.parse_reference("Youd T.L., dan Idriss, I.M, 2001, Liquefaction, Penerbit, Kota.")
    assert parsed.authors[:2] == ["Youd", "Idriss"]


def test_mononym_before_connector_is_first_author() -> None:
    parsed = EX.parse_reference("Sugandi, & Alexander, E. (2020). Judul. Jurnal.")
    assert parsed.citation_key == "sugandi2020"
    assert parsed.authors == ["Sugandi", "Alexander"]


@pytest.mark.parametrize(
    ("entry", "key", "year"),
    [
        (
            "Pradana, W. (2025a, 21 Februari). Judul berita. detikJabar. https://x.id",
            "pradana2025a",
            2025,
        ),
        (
            "Mardiansyah, W. (2026, 4 Juni). Penataan baru bisa dimulai 2027. Metro. https://x.id",
            "mardiansyah2026",
            2026,
        ),
        ("Metrotvnews. (2026, June 4). Judul. https://x.id", "metrotvnews2026", 2026),
        ("Media Indonesia. (2024, 13 Juni). Judul. https://x.id", "indonesia2024", 2024),
    ],
)
def test_web_style_date_in_year_parenthesis(entry: str, key: str, year: int) -> None:
    parsed = EX.parse_reference(entry)
    assert parsed.citation_key == key
    assert parsed.year == year


def test_no_date_markers_share_one_key_in_bibliography_and_text() -> None:
    assert bib_key("RRI. (t.t.). Bandung pivots. https://rri.co.id") == "rrind"
    assert bib_key("RRI. (n.d.). Bandung pivots. https://rri.co.id") == "rrind"
    assert keys("(RRI, n.d.)") == keys("(RRI, t.t.)") == ["rrind"]


def test_alias_keys_only_from_explicit_abbreviations() -> None:
    bracket = EX.parse_reference("[BPS] Badan Pusat Statistik. 2017. Kedatangan Wisatawan.")
    assert bracket.citation_key == "badanpusatstatistik2017"
    assert bracket.alias_keys == ["bps2017"]
    paren = EX.parse_reference(
        "Food and Agriculture Organization (FAO). (2022). The state of food."
    )
    assert paren.alias_keys == ["fao2022"]
    reverse = EX.parse_reference("JRA (Japan Rail Association), 1996, Design Code, Tokyo.")
    assert reverse.citation_key == "jra1996"
    assert reverse.alias_keys == ["association1996"]
    guessed = EX.parse_reference("Food and Agriculture Organization. (2022). The state of food.")
    assert guessed.alias_keys == []  # singkatan tidak boleh ditebak dari huruf awal


@pytest.mark.parametrize(
    ("entry", "key"),
    [
        (
            "Az. Nasution, Hukum Perlindungan Konsumen (Suatu Pengantar), Diadit Media, Jakarta, 2002",
            "nasution2002",
        ),
        ("Surojo Wignjodipuro, Kedudukan Hukum Adat, Gunung Agung, , 1982", "wignjodipuro1982"),
        ("Hadjon, Philippus M, dkk, 1991, Pengantar Hukum Administrasi, , .", "hadjon1991"),
        ("Ridwan HR, 2002, Hukum Administrasi Negara, Universitas Islam Press, .", "ridwan2002"),
        (
            "Marhaeni Ria Siombo, Hukum Perikanan PT Gramedia Pustaka Utama , 2010, Jakarta",
            "siombo2010",
        ),
        ("KrisnaHarahap, Konstitusi Indonesia, Grafiti, Bandung, 2007,", "harahap2007"),
        ("De Haan P., dkk, 1986, Hukum Tata Pemerintahan, terjemahan. Tanpa penerbit.", "haan1986"),
        ("Philippe Nonet dan Plillip Selznick, 1978, Law and Society, : Harper.", "nonet1978"),
        (
            "Bagir Manan, 1992, Dasar-dasar Perundang-undangan, IND-HILL.CO, Jakarta, 1992.",
            "manan1992",
        ),
    ],
)
def test_indonesian_legal_style_key_from_first_author(entry: str, key: str) -> None:
    assert bib_key(entry) == key


def test_truncated_entry_without_first_author_has_no_key() -> None:
    parsed = EX.parse_reference(
        ", J.L., & Mc. Clusky, H.Y. 1980. Community Education. Jossey-Bass."
    )
    assert parsed.citation_key is None


def _bib_document(lines: list[str]) -> Document:
    paragraphs = [Paragraph(index=0, text="Daftar Pustaka", is_heading=True)]
    paragraphs += [Paragraph(index=i + 1, text=t) for i, t in enumerate(lines)]
    return Document(
        path=Path("x.docx"),
        format=DocumentFormat.DOCX,
        paragraphs=paragraphs,
        metadata={"bibliography_paragraph_indices": list(range(1, len(lines) + 1))},
    )


def test_subheadings_are_not_bibliography_entries() -> None:
    doc = _bib_document(
        [
            "Literatur:",
            "Bagir Manan, 1992, Dasar-dasar, Penerbit, Jakarta.",
            "Peraturan Perundang-Undangan",
            "Undang-Undang Nomor 18 Tahun 2008 tentang Pengelolaan Sampah.",
        ]
    )
    entries = EX.extract_bibliography(doc)
    assert [e.raw_text[:5] for e in entries] == ["Bagir", "Undan"]


def test_ditto_dash_only_inherits_from_a_valid_previous_author() -> None:
    doc = _bib_document(
        [
            "Bagir Manan, 1992, Dasar-dasar, Penerbit, Jakarta.",
            "--------------, 2000, Wewenang Propinsi, Makalah, .",
            ", J.L., & Mc. Clusky, H.Y. 1980. Community Education. Jossey-Bass.",
            "--------------, 1999, Judul tanpa penulis sah, Penerbit, .",
        ]
    )
    keys_ = [e.citation_key for e in EX.extract_bibliography(doc)]
    # Entri terpotong berkunci kosong tidak menjadi sumber ditto; ditto sesudahnya ikut kosong
    # (bukan clusky1999 dan bukan manan1999).
    assert keys_ == ["manan1992", "manan2000", None, "manan1999"]


@pytest.mark.parametrize(
    "line",
    [
        "Undang-Undang Nomor 18 Tahun 2008 tentang Pengelolaan Sampah.",
        "Undang-Undang Dasar Negara Republik Tahun 1945",
        "Peraturan Pemerintah Nomor 81 Tahun 2012 tentang Pengelolaan Sampah",
        "Peraturan Menteri Lingkungan Hidup Nomor 16 Tahun 2011 tentang Pedoman",
    ],
)
def test_regulation_entries_are_recognised(line: str) -> None:
    assert is_regulation_entry(line)


def test_ordinary_entries_are_not_regulations() -> None:
    assert not is_regulation_entry("Sari, D. (2020). Peraturan daerah dan praktiknya. Jurnal.")


# ---- regresi: sitasi naratif berkoma sebelum et al./dkk. -----------------------------------


def _md_citations(text: str):
    return MarkdownParser().parse_text(text, "id").in_text_citations


@pytest.mark.parametrize(
    ("text", "expected_keys", "expected_offsets"),
    [
        ("Firdaus, et al. (2022) menyatakan bahwa hasilnya berbeda.", ["firdaus2022"], [0]),
        ("Firdaus, dkk. (2022) menyatakan bahwa hasilnya berbeda.", ["firdaus2022"], [0]),
        ("Menurut Firdaus, et al. (2022), hasilnya berbeda.", ["firdaus2022"], [8]),
        ("Menurut Firdaus, dkk. (2022), hasilnya berbeda.", ["firdaus2022"], [8]),
        ("Firdaus, et al (2022) menyatakan bahwa hasilnya berbeda.", ["firdaus2022"], [0]),
        ("Firdaus et al. (2022) menyatakan bahwa hasilnya berbeda.", ["firdaus2022"], [0]),
        ("Firdaus dkk. (2022) menyatakan bahwa hasilnya berbeda.", ["firdaus2022"], [0]),
        ("(Firdaus, et al., 2022)", ["firdaus2022"], [0]),
        ("(Firdaus et al., 2022)", ["firdaus2022"], [0]),
        ("Firdaus & Sari (2022)", ["firdaus2022"], [0]),
        ("Firdaus, et al. (2022a, 2022b)", ["firdaus2022a", "firdaus2022b"], [0, 0]),
        ("Firdaus, et al. (2022: 15)", ["firdaus2022"], [0]),
    ],
)
def test_narrative_comma_before_et_al_positive_and_offsets(
    text: str, expected_keys: list[str], expected_offsets: list[int]
) -> None:
    cites = _md_citations(text)
    assert [c.citation_key for c in cites] == expected_keys
    assert [c.location.char_offset if c.location else None for c in cites] == expected_offsets


@pytest.mark.parametrize(
    "text",
    [
        "Tabel 1, et al. (2020)",
        "Sumber: Data Diolah (2025).",
        "TPA Leuwigajah (2005) mengalami longsor.",
        "Peneliti, dkk. (2025)",
        "hasil, et al. (2022) menyatakan berbeda.",
    ],
)
def test_narrative_comma_before_et_al_negative(text: str) -> None:
    assert [c.citation_key for c in _md_citations(text)] == []


@pytest.mark.parametrize(
    ("text", "expected_keys"),
    [
        ("Sari, dan Putra (2020)", ["putra2020"]),
        ("Sari, & Putra (2020)", ["putra2020"]),
    ],
)
def test_narrative_comma_before_connector_unchanged(text: str, expected_keys: list[str]) -> None:
    assert [c.citation_key for c in _md_citations(text)] == expected_keys


# ---- penjangkaran penulis pertama ke segmen koma pertama ------------------------------------


@pytest.mark.parametrize(
    ("entry", "key"),
    [
        # nama depan lengkap bertitik: "Nama, NamaDepan., NamaDepan., Nama, NamaDepan Nama."
        (
            "Rahman, Siti., Ayu., Putra, Budi Santoso. (2016). Judul penelitian contoh.",
            "rahman2016",
        ),
        # inisial dua huruf: hasil cocok pertama tadinya penulis kedua
        (
            "Hartono, Ab. C. D., Pranoto, & Lestari, E. (2016). Judul penelitian contoh.",
            "hartono2016",
        ),
        ("Hartono, Ab. (1994). Judul penelitian contoh.", "hartono1994"),
        ("Hartono, Budi I. (2003). Judul penelitian contoh.", "hartono2003"),
        (
            "Hartono, Budi, Santoso, Andi, and Wijaya, Citra (2010). Judul penelitian contoh.",
            "hartono2010",
        ),
        ("van der Berg, Ab. C. (2017). Judul penelitian contoh.", "berg2017"),
        ("KrisnaHarahap, Ab. (2019). Judul penelitian contoh.", "harahap2019"),
        ("UNESCO, Paris. (2020). Judul penelitian contoh.", "unesco2020"),
    ],
)
def test_first_author_anchored_to_first_comma_segment(entry: str, key: str) -> None:
    parsed = EX.parse_reference(entry)
    assert parsed.citation_key == key
    assert parsed.authors[0].split()[-1].lower() == key[:-4]


@pytest.mark.parametrize(
    ("entry", "key"),
    [
        ("Sari, D. A., & Wijaya, B. (2020). Judul penelitian contoh.", "sari2020"),
        ("Sari, D. (2020). Judul penelitian contoh.", "sari2020"),
        ("Sugandi, & Alexander, E. (2018). Judul penelitian contoh.", "sugandi2018"),
        ("van der Berg, A. C. (2017). Judul penelitian contoh.", "berg2017"),
        ("Marpaung H, Ardiansyah HI. (2015). Judul penelitian contoh.", "marpaung2015"),
        ("KrisnaHarahap, A. B. (2019). Judul penelitian contoh.", "krisnaharahap2019"),
        (
            "[BPS] Badan Pusat Statistik. (2020). Judul penelitian contoh.",
            "badanpusatstatistik2020",
        ),
        ("Kementerian Kesehatan RI. (2020). Judul penelitian contoh.", "kementeriankesehatan2020"),
        ("UNESCO. (2020). Judul penelitian contoh.", "unesco2020"),
        ("Hartono, dkk. (2016). Judul penelitian contoh.", "hartono2016"),
    ],
)
def test_first_author_anchoring_leaves_other_entries_unchanged(entry: str, key: str) -> None:
    assert bib_key(entry) == key


def test_anchored_first_author_is_listed_first_and_coauthors_are_kept() -> None:
    full_given = EX.parse_reference(
        "Rahman, Siti., Ayu., Putra, Budi Santoso. (2016). Judul penelitian contoh."
    )
    assert full_given.authors == ["Rahman"]
    two_letter = EX.parse_reference(
        "Hartono, Ab. C. D., Pranoto, & Lestari, E. (2016). Judul penelitian contoh."
    )
    assert two_letter.authors == ["Hartono", "Pranoto", "Lestari"]
    assert two_letter.alias_keys == []
    assert keys("Menurut Hartono dkk. (2016) hasilnya beda.") == [two_letter.citation_key]


def test_ditto_dash_follows_anchored_first_author() -> None:
    doc = _bib_document(
        [
            "Hartono, Ab. C. D., Pranoto, & Lestari, E. (2016). Judul penelitian contoh.",
            "--------------. (2017). Judul lain.",
        ]
    )
    assert [e.citation_key for e in EX.extract_bibliography(doc)] == ["hartono2016", "hartono2017"]
