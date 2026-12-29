// /today/ — 本日の成果
//
// その日のリザルトの表と、レシート風の集計（プレイ数・伸びた点数…）を 1 枚に。
//
//   ?filter=all       その日のリザルト全部（既定）
//   ?filter=updated   自己ベストか王冠を更新したものだけ
//   ?rows=30          出す行数（既定 30）
//   ?date=2026-12-04  別の日を見る（既定は現在のプレイ日）
//
// 集計は day.response を受け取るだけ（数え方は Python 側の domain/summary.py）。
// **サーバは押し出さない**ので、result.recorded を受けたら投げ直す。
(function () {
  "use strict";

  const tbody = document.querySelector('[data-df="today-list"]');
  const tiles = document.querySelector('[data-df="tiles"]');
  const COLUMNS = Donderfolio.PLAY_COLUMNS;

  const filter = Donderfolio.query("filter", "all");
  const rows = Donderfolio.intQuery("rows", 30);
  const date = Donderfolio.query("date", null);
  const updatedOnly = filter === "updated";

  Donderfolio.text('[data-df="filter-label"]', updatedOnly ? "更新したものだけ" : "");

  function ask(conn) {
    // 日別グラフは使わないので days は 1 で足りる（応答を小さくする）
    const req = { days: 1 };
    if (date) req.date = date;
    Donderfolio.askDay(conn, req);
  }

  function renderTiles(s, gain) {
    tiles.textContent = "";
    Donderfolio.tile(tiles, "プレイ", Donderfolio.num(s.plays), "回");
    Donderfolio.tile(tiles, "打鍵", Donderfolio.num((s.notes || {}).total));
    Donderfolio.tile(tiles, "平均スコア", Donderfolio.num(s.average_score));
    Donderfolio.tile(tiles, "クリア", Donderfolio.num(s.cleared) + " / " + Donderfolio.num(s.results));
    Donderfolio.tile(tiles, "自己ベスト", Donderfolio.num(s.new_bests), "譜面");
    Donderfolio.tile(tiles, "王冠", Donderfolio.num(s.new_crowns), "譜面");
    // 伸びた点数の合計（初めて遊んだ譜面は前が無いので入らない）
    Donderfolio.tile(tiles, "伸びた点数",
      gain && gain.total ? "+" + gain.total.toLocaleString() : "—");
  }

  function renderRows(entries) {
    if (!entries.length) {
      Donderfolio.emptyRow(tbody, COLUMNS,
        updatedOnly ? "まだ更新がありません" : "まだプレイしていません");
      return;
    }
    tbody.textContent = "";
    entries.forEach(function (e) {
      tbody.appendChild(Donderfolio.playRow(e, "today-row"));
    });
  }

  function apply(p) {
    Donderfolio.text('[data-df="business-date"]', p.business_date || "—");
    renderTiles(p.summary || {}, p.score_gain);
    // **新しいものを上に出す。** サーバは古い順に返す
    let entries = (p.results || []).slice();
    if (updatedOnly) {
      entries = entries.filter(function (e) { return e.new_best || e.new_crown; });
    }
    entries.reverse();
    renderRows(entries.slice(0, rows));
  }

  Donderfolio.connect({
    onOpen: ask,
    onMessage: function (msg, conn) {
      if (msg.type === "day.response") {
        apply(msg.payload || {});
      } else if (msg.type === "result.recorded" || msg.type === "day.rolled") {
        ask(conn);
      } else if (msg.type === "error") {
        // 履歴の保存先が無い。黙って空にすると理由が分からない
        Donderfolio.emptyRow(tbody, COLUMNS, (msg.payload || {}).message || "読み込めませんでした");
      }
    },
  });
})();
