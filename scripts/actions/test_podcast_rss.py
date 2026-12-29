from email.message import Message
from io import BytesIO
import struct
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import xml.etree.ElementTree as ET

import podcast_media as media
import podcast_rss as rss

BASE = "https://paji-eth.github.io/Spotify"
NAME = "2026-12-29_あ #1&2_8761330.mp3"
ROW = {"id": "8761330", "title": "あ #1&2", "date": "2026-12-29 06:30:56",
       "url": "https://voicy.jp/channel/2834/8761330", "is_premium": False}


def render(episodes, **kwargs):
    return ET.fromstring(rss.render_feed(
        "paji-eth/Spotify", BASE, episodes, {"a": 1927, "b": 7389}, **kwargs,
    )).find("channel")


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {NAME: (23000000, "a")}
        self.episodes = rss.select_episodes(self.catalog, [ROW], BASE, None)

    def test_existing_guid_new_enclosure_and_invite(self):
        channel = render(self.episodes)
        item = channel.find("item")
        path = "2026-12-29_%E3%81%82%20%231%262_8761330.mp3"
        self.assertEqual(item.findtext("guid"),
                         "https://raw.githubusercontent.com/paji/Spotify/gh-pages/docs/podcast/" + path)
        self.assertEqual(item.find("guid").get("isPermaLink"), "false")
        self.assertEqual(item.find("enclosure").attrib,
                         {"url": BASE + "/podcast/" + path, "type": "audio/mpeg", "length": "23000000"})
        self.assertEqual(item.findtext("{*}duration"), "00:32:07")
        self.assertEqual(item.findtext("pubDate"), "Tue, 29 Dec 2026 06:30:56 +0900")
        self.assertEqual(item.findtext("title"), ROW["title"])
        self.assertEqual(item.findtext("description"), item.findtext("{*}summary"))
        self.assertIn(ROW["url"], item.findtext("description"))
        self.assertEqual(item.findtext("description").count(rss.LINE_URL), 1)
        self.assertIsNone(channel.find("webMaster"))
        self.assertIsNone(channel.find("{*}owner"))

    def test_optional_public_contact_and_feed_move(self):
        channel = render(self.episodes, email="podcast@example.org", new_feed_url=BASE + "/new.rss")
        self.assertEqual(channel.findtext("{*}owner/{*}email"), "podcast@example.org")
        self.assertEqual(channel.findtext("{*}new-feed-url"), BASE + "/new.rss")
        with self.assertRaises(ValueError):
            render(self.episodes, email="not an email")

    def test_keep_published_contact_only_for_the_same_feed(self):
        email = "podcast@example.org"
        feed = rss.render_feed("paji-eth/Spotify", BASE, self.episodes, {"a": 1927}, email)
        self.assertEqual(rss.published_contact(feed, BASE), email)
        self.assertEqual(rss.published_contact(feed, BASE + "/copy"), "")
        self.assertEqual(rss.published_contact(feed.replace(rss.TITLE.encode(), b"Other"), BASE), "")
        self.assertEqual(rss.published_contact(None, BASE), "")
        cleared = rss.render_feed("paji-eth/Spotify", BASE, self.episodes, {"a": 1927})
        self.assertEqual(rss.published_contact(cleared, BASE), "")

    def test_partial_or_conflicting_contacts_are_not_republished(self):
        feed = rss.render_feed("paji-eth/Spotify", BASE, self.episodes, {"a": 1927},
                               email="podcast@example.org")
        for changed in (
            feed.replace(b"podcast@example.org", b"other@example.org", 1),
            feed.replace(b"webMaster", b"removed"),
            feed.replace(b"itunes:owner", b"itunes:removed"),
            feed.replace(b"</itunes:email>", b"</itunes:email><itunes:email>extra@example.org</itunes:email>"),
        ):
            self.assertEqual(rss.published_contact(changed, BASE), "")

    def test_tied_dates_preserve_order_and_long_durations(self):
        other = dict(ROW, id="8761331", title="second")
        name = NAME.replace("8761330", "8761331")
        catalog = {name: (85000000, "b"), **self.catalog}
        old = ET.tostring(ET.fromstring(rss.render_feed(
            "paji-eth/Spotify", BASE, self.episodes, {"a": 1927},
        )))
        episodes = rss.select_episodes(catalog, [ROW, other], BASE, old)
        self.assertEqual([ep["blob"] for ep in episodes], ["a", "b"])
        self.assertEqual(render(episodes).findall("item")[1].findtext("{*}duration"), "02:03:09")

    def test_do_not_publish_restricted_or_unknown_audio(self):
        catalog = {**self.catalog, "locked_8761331.mp3": (20, "b"), "_hidden.mp3": (30, "c")}
        locked = dict(ROW, id="8761331", is_premium=True)
        self.assertEqual(rss.select_episodes(catalog, [ROW, locked], BASE, None), self.episodes)
        for rows in ([], [dict(ROW, is_premium=True)], [dict(ROW, is_premium=None)]):
            with self.assertRaises(ValueError):
                rss.select_episodes(self.catalog, rows, BASE, None)


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.ep = {"url": BASE + "/podcast/one.mp3", "size": 2345678, "blob": "a"}

    def response(self, mime="audio/mp3", status=206, body=b"A" * 4096):
        response = BytesIO(body)
        response.status = status
        response.headers = Message()
        response.headers["Content-Type"] = mime
        response.headers["Content-Range"] = "bytes 0-4095/2345678"
        return response

    @patch("podcast_media.urllib.request.urlopen")
    def test_pages_range_and_mime(self, get):
        for mime in ("audio/mp3", "audio/mpeg"):
            get.return_value = self.response(mime=mime)
            self.assertEqual(len(media.read_prefix(self.ep["url"], self.ep["size"])), 4096)
            self.assertEqual(get.call_args.args[0].get_header("Range"), "bytes=0-4095")
        for response in (self.response(mime="application/octet-stream"), self.response(status=200),
                         self.response(body=b""), self.response(mime="text/html")):
            get.return_value = response
            with self.assertRaises(ValueError):
                media.read_prefix(self.ep["url"], self.ep["size"])
        get.return_value = self.response()
        with self.assertRaises(ValueError):
            media.read_prefix(self.ep["url"], self.ep["size"] + 1)

    @patch("podcast_media.MP3")
    def test_only_use_complete_frame_index(self, mp3):
        mp3.return_value.info.sketchy = False
        mp3.return_value.info.length = 859.87
        for marker in (b"Xing", b"Info"):
            prefix = b"A" * 40 + marker
            self.assertEqual(media.indexed_seconds(prefix + struct.pack(">III", 3, 50, 9970), 10000), 859)
            self.assertIsNone(media.indexed_seconds(prefix + struct.pack(">III", 3, 0, 9970), 10000))
            self.assertIsNone(media.indexed_seconds(prefix + struct.pack(">III", 3, 50, 7000), 10000))
            self.assertIsNone(media.indexed_seconds(prefix, 10000))

    @patch("podcast_media.git_seconds", return_value=237)
    @patch("podcast_media.read_prefix")
    def test_missing_index_or_pending_pages_build_from_git(self, read, measure):
        read.return_value = b"no index"
        self.assertEqual(media.durations([self.ep], {}), {"a": 237})
        read.side_effect = HTTPError(self.ep["url"], 404, "Not Found", None, None)
        self.assertEqual(media.durations([self.ep], {}), {"a": 237})
        self.assertEqual(measure.call_count, 2)

    @patch("podcast_media.git_seconds", return_value=301)
    @patch("podcast_media.read_prefix")
    def test_content_cache_handles_rename_replacement_and_duplicates(self, read, measure):
        edited = dict(self.ep, blob="b")
        result = media.durations([self.ep, dict(self.ep, url="renamed"), edited, edited],
                                 {"a": 123, "b": 0, "old": 123})
        self.assertEqual(result, {"a": 123, "b": 301})
        measure.assert_called_once_with("b", self.ep["size"])
        read.assert_not_called()

    @patch("podcast_media.git", return_value=b"not audio")
    def test_corrupt_audio_cannot_publish(self, _git):
        with self.assertRaises(ValueError):
            media.git_seconds("a", 500)
        with self.assertRaises(media.MP3Error):
            media.git_seconds("a", 9)


if __name__ == "__main__":
    unittest.main()
