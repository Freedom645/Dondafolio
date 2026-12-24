// /song-history/ — 選曲中の譜面の自己ベストと過去のプレイ
//
// 注目している譜面（選曲画面ではカーソル、プレイ中はその曲）が変わるたびに
// history.request を投げ直し、返ってきた history.response を表に出す。
// 履歴はこのツールで記録したプレイ。
//
// **王冠と判定数はこのプレイのもの。** 自己ベストは表の上に 1 行で別に出す。
// これは select.changed の record。
//
// 難易度を選ぶ前（カーソルが曲の上にあるだけ）は course が null なので、
// 曲名だけ出して表は空にする。
(function () {
  "use strict";

  const tbody = document.querySelector('[data-df="history-list"]');
  const COLUMNS = 6;
  const LIMIT = 10;
  let chart = null;      // {uid, course}
  let api = null;

  function render(entries) {
    if (!entries || entries.length === 0) {
      Dondafolio.emptyRow(tbody, COLUMNS, "記録がありません");
      return;
    }
    tbody.textContent = "";
    entries.forEach(function (e) {
      const play = e.play || {};
      const tr = document.createElement("tr");
      tr.setAttribute("data-df", "history-row");
      tr.dataset.dfNewBest = e.new_best ? "true" : "false";
      Dondafolio.cell(tr, "date").textContent = Dondafolio.shortDate(e.time_iso || e.time);
      Dondafolio.scoreCell(Dondafolio.cell(tr, "score", "df-num"), e);
      Dondafolio.crownCell(Dondafolio.cell(tr, "crown"), e.crown);
      Dondafolio.cell(tr, "good", "df-num df-good").textContent = Dondafolio.num(play.good);
      Dondafolio.cell(tr, "ok", "df-num df-ok").textContent = Dondafolio.num(play.ok);
      Dondafolio.cell(tr, "bad", "df-num df-bad").textContent = Dondafolio.num(play.bad);
      tbody.appendChild(tr);
    });
  }

  function header(music) {
    Dondafolio.text('[data-df="title"]', music ? (music.title || "—") : "—");
    Dondafolio.text('[data-df="star"]', (music && music.star) ? "★" + music.star : "");
    const el = document.querySelector('[data-df="course"]');
    el.className = "";
    el.textContent = music ? (music.course_name || "") : "";
    const cls = music ? Dondafolio.courseClass(music.course) : "";
    if (cls) el.className = cls;
  }

  // 自己ベスト。まだ遊んでいない譜面（record が null）は「記録なし」。
  function best(record) {
    const box = document.querySelector('[data-df="best"]');
    const known = !!(record && record.score != null);
    box.dataset.dfKnown = known ? "true" : "false";
    Dondafolio.text('[data-df="best-score"]', known ? record.score.toLocaleString() : "記録なし");
    Dondafolio.crownCell(document.querySelector('[data-df="best-crown"]'),
      known ? record.crown : null);
    Dondafolio.text('[data-df="best-judge"]', known
      ? "良 " + Dondafolio.num(record.good) + " / 可 " + Dondafolio.num(record.ok) +
        " / 不可 " + Dondafolio.num(record.bad) : "");
    Dondafolio.text('[data-df="best-plays"]',
      (record && record.play_count) ? record.play_count + "回" : "");
  }

  function request() {
    if (!api || !chart) return;
    api.send("history.request", {
      request_id: "df-history-" + Date.now(),
      uid: chart.uid,
      course: chart.course,
      limit: LIMIT,
    });
  }

  // 同じ譜面なら投げ直さない。カーソルを動かしても譜面が変わらなければ静かなまま。
  function focus(music, force) {
    header(music);
    if (!music || music.uid == null || music.course == null) {
      chart = null;
      Dondafolio.emptyRow(tbody, COLUMNS,
        music ? "難易度を選ぶと履歴が出ます" : "譜面を特定できていません");
      return;
    }
    const same = chart && chart.uid === music.uid && chart.course === music.course;
    if (same && !force) return;
    chart = { uid: music.uid, course: music.course };
    request();
  }

  api = Dondafolio.connect({
    onMessage: function (msg) {
      const p = msg.payload || {};
      if (msg.type === "select.changed") {
        // 読めていない（music が null）ときは今の表示を残す
        if (p.music) {
          focus(p.music, false);
          best(p.record);
        }
      } else if (msg.type === "play.started") {
        // **持ち越せなかった（music が null）ときは今の表示を消さない。**
        // 接続直後に必ず 1 通来るので、消すと select.changed で出した
        // ばかりの表示が打ち消される。自己ベストもそのまま残す
        if (p.music) focus(p.music, false);
      } else if (msg.type === "result.recorded") {
        // 同じ譜面でも 1 件増えているので取り直す
        if (p.music) {
          focus(p.music, true);
          if (p.best_after) best(p.best_after);   // 伸びていれば伸びた値
        }
      } else if (msg.type === "history.response") {
        if (chart && p.uid === chart.uid && p.course === chart.course) {
          render(p.entries);
        }
      } else if (msg.type === "error") {
        Dondafolio.emptyRow(tbody, COLUMNS, p.message || "エラー");
      }
    },
  });
})();
