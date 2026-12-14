#!/usr/bin/env bash
# gh-pages ブランチに、ファイルを足す（または置き換える）コミットを1つ作ってプッシュする。
# gh-pages には 4GB 超の MP3 があるので、チェックアウトせず、木構造（ファイル一覧）だけを取得して
# その上にファイルを載せる。既にあるファイルの中身はダウンロードしない。
#
# 使い方: gh_pages_commit.sh "コミットメッセージ" ブランチ内のフォルダ ファイル...
#   例: gh_pages_commit.sh "Update MP3 files" docs/podcast mp3_downloads/*.mp3
# 変更が無ければ何もせずに終わる。プッシュが拒否されたら、最新の gh-pages を取り直して載せ直す。
set -euo pipefail

msg=$1
dest=$2
shift 2
if [ "$#" -eq 0 ]; then
  echo "載せるファイルがありません。"
  exit 0
fi

index_file="${RUNNER_TEMP:-/tmp}/gh-pages-commit.$$.index"
trap 'rm -f "$index_file"' EXIT

for attempt in 1 2 3 4 5; do
  git fetch --quiet --no-tags --depth=1 --filter=blob:none origin gh-pages
  base=$(git rev-parse FETCH_HEAD)

  rm -f "$index_file"
  GIT_INDEX_FILE="$index_file" git read-tree "$base"
  for f in "$@"; do
    blob=$(git hash-object -w -- "$f")
    printf '100644 %s\t%s\0' "$blob" "$dest/$(basename -- "$f")"
  done | GIT_INDEX_FILE="$index_file" git update-index -z --index-info

  # --missing-ok: 既存の MP3 の中身を取りに行かない（無いと write-tree が全部ダウンロードしてしまう）
  tree=$(GIT_INDEX_FILE="$index_file" git write-tree --missing-ok)
  if [ "$tree" = "$(git rev-parse "$base^{tree}")" ]; then
    echo "gh-pages に変更はありません。コミット・プッシュをスキップします。"
    exit 0
  fi

  commit=$(git commit-tree "$tree" -p "$base" -m "$msg")
  if git push origin "$commit:refs/heads/gh-pages"; then
    echo "gh-pages にプッシュしました (試行 ${attempt} 回目)"
    exit 0
  fi
  echo "プッシュ拒否 (試行 ${attempt} 回目)。最新の gh-pages に載せ直して再試行します。"
  sleep $(( (RANDOM % 15) + 5 ))
done
echo "リトライ上限に達しました。プッシュ失敗。"
exit 1
