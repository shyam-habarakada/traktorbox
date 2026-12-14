"""Classify MP3 header cases per dj-data-converter's offset algorithm (src/converter/offset.clj).

  A: no Xing/Info tag                      -> 0 ms
  B: Xing/Info tag, no LAME tag            -> +26 ms   (rekordbox -> Traktor)
  C: LAME tag with invalid/zero tag CRC    -> +26 ms
  D: LAME tag with valid CRC               -> 0 ms

Reads only the first frame. Returns (case, encoder_string).
"""
import struct

_BITRATES_V1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
_SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _crc16(data: bytes) -> int:
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _skip_id3(f) -> int:
    head = f.read(10)
    if head[:3] == b"ID3":
        size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
        footer = 10 if head[5] & 0x10 else 0
        return 10 + size + footer
    return 0


def classify(path: str) -> tuple[str, str]:
    with open(path, "rb") as f:
        start = _skip_id3(f)
        f.seek(start)
        buf = f.read(64 * 1024)
    # find first frame sync
    i = 0
    while i < len(buf) - 4:
        if buf[i] == 0xFF and (buf[i + 1] & 0xE0) == 0xE0:
            break
        i += 1
    else:
        return ("?", "")
    hdr = buf[i : i + 4]
    version = (hdr[1] >> 3) & 3  # 3 = MPEG1
    channel_mode = (hdr[3] >> 6) & 3
    if version == 3:
        side = 17 if channel_mode == 3 else 32
    else:
        side = 9 if channel_mode == 3 else 17
    x = i + 4 + side
    tag = buf[x : x + 4]
    if tag not in (b"Xing", b"Info"):
        return ("A", "")
    flags = struct.unpack(">I", buf[x + 4 : x + 8])[0]
    off = x + 8 + (4 if flags & 1 else 0) + (4 if flags & 2 else 0) + (100 if flags & 4 else 0) + (4 if flags & 8 else 0)
    lame = buf[off : off + 36]
    enc = lame[:9].decode("latin-1", "replace").strip("\x00 ")
    if not enc[:4].isalpha():
        return ("B", enc)
    # LAME tag CRC covers the first 190 bytes of the frame; stored in last 2 bytes of the 36-byte tag
    stored = struct.unpack(">H", lame[34:36])[0]
    calc = _crc16(buf[i : i + 190])
    return ("D" if stored and stored == calc else "C", enc)


OFFSET_MS = {"A": 0.0, "B": 26.0, "C": 26.0, "D": 0.0, "?": 0.0}
