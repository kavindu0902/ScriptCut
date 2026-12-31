"""Write assets/scriptcut.ico with 16, 32, 48, and 256 px images.

Pure Python: no Pillow. The mark is a dark rounded square with a white play
triangle and a cut bar, matching the obsidian ScriptCut studio look.
"""
import os
import struct
import zlib

SIZES = (16, 32, 48, 256)
BG = (17, 17, 19, 255)
INK = (244, 244, 245, 255)
CLEAR = (0, 0, 0, 0)


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def png_rgba(width, height, pixels):
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        start = y * width * 4
        raw.extend(pixels[start:start + width * 4])
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _chunk(b"IEND", b"")
    )


def _inside_round_rect(x, y, size, radius):
    if x < 0 or y < 0 or x >= size or y >= size:
        return False
    cx = radius if x < radius else (size - 1 - radius if x >= size - radius else x)
    cy = radius if y < radius else (size - 1 - radius if y >= size - radius else y)
    if cx == x or cy == y:
        return True
    dx = x - cx
    dy = y - cy
    return dx * dx + dy * dy <= radius * radius


def _in_triangle(px, py, a, b, c):
    def sign(p1, p2, p3):
        return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])

    b1 = sign((px, py), a, b) < 0.0
    b2 = sign((px, py), b, c) < 0.0
    b3 = sign((px, py), c, a) < 0.0
    return b1 == b2 == b3


def render(size):
    radius = max(2, round(size * 0.22))
    pixels = bytearray(size * size * 4)
    # Play triangle, slightly left of centre so the cut bar can sit beside it.
    left = size * 0.28
    right = size * 0.62
    top = size * 0.26
    bot = size * 0.74
    mid = size * 0.50
    tri = ((left, top), (right, mid), (left, bot))
    cut_x0 = size * 0.68
    cut_x1 = size * 0.78
    cut_y0 = size * 0.22
    cut_y1 = size * 0.78
    for y in range(size):
        for x in range(size):
            i = (y * size + x) * 4
            if not _inside_round_rect(x + 0.5, y + 0.5, size, radius):
                pixels[i:i + 4] = bytes(CLEAR)
                continue
            color = BG
            if _in_triangle(x + 0.5, y + 0.5, *tri):
                color = INK
            elif cut_x0 <= x + 0.5 <= cut_x1 and cut_y0 <= y + 0.5 <= cut_y1:
                color = INK
            pixels[i:i + 4] = bytes(color)
    return png_rgba(size, size, pixels)


def write_ico(path):
    images = [(size, render(size)) for size in SIZES]
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload = bytearray()
    for size, data in images:
        entries.extend(struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,
            0 if size >= 256 else size,
            0, 0, 1, 32, len(data), offset,
        ))
        payload.extend(data)
        offset += len(data)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<HHH", 0, 1, len(images)))
        fh.write(entries)
        fh.write(payload)
    return path


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(root, "scriptcut.ico")
    write_ico(path)
    print(path)


if __name__ == "__main__":
    main()
