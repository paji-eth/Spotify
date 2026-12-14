#!/usr/bin/env python3
"""gh-pages ブランチの MP3 を、中身を全部ダウンロードせずに扱うための小さな道具。

gh-pages には 4GB を超える MP3 があり、チェックアウトすると毎回それを全部取ってくることになる。
ここでは `git fetch --depth=1 --filter=blob:none origin gh-pages` で「ファイル一覧（木構造）」だけを取り、
必要なものだけを使う。先に次を実行して FETCH_HEAD を gh-pages にしておくこと。
  git fetch --no-tags --depth=1 --filter=blob:none origin gh-pages

  names OUT           MP3 のファイル名一覧を OUT に1行1件で書く（MP3 ダウンローダー用）
  placeholders DIR    MP3 と同じ名前・同じバイト数の空ファイル（中身なし）を DIR に作る（RSS 生成用。
                      RSS は名前とサイズしか見ないため）。サイズは GitHub API で木構造から読む
  untranscribed MP3_DIR TEXT_DIR
                      書き起こし（TEXT_DIR/名前.json）がまだ無い MP3 だけを MP3_DIR に取り出す（書き起こし用）。
                      取り出した数を GITHUB_OUTPUT の count に書く
"""
import json
import os
import subprocess
import sys
import urllib.request

REF = "FETCH_HEAD"
PODCAST_DIR = "docs/podcast"


def git(*args, binary=False):
    out = subprocess.check_output(["git", *args])
    return out if binary else out.decode("utf-8")


def mp3_names():
    raw = git("ls-tree", "-z", "--name-only", f"{REF}:{PODCAST_DIR}", binary=True)
    names = [n.decode("utf-8") for n in raw.split(b"\0") if n]
    return [n for n in names if n.endswith(".mp3")]


def gh_output(**kv):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def cmd_names(out_path):
    names = mp3_names()
    with open(out_path, "w", encoding="utf-8") as f:
        for n in names:
            f.write(n + "\n")
    print(f"gh-pages の MP3: {len(names)}件 → {out_path}")


def cmd_placeholders(dest_dir):
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    tree_sha = git("rev-parse", f"{REF}:{PODCAST_DIR}").strip()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/git/trees/{tree_sha}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    if data.get("truncated"):
        sys.exit("::error::GitHub API のファイル一覧が途中で切れています")
    sizes = {
        e["path"]: e["size"]
        for e in data["tree"]
        if e.get("type") == "blob" and e["path"].endswith(".mp3")
    }
    names = mp3_names()
    if set(sizes) != set(names):
        sys.exit("::error::GitHub API と git のファイル一覧が一致しません")
    os.makedirs(dest_dir, exist_ok=True)
    total = 0
    for n in names:
        with open(os.path.join(dest_dir, n), "wb") as f:
            f.truncate(sizes[n])  # 中身の無い（ディスクを使わない）ファイル
        total += sizes[n]
    print(f"{len(names)}件の MP3 を、同じサイズの空ファイルとして {dest_dir} に置きました（合計 {total / 1e9:.2f}GB 相当）")


def cmd_untranscribed(mp3_dir, text_dir):
    # transcribe.py と同じ判定: TEXT_DIR/*.json の名前の .json を .mp3 にしたものが「処理済み」
    done = set()
    if os.path.isdir(text_dir):
        done = {
            os.path.basename(p).replace(".json", ".mp3")
            for p in os.listdir(text_dir)
            if p.endswith(".json")
        }
    todo = [n for n in mp3_names() if n not in done]
    os.makedirs(mp3_dir, exist_ok=True)
    for n in todo:
        data = git("cat-file", "blob", f"{REF}:{PODCAST_DIR}/{n}", binary=True)
        with open(os.path.join(mp3_dir, n), "wb") as f:
            f.write(data)
        print(f"取り出しました: {n} ({len(data) / 1e6:.1f}MB)")
    print(f"書き起こしがまだの MP3: {len(todo)}件")
    gh_output(count=len(todo))


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "names":
        cmd_names(*args)
    elif cmd == "placeholders":
        cmd_placeholders(*args)
    elif cmd == "untranscribed":
        cmd_untranscribed(*args)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
