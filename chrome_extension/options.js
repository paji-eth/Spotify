const FIELDS = ["signalTopic", "notifyTopic", "repo", "creator"];
const DEFAULTS = { enabled: true, mode: "draft", signalTopic: "", notifyTopic: "", repo: "paji-eth/Spotify", creator: "paji_showgo" };

async function load() {
  const s = { ...DEFAULTS, ...(await chrome.storage.local.get([...Object.keys(DEFAULTS), "logs", "lastPoll"])) };
  for (const f of FIELDS) document.getElementById(f).value = s[f] || "";
  document.getElementById("enabled").checked = !!s.enabled;
  for (const r of document.querySelectorAll('input[name=mode]')) r.checked = r.value === s.mode;
  document.getElementById("lastPoll").textContent = s.lastPoll || "-";
  document.getElementById("logs").textContent = (s.logs || []).slice().reverse().join("\n");
}

document.getElementById("save").addEventListener("click", async () => {
  const before = await chrome.storage.local.get("signalTopic");
  const next = {};
  for (const f of FIELDS) next[f] = document.getElementById(f).value.trim();
  next.enabled = document.getElementById("enabled").checked;
  next.mode = document.querySelector('input[name=mode]:checked')?.value || "draft";
  await chrome.storage.local.set(next);
  // 合図用トピックを変えたら、それより前の合図は使わない
  if (before.signalTopic !== next.signalTopic) await chrome.storage.local.remove("since");
  document.getElementById("status").textContent = `保存しました（${next.mode === "publish" ? "公開する" : "下書きで止める"}）`;
  load();
});

document.getElementById("pollNow").addEventListener("click", async () => {
  document.getElementById("status").textContent = "確かめています…";
  await chrome.runtime.sendMessage("poll-now");
  document.getElementById("status").textContent = "確かめました";
  load();
});

document.getElementById("testNotify").addEventListener("click", async () => {
  const s = await chrome.storage.local.get(["signalTopic", "notifyTopic"]);
  const status = document.getElementById("status");
  if (!s.signalTopic || !s.notifyTopic) {
    status.textContent = "先に2つのトピック名を入れて保存してください";
    return;
  }
  const q = new URLSearchParams({
    title: "合図のテスト",
    priority: "high",
    tags: "memo",
    actions: `http, 合図のテスト, https://ntfy.sh/${s.signalTopic}, method=POST, body=test, clear=true`,
  });
  const r = await fetch(`https://ntfy.sh/${encodeURIComponent(s.notifyTopic)}?${q}`, {
    method: "POST",
    body: "「合図のテスト」ボタンを押してください。Macの拡張機能が受け取ると、もう1通届きます（noteには何もしません）。",
  });
  status.textContent = r.ok ? "スマホにテスト通知を送りました" : `送れませんでした（${r.status}）`;
});

chrome.storage.onChanged.addListener(load);
load();
