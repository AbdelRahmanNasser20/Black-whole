# Linebarger Tax Sales fixtures: source

- Summary: `taxsales.lgbs.com` lists county tax-foreclosure sales (TX, and Philadelphia PA). The adapter works and is **off**.
  - Fetched 2027-01-01, logged-out, no key. 6,256 rows; 273 "Scheduled for Auction" and 112 "Scheduled for Online Auction" have a date.

## Why it is off

- The site has no bid count and no result. The pipeline would publish each ended sale as "closed with no bids" (Last Call) and would send each one in the 0-bid digest.
- To switch it on: give `SiteSpec` a "no bid data" flag and make `watch.poll_once`, the digest, the no-bids filter and Last Call read it.

- The server does not send its intermediate certificate, so Python `requests` refuses it (`CERTIFICATE_VERIFY_FAILED`, live dry run 2027-01-01). The fixtures came from `curl`. Add the DigiCert intermediate to a CA bundle for this host. Never use `verify=False`.

## Legal gate

- robots.txt: `User-agent: *` and no Disallow.
- Terms: `/terms` returns only the app shell. **Not read.** Read them in a browser before the switch-on.
- Privacy: the detail route returns `case_style` (owner names). The adapter never calls it.

## Files

- `scheduled.json`, `online.json`: real rows of the two lists, cut to 6 and 3. `count` is set to the rows kept. Cause and account numbers are `REDACTED`, `sale_notes` is empty.
