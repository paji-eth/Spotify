"""記事ができたことを ntfy でスマホに知らせる。

通知に入れるのは、Voicy の回の番号・タイトル・GitHub上の記事ページへのリンクだけ。
note での通し番号は公開するときに決まる（順番が変わることがある）ので、
タイトル末尾の【ポッドキャスト対談#NN】は外して送る。
トピック名は GitHub の Secrets（NTFY_TOPIC）に入れておく。未設定なら何もしない。
"""
import json
import os
import re
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
NOTE_NUMBER_RE = re.compile(r"\s*【ポッドキャスト対談#\d+】")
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
    repo = os.environ.get("GITHUB_REPOSITORY", "paji-eth/Spotify")
    page = f"https://github.com/{repo}/blob/main/{entry['file']}"
    server = (os.environ.get("NTFY_SERVER") or "https://ntfy.sh").rstrip("/")

    # トピックのURLへ本文をそのまま送り、タイトルなどはURLの後ろに付ける。
    # （JSONでまとめて送る形は、iPhoneでプッシュが鳴らなかったため）
    params = {
        "title": f"note記事ができました（Voicy #{number}）",
        "priority": "high",
        "tags": "memo",
        "click": page,
        "actions": f"view, 記事を見る, {page}",
    }
    title = NOTE_NUMBER_RE.sub("", entry.get("note_title", "")).strip()
    message = (
        f"{title}\n\nClaudeのチャットで「OK」と送ると、この回をnoteに公開します。"
        "noteの番号は公開するときに決まります。"
    )
    try:
        r = requests.post(f"{server}/{topic}", params=params, data=message.encode("utf-8"), timeout=30)
    except requests.RequestException as e:
        print(f"::warning::通知を送れませんでした（{e.__class__.__name__}）")
        return 0
    if r.ok:
        print(f"#{number} の通知を送りました。")
    else:
        # 通知の失敗で記事づくりを止めない
        print(f"::warning::通知を送れませんでした（{r.status_code}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
