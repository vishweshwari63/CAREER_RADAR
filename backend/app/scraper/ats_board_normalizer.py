import json
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from html import unescape

BASE_DIR = Path(__file__).resolve().parents[3]

INPUT_FILE = BASE_DIR / "data" / "verified_ats_boards.json"
OUTPUT_FILE = BASE_DIR / "data" / "unique_ats_boards.json"


def normalize_url(url):
    url = unescape(url)

    parsed = urlparse(url)

    # Remove query parameters and fragments.
    # They often represent filters, not different boards.
    return urlunparse((
        parsed.scheme,
        parsed.netloc.lower(),
        parsed.path.rstrip("/"),
        "",
        "",
        ""
    ))


def main():

    with open(INPUT_FILE, encoding="utf-8") as file:
        records = json.load(file)

    unique = {}

    for record in records:

        normalized_url = normalize_url(
            record["board_url"]
        )

        key = (
            record["company"],
            record["ats_platform"],
            record["board_identifier"]
        )

        if key not in unique:

            unique[key] = {
                **record,
                "board_url": normalized_url,
                "original_url_count": 0
            }

        unique[key]["original_url_count"] += 1

    results = list(unique.values())

    with open(OUTPUT_FILE, "w", encoding="utf-8") as file:

        json.dump(
            results,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\n========== ATS BOARD NORMALIZATION ==========")
    print("Original candidates:", len(records))
    print("Unique boards:", len(results))

    for board in results:
        print(
            board["company"],
            "|",
            board["ats_platform"],
            "|",
            board["board_identifier"],
            "| URLs:",
            board["original_url_count"]
        )

    print("Saved:", OUTPUT_FILE)
    print("==============================================")


if __name__ == "__main__":
    main()