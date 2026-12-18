// パジしょご note公開（家のMacの普段使いChromeで動く拡張機能）
//
// 1. 30秒ごとに ntfy の「合図用トピック」を見る（設定画面で本人が名前を入れる）
// 2. 「publish:<Voicy ID>」の合図が来たら、その回が今の「次の1本」か確かめる
//    （state.json・queue.json と note の公開一覧。違えば何もしない。同じ回は二度と公開しない）
// 3. note の編集画面を開き、タイトル・本文・ハッシュタグを入れる
//    - 「下書きで止める」設定: 下書き保存して公開設定の画面で止める（公開しない）
//    - 「公開する」設定: 「投稿する」を押して公開し、公開を確かめる
// 4. 結果をスマホ（ntfy の通知用トピック）に知らせる
// 記録（state.json）は GitHub 側の note_record.yml が note の公開一覧を読んで書く。
// この拡張機能は鍵（トークン）を持たない。

import {
  baseTitle,
  markdownToHtml,
  nextNoteNumber,
  parseArticle,
  parseSignal,
  plainLength,
  queueHead,
  summarizeNoteList,
  withNoteNumber,
} from "./lib.js";

const NTFY = "https://ntfy.sh";
const DEFAULTS = {
  enabled: true,
  mode: "draft", // "draft" = 下書きで止める / "publish" = 公開する
  signalTopic: "",
  notifyTopic: "",
  repo: "paji-eth/Spotify",
  creator: "paji_showgo",
};
const MAX_SIGNAL_AGE_SEC = 12 * 3600; // これより古い合図は使わない
const BUSY_TIMEOUT_MS = 10 * 60 * 1000;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function settings() {
  const s = await chrome.storage.local.get(Object.keys(DEFAULTS));
  return { ...DEFAULTS, ...s };
}

async function log(msg) {
  const line = `${new Date().toLocaleString("ja-JP", { timeZone: "Asia/Tokyo" })} ${msg}`;
  console.log(line);
  const { logs = [] } = await chrome.storage.local.get("logs");
  logs.push(line);
  await chrome.storage.local.set({ logs: logs.slice(-50) });
}

async function notify(cfg, title, message, click) {
  if (!cfg.notifyTopic) return;
  const q = new URLSearchParams({ title, priority: "high", tags: "memo" });
  if (click) q.set("click", click);
  try {
    await fetch(`${NTFY}/${encodeURIComponent(cfg.notifyTopic)}?${q}`, { method: "POST", body: message });
  } catch (e) {
    await log(`スマホへの知らせを送れませんでした: ${e}`);
  }
}

async function fetchText(url, init) {
  const r = await fetch(url, { cache: "no-store", ...init });
  if (!r.ok) throw new Error(`${url} を読めませんでした（${r.status}）`);
  return r.text();
}

async function fetchJson(url, init) {
  return JSON.parse(await fetchText(url, init));
}

function raw(cfg, path) {
  return `https://raw.githubusercontent.com/${cfg.repo}/main/${path}?t=${Date.now()}`;
}

// note の公開一覧（新しい順、最大3ページ）
async function noteList(cfg) {
  const items = [];
  for (let page = 1; page <= 3; page++) {
    const j = await fetchJson(
      `https://note.com/api/v2/creators/${cfg.creator}/contents?kind=note&page=${page}`,
      { credentials: "omit" }
    );
    items.push(...(j.data?.contents || []));
    if (j.data?.isLastPage) break;
  }
  return items;
}

// ---------------------------------------------------------------- 合図を見る

async function poll() {
  const cfg = await settings();
  if (!cfg.enabled || !cfg.signalTopic) return;
  let { since } = await chrome.storage.local.get("since");
  if (!since) {
    since = String(Math.floor(Date.now() / 1000));
    await chrome.storage.local.set({ since });
  }
  let text;
  try {
    text = await fetchText(
      `${NTFY}/${encodeURIComponent(cfg.signalTopic)}/json?poll=1&since=${encodeURIComponent(since)}`
    );
  } catch (e) {
    await chrome.storage.local.set({ lastPoll: `${new Date().toISOString()} 失敗: ${e.message}` });
    return;
  }
  await chrome.storage.local.set({ lastPoll: new Date().toISOString() });
  const messages = text
    .split("\n")
    .filter((l) => l.trim())
    .map((l) => JSON.parse(l))
    .filter((m) => m.event === "message");
  for (const m of messages) {
    await chrome.storage.local.set({ since: m.id });
    if (Date.now() / 1000 - m.time > MAX_SIGNAL_AGE_SEC) continue;
    const sig = parseSignal(m.message);
    if (sig.kind === "test") {
      await log("テストの合図を受け取りました");
      await notify(cfg, "Macの拡張機能が合図を受け取りました", `テストの合図を受け取りました（今の設定: ${cfg.mode === "publish" ? "公開する" : "下書きで止める"}）。`);
    } else if (sig.kind === "publish") {
      await handlePublish(cfg, sig.vid);
    } else {
      await log(`読めない合図を無視しました`);
    }
  }
}

// ---------------------------------------------------------------- 公開する

async function handlePublish(cfg, vid) {
  const { busy } = await chrome.storage.local.get("busy");
  if (busy && Date.now() - busy < BUSY_TIMEOUT_MS) {
    await log(`別の公開の途中なので、#${vid} の合図は使いませんでした`);
    return;
  }
  await chrome.storage.local.set({ busy: Date.now() });
  let stage = "準備";
  try {
    const { doneVids = [] } = await chrome.storage.local.get("doneVids");
    if (doneVids.includes(vid)) {
      await log(`Voicy ID ${vid} は公開済みなので何もしません`);
      await notify(cfg, "公開しませんでした", "この回はもう公開済みです。");
      return;
    }

    stage = "次の1本の確認";
    const state = await fetchJson(raw(cfg, "note_articles/state.json"));
    const queue = await fetchJson(raw(cfg, "note_articles/queue.json"));
    const items = await noteList(cfg);
    const { bases, maxNumber } = summarizeNoteList(items);
    const head = queueHead(state, queue.order || [], bases);
    const asked = state.episodes?.[vid];
    if (asked && (asked.status === "published" || bases.has(baseTitle(asked.note_title)))) {
      await chrome.storage.local.set({ doneVids: [...doneVids, vid] });
      await log(`Voicy ID ${vid} はもうnoteに公開されているので何もしません`);
      await notify(cfg, "公開しませんでした", "この回はもうnoteに公開されています。");
      return;
    }
    if (head.vid !== vid) {
      await log(`合図の回（${vid}）は今の次の1本（${head.vid}）ではないので公開しませんでした`);
      await notify(cfg, "公開しませんでした", "押されたボタンの回は、今の「次の1本」ではありません。今日の通知を確かめてください。");
      return;
    }
    const entry = head.entry;

    stage = "記事の読み込み";
    const { meta, body } = parseArticle(await fetchText(raw(cfg, entry.file)));
    const number = nextNoteNumber(state, maxNumber);
    const title = withNoteNumber(entry.note_title || meta.title, number);
    const tags = meta.tags || entry.tags || [];
    const html = markdownToHtml(body);
    await log(`${cfg.mode === "publish" ? "公開" : "下書き"}を始めます: note #${number} ${title}`);

    stage = "noteの編集画面";
    const tab = await chrome.tabs.create({ url: "https://note.com/notes/new", active: true });
    const key = await waitForEditor(tab.id);

    stage = "タイトル・本文・ハッシュタグの入力";
    const filled = await run(tab.id, pageFill, [title, html, plainLength(html), tags]);
    if (!filled?.ok) throw new Error(filled?.error || "入力の結果が返りませんでした");
    await log(`入力しました（本文 ${filled.got}/${filled.expected} 字、ハッシュタグ ${filled.tags.length} 個）`);

    if (cfg.mode !== "publish") {
      await log("下書きで止めました（公開していません）");
      await notify(
        cfg,
        `下書きで止めました（note #${number}）`,
        `${title}\n\n公開はしていません。Macの画面か、noteの下書き一覧で中身を確かめてください。`,
        `https://editor.note.com/notes/${key}/edit/`
      );
      return;
    }

    stage = "投稿";
    const clicked = await run(tab.id, pageSubmit, []);
    if (!clicked?.ok) throw new Error(clicked?.error || "「投稿する」を押せませんでした");
    const url = await waitPublished(cfg, key);
    await chrome.storage.local.set({ doneVids: [...doneVids, vid] });
    await log(`公開しました: ${url}`);
    await notify(cfg, `noteに公開しました（#${number}）`, `${title}\n${url}`, url);
    try {
      await chrome.tabs.remove(tab.id);
    } catch (_) {
      // タブがもう閉じていてもよい
    }
  } catch (e) {
    await log(`止まりました（${stage}）: ${e.message}`);
    await notify(cfg, "note公開が止まりました", `${stage}で止まりました: ${e.message}\nnoteの画面はMacに開いたままです。チャットで「公開して」と送れば、私が続きをします。`);
  } finally {
    await chrome.storage.local.remove("busy");
  }
}

async function waitForEditor(tabId) {
  const end = Date.now() + 60_000;
  while (Date.now() < end) {
    const t = await chrome.tabs.get(tabId);
    const url = t.url || t.pendingUrl || "";
    if (/note\.com\/login/.test(url)) throw new Error("noteのログインが切れています。Chromeでnoteにログインしてください");
    const m = url.match(/^https:\/\/editor\.note\.com\/notes\/(n[0-9a-z]+)\/edit\/?/);
    if (m && t.status === "complete") return m[1];
    await sleep(500);
  }
  throw new Error("noteの編集画面が開きませんでした");
}

async function run(tabId, func, args) {
  const [res] = await chrome.scripting.executeScript({ target: { tabId }, world: "MAIN", func, args });
  return res?.result;
}

async function waitPublished(cfg, key) {
  const end = Date.now() + 90_000;
  while (Date.now() < end) {
    await sleep(3000);
    try {
      const j = await fetchJson(`https://note.com/api/v3/notes/${key}`, { credentials: "omit" });
      if (j.data?.status === "published") return j.data.noteUrl || `https://note.com/${cfg.creator}/n/${key}`;
    } catch (_) {
      // 公開前は読めないことがある
    }
  }
  throw new Error("「投稿する」を押しましたが、公開を確かめられませんでした");
}

// ---------------------------------------------------------------- ページの中で動かす処理
// （executeScript で note のページに渡すので、外の変数は使わない）

async function pageFill(title, html, expected, tags) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const waitFor = async (fn, ms) => {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      const v = fn();
      if (v) return v;
      await sleep(300);
    }
    return null;
  };
  const button = (text) => [...document.querySelectorAll("button")].find((b) => b.offsetParent && b.innerText.trim() === text);
  try {
    const ta = await waitFor(() => document.querySelector('textarea[placeholder*="記事タイトル"]'), 30_000);
    if (!ta) return { ok: false, error: "タイトル欄が見つかりません" };
    const editor = await waitFor(() => document.querySelector('.ProseMirror[contenteditable="true"]'), 30_000);
    if (!editor) return { ok: false, error: "本文欄が見つかりません" };
    if (ta.value.trim() || editor.innerText.trim()) return { ok: false, error: "新しい記事の画面ではありませんでした" };

    const setText = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
    ta.focus();
    setText.call(ta, title);
    ta.dispatchEvent(new Event("input", { bubbles: true }));
    await sleep(500);
    if (ta.value !== title) return { ok: false, error: "タイトルを入れられませんでした" };

    editor.focus();
    const dt = new DataTransfer();
    dt.setData("text/html", html);
    dt.setData("text/plain", html.replace(/<[^>]+>/g, ""));
    editor.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
    await sleep(3000);
    const got = editor.innerText.replace(/\s/g, "").length;
    if (got < expected * 0.95) return { ok: false, error: `本文が入りきりませんでした（${got}/${expected}字）` };

    const save = button("下書き保存");
    if (!save) return { ok: false, error: "「下書き保存」が見つかりません" };
    save.click();
    await waitFor(() => /下書きを保存しました/.test(document.body.innerText), 10_000);

    const next = button("公開に進む");
    if (!next) return { ok: false, error: "「公開に進む」が見つかりません" };
    next.click();
    const input = await waitFor(
      () => /\/publish\/?$/.test(location.pathname) && document.querySelector('input[placeholder*="ハッシュタグ"]'),
      20_000
    );
    if (!input) return { ok: false, error: "公開設定の画面が開きませんでした" };

    const setInput = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    const added = [];
    for (const tag of tags) {
      input.focus();
      setInput.call(input, tag);
      input.dispatchEvent(new Event("input", { bubbles: true }));
      await sleep(400);
      for (const type of ["keydown", "keypress", "keyup"]) {
        input.dispatchEvent(new KeyboardEvent(type, { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true }));
      }
      await sleep(700);
      added.push(tag);
    }
    // 入れたハッシュタグは入力欄と同じ枠に並ぶ（その外側はおすすめのタグなので見ない）
    const box = input.parentElement?.innerText || "";
    const missing = tags.filter((t) => !box.toLowerCase().includes(`#${t}`.toLowerCase()));
    if (missing.length) return { ok: false, error: `ハッシュタグを入れられませんでした: ${missing.join(", ")}` };
    return { ok: true, got, expected, tags: added };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

async function pageSubmit() {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  if (!/\/publish\/?$/.test(location.pathname)) return { ok: false, error: "公開設定の画面ではありません" };
  const b = [...document.querySelectorAll("button")].find((x) => x.offsetParent && x.innerText.trim() === "投稿する");
  if (!b) return { ok: false, error: "「投稿する」が見つかりません" };
  b.click();
  await sleep(2000);
  return { ok: true };
}

// ---------------------------------------------------------------- 起動

async function ensureAlarm() {
  const a = await chrome.alarms.get("poll");
  if (!a) await chrome.alarms.create("poll", { periodInMinutes: 0.5 });
}

chrome.runtime.onInstalled.addListener(ensureAlarm);
chrome.runtime.onStartup.addListener(ensureAlarm);
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === "poll") poll();
});
chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg === "poll-now") poll().then(() => reply(true));
  return true;
});
ensureAlarm();
