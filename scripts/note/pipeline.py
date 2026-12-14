#!/usr/bin/env python3
"""Voicy の新しい回から note 記事を作り、note に投稿するためのパイプライン。

サブコマンド:
  generate  未処理の回を1つ選び、文字起こしから記事を作って note_articles/ に保存する
  post      生成済みで未投稿の記事を note に投稿（または下書き保存）する

状態は note_articles/state.json に保存する。GitHub Actions の
.github/workflows/note_article.yml から呼ばれる想定。
"""

import argparse
import glob
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRANSCRIPT_DIR = ROOT / "transcriptions"
EPISODES_JSON = ROOT / "output" / "voicy_episodes.json"
ARTICLE_DIR = ROOT / "note_articles"
STATE_PATH = ARTICLE_DIR / "state.json"
QUEUE_PATH = ARTICLE_DIR / "queue.json"
FOOTER_PATH = Path(__file__).resolve().parent / "footer.md"

VOICY_CHANNEL = os.environ.get("VOICY_CHANNEL_ID", "2834")
SERIES_RE = re.compile(r"【パジしょご#(\d+)】")
MAX_POST_ATTEMPTS = 3
MAX_GENERATE_FAILURES = 3
# Voicy 側のタイトルの番号が間違っている回（Voicy ID -> 正しい回番号）
NUMBER_OVERRIDES = {"8256278": 60}
# 記事にしない回（#70 は #64〜#67 をまとめたフル版なので、記事が重複する）
SKIP_IDS = {"8321365"}
NOTE_NUMBER_RE = re.compile(r"【ポッドキャスト対談#\d+】")
MODEL = "claude-opus-5-5"


# ---------------------------------------------------------------- 共通

def log(msg):
    print(msg, flush=True)


def gh_output(**kwargs):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        for k, v in kwargs.items():
            log(f"[output] {k}={v}")
        return
    with open(path, "a", encoding="utf-8") as f:
        for k, v in kwargs.items():
            f.write(f"{k}={v}\n")


def load_state():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    return {"episodes": {}}


def save_state(state):
    ARTICLE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    save_queue(state)


def load_queue():
    if QUEUE_PATH.exists():
        try:
            return json.loads(QUEUE_PATH.read_text(encoding="utf-8")).get("order", [])
        except Exception:  # noqa: BLE001
            pass
    return []


def save_queue(state):
    """公開の順番（キュー）を note_articles/queue.json に書く。

    order は Voicy ID の並び。すでに並んでいる回の順番は変えず、
    新しく記事ができた回を回番号順に後ろへ足す。
    公開済みかどうかは state.json の status で見る（キューには書かない）。
    """
    eps = state["episodes"]
    order = [v for v in load_queue() if v in eps]
    new = sorted((v for v in eps if v not in order), key=lambda v: eps[v].get("number", 0))
    for v in new:
        # 回番号が大きい最初の回の前に入れる（手で並べ替えた順番はそのまま残す）
        num = eps[v].get("number", 0)
        pos = next((i for i, o in enumerate(order) if eps[o].get("number", 0) > num), len(order))
        order.insert(pos, v)
    data = {
        "about": "note に公開する順番。上から順に、state.json の status が published でない最初の回が「次に公開する1本」。order を並べ替えると公開の順番が変わる。",
        "order": order,
        "items": [
            {
                "voicy_id": v,
                "number": state["episodes"][v].get("number"),
                "file": state["episodes"][v].get("file"),
            }
            for v in order
        ],
    }
    QUEUE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def next_in_queue(state):
    """次に公開する1本の (Voicy ID, state のエントリ) と、残りの本数を返す。"""
    eps = state["episodes"]
    order = [v for v in load_queue() if v in eps]
    order += sorted(
        (v for v in eps if v not in order), key=lambda v: eps[v].get("number", 0)
    )
    waiting = [v for v in order if eps[v].get("status") != "published"]
    if not waiting:
        return None, None, 0
    return waiting[0], eps[waiting[0]], len(waiting)


def next_note_number(state):
    nums = [v.get("note_number") for v in state["episodes"].values() if v.get("note_number")]
    return (max(nums) if nums else 25) + 1


def with_note_number(title, number):
    """タイトル末尾の【ポッドキャスト対談#NN】を note での通し番号にする。"""
    if NOTE_NUMBER_RE.search(title):
        return NOTE_NUMBER_RE.sub(f"【ポッドキャスト対談#{number}】", title)
    return f"{title}【ポッドキャスト対談#{number}】"


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_episode_meta():
    """voicy_episodes.json を id -> エピソード情報 の辞書にする。"""
    try:
        data = json.loads(EPISODES_JSON.read_text(encoding="utf-8"))
        return {str(e.get("id")): e for e in data}
    except Exception as e:  # noqa: BLE001
        log(f"警告: {EPISODES_JSON} を読めませんでした: {e}")
        return {}


def series_base(title):
    """【前編】【中編】【後編】などを除いた、シリーズ共通のタイトル。"""
    t = SERIES_RE.sub("", title)
    return re.sub(r"【[^】]*編】\s*$", "", t).strip()


# ---------------------------------------------------------------- 回の選択

def list_candidates(state, start_from, only_id=None, end_at=None):
    meta = load_episode_meta()
    found = []
    for path in sorted(glob.glob(str(TRANSCRIPT_DIR / "*.json"))):
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            log(f"警告: {path} を読めませんでした: {e}")
            continue
        voicy_id = Path(path).stem.rsplit("_", 1)[-1]
        ep_meta = meta.get(voicy_id, {})
        title = ep_meta.get("title") or data.get("title") or ""
        m = SERIES_RE.search(title)
        if not m:
            continue  # パジしょご以外の回は対象外
        number = NUMBER_OVERRIDES.get(voicy_id, int(m.group(1)))
        if only_id:
            if voicy_id != only_id:
                continue
        elif number < start_from or (end_at is not None and number > end_at):
            continue
        elif voicy_id in SKIP_IDS:
            continue
        if ep_meta.get("is_premium"):
            log(f"スキップ（プレミアム回）: {title}")
            continue
        text = (data.get("transcription") or "").strip()
        if len(text) < 2000:
            log(f"スキップ（文字起こしが短すぎる {len(text)}字）: {title}")
            continue
        found.append(
            {
                "voicy_id": voicy_id,
                "number": number,
                "title": title,
                "date": ep_meta.get("date") or data.get("date") or "",
                "url": ep_meta.get("url")
                or f"https://voicy.jp/channel/{VOICY_CHANNEL}/{voicy_id}",
                "transcript_path": str(Path(path).relative_to(ROOT)),
                "transcription": text,
            }
        )
    found.sort(key=lambda e: e["number"])
    if only_id:
        return found
    return [e for e in found if e["voicy_id"] not in state["episodes"]]


# ---------------------------------------------------------------- 記事生成

SYSTEM_PROMPT = """あなたはポッドキャスト『パジしょご』の公式note記事の編集者です。
『パジしょご』は、連続起業家の安宅基（パジ）と、放送作家/YouTubeプロデューサーの谷田彰吾（SHOWGO）の対談番組で、「AI×エンタメ」の未来やビジネスの勝ち筋を語ります。

渡されるのは、音声をWhisperで自動文字起こししたテキストです。話者の区別がなく、句読点もほとんどなく、聞き間違いも含まれます（例:「パジさん」が「アージさん」、「暗号資産」が「暗号師さん」のように崩れる）。前後の文脈から正しい語に直して読んでください。

この回の内容をもとに、noteの記事を書いてください。

# 記事の書き方
- 冒頭はリード文を1段落（2〜4文）。この回で何を話したかを、読みたくなるように要約する。【中編】【後編】の回で前の回の情報が渡されたときは「前編では〜。中編では〜。」のように前の回からのつながりを一言入れる。
- 本文は「## 見出し」で区切った8〜12個のセクション。見出しは話題を端的に言い表す短い言葉にする。
- 各セクションは、対談の発言を パジ「……」 または SHOWGO「……」 の形で1発言1段落に並べ、ところどころに短い地の文（流れの説明や強調）をはさむ。発言は話し言葉のまま、冗長な相づちや言い直しを削って読みやすく整える。
- 誰の発言か文脈から確信が持てないときは、発言の形にせず地の文で書く。発言者を取り違えるくらいなら地の文にする。
- 最後は「## 総括」のセクションで、この回の要点と示唆を地の文でまとめる。【前編】【中編】の回は、総括のあとに「つづく」とだけ書いた1行で終える。
- 本文の長さは6,000〜9,000字程度。
- 文字起こしにない事実・数字・固有名詞を付け加えない。聞き取れない部分は無理に再現せず省く。
- 話者が「ここだけの話」「カットして」「オフレコ」などと言った部分、第三者の私生活に深く立ち入る部分は載せない。
- 冒頭の出典の説明、Voicy・Spotifyのリンク、出演者プロフィール、宣伝文は書かない（別に自動で付ける）。

# タイトル
- 形式は「【パジしょご】{一番伝えたい主張}。{もう一つの見どころ}【ポッドキャスト対談#{回番号}】」。
  例: 【パジしょご】Claudeが90分動画を理解した。リモートワークは全部AIで済む時代、無駄を続ける人が脚光を浴びる【ポッドキャスト対談#24】
- 回番号は指定された番号をそのまま使う。誇張や事実と違う煽りは避ける。

# ハッシュタグ
- 記事に合うnoteのハッシュタグを3〜6個（#は付けない）。例: Claude, AI, ポッドキャスト

# 出力形式（この形式以外は何も出力しない）
TITLE: タイトル
TAGS: タグ1, タグ2, タグ3
=====
（ここから本文をMarkdownで）
"""


def build_user_prompt(ep, previous):
    lines = [
        f"回番号: {ep['number']}",
        f"Voicyでのタイトル: {ep['title']}",
        f"配信日: {ep['date']}",
    ]
    if previous:
        lines.append("")
        lines.append("同じシリーズの前の回のnote記事:")
        for p in previous:
            lines.append(f"- タイトル: {p['note_title']}")
            if p.get("lead"):
                lines.append(f"  リード文: {p['lead']}")
    lines += ["", "<transcript>", ep["transcription"], "</transcript>"]
    return "\n".join(lines)


def parse_model_output(text):
    head, sep, body = text.partition("=====")
    if not sep:
        raise ValueError("出力に区切り線 ===== がありません")
    title_m = re.search(r"^TITLE:\s*(.+)$", head, re.M)
    tags_m = re.search(r"^TAGS:\s*(.*)$", head, re.M)
    if not title_m:
        raise ValueError("出力に TITLE: 行がありません")
    title = title_m.group(1).strip()
    tags = []
    if tags_m:
        tags = [t.strip().lstrip("#") for t in re.split(r"[,、]", tags_m.group(1))]
        tags = [t for t in tags if t][:6]
    body = body.strip()
    if len(body) < 2500:
        raise ValueError(f"本文が短すぎます（{len(body)}字）")
    return title, tags, body


def call_claude(system, user):
    """Claude Code CLI（claude -p）で記事を書く。

    認証は Claude のサブスクリプションで発行した CLAUDE_CODE_OAUTH_TOKEN を使う。
    API キーは使わないので、API の従量課金は発生しない（プランの利用枠を使う）。
    """
    import subprocess
    import tempfile

    env = dict(os.environ)
    # API キーが混ざっていると優先されてしまうので、確実に外す
    env.pop("ANTHROPIC_API_KEY", None)
    env.pop("ANTHROPIC_AUTH_TOKEN", None)
    env["CLAUDE_CODE_SKIP_PROMPT_HISTORY"] = "1"

    with tempfile.NamedTemporaryFile(
        "w", suffix=".txt", delete=False, encoding="utf-8"
    ) as f:
        f.write(system)
        system_file = f.name

    cmd = [
        "claude",
        "-p",
        "--model", MODEL,
        "--effort", "high",
        "--system-prompt-file", system_file,
        # 文章を書くだけなので、ファイル操作やコマンド実行などの道具は使わせない
        "--tools", "",
        "--disallowedTools", "mcp__*",
        "--strict-mcp-config",
        "--max-turns", "1",
        "--no-session-persistence",
        "--output-format", "json",
    ]
    last_err = None
    try:
        for attempt in range(1, 4):
            proc = subprocess.run(
                cmd,
                input=user,
                capture_output=True,
                text=True,
                env=env,
                cwd=tempfile.gettempdir(),
                timeout=1800,
            )
            out = (proc.stdout or "").strip()
            try:
                data = json.loads(out.splitlines()[-1]) if out else {}
            except (json.JSONDecodeError, IndexError):
                data = {}
            text = data.get("result") or ""
            if proc.returncode == 0 and not data.get("is_error") and text.strip():
                usage = data.get("usage") or {}
                log(
                    "Claude 使用量: 入力 {} トークン / 出力 {} トークン".format(
                        usage.get("input_tokens", "?"), usage.get("output_tokens", "?")
                    )
                )
                return text
            last_err = (
                f"終了コード {proc.returncode} / {data.get('subtype') or ''} / "
                f"{(text or proc.stderr or '')[-800:]}"
            )
            log(f"::warning::Claude の呼び出しに失敗しました（{attempt}回目）: {last_err}")
            time.sleep(30 * attempt)
    finally:
        os.unlink(system_file)
    raise RuntimeError(f"Claude で記事を書けませんでした: {last_err}")


def compose_article(ep, title, body):
    spotify = os.environ.get("SPOTIFY_SHOW_URL", "").strip()
    intro = [
        f"この記事は、ポッドキャスト『パジしょご』の対談エピソード「{ep['title']}」を元に、"
        "内容を加筆・再構成したものです。元の音声はこちらからお楽しみいただけます。",
        "",
        f"Voicy: {ep['url']}",
    ]
    if spotify:
        intro.append("")
        intro.append(f"Spotify: {spotify}")
    footer = ""
    if FOOTER_PATH.exists():
        footer = FOOTER_PATH.read_text(encoding="utf-8").strip()
    parts = ["\n".join(intro), body.strip()]
    if footer:
        parts.append(footer)
    return title, "\n\n".join(parts) + "\n"


def first_paragraph(body):
    for block in re.split(r"\n\s*\n", body):
        block = block.strip()
        if block and not block.startswith("#"):
            return block[:400]
    return ""


def cmd_generate(args):
    state = load_state()
    start_from = int(os.environ.get("NOTE_START_FROM_EPISODE") or 82)
    if args.backlog:
        # 過去の回（NOTE_BACKLOG_FROM 〜 NOTE_START_FROM_EPISODE の1つ前）
        failures = state.get("generate_failures", {})
        cands = list_candidates(
            state,
            int(os.environ.get("NOTE_BACKLOG_FROM") or 30),
            end_at=start_from - 1,
        )
        skipped = [e for e in cands if failures.get(e["voicy_id"], 0) >= MAX_GENERATE_FAILURES]
        for e in skipped:
            log(f"::warning::#{e['number']} は記事づくりに{MAX_GENERATE_FAILURES}回失敗したので飛ばします（{e['voicy_id']}）")
        cands = [e for e in cands if e not in skipped]
        if args.count_only:
            log(f"記事のない過去回: {len(cands)}本")
            for e in cands:
                log(f"  #{e['number']} {e['title']} ({e['voicy_id']})")
            gh_output(backlog=len(cands))
            return 0
    else:
        cands = list_candidates(state, start_from, only_id=args.episode_id)
    if not cands:
        log("新しく記事にする回はありません。")
        gh_output(generated="false")
        return 3 if args.backlog else 0
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        log("::warning::CLAUDE_CODE_OAUTH_TOKEN が未設定のため、記事の生成をスキップしました。")
        gh_output(generated="false")
        return 3 if args.backlog else 0

    ep = cands[0]
    log(f"記事を作る回: #{ep['number']} {ep['title']} ({ep['voicy_id']})")

    base = series_base(ep["title"])
    previous = [
        v
        for v in state["episodes"].values()
        if v.get("series") == base and v.get("number", 0) < ep["number"]
    ]
    previous.sort(key=lambda v: v.get("number", 0))

    try:
        raw = call_claude(SYSTEM_PROMPT, build_user_prompt(ep, previous[-2:]))
        title, tags, body = parse_model_output(raw)
    except ValueError:
        if args.backlog:
            # 記事の形が崩れる回で何度も止まらないよう、失敗した回数を残す
            # （利用枠の上限などの呼び出し失敗は数えない）
            fails = state.setdefault("generate_failures", {})
            fails[ep["voicy_id"]] = fails.get(ep["voicy_id"], 0) + 1
            save_state(state)
        raise
    note_title, full_body = compose_article(ep, title, body)

    ARTICLE_DIR.mkdir(parents=True, exist_ok=True)
    md_path = ARTICLE_DIR / f"{ep['number']:03d}_{ep['voicy_id']}.md"
    front = {"title": note_title, "tags": tags, "voicy_id": ep["voicy_id"]}
    md_path.write_text(
        "<!-- note-meta: " + json.dumps(front, ensure_ascii=False) + " -->\n"
        + full_body,
        encoding="utf-8",
    )

    state["episodes"][ep["voicy_id"]] = {
        "number": ep["number"],
        "voicy_title": ep["title"],
        "series": base,
        "note_title": note_title,
        "lead": first_paragraph(body),
        "tags": tags,
        "file": str(md_path.relative_to(ROOT)),
        "status": "generated",
        "generated_at": now_iso(),
        "post_attempts": 0,
    }
    if args.backlog:
        state["episodes"][ep["voicy_id"]]["source"] = "backlog"
    state.get("generate_failures", {}).pop(ep["voicy_id"], None)
    save_state(state)
    log(f"記事を保存しました: {md_path.relative_to(ROOT)}（{len(full_body)}字）")
    log(f"タイトル: {note_title}")
    gh_output(generated="true", voicy_id=ep["voicy_id"])
    return 0


# ---------------------------------------------------------------- 投稿

def read_article(path):
    text = (ROOT / path).read_text(encoding="utf-8")
    m = re.match(r"<!-- note-meta: (.*?) -->\n", text)
    meta = json.loads(m.group(1)) if m else {}
    body = text[m.end():] if m else text
    return meta, body


def already_on_note(creator, title):
    """公開済みの記事に同じタイトルがあれば、その URL を返す（二重投稿の防止）。"""
    import requests

    try:
        r = requests.get(
            f"https://note.com/api/v2/creators/{creator}/contents",
            params={"kind": "note", "page": 1},
            headers={"User-Agent": "Mozilla/5.0 (note-article-publisher)"},
            timeout=30,
        )
        r.raise_for_status()
        for item in r.json().get("data", {}).get("contents", []):
            if item.get("name") == title:
                return item.get("noteUrl") or f"https://note.com/{creator}/n/{item.get('key')}"
    except Exception as e:  # noqa: BLE001
        log(f"警告: 公開済み記事の確認に失敗しました（そのまま続けます）: {e}")
    return None


def cmd_post(args):
    state = load_state()
    mode = (args.mode or "publish").strip()
    if mode not in ("publish", "draft"):
        log(f"投稿モードが {mode} のため、noteへの投稿はしません。")
        return 0
    storage = os.environ.get("NOTE_STORAGE_STATE", "").strip()
    if not storage:
        log("::warning::NOTE_STORAGE_STATE が未設定のため、noteへの投稿をスキップしました。記事はリポジトリに保存済みです。")
        return 0

    pending = [
        (vid, v)
        for vid, v in state["episodes"].items()
        if v.get("status") in ("generated", "post_failed")
        and v.get("post_attempts", 0) < MAX_POST_ATTEMPTS
        and (not args.episode_id or vid == args.episode_id)
    ]
    pending.sort(key=lambda x: x[1].get("number", 0))
    if not pending:
        log("投稿待ちの記事はありません。")
        return 0

    vid, entry = pending[0]
    meta, body = read_article(entry["file"])
    title = meta.get("title") or entry["note_title"]
    tags = meta.get("tags") or entry.get("tags") or []
    creator = os.environ.get("NOTE_CREATOR", "paji_showgo")

    if mode == "publish":
        existing = already_on_note(creator, title)
        if existing:
            log(f"同じタイトルの記事がすでに公開されています: {existing}")
            entry.update(status="published", note_url=existing, posted_at=now_iso())
            save_state(state)
            return 0

    from post_note import NoteLoginExpired, post_article

    entry["post_attempts"] = entry.get("post_attempts", 0) + 1
    try:
        url = post_article(
            storage_state=storage,
            title=title,
            markdown_body=body,
            tags=tags,
            publish=(mode == "publish"),
            creator=creator,
            artifacts_dir=str(ROOT / "note_artifacts"),
        )
    except NoteLoginExpired as e:
        entry["post_attempts"] -= 1  # ログイン切れは回数に数えない
        entry["status"] = "post_failed"
        entry["last_error"] = str(e)
        save_state(state)
        log(f"::error::noteのログイン状態が切れています。NOTE_STORAGE_STATE を作り直してください。（{e}）")
        return 1
    except Exception as e:  # noqa: BLE001
        entry["status"] = "post_failed"
        entry["last_error"] = f"{type(e).__name__}: {e}"[:500]
        save_state(state)
        log(f"::error::noteへの投稿に失敗しました（{entry['post_attempts']}回目）: {e}")
        return 1

    entry.update(
        status="published" if mode == "publish" else "drafted",
        note_url=url,
        posted_at=now_iso(),
    )
    entry.pop("last_error", None)
    save_state(state)
    log(f"noteに{'公開' if mode == 'publish' else '下書き保存'}しました: {url}")
    return 0


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--episode-id", default="")
    g.add_argument("--backlog", action="store_true", help="記事のない過去の回を1本作る")
    g.add_argument("--count-only", action="store_true", help="--backlog と一緒に使い、残りの本数だけ表示する")
    q = sub.add_parser("post")
    q.add_argument("--mode", default="publish")
    q.add_argument("--episode-id", default="")
    args = p.parse_args()
    if args.cmd == "generate":
        return cmd_generate(args)
    return cmd_post(args)


if __name__ == "__main__":
    sys.exit(main())
