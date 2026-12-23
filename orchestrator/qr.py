"""A QR code for a short text (a pairing link), with the standard library only: ISO 18004, byte mode, error correction
level L, versions 1 to 6 (at most 134 bytes). A screen needs no more, and fewer modules are easier for a camera."""
from typing import List

# version -> (blocks, data bytes per block, error correction bytes per block)
SIZES = {1: (1, 19, 7), 2: (1, 34, 10), 3: (1, 55, 15), 4: (1, 80, 20), 5: (1, 108, 26), 6: (2, 68, 18)}
MASKS = [lambda y, x: (y + x) % 2, lambda y, x: y % 2, lambda y, x: x % 3, lambda y, x: (y + x) % 3,
         lambda y, x: (y // 2 + x // 3) % 2, lambda y, x: y * x % 2 + y * x % 3,
         lambda y, x: (y * x % 2 + y * x % 3) % 2, lambda y, x: ((y + x) % 2 + y * x % 3) % 2]


def _mul(a: int, b: int) -> int:
    """Multiply in GF(256), modulo x^8 + x^4 + x^3 + x^2 + 1."""
    r = 0
    while b:
        if b & 1: r ^= a
        a = (a << 1) ^ (0x11D if a & 0x80 else 0); b >>= 1
    return r


def _ecc(data: bytes, n: int) -> bytes:
    """`n` Reed-Solomon bytes: the rest of data * x^n divided by (x - 1)(x - 2)(x - 4)..."""
    gen, root = [1], 1
    for _ in range(n):
        gen = [a ^ b for a, b in zip(gen + [0], [0] + [_mul(g, root) for g in gen])]
        root = _mul(root, 2)
    rest = list(data) + [0] * n
    for i in range(len(data)):
        lead = rest[i]
        for j, g in enumerate(gen): rest[i + j] ^= _mul(g, lead)
    return bytes(rest[-n:])


def _codewords(data: bytes, version: int) -> bytes:
    blocks, size, ecc = SIZES[version]
    total = blocks * size
    bits = f"0100{len(data):08b}" + "".join(f"{b:08b}" for b in data) + "0000"
    bits = bits[:total * 8]
    bits += "0" * (-len(bits) % 8)
    raw = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    raw = (raw + b"\xec\x11" * total)[:total]
    parts = [raw[i * size:(i + 1) * size] for i in range(blocks)]
    return b"".join(bytes(column) for group in (parts, [_ecc(p, ecc) for p in parts]) for column in zip(*group))


def _penalty(m: List[List[int]]) -> int:
    n, score = len(m), 0
    lines = ["".join(map(str, row)) for row in m] + ["".join(map(str, col)) for col in zip(*m)]
    for line in lines:
        run = 1
        for a, b in zip(line, line[1:] + "-"):
            if a == b: run += 1
            else: score += run - 2 if run >= 5 else 0; run = 1
        for i in range(n - 10): score += 40 * (line[i:i + 11] in ("10111010000", "00001011101"))
    score += 3 * sum(m[y][x] == m[y + 1][x] == m[y][x + 1] == m[y + 1][x + 1] for y in range(n - 1) for x in range(n - 1))
    dark = sum(map(sum, m)) * 100 / (n * n)
    return score + 10 * int(abs(dark - 50) // 5)


def encode(text: str) -> List[str]:
    """The code's rows, "1" for a dark module, without the quiet zone (leave 4 light modules on every side)."""
    data = text.encode("utf-8")
    version = next((v for v, (b, s, _) in SIZES.items() if len(data) <= b * s - 2), None)
    if version is None: raise ValueError("too long for a QR code")
    n = 17 + 4 * version
    base = [[None] * n for _ in range(n)]

    def square(cy, cx, r, dark):      # a finder (r = 4 with its light border) or an alignment pattern (r = 2)
        for y in range(cy - r, cy + r + 1):
            for x in range(cx - r, cx + r + 1):
                if 0 <= y < n and 0 <= x < n: base[y][x] = int(max(abs(y - cy), abs(x - cx)) in dark)
    for i in range(n): base[6][i] = base[i][6] = 1 - i % 2
    for cy, cx in ((3, 3), (3, n - 4), (n - 4, 3)): square(cy, cx, 4, (0, 1, 3))
    if version > 1: square(n - 7, n - 7, 2, (0, 2))
    # where the format bits go (twice), kept free for now
    first = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    second = [(n - 1 - i, 8) for i in range(7)] + [(8, n - 8 + i) for i in range(8)]
    for y, x in first + second: base[y][x] = 0
    base[n - 8][8] = 1

    free, x, up = [], n - 1, True      # the zigzag, two columns at a time, from the lower right
    while x > 0:
        if x == 6: x -= 1
        for y in (range(n - 1, -1, -1) if up else range(n)):
            free += [(y, c) for c in (x, x - 1) if base[y][c] is None]
        x, up = x - 2, not up
    bits = "".join(f"{b:08b}" for b in _codewords(data, version)).ljust(len(free), "0")

    best = None
    for k, mask in enumerate(MASKS):
        m = [row[:] for row in base]
        for (y, x), b in zip(free, bits): m[y][x] = int(b) ^ (mask(y, x) == 0)
        fmt = rest = 0b01 << 3 | k     # level L, and the mask
        for _ in range(10): rest = rest << 1 ^ (0x537 if rest & 0x200 else 0)
        fmt = (fmt << 10 | rest) ^ 0x5412
        for cells in (first, second):
            for i, (y, x) in enumerate(cells): m[y][x] = fmt >> 14 - i & 1
        score = _penalty(m)
        if best is None or score < best[0]: best = (score, m)
    return ["".join(map(str, row)) for row in best[1]]
