"""Turn a plain-text / markdown script into ordered, speakable blocks.

Not a full markdown parser: scripts are simple prose, and a third-party parser
would break the "standard library outside the engine" rule (design section 7).
"""

import re
from dataclasses import dataclass

BREAK_SENTENCE = "sentence"
BREAK_PARAGRAPH = "paragraph"
BREAK_SECTION = "section"
BREAK_END = "end"

# A period after one of these does not end a sentence.
ABBREVIATIONS = frozenset({
    "mr.", "mrs.", "dr.", "st.", "vs.", "e.g.", "i.e.", "etc.", "u.s.",
})

_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_RULE_RE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LIST_RE = re.compile(r"^[ \t]*(?:[-*+]|\d{1,9}[.)])[ \t]+(.*)$")
_QUOTE_RE = re.compile(r"^[ \t]*>[ \t]?")
_INDENT_RE = re.compile(r"^(?: {4}|\t)")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)

# Bracketed text and link targets may nest one level: [see chart [1] here],
# (https://en.wikipedia.org/wiki/Europa_(moon)).
_BRACKETED = r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]"
_TARGET = r"\((?:[^()]|\([^()]*\))*\)"
_IMAGE_RE = re.compile("!" + _BRACKETED + _TARGET)
_LINK_RE = re.compile(_BRACKETED + _TARGET)
_REF_LINK_RE = re.compile(_BRACKETED + r"\[([^\[\]]*)\]")     # [text][label]
_BRACKET_RE = re.compile("!?" + _BRACKETED)
_DEFINITION_RE = re.compile(r"^ {0,3}\[([^\[\]]+)\]:(?:[ \t]+\S.*)?$")   # [label]: url
_STRONG_RE = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_EM_STAR_RE = re.compile(r"\*(?=\S)(.+?)(?<=\S)\*")
_EM_UNDER_RE = re.compile(r"(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)")
_STRIKE_RE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([,.;:!?…])")

# Sentence end: terminator(s), optional closing quotes/brackets, whitespace,
# then (optionally after an opening quote/bracket) a capital letter or a digit.
_SENTENCE_END_RE = re.compile(r"[.!?…]+[\"'”’)\]]*(\s+)(?=[\"'“‘(\[]?[A-Z0-9])")
_CLAUSE_END_RE = re.compile(r"[;:,](\s+)|\s+[—–-](\s+)")
_INITIAL_RE = re.compile(r"[A-Za-z]\.")


@dataclass(frozen=True)
class Block:
    index: int              # 1-based
    section: object         # heading text or None before the first heading
    text: str
    break_after: str        # sentence | paragraph | section | end


def strip_front_matter(text: str) -> str:
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                return "\n".join(lines[i + 1:])
    return text


def _label(text: str) -> str:
    return " ".join(text.split()).lower()


def clean_inline(text: str, labels=frozenset()) -> str:
    """Drop markup and stage directions, keep the words to be spoken.

    ``labels`` are the reference-link labels defined in the script
    (``[label]: url`` lines): ``[text][label]`` keeps its text only for those,
    so two adjacent stage directions are still dropped.
    """
    def reference(match):
        target = match.group(2) or match.group(1)
        return match.group(1) if _label(target) in labels else " "

    text = _IMAGE_RE.sub(" ", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _REF_LINK_RE.sub(reference, text)
    for _ in range(3):                      # [ON SCREEN: ...], [PAUSE], leftovers of nesting
        text = _BRACKET_RE.sub(" ", text)
    text = text.replace("`", "")
    text = _STRIKE_RE.sub(r"\1", text)
    for _ in range(2):                      # nested emphasis such as ***word***
        text = _STRONG_RE.sub(r"\2", text)
        text = _EM_STAR_RE.sub(r"\1", text)
        text = _EM_UNDER_RE.sub(r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return _SPACE_BEFORE_PUNCT_RE.sub(r"\1", text)


def _speakable(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def _elements(text: str) -> tuple:
    """Structure pass: ([('heading', text) | ('para', text), ...], link labels)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    text = strip_front_matter(text)
    text = _COMMENT_RE.sub("", text)

    elements = []
    labels = set()
    para = []
    fence = None
    in_indented_code = False
    prev_blank = True
    in_list = False

    def flush():
        if para:
            elements.append(("para", " ".join(para)))
            para.clear()

    for raw in text.split("\n"):
        line = raw.rstrip()
        if fence is not None:                       # inside a fenced code block
            if line.strip().startswith(fence):
                fence = None
            continue
        match = _FENCE_RE.match(line)
        if match:
            flush()
            fence = match.group(1)[0] * 3
            prev_blank, in_list = True, False
            continue
        if not line.strip():
            flush()
            prev_blank = True
            continue
        if _INDENT_RE.match(line) and not in_list and (in_indented_code or prev_blank):
            in_indented_code = True                 # indented code block
            continue
        in_indented_code = False
        heading = _HEADING_RE.match(line)
        if heading:
            flush()
            elements.append(("heading", heading.group(2) or ""))
            prev_blank, in_list = True, False
            continue
        if _RULE_RE.match(line):
            flush()
            prev_blank, in_list = True, False
            continue
        definition = _DEFINITION_RE.match(line)
        if definition:                              # link / footnote definition: never spoken
            labels.add(_label(definition.group(1)))
            continue
        while _QUOTE_RE.match(line):
            line = _QUOTE_RE.sub("", line, count=1)
        item = _LIST_RE.match(line)
        if item:
            flush()                                 # every list item is its own paragraph
            para.append(item.group(1).strip())
            in_list = True
        else:
            if prev_blank and not _INDENT_RE.match(raw):
                in_list = False
            if line.strip():
                para.append(line.strip())
        prev_blank = False
    flush()
    return elements, frozenset(labels)


def split_sentences(text: str) -> list:
    """Split a cleaned paragraph into sentences (joined by ' ' they give it back)."""
    sentences = []
    start = 0
    for match in _SENTENCE_END_RE.finditer(text):
        head = text[start:match.start(1)]
        words = head.split()
        last = words[-1].lstrip("\"'“‘([") if words else ""
        if last.endswith(".") and not last.endswith(".."):
            if last.lower() in ABBREVIATIONS or _INITIAL_RE.fullmatch(last):
                continue
        sentences.append(head)
        start = match.end(1)
    tail = text[start:]
    if tail:
        sentences.append(tail)
    return sentences


def _pack(units: list, max_chars: int) -> list:
    """Greedily join units with single spaces into chunks of at most max_chars."""
    chunks = []
    current = ""
    for unit in units:
        if not current:
            current = unit
        elif len(current) + 1 + len(unit) <= max_chars:
            current = f"{current} {unit}"
        else:
            chunks.append(current)
            current = unit
    if current:
        chunks.append(current)
    return chunks


def _split_long_sentence(sentence: str, max_chars: int) -> list:
    """Split at ; : , or dashes, then at spaces. Words are never broken."""
    clauses = []
    start = 0
    for match in _CLAUSE_END_RE.finditer(sentence):
        gap = 1 if match.group(1) is not None else 2
        clauses.append(sentence[start:match.start(gap)])
        start = match.end(gap)
    if sentence[start:]:
        clauses.append(sentence[start:])
    units = []
    for clause in clauses:
        if len(clause) <= max_chars:
            units.append(clause)
        else:
            units.extend(_pack(clause.split(" "), max_chars))
    return _pack(units, max_chars)


def chunk_paragraph(text: str, max_chars: int) -> list:
    """One paragraph -> chunks of whole sentences, each at most max_chars."""
    if len(text) <= max_chars:
        return [text]
    chunks = []
    pending = []
    for sentence in split_sentences(text):
        if len(sentence) <= max_chars:
            pending.append(sentence)
            continue
        chunks.extend(_pack(pending, max_chars))
        pending = []
        chunks.extend(_split_long_sentence(sentence, max_chars))
    chunks.extend(_pack(pending, max_chars))
    return chunks


def parse_script(text: str, max_chars: int, speak_headings: bool = False) -> list:
    """Script text -> list of Block, numbered from 1, deterministic."""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    paragraphs = []         # (section, text, starts_section)
    section = None
    new_section = False
    elements, labels = _elements(text)
    for kind, raw in elements:
        cleaned = clean_inline(raw, labels)
        if kind == "heading":
            section = cleaned or None
            new_section = True
            if speak_headings and _speakable(cleaned):
                paragraphs.append((section, cleaned, True))
                new_section = False
            continue
        if not _speakable(cleaned):
            continue
        paragraphs.append((section, cleaned, new_section))
        new_section = False

    blocks = []
    for pos, (sect, cleaned, _starts) in enumerate(paragraphs):
        if pos + 1 == len(paragraphs):
            last_break = BREAK_END
        elif paragraphs[pos + 1][2]:
            last_break = BREAK_SECTION
        else:
            last_break = BREAK_PARAGRAPH
        chunks = chunk_paragraph(cleaned, max_chars)
        for n, chunk in enumerate(chunks):
            kind = BREAK_SENTENCE if n + 1 < len(chunks) else last_break
            blocks.append(Block(len(blocks) + 1, sect, chunk, kind))
    return blocks
