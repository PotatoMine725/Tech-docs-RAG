"""Generated PDFs for the quality checks (U2): several pages, images, old Vietnamese fonts, and password protection.

No PDF writer is installed, so the standard security handler (ISO 32000-1, 7.6.3) is written out here for the tests only:
RC4 128-bit (revision 3) and AES 128-bit (revision 4). AES 256-bit (revision 6) is not covered.
"""
import hashlib
from dataclasses import dataclass

_PAD = bytes.fromhex("28bf4e5e4e758a4164004e56fffa01082e2e00b6d0683e802f0ca9fe6453697a")
_ID = b"0123456789abcdef"
_PERMISSIONS = -3904  # nothing allowed: no copying, no printing


@dataclass(frozen=True)
class Page:
    lines: tuple[str, ...] = ()
    image: float = 0.0  # share of the page the picture covers; 0 = no picture


def _rc4(key: bytes, data: bytes) -> bytes:
    state, j = list(range(256)), 0
    for i in range(256):
        j = (j + state[i] + key[i % len(key)]) % 256
        state[i], state[j] = state[j], state[i]
    out, i, j = bytearray(), 0, 0
    for byte in data:
        i = (i + 1) % 256
        j = (j + state[i]) % 256
        state[i], state[j] = state[j], state[i]
        out.append(byte ^ state[(state[i] + state[j]) % 256])
    return bytes(out)


def _rc4_rounds(key: bytes, data: bytes) -> bytes:
    for number in range(20):
        data = _rc4(bytes(byte ^ number for byte in key), data)
    return data


def _aes(key: bytes, data: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # installed with pdfminer.six

    padding, vector = 16 - len(data) % 16, b"\x07" * 16
    encryptor = Cipher(algorithms.AES(key), modes.CBC(vector)).encryptor()
    return vector + encryptor.update(data + bytes([padding]) * padding) + encryptor.finalize()


class _Protection:
    def __init__(self, user: str, owner: str, aes: bool) -> None:
        def padded(password: str) -> bytes:
            return (password.encode() + _PAD)[:32]

        def digest(data: bytes, rounds: int = 51) -> bytes:
            for _ in range(rounds):
                data = hashlib.md5(data).digest()
            return data
        self.aes = aes
        self.o = _rc4_rounds(digest(padded(owner)), padded(user))
        self.key = digest(padded(user) + self.o + _PERMISSIONS.to_bytes(4, "little", signed=True) + _ID)
        self.u = _rc4_rounds(self.key, hashlib.md5(_PAD + _ID).digest()) + bytes(16)

    def encrypt(self, number: int, data: bytes) -> bytes:
        salt = b"sAlT" if self.aes else b""
        key = hashlib.md5(self.key + number.to_bytes(3, "little") + b"\0\0" + salt).digest()
        return _aes(key, data) if self.aes else _rc4(key, data)

    def dictionary(self) -> bytes:
        method = (b"/V 4 /R 4 /CF << /StdCF << /CFM /AESV2 /AuthEvent /DocOpen /Length 16 >> >> /StmF /StdCF /StrF /StdCF"
                  if self.aes else b"/V 2 /R 3")
        return (b"<< /Filter /Standard " + method + b" /Length 128 /P %d /O <%s> /U <%s> >>"
                % (_PERMISSIONS, self.o.hex().encode(), self.u.hex().encode()))


def make_pdf(*pages: Page | tuple[str, ...], user: str = "", owner: str = "", aes: bool = False) -> bytes:
    """A PDF with one Helvetica text block and at most one grey picture per page. Text is written as Windows-1252 bytes
    (WinAnsiEncoding), the way old Vietnamese fonts store it. Protected when `user` or `owner` is given."""
    protection = _Protection(user, owner or user, aes) if user or owner else None
    pages = [page if isinstance(page, Page) else Page(tuple(page)) for page in pages]
    kids = " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
    objects: list[tuple[bytes, bytes | None]] = [
        (b"<< /Type /Catalog /Pages 2 0 R >>", None),
        (f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(), None),
        (b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>", None),
        (b"/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8", b"\x80"),
    ]
    for i, page in enumerate(pages):
        content = b""
        if page.image:
            content += f"q 612 0 0 {792 * page.image:.1f} 0 0 cm /Im1 Do Q\n".encode()
        text = b" ".join(b"(" + line.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
                         + b") Tj T*" for line in page.lines)
        content += b"BT /F1 12 Tf 72 720 Td 14 TL " + text + b" ET"
        picture = " /XObject << /Im1 4 0 R >>" if page.image else ""
        objects.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {6 + 2 * i} 0 R "
                        f"/Resources << /Font << /F1 3 0 R >>{picture} >> >>".encode(), None))
        objects.append((b"", content))
    out, offsets = b"%PDF-1.6\n", []
    for number, (body, stream) in enumerate(objects, 1):
        offsets.append(len(out))
        if stream is not None:
            data = protection.encrypt(number, stream) if protection else stream
            body = b"<< " + body + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    trailer = b"/Root 1 0 R"
    if protection:
        offsets.append(len(out))
        out += b"%d 0 obj\n" % len(offsets) + protection.dictionary() + b"\nendobj\n"
        trailer += b" /Encrypt %d 0 R /ID [<%s> <%s>]" % (len(offsets), _ID.hex().encode(), _ID.hex().encode())
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return out + b"trailer\n<< /Size %d " % (len(offsets) + 1) + trailer + b" >>\nstartxref\n%d\n%%%%EOF\n" % start
