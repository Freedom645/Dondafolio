// /song-history/ — 選んでいる曲の、難易度ごとの自己ベストと過去のプレイ
//
//   select.changed   選曲画面。曲名・難易度ごとの★と自己ベスト（courses）を出す。music が null なら消す
//   play.started     プレイ突入。選んでいた難易度の行に印を付ける
//   result.recorded  結果を足した後の自己ベスト（courses）に置き換える
//
// 難易度が決まっていれば（難易度の選択の画面から後）、history.request で
// その譜面の過去のプレイを取り、下の表に出す。どちらもこのツールで記録したもの。
//
//   ?rows=5   過去のプレイの行数（1〜50、既定 5）。0 なら出さない
(function () {
  "use strict";

  const courseBody = document.querySelector('[data-df="courses"]');
  const historyBox = document.querySelector('[data-df="history"]');
  const historyBody = document.querySelector('[data-df="history-list"]');
  const rows = Math.min(50, Donderfolio.intQuery("rows", 5));
  let chart = null;      // {uid, course}。過去のプレイを出している譜面
  let api = null;

  function header(music, scoreType) {
    const title = document.querySelector('[data-df="title"]');
    title.textContent = (music && music.title) || "曲名を認識できません";
    title.dataset.dfKnown = (music && music.title) ? "true" : "false";
    // 通常のスコアのときは何も付けない
    Donderfolio.text('[data-df="score-type"]', scoreType === "真打" ? "真打" : "");
  }

  function mark(course) {
    courseBody.querySelectorAll("tr").forEach(function (tr) {
      tr.dataset.dfSelected = (course != null && tr.dataset.dfCourse === String(course)) ? "true" : "false";
    });
  }

  // 1 行 1 難易度。曲が分からないときは★だけを出し、「記録なし」とは書かない。
  function renderCourses(courses, known) {
    courseBody.textContent = "";
    (courses || []).forEach(function (c) {
      const tr = document.createElement("tr");
      const r = c.record;
      tr.setAttribute("data-df", "course-row");
      tr.dataset.dfCourse = c.course;
      const name = Donderfolio.cell(tr, "course", Donderfolio.courseClass(c.course));
      name.textContent = c.course_name;
      Donderfolio.cell(tr, "star", "df-num").textContent = c.star ? "★" + c.star : "";
      Donderfolio.crownCell(Donderfolio.cell(tr, "crown"), r ? r.crown : null);
      const score = Donderfolio.cell(tr, "score", "df-num");
      const has = !!(r && r.score != null);
      score.textContent = has ? Donderfolio.num(r.score) : (known && !r ? "記録なし" : "—");
      score.dataset.dfKnown = has ? "true" : "false";
      courseBody.appendChild(tr);
    });
  }

  function renderHistory(entries) {
    historyBody.textContent = "";
    historyBox.hidden = !entries || entries.length === 0;
    (entries || []).forEach(function (e) {
      const play = e.play || {};
      const tr = document.createElement("tr");
      tr.setAttribute("data-df", "history-row");
      Donderfolio.crownCell(Donderfolio.cell(tr, "crown"), e.crown);
      Donderfolio.cell(tr, "score", "df-num").textContent = Donderfolio.num(e.score);
      Donderfolio.cell(tr, "good", "df-num df-good").textContent = Donderfolio.num(play.good);
      Donderfolio.cell(tr, "ok", "df-num df-ok").textContent = Donderfolio.num(play.ok);
      Donderfolio.cell(tr, "bad", "df-num df-bad").textContent = Donderfolio.num(play.bad);
      historyBody.appendChild(tr);
    });
  }

  // 同じ譜面なら投げ直さない。結果が 1 件増えたとき（force）だけ取り直す。
  function focus(music, force) {
    mark(music.course);
    if (music.uid == null || music.course == null || rows < 1) {
      chart = null;
      renderHistory([]);
      return;
    }
    const same = chart && chart.uid === music.uid && chart.course === music.course;
    if (same && !force) return;
    if (!same) renderHistory([]);
    chart = { uid: music.uid, course: music.course };
    api.send("history.request", {
      request_id: "df-history-" + Date.now(),
      uid: chart.uid,
      course: chart.course,
      limit: rows,
    });
  }

  api = Donderfolio.connect({
    onMessage: function (msg) {
      const p = msg.payload || {};
      const music = p.music;
      if (msg.type === "select.changed" && music) {
        header(music, p.score_type);
        renderCourses(p.courses, music.uid != null);
        focus(music, false);
      } else if (msg.type === "select.changed") {
        // 監視が終わり、何も選んでいない。開いた直後の見た目に戻す
        Donderfolio.text('[data-df="title"]', "—");
        Donderfolio.text('[data-df="score-type"]', "");
        renderCourses([], false);
        focus({}, false);
      } else if (msg.type === "play.started") {
        // 選曲画面から難易度を持ち越せなかったときは、今の表示を残す
        if (music && music.course != null) focus(music, false);
      } else if (msg.type === "result.recorded" && music) {
        header(music, p.best_score_type);
        renderCourses(p.courses, music.uid != null);
        focus(music, true);
      } else if (msg.type === "history.response") {
        if (chart && p.uid === chart.uid && p.course === chart.course) renderHistory(p.entries);
      }
    },
  });
})();
