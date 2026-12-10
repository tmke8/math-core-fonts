#!/usr/bin/env fontforge -lang=py -script
"""
Find glyphs that contain a copy of a base glyph's outlines instead of a reference.

Usage:
    fontforge -lang=py -script find_duplicate_outlines.py font.sfd [base_glyph]

Arguments:
    font.sfd      - Path to the font file (.sfd, .otf, .ttf, etc.)
    base_glyph    - Optional: glyph name to search for (default: "A")

The script uses a generous search tolerance to find near-matches, then reports
the actual maximum point deviation for each candidate so you can judge which
ones are safe to convert to references.
"""

import fontforge
import sys
import math

# ============================================================
# Configuration
# ============================================================
BASE_GLYPH = "A"
SEARCH_TOLERANCE = 5.0  # generous tolerance to find candidates

# ============================================================

def get_contours(glyph):
    """Extract contour data from a glyph's foreground layer.
    Returns a list of contours, each contour being a list of
    (x, y, on_curve) tuples."""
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
    """Compute bounding box (minx, miny, maxx, maxy) of a contour."""
    xs = [p[0] for p in contour]
    ys = [p[1] for p in contour]
    return (min(xs), min(ys), max(xs), max(ys))


def contour_signature(contour):
    """Create a rough signature for a contour: (num_points, rounded_width, rounded_height).
    Used for fast pre-filtering before expensive point-by-point comparison."""
    bbox = contour_bbox(contour)
    w = round(bbox[2] - bbox[0])
    h = round(bbox[3] - bbox[1])
    return (len(contour), w, h)


def contours_match_detailed(contour_a, contour_b, tolerance):
    """Check if two contours match, allowing for a uniform translation offset.
    Both contours must have the same number of points and the same on_curve flags.
    Returns (matched, dx, dy, max_residual) where max_residual is the maximum
    point deviation after subtracting the offset (computed from first point)."""
    if len(contour_a) != len(contour_b):
        return False, 0, 0, float('inf')

    # Check on_curve flags match
    for pa, pb in zip(contour_a, contour_b):
        if pa[2] != pb[2]:
            return False, 0, 0, float('inf')

    # Determine offset from first point
    dx = contour_b[0][0] - contour_a[0][0]
    dy = contour_b[0][1] - contour_a[0][1]

    # Measure deviation for all points
    max_residual = 0.0
    for pa, pb in zip(contour_a, contour_b):
        rx = abs((pa[0] + dx) - pb[0])
        ry = abs((pa[1] + dy) - pb[1])
        residual = math.sqrt(rx * rx + ry * ry)
        max_residual = max(max_residual, residual)

    matched = max_residual <= tolerance
    return matched, dx, dy, max_residual


def normalize_contour_start(contour):
    """Normalize contour starting point: rotate point list so that the point
    closest to the origin (by min-x then min-y) comes first. This handles
    fonts where the same shape starts at a different point index."""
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

    Returns a dict mapping base contour index ->
        (candidate contour index, dx, dy, max_residual)
    or None if not all base contours can be matched.
    """
    if len(base_contours) > len(candidate_contours):
        return None

    # Normalize all contours' starting points
    base_norm = [normalize_contour_start(c) for c in base_contours]
    cand_norm = [normalize_contour_start(c) for c in candidate_contours]

    # Pre-compute signatures for fast filtering
    cand_sigs = [contour_signature(c) for c in cand_norm]
    base_sigs = [contour_signature(c) for c in base_norm]

    # Use generous pre-filter margin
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
            # Quick signature check
            c_sig = cand_sigs[ci]
            if b_sig[0] != c_sig[0]:
                continue
            if abs(b_sig[1] - c_sig[1]) > sig_margin:
                continue
            if abs(b_sig[2] - c_sig[2]) > sig_margin:
                continue

            matched, dx, dy, max_res = contours_match_detailed(bc, cc, tolerance)
            if matched:
                # All base contours must share roughly the same offset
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
    """Check if the glyph already uses a reference to the base glyph."""
    for ref in glyph.references:
        if ref[0] == base_glyph_name:
            return True
    return False


def main():
    if len(sys.argv) < 2:
        print("Usage: fontforge -lang=py -script find_duplicate_outlines.py font.sfd [base_glyph]")
        sys.exit(1)

    font_path = sys.argv[1]
    base_glyph_name = sys.argv[2] if len(sys.argv) > 2 else BASE_GLYPH

    print("Opening font: %s" % font_path)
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
    print("Search tolerance: %.1f units" % SEARCH_TOLERANCE)
    print("")
    print("Scanning all glyphs...")
    print("=" * 70)

    duplicates = []
    ref_already = []

    for glyph in font.glyphs():
        if glyph.glyphname == base_glyph_name:
            continue
        if glyph.glyphname.startswith("."):
            continue

        # Skip glyphs that already reference the base
        if already_references(glyph, base_glyph_name):
            ref_already.append(glyph.glyphname)
            continue

        candidate_contours = get_contours(glyph)
        if not candidate_contours:
            continue

        result = find_matching_contours(base_contours, candidate_contours, SEARCH_TOLERANCE)
        if result is not None:
            # Compute overall max residual and offset across all matched contours
            max_dev = max(v[3] for v in result.values())
            offsets = list(result.values())
            dx, dy = offsets[0][1], offsets[0][2]
            extra = len(candidate_contours) - len(base_contours)
            duplicates.append((glyph.glyphname, dx, dy, extra, max_dev))

    # Report results
    print("")
    if ref_already:
        print("Glyphs that ALREADY reference '%s' (%d):" % (base_glyph_name, len(ref_already)))
        for name in sorted(ref_already):
            print("  ✓ %s" % name)
        print("")

    if duplicates:
        # Sort by max deviation so you can see the cleanest matches first
        duplicates.sort(key=lambda x: (x[4], x[0]))

        print("Glyphs with near-duplicate outlines of '%s' (%d):" % (base_glyph_name, len(duplicates)))
        print("")
        print("  %-20s  %-8s  %-18s  %s" % ("Glyph", "MaxDev", "Offset", "Extra contours"))
        print("  %-20s  %-8s  %-18s  %s" % ("─" * 20, "─" * 8, "─" * 18, "─" * 16))

        for name, dx, dy, extra, max_dev in duplicates:
            if max_dev == 0:
                dev_str = "0 exact"
            else:
                dev_str = "%.3f" % max_dev
            offset_str = "(%+.1f, %+.1f)" % (dx, dy) if (dx != 0 or dy != 0) else "none"
            extra_str = "+%d" % extra if extra > 0 else ""
            print("  %-20s  %-8s  %-18s  %s" % (name, dev_str, offset_str, extra_str))

        print("")
        exact = sum(1 for d in duplicates if d[4] == 0)
        print("  Exact matches (0 deviation): %d" % exact)
        if len(duplicates) > exact:
            devs = [d[4] for d in duplicates if d[4] > 0]
            print("  Near matches:                %d  (max deviation range: %.3f – %.3f)" % (
                len(devs), min(devs), max(devs)))
        print("")
        print("Total candidates: %d" % len(duplicates))
    else:
        print("No near-duplicate outlines of '%s' found." % base_glyph_name)

    print("")
    font.close()


if __name__ == "__main__":
    main()
