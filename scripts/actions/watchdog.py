#!/usr/bin/env python3
"""見張り役: GitHub の定期実行（schedule）の代わりに、決まった時刻に各ワークフローを起動する。

GitHub の schedule は混んでいると黙って飛ばされる（元のリポジトリでも毎時のはずが1日2〜3回だった）。
そこで Watchdog ワークフローの中でこのスクリプトを数時間動かし続け、1分ごとに時計を見て、
時刻になったワークフローを `gh workflow run` で起動する。終わる前に次の Watchdog を呼ぶので、
見張りは途切れずに続く（呼ぶのは watchdog.yml の最後のステップ）。

もう一つの役目: 「スクレイパー → MP3取得 → RSS作成」「文字起こし → note記事」の連鎖は
workflow_run で自動的につながるが、つながらなかったとき（GitHub がイベントを落とした等）に備えて、
上流が成功してから数分たっても下流が始まっていなければ、下流を起動する。

各ワークフローの schedule はそのまま残してあり、GitHub が動かせたときの予備になる。
同じものを二重に動かさないよう、直近に同じワークフローが動いていれば起動しない。

時刻はすべて UTC（日本時間 = UTC+9）。
"""
import argparse
import json
import subprocess
import time
from datetime import datetime, timedelta, timezone

UTC = timezone.utc


def morning(t):
    # 朝の新しい回（日本時間 6:00〜8:50）を素早く拾うため、10分おきにエピソード確認
    return 21 <= t.hour <= 23 and t.minute % 10 == 0


def at(*hm):
    times = set(hm)
    return lambda t: (t.hour, t.minute) in times


# (ファイル名, ワークフロー名, 起動する時刻の条件, 起動時の入力, この分数以内に同じものが始まっていれば起動しない)
JOBS = [
    ("scraper.yml", "Voicy URL Scraper",
     lambda t: (t.minute == 31 and t.hour % 3 == 0) or morning(t), {}, 8),
    ("mp3_voicy.yml", "Voicy MP3 Downloader", at((21, 38), (9, 3)), {"recent_days": "30"}, 15),
    ("rss_podcast.yml", "Podcast RSS Generator", at((21, 44), (9, 8)), {}, 15),
    ("transcribe.yml", "Transcribe Audio Files", at((9, 38), (21, 8)), {}, 30),
    ("note_article.yml", "Note Article Publisher", at((22, 20), (10, 40)), {}, 30),
    ("note_backlog.yml", "Note Backlog Articles", lambda t: t.minute == 15 and t.hour % 3 == 0, {}, 30),
    ("note_daily_notify.yml", "Note Daily Notify", at((0, 0)), {}, 120),
    ("note_record.yml", "Note Record Published", lambda t: t.minute == 45, {}, 30),
]

# (上流のワークフロー名, 下流のファイル名, 下流のワークフロー名, 下流の入力)
FOLLOW = [
    ("Voicy URL Scraper", "mp3_voicy.yml", "Voicy MP3 Downloader", {"recent_days": "30"}),
    ("Voicy MP3 Downloader", "rss_podcast.yml", "Podcast RSS Generator", {}),
    ("Transcribe Audio Files", "note_article.yml", "Note Article Publisher", {}),
]
FOLLOW_WAIT = timedelta(minutes=3)     # 上流が終わってから、自動でつながるのを待つ時間
FOLLOW_WINDOW = timedelta(minutes=40)  # これより前に終わった上流は見ない

BUSY = {"queued", "in_progress", "waiting", "pending", "requested"}


def log(msg):
    print(f"[{datetime.now(UTC):%Y-%m-%d %H:%M:%S}Z] {msg}", flush=True)


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def list_runs():
    out = subprocess.run(
        ["gh", "run", "list", "--limit", "100", "--json",
         "databaseId,workflowName,status,conclusion,createdAt,updatedAt,event"],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout
    runs = json.loads(out)
    for r in runs:
        r["created"] = parse_time(r["createdAt"])
        r["updated"] = parse_time(r["updatedAt"])
    return runs


def dispatch(file, inputs, ref):
    cmd = ["gh", "workflow", "run", file, "--ref", ref]
    for k, v in inputs.items():
        cmd += ["-f", f"{k}={v}"]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
        return True
    except subprocess.CalledProcessError as e:
        log(f"::warning::{file} を起動できませんでした: {(e.stderr or e.stdout).strip()}")
    except subprocess.TimeoutExpired:
        log(f"::warning::{file} の起動が時間切れになりました")
    return False


def recently_started(runs, name, now, minutes):
    for r in runs:
        if r["workflowName"] != name:
            continue
        if r["status"] in BUSY:
            return True
        if now - r["created"] < timedelta(minutes=minutes):
            return True
    return False


def check_schedule(runs, minute, now, ref):
    for file, name, due, inputs, dedupe in JOBS:
        if not due(minute):
            continue
        if recently_started(runs, name, now, dedupe):
            log(f"{minute:%H:%M} {name}: 動いている（または直前に動いた）ので今回は起動しません")
            continue
        if dispatch(file, inputs, ref):
            log(f"{minute:%H:%M} {name} を起動しました")
            runs.append({"workflowName": name, "status": "queued", "conclusion": None,
                         "created": now, "updated": now, "databaseId": 0, "event": "workflow_dispatch"})


def check_follow(runs, now, ref, handled):
    for up_name, down_file, down_name, inputs in FOLLOW:
        ups = [r for r in runs
               if r["workflowName"] == up_name and r["status"] == "completed"
               and r["conclusion"] == "success"
               and FOLLOW_WAIT <= now - r["updated"] <= FOLLOW_WINDOW]
        if not ups:
            continue
        up = max(ups, key=lambda r: r["updated"])
        if up["databaseId"] in handled:
            continue
        # 上流が終わる少し前以降に下流が作られていれば、つながったとみなす
        since = up["updated"] - timedelta(seconds=30)
        if any(r["workflowName"] == down_name and r["created"] >= since for r in runs):
            handled.add(up["databaseId"])
            continue
        log(f"{up_name}（{up['databaseId']}）のあと {down_name} が始まっていないので起動します")
        if dispatch(down_file, inputs, ref):
            handled.add(up["databaseId"])
            runs.append({"workflowName": down_name, "status": "queued", "conclusion": None,
                         "created": now, "updated": now, "databaseId": 0, "event": "workflow_dispatch"})


def floor_minute(t):
    return t.replace(second=0, microsecond=0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=int, default=330, help="見張る時間（分）")
    ap.add_argument("--ref", default="main")
    ap.add_argument("--catch-up", type=int, default=5,
                    help="始めたとき、何分前の時刻までさかのぼって見るか（引き継ぎの隙間を埋める）")
    args = ap.parse_args()

    start = datetime.now(UTC)
    end = start + timedelta(minutes=args.minutes)
    log(f"見張りを始めます（{args.minutes}分、{end:%H:%M}Z まで）")
    last = floor_minute(start) - timedelta(minutes=args.catch_up + 1)
    handled = set()

    while datetime.now(UTC) < end:
        now = datetime.now(UTC)
        current = floor_minute(now)
        if current > last:
            try:
                runs = list_runs()
            except Exception as e:  # noqa: BLE001  一時的な失敗は次の1分でやり直す
                log(f"::warning::実行の一覧を取れませんでした（次の1分でやり直します）: {e}")
                time.sleep(20)
                continue
            # 処理が遅れて飛ばした分も、最大15分までさかのぼって見る
            minute = max(last + timedelta(minutes=1), current - timedelta(minutes=15))
            while minute <= current:
                check_schedule(runs, minute, now, args.ref)
                minute += timedelta(minutes=1)
            check_follow(runs, now, args.ref, handled)
            last = current
        next_minute = floor_minute(datetime.now(UTC)) + timedelta(minutes=1, seconds=5)
        time.sleep(max(1.0, (next_minute - datetime.now(UTC)).total_seconds()))

    log("見張りの時間が終わりました。次の見張り役に引き継ぎます。")


if __name__ == "__main__":
    main()
