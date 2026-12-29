"""Generated text for the garbled-text check (U2): normal text that must not be flagged, and Vietnamese as the old
TCVN3 and VNI fonts store it when it is read as Windows-1252."""
import unicodedata

VIETNAMESE = (
    "Khi máy chủ không trả lời, ứng dụng chờ một khoảng thời gian rồi thử lại. Người dùng được báo số lần đã thử và lý do "
    "của lần cuối cùng. Việc này giúp hệ thống ổn định hơn, vì các yêu cầu không dồn vào cùng một lúc. Đọc kỹ hướng dẫn "
    "trước khi thay đổi giới hạn; mỗi dịch vụ có một giá trị riêng. Hoà, thuỷ, toán, xuân, muôn, khuỷu, quả, loã.\n")

_TCVN3 = dict(zip(
    "àảãáạăằẳẵắặâầẩẫấậđèẻẽéẹêềểễếệìỉĩíịòỏõóọôồổỗốộơờởỡớợùủũúụưừửữứựỳỷỹýỵĐÂÊÔƠƯĂ",
    "µ¶·¸¹¨»¼½¾Æ©ÇÈÉÊË®ÌÎÏÐÑªÒÓÔÕÖ×ØÜÝÞßáâãä«åæçèé¬êëìíîïñòóô\xadõö÷øùúûüýþ§¢£¤¥¦¡", strict=True))
_VNI_BASE = {"đ": "ñ", "Đ": "Ñ", "ư": "ö", "ơ": "ô", "Ư": "Ö", "Ơ": "Ô"}
_VNI_TONE = {"\u0300": "ø", "\u0301": "ù", "\u0309": "û", "\u0303": "õ", "\u0323": "ï"}
_VNI_CIRCUMFLEX = {"": "â", "\u0300": "à", "\u0301": "á", "\u0309": "å", "\u0303": "ã", "\u0323": "ä"}
_VNI_BREVE = {"": "ê", "\u0300": "è", "\u0301": "é", "\u0309": "ú", "\u0303": "ü", "\u0323": "ë"}
_VNI_I = {"ì": "ì", "í": "í", "ỉ": "æ", "ĩ": "ó", "ị": "ò", "ỵ": "î"}


def to_tcvn3(text: str) -> str:
    return "".join(_TCVN3.get(c, c) for c in unicodedata.normalize("NFC", text))


def _vni(char: str) -> str:
    if char in _VNI_I:
        return _VNI_I[char]
    marks = unicodedata.normalize("NFD", char)
    base, tone = marks[0], "".join(m for m in marks[1:] if m in _VNI_TONE)
    if "\u031b" in marks:  # horn: ơ, ư
        base = _VNI_BASE[unicodedata.normalize("NFC", base + "\u031b")]
    if "\u0302" in marks:
        return base + _VNI_CIRCUMFLEX[tone]
    if "\u0306" in marks:
        return base + _VNI_BREVE[tone]
    return _VNI_BASE.get(char, base + _VNI_TONE.get(tone, ""))


def to_vni(text: str) -> str:
    return "".join(_vni(c) if c.isalpha() else c for c in unicodedata.normalize("NFC", text))


TCVN3, VNI = to_tcvn3(VIETNAMESE), to_vni(VIETNAMESE)

NORMAL = {
    "vietnamese": VIETNAMESE,
    "vietnamese_nfd": unicodedata.normalize("NFD", VIETNAMESE),
    "vietnamese_upper": VIETNAMESE.upper(),
    "english": "The server retries. Windows® and Office™ are trademarks; © 2024. It costs £5 or ¥700, ±2%, 20 °C.\n" * 5,
    "french": ("En août, l'élève naïf a goûté un gâteau égoïste où la poésie, l'aéroport et le jeûne coexistent : «mot», "
               "« œuvre », cœur, Noël, ambiguë, Citroën, maïs, coéquipier, hôtel, bientôt, très, déjà.\n") * 5,
    "german_spanish_portuguese": ("Größe, Übermut, »Wort«, schön. El niño comió coágulos, «sí», 1.º y 2.ª, ¿qué? "
                                  "João não põe órgãos, oceânico, ações.\n") * 5,
    "nordic": "Pimeä yö, hyvää päivää, leveä. Blåbær på øya, sjø, også, større. Överraskning, går, kött.\n" * 5,
    "code": "for (int i = 0; i < n; ++i) { a[i] = b[i] & 0xFF; } // x->y != NULL || (*p)++ $HOME %d {{}} <T>&&\n" * 10,
    "formulas": "5 µm, 10 µs, a·b, m×n, 6÷2, x² + y³, ¬p ∧ q, p¬q, ¼ cup, ½ kg, 90°, E = mc², §3, ¶2, k×n·m, α≤β\n" * 10,
    "footnotes": "The method¹ was tested² by others³ and by Smith¹.\n" * 10,
}
