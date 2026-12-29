"""Quality checks of an uploaded file (ADR-0011 D6). They run in the conversion child and only produce warnings; the text
is never changed. The one exception is a PDF without text on any page, which needs OCR and is not indexed.

All limits are PROVISIONAL: they were set before the first run, see docs/reports/2026-12-29-upload-quality-checks.md.

The PDF is read with pdfminer.six, the engine MarkItDown itself uses, so "this page has no text" means what the converter
sees. Pages are only counted here; page citations are U3.
"""
import re
from collections.abc import Callable
from dataclasses import dataclass

from knowledge_assistant.core.exceptions import NoTextExtractedError, UploadRejectedError

LITTLE_TEXT = 50  # visible characters: fewer, on a page that is mostly a picture, count as a scan with a stamp
PICTURE_PAGE = 0.5  # share of the page covered by pictures
LOST_SHARE, LOST_MIN = 0.01, 5  # characters without any meaning: U+FFFD and glyphs the PDF reader could not name
PRIVATE_SHARE, PRIVATE_MIN = 0.10, 20  # private-use characters; ordinary symbol bullets use them too
OLD_FONT_SHARE, OLD_FONT_WORDS, OLD_FONT_KINDS = 0.03, 5, 3
PAGES_NAMED = 10  # in one warning

_FENCED = re.compile(r"^ {0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)", re.M | re.S)
_INLINE_CODE = re.compile(r"(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")
_IMAGE = re.compile(r"!\[[^\]\n]*\]\(")
_TARGET = re.compile(r"\]\([^)\n]*\)")  # link and image targets: data URIs and addresses are not words
# The line under a table's header, and one row below it: a header alone is not a table (the PDF reader makes many).
_TABLE = re.compile(r"^ {0,3}\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*\n(?= {0,3}\|)", re.M)
_CID = re.compile(r"\(cid:\d+\)")
_PRIVATE = re.compile("[\ue000-\uf8ff]")
_LETTER = r"[^\W\d_]"
# What TCVN3 (.VnTime ...) leaves when it is read as Windows-1252: signs inside words, µ at the end, ® at the start.
# × ÷ · are left out: they stand between letters in formulas.
_TCVN3 = re.compile(rf"(?<={_LETTER})[¨©ª«¬\xad®¶¸¹»¼½¾](?={_LETTER})|(?<={_LETTER})µ|^\W*?®(?=\S)")
# What VNI (VNI-Times ...) leaves: a vowel followed by its accent as a second letter. Pairs that exist in Vietnamese,
# French, Spanish, Portuguese or the Nordic languages are left out (oû in août, oï in égoïste, oã in João, eä in pimeä).
_VNI = re.compile("[aeo]â|[aeouy]ø|[aeou]õ|[auy]û|[aeuy]ù|[uy]ï|[aeo]å|[ao]ä|ö[ôùøûõï]|ô[ùøûõï]", re.I)


@dataclass(frozen=True)
class PdfPages:
    total: int
    without_text: tuple[int, ...]  # page numbers, from 1: a picture or drawing with little or no text
    images: int
    blank: int = 0  # pages with nothing on them: nothing is lost, so they are not reported

    @property
    def nothing_to_read(self) -> bool:
        return self.total > 0 and len(self.without_text) + self.blank == self.total


def inspect_pdf(path: str) -> PdfPages:
    """Raises `UploadRejectedError` when the PDF needs a password to open. An owner password alone does not stop it: such
    a file opens with an empty password (owner decision 2026-12-25)."""
    from pdfminer.pdfdocument import PDFPasswordIncorrect

    try:
        return _read_pages(path)
    except PDFPasswordIncorrect as error:
        raise UploadRejectedError("encrypted", "the PDF is encrypted or password-protected; save a copy without "
                                               "protection") from error


def _read_pages(path: str) -> PdfPages:
    from pdfminer.converter import PDFPageAggregator
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage

    resources = PDFResourceManager()
    device = PDFPageAggregator(resources, laparams=None)  # no layout analysis: only what is on the page
    interpreter = PDFPageInterpreter(resources, device)
    total, without_text, images, blank = 0, [], 0, 0
    with open(path, "rb") as handle:
        for page in PDFPage.get_pages(handle, password=""):
            total += 1
            interpreter.process_page(page)
            characters, pictures, drawn = _page_content(device.get_result())
            images += len(pictures)
            if characters == 0 and not pictures and not drawn:
                blank += 1
            elif characters == 0 or (characters < LITTLE_TEXT and sum(pictures) >= PICTURE_PAGE):
                without_text.append(total)
    return PdfPages(total, tuple(without_text), images, blank)


def _page_content(page) -> tuple[int, list[float], bool]:
    """(visible characters, the share of the page each picture covers, whether lines or shapes are drawn)."""
    from pdfminer.layout import LTChar, LTContainer, LTCurve, LTImage

    left, bottom, right, top = page.bbox
    area = max((right - left) * (top - bottom), 1.0)
    characters, pictures, drawn, pending = 0, [], False, [page]
    while pending:
        for item in pending.pop():
            if isinstance(item, LTChar):
                characters += bool(item.get_text().strip())
            elif isinstance(item, LTImage):
                width = min(item.x1, right) - max(item.x0, left)
                height = min(item.y1, top) - max(item.y0, bottom)
                pictures.append(max(width, 0) * max(height, 0) / area)
            elif isinstance(item, LTCurve):  # also lines and rectangles
                drawn = True
            elif isinstance(item, LTContainer):
                pending.append(item)
    return characters, pictures, drawn


def convert_with_checks(convert: Callable[[str, str], str], path: str, extension: str,
                        out_of_memory: Callable[[BaseException], bool]) -> tuple[str, list[str]]:
    """The converted text and its warnings. The page check comes first: a scan is not worth converting."""
    pages, warnings = None, []
    if extension == ".pdf":
        try:
            pages = inspect_pdf(path)
        except UploadRejectedError:
            raise
        except Exception as error:
            if out_of_memory(error):
                raise
            warnings.append("the pages could not be checked, so pages without text are not reported")
        if pages and pages.nothing_to_read:
            raise NoTextExtractedError(pages.total)
    text = convert(path, extension)
    return text, warnings + text_warnings(text, extension, pages)


def text_warnings(text: str, extension: str, pages: PdfPages | None = None) -> list[str]:
    prose = _INLINE_CODE.sub(" ", _FENCED.sub("\n", text))
    warnings = []
    if pages and pages.without_text:
        numbers = pages.without_text
        named = ", ".join(map(str, numbers[:PAGES_NAMED]))
        more = f" and {len(numbers) - PAGES_NAMED} more" if len(numbers) > PAGES_NAMED else ""
        warnings.append(f"{len(numbers)} of {pages.total} pages with little or no text (page {named}{more}); what "
                        "they show as a picture cannot be searched")
    garbled = _garbled(_TARGET.sub("]", prose))
    if garbled:
        warnings.append(f"the text looks garbled: {garbled}")
    images = pages.images if pages else 0 if extension in (".txt", ".pdf") else len(_IMAGE.findall(prose))
    if images:
        warnings.append(f"{images} image{'s' * (images > 1)} skipped; text inside images cannot be searched")
    tables = 0 if extension in (".md", ".markdown", ".txt") else len(_TABLE.findall(prose))
    if tables:
        guess = "about " if extension == ".pdf" else ""  # a PDF has no tables, the reader infers them from the layout
        warnings.append(f"{guess}{tables} table{'s' * (tables > 1)} converted to text; check important values in the original")
    return warnings


def _garbled(prose: str) -> str | None:
    prose = _CID.sub("\ufffd", prose)
    visible = len("".join(prose.split()))
    lost, private = prose.count("\ufffd"), len(_PRIVATE.findall(prose))
    if lost >= max(LOST_MIN, LOST_SHARE * visible):
        return f"{lost} characters could not be read"
    if private >= max(PRIVATE_MIN, PRIVATE_SHARE * visible):
        return f"{private} characters come from a symbol font and have no readable meaning"
    words = [word for word in prose.split() if any(map(str.isalpha, word))]
    for font, pattern in (("TCVN3", _TCVN3), ("VNI", _VNI)):
        hits = [found for word in words if (found := pattern.findall(word))]
        kinds = {match.lower() for found in hits for match in found}
        if len(hits) >= max(OLD_FONT_WORDS, OLD_FONT_SHARE * len(words)) and len(kinds) >= OLD_FONT_KINDS:
            return f"it seems to use an old Vietnamese font ({font}); save the file with a Unicode font and add it again"
    return None
