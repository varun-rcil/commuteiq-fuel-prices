import importlib.util
import pathlib
import sys
import unicodedata
import unittest
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).with_name("publish.py")
spec = importlib.util.spec_from_file_location("fuel_publish", MODULE_PATH)
assert spec and spec.loader
publish = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = publish
spec.loader.exec_module(publish)


class FuelCollectorTests(unittest.TestCase):
    # Wording taken from the live pages on 29 December 2026.
    def read(self, source, text, fuel, city="gurugram"):
        page = f"<html><script>₹99</script><p>{text}</p></html>"
        return publish.today_price(publish.visible_text(page), source, publish.CITY_NAMES[city], fuel)

    def test_goodreturns_uses_today_not_the_ticker_or_last_month(self):
        text = (
            "Petrol ₹ 111.21 Diesel ₹ 97.83 USD ₹ 93.59 CNG Price in Gurgaon The CNG price in Gurgaon is at ₹ 95.01 ,"
            " reflecting a increase in price compared to last month's rate of ₹94.01."
        )
        self.assertEqual(self.read("www.goodreturns.in", text, "cng"), 95.01)
        text = "Petrol ₹ 111.21 Today's petrol price in Noida stands at ₹ 101.96 per litre. between ₹102.12 and ₹101.96"
        self.assertEqual(self.read("www.goodreturns.in", text, "petrol", "noida"), 101.96)

    def test_goodreturns_delhi_comes_from_the_metro_table(self):
        text = (
            "Diesel ₹ 97.83 Diesel Price in Indian Metro Cities &amp; State Capitals City Price Price Change"
            " New Delhi ₹95.20 0.00 Kolkata ₹99.82 0.00"
        )
        self.assertEqual(self.read("www.goodreturns.in", text, "diesel", "delhi"), 95.2)

    def test_aajtak_uses_today_not_the_history(self):
        text = (
            "नोएडा में आज डीज़ल की कीमत (Noida Diesel Price Today) नोएडा में आज डीज़ल की कीमत 95.73 रुपये प्रति लीटर है."
            " Dec 28, 2026 ₹95.27 0.00 Dec 27, 2026 ₹95.27 0.00"
        )
        for form in ("NFC", "NFD"):
            self.assertEqual(self.read("www.aajtak.in", unicodedata.normalize(form, text), "diesel", "noida"), 95.73)
        self.assertEqual(self.read("www.aajtak.in", text.replace("ज़", "\u095b"), "diesel", "noida"), 95.73)

    def test_other_sites(self):
        text = "The average CNG price in Gurgaon stands at ₹ 95.01 per kg today. 18 December ₹ 94.01 /Kg"
        self.assertEqual(self.read("www.cardekho.com", text, "cng"), 95.01)
        text = "UPDATED DAILY Petrol Price, New Delhi ₹ 102.12 / 1 ltr"
        self.assertEqual(self.read("www.bankbazaar.com", text, "petrol", "delhi"), 102.12)

    def test_mypetrolprice_reads_diesel_not_cng_or_records(self):
        text = (
            "Petrol (Currently) 23 Dec 2026 ▼ ₹ 102.12 (0.00) Diesel (Currently) 23 Dec 2026 ▼ ₹ 95.2 (0.00)"
            " CNG (Currently) 01 Nov 2026 ▼ ₹ 92.01 (0.00) highest was ₹ 99.19 per litre on 01 Nov 2021 for diesel"
        )
        self.assertEqual(self.read("www.mypetrolprice.com", text, "diesel"), 95.2)

    def test_changed_wording_gives_no_price_rather_than_a_guess(self):
        self.assertIsNone(self.read("www.goodreturns.in", "Gurgaon diesel ₹95.64", "diesel"))
        self.assertIsNone(self.read("www.goodreturns.in", "diesel price in Mumbai stands at ₹ 97.83", "diesel"))

    def test_every_known_page_has_wording(self):
        for fuels in publish.KNOWN_PAGES.values():
            for urls in fuels.values():
                self.assertGreaterEqual(len(urls), 2)
                for url in urls:
                    self.assertIn(publish.urllib.parse.urlparse(url).netloc, publish.TODAY_PRICE)

    def test_collect_skips_a_blocked_page(self):
        def fake(url):
            if "goodreturns" in url:
                raise OSError("403")
            return "<p>में आज सीएनजी की कीमत 95.59 रुपये</p>" if "aajtak" in url else "<p>new layout</p>"

        with mock.patch.object(publish, "fetch", side_effect=fake), mock.patch.object(publish.time, "sleep"):
            found = publish.collect("noida", "cng")
        self.assertEqual([(c.source, c.value) for c in found], [("www.aajtak.in", 95.59)])

    def test_choose_agreement_is_high_confidence(self):
        candidates = [
            publish.Candidate("petrol", 102.12, "a.example", "https://a.example/x"),
            publish.Candidate("petrol", 102.12, "b.example", "https://b.example/x"),
        ]
        value, confidence, sources = publish.choose(candidates)
        self.assertEqual(value, 102.12)
        self.assertEqual(confidence, "high")
        self.assertEqual(sources, ["a.example", "b.example"])

    def test_one_failed_city_does_not_block_the_others(self):
        done = []

        def fake(city):
            if city == "noida":
                raise RuntimeError("blocked")
            done.append(city)

        with mock.patch.object(publish, "publish_city", side_effect=fake):
            with self.assertRaises(SystemExit) as caught:
                publish.main(["noida", "delhi", "gurugram"])
        self.assertEqual(done, ["delhi", "gurugram"])
        self.assertIn("noida", str(caught.exception))

    def test_choose_disagreement_is_flagged_low(self):
        candidates = [
            publish.Candidate("petrol", 102.12, "a.example", "https://a.example/x"),
            publish.Candidate("petrol", 102.97, "b.example", "https://b.example/x"),
        ]
        value, confidence, _ = publish.choose(candidates)
        self.assertEqual(value, 102.12)  # a published price, not an average
        self.assertEqual(confidence, "low")

    def test_two_sites_outvote_one_stale_one(self):
        candidates = [
            publish.Candidate("cng", 92.01, "a.example", "https://a.example/x"),
            publish.Candidate("cng", 95.01, "b.example", "https://b.example/x"),
            publish.Candidate("cng", 95.01, "c.example", "https://c.example/x"),
        ]
        self.assertEqual(publish.choose(candidates)[:2], (95.01, "high"))

    def test_empty_candidates_fail(self):
        with self.assertRaises(RuntimeError):
            publish.choose([])


if __name__ == "__main__":
    unittest.main()
