"""記事ができたことを ntfy でスマホに知らせる。

通知に入れるのは、記事の番号・タイトル・GitHub上の記事ページへのリンクだけ。
トピック名は GitHub の Secrets（NTFY_TOPIC）に入れておく。未設定なら何もしない。
"""
import json
import os
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "note_articles" / "state.json"


def main():
    topic = (os.environ.get("NTFY_TOPIC") or "").strip()
    if not topic:
        print("NTFY_TOPIC が未設定のため、通知はしませんでした。")
        return 0
    voicy_id = sys.argv[1] if len(sys.argv) > 1 else ""
    episodes = json.loads(STATE.read_text(encoding="utf-8"))["episodes"]
    entry = episodes.get(voicy_id)
    if not entry:
        print(f"state.json に {voicy_id} が見つからないため、通知はしませんでした。")
        return 0

    number = entry.get("number")
    repo = os.environ.get("GITHUB_REPOSITORY", "paji/Spotify")
    page = f"https://github.com/{repo}/blob/main/{entry['file']}"
    server = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")

    payload = {
        "topic": topic,
        "title": f"note記事ができました #{number}",
        "message": f"{entry.get('note_title', '')}\n\nClaudeに「#{number}を投稿して」と送ると、noteに入れます。",
        "tags": ["memo"],
        "click": page,
        "actions": [{"action": "view", "label": "記事を見る", "url": page}],
    }
    r = requests.post(server, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, timeout=30)
    if r.ok:
        print(f"#{number} の通知を送りました。")
    else:
        # 通知の失敗で記事づくりを止めない
        print(f"::warning::通知を送れませんでした（{r.status_code}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
