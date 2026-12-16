#!/usr/bin/env python3
"""
Add a Code128 "REF" barcode strip to the bottom of every Speedy label in a PDF.

- Ref is read from the label's own text layer ("реф1: #110114056").
- The original label is squeezed VERTICALLY only (X scale stays 100%), so the
  tracking barcode keeps its exact bar widths -> it scans exactly as before,
  the bars are just a bit shorter.
- Page size is unchanged (same label stock, same printer settings).
- Barcode is drawn as vector bars, module width snapped to thermal printer dots.

Usage:
    python speedy_ref_barcode.py label.pdf                  # -> label_ref.pdf
    python speedy_ref_barcode.py label.pdf -o out.pdf --strip-mm 16 --dpi 203
    python speedy_ref_barcode.py a.pdf b.pdf --merge        # -> one merged PDF
    python speedy_ref_barcode.py a.pdf b.pdf --merge -o all.pdf

With --merge, pages keep input order; a parcel whose tracking number already
appeared (same label downloaded twice) is skipped unless --keep-duplicates.

Requires: pip install pymupdf python-barcode
"""
import argparse
import warnings
warnings.filterwarnings("ignore", message=".*pkg_resources.*")
import re
import sys
from datetime import datetime
from pathlib import Path

import pymupdf
from barcode.codex import Code128

# full parcel barcode line, e.g. "1 - 000 6 386 450 567 8 - 002 000 401 09 1 9" (unique per parcel)
TRK_RE = re.compile(r"^(\d+ - \d{3} \d \d{3} \d{3} \d{3} \d - [\d ]+?)\s*$", re.M)
REF_RE = re.compile(r"реф\s*1\s*:\s*(#?\d+)", re.IGNORECASE)
MM = 72 / 25.4


def code128_modules(data: str) -> str:
    """Return the Code128 module pattern as a '1'/'0' string (quiet zones excluded)."""
    return Code128(data).build()[0]


def draw_barcode(page, modules: str, x0: float, y0: float, height: float, module_w: float):
    shape = page.new_shape()
    i, n = 0, len(modules)
    while i < n:
        if modules[i] == "1":
            j = i
            while j < n and modules[j] == "1":
                j += 1
            shape.draw_rect(pymupdf.Rect(x0 + i * module_w, y0, x0 + j * module_w, y0 + height))
            i = j
        else:
            i += 1
    shape.finish(color=None, fill=(0, 0, 0), width=0)
    shape.commit()


def process(src: Path, out, strip_mm: float, dpi: int, seen=None, ref_regex=REF_RE) -> list:
    """Append stamped pages of src to the open PDF `out`. Returns report rows."""
    doc = pymupdf.open(src)
    report = []
    dot = 72 / dpi  # one printer dot in points

    for pno, page in enumerate(doc):
        W, H = page.rect.width, page.rect.height
        txt = page.get_text()
        t = TRK_RE.search(txt)
        if seen is not None and t:
            if t.group(1) in seen:
                report.append((pno + 1, "dup", f"DUPLICATE tracking {t.group(1)} - skipped"))
                continue
            seen.add(t.group(1))
        m = ref_regex.search(txt)
        newp = out.new_page(width=W, height=H)

        if not m:
            newp.show_pdf_page(newp.rect, doc, pno)  # untouched
            report.append((pno + 1, None, "NO REF - left unchanged"))
            continue

        ref = m.group(1)
        if not ref.startswith("#"):
            ref = "#" + ref
        strip = strip_mm * MM

        # 1) original label, Y-squeezed into top area, X untouched
        newp.show_pdf_page(pymupdf.Rect(0, 0, W, H - strip), doc, pno, keep_proportion=False)

        # 2) separator line
        sep_y = H - strip + 1.5
        newp.draw_line((4, sep_y), (W - 4, sep_y), color=(0, 0, 0), width=0.8)

        # 3) text + barcode
        modules = code128_modules(ref)
        text = f"REF: {ref}"
        fs = 11
        text_w = pymupdf.get_text_length(text, fontname="hebo", fontsize=fs)
        gap = 4 * MM
        quiet = 10  # modules each side

        # module width: largest whole number of printer dots that fits
        avail = W - 2 * 3 * MM - text_w - gap
        dots = max(2, min(4, int(avail / ((len(modules) + 2 * quiet) * dot))))
        mw = dots * dot
        bc_w = len(modules) * mw

        total = text_w + gap + bc_w
        x = (W - total) / 2
        bar_top = sep_y + 2.5 * MM
        bar_h = H - bar_top - 2 * MM
        newp.insert_text((x, bar_top + bar_h / 2 + fs * 0.35), text, fontname="hebo", fontsize=fs)
        draw_barcode(newp, modules, x + text_w + gap, bar_top, bar_h, mw)
        report.append((pno + 1, ref, f"ok ({dots} dots/module @ {dpi}dpi)"))

    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*", type=Path, help="label PDFs (none = open a file picker)")
    ap.add_argument("-o", "--output", type=Path, help="output file (single input, or with --merge)")
    ap.add_argument("--merge", action="store_true", help="put all inputs into one PDF")
    ap.add_argument("--keep-duplicates", action="store_true", help="with --merge, keep repeated tracking numbers")
    ap.add_argument("--strip-mm", type=float, default=16.0, help="height of ref strip in mm (default 16)")
    ap.add_argument("--dpi", type=int, default=203, help="label printer dpi for bar snapping (203 or 300)")
    a = ap.parse_args()

    if not a.inputs:  # double-clicked: let the user pick files
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True)
            picked = filedialog.askopenfilenames(title="Select Speedy label PDFs",
                                                 filetypes=[("PDF", "*.pdf")])
            root.destroy()
        except Exception as e:
            sys.exit(f"No files given and file picker unavailable ({e}). Drag PDFs onto the .bat instead.")
        if not picked:
            sys.exit("No files selected.")
        a.inputs = [Path(x) for x in picked]
        if len(a.inputs) > 1:
            a.merge = True

    if a.output and len(a.inputs) > 1 and not a.merge:
        sys.exit("-o with several inputs needs --merge")

    def show(name, rep):
        missing = [r for r in rep if r[1] is None]
        dups = [r for r in rep if r[1] == "dup"]
        ok = len(rep) - len(missing) - len(dups)
        print(f"  {name}: {ok}/{len(rep)} pages stamped" + (f", {len(dups)} duplicate(s) skipped" if dups else ""))
        for p, _, st in missing + dups:
            print(f"    page {p}: {st}")
        return len(missing)

    bad = 0
    if a.merge:
        dst = a.output or a.inputs[0].with_name(
            f"speedy_ref_merged_{datetime.now():%Y%m%d_%H%M%S}.pdf")
        out = pymupdf.open()
        seen = None if a.keep_duplicates else set()
        for src in a.inputs:
            bad += show(src.name, process(src, out, a.strip_mm, a.dpi, seen))
        out.save(dst, garbage=3, deflate=True)
        print(f"-> {dst.name}: {len(out)} pages total")
    else:
        for src in a.inputs:
            dst = a.output or src.with_name(src.stem + "_ref.pdf")
            out = pymupdf.open()
            bad += show(src.name, process(src, out, a.strip_mm, a.dpi))
            out.save(dst, garbage=3, deflate=True)
            print(f"  -> {dst.name}")
    sys.exit(1 if bad else 0)

if __name__ == "__main__":
    main()
