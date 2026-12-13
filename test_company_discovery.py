import asyncio
import json
from pathlib import Path

from backend.app.discovery.google_places import discover_companies


async def main():

    cities = ["Chennai", "Bangalore", "Coimbatore"]

    all_companies = []
    seen_place_ids = set()

    for city in cities:

        print(f"\nDiscovering companies in {city}...")

        try:
            companies = await discover_companies(city)

            for company in companies:

                place_id = company.get("place_id")

                if place_id and place_id not in seen_place_ids:
                    seen_place_ids.add(place_id)
                    all_companies.append(company)

            print(f"Discovered: {len(companies)}")

        except Exception as error:
            print(f"Error in {city}: {error}")

    output_dir = Path("data")
    output_dir.mkdir(exist_ok=True)

    output_file = output_dir / "discovered_companies.json"

    with open(output_file, "w", encoding="utf-8") as file:
        json.dump(
            all_companies,
            file,
            indent=4,
            ensure_ascii=False
        )

    print("\n================================")
    print("CAREERRADAR DISCOVERY COMPLETE")
    print("================================")

    print("Unique businesses:", len(all_companies))
    print("Saved to:", output_file)


if __name__ == "__main__":
    asyncio.run(main())