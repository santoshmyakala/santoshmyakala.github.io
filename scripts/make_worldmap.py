"""Turn Natural Earth 1:110m land outlines (public domain) into the dotted map path used by the site.

Run once: python3 scripts/make_worldmap.py ne_110m_land.geojson > content/worldmap.txt
"""
import json
import sys

# Shared with build.py: equirectangular crop that holds the Americas, Europe and India.
LON0, LON1, LAT0, LAT1, SCALE, STEP = -110.0, 100.0, -36.0, 68.0, 6.0, 2.0


def inside(x, y, ring):
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def main(path):
    polys = []
    for f in json.load(open(path))["features"]:
        g = f["geometry"]
        for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
            ring = [tuple(p) for p in poly[0]]
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            polys.append((min(xs), max(xs), min(ys), max(ys), ring))
    out = []
    lat = LAT1 - STEP / 2
    while lat > LAT0:
        lon = LON0 + STEP / 2
        while lon < LON1:
            if any(a <= lon <= b and c <= lat <= d and inside(lon, lat, r) for a, b, c, d, r in polys):
                out.append(f"M{(lon - LON0) * SCALE:.0f} {(LAT1 - lat) * SCALE:.0f}h0")
            lon += STEP
        lat -= STEP
    print("".join(out))


if __name__ == "__main__":
    main(sys.argv[1])
