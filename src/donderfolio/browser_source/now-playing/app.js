// /now-playing/ — 現在のプレイ楽曲（曲名 / 副題 / 難易度 / ★）
//
// 譜面が確定するのはリザルトのとき。プレイ中の難易度は
// 「選曲画面から持ち越した暫定値」。
//   play.started    プレイ突入。music は暫定（持ち越せなければ null）
//   result.recorded 確定値。data-df-confirmed="true" になる
//   select.changed  プレイ中以外はカーソルに追従する
//   judge.tick      演奏中はスコアとコンボを添える（読めていれば）
//
// data-df-confirmed / data-df-state を CSS で拾えば、暫定表示を薄くするなど
// 見た目で区別できる。
(function () {
  "use strict";

  const root = document.querySelector('[data-df="root"]');

  function render(m, confirmed) {
    const music = m || null;
    root.dataset.dfConfirmed = confirmed ? "true" : "false";
    Donderfolio.text('[data-df="title"]', music ? (music.title || "—") : "—");
    Donderfolio.text('[data-df="subtitle"]', music ? (music.subtitle || "") : "");
    Donderfolio.text('[data-df="star"]', (music && music.star) ? "★" + music.star : "");
    const courseEl = document.querySelector('[data-df="course"]');
    courseEl.className = "";
    courseEl.textContent = music ? (music.course_name || "") : "";
    const cls = music ? Donderfolio.courseClass(music.course) : "";
    if (cls) courseEl.className = cls;
  }

  function live(p) {
    const l = p.live;
    const show = root.dataset.dfState === "プレイ中" && l && l.score != null;
    const text = show ? Donderfolio.num(l.score) + " 点 / " + Donderfolio.num(l.combo) + " コンボ" : "";
    Donderfolio.text('[data-df="live"]', text);
  }

  Donderfolio.connect({
    onMessage: function (msg) {
      const p = msg.payload || {};
      if (msg.type === "state.changed") {
        root.dataset.dfState = p.state || "待機";
        if (p.state !== "プレイ中") Donderfolio.text('[data-df="live"]', "");
      } else if (msg.type === "select.changed") {
        // プレイ中以外はカーソルに追従する。
        // **「選曲画面のときだけ」にしない。** 状態が読めていないあいだ
        // 何も出せず、接続直後が空のままになる。
        // music が null なのは、監視が終わって何も選んでいないとき。表示を消す
        if (root.dataset.dfState !== "プレイ中") render(p.music, false);
      } else if (msg.type === "play.started") {
        // **持ち越せなかった（music が null）ときは今の表示を消さない。**
        // 接続直後に必ず 1 通来るので、消すと select.changed で出した
        // ばかりの曲が打ち消される
        if (p.music) render(p.music, false);
      } else if (msg.type === "result.recorded") {
        if (p.music) render(p.music, true);
      } else if (msg.type === "judge.tick") {
        live(p);
      }
    },
  });

  render(null, false);
})();
