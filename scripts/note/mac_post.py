#!/usr/bin/env python3
"""Mac で定期的に動かし、GitHub で作られた note 記事を note に投稿する。

note は GitHub のサーバーからの記事作成を受け付けないため、投稿だけは
自分の Mac から行う。記事づくりは今までどおり GitHub Actions が担当する。

  記事の取得: このリポジトリを git pull して note_articles/ を読む
  ログイン:   ~/note-auto/note_auth.json（install_mac.sh が作る）
  設定:       ~/note-auto/config.json  {"mode": "draft" または "publish"}
  記録:       ~/note-auto/posted.json （どの回を投稿したか）
  ログ:       ~/note-auto/post.log

1回の実行で投稿するのは1本だけ。launchd から30分ごとに呼ばれる。
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
HOME_DIR = Path(os.environ.get("NOTE_AUTO_HOME") or (Path.home() / "note-auto"))
AUTH = HOME_DIR / "note_auth.json"
CONFIG = HOME_DIR / "config.json"
LOCAL_STATE = HOME_DIR / "posted.json"
SHOTS = HOME_DIR / "screenshots"
MAX_ATTEMPTS = 3
DONE = ("drafted", "published")


def log(msg):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {msg}", flush=True)


def notify(title, message):
    """Mac の通知センターに出す。失敗しても処理は続ける。"""
    def q(s):
        return s.replace("\\", "\\\\").replace('"', '\\"')

    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{q(message)}" with title "{q(title)}"'],
            check=False,
            timeout=10,
        )
    except Exception:  # noqa: BLE001
        pass


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def save_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def git_pull():
    r = subprocess.run(
        ["git", "-C", str(REPO), "pull", "--ff-only", "-q"],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if r.returncode != 0:
        log(f"警告: git pull に失敗しました（手元の記事で続けます）: {r.stderr.strip()[:300]}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["draft", "publish", "off"], help="今回だけ設定を上書きする")
    p.add_argument("--episode-id", default="", help="特定の回だけ投稿する（Voicy ID）")
    args = p.parse_args()

    config = load_json(CONFIG, {})
    mode = args.mode or config.get("mode", "draft")
    creator = config.get("creator", "paji_showgo")
    if mode not in ("draft", "publish"):
        log(f"投稿モードが {mode} なので何もしません。")
        return 0
    if not AUTH.exists():
        log(f"noteのログイン情報がありません: {AUTH}")
        notify("note自動投稿", "noteのログイン情報がありません。install_mac.sh をもう一度実行してください。")
        return 1

    git_pull()
    sys.path.insert(0, str(HERE))
    import pipeline  # noqa: E402
    from post_note import NoteLoginExpired, post_article  # noqa: E402

    gh_state = pipeline.load_state()
    local = load_json(LOCAL_STATE, {"episodes": {}})
    pending = []
    for vid, entry in gh_state.get("episodes", {}).items():
        if entry.get("status") not in ("generated", "post_failed", "drafted", "published"):
            continue
        if entry.get("status") == "published":
            continue  # GitHub 側で投稿済みの記録があるものは触らない
        mine = local["episodes"].get(vid, {})
        if mine.get("status") in DONE:
            continue
        if mine.get("attempts", 0) >= MAX_ATTEMPTS and vid != args.episode_id:
            continue
        if args.episode_id and vid != args.episode_id:
            continue
        pending.append((entry.get("number", 0), vid, entry))
    if not pending:
        log("投稿待ちの記事はありません。")
        return 0
    pending.sort()
    _, vid, entry = pending[0]

    meta, body = pipeline.read_article(entry["file"])
    title = meta.get("title") or entry.get("note_title") or ""
    tags = meta.get("tags") or entry.get("tags") or []
    mine = local["episodes"].setdefault(vid, {"number": entry.get("number"), "title": title})
    log(f"投稿します（{'公開' if mode == 'publish' else '下書き'}）: #{entry.get('number')} {title}")

    if mode == "publish":
        existing = pipeline.already_on_note(creator, title)
        if existing:
            log(f"同じタイトルの記事がすでに公開されています: {existing}")
            mine.update(status="published", note_url=existing, posted_at=now_iso())
            save_json(LOCAL_STATE, local)
            return 0

    mine["attempts"] = mine.get("attempts", 0) + 1
    save_json(LOCAL_STATE, local)
    try:
        url = post_article(
            storage_state=AUTH.read_text(encoding="utf-8"),
            title=title,
            markdown_body=body,
            tags=tags,
            publish=(mode == "publish"),
            creator=creator,
            artifacts_dir=str(SHOTS),
        )
    except NoteLoginExpired as e:
        mine["attempts"] -= 1
        mine["last_error"] = str(e)[:300]
        save_json(LOCAL_STATE, local)
        log(f"noteのログインが切れています: {e}")
        notify("note自動投稿", "noteのログインが切れました。ターミナルで install_mac.sh --login を実行してください。")
        return 1
    except Exception as e:  # noqa: BLE001
        mine["status"] = "failed"
        mine["last_error"] = f"{type(e).__name__}: {e}"[:500]
        save_json(LOCAL_STATE, local)
        log(f"投稿に失敗しました（{mine['attempts']}回目）: {e}")
        notify("note自動投稿", f"#{entry.get('number')} の投稿に失敗しました（{mine['attempts']}回目）。")
        return 1

    mine.update(status="published" if mode == "publish" else "drafted", note_url=url, posted_at=now_iso())
    mine.pop("last_error", None)
    save_json(LOCAL_STATE, local)
    done = "公開" if mode == "publish" else "下書き保存"
    log(f"noteに{done}しました: {url}")
    notify("note自動投稿", f"#{entry.get('number')} をnoteに{done}しました。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
