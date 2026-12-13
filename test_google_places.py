import os
import httpx
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("GOOGLE_PLACES_API_KEY")

if not API_KEY:
    print("FAILED: Google API key not found in .env")
    raise SystemExit(1)

url = "https://places.googleapis.com/v1/places:searchText"

headers = {
    "Content-Type": "application/json",
    "X-Goog-Api-Key": API_KEY,
    "X-Goog-FieldMask": "places.displayName,places.formattedAddress"
}

payload = {
    "textQuery": "Software companies in Chennai, India",
    "pageSize": 5
}

try:
    response = httpx.post(
        url,
        headers=headers,
        json=payload,
        timeout=30
    )

    print("HTTP Status:", response.status_code)

    if response.status_code == 200:
        data = response.json()
        places = data.get("places", [])

        print("\nSUCCESS: Google Places API connected!")
        print("Companies/places discovered:", len(places))

        for place in places:
            name = place.get("displayName", {}).get("text", "Unknown")
            address = place.get("formattedAddress", "Address unavailable")
            print(f"\nCompany: {name}")
            print(f"Address: {address}")

    else:
        print("\nAPI CONNECTION FAILED")
        print(response.text[:1500])

except httpx.RequestError as error:
    print("NETWORK ERROR:", error)