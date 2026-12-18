"""Export mapped Malaysian convenience stores from OpenStreetMap."""
import argparse
import csv
import json
import math
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT = "https://overpass-api.de/api/interpreter"
ALIASES = {
    "99speedmart": "99 Speedmart",
    "7eleven": "7-Eleven",
    "cu": "CU",
    "cumart": "CU",
}
QUERY = """
[out:json][timeout:120];
area["ISO3166-1"="MY"]["admin_level"="2"]->.malaysia;
(
  nwr["shop"]["brand"~"^(99[ -]*speed[ -]*mart|7[ -]*eleven|cu( mart)?)$",i](area.malaysia);
  nwr["shop"]["name"~"^(99[ -]*speed[ -]*mart|7[ -]*eleven|cu( mart)?)([^a-z]|$)",i](area.malaysia);
);
out center;
"""


def normalize(elements):
    seen = set()
    for item in sorted(elements, key=lambda entry: (entry["type"] != "node", entry["id"])):
        tags = item.get("tags", {})
        labels = [tags.get("brand", ""), tags.get("name", "")]
        brand = None
        for label in labels:
            prefix = label.casefold().replace("-", "").replace(" ", "")
            brand = next((value for key, value in ALIASES.items()
                          if prefix == key or (key != "cu" and prefix.startswith(key))), None)
            if brand:
                break
        if not brand:
            continue
        point = item.get("center", item)
        lat, lon = point.get("lat"), point.get("lon")
        if lat is None or lon is None or not all(map(math.isfinite, (lat, lon))):
            continue
        name = tags.get("name") or brand
        street = " ".join(filter(None, (tags.get("addr:housenumber"), tags.get("addr:street"))))
        address = tags.get("addr:full") or ", ".join(filter(None, (
            street, tags.get("addr:suburb"), tags.get("addr:city"),
            tags.get("addr:postcode"), tags.get("addr:state"),
        )))
        key = brand, round(lat, 4), round(lon, 4)
        if key not in seen:
            seen.add(key)
            yield brand, name, lat, lon, address


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--snapshot", type=Path)
    source.add_argument("--endpoint", default=ENDPOINT)
    args = parser.parse_args()
    if args.snapshot:
        payload = json.loads(args.snapshot.read_text())
    else:
        body = urllib.parse.urlencode({"data": QUERY}).encode()
        request = urllib.request.Request(args.endpoint, data=body, headers={
            "User-Agent": "familymart-internship-assessment/0.1",
        })
        with urllib.request.urlopen(request, timeout=150) as response:
            payload = json.load(response)
    if payload.get("remark"):
        parser.exit(1, f"Overpass reported an incomplete response: {payload['remark']}\n")
    rows = sorted(normalize(payload["elements"]))
    missing = set(ALIASES.values()) - {row[0] for row in rows}
    if missing:
        parser.exit(1, f"No locations returned for: {', '.join(sorted(missing))}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(["Brand", "Store Name", "Latitude", "Longitude", "Address"])
        writer.writerows(rows)
    print(f"Exported {len(rows)} locations")


if __name__ == "__main__":
    main()
