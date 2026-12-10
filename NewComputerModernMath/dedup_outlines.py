#!/usr/bin/env fontforge -lang=py -script
"""
Find glyphs containing duplicated outlines of a base glyph and optionally
replace them with references.

Usage:
    # Dry run (report only, no changes):
    fontforge -lang=py -script dedup_outlines.py font.sfd A

    # Apply replacements and save:
    fontforge -lang=py -script dedup_outlines.py font.sfd A --apply

    # Custom tolerance (default 5.0) and replacement threshold (default 3.2):
    fontforge -lang=py -script dedup_outlines.py font.sfd A --apply --search-tol=8 --max-dev=4

Arguments:
    font.sfd      - Path to the font file (.sfd, .otf, .ttf, etc.)
    base_glyph    - Glyph name to search for (e.g. "A", "B", "zero")
    --apply       - Actually perform replacements and save (without this, dry run)
    --search-tol=N  - Search tolerance for finding candidates (default: 5.0)
    --max-dev=N     - Max deviation threshold for replacement (default: 3.2)
    --output=PATH   - Output file path (default: overwrites input)
"""

import fontforge
import sys
import math
import os

# ============================================================
# Defaults
# ============================================================
DEFAULT_SEARCH_TOLERANCE = 5.0
DEFAULT_MAX_DEVIATION = 3.2  # just above 3.162 (sqrt(10))

# ============================================================

def get_contours(glyph):
    """Extract contour data from a glyph's foreground layer."""
    layer = glyph.foreground
    contours = []
    for contour in layer:
        points = []
        for point in contour:
            points.append((point.x, point.y, point.on_curve))
        if points:
            contours.append(points)
    return contours


def contour_bbox(contour):
    xs = [p[0] for p in contour]
    ys = [p[1] for p in contour]
    return (min(xs), min(ys), max(xs), max(ys))


def contour_signature(contour):
    bbox = contour_bbox(contour)
    w = round(bbox[2] - bbox[0])
    h = round(bbox[3] - bbox[1])
    return (len(contour), w, h)


def contours_match_detailed(contour_a, contour_b, tolerance):
    """Check if two contours match with a uniform translation offset.
    Returns (matched, dx, dy, max_residual)."""
    if len(contour_a) != len(contour_b):
        return False, 0, 0, float('inf')

    for pa, pb in zip(contour_a, contour_b):
        if pa[2] != pb[2]:
            return False, 0, 0, float('inf')

    dx = contour_b[0][0] - contour_a[0][0]
    dy = contour_b[0][1] - contour_a[0][1]

    max_residual = 0.0
    for pa, pb in zip(contour_a, contour_b):
        rx = abs((pa[0] + dx) - pb[0])
        ry = abs((pa[1] + dy) - pb[1])
        residual = math.sqrt(rx * rx + ry * ry)
        max_residual = max(max_residual, residual)

    matched = max_residual <= tolerance
    return matched, dx, dy, max_residual


def normalize_contour_start(contour):
    if not contour:
        return contour
    best_idx = 0
    best_xy = (contour[0][0], contour[0][1])
    for i, p in enumerate(contour):
        if (p[0], p[1]) < best_xy:
            best_xy = (p[0], p[1])
            best_idx = i
    return contour[best_idx:] + contour[:best_idx]


def find_matching_contours(base_contours, candidate_contours, tolerance):
    """Check if ALL base contours appear among the candidate contours.
    Returns dict: base_idx -> (candidate_idx, dx, dy, max_residual), or None."""
    if len(base_contours) > len(candidate_contours):
        return None

    base_norm = [normalize_contour_start(c) for c in base_contours]
    cand_norm = [normalize_contour_start(c) for c in candidate_contours]

    cand_sigs = [contour_signature(c) for c in cand_norm]
    base_sigs = [contour_signature(c) for c in base_norm]

    sig_margin = tolerance * 2 + 10

    used_candidates = set()
    matches = {}
    common_offset = None

    for bi, bc in enumerate(base_norm):
        b_sig = base_sigs[bi]
        found = False
        for ci, cc in enumerate(cand_norm):
            if ci in used_candidates:
                continue
            c_sig = cand_sigs[ci]
            if b_sig[0] != c_sig[0]:
                continue
            if abs(b_sig[1] - c_sig[1]) > sig_margin:
                continue
            if abs(b_sig[2] - c_sig[2]) > sig_margin:
                continue

            matched, dx, dy, max_res = contours_match_detailed(bc, cc, tolerance)
            if matched:
                if common_offset is None:
                    common_offset = (dx, dy)
                elif (abs(dx - common_offset[0]) > tolerance or
                      abs(dy - common_offset[1]) > tolerance):
                    continue

                matches[bi] = (ci, dx, dy, max_res)
                used_candidates.add(ci)
                found = True
                break

        if not found:
            return None

    return matches


def already_references(glyph, base_glyph_name):
    for ref in glyph.references:
        if ref[0] == base_glyph_name:
            return True
    return False


def replace_with_reference(glyph, base_glyph_name, matched_contour_indices, dx, dy):
    """Remove matched contours from the glyph and add a reference to the base glyph.

    matched_contour_indices: set of contour indices (in the original layer) to remove.
    dx, dy: translation offset for the reference.
    """
    layer = glyph.foreground

    # Build a new layer with only the non-matched contours
    new_layer = fontforge.layer()
    for i, contour in enumerate(layer):
        if i not in matched_contour_indices:
            new_layer += contour

    # Replace the foreground layer
    glyph.foreground = new_layer

    # Add the reference with translation
    # FontForge reference transform is a 6-element tuple: (xx, xy, yx, yy, dx, dy)
    transform = (1, 0, 0, 1, dx, dy)
    glyph.addReference(base_glyph_name, transform)


def parse_args(argv):
    """Parse command line arguments."""
    font_path = None
    base_glyph_name = None
    apply_mode = False
    search_tol = DEFAULT_SEARCH_TOLERANCE
    max_dev = DEFAULT_MAX_DEVIATION
    output_path = None

    positional = []
    for arg in argv[1:]:
        if arg == "--apply":
            apply_mode = True
        elif arg.startswith("--search-tol="):
            search_tol = float(arg.split("=", 1)[1])
        elif arg.startswith("--max-dev="):
            max_dev = float(arg.split("=", 1)[1])
        elif arg.startswith("--output="):
            output_path = arg.split("=", 1)[1]
        elif not arg.startswith("-"):
            positional.append(arg)

    if len(positional) < 2:
        print("Usage: fontforge -lang=py -script dedup_outlines.py font.sfd base_glyph [--apply] [--search-tol=N] [--max-dev=N] [--output=PATH]")
        sys.exit(1)

    font_path = positional[0]
    base_glyph_name = positional[1]

    return font_path, base_glyph_name, apply_mode, search_tol, max_dev, output_path


def main():
    font_path, base_glyph_name, apply_mode, search_tol, max_dev, output_path = parse_args(sys.argv)

    if output_path is None:
        output_path = font_path

    mode_str = "APPLY" if apply_mode else "DRY RUN"
    print("[%s] Opening font: %s" % (mode_str, font_path))
    font = fontforge.open(font_path)

    if base_glyph_name not in font:
        print("ERROR: Base glyph '%s' not found in font." % base_glyph_name)
        sys.exit(1)

    base_glyph = font[base_glyph_name]
    base_contours = get_contours(base_glyph)

    if not base_contours:
        print("ERROR: Base glyph '%s' has no outlines." % base_glyph_name)
        sys.exit(1)

    total_base_points = sum(len(c) for c in base_contours)
    print("Base glyph: '%s' — %d contour(s), %d points total" % (
        base_glyph_name, len(base_contours), total_base_points))
    print("Search tolerance: %.1f units" % search_tol)
    print("Replacement threshold: %.1f units (max deviation)" % max_dev)
    print("")
    print("Scanning all glyphs...")
    print("=" * 70)

    # Collect candidates: (glyph_name, dx, dy, extra, max_dev, matched_indices)
    candidates = []
    ref_already = []

    for glyph in font.glyphs():
        if glyph.glyphname == base_glyph_name:
            continue
        if glyph.glyphname.startswith("."):
            continue

        if already_references(glyph, base_glyph_name):
            ref_already.append(glyph.glyphname)
            continue

        candidate_contours = get_contours(glyph)
        if not candidate_contours:
            continue

        result = find_matching_contours(base_contours, candidate_contours, search_tol)
        if result is not None:
            overall_max_dev = max(v[3] for v in result.values())
            dx, dy = result[0][1], result[0][2]
            matched_indices = set(v[0] for v in result.values())
            extra = len(candidate_contours) - len(base_contours)
            candidates.append((glyph.glyphname, dx, dy, extra, overall_max_dev, matched_indices))

    # Report
    print("")
    if ref_already:
        print("Glyphs that ALREADY reference '%s' (%d):" % (base_glyph_name, len(ref_already)))
        for name in sorted(ref_already):
            print("  ✓ %s" % name)
        print("")

    if not candidates:
        print("No near-duplicate outlines of '%s' found." % base_glyph_name)
        font.close()
        return

    # Split into replaceable vs. skipped
    to_replace = [(n, dx, dy, ex, md, mi) for n, dx, dy, ex, md, mi in candidates if md <= max_dev]
    to_skip = [(n, dx, dy, ex, md, mi) for n, dx, dy, ex, md, mi in candidates if md > max_dev]

    # Sort both by deviation
    to_replace.sort(key=lambda x: (x[4], x[0]))
    to_skip.sort(key=lambda x: (x[4], x[0]))

    if to_replace:
        action = "REPLACING" if apply_mode else "Would replace"
        print("%s duplicated outlines of '%s' in %d glyph(s):" % (action, base_glyph_name, len(to_replace)))
        print("")
        print("  %-24s  %-8s  %-18s  %s" % ("Glyph", "MaxDev", "Offset", "Extra contours"))
        print("  %-24s  %-8s  %-18s  %s" % ("─" * 24, "─" * 8, "─" * 18, "─" * 16))

        for name, dx, dy, extra, mdev, mindices in to_replace:
            if mdev == 0:
                dev_str = "0 exact"
            else:
                dev_str = "%.3f" % mdev
            offset_str = "(%+.1f, %+.1f)" % (dx, dy) if (dx != 0 or dy != 0) else "none"
            extra_str = "+%d" % extra if extra > 0 else ""
            print("  %-24s  %-8s  %-18s  %s" % (name, dev_str, offset_str, extra_str))
        print("")

    if to_skip:
        print("Skipping %d glyph(s) (deviation > %.1f):" % (len(to_skip), max_dev))
        print("")
        for name, dx, dy, extra, mdev, mindices in to_skip:
            print("  %-24s  MaxDev=%.3f" % (name, mdev))
        print("")

    # Apply replacements
    if apply_mode and to_replace:
        print("Applying replacements...")
        replaced_count = 0
        for name, dx, dy, extra, mdev, matched_indices in to_replace:
            glyph = font[name]
            replace_with_reference(glyph, base_glyph_name, matched_indices, dx, dy)
            glyph.autoHint()
            replaced_count += 1
            print("  ✓ %s — removed %d contour(s), added reference to '%s' at (%+.1f, %+.1f)" % (
                name, len(matched_indices), base_glyph_name, dx, dy))

        print("")
        print("Replaced %d glyph(s)." % replaced_count)
        print("Saving to: %s" % output_path)
        font.save(output_path)
        print("Done!")
    elif apply_mode:
        print("Nothing to replace.")
    else:
        print("Dry run complete. Re-run with --apply to perform replacements.")

    print("")
    font.close()


if __name__ == "__main__":
    main()
