"""Search a site and print what matches.

Usage:
  python search.py "<search URL with {} where the search term goes>" "<search term>" "<CSS selector>"

Example:
  python search.py "https://quotes.toscrape.com/tag/{}/" "love" ".quote .text::text"
"""
import sys
from urllib.parse import quote_plus

from scrapling.fetchers import Fetcher

if len(sys.argv) != 4:
    print(__doc__)
    sys.exit(1)

url_pattern, term, selector = sys.argv[1], sys.argv[2], sys.argv[3]
url = url_pattern.format(quote_plus(term))

page = Fetcher.get(url, stealthy_headers=False)
print("URL:", url)
print("Status:", page.status)
if page.status != 200:
    print("The site did not return the page; stopping.")
    sys.exit(1)

results = page.css(selector).getall()
print(f"Found {len(results)} result(s):")
for i, r in enumerate(results, 1):
    print(f"{i}. {str(r).strip()}")
