"""1日1回、次に公開する記事を1本だけ ntfy でスマホに知らせる。

「次に公開する1本」は note_articles/queue.json の順番で、
state.json の status が published でない最初の回。
通知には note での通し番号に直したタイトルと、GitHub の記事ページへのリンクを入れる。
トピック名は GitHub の Secrets（NTFY_TOPIC）。未設定なら何もしない。
"""
import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline import load_state, next_in_queue, next_note_number, with_note_number  # noqa: E402


def main():
    state = load_state()
    vid, entry, left = next_in_queue(state)
    if not vid:
        print("公開待ちの記事はありません。通知はしませんでした。")
        return 0
    number = next_note_number(state)
    title = with_note_number(entry.get("note_title", ""), number)
    repo = os.environ.get("GITHUB_REPOSITORY", "paji-eth/Spotify")
    page = f"https://github.com/{repo}/blob/main/{entry['file']}"
    print(f"次に公開する1本: Voicy #{entry.get('number')} ({vid}) → note #{number} / 残り{left}本")
    print(f"タイトル: {title}")

    topic = (os.environ.get("NTFY_TOPIC") or "").strip()
    if not topic:
        print("NTFY_TOPIC が未設定のため、通知はしませんでした。")
        return 0
    server = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")
    params = {
        "title": f"今日のnote公開 #{number}（残り{left}本）",
        "priority": "high",
        "tags": "memo",
        "click": page,
        "actions": f"view, 記事を見る, {page}",
    }
    message = f"{title}\n\nClaudeのチャットで「OK」と送ると、この回をnoteに公開します。"
    try:
        r = requests.post(f"{server}/{topic}", params=params, data=message.encode("utf-8"), timeout=30)
    except requests.RequestException as e:
        print(f"::warning::通知を送れませんでした（{e.__class__.__name__}）")
        return 0
    if r.ok:
        print("通知を送りました。")
    else:
        print(f"::warning::通知を送れませんでした（{r.status_code}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
