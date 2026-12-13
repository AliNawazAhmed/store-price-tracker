# Store Price Drop Tracker

Daily local store price-drop & clearance tracker around postal code `N2G 3G1` (Kitchener, ON, 30-mile radius), inspired by `stocktrack.ca`.

## Supported Retailers
- **Best Buy Canada** (`--retailer bestbuy`, default store `#935` Kitchener Fairway)
- **Home Depot Canada** (`--retailer homedepot`, default store `#7017` Kitchener Gateway Park)
- **RONA Canada** (`--retailer rona`, default store `#83710` RONA+ Kitchener)

## 4-Layer Verification
1. **Other stores (same chain):** Live stock across nearby Kitchener/Waterloo/Cambridge/Guelph stores.
2. **Past history:** Compares against prior daily snapshots in `data/tracker.db` (SQLite).
3. **Other retailers:** Matches `upc` or `model_number` across stored retailer snapshots.
4. **Amazon.ca:** Generates direct `amazon.ca` lookup URLs by UPC, model number, or title.

## Usage
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m patchright install chromium

# Best Buy Kitchener (full catalog sweep, in-stock only)
.\.venv\Scripts\python.exe run_tracker.py --retailer bestbuy --all --min-discount 20 --in-stock-only --skip-details

# Home Depot Kitchener (tools & building categories, in-stock only)
.\.venv\Scripts\python.exe run_tracker.py --retailer homedepot --all --min-discount 10 --in-stock-only

# RONA+ Kitchener (stealth Chromium; opens Chrome on Windows to pass bot checks)
.\.venv\Scripts\python.exe run_tracker.py --retailer rona --queries "dewalt,milwaukee" --min-discount 20 --in-stock-only
```

Retailer fetches run through Playwright Chromium. RONA uses Scrapling stealth Chromium (`real_chrome` + Cloudflare Turnstile solve) against catalog HTML scoped with `storeIdentifier`. RONA also uses DataDome, so Windows defaults to a visible Chrome window (`--headed` / `--headless` to override). Install Google Chrome; leave the window open until the scan finishes. First load can take 1–2 minutes.
