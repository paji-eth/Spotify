"""note に公開された記事を読んで、state.json に記録する。

家のMacの拡張機能（chrome_extension/）がnoteに公開しても、拡張機能は鍵を持たないので
リポジトリには書き込めない。そこで GitHub 側がnoteの公開一覧（だれでも読めるページ）を読み、
タイトル（番号を除く）が同じ回を published にして、note_url・note_number・posted_at を書く。

  python scripts/note/record_published.py           記録して state.json を保存する
  python scripts/note/record_published.py --dry-run  保存せずに、記録する内容だけ表示する

noteの一覧を読めなかったときは何もしない（終了コード0）。
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline import ROOT, load_state, read_article, save_state  # noqa: E402

CREATOR = "paji_showgo"
NUMBER_RE = re.compile(r"\s*【ポッドキャスト対談#(\d+)】")


def base_title(title):
    return NUMBER_RE.sub("", title or "").strip()


def fetch_note_list(creator=CREATOR, pages=3):
    import requests

    items = []
    for page in range(1, pages + 1):
        r = requests.get(
            f"https://note.com/api/v2/creators/{creator}/contents",
            params={"kind": "note", "page": page},
            headers={"User-Agent": "Mozilla/5.0 (note-article-publisher)"},
            timeout=30,
        )
        r.raise_for_status()
        data = r.json().get("data", {})
        items.extend(data.get("contents", []))
        if data.get("isLastPage"):
            break
    return items


def to_utc(iso):
    try:
        return datetime.fromisoformat(iso).astimezone(timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply_note_list(state, items, creator=CREATOR):
    """公開一覧にあって state.json で未公開の回を published にする。変えた回の一覧を返す。"""
    by_base = {}
    for it in items:
        name = it.get("name") or ""
        m = NUMBER_RE.search(name)
        if not m or it.get("status", "published") != "published":
            continue
        by_base.setdefault(base_title(name), (int(m.group(1)), it))
    changed = []
    for vid, e in state["episodes"].items():
        if e.get("status") == "published" and e.get("note_url"):
            continue
        titles = {base_title(e.get("note_title"))}
        if e.get("file") and (ROOT / e["file"]).exists():
            meta, _ = read_article(e["file"])
            titles.add(base_title(meta.get("title")))
        titles.discard("")
        hit = next((by_base[t] for t in titles if t in by_base), None)
        if not hit:
            continue
        number, it = hit
        e.update(
            status="published",
            note_url=it.get("noteUrl") or f"https://note.com/{creator}/n/{it.get('key')}",
            note_number=number,
            posted_at=to_utc(it.get("publishAt")),
        )
        changed.append((vid, number, e["note_url"]))
    return changed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    try:
        items = fetch_note_list()
    except Exception as e:  # noqa: BLE001
        print(f"::warning::noteの公開一覧を読めませんでした（{e.__class__.__name__}: {e}）。今回は記録しません。")
        return 0
    state = load_state()
    changed = apply_note_list(state, items)
    if not changed:
        print(f"新しく記録する回はありません（noteの公開一覧 {len(items)} 本を確認）。")
        return 0
    for vid, number, url in changed:
        print(f"記録: Voicy ID {vid} → note #{number} {url}")
    if not args.dry_run:
        save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
