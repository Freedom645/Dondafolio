// /plays/ — プレイ履歴（スマホ向け）
//
// アプリの「プレイ履歴」のタブに当たるもの。新しい順に 50 件ずつ読み、「もっと見る」で続きを読む。
// 画像のある行（has_shot）を押すと、リザルトの画像を大きく出す。
// 「画像を選ぶ」を押すと、行を押して画像を選べる。選んだ画像は、サーバが 1 枚にまとめる（/shots/merged.jpg）。
//
// 続きは「この番号より前」で頼む。読んでいる間に新しい結果が増えても、行が重なったり抜けたりしない。
(function () {
  "use strict";

  const tbody = document.querySelector('[data-df="plays-list"]');
  const moreBtn = document.querySelector('[data-df="more"]');
  const chooseBtn = document.querySelector('[data-df="choose"]');
  const bar = document.querySelector('[data-df="merge-bar"]');
  const count = document.querySelector('[data-df="count"]');
  const layout = document.querySelector('[data-df="layout"]');
  const mergeBtn = document.querySelector('[data-df="merge"]');
  const cancelBtn = document.querySelector('[data-df="cancel"]');
  const LIMIT = 50;
  const MOST = 12;  // adapters/shot_sheet.py の MOST と同じ
  const LAYOUT_KEY = "df-plays-layout";  // 選んだ形を、ブラウザに覚えておく名前
  const TOP = "df-plays-top";
  const MORE = "df-plays-more-";

  let conn = null;
  let entries = [];
  let hasMore = false;
  let choosing = false;
  const chosen = new Map();  // 選んだ番号 -> その行。読み足しても残す
  let checks = new Map();    // いま出ているチェック。番号 -> input

  // 今年でなければ、年も出す
  function when(iso) {
    const year = (iso || "").slice(0, 4);
    const text = Donderfolio.shortTime(iso);
    return year && year !== String(new Date().getFullYear()) ? year + "/" + text : text;
  }

  function lastId() { return entries[entries.length - 1].id; }

  function askTop() {
    if (conn) conn.send("recent.request", { request_id: TOP, limit: LIMIT });
  }

  function showChoice() {
    chooseBtn.hidden = choosing || !entries.some(function (e) { return e.has_shot; });
    bar.hidden = !choosing;
    count.textContent = chosen.size + " / " + MOST + " 枚";
    mergeBtn.disabled = !chosen.size;
    checks.forEach(function (check, id) {
      check.checked = chosen.has(id);
      check.disabled = !check.checked && chosen.size >= MOST;
    });
  }

  function checkRow(tr, place, e) {
    const check = document.createElement("input");
    check.type = "checkbox";
    check.className = "df-check";
    check.setAttribute("aria-label", "この画像を選ぶ");
    place.insertBefore(check, place.firstChild);
    checks.set(e.id, check);
    tr.classList.add("df-has-shot");
    tr.addEventListener("click", function () {
      if (chosen.has(e.id)) chosen.delete(e.id);
      else if (chosen.size < MOST) chosen.set(e.id, e);
      showChoice();
    });
  }

  function choose(on) {
    choosing = on;
    chosen.clear();
    render();
  }

  function merge() {
    const ids = Array.from(chosen.keys()).sort(function (a, b) { return a - b; });
    const days = Array.from(chosen.values(), function (e) { return e.business_date; }).filter(Boolean).sort();
    const link = document.createElement("a");
    link.className = "df-more";
    link.setAttribute("data-df", "tweet");
    link.textContent = "ツイート文を作る";
    link.target = "_blank";  // 画像と、選んだものを残す
    link.rel = "noopener";
    link.href = "../tweet/" + (days.length ? "?from=" + days[0] + "&to=" + days[days.length - 1] : "");
    Donderfolio.openImage("/shots/merged.jpg?ids=" + ids.join(",") + "&layout=" + layout.value, {
      loading: "作っています…",
      note: "長押しで保存し、投稿画面で画像を付けてください",
      failed: "画像を作れません。選んだ画像が PC に残っているか確かめてください",
    }, link).classList.add("df-merged");
  }

  function render() {
    checks = new Map();
    showRows();
    showChoice();
  }

  function showRows() {
    moreBtn.hidden = !hasMore;
    if (!entries.length) {
      Donderfolio.emptyRow(tbody, Donderfolio.PLAY_COLUMNS, "記録がありません");
      return;
    }
    tbody.textContent = "";
    entries.forEach(function (e) {
      const tr = Donderfolio.playRow(e, "plays-row");
      const time = document.createElement("span");
      time.className = "df-history-time";
      time.setAttribute("data-df", "time");
      time.textContent = when(e.time_iso);
      tr.lastChild.appendChild(time);
      if (choosing) {
        if (e.has_shot) checkRow(tr, time, e);
      } else if (e.has_shot) Donderfolio.shotRow(tr, time, e.id);
      tbody.appendChild(tr);
    });
  }

  function apply(p) {
    const got = p.entries || [];
    const full = got.length === LIMIT;
    if (p.request_id === TOP) {
      // 前に読んだ続きを残す。間が空いたときは、抜けた行が分からなくなるので残さない
      const joined = got.length && entries.length && entries[0].id >= got[got.length - 1].id;
      const older = joined ? entries.filter(function (e) { return e.id < got[got.length - 1].id; }) : [];
      if (!older.length) hasMore = full;
      entries = got.concat(older);
    } else if (entries.length && p.request_id === MORE + lastId()) {
      hasMore = full;
      entries = entries.concat(got);
    } else {
      return;   // 古い応答
    }
    // 画像が消えたか、保存先が変わって別のプレイになったものは、選んだままにしない
    got.forEach(function (e) {
      if (chosen.has(e.id) && (!e.has_shot || chosen.get(e.id).stamp !== e.stamp)) chosen.delete(e.id);
    });
    render();
  }

  moreBtn.addEventListener("click", function () {
    if (conn && entries.length) {
      conn.send("recent.request", { request_id: MORE + lastId(), limit: LIMIT, before: lastId() });
    }
  });

  try {
    if (localStorage.getItem(LAYOUT_KEY) === "full") layout.value = "full";
  } catch (e) { /* 覚えておけないブラウザでは、いつも「結果だけ」から始める */ }
  layout.addEventListener("change", function () {
    try { localStorage.setItem(LAYOUT_KEY, layout.value); } catch (e) { /* 同上 */ }
  });
  chooseBtn.addEventListener("click", function () { choose(true); });
  cancelBtn.addEventListener("click", function () { choose(false); });
  mergeBtn.addEventListener("click", merge);

  Donderfolio.connect({
    onOpen: function (c) {
      conn = c;
      entries = [];   // 保存先が変わっていることがある
      askTop();
    },
    onMessage: function (msg) {
      const p = msg.payload || {};
      if (msg.type === "recent.response") {
        apply(p);
      } else if (msg.type === "result.recorded") {
        askTop();     // 届いた結果には番号が無いので、読み直す
      } else if (msg.type === "error") {
        Donderfolio.emptyRow(tbody, Donderfolio.PLAY_COLUMNS, p.message || "読み込めませんでした");
        moreBtn.hidden = true;
      }
    },
  });
})();
