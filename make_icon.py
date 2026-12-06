"""Draws the arc-reactor app icon (icon.png) with no dependencies: python3 make_icon.py"""
import math, struct, zlib

N, SS = 512, 2


def px(x, y):
    dx, dy = (x - .5) * 2, (y - .5) * 2
    r = math.hypot(dx, dy)
    a = math.degrees(math.atan2(dy, dx)) % 360
    col = [1 + 4 * (1 - r), 6 + 14 * (1 - r), 16 + 34 * (1 - r)]        # deep blue background
    def add(c, k):
        for i in range(3):
            col[i] = col[i] * (1 - k) + c[i] * k
    glow = math.exp(-((r - .84) / .07) ** 2) * .25 + math.exp(-(r / .45) ** 2) * .30
    add((60, 200, 255), min(glow, .6))
    if .80 <= r <= .88: add((120, 225, 255), 1)                          # outer ring
    if .74 <= r <= .76: add((40, 150, 210), .9)
    if .46 <= r <= .70 and 7 < (a % 36) < 29: add((70, 200, 245), 1)    # ten coil segments
    if .46 <= r <= .70 and 7 < (a % 36) < 29 and r > .64: add((200, 245, 255), .5)
    if .40 <= r <= .44: add((150, 235, 255), 1)                          # inner ring
    if r < .34:
        add((235, 252, 255), max(0, 1 - r / .34) ** .6 * .95 + .15)      # white-hot core
    return col


rows = []
for j in range(N):
    row = bytearray([0])
    for i in range(N):
        s = [0, 0, 0]
        for sj in range(SS):
            for si in range(SS):
                c = px((i + (si + .5) / SS) / N, (j + (sj + .5) / SS) / N)
                for k in range(3): s[k] += c[k]
        row += bytes(min(255, int(v / (SS * SS))) for v in s)
    rows.append(bytes(row))


def chunk(t, d):
    c = struct.pack(">I", len(d)) + t + d
    return c + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)


png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 2, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))
open("icon.png", "wb").write(png)
print("icon.png", len(png), "bytes")
