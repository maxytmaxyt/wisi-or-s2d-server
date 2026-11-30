"""
qr.py – Eigenständiger Offline-QR-Code-Generator (ISO 18004, Version 1–5, ECC L)
================================================================================
Erzeugt direkt im LAN (ohne Internet/CDN) scannbare QR-Codes als SVG-Grafik
für die „Auf Handy öffnen“-Übergabe (/clip/{prog_idx}).
"""
from __future__ import annotations

import html

# (version, size, total_data_bytes, ec_codewords) für Single-Block ECC Level L
_VERSIONS: tuple[tuple[int, int, int, int], ...] = (
    (1, 21, 19, 7),
    (2, 25, 34, 10),
    (3, 29, 55, 15),
    (4, 33, 80, 20),
    (5, 37, 108, 26),
)

# Precomputed GF(256) exp/log tables with primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_encode(data: list[int], ec_count: int) -> list[int]:
    gen = [1]
    for i in range(ec_count):
        nxt = [0] * (len(gen) + 1)
        root = _EXP[i]
        for j, c in enumerate(gen):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        gen = nxt
    msg = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = msg[i]
        if coef != 0:
            for j in range(1, len(gen)):
                msg[i + j] ^= _gf_mul(gen[j], coef)
    return msg[len(data) :]


def _encode_bytes(payload: bytes) -> tuple[int, list[int]]:
    chosen = _VERSIONS[-1]
    for item in _VERSIONS:
        if len(payload) <= item[2] - 2:
            chosen = item
            break
    else:
        payload = payload[: chosen[2] - 2]
    _ver, size, total_data, ec_cnt = chosen

    bits: list[int] = [0, 1, 0, 0]  # Byte mode (0100)
    n = len(payload)
    for b in range(7, -1, -1):
        bits.append((n >> b) & 1)
    for byte in payload:
        for b in range(7, -1, -1):
            bits.append((byte >> b) & 1)
    for _ in range(min(4, total_data * 8 - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)
    data = [
        sum(bits[i + k] << (7 - k) for k in range(8))
        for i in range(0, len(bits), 8)
    ]
    pad_bytes = (0xEC, 0x11)
    idx = 0
    while len(data) < total_data:
        data.append(pad_bytes[idx & 1])
        idx += 1
    return size, data + _rs_encode(data, ec_cnt)


def build_qr_matrix(text: str) -> list[list[bool]]:
    """Erstellt die binäre QR-Code-Matrix (ECC L, Maske 0) für eine URL."""
    size, codewords = _encode_bytes(text.encode("utf-8"))
    mat: list[list[bool | None]] = [[None] * size for _ in range(size)]
    func: list[list[bool]] = [[False] * size for _ in range(size)]

    def _set(r: int, c: int, val: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            mat[r][c] = val
            func[r][c] = True

    def _place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_edge = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set(r, c, in_outer and (on_edge or in_core))

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    if size >= 25:  # Single bottom-right alignment pattern (Version 2..5)
        ar = ac = size - 7
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                _set(ar + dr, ac + dc, max(abs(dr), abs(dc)) != 1)

    for i in range(8, size - 8):
        val = (i & 1) == 0
        _set(6, i, val)
        _set(i, 6, val)

    _set(size - 8, 8, True)  # Dark module

    # Format information bits for ECC L (01) + Mask 0 (000) -> 0x77C4 (MSB first)
    fmt_bits = [(0x77C4 >> b) & 1 == 1 for b in range(14, -1, -1)]
    coords_a = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    coords_b = [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]
    for (r, c), bit in zip(coords_a, fmt_bits, strict=True):
        _set(r, c, bit)
    for (r, c), bit in zip(coords_b, fmt_bits, strict=True):
        _set(r, c, bit)

    # Place data bits (right-to-left 2-col zigzag, skipping col 6) + Mask 0 ((r + c) % 2 == 0)
    all_bits = [(cw >> b) & 1 == 1 for cw in codewords for b in range(7, -1, -1)]
    bit_i = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for c in (col, col - 1):
                if not func[r][c]:
                    raw_bit = all_bits[bit_i] if bit_i < len(all_bits) else False
                    bit_i += 1
                    mat[r][c] = raw_bit ^ (((r + c) & 1) == 0)
        up = not up
        col -= 2

    return [[bool(cell) for cell in row] for row in mat]


def render_qr_svg(text: str, box_px: int = 220) -> str:
    """Rendert den QR-Code als sauberes SVG mit Quiet-Zone (ohne Netzwerkabhängigkeit)."""
    mat = build_qr_matrix(text)
    n = len(mat)
    quiet = 3
    dim = n + quiet * 2
    rects = [
        f'<rect x="{c + quiet}" y="{r + quiet}" width="1" height="1"/>'
        for r, row in enumerate(mat)
        for c, on in enumerate(row)
        if on
    ]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{box_px}" height="{box_px}" role="img" aria-label="QR Code {html.escape(text)}">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
        f'<g fill="#0f172a">{"".join(rects)}</g></svg>'
    )
