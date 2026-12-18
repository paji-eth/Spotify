"""1日1回、次に公開する記事を1本だけ ntfy でスマホに知らせる。

「次に公開する1本」は note_articles/queue.json の順番で、
state.json の status が published でない最初の回。
通知には note での通し番号に直したタイトルと、GitHub の記事ページへのリンクを入れる。
トピック名は GitHub の Secrets（NTFY_TOPIC）。未設定なら何もしない。

Secrets に NOTE_SIGNAL_TOPIC（合図用トピック）があれば、通知に「#NNを公開」ボタンを付ける。
押すと合図用トピックに「publish:<Voicy ID>」が届き、家のMacのChromeの拡張機能
（chrome_extension/）がその回をnoteに公開する。

state.json への記録は少し遅れることがあるので、noteの公開一覧も読み、
もう公開されている回は飛ばして番号を決める（読めなければ state.json だけで決める）。

GitHub 自身の定期実行（schedule）は何時間も遅れて動くことがあり、
見張り役（Watchdog）が 9:00 に動かした通知と二重になっていた。
そこで schedule で動いたときだけ、その日の 9:00（UTC 0:00）以降に
同じワークフローがすでに動いていれば、通知を送らない。
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline import load_state, next_in_queue, next_note_number, with_note_number  # noqa: E402
from record_published import apply_note_list, fetch_note_list  # noqa: E402


def already_sent_today():
    """schedule で動いたとき、その日の 9:00（UTC 0:00）以降に同じ通知がもう動いていれば True。

    確かめられなかったときは False（予備として送るほうを選ぶ）。
    """
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule":
        return False
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return False
    since = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    me = os.environ.get("GITHUB_RUN_ID", "")
    url = f"https://api.github.com/repos/{repo}/actions/workflows/note_daily_notify.yml/runs"
    try:
        r = requests.get(
            url,
            params={"created": f">={since}", "per_page": 20},
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            timeout=30,
        )
        r.raise_for_status()
        runs = r.json().get("workflow_runs", [])
    except (requests.RequestException, ValueError) as e:
        print(f"::warning::今日の通知を確かめられませんでした（{e.__class__.__name__}）。予備として送ります。")
        return False
    for run in runs:
        if str(run.get("id")) == me:
            continue
        if run.get("conclusion") in ("failure", "cancelled", "skipped", "timed_out", "startup_failure"):
            continue
        print(f"今日の通知はもう動いています（{run.get('created_at')}、{run.get('event')}）。遅れて動いた分なので送りません。")
        return True
    return False


def main():
    if already_sent_today():
        return 0
    state = load_state()
    try:
        for v, n, url in apply_note_list(state, fetch_note_list()):
            print(f"noteに公開済みで、まだ記録されていない回: Voicy ID {v} → note #{n} {url}")
    except Exception as e:  # noqa: BLE001
        print(f"::warning::noteの公開一覧を読めませんでした（{e.__class__.__name__}）。state.json だけで決めます。")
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
    signal = (os.environ.get("NOTE_SIGNAL_TOPIC") or "").strip()
    actions = f"view, 記事を見る, {page}"
    chat = f"Claudeのチャットで「#{number}を公開して」と送っても公開できます。"
    if signal:
        actions += f"; http, #{number}を公開, {server}/{signal}, method=POST, body=publish:{vid}, clear=true"
        message = (
            f"{title}\n\n「#{number}を公開」を押すと、家のMacのChromeがこの回をnoteに公開します。"
            f"先に「記事を見る」で中身を確かめられます。\n{chat}"
        )
    else:
        message = f"{title}\n\nClaudeのチャットで「#{number}を公開して」と送ると、この回をnoteに公開します。"
    params = {
        "title": f"今日のnote公開 #{number}（残り{left}本）",
        "priority": "high",
        "tags": "memo",
        "click": page,
        "actions": actions,
    }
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
