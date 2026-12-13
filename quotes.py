from scrapling.fetchers import Fetcher

page = Fetcher.get("https://quotes.toscrape.com/")
print("Status:", page.status)

for quote in page.css(".quote"):
    text   = quote.css(".text::text").get()
    author = quote.css(".author::text").get()
    tags   = quote.css(".tag::text").getall()
    print(f"{author}: {text}  {tags}")
