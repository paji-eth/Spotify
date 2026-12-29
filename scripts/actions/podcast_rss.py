"""Build the public feed from the Voicy catalog and the gh-pages MP3 snapshot."""

import datetime as dt
from email.utils import format_datetime
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
import xml.etree.ElementTree as ET

from gh_pages_mp3 import mp3_catalog
from podcast_media import CACHE_NAME, durations, previous_file

# Spotify identifies existing episodes by these literal GUIDs, even after a
# repository move. Never derive them from the current enclosure URL.
GUID_BASE = "https://raw.githubusercontent.com/paji/Spotify/gh-pages/docs/podcast"
LINE_URL = "https://line.me/ti/g2/L2kEBW_WZh_6dCjViMJAjjf9ndWr377BhNhAEQ"
LINE_INVITE = f"噂のLINEオプチャ「裏・パジしょごチャット」はこちら\n{LINE_URL}"
TITLE = "裏・パジちゃんねる"
AUTHOR = "パジ"
LINK = "https://voicy.jp/channel/2834/all?premium=1"
LISTEN_URL = "https://listen.style/p/urapaji?JfUxx6YK"
DESCRIPTION = (
    "ブロックチェーンやAIなど最新テクノロジーについての考察を毎日配信、"
    f"濃密情報はプレミアムへ→ {LINK}  パジの日々の挑戦を記録していきます"
    f"\nLISTENで聴く → {LISTEN_URL}"
)
# The cover was removed from gh-pages. Use the existing pinned artwork.
COVER_PATH = "a1789a23ba3554473cabe6054e318d461d3910f1/docs/profile1600.jpeg"
JST = dt.timezone(dt.timedelta(hours=9))
OUTPUT = Path("gh-pages/docs")


def clean_title(title):
    # Preserve the titles already used in the Spotify catalog.
    title = re.sub(r"_?\d{5,}", "", title)
    title = re.sub(r"\d{4}-\d{2}-\d{2}", "", title)
    return " ".join(title.replace("_", " ").split())


def select_episodes(catalog, voicy, base_url, previous):
    by_id = {str(row["id"]): row for row in voicy}
    order = {}
    if previous:
        for i, item in enumerate(ET.fromstring(previous).findall("./channel/item")):
            order[item.findtext("guid")] = i
    episodes = []
    for name, (size, blob) in catalog.items():
        if name.startswith("_"):
            continue
        episode_id = Path(name).stem.rsplit("_", 1)[-1]
        record = by_id.get(episode_id)
        if not record or type(record.get("is_premium")) is not bool:
            raise ValueError(f"Unknown Voicy access level for {episode_id}")
        if record["is_premium"]:
            continue
        if not episode_id.isdigit() or size <= 0:
            raise ValueError("Invalid episode ID or empty MP3")
        encoded = quote(name, safe="")
        published = dt.datetime.strptime(record["date"], "%Y-%m-%d %H:%M:%S")
        title = clean_title(record["title"])
        description = f"Episode: {title}\n配信元URL: {record['url']}\n\n{LINE_INVITE}"
        episodes.append({
            "title": title, "description": description, "date": published.replace(tzinfo=JST),
            "url": f"{base_url}/podcast/{encoded}", "size": size, "blob": blob,
            "guid": f"{GUID_BASE}/{encoded}",
        })

    if not episodes or len({ep["guid"] for ep in episodes}) != len(episodes):
        raise ValueError("Refusing to publish an empty feed or duplicate GUIDs")
    # Several archive entries share a timestamp. Retain their existing order.
    episodes.sort(key=lambda ep: order.get(ep["guid"], len(order)))
    episodes.sort(key=lambda ep: ep["date"], reverse=True)
    return episodes


def text(parent, tag, value):
    ET.SubElement(parent, tag).text = value


def published_contact(previous, base_url):
    """Carry over only the matching contact fields of this show's current feed."""
    if not previous:
        return ""
    root = ET.fromstring(previous)
    ns = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
          "atom": "http://www.w3.org/2005/Atom"}
    channels = root.findall("channel")
    if len(channels) != 1:
        return ""
    channel = channels[0]
    links = channel.findall("atom:link[@rel='self']", ns)
    owners = channel.findall("itunes:owner", ns)
    webmasters = channel.findall("webMaster")
    if (channel.findtext("title") != TITLE or len(links) != 1
            or links[0].get("href") != f"{base_url}/feed.rss"
            or len(owners) != 1 or len(webmasters) != 1):
        return ""
    emails = owners[0].findall("itunes:email", ns)
    if (owners[0].findtext("itunes:name", namespaces=ns) != AUTHOR
            or len(emails) != 1 or not emails[0].text
            or webmasters[0].text != f"{emails[0].text} ({AUTHOR})"):
        return ""
    return emails[0].text


def render_feed(repository, base_url, episodes, times, email="", new_feed_url=""):
    rss = ET.Element("rss", {
        "xmlns:itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
        "xmlns:atom": "http://www.w3.org/2005/Atom", "version": "2.0",
    })
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "atom:link", {
        "href": f"{base_url}/feed.rss", "rel": "self", "type": "application/rss+xml",
    })
    text(channel, "title", TITLE)
    text(channel, "description", DESCRIPTION)
    text(channel, "link", LINK)
    text(channel, "language", "ja")
    text(channel, "copyright", "(C) 2025 パジ")
    if email:
        if not re.fullmatch(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", email):
            raise ValueError("Invalid public podcast email")
        text(channel, "webMaster", f"{email} ({AUTHOR})")
    text(channel, "ttl", "60")
    text(channel, "itunes:explicit", "false")
    text(channel, "itunes:author", AUTHOR)
    if email:
        owner = ET.SubElement(channel, "itunes:owner")
        text(owner, "itunes:name", AUTHOR)
        text(owner, "itunes:email", email)
    ET.SubElement(channel, "itunes:category", text="Technology")
    cover = f"https://raw.githubusercontent.com/{repository}/{COVER_PATH}"
    image = ET.SubElement(channel, "image")
    text(image, "url", cover)
    text(image, "title", TITLE)
    text(image, "link", LINK)
    ET.SubElement(channel, "itunes:image", href=cover)
    if new_feed_url:
        text(channel, "itunes:new-feed-url", new_feed_url)

    for ep in episodes:
        item = ET.SubElement(channel, "item")
        text(item, "title", ep["title"])
        text(item, "description", ep["description"])
        text(item, "pubDate", format_datetime(ep["date"]))
        ET.SubElement(item, "enclosure", {
            "url": ep["url"], "length": str(ep["size"]), "type": "audio/mpeg",
        })
        minutes, seconds = divmod(times[ep["blob"]], 60)
        hours, minutes = divmod(minutes, 60)
        text(item, "itunes:duration", f"{hours:02d}:{minutes:02d}:{seconds:02d}")
        text(item, "itunes:author", AUTHOR)
        text(item, "itunes:summary", ep["description"])
        ET.SubElement(item, "guid", isPermaLink="false").text = ep["guid"]
    xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8")
    ET.fromstring(xml)  # catch invalid XML characters before the publication step
    return xml


def main():
    repository = os.environ["GITHUB_REPOSITORY"]
    owner, name = repository.split("/", 1)
    base_url = f"https://{owner.lower()}.github.io/{name}"
    voicy = json.loads(Path("output/voicy_episodes.json").read_text(encoding="utf-8"))
    previous = previous_file("feed.rss")
    episodes = select_episodes(mp3_catalog(), voicy, base_url, previous)
    email = os.environ.get("PODCAST_PUBLIC_EMAIL", "").strip()
    if not email and os.environ.get("PODCAST_KEEP_FEED_CONTACT") == "true":
        email = published_contact(previous, base_url)
    times = durations(episodes, json.loads(previous_file(CACHE_NAME) or b"{}"))
    xml = render_feed(
        repository, base_url, episodes, times,
        email,
        os.environ.get("NEW_FEED_URL", "").strip(),
    )
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "feed.rss").write_bytes(xml)
    (OUTPUT / CACHE_NAME).write_text(
        json.dumps(times, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    main()
