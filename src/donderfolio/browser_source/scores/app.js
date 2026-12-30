// /scores/ — 自己ベスト一覧（スマホ向け）
//
// アプリの「自己ベスト」のタブに当たるもの。同一ネットワークからのアクセスを許可していれば、
// ページの一覧の QR コードから開ける。
//
// まだ遊んでいない譜面は、★が分かっているものだけを出す。
// 自己ベストを出したプレイの画像があれば（has_shot）、行を押すと大きく出す。
//
//   ?limit=50   1 回に読む件数（1〜200）
//   ?sort=star  最初の並び（star / score / crown / play_count / title）
//   ?course=3   最初の難易度（0〜4）
//
// 全譜面は数千件になるので刻んで読む。下の「もっと見る」で続き。
(function () {
  "use strict";

  const tbody = document.querySelector('[data-df="scores-list"]');
  const moreBtn = document.querySelector('[data-df="more"]');
  const search = document.querySelector('[data-df="search"]');
  const courseSel = document.querySelector('[data-df="course"]');
  const crownSel = document.querySelector('[data-df="crown"]');
  const sortSel = document.querySelector('[data-df="sort"]');
  const playedSel = document.querySelector('[data-df="played"]');
  const typeSel = document.querySelector('[data-df="score-type"]');
  const COLUMNS = 5;

  const limit = Donderfolio.intQuery("limit", 50);
  sortSel.value = Donderfolio.query("sort", "star");
  courseSel.value = Donderfolio.query("course", "");

  let conn = null;
  let offset = 0;
  let total = 0;
  let scoreType = "";
  let entries = [];
  // 条件を変えるたびに番号を増やし、**古い応答を捨てる**。入力のたびに
  // 投げるので、遅れて届いた前の条件の結果で上書きされると困る
  let generation = 0;

  function args() {
    return {
      q: search.value.trim() || null,
      course: courseSel.value === "" ? null : Number(courseSel.value),
      crown: crownSel.value === "" ? null : Number(crownSel.value),
      sort: sortSel.value,
      played: playedSel.value,
      score_type: typeSel.value || null,
      limit: limit,
    };
  }

  function ask(more) {
    if (!conn) return;
    if (!more) {
      generation += 1;
      offset = 0;
      entries = [];
    }
    const req = args();
    req.offset = offset;
    req.request_id = "df-scores-" + generation;
    conn.send("bests.request", req);
  }

  function render() {
    Donderfolio.text('[data-df="count"]',
      (total ? (entries.length + " / " + total + " 譜面") : "0 譜面") +
      (scoreType ? "（" + scoreType + "）" : ""));
    if (!entries.length) {
      Donderfolio.emptyRow(tbody, COLUMNS, "該当する譜面がありません");
      moreBtn.hidden = true;
      return;
    }
    tbody.textContent = "";
    entries.forEach(function (e) {
      const tr = document.createElement("tr");
      tr.setAttribute("data-df", "score-row");
      tr.dataset.dfPlayed = e.played ? "true" : "false";

      const title = Donderfolio.cell(tr, "title");
      title.textContent = e.title || "—";
      if (e.subtitle) {
        const sub = document.createElement("span");
        sub.className = "df-scores-subtitle";
        sub.textContent = e.subtitle;
        title.appendChild(sub);
      }
      if (e.has_shot) Donderfolio.shotRow(tr, title, e.shot_id);
      Donderfolio.courseCell(Donderfolio.cell(tr, "course"), e);
      Donderfolio.cell(tr, "score", "df-num").textContent = e.played ? Donderfolio.num(e.score) : "—";
      Donderfolio.crownCell(Donderfolio.cell(tr, "crown"), e.played ? e.crown : null);
      Donderfolio.cell(tr, "play-count", "df-num").textContent =
        e.play_count ? String(e.play_count) : "";
      tbody.appendChild(tr);
    });
    moreBtn.hidden = entries.length >= total;
  }

  function apply(p) {
    if (p.request_id !== "df-scores-" + generation) return;   // 古い応答
    total = p.total || 0;
    scoreType = p.score_type || "";
    entries = entries.concat(p.entries || []);
    offset = p.offset + (p.entries || []).length;
    render();
  }

  // 入力のたびに投げると要求が渋滞するので、打ち終わるのを少し待つ
  let timer = null;
  function askSoon() {
    clearTimeout(timer);
    timer = setTimeout(function () { ask(false); }, 250);
  }

  search.addEventListener("input", askSoon);
  [courseSel, crownSel, sortSel, playedSel, typeSel].forEach(function (el) {
    el.addEventListener("change", function () { ask(false); });
  });
  moreBtn.addEventListener("click", function () { ask(true); });

  Donderfolio.connect({
    onOpen: function (c) {
      conn = c;
      ask(false);
    },
    onMessage: function (msg, c) {
      conn = c;
      if (msg.type === "bests.response") {
        apply(msg.payload || {});
      } else if (msg.type === "result.recorded") {
        // **スナップショットにも最後のリザルトが入っている**ので、接続直後にも
        // 1 度来る。そのときは onOpen の要求と重なるだけで害はない
        ask(false);
      } else if (msg.type === "error") {
        Donderfolio.emptyRow(tbody, COLUMNS, (msg.payload || {}).message || "読み込めませんでした");
        moreBtn.hidden = true;
      }
    },
  });
})();
