"""Export Malaysian branch records and report address coverage by source."""
import argparse
import csv
import json
import math
import re
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SPEEDMART = "https://99speedmart.com.my/store-locations/"
SEVEN_ELEVEN = "https://www.7eleven.com.my/wp-admin/admin-ajax.php?action=asl_load_stores"
CU = "https://nicetocu.com.my/wp-admin/admin-ajax.php?action=asl_load_stores"
OVERPASS = "https://overpass-api.de/api/interpreter"
FIELDS = ["Brand", "Store Name", "Latitude", "Longitude", "Address"]
PAIR = re.compile(r"N?(-?\d+(?:\.\d+)?)(?:\s*,\s*|\s+)E?(-?\d+(?:\.\d+)?)", re.I)
DMS = re.compile(r"""(\d+)°(\d+)'([\d.]+)"([NSEW])""", re.I)
PIN = re.compile(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)")
CU_QUERY = """
[out:json][timeout:60];
area["ISO3166-1"="MY"]["admin_level"="2"]->.malaysia;
(
  nwr["shop"]["brand"~"^cu( mart)?$",i](area.malaysia);
  nwr["shop"]["name"~"^cu( mart)?([^a-z]|$)",i](area.malaysia);
);
out center;
"""


def fetch(url, cache, *, body=None):
    if cache.exists():
        return cache.read_bytes()
    request = urllib.request.Request(url, data=body, headers={
        "User-Agent": "FamilyMart-assessment-store-export/1.0",
    })
    with urllib.request.urlopen(request, timeout=90) as response:
        content = response.read()
    cache.write_bytes(content)
    return content


def branch(brand, name, lat, lon, address):
    lat, lon = float(lat), float(lon)
    if not all(map(math.isfinite, (lat, lon))) or not (0.8 < lat < 7.5 and 99 < lon < 120):
        raise ValueError("Coordinates outside Malaysia's bounding box")
    return brand, " ".join(name.split()), lat, lon, " ".join(address.split())


def map_pin(url):
    parts = urllib.parse.urlsplit(url)
    if match := PIN.search(urllib.parse.unquote(url)):
        return match.groups()
    params = urllib.parse.parse_qs(parts.query)
    for value in (*params.get("q", []), *params.get("query", []),
                  urllib.parse.unquote(parts.netloc)):
        if match := PAIR.fullmatch(value.strip()):
            return match.groups()
    place = urllib.parse.unquote(parts.path).split("/place/")[-1].split("/")[0]
    coordinates = DMS.findall(place)
    if len(coordinates) == 2 and coordinates[0][3].upper() == "N" and coordinates[1][3].upper() == "E":
        return tuple(
            int(degrees) + int(minutes) / 60 + float(seconds) / 3600
            for degrees, minutes, seconds, _ in coordinates
        )
    return None


def resolve_short_pin(url, cache):
    parts = urllib.parse.urlsplit(url)
    if parts.hostname != "maps.app.goo.gl" or not re.fullmatch(r"/[A-Za-z0-9]+", parts.path):
        return None
    saved = cache / f"pin-{parts.path[1:]}.txt"
    if saved.exists():
        return map_pin(saved.read_text())
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=12) as response:
            destination = response.url
    except OSError:
        return None
    saved.write_text(destination)
    return map_pin(destination)


def speedmart_page(content, short_pin=None):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content, "html.parser")
    grid = soup.select_one('[data-id="a09cddc"]')
    if grid is None:
        raise ValueError("99 Speedmart branch grid was missing")
    pager = grid.select_one(".e-load-more-anchor")
    if pager is None:
        pager = soup.select_one(".e-load-more-anchor[data-max-page]")
    if pager is None:
        raise ValueError("99 Speedmart pagination was missing")
    rows = {}
    seen = set()
    for card in grid.select(".e-loop-item"):
        title = card.select_one(".elementor-widget-theme-post-title")
        address = card.select_one(".elementor-widget-text-editor")
        name = title.get_text(" ", strip=True) if title else ""
        if not name:
            continue
        identifier = name.split("–", 1)[0].strip()
        seen.add(identifier)
        link = card.select_one(".elementor-widget-button a[href]")
        pin = map_pin(link["href"]) if link else None
        if pin is None and link and short_pin:
            pin = short_pin(link["href"])
        if pin and address:
            try:
                rows[identifier] = branch("99 Speedmart", name, *pin,
                                          address.get_text(" ", strip=True))
            except ValueError:
                continue
    if not seen:
        raise ValueError("99 Speedmart grid contained no branch records")
    return int(pager["data-page"]), int(pager["data-max-page"]), seen, rows


def speedmart(cache):
    def get_page(number):
        filename = cache / f"{number:03}.html"
        url = SPEEDMART if number == 1 else f"{SPEEDMART}?e-page-a09cddc={number}"
        actual, last, seen, rows = speedmart_page(
            fetch(url, filename), lambda link: resolve_short_pin(link, cache)
        )
        if actual != number:
            raise ValueError(f"Requested 99 Speedmart page {number}, received page {actual}")
        return last, seen, rows

    last, seen, rows = get_page(1)
    with ThreadPoolExecutor(max_workers=3) as workers:
        for number, (_, page_seen, page_rows) in enumerate(
            workers.map(get_page, range(2, last + 1)), start=2
        ):
            seen.update(page_seen)
            rows.update(page_rows)
            if number % 25 == 0 or number == last:
                print(f"99 Speedmart: {number}/{last} pages", flush=True)
    return len(seen), list(rows.values())


def locator_rows(payload, brand):
    if not isinstance(payload, list) or not payload:
        raise ValueError(f"{brand} locator did not return a store list")
    rows = {}
    seen = set()
    for record in payload:
        if record.get("country", "").strip().casefold() not in ("malaysia", "my", ""):
            continue
        identifier = record["id"]
        seen.add(identifier)
        title = record.get("title") or f"{brand} {identifier}"
        address = ", ".join(value.strip() for key in ("street", "city", "state", "postal_code")
                            if (value := record.get(key)))
        try:
            rows[identifier] = branch(brand, title, record["lat"], record["lng"], address)
        except (TypeError, ValueError):
            continue
    return len(seen), list(rows.values())


def mapped_cu(payload):
    if payload.get("remark"):
        raise ValueError("Overpass returned a partial response")
    rows = {}
    for item in payload["elements"]:
        tags = item.get("tags", {})
        point = item.get("center", item)
        street = " ".join(filter(None, (tags.get("addr:housenumber"), tags.get("addr:street"))))
        address = tags.get("addr:full") or ", ".join(filter(None, (
            street, tags.get("addr:suburb"), tags.get("addr:city"),
            tags.get("addr:postcode"), tags.get("addr:state"),
        )))
        try:
            row = branch("CU", tags.get("name") or "CU", point["lat"], point["lon"], address)
        except (KeyError, ValueError):
            continue
        key = round(row[2], 4), round(row[3], 4)
        if key not in rows or (row[-1] and not rows[key][-1]):
            rows[key] = row
    return len(rows), list(rows.values())


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(FIELDS)
        writer.writerows(sorted(rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("data/locator-cache"))
    cu_source = parser.add_mutually_exclusive_group()
    cu_source.add_argument("--cu-snapshot", type=Path, default=Path("sources/cu-openstreetmap.csv"))
    cu_source.add_argument("--cu-source", choices=("locator", "osm"))
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    page_cache = args.cache / "speedmart"
    page_cache.mkdir(exist_ok=True)

    seven = locator_rows(json.loads(fetch(SEVEN_ELEVEN, args.cache / "7-eleven.json")), "7-Eleven")
    if args.cu_source == "locator":
        cu = locator_rows(json.loads(fetch(CU, args.cache / "cu-locator.json")), "CU")
    elif args.cu_source == "osm":
        body = urllib.parse.urlencode({"data": CU_QUERY}).encode()
        cu = mapped_cu(json.loads(fetch(OVERPASS, args.cache / "cu-osm.json", body=body)))
    else:
        with args.cu_snapshot.open(encoding="utf-8", newline="") as source:
            rows = [branch("CU", row["Store Name"], row["Latitude"], row["Longitude"],
                           row["Address"]) for row in csv.DictReader(source)]
        cu = len(rows), rows

    complete, incomplete, coverage = [], [], {}
    for brand, source, (seen, rows) in (
        ("99 Speedmart", SPEEDMART, speedmart(page_cache)),
        ("7-Eleven", SEVEN_ELEVEN, seven),
        ("CU", {"locator": CU, "osm": OVERPASS}.get(args.cu_source, str(args.cu_snapshot)), cu),
    ):
        if not rows:
            parser.exit(1, f"No usable coordinates from {brand}\n")
        with_address = Counter(bool(row[-1]) for row in rows)
        complete.extend(row for row in rows if row[-1])
        incomplete.extend(row for row in rows if not row[-1])
        coverage[brand] = {"source": source, "source_records": seen,
                           "with_address": with_address[True],
                           "missing_address": with_address[False],
                           "missing_valid_coordinates": seen - len(rows)}

    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_csv(args.output, complete)
    write_csv(args.output.with_name(f"{args.output.stem}-missing-address.csv"), incomplete)
    args.output.with_name(f"{args.output.stem}-coverage.json").write_text(
        json.dumps(coverage, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()
