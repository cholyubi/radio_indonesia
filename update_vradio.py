#!/usr/bin/env python3
"""Convert V-Radio (akouradio.com) data.srg into radio_vradio.m3u.

Source: http://www.akouradio.com/update/data.srg
  - gzipped XML, <StationManager> with <Version>, <Stations>,
    <Countries>, <Locations>, <Genres> (see V-Radio 2.7.5).
  - upd.info (http://www.akouradio.com/update/upd.info) is just the
    same version as a 4-byte little-endian uint32, e.g. 4967.

One M3U entry per station, using its highest-bitrate stream.
Station logo: http://www.akouradio.com/StatImage/<id>.png
(as built by VRadio.Model.PureStation.get_Image).

Usage:
  python update_vradio.py                 # download + convert both playlists
  python update_vradio.py --input data.srg --output radio_vradio.m3u
  python update_vradio.py --input data.srg --output radio_vradio_indonesia.m3u --country ID

Default run writes two files:
  radio_vradio.m3u            - all stations
  radio_vradio_indonesia.m3u  - stations from Indonesia only (ISO code ID)
"""

import argparse
import gzip
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

SRG_URLS = [
    "http://www.akouradio.com/update/data.srg",
    "https://www.akouradio.com/update/data.srg",
]
UPD_INFO_URL = "http://www.akouradio.com/update/upd.info"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) VRadio/2.7.5"


def download(url, retries=3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status} for {url}")
            return data
        except Exception as e:  # noqa: BLE001 - retry then fail loudly
            last_err = e
            print(f"download attempt {attempt}/{retries} failed for {url}: {e}",
                  file=sys.stderr)
            time.sleep(5)
    raise RuntimeError(f"could not download {url}: {last_err}")


def fetch_srg_bytes():
    for url in SRG_URLS:
        try:
            data = download(url)
            if data[:2] != b"\x1f\x8b":
                raise RuntimeError(f"{url} did not return gzip data "
                                   f"(first bytes: {data[:8]!r})")
            print(f"downloaded {url}: {len(data)} bytes")
            return data
        except Exception as e:  # noqa: BLE001 - try next URL
            print(f"{url} failed: {e}", file=sys.stderr)
    raise SystemExit("ERROR: could not download data.srg from any URL")


def clean_url(raw):
    """Normalise a stream URL from data.srg, or return None if unusable.

    The source data contains a few dirty values: 'Https://...',
    'httpshttps://...' and even non-URLs like 'Windows Media Player'.
    """
    url = (raw or "").strip()
    if not url:
        return None
    # collapse a duplicated scheme: httpshttps:// -> https://
    low = url.lower()
    for scheme in ("https://", "http://"):
        doubled = scheme[:-3] + scheme  # e.g. 'https' + 'https://'
        if low.startswith(doubled):
            url = scheme + url[len(doubled):]
            low = url.lower()
            break
    if low.startswith("https://"):
        return "https://" + url[len("https://"):]
    if low.startswith("http://"):
        return "http://" + url[len("http://"):]
    return None


def pick_stream(station):
    """Highest-bitrate valid stream of a station; first one wins ties."""
    best = None
    best_bitrate = -1
    for stream in station.findall("Streams"):
        url = clean_url(stream.findtext("Stream"))
        if not url:
            continue
        try:
            bitrate = int(stream.findtext("Bitrate") or 0)
        except ValueError:
            bitrate = 0
        if bitrate > best_bitrate:
            best, best_bitrate = url, bitrate
    if best is not None:
        return best
    return clean_url(station.findtext("Stream"))


def esc(value):
    return (value or "").replace('"', "'").replace("\r", " ").replace("\n", " ").strip()


def convert(xml_bytes, output_path, country_iso=None, title="V-Radio"):
    root = ET.fromstring(xml_bytes)
    version = root.findtext("Version") or "?"
    genres_el = root.find("Genres")
    genres = {g.findtext("Id"): (g.findtext("Name") or "Other")
              for g in (genres_el if genres_el is not None else [])}
    countries = {}
    countries_el = root.find("Countries")
    for c in (countries_el if countries_el is not None else []):
        countries[c.findtext("Id")] = {
            "name": c.findtext("Name") or "",
            "iso": c.findtext("ISO2") or "",
        }
    locations = {}
    locations_el = root.find("Locations")
    for loc in (locations_el if locations_el is not None else []):
        locations[loc.findtext("Id")] = {
            "name": loc.findtext("Name") or "",
            "country": loc.findtext("Country") or "",
        }

    stations_el = root.find("Stations")
    stations = list(stations_el if stations_el is not None else [])
    lines = [
        "#EXTM3U",
        f"# {title} (akouradio.com) data.srg version {version}",
        "# Source: http://www.akouradio.com/update/data.srg",
    ]
    written = skipped = 0
    for station in stations:
        sid = station.findtext("Id") or ""
        name = (station.findtext("Name") or "").strip()
        url = pick_stream(station)
        if not sid or not name or not url:
            skipped += 1
            continue
        genre = genres.get(station.findtext("Genre"), "Other")
        loc = locations.get(station.findtext("Location"), {})
        country = countries.get(loc.get("country", ""), {})
        iso = country.get("iso", "")
        if country_iso and iso != country_iso:
            continue
        logo = f"http://www.akouradio.com/StatImage/{sid}.png"
        attrs = f'tvg-id="vradio-{esc(sid)}" tvg-name="{esc(name)}" '
        if iso:
            attrs += f'tvg-country="{esc(iso)}" '
        attrs += (f'tvg-logo="{logo}" '
                  f'group-title="{esc(genre)}"')
        lines.append(f"#EXTINF:-1 {attrs},{esc(name)}")
        lines.append(url)
        written += 1

    with open(output_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"data.srg version {version}: {len(stations)} stations, "
          f"wrote {written} entries, skipped {skipped} -> {output_path}")
    return written


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", help="local data.srg (gzip) instead of downloading")
    parser.add_argument("--output", help="write only this one file instead of both playlists")
    parser.add_argument("--country", help="ISO country code to keep, e.g. ID (with --output)")
    args = parser.parse_args()

    if args.input:
        with open(args.input, "rb") as f:
            raw = f.read()
    else:
        raw = fetch_srg_bytes()
    try:
        xml_bytes = gzip.decompress(raw)
    except Exception as e:
        raise SystemExit(f"ERROR: data.srg is not valid gzip: {e}")
    if args.output:
        convert(xml_bytes, args.output, country_iso=args.country)
    else:
        convert(xml_bytes, "radio_vradio.m3u")
        convert(xml_bytes, "radio_vradio_indonesia.m3u",
                country_iso="ID", title="V-Radio Indonesia")


if __name__ == "__main__":
    main()
