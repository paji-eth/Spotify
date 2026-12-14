#!/usr/bin/env python3
"""noteのログイン状態を保存する（自分のパソコンで1回だけ実行する）。

使い方:
  pip install playwright
  playwright install chromium
  python scripts/note/save_login.py            （GitHub 用）
  python scripts/note/save_login.py 保存先.json （Mac からの自動投稿用。install_mac.sh が使う）

ブラウザが開くので、noteにふつうにログインしてください。
ログインできたらターミナルに戻って Enter を押すと、note_auth.json ができます。
このファイルの中身を GitHub の Secrets に NOTE_STORAGE_STATE として登録し、
登録が終わったらファイルは削除してください（パスワードと同じくらい大事な情報です）。
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("note_auth.json")

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    context = browser.new_context(locale="ja-JP")
    page = context.new_page()
    page.goto("https://note.com/login")
    input("noteにログインできたら、ここで Enter を押してください: ")
    context.storage_state(path=str(OUT))
    browser.close()

if len(sys.argv) > 1:
    print(f"{OUT} を保存しました。Mac からの自動投稿で使うので、このファイルは消さないでください。")
else:
    print(f"{OUT} を保存しました。中身を GitHub の Secrets（NOTE_STORAGE_STATE）に登録したら、このファイルは削除してください。")
