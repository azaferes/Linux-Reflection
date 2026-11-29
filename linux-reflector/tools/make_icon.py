#!/usr/bin/env python3
"""Builds the Linux Reflector icon from assets/source/phone-artwork-1024.png.

Icon shape ("same specs as the reference icon", measured from assets/source/reference-icon-512.png):
  * full-bleed canvas, no padding, transparent corners
  * superellipse |x/c|^5 + |y/c|^5 <= 1 with c = size/2 (fit error ~0.1 px at 512)
  * no stroke or shadow

The source artwork is a 1024 px image with only ~256 px of real detail, so its edges are soft.
To get a crisp result the soft parts are rebuilt as vector shapes at 2048 px (4096 px
supersampled), and only the smooth wallpaper gradient is taken from the artwork (upscaled):
  background .... vertical gradient, grey 34 at the top to 22 at the bottom
  rim ........... faint highlight ring around the phone
  body / bezel .. black rounded rectangle
  screen ........ the wallpaper, clipped to a rounded rectangle (r = 45.8 at 1024 px)
  island ........ black pill
All coordinates below are in the 1024 px space of the source artwork.

Usage: python3 tools/make_icon.py        (needs numpy, Pillow, opencv-python)
"""
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "source" / "phone-artwork-1024.png"
OUT = ROOT / "linux_reflector" / "icons"
MASTER = ROOT / "assets" / "icon-2048.png"

K = 2            # master size = 1024 * K
SS = 2           # extra supersampling for vector edges
N = 1024 * K

# Edges measured at the steepest brightness change of the (soft) source, in 1024 px space
SCREEN = (330.4, 123.7, 685.3, 895.2)   # left, top, right, bottom
SCREEN_R = 45.8
ISLAND = (452.2, 132.9, 563.6, 167.2)
BEZEL = 9.0                             # black frame width around the screen
RIM_CENTER, RIM_WIDTH, RIM_ALPHA = 13.5, 4.5, 0.0573
BODY_RGB = np.array([3, 3, 4], np.float32)
ISLAND_RGB = np.array([2, 2, 3], np.float32)
SQUIRCLE_N = 5.0
SIZES = (512, 256, 128, 64, 48, 32)


def grow(box, d):
    return (box[0] - d, box[1] - d, box[2] + d, box[3] + d)


def rr_mask(box, radius, scale=K * SS):
    """Anti-aliased coverage mask (float 0..1) of a rounded rectangle at N x N."""
    size = 1024 * scale
    img = Image.new("L", (size, size), 0)
    ImageDraw.Draw(img).rounded_rectangle([c * scale for c in box], radius=radius * scale, fill=255)
    a = np.asarray(img, np.float32).reshape(N, SS, N, SS).mean((1, 3)) / 255.0
    return a


def squircle_alpha():
    s = N * SS
    c = s / 2
    t = (np.arange(s, dtype=np.float32) + 0.5 - c) / c
    row = np.abs(t) ** SQUIRCLE_N
    inside = (row[:, None] + row[None, :]) <= 1.0
    return inside.reshape(N, SS, N, SS).mean((1, 3)).astype(np.float32)


def wallpaper(src_rgb):
    """Screen content without the soft edge and the island, upscaled to N x N."""
    h = 1024
    def m1024(box, r):
        img = Image.new("L", (h * 4, h * 4), 0)
        ImageDraw.Draw(img).rounded_rectangle([c * 4 for c in box], radius=r * 4, fill=255)
        return np.asarray(img.resize((h, h), Image.BOX)) > 127
    scr = m1024(SCREEN, SCREEN_R)
    # the soft edge of the screen and of the island is ~8 px wide: learn colours only from pixels
    # clear of it, and repaint everything else (including the dark bezel, so it cannot bleed in)
    reliable = cv2.erode(scr.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0
    reliable &= ~m1024(grow(ISLAND, 8), 25)
    fill = ~reliable
    img = src_rgb.astype(np.float32)
    # normalised convolution: repaint each unreliable pixel with the average of nearby reliable
    # ones, trying small blur radii first. Smooth, and never pulls in the dark bezel.
    w = reliable.astype(np.float32)
    out = img.copy()
    done = reliable.copy()
    for sigma in (5, 10, 20, 40, 80):
        num = cv2.GaussianBlur(img * w[..., None], (0, 0), sigma)
        den = cv2.GaussianBlur(w, (0, 0), sigma)[..., None]
        est = num / np.maximum(den, 1e-6)
        ok = fill & ~done & (den[..., 0] > 0.04)
        out[ok] = est[ok]
        done |= ok
    bgr = cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)
    bgr = cv2.bilateralFilter(bgr, 7, 10, 4)  # removes compression blocks, keeps the gradient edges
    up = cv2.resize(bgr, (N, N), interpolation=cv2.INTER_LANCZOS4)
    return cv2.cvtColor(up, cv2.COLOR_BGR2RGB).astype(np.float32)


def main():
    src = np.asarray(Image.open(SRC).convert("RGB"))
    assert src.shape[:2] == (1024, 1024), src.shape

    y = (np.arange(N, dtype=np.float32) + 0.5) / K
    bg_gray = 34.0 - 12.0 * (y / 1023.0)
    img = np.repeat(np.repeat(bg_gray[:, None, None], N, 1), 3, 2)

    ring = rr_mask(grow(SCREEN, RIM_CENTER + RIM_WIDTH / 2), SCREEN_R + RIM_CENTER + RIM_WIDTH / 2)
    ring -= rr_mask(grow(SCREEN, RIM_CENTER - RIM_WIDTH / 2), SCREEN_R + RIM_CENTER - RIM_WIDTH / 2)
    a = (np.clip(ring, 0, 1) * RIM_ALPHA)[..., None]
    img = img * (1 - a) + 255.0 * a

    body = rr_mask(grow(SCREEN, BEZEL), SCREEN_R + BEZEL)[..., None]
    img = img * (1 - body) + BODY_RGB * body

    scr = rr_mask(SCREEN, SCREEN_R)[..., None]
    img = img * (1 - scr) + wallpaper(src) * scr

    isl = rr_mask(ISLAND, (ISLAND[3] - ISLAND[1]) / 2)[..., None]
    img = img * (1 - isl) + ISLAND_RGB * isl

    rgb = np.clip(np.rint(img), 0, 255).astype(np.uint8)
    alpha = np.clip(np.rint(squircle_alpha() * 255), 0, 255).astype(np.uint8)
    master = Image.fromarray(np.dstack([rgb, alpha]), "RGBA")

    MASTER.parent.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    master.save(MASTER, optimize=True)
    for s in SIZES:
        master.resize((s, s), Image.LANCZOS).save(OUT / f"icon-{s}.png", optimize=True)
    print("wrote", MASTER, "and", ", ".join(f"icon-{s}.png" for s in SIZES))


if __name__ == "__main__":
    sys.exit(main())
