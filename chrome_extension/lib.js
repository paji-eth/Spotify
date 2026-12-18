// 拡張機能とテストで共通に使う、ブラウザに依存しない処理。
// scripts/note/pipeline.py・post_note.py と同じ決まりで動かす。

export const NOTE_NUMBER_RE = /\s*【ポッドキャスト対談#(\d+)】/;

// 記事ファイルの先頭の <!-- note-meta: {...} --> を読む
export function parseArticle(text) {
  const m = text.match(/^<!-- note-meta: (.*?) -->\n/);
  if (!m) return { meta: {}, body: text };
  return { meta: JSON.parse(m[1]), body: text.slice(m[0].length) };
}

// タイトル末尾の【ポッドキャスト対談#NN】を note での通し番号にする
export function withNoteNumber(title, number) {
  const tag = `【ポッドキャスト対談#${number}】`;
  if (NOTE_NUMBER_RE.test(title)) return title.replace(/【ポッドキャスト対談#\d+】/, tag);
  return `${title}${tag}`;
}

// 番号を外したタイトル（同じ記事かどうかを比べるため）
export function baseTitle(title) {
  return (title || "").replace(NOTE_NUMBER_RE, "").trim();
}

function escapeHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function inline(s) {
  let t = escapeHtml(s);
  t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  t = t.replace(/(?<![">])(https?:\/\/[^\s<]+)/g, '<a href="$1">$1</a>');
  return t;
}

// 記事の Markdown を note のエディタに貼る HTML にする
export function markdownToHtml(md) {
  md = md.replace(/^[ \t]*<!--.*-->[ \t]*$/gm, "").replace(/<!--[\s\S]*?-->/g, "");
  const blocks = md.split(/\n\s*\n/).map((b) => b.trim()).filter(Boolean);
  const out = [];
  for (const b of blocks) {
    const h = b.match(/^(#{1,6})\s+(.*)$/);
    if (h && !b.includes("\n")) {
      const tag = h[1].length <= 2 ? "h2" : "h3";
      out.push(`<${tag}>${inline(h[2].trim())}</${tag}>`);
    } else {
      out.push(`<p>${b.split("\n").map((l) => inline(l.trim())).join("<br />\n")}</p>`);
    }
  }
  return out.join("\n");
}

export function plainLength(html) {
  return html.replace(/<[^>]+>/g, "").replace(/&(amp|lt|gt);/g, "x").replace(/\s/g, "").length;
}

// note に公開済みの記事（公開一覧）から、番号を外したタイトルの集合と最大番号を作る
export function summarizeNoteList(items) {
  const bases = new Set();
  let maxNumber = 0;
  for (const it of items) {
    const name = it.name || "";
    const m = name.match(NOTE_NUMBER_RE);
    if (!m) continue;
    bases.add(baseTitle(name));
    maxNumber = Math.max(maxNumber, Number(m[1]));
  }
  return { bases, maxNumber };
}

// 次に公開する1本（pipeline.next_in_queue と同じ順番。note に公開済みのものは飛ばす）
export function queueHead(state, order, noteBases = new Set()) {
  const eps = state.episodes || {};
  const ordered = order.filter((v) => v in eps);
  const rest = Object.keys(eps)
    .filter((v) => !ordered.includes(v))
    .sort((a, b) => (eps[a].number || 0) - (eps[b].number || 0));
  const waiting = [...ordered, ...rest].filter(
    (v) => eps[v].status !== "published" && !noteBases.has(baseTitle(eps[v].note_title))
  );
  if (!waiting.length) return { vid: null, entry: null, left: 0 };
  return { vid: waiting[0], entry: eps[waiting[0]], left: waiting.length };
}

// note での次の通し番号（state.json の最大と note の公開一覧の最大の、大きいほう +1）
export function nextNoteNumber(state, noteMax = 0) {
  const nums = Object.values(state.episodes || {}).map((e) => e.note_number || 0);
  const stateMax = nums.length ? Math.max(...nums) : 0;
  return Math.max(stateMax || 25, noteMax) + 1;
}

// ntfy の合図の本文を読む。"publish:<Voicy ID>" か "test"
export function parseSignal(message) {
  const text = (message || "").trim();
  if (text === "test") return { kind: "test" };
  const m = text.match(/^publish:(\d+)$/);
  if (m) return { kind: "publish", vid: m[1] };
  return { kind: "unknown" };
}
