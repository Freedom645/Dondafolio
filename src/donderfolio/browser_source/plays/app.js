// /plays/ — プレイ履歴（スマホ向け）
//
// アプリの「プレイ履歴」のタブに当たるもの。新しい順に 50 件ずつ読み、「もっと見る」で続きを読む。
// 画像のある行（has_shot）を押すと、リザルトの画像を大きく出す。
//
// 続きは「この番号より前」で頼む。読んでいる間に新しい結果が増えても、行が重なったり抜けたりしない。
(function () {
  "use strict";

  const tbody = document.querySelector('[data-df="plays-list"]');
  const moreBtn = document.querySelector('[data-df="more"]');
  const LIMIT = 50;
  const TOP = "df-plays-top";
  const MORE = "df-plays-more-";

  let conn = null;
  let entries = [];
  let hasMore = false;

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

  function render() {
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
      if (e.has_shot) Donderfolio.shotRow(tr, time, e.id);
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
    render();
  }

  moreBtn.addEventListener("click", function () {
    if (conn && entries.length) {
      conn.send("recent.request", { request_id: MORE + lastId(), limit: LIMIT, before: lastId() });
    }
  });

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
