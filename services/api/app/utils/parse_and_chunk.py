import re
from dataclasses import dataclass
from typing import List, Dict, Tuple

import fitz  # PyMuPDF
import spacy


SECTION_HEADER_RE = re.compile(
    r"^\s*(?P<num>\d+(?:\.\d+)*)\s*[\.\-–]?\s+(?P<title>[A-Z][^\n]{2,120})\s*$"
)

XREF_RE = re.compile(r"\bSection\s+(?P<num>\d+(?:\.\d+)*)\b", re.IGNORECASE)


@dataclass
class PageText:
    page_num: int
    text: str


@dataclass
class Chunk:
    chunk_index: int
    section_num: str | None
    section_title: str | None
    section_path: str | None
    page_start: int
    page_end: int
    text: str


def extract_pages_from_pdf(pdf_bytes: bytes) -> List[PageText]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    pages: List[PageText] = []
    for i in range(len(doc)):
        t = doc.load_page(i).get_text("text") or ""
        pages.append(PageText(page_num=i + 1, text=t))
    doc.close()
    return pages


def normalize_text(s: str) -> str:
    # light cleanup (don’t over-normalize for LLM/RAG)
    s = s.replace("\r\n", "\n")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def build_clause_chunks(pages: List[PageText]) -> Tuple[List[Chunk], Dict[int, str]]:
    """
    Clause-aware chunking:
    - Uses visible section headers like '1. Definitions'
    - Groups all following text until next header
    Returns: chunks + page_to_text map (for debugging)
    """
    # Flatten into line stream with page tracking
    stream: List[Tuple[int, str]] = []
    page_to_text: Dict[int, str] = {}
    for p in pages:
        txt = normalize_text(p.text)
        page_to_text[p.page_num] = txt
        for line in txt.split("\n"):
            line = line.strip()
            if line:
                stream.append((p.page_num, line))

    chunks: List[Chunk] = []
    current_lines: List[str] = []
    current_page_start = 1
    current_page_end = 1
    current_section_num = None
    current_section_title = None

    def flush(chunk_index: int):
        nonlocal current_lines, current_page_start, current_page_end, current_section_num, current_section_title
        if not current_lines:
            return
        text = normalize_text("\n".join(current_lines))
        section_path = None
        if current_section_num and current_section_title:
            section_path = f"{current_section_num}. {current_section_title}"
        chunks.append(
            Chunk(
                chunk_index=chunk_index,
                section_num=current_section_num,
                section_title=current_section_title,
                section_path=section_path,
                page_start=current_page_start,
                page_end=current_page_end,
                text=text,
            )
        )
        current_lines = []

    idx = 0
    for page_num, line in stream:
        m = SECTION_HEADER_RE.match(line)
        if m:
            # start new section -> flush previous
            flush(idx)
            idx += 1
            current_section_num = m.group("num")
            current_section_title = m.group("title").strip()
            current_page_start = page_num
            current_page_end = page_num
            current_lines = [line]  # keep header in chunk text
        else:
            if not current_lines:
                # first chunk without header (preamble)
                current_page_start = page_num
                current_section_num = None
                current_section_title = None
            current_page_end = page_num
            current_lines.append(line)

    flush(idx)

    # Fallback: if no headers found, create coarse chunks by character length
    if len(chunks) <= 1:
        full = "\n\n".join(page_to_text.get(i.page_num, "") for i in pages)
        full = normalize_text(full)
        if full:
            max_chars = 2500
            chunks = []
            for i in range(0, len(full), max_chars):
                part = full[i:i + max_chars]
                chunks.append(
                    Chunk(
                        chunk_index=len(chunks),
                        section_num=None,
                        section_title=None,
                        section_path=None,
                        page_start=1,
                        page_end=pages[-1].page_num if pages else 1,
                        text=part,
                    )
                )

    return chunks, page_to_text


def sentence_split(text: str) -> list[str]:
    # Offline sentence splitting (no model download)
    nlp = spacy.blank("en")
    if "sentencizer" not in nlp.pipe_names:
        nlp.add_pipe("sentencizer")
    doc = nlp(text)
    return [s.text.strip() for s in doc.sents if s.text.strip()]


def find_cross_refs(chunk_text: str) -> list[str]:
    return sorted(set(m.group("num") for m in XREF_RE.finditer(chunk_text)))
