// /keycount/ — 判定別の打鍵数と合計（良 / 可 / 不可 / 連打）
//
// judge.tick の payload.daily をそのまま出す。daily は
//   「SQLite に入った当日のセッションの合計」＋「いま演奏中の途中経過」
// なので、ツールを再起動しても値が戻らない。切替は AM6:00。
//
// その下にプレイごとの判定積み上げ棒と、プレー数・平均スコアのタイルを出す。
//
//   ?bars=0   数字だけにする
//   ?plays=12 棒を出すプレイ数（新しいほうから、既定 12）
//
// **中断したプレイも 1 本として出す**（play_session に残っている）。
// 棒の材料は day.response なので履歴の保存先が要る。無いときは
// エラーが返るので、その節ごと畳む。
(function () {
  "use strict";

  const KEYS = ["good", "ok", "bad", "renda", "total"];
  const extra = document.querySelector('[data-df="extra"]');
  const tiles = document.querySelector('[data-df="tiles"]');
  const playBox = document.querySelector('[data-df="plays"]');

  const bars = Dondafolio.query("bars", "1") !== "0";
  const maxPlays = Dondafolio.intQuery("plays", 12);
  // 一度 NOT_FOUND が返ったら諦める（毎リザルトごとに聞き直さない）
  let dayAvailable = bars;

  function setVal(key, value) {
    const el = document.querySelector('[data-df-val="' + key + '"]');
    if (el) el.textContent = (typeof value === "number") ? value.toLocaleString() : "0";
  }

  function apply(counts) {
    const c = counts || {};
    KEYS.forEach(function (k) {
      setVal(k, k === "total" ? Dondafolio.judgeTotal(c) : (c[k] || 0));
    });
  }

  function ask(conn) {
    // 日別グラフは使わないので days は 1 で足りる
    if (dayAvailable) Dondafolio.askDay(conn, { days: 1 });
  }

  function renderDay(p) {
    const s = p.summary || {};
    tiles.textContent = "";
    Dondafolio.tile(tiles, "プレー", Dondafolio.num(s.plays), "回");
    Dondafolio.tile(tiles, "平均スコア", Dondafolio.num(s.average_score));

    // 新しいものを上に。サーバは古い順に返す
    const plays = (p.plays || []).slice().reverse().slice(0, maxPlays);
    playBox.textContent = "";
    const max = plays.reduce(function (a, x) {
      return Math.max(a, Dondafolio.judgeTotal(x.judge));
    }, 0);
    plays.forEach(function (x) {
      const row = Dondafolio.barRow(Dondafolio.clockTime(x.started_at), x.judge, max);
      if (x.music && x.music.title) row.title = x.music.title;
      playBox.appendChild(row);
    });
    // 棒が出るぶんだけ幅を広げる。`:has()` は OBS の Chromium の版に
    // よっては効かないので、クラスを付けて CSS 側で受ける
    extra.hidden = false;
    document.querySelector('[data-df="root"]').classList.add("df-wide");
  }

  Dondafolio.connect({
    onOpen: ask,
    onMessage: function (msg, conn) {
      const p = msg.payload || {};
      if (msg.type === "judge.tick") {
        apply(p.daily);
        Dondafolio.text('[data-df="business-date"]', p.business_date || "—");
      } else if (msg.type === "day.rolled") {
        KEYS.forEach(function (k) { setVal(k, 0); });
        Dondafolio.text('[data-df="business-date"]', p.current_date || "—");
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
