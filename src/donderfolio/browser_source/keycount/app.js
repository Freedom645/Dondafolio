// /keycount/ — 判定別の打鍵数と合計（良 / 可 / 不可 / 連打）
//
// judge.tick の payload.daily（そのプレイ日の結果の合計）を出す。SQLite から数えるので、
// ツールを再起動しても値が戻らない。切替は AM6:00。
// **数えるのは結果が出たとき。** 演奏中の判定は読まないので、演奏の途中では増えず、
// 途中でやめたプレイは入らない。
//
// その下にプレイごとの判定積み上げ棒と、プレイ数・平均スコアのタイルを出す。
//
//   ?bars=0   数字だけにする
//   ?plays=8  棒を出すプレイ数（新しいほうから、既定 8）
(function () {
  "use strict";

  const KEYS = ["good", "ok", "bad", "renda", "total"];
  const extra = document.querySelector('[data-df="extra"]');
  const tiles = document.querySelector('[data-df="tiles"]');
  const playBox = document.querySelector('[data-df="plays"]');

  const bars = Donderfolio.query("bars", "1") !== "0";
  const maxPlays = Donderfolio.intQuery("plays", 8);
  // 一度エラーが返ったら諦める（毎リザルトごとに聞き直さない）
  let dayAvailable = bars;

  function setVal(key, value) {
    const el = document.querySelector('[data-df-val="' + key + '"]');
    if (el) el.textContent = (typeof value === "number") ? value.toLocaleString() : "0";
  }

  function apply(counts) {
    const c = counts || {};
    KEYS.forEach(function (k) {
      setVal(k, k === "total" ? Donderfolio.judgeTotal(c) : (c[k] || 0));
    });
  }

  function ask(conn) {
    // 日別グラフは使わないので days は 1 で足りる
    if (dayAvailable) Donderfolio.askDay(conn, { days: 1 });
  }

  function renderDay(p) {
    const s = p.summary || {};
    tiles.textContent = "";
    Donderfolio.tile(tiles, "プレイ", Donderfolio.num(s.plays), "回");
    Donderfolio.tile(tiles, "平均スコア", Donderfolio.num(s.average_score));

    // 新しいものを上に。サーバは古い順に返す。途中でやめたプレイは数えられないので出さない
    const plays = (p.plays || []).filter(function (x) {
      return Donderfolio.judgeTotal(x.judge) > 0;
    }).reverse().slice(0, maxPlays);
    playBox.textContent = "";
    const max = plays.reduce(function (a, x) {
      return Math.max(a, Donderfolio.judgeTotal(x.judge));
    }, 0);
    plays.forEach(function (x) {
      const row = Donderfolio.barRow(Donderfolio.clockTime(x.started_at), x.judge, max);
      if (x.music && x.music.title) row.title = x.music.title;
      playBox.appendChild(row);
    });
    // 棒が出るぶんだけ幅を広げる。`:has()` は OBS の Chromium の版に
    // よっては効かないので、クラスを付けて CSS 側で受ける
    extra.hidden = false;
    document.querySelector('[data-df="root"]').classList.add("df-wide");
  }

  Donderfolio.connect({
    onOpen: ask,
    onMessage: function (msg, conn) {
      const p = msg.payload || {};
      if (msg.type === "judge.tick") {
        apply(p.daily);
        Donderfolio.text('[data-df="business-date"]', p.business_date || "—");
      } else if (msg.type === "day.rolled") {
        KEYS.forEach(function (k) { setVal(k, 0); });
        Donderfolio.text('[data-df="business-date"]', p.current_date || "—");
        ask(conn);
      } else if (msg.type === "result.recorded") {
        ask(conn);
      } else if (msg.type === "day.response") {
        renderDay(p);
      } else if (msg.type === "error") {
        // 履歴の保存先が無い。棒は出しようがないので畳んで諦める
        dayAvailable = false;
        extra.hidden = true;
      }
    },
  });
})();
