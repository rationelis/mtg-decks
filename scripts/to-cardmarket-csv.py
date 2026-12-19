#!/usr/bin/env python3
"""
Convert a pinned-printing card list into a Cardmarket "stock/wants" import CSV.

Every entry must pin a printing, e.g. "1 Command Tower (EOC) 59" (add
"*F*" for a foil copy). Cardmarket ids, set names and canonical card names
are looked up on Scryfall via its /cards/collection endpoint (75 per
request). Identical printings are merged into one row with summed quantity.

Usage:
    python3 scripts/to-cardmarket-csv.py <list.txt> [-o out.csv]
                                         [--condition NM] [--language English]

Without -o the CSV goes to stdout (progress/warnings go to stderr).

Example:
    python3 scripts/to-cardmarket-csv.py test.txt -o cardmarket.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "build"))

from net import post_json  # noqa: E402
from parse import parse_entries  # noqa: E402

SCRYFALL_COLLECTION_URL = "https://api.scryfall.com/cards/collection"
BATCH_SIZE = 75

HEADER = [
    "cardmarketId",
    "quantity",
    "name",
    "set",
    "cn",
    "condition",
    "language",
    "isPlayset",
    "isFirstEd",
    "isReverseHolo",
    "isSigned",
    "price",
    "comment",
    "finishType",
]

PrintingKey = tuple[str, str]  # (set code, collector number), lowercased


def fetch_printings(keys: list[PrintingKey]) -> tuple[dict[PrintingKey, dict], list[PrintingKey]]:
    """Look up every (set, cn) on Scryfall. Returns (found, not_found)."""
    found: dict[PrintingKey, dict] = {}
    not_found: list[PrintingKey] = []

    for i in range(0, len(keys), BATCH_SIZE):
        batch = keys[i : i + BATCH_SIZE]
        payload = {"identifiers": [{"set": s, "collector_number": cn} for s, cn in batch]}
        result = post_json(SCRYFALL_COLLECTION_URL, payload)

        for card in result.get("data", []):
            found[(card["set"].lower(), str(card["collector_number"]).lower())] = card
        for ident in result.get("not_found", []):
            not_found.append((ident["set"].lower(), str(ident["collector_number"]).lower()))

    return found, not_found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("input", type=Path, help="card list with pinned printings")
    parser.add_argument("-o", "--output", type=Path, help="output CSV path (default: stdout)")
    parser.add_argument("--condition", default="NM", help="condition for every row (default: NM)")
    parser.add_argument("--language", default="English", help="language for every row (default: English)")
    args = parser.parse_args()

    entries = parse_entries(args.input)
    if not entries:
        print(f"No card entries found in {args.input}", file=sys.stderr)
        sys.exit(1)

    # (set, cn, foil) -> quantity, plus the name as written (fallback label).
    quantities: Counter[tuple[str, str, bool]] = Counter()
    written_names: dict[PrintingKey, str] = {}
    unpinned: list[str] = []

    for entry in entries:
        if not entry.set or not entry.collector_number:
            unpinned.append(entry.name)
            continue
        key = (entry.set.lower(), entry.collector_number.lower())
        quantities[(*key, entry.foil)] += entry.qty
        written_names.setdefault(key, entry.name)

    if unpinned:
        print(
            f"WARNING: skipping {len(unpinned)} entr(ies) without a pinned printing "
            "(Cardmarket needs a specific printing):",
            file=sys.stderr,
        )
        for name in sorted(set(unpinned)):
            print(f"  - {name}", file=sys.stderr)

    unique_keys = sorted({(s, cn) for s, cn, _ in quantities})
    print(f"Looking up {len(unique_keys)} unique printing(s) on Scryfall...", file=sys.stderr)

    try:
        found, not_found = fetch_printings(unique_keys)
    except requests.RequestException as e:
        print(f"Error talking to Scryfall: {e}", file=sys.stderr)
        sys.exit(1)

    for s, cn in not_found:
        print(f"WARNING: Scryfall has no card {s.upper()} {cn} ({written_names[(s, cn)]})", file=sys.stderr)

    rows: list[dict[str, object]] = []
    for (s, cn, foil), qty in quantities.items():
        card = found.get((s, cn))
        if card is None:
            continue
        cm_id = card.get("cardmarket_id")
        if cm_id is None:
            print(
                f"WARNING: no Cardmarket id for {card['name']} ({s.upper()}) {cn}; leaving it blank",
                file=sys.stderr,
            )
        rows.append(
            {
                "cardmarketId": cm_id if cm_id is not None else "",
                "quantity": qty,
                "name": card["name"],
                "set": card["set_name"],
                "cn": card["collector_number"],
                "condition": args.condition,
                "language": args.language,
                "isPlayset": "false",
                "isFirstEd": "false",
                "isReverseHolo": "false",
                "isSigned": "false",
                "price": "",
                "comment": "",
                "finishType": "Foil" if foil else "Regular",
            }
        )

    rows.sort(key=lambda r: (str(r["name"]).lower(), str(r["set"]).lower(), str(r["cn"]), r["finishType"]))

    out = args.output.open("w", encoding="utf-8", newline="") if args.output else sys.stdout
    try:
        writer = csv.DictWriter(out, fieldnames=HEADER, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    finally:
        if args.output:
            out.close()

    total = sum(int(r["quantity"]) for r in rows)
    dest = args.output if args.output else "stdout"
    print(f"Wrote {len(rows)} row(s), {total} card(s) total, to {dest}.", file=sys.stderr)

    if not_found or unpinned:
        sys.exit(2)


if __name__ == "__main__":
    main()
