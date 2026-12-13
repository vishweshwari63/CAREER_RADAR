import json
from pathlib import Path

path = Path("data/normalized_jobs.json")

with path.open("r", encoding="utf-8") as file:
    jobs = json.load(file)

print("TOTAL RECORDS:", len(jobs))

if jobs:
    print("\nAVAILABLE FIELDS:")
    for key in jobs[0].keys():
        print("-", key)

    print("\nSAMPLE RECORDS:")
    for job in jobs[:3]:
        print({
            key: job.get(key)
            for key in [
                "record_id",
                "company",
                "job_title",
                "normalized_title",
                "opportunity_type",
                "review_status",
                "canonical_url",
                "source_url",
            ]
            if key in job
        })
