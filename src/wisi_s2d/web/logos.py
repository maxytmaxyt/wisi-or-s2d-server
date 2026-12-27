"""
logos.py – Reiner Stdlib PNG-Senderlogo-Generator für IPTV-Apps (M3U/XMLTV/Xtream)
================================================================================
Erzeugt kompakte, gut lesbare RGBA-PNG-Senderlogos (z. B. 128×128) ohne externe
Bildbibliotheken wie Pillow – inklusive Monogramm-Font und HD-/Radio-Kennung.
"""
from __future__ import annotations

import colorsys
from functools import lru_cache
import hashlib
import re
import struct
import zlib

# Kompakte 5×7-Bitmap-Glyphen (je 7 Zeilen à 5 Bit, MSB = links)
_FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": ("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": (".####", "#....", "#....", "#....", "#....", "#....", ".####"),
    "D": ("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": ("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": (".####", "#....", "#....", "#.###", "#...#", "#...#", ".###."),
    "H": ("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"),
    "J": ("..###", "...#.", "...#.", "...#.", "#..#.", "#..#.", ".##.."),
    "K": ("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": ("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "O": (".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": (".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": ("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": ("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": ("#...#", "#...#", "#...#", "#...#", ".#.#.", ".#.#.", "..#.."),
    "W": ("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": ("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "Z": ("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    "0": (".###.", "#..##", "#.#.#", "#.#.#", "##..#", "#...#", ".###."),
    "1": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": (".###.", "#...#", "....#", "..##.", ".#...", "#....", "#####"),
    "3": ("####.", "....#", "....#", ".###.", "....#", "....#", "####."),
    "4": ("...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."),
    "5": ("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": (".###.", "#....", "####.", "#...#", "#...#", "#...#", ".###."),
    "7": ("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": (".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": (".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."),
    "+": (".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."),
    "-": (".....", ".....", ".....", "#####", ".....", ".....", "....."),
    "&": (".##..", "#..#.", ".##..", "#.#.#", "#..#.", "#..#.", ".##.#"),
    ".": (".....", ".....", ".....", ".....", ".....", "..#..", "..#.."),
    "/": ("....#", "...#.", "...#.", "..#..", ".#...", ".#...", "#...."),
    " ": (".....", ".....", ".....", ".....", ".....", ".....", "....."),
}

_BRAND_RULES: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("DAS ERSTE", "ARD", (15, 76, 156)),
    ("TAGESSCHAU", "TS24", (16, 86, 168)),
    ("ZDFINFO", "ZDFi", (234, 98, 22)),
    ("ZDF_NEO", "NEO", (4, 152, 118)),
    ("ZDFNEO", "NEO", (4, 152, 118)),
    ("ZDF", "ZDF", (245, 114, 16)),
    ("PROSIEBEN MAXX", "P7M", (175, 42, 42)),
    ("PROSIEBEN", "PRO7", (215, 25, 32)),
    ("PRO7", "PRO7", (215, 25, 32)),
    ("SAT.1 GOLD", "S1G", (196, 140, 20)),
    ("SAT.1", "SAT1", (218, 92, 18)),
    ("SAT1", "SAT1", (218, 92, 18)),
    ("KABEL EINS", "K1", (216, 112, 24)),
    ("RTLZWEI", "RTL2", (36, 98, 178)),
    ("RTL II", "RTL2", (36, 98, 178)),
    ("NITRO", "NTR", (202, 52, 34)),
    ("RTL", "RTL", (222, 40, 48)),
    ("VOX", "VOX", (210, 38, 62)),
    ("3SAT", "3SAT", (198, 24, 48)),
    ("ARTE", "ARTE", (232, 82, 22)),
    ("PHOENIX", "PHX", (24, 118, 134)),
    ("ONE", "ONE", (168, 42, 112)),
    ("KIKA", "KIKA", (22, 146, 128)),
    ("N-TV", "NTV", (188, 34, 42)),
    ("WELT", "WELT", (18, 86, 162)),
    ("EUROSPORT", "ESP", (28, 68, 152)),
    ("SPORT1", "SP1", (216, 138, 18)),
    ("TELE 5", "T5", (166, 56, 138)),
    ("DMAX", "DMAX", (26, 118, 168)),
    ("WDR", "WDR", (18, 72, 148)),
    ("NDR", "NDR", (16, 92, 156)),
    ("MDR", "MDR", (24, 108, 152)),
    ("BR", "BR", (14, 108, 164)),
    ("SWR", "SWR", (18, 116, 142)),
    ("HR", "HR", (20, 104, 162)),
    ("RBB", "RBB", (196, 36, 48)),
    ("SR", "SR", (18, 92, 158)),
    ("ORF", "ORF", (196, 26, 38)),
    ("SERVUSTV", "STV", (34, 122, 164)),
    ("SUPER RTL", "SRTL", (222, 92, 24)),
)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _extract_monogram_and_color(name: str, is_radio: bool) -> tuple[str, tuple[int, int, int]]:
    upper = re.sub(r"\s+", " ", (name or "").strip().upper())
    if not upper:
        return ("RD" if is_radio else "TV"), ((217, 138, 18) if is_radio else (32, 128, 210))

    cleaned = re.sub(r"\b(UHD|FHD|HD|SD|PLUS|TELEVISION|ALT)\b", "", upper).strip()
    for needle, label, rgb in _BRAND_RULES:
        if needle == upper or (len(needle) >= 3 and needle in upper) or (len(needle) == 2 and re.match(rf"^{needle}(\b|\s|$)", upper)):
            return label.upper()[:4], rgb

    tokens = [re.sub(r"[^A-Z0-9+&./-]", "", t) for t in (cleaned or upper).split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        label = "RD" if is_radio else "TV"
    elif len(tokens) == 1:
        label = tokens[0][:4]
    elif len(tokens[0]) <= 3 and len(tokens[1]) == 1:
        label = (tokens[0] + tokens[1])[:4]
    else:
        initials = "".join(t[0] for t in tokens[:4])
        label = initials if len(initials) >= 2 else "".join(tokens)[:4]

    if is_radio:
        digest = hashlib.sha1(upper.encode("utf-8")).digest()
        hue = 0.08 + (digest[0] / 255.0) * 0.07
        r, g, b = colorsys.hls_to_rgb(hue, 0.44, 0.72)
        return label[:4], (int(r * 255), int(g * 255), int(b * 255))

    digest = hashlib.sha1(upper.encode("utf-8")).digest()
    hue = ((digest[0] << 8) | digest[1]) / 65535.0
    r, g, b = colorsys.hls_to_rgb(hue, 0.40, 0.62)
    return label[:4], (int(r * 255), int(g * 255), int(b * 255))


def _blend(dst: tuple[int, int, int], src: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    inv = 1.0 - alpha
    return (
        max(0, min(255, int(dst[0] * inv + src[0] * alpha))),
        max(0, min(255, int(dst[1] * inv + src[1] * alpha))),
        max(0, min(255, int(dst[2] * inv + src[2] * alpha))),
    )


def _draw_text(
    buf: bytearray,
    size: int,
    text: str,
    y_top: int,
    scale: int,
    color: tuple[int, int, int, int],
) -> None:
    chars = [c if c in _FONT_5X7 else " " for c in text.upper()]
    if not chars:
        return
    char_w = 5 * scale
    gap = scale
    total_w = len(chars) * char_w + (len(chars) - 1) * gap
    x_start = (size - total_w) // 2
    r, g, b, a = color
    for idx, ch in enumerate(chars):
        glyph = _FONT_5X7[ch]
        gx0 = x_start + idx * (char_w + gap)
        for row_i, row_bits in enumerate(glyph):
            for col_i, bit in enumerate(row_bits):
                if bit != "#":
                    continue
                for sy in range(scale):
                    py = y_top + row_i * scale + sy
                    if not (0 <= py < size):
                        continue
                    row_off = py * size * 4
                    for sx in range(scale):
                        px = gx0 + col_i * scale + sx
                        if 0 <= px < size:
                            off = row_off + px * 4
                            buf[off] = r
                            buf[off + 1] = g
                            buf[off + 2] = b
                            buf[off + 3] = a


@lru_cache(maxsize=512)
def render_channel_logo_png(
    name: str,
    is_radio: bool = False,
    is_hd: bool = False,
    size: int = 128,
) -> bytes:
    """Rendert ein kompaktes RGBA-PNG-Senderlogo mit abgerundeter Kachel."""
    s = max(48, min(256, int(size)))
    label, accent = _extract_monogram_and_color(name, is_radio)
    base_dark = (17, 23, 34)
    tile_top = _blend(base_dark, accent, 0.34)
    tile_bot = _blend(base_dark, accent, 0.14)
    radius = max(8, s // 6)
    pad = max(2, s // 32)
    inner_r = radius - pad
    inner_r2 = inner_r * inner_r
    border_w = max(2, s // 42)
    bar_h = max(4, s // 14)

    buf = bytearray(s * s * 4)
    for y in range(s):
        t = y / max(1, s - 1)
        fill = (
            int(tile_top[0] * (1.0 - t) + tile_bot[0] * t),
            int(tile_top[1] * (1.0 - t) + tile_bot[1] * t),
            int(tile_top[2] * (1.0 - t) + tile_bot[2] * t),
        )
        row_off = y * s * 4
        for x in range(s):
            cx = min(max(x, pad + inner_r), s - 1 - pad - inner_r)
            cy = min(max(y, pad + inner_r), s - 1 - pad - inner_r)
            dx = x - cx
            dy = y - cy
            d2 = dx * dx + dy * dy
            if d2 > inner_r2:
                continue
            on_border = (
                x < pad + border_w
                or x >= s - pad - border_w
                or y < pad + border_w
                or y >= s - pad - border_w
                or d2 >= (inner_r - border_w) ** 2
            )
            if y >= s - pad - bar_h - border_w and y < s - pad - border_w and (is_hd or is_radio):
                px = accent
            elif on_border:
                px = _blend(fill, accent, 0.65)
            else:
                px = fill
            off = row_off + x * 4
            buf[off] = px[0]
            buf[off + 1] = px[1]
            buf[off + 2] = px[2]
            buf[off + 3] = 255

    text_len = max(1, len(label))
    max_scale = (s - 20) // max(1, text_len * 6 - 1)
    scale = max(2, min(s // 22 if text_len <= 3 else s // 26, max_scale))
    y_shift = -bar_h // 2 if (is_hd or is_radio) else 0
    y_top = (s - 7 * scale) // 2 + y_shift - (scale if (is_hd or is_radio) else 0)
    _draw_text(buf, s, label, y_top, scale, (245, 248, 252, 255))

    if is_hd or is_radio:
        badge_txt = "RD" if is_radio else "HD"
        b_scale = max(1, s // 64)
        b_y = s - pad - bar_h - border_w - 7 * b_scale - max(3, s // 30)
        if b_y > y_top + 7 * scale + 2:
            _draw_text(buf, s, badge_txt, b_y, b_scale, (accent[0], accent[1], accent[2], 255))

    stride = s * 4
    rows = [b"\x00" + bytes(buf[y * stride : (y + 1) * stride]) for y in range(s)]
    ihdr = struct.pack(">IIBBBBB", s, s, 8, 6, 0, 0, 0)
    raw = zlib.compress(b"".join(rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", raw)
        + _png_chunk(b"IEND", b"")
    )


__all__ = ["render_channel_logo_png"]
