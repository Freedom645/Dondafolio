// /recent/ — 直近のプレイ履歴 10 件
//
// 接続時に recent.request(limit=10) で初期一覧を取り、以後は
// result.recorded を受けるたび先頭に足して 10 件に切り詰める。
// result.recorded と recent.response のエントリは同じキーで読める
// （music / score / crown / new_best / time_iso）。
//
// **王冠はこのプレイのもの**（e.crown）。自己ベストの王冠ではない。
(function () {
  "use strict";

  const tbody = document.querySelector('[data-df="recent-list"]');
  const COLUMNS = 5;
  const LIMIT = 10;
  let entries = [];

  function render() {
    if (entries.length === 0) {
      Dondafolio.emptyRow(tbody, COLUMNS, "記録がありません");
      return;
    }
    tbody.textContent = "";
    entries.forEach(function (e) {
      const m = e.music;
      const tr = document.createElement("tr");
      tr.setAttribute("data-df", "recent-row");
      tr.dataset.dfNewBest = e.new_best ? "true" : "false";
      Dondafolio.cell(tr, "date").textContent = Dondafolio.shortDate(e.time_iso || e.time);
      Dondafolio.cell(tr, "title").textContent = m ? (m.title || "—") : "—";
      Dondafolio.courseCell(Dondafolio.cell(tr, "course"), m);
      Dondafolio.scoreCell(Dondafolio.cell(tr, "score", "df-num"), e);
      Dondafolio.crownCell(Dondafolio.cell(tr, "crown"), e.crown);
      tbody.appendChild(tr);
    });
  }

  Dondafolio.connect({
    onOpen: function (conn) {
      conn.send("recent.request", { request_id: "df-recent-init", limit: LIMIT });
    },
    onMessage: function (msg) {
      const p = msg.payload || {};
      if (msg.type === "recent.response") {
        entries = (p.entries || []).slice(0, LIMIT);
        render();
      } else if (msg.type === "result.recorded") {
        // 接続直後のスナップショットにも最後のリザルトが入っている。
        // recent.response と重ならないよう、同じ stamp は足さない
        if (entries.some(function (e) { return e.stamp && e.stamp === p.stamp; })) return;
        entries.unshift(p);
        entries = entries.slice(0, LIMIT);
        render();
      } else if (msg.type === "error") {
        Dondafolio.emptyRow(tbody, COLUMNS, p.message || "読み込めませんでした");
      }
    },
  });
})();
