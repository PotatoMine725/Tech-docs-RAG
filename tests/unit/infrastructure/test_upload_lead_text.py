"""ADR-0011: in an uploaded file the text before the first heading is searchable too. The shared chunker starts at the first
heading, so the upload path gives that text a section of its own. Real `to_document`, real arm A."""
from dataclasses import replace

import pytest

from knowledge_assistant.config import PROJECT_ROOT
from knowledge_assistant.core.models import Document
from knowledge_assistant.infrastructure.chunking.factory import load_arm
from knowledge_assistant.infrastructure.parsing.child_converter import ChildProcessConverter
from knowledge_assistant.infrastructure.parsing.markdown_normalizer import section_spans

ARM_A = load_arm(PROJECT_ROOT / "config" / "chunking.json", "A")
BODY = "# Retry policy\n\nUse exponential backoff.\n\n## Limits\n\n" + "At most five attempts. " * 30 + "\n\n## Next\n\nStop.\n"


def _chunks(text):
    """(chunks of the upload path, chunks as they were before: H1-H3 sections only)."""
    document = ChildProcessConverter().to_document(Document("u-0123456789ab", "a.md"), text)
    assert document.text == text
    new, old = ARM_A.chunk(document), ARM_A.chunk(replace(document, sections=section_spans(text)))
    assert all(c.display_text == text[c.char_start:c.char_end] for c in new)
    return new, old


def _content(chunks, shift=0):
    return [(c.heading_path, c.char_start - shift, c.char_end - shift, c.embed_text) for c in chunks]


@pytest.mark.parametrize("intro", ["Short intro.", "Line one.\n\nLine two with a [link](x).", "| A | B |\n| --- | --- |\n| 1 | 2 |"])
def test_the_intro_is_one_chunk_without_a_heading_and_the_sections_do_not_change(intro):
    new, old = _chunks(f"{intro}\n\n{BODY}")
    assert old[0].heading_path == ("Retry policy",)  # the intro was lost
    assert (new[0].heading_path, new[0].char_start, new[0].char_end, new[0].display_text) == ((), 0, len(intro), intro)
    assert _content(new[1:]) == _content(old) == _content(_chunks(BODY)[0], -len(intro) - 2)


def test_a_long_intro_is_split_within_the_limit_and_nothing_is_lost():
    intro = "\n\n".join(f"Paragraph {n}. " + "Some words follow here. " * 12 for n in range(20))
    new, old = _chunks(f"{intro}\n\n{BODY}")
    lead = [c for c in new if not c.heading_path]
    assert len(lead) > 3 and max(c.char_end - c.char_start for c in lead) <= 1600
    covered = {i for c in lead for i in range(c.char_start, c.char_end)}
    assert all(i in covered for i, char in enumerate(intro) if not char.isspace())
    assert _content(new[len(lead):]) == _content(old)


@pytest.mark.parametrize("text", [
    BODY, "\n \n\n" + BODY, "No heading at all.\n\nSecond paragraph.\n", "#### Deep\n\nText under it.\n\n##### Deeper\n\nMore.\n",
    "<!-- Slide number: 1 -->\n" + BODY, "\n<!-- a\nb -->\n<!-- c -->\n\n" + BODY,
], ids=["heading_first", "blank", "no_heading", "h4_only", "slide_comment", "comments"])
def test_these_files_give_the_same_chunks_as_before(text):
    new, old = _chunks(text)
    assert new == old and new


def test_deep_headings_before_the_first_h1_to_h3_belong_to_the_intro():
    new, _ = _chunks("#### Deep\n\nText under it.\n\n" + BODY)
    assert (new[0].heading_path, new[0].display_text) == ((), "#### Deep\n\nText under it.")


def test_a_hash_line_in_a_code_fence_is_not_the_first_heading():
    intro = "Run this:\n\n```\n# not a heading\npip install x\n```"
    new, _ = _chunks(f"{intro}\n\n{BODY}")
    assert (new[0].heading_path, new[0].display_text) == ((), intro) and new[1].heading_path == ("Retry policy",)


def test_text_beside_a_comment_is_kept():
    assert _chunks("<!-- Slide number: 1 -->\nSubtitle text\n" + BODY)[0][0].display_text.endswith("Subtitle text")
