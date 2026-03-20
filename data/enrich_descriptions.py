"""
SmartTrip AI — Attraction Description Enrichment
=================================================
One-time script: fills missing or very short attraction descriptions
for curated cities using Claude Haiku.

Usage:
    cd Trip_optimizer
    python data/enrich_descriptions.py

Requirements:
    - ANTHROPIC_API_KEY must be set in .env
    - pip install anthropic pandas openpyxl python-dotenv (all already installed)

The script is safe to re-run — it only updates rows where description is
missing or under 20 characters.
"""

import os
import sys
import time

# Allow running from repo root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

EXCEL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "engine", "phase1_data.xlsx")
CURATED_CITIES = ["Madrid", "Barcelona", "Seville"]
MIN_DESC_LEN = 20  # descriptions shorter than this are considered missing


def needs_description(desc) -> bool:
    if not desc or str(desc).strip() in ("", "nan", "None"):
        return True
    return len(str(desc).strip()) < MIN_DESC_LEN


def generate_description(client, name: str, city: str, category: str) -> str:
    """Generate a single-sentence tourist-friendly description via Claude Haiku."""
    prompt = (
        f"Write exactly one concise sentence (maximum 20 words) describing '{name}' in {city}, Spain. "
        f"Category: {category}. Be factual and tourist-friendly. No superlatives or marketing language."
    )
    msg = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=80,
        messages=[{"role": "user", "content": prompt}],
    )
    return msg.content[0].text.strip().strip('"')


def main():
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key or api_key.startswith("your_"):
        print("ERROR: ANTHROPIC_API_KEY not set in .env")
        sys.exit(1)

    import anthropic
    client = anthropic.Anthropic(api_key=api_key)

    print(f"Reading {EXCEL_PATH} ...")
    xls = pd.read_excel(EXCEL_PATH, sheet_name=None)
    df = xls["Attractions"].copy()

    # Find rows that need a description
    mask = df["city"].isin(CURATED_CITIES) & df["description"].apply(needs_description)
    indices = df[mask].index.tolist()

    if not indices:
        print("All attractions already have descriptions. Nothing to do.")
        return

    print(f"Found {len(indices)} attractions needing descriptions across {CURATED_CITIES}")
    print("Generating via Claude Haiku...\n")

    updated = 0
    errors = 0

    for i, idx in enumerate(indices):
        row = df.loc[idx]
        name = str(row["name"])
        city = str(row["city"])
        category = str(row.get("category", "landmark"))

        try:
            desc = generate_description(client, name, city, category)
            df.at[idx, "description"] = desc
            updated += 1

            status = f"  [{i+1}/{len(indices)}] {city} — {name[:40]}"
            print(f"{status:<65} → \"{desc[:60]}\"")

        except Exception as e:
            errors += 1
            print(f"  [{i+1}/{len(indices)}] ERROR for {name}: {e}")

        # Gentle rate limiting (Haiku can handle much more but be safe)
        time.sleep(0.15)

    print(f"\nWriting back to Excel ({updated} updated, {errors} errors)...")

    # Replace only the Attractions sheet; preserve all other sheets
    with pd.ExcelWriter(EXCEL_PATH, engine="openpyxl", mode="a",
                        if_sheet_exists="replace") as writer:
        df.to_excel(writer, sheet_name="Attractions", index=False)

    print(f"Done. {updated} descriptions written to {EXCEL_PATH}")
    if errors:
        print(f"WARNING: {errors} attractions could not be enriched — re-run to retry.")


if __name__ == "__main__":
    main()
