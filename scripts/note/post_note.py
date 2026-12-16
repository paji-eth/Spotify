#!/usr/bin/env python3
"""Playwright で note のエディタを操作し、記事を公開（または下書き保存）する。

note には個人向けの公式投稿APIがないため、ブラウザ操作で投稿する。
ログインは、事前に保存したログイン状態（Playwright の storage state）を使う。
パスワードはどこにも保存しない。作り方は scripts/note/save_login.py を参照。
"""

import base64
import json
import os
import re
import tempfile
from pathlib import Path

# 新しい記事のエディタを開くURL。上から順に試す。
EDITOR_NEW_URLS = ["https://note.com/notes/new", "https://editor.note.com/new"]
TITLE_SELECTOR = 'textarea[placeholder*="タイトル"], input[placeholder*="タイトル"]'


class NoteLoginExpired(RuntimeError):
    pass


def _storage_file(storage_state):
    """JSON そのまま、または base64 のどちらで渡されても受け付ける。"""
    text = storage_state.strip()
    if not text.startswith("{"):
        text = base64.b64decode(text).decode("utf-8")
    json.loads(text)  # 形式チェック
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def _strip_comments(md_text):
    """HTML コメント（メモ）を本文から外す。

    footer.md のメモのように、コメントの中に「<!--」「-->」という文字そのものが
    書かれていても、メモの一部が本文に残らないよう、1行まるごとのコメントは行ごと消す。
    """
    md_text = re.sub(r"^[ \t]*<!--.*-->[ \t]*$", "", md_text, flags=re.M)
    return re.sub(r"<!--.*?-->", "", md_text, flags=re.S)


def markdown_to_html(md_text):
    import markdown

    md_text = _strip_comments(md_text)
    # 段落の中の改行（プロフィールの名前と紹介文の間など）は note でも改行にする
    html = markdown.markdown(md_text, extensions=["extra", "sane_lists", "nl2br"])
    # note の見出しは大見出し(h2)と小見出し(h3)だけ
    html = re.sub(r"<(/?)h1>", r"<\1h2>", html)
    html = re.sub(r"<(/?)h[4-6]>", r"<\1h3>", html)
    # 本文中の素のURLをリンクにする
    html = re.sub(
        r'(?<![">])(https?://[^\s<]+)', r'<a href="\1">\1</a>', html
    )
    return html


def _plain_blocks(md_text):
    md_text = _strip_comments(md_text)
    return [b.strip() for b in re.split(r"\n\s*\n", md_text) if b.strip()]


PASTE_JS = """
([html, text]) => {
  const el = document.querySelector('.ProseMirror[contenteditable="true"]');
  if (!el) return false;
  el.focus();
  const dt = new DataTransfer();
  dt.setData('text/html', html);
  dt.setData('text/plain', text);
  el.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
  return true;
}
"""


def _shot(page, artifacts_dir, name):
    if not artifacts_dir:
        return
    try:
        Path(artifacts_dir).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(artifacts_dir) / f"{name}.png"), full_page=True)
    except Exception:  # noqa: BLE001
        pass


def _describe(page):
    """失敗したときに、どの画面にいたかをログに出す（本文の先頭だけ）。"""
    try:
        text = page.locator("body").inner_text(timeout=5000)
    except Exception:  # noqa: BLE001
        text = ""
    text = re.sub(r"\s+", " ", text)[:300]
    try:
        title = page.title()
    except Exception:  # noqa: BLE001
        title = ""
    return f"URL={page.url} / ページ名={title!r} / 画面の文字={text!r}"


API_HEADERS = {
    "Origin": "https://editor.note.com",
    "Referer": "https://editor.note.com/",
    "X-Requested-With": "XMLHttpRequest",
}


def _short(text, n=160):
    return re.sub(r"\s+", " ", text or "")[:n]


def _api_probe(page):
    """note のAPIに届くかを調べてログに出す（個人情報は出さない）。"""
    req = page.context.request
    try:
        r = req.get("https://note.com/api/v2/current_user", headers=API_HEADERS, timeout=30_000)
        ok = False
        try:
            ok = bool((r.json() or {}).get("data"))
        except Exception:  # noqa: BLE001
            pass
        print(f"確認: ログイン中のユーザー情報 → {r.status}（ログイン{'できている' if ok else 'が確認できない'}）", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"確認: ユーザー情報の取得に失敗 {e}", flush=True)
    try:
        r = req.fetch(
            "https://note.com/api/v1/text_notes",
            method="OPTIONS",
            headers={
                "Origin": "https://editor.note.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-requested-with",
            },
            timeout=30_000,
        )
        extra = "" if r.ok else f" / 中身={_short(r.text())!r}"
        print(f"確認: 記事作成APIの事前確認 → {r.status} server={r.headers.get('server')}{extra}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"確認: 記事作成APIの事前確認に失敗 {e}", flush=True)


def _create_note_via_api(page):
    """ブラウザからの記事作成が通らないときに、同じログイン状態で直接記事の枠を作る。"""
    req = page.context.request
    r = req.post(
        "https://note.com/api/v1/text_notes",
        data={"template_key": None},
        headers=API_HEADERS,
        timeout=30_000,
    )
    if not r.ok:
        raise RuntimeError(f"記事の枠を作れませんでした: {r.status} {_short(r.text())!r}")
    data = (r.json() or {}).get("data") or {}
    key = data.get("key")
    if not key:
        raise RuntimeError("記事の枠を作れましたが、記事の番号が返ってきませんでした")
    print(f"記事の枠を作りました: {key}", flush=True)
    return key


def _wait_title(page, artifacts_dir, label, timeout):
    title_box = page.locator(TITLE_SELECTOR).first
    try:
        title_box.wait_for(timeout=timeout)
        print(f"エディタを開きました: {page.url}", flush=True)
        return title_box
    except Exception:  # noqa: BLE001
        print(f"{label} でタイトル欄が見つかりませんでした。{_describe(page)}", flush=True)
        _shot(page, artifacts_dir, f"00_open_failed_{label}")
        if "login" in page.url:
            raise NoteLoginExpired(f"ログイン画面に移動しました: {page.url}")
        return None


def _goto(page, url):
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    try:
        page.wait_for_load_state("networkidle", timeout=20_000)
    except Exception:  # noqa: BLE001
        pass
    if "login" in page.url:
        raise NoteLoginExpired(f"ログイン画面に移動しました: {page.url}")


def _open_editor(page, artifacts_dir):
    _api_probe(page)
    # 1) 普段どおり新規作成の画面を開く
    _goto(page, EDITOR_NEW_URLS[0])
    box = _wait_title(page, artifacts_dir, "new", 30_000)
    if box:
        return box
    # 2) 記事の枠を直接作ってから、その記事の編集画面を開く
    key = _create_note_via_api(page)
    _goto(page, f"https://editor.note.com/notes/{key}/edit/")
    box = _wait_title(page, artifacts_dir, "edit", 45_000)
    if box:
        return box
    raise RuntimeError("noteのエディタを開けませんでした")

def _fill_body(page, markdown_body):
    editor = page.locator('.ProseMirror[contenteditable="true"]').first
    editor.wait_for(timeout=60_000)
    editor.click()
    html = markdown_to_html(markdown_body)
    expected = len(re.sub(r"\s", "", re.sub(r"<[^>]+>", "", html)))

    page.evaluate(PASTE_JS, [html, markdown_body])
    page.wait_for_timeout(3000)
    got = len(re.sub(r"\s", "", editor.inner_text()))
    if got >= expected * 0.8:
        return
    print(f"貼り付けで本文が入りきりませんでした（{got}/{expected}字）。1段落ずつ入力します。", flush=True)

    # 予備の方法: Markdown の見出し記法をエディタに打ち込んで変換させる
    editor.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    for block in _plain_blocks(markdown_body):
        m = re.match(r"^(#{1,6})\s+(.*)$", block)
        if m:
            level = "## " if len(m.group(1)) <= 2 else "### "
            page.keyboard.type(level)
            page.keyboard.insert_text(m.group(2))
        else:
            page.keyboard.insert_text(block.replace("\n", " "))
        page.keyboard.press("Enter")
    page.wait_for_timeout(2000)
    got = len(re.sub(r"\s", "", editor.inner_text()))
    if got < expected * 0.8:
        raise RuntimeError(f"本文を入力できませんでした（{got}/{expected}字）")


def _click_button(page, names, timeout=30_000):
    last = None
    for name in names:
        btn = page.get_by_role("button", name=name)
        try:
            btn.first.wait_for(state="visible", timeout=timeout)
            btn.first.click()
            return name
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"ボタンが見つかりません: {names} ({last})")


def _add_tags(page, tags):
    if not tags:
        return
    try:
        box = page.locator('input[placeholder*="ハッシュタグ"]').first
        box.wait_for(timeout=15_000)
        for tag in tags:
            box.click()
            box.fill(tag)
            page.keyboard.press("Enter")
            page.wait_for_timeout(500)
    except Exception as e:  # noqa: BLE001
        print(f"警告: ハッシュタグを入れられませんでした（投稿は続けます）: {e}", flush=True)


def post_article(storage_state, title, markdown_body, tags, publish, creator, artifacts_dir=None):
    from playwright.sync_api import sync_playwright

    state_file = _storage_file(storage_state)
    try:
        with sync_playwright() as p:
            # 軽量版（headless shell）ではエディタが表示されなかったため、通常の Chromium を使う
            try:
                browser = p.chromium.launch(headless=True, channel="chromium")
            except Exception as e:  # noqa: BLE001
                print(f"通常の Chromium を起動できず、軽量版で続けます: {e}", flush=True)
                browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                storage_state=state_file,
                locale="ja-JP",
                timezone_id="Asia/Tokyo",
                viewport={"width": 1280, "height": 900},
            )
            page = context.new_page()
            problems = []
            page.on("pageerror", lambda e: problems.append(f"ページのエラー: {e}"))
            page.on(
                "console",
                lambda m: problems.append(f"console {m.type}: {m.text[:200]}") if m.type == "error" else None,
            )
            page.on(
                "requestfailed",
                lambda r: problems.append(f"読み込み失敗: {r.url[:120]} {r.failure}"),
            )
            try:
                title_box = _open_editor(page, artifacts_dir)
                title_box.click()
                title_box.fill(title)

                _fill_body(page, markdown_body)
                page.wait_for_timeout(3000)
                _shot(page, artifacts_dir, "01_editor")

                if not publish:
                    _click_button(page, ["一時保存", "下書き保存"])
                    page.wait_for_timeout(5000)
                    _shot(page, artifacts_dir, "02_draft_saved")
                    return page.url

                _click_button(page, ["公開に進む", "公開設定"])
                page.wait_for_timeout(3000)
                _add_tags(page, tags)
                _shot(page, artifacts_dir, "02_publish_settings")
                _click_button(page, ["投稿する", "更新する"])

                pattern = re.compile(rf"https://note\.com/{re.escape(creator)}/n/n[0-9a-z]+")
                for _ in range(30):
                    page.wait_for_timeout(2000)
                    if pattern.match(page.url):
                        break
                    m = pattern.search(page.content())
                    if m:
                        break
                _shot(page, artifacts_dir, "03_published")
                if pattern.match(page.url):
                    return pattern.match(page.url).group(0)
                m = pattern.search(page.content())
                if m:
                    return m.group(0)
                raise RuntimeError(f"公開後のページを確認できませんでした（現在のURL: {page.url}）")
            except Exception:
                _shot(page, artifacts_dir, "99_error")
                for line in problems[:15]:
                    print(line, flush=True)
                raise
            finally:
                context.close()
                browser.close()
    finally:
        os.unlink(state_file)
