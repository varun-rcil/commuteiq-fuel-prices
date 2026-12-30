# commuteiq-fuel-prices

Daily petrol, diesel and CNG prices for Delhi, Gurugram and Noida, as JSON files
that the CommuteIQ app downloads:

- [`fuel/delhi.json`](fuel/delhi.json)
- [`fuel/gurugram.json`](fuel/gurugram.json)
- [`fuel/noida.json`](fuel/noida.json)

A GitHub Actions job runs `publish.py` every morning. From each public price page
it reads only the sentence stating today's price. The price most sites agree on
is used; if none agree, the first site's price is used and marked `low`
confidence. Prices are never averaged, and each file lists the source pages.

These prices are collected automatically from third-party sites and may be wrong
or out of date.

This repository must stay public: the app reads the files without signing in.

Run the tests with `python test_publish.py`.
