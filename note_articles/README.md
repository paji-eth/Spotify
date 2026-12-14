# note 記事の自動投稿

Voicy の『パジしょご』の新しい回が文字起こしされると、
`.github/workflows/note_article.yml` が記事を作って note（https://note.com/paji_showgo）に公開します。

## 流れ

1. 「Transcribe Audio Files」が終わると、このワークフローが自動で動きます（朝夕のバックアップ実行もあり）。
2. `transcriptions/` から、まだ記事にしていない【パジしょご#NN】の回を1つ選びます（`NOTE_START_FROM_EPISODE` 以降、プレミアム回は除く）。
3. Claude Code（claude-opus-5-5、Claude のサブスクリプションで動かす）が文字起こしから記事を書き、このフォルダに `NNN_<VoicyID>.md` として保存します。
4. Playwright で note のエディタを操作し、記事を公開します。結果は `state.json` に記録されます。

1回の実行で記事は1本だけです。投稿に失敗した記事は、次の実行で最大3回まで再挑戦します。

## 最初の準備（リポジトリの Settings → Secrets and variables → Actions）

### Secrets
| 名前 | 中身 |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | Claude のサブスクリプション（Pro / Max など）のトークン。下の「Claude のトークンの作り方」で作る |
| `NOTE_STORAGE_STATE` | `scripts/note/save_login.py` で作った `note_auth.json` の中身（JSON をそのまま貼る） |

### Variables（任意）
| 名前 | 既定値 | 意味 |
|---|---|---|
| `NOTE_POST_MODE` | `publish` | `publish`=公開、`draft`=下書き保存、`off`=記事を作るだけで投稿しない |
| `NOTE_START_FROM_EPISODE` | `82` | この回番号以降を記事にする |
| `NOTE_CREATOR` | `paji_showgo` | note のアカウント名（二重投稿の確認に使う） |
| `SPOTIFY_SHOW_URL` | なし | 設定すると記事冒頭に Spotify の番組リンクを入れる |

Secrets が未設定のあいだは、記事の生成や投稿をスキップするだけで、ワークフローは失敗扱いになりません。

## Claude のトークンの作り方

API キーは使いません。記事は Claude のサブスクリプションの利用枠の中で書くので、API の従量課金はかかりません。

```
npm install -g @anthropic-ai/claude-code
claude setup-token
```

ブラウザで Claude にログインして許可すると、ターミナルにトークンが表示されます。
それを `CLAUDE_CODE_OAUTH_TOKEN` に登録してください（チャットなどには貼らないでください）。

- トークンの有効期限は1年です。切れたら同じ手順で作り直して登録し直します。
- プランの利用枠を使い切っているときは、その回の記事づくりが失敗し、次の実行でもう一度試します。

## note のログイン状態の作り方

```
pip install playwright
playwright install chromium
python scripts/note/save_login.py
```

開いたブラウザで note にログインし、ターミナルで Enter を押すと `note_auth.json` ができます。
中身を `NOTE_STORAGE_STATE` に登録したら、ファイルは削除してください。
ログインが切れると投稿が失敗し、ログに「ログイン状態が切れています」と出るので、同じ手順で作り直してください。

## 手動で動かすとき

Actions → 「Note Article Publisher」→ Run workflow
- `mode`: `default`（Variables の設定どおり）/ `publish` / `draft` / `generate-only`
- `episode_id`: 特定の回（Voicy の ID）だけを処理したいときに指定

## 記事の末尾

出演者プロフィールなどの共通部分は `scripts/note/footer.md` を編集すると変わります。
