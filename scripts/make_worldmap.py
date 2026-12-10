"""Turn Natural Earth land outlines (public domain, naturalearthdata.com) into the dotted map paths the site uses.

Run once when the map framing changes:
  python3 scripts/make_worldmap.py world  ne_110m_land.geojson > content/worldmap.txt
  python3 scripts/make_worldmap.py europe ne_50m_land.geojson  > content/europemap.txt

The framings below must match MAPS in build.py.
"""
import json
import sys

# name: lon0, lon1, lat0, lat1, x-scale, y-scale (px per degree), dot step in degrees (lon, lat)
FRAMES = {
    "world": (-130.0, 150.0, -40.0, 68.0, 4.5, 4.5, 2.0, 2.0),
    "europe": (-11.0, 31.0, 37.0, 62.0, 20.0, 30.0, 1.0, 0.66),
}


def inside(x, y, ring):
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def main(frame, path):
    lon0, lon1, lat0, lat1, sx, sy, step_x, step_y = FRAMES[frame]
    polys = []
    for f in json.load(open(path))["features"]:
        g = f["geometry"]
        for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
            ring = [tuple(p) for p in poly[0]]
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            if max(xs) < lon0 or min(xs) > lon1 or max(ys) < lat0 or min(ys) > lat1:
                continue
            polys.append((min(xs), max(xs), min(ys), max(ys), ring))
    out = []
    lat = lat1 - step_y / 2
    while lat > lat0:
        lon = lon0 + step_x / 2
        while lon < lon1:
            if any(a <= lon <= b and c <= lat <= d and inside(lon, lat, r) for a, b, c, d, r in polys):
                out.append(f"M{(lon - lon0) * sx:.0f} {(lat1 - lat) * sy:.0f}h0")
            lon += step_x
        lat -= step_y
    print("".join(out))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
