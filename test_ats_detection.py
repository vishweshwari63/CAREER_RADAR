from backend.app.scraper.ats_link_discovery import discover_ats_links

html = """
<a href="https://boards.greenhouse.io/example">Jobs</a>
<a href="https://jobs.lever.co/example">Careers</a>
<iframe src="https://jobs.ashbyhq.com/example"></iframe>
<a href="https://company.wd5.myworkdayjobs.com/careers">Apply</a>
<a href="https://careers.smartrecruiters.com/example">Jobs</a>
<a href="https://example.recruitee.com">Careers</a>
"""

results = discover_ats_links(html, "https://example.com/careers")

for item in results:
    print(item["ats_platform"], item["board_url"])

print("Total detected:", len(results))
