import base64
import io
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from PIL import Image

from jobbot import piitrade
from jobbot.waha import PostFailed, PostUncertain

ID = "82254ab2-6889-4f8e-bb6b-f9967e451b{:02d}"


def proxied(name):
    return "/_next/image?url=" + quote("https://piitrade.up.railway.app/api/images/" + name, safe="") + "&w=640&q=75"


def card(n, price="<span>UGX 980,000</span><del>UGX 1,140,000</del>"):
    return (f'<div class="card"><a href="/listings/{ID.format(n)}"><img alt="x" src="{proxied(f"p{n}.webp")}"></a>'
            f'<h3>Sofa {n}</h3>{price}</div>')


LOGO = f'<img alt="logo" src="{proxied("media%2Fbrand-logo%2Fa.png")}">'
PAGE = f'<body>{LOGO}<section>{card(1)}{card(2, "<s>UGX 9</s><b>UGX 4,300 /kg</b>")}{card(3, "UGX 1")}{card(1)}</section></body>'


def webp():
    out = io.BytesIO()
    Image.new("RGBA", (2000, 1000), (200, 0, 0, 0)).save(out, "WEBP")
    return out.getvalue()


class Response:
    def __init__(self, content=b"", text=""):
        self.content, self.text = content, text


class FakeFetcher:
    def get(self, url):
        return Response(text=PAGE) if url.endswith(".com/") else Response(content=webp())


class FakeWaha:
    def __init__(self, error=None):
        self.sent, self.error = [], error

    def check(self):
        pass

    def post_photo(self, data, caption):
        if self.error:
            raise self.error
        self.sent.append((data, caption))


class PiitradeTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.history = piitrade.History(str(Path(self.dir.name) / "s.db"))

    def tearDown(self):
        self.history.close()
        self.dir.cleanup()

    def run_bot(self, waha, per_run=2, per_day=6):
        stats = {}
        code = piitrade.run(FakeFetcher(), self.history, waha, "https://piitrade.com/",
                            per_run, per_day, pause=0, stats=stats)
        return code, stats

    def test_parse(self):
        items = piitrade.parse(PAGE, "https://piitrade.com/")
        self.assertEqual([i.title for i in items], ["Sofa 1", "Sofa 2", "Sofa 3"])
        self.assertEqual([i.price for i in items], ["UGX 980,000", "UGX 4,300/kg", ""])
        self.assertEqual(items[0].image_url, "https://piitrade.up.railway.app/api/images/p1.webp")

    def test_foreign_image_hosts_are_ignored(self):
        page = PAGE.replace("piitrade.up.railway.app", "evil.example")
        self.assertEqual(piitrade.parse(page, "https://piitrade.com/"), [])

    def test_posts_jpeg_once_and_respects_limits(self):
        waha = FakeWaha()
        self.run_bot(waha)
        self.assertEqual(len(waha.sent), 2)
        image = Image.open(io.BytesIO(base64.b64decode(waha.sent[0][0])))
        self.assertEqual((image.format, image.size), ("JPEG", (1600, 800)))
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))  # transparency became white
        self.run_bot(waha)
        self.assertEqual(len(waha.sent), 3)
        self.run_bot(waha)
        self.assertEqual(len(waha.sent), 3)

    def test_daily_cap(self):
        waha = FakeWaha()
        self.run_bot(waha, per_day=1)
        self.run_bot(waha, per_day=1)
        self.assertEqual(len(waha.sent), 1)

    def test_rejected_is_retried_later(self):
        code, stats = self.run_bot(FakeWaha(PostFailed("no")))
        self.assertEqual((code, stats["posted"]), (1, 0))
        self.assertFalse(self.history.seen(f"https://piitrade.com/listings/{ID.format(1)}"))

    def test_uncertain_is_not_resent(self):
        self.run_bot(FakeWaha(PostUncertain("timeout")))
        self.assertTrue(self.history.seen(f"https://piitrade.com/listings/{ID.format(1)}"))


if __name__ == "__main__":
    unittest.main()
