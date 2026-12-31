# CareerRadar
Private local dashboard for daily developer job matches.

Start with PowerShell: `./start-careerradar.ps1`. Open http://127.0.0.1:8787.

The daily importer accepts a JSON report on stdin or as a file argument:
`node scripts/import-daily.mjs report.json`.
Each job needs id, title, company, location, experience, classification (GREEN or YELLOW), category (Fresh, Recent or Potential), and an HTTPS listing URL in url. Optional email and emailEvidence must identify the employer's published application address and the source page. Never infer an email address.

## Email applications
The Auto apply button sends only GREEN matches with a published email route, after the user saves their profile and connects Gmail. Other jobs require manual application. A public HTTPS resume link is required. Configure Google OAuth for this site with the Gmail send scope, an authorized redirect URI ending in /api/oauth/callback, and the environment bindings GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET and GMAIL_TOKEN_KEY. Use a long random value for the token encryption key. Keep these secrets out of source control. A Google OAuth client and user consent are required before sending. The local runtime can read these values from an ignored .dev.vars file. Use the exact local callback URI registered with Google.

Application attempts are recorded to prevent duplicate sends. Uncertain sends require review. No site forms, CAPTCHAs, or employer accounts are bypassed.

## Hosted deployment
The private Site source is prepared for Sites hosting and a daily MCP writer. Publishing requires a successful source push and deployment. Local data is separate from hosted data.

