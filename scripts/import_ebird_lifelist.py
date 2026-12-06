#!/usr/bin/env python3
"""Import a personal eBird life list for the /LifeList page.

eBird -> My eBird -> "Download My Data" emails a zip holding MyEBirdData.csv.
Merlin's life list includes eBird checklists, so this one file covers both.

    python3 ~/BirdNET-Pi/scripts/import_ebird_lifelist.py --csv ~/MyEBirdData.csv

Writes avian/frontend/lifelist/ebird.json (served at /LifeList/ebird.json and
ignored by git). Only species, first/last dates, checklist counts and state or
province codes are published. Location names and coordinates stay in the CSV.

Yard-lifer check (for cron): prints species the station heard in the last N
hours that are not on the life list, and exits 1 when there are any.

    python3 ~/BirdNET-Pi/scripts/import_ebird_lifelist.py --alert-hours 1
"""
import argparse
import csv
import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
DEFAULT_OUT = os.path.join(REPO, "avian", "frontend", "lifelist", "ebird.json")
DEFAULT_DB = os.path.join(REPO, "scripts", "birds.db")

# eBird scientific name -> BirdNET (V2.4 labels) scientific name, where the two
# taxonomies disagree. Matching happens on these names, so add a pair here if a
# bird you know the station heard lands in the wrong section of /LifeList.
EBIRD_TO_BIRDNET = {
    "Vireo swainsoni": "Vireo gilvus",  # Western Warbling Vireo split
}


def species_name(raw):
    # Drop subspecies/forms ("Junco hyemalis [oreganus Group]" -> "Junco hyemalis").
    parts = raw.split()
    return " ".join(parts[:2]) if len(parts) >= 2 else ""


def load_life_list(path):
    life = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        need = {"Scientific Name", "Common Name", "Date", "Submission ID"}
        if not need.issubset(reader.fieldnames or []):
            sys.exit(f"{path} does not look like an eBird 'Download My Data' file")
        for row in reader:
            sci = species_name(row["Scientific Name"])
            # Skip spuhs ("Empidonax sp."), slashes and hybrids: not countable species.
            if not sci or sci.endswith(" sp.") or "/" in sci or " x " in row["Scientific Name"]:
                continue
            sci = EBIRD_TO_BIRDNET.get(sci, sci)
            sp = life.setdefault(sci, {
                "sci": sci, "com": row["Common Name"],
                "order": float(row.get("Taxonomic Order") or 0),
                "first": row["Date"], "last": row["Date"],
                "lists": set(), "regions": set(),
            })
            sp["first"] = min(sp["first"], row["Date"])
            sp["last"] = max(sp["last"], row["Date"])
            sp["lists"].add(row["Submission ID"])
            if row.get("State/Province"):
                sp["regions"].add(row["State/Province"])
    out = []
    for sp in sorted(life.values(), key=lambda s: s["order"]):
        out.append({"sci": sp["sci"], "com": sp["com"], "first": sp["first"],
                    "last": sp["last"], "checklists": len(sp["lists"]),
                    "regions": sorted(sp["regions"])})
    return out


def write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    os.chmod(tmp, 0o644)  # Caddy serves it as another user.
    os.replace(tmp, path)


def yard_lifers(db_path, known, hours, min_conf):
    if not os.path.isfile(db_path):
        sys.exit(f"Detections database not found: {db_path}")
    since = (dt.datetime.now() - dt.timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT Sci_Name, Com_Name, COUNT(*), MAX(Confidence), MAX(Date||' '||Time) "
            "FROM detections WHERE Confidence >= ? AND DATETIME(Date||' '||Time) >= DATETIME(?) "
            "GROUP BY Sci_Name ORDER BY COUNT(*) DESC", (min_conf, since)).fetchall()
    finally:
        con.close()
    return [r for r in rows if species_name(r[0]) not in known]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", help="MyEBirdData.csv from eBird 'Download My Data'")
    ap.add_argument("--out", default=DEFAULT_OUT, help="where to write ebird.json")
    ap.add_argument("--db", default=DEFAULT_DB, help="BirdNET-Pi birds.db (for --alert-hours)")
    ap.add_argument("--alert-hours", type=float,
                    help="report station species from the last N hours not on the life list")
    ap.add_argument("--min-conf", type=float, default=0.7,
                    help="ignore detections below this confidence for alerts (default 0.7)")
    a = ap.parse_args()

    if a.csv:
        species = load_life_list(os.path.expanduser(a.csv))
        write_json(a.out, {"source": "eBird / Merlin",
                           "imported": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                           "species": species})
        print(f"Imported {len(species)} life-list species -> {a.out}")

    if a.alert_hours:
        try:
            with open(a.out, encoding="utf-8") as f:
                known = {s["sci"] for s in json.load(f)["species"]}
        except FileNotFoundError:
            sys.exit(f"No life list at {a.out}; run with --csv first")
        hits = yard_lifers(a.db, known, a.alert_hours, a.min_conf)
        for sci, com, n, conf, last in hits:
            print(f"Possible yard lifer: {com} ({sci}), {n} detection(s), "
                  f"best {conf:.2f}, last {last}")
        sys.exit(1 if hits else 0)

    if not a.csv:
        ap.error("give --csv to import, --alert-hours to check, or both")


if __name__ == "__main__":
    main()
