// /today-stats/ — 1 日の統計
//
// ★別のプレー数（クリア / 失敗）、王冠と難易度の内訳、日別の打鍵数グラフ。
//
//   ?days=7           日別グラフの日数（1〜90、既定 7）
//   ?date=2026-12-04  別の日を見る（既定は現在のプレイ日）
//   ?auto=select      **選曲画面のときだけ表示する**（既定は出しっぱなし）
//
// 数え方は Python 側（domain/summary.py）。ここは描くだけ。
(function () {
  "use strict";

  const root = document.querySelector('[data-df="root"]');
  const tiles = document.querySelector('[data-df="tiles"]');
  const starBox = document.querySelector('[data-df="stars"]');
  const notesBox = document.querySelector('[data-df="notes"]');
  const crownBox = document.querySelector('[data-df="crowns"]');
  const courseBox = document.querySelector('[data-df="courses"]');

  const days = Dondafolio.intQuery("days", 7);
  const date = Dondafolio.query("date", null);
  const auto = Dondafolio.query("auto", null);

  // 並べる順。出なかったものは飛ばす
  const CROWN_ORDER = ["ドンダフル", "フルコンボ", "クリア", "未クリア"];
  const CROWN_VALUE = { "ドンダフル": 4, "フルコンボ": 3, "クリア": 2, "未クリア": 0 };
  const COURSE_ORDER = ["おに(裏)", "おに", "むずかしい", "ふつう", "かんたん"];
  const COURSE_VALUE = { "かんたん": 0, "ふつう": 1, "むずかしい": 2, "おに": 3, "おに(裏)": 4 };

  function ask(conn) {
    const req = { days: days };
    if (date) req.date = date;
    Dondafolio.askDay(conn, req);
  }

  function renderTiles(s) {
    tiles.textContent = "";
    Dondafolio.tile(tiles, "プレー", Dondafolio.num(s.plays), "回");
    Dondafolio.tile(tiles, "打鍵", Dondafolio.num((s.notes || {}).total));
    Dondafolio.tile(tiles, "平均スコア", Dondafolio.num(s.average_score));
    Dondafolio.tile(tiles, "最高スコア", Dondafolio.num(s.best_score));
    Dondafolio.tile(tiles, "クリア", Dondafolio.num(s.cleared) + " / " + Dondafolio.num(s.results));
    Dondafolio.tile(tiles, "自己ベスト", Dondafolio.num(s.new_bests), "譜面");
    Dondafolio.tile(tiles, "演奏時間", Dondafolio.duration(s.playtime_sec));
  }

  // 「フルコンボ 3」のような小片。王冠はアイコン、難易度は色付き。
  function chips(box, counts, order, kind) {
    box.textContent = "";
    const names = Object.keys(counts || {});
    names.sort(function (a, b) {
      const ia = order.indexOf(a), ib = order.indexOf(b);
      return (ia < 0 ? order.length : ia) - (ib < 0 ? order.length : ib);
    });
    if (!names.length) {
      box.dataset.dfEmpty = "true";
      return;
    }
    delete box.dataset.dfEmpty;
    names.forEach(function (name) {
      const chip = document.createElement("span");
      chip.className = "df-chip";
      chip.setAttribute("data-df", kind + "-chip");
      if (kind === "crown") {
        const icon = Dondafolio.crownIcon(CROWN_VALUE[name]);
        if (icon) chip.appendChild(icon);
        chip.appendChild(document.createTextNode(name));
      } else {
        const label = document.createElement("span");
        const cls = Dondafolio.courseClass(COURSE_VALUE[name]);
        if (cls) label.className = cls;
        label.textContent = name;
        chip.appendChild(label);
      }
      const n = document.createElement("b");
      n.textContent = counts[name];
      chip.appendChild(n);
      box.appendChild(chip);
    });
  }

  // ★別。棒はプレー数で、クリアと失敗に塗り分ける。
  // **★不明（曲が分からなかったプレイ）も残す。**
  function renderStars(stars) {
    starBox.textContent = "";
    if (!stars.length) {
      starBox.dataset.dfEmpty = "true";
      return;
    }
    delete starBox.dataset.dfEmpty;
    const max = stars.reduce(function (a, l) { return Math.max(a, l.plays); }, 0);
    stars.forEach(function (l) {
      const row = document.createElement("div");
      row.className = "df-bar-row";
      row.setAttribute("data-df", "star-row");
      row.dataset.dfStar = (l.star == null) ? "" : l.star;

      const lbl = document.createElement("span");
      lbl.className = "lbl";
      lbl.textContent = (l.star == null) ? "★—" : "★" + l.star;
      row.appendChild(lbl);

      const bar = document.createElement("div");
      bar.className = "df-bar";
      const failed = l.plays - l.cleared;
      [["df-bar-clear", l.cleared], ["df-bar-fail", failed]].forEach(function (pair) {
        if (!pair[1] || !max) return;
        const seg = document.createElement("div");
        seg.className = "df-bar-seg " + pair[0];
        seg.style.width = (pair[1] * 100 / max) + "%";
        bar.appendChild(seg);
      });
      row.appendChild(bar);

      const val = document.createElement("span");
      val.className = "val";
      val.textContent = l.plays + "回";
      val.title = "クリア " + l.cleared + " / 平均 " + Dondafolio.num(l.average_score);
      row.appendChild(val);
      starBox.appendChild(row);
    });
  }

  // 日別の打鍵数。判定 4 色の積み上げ棒（分母は期間中の最大）。
  function renderNotes(series) {
    notesBox.textContent = "";
    const max = series.reduce(function (a, d) {
      return Math.max(a, Dondafolio.judgeTotal(d.judge));
    }, 0);
    series.forEach(function (d) {
      notesBox.appendChild(Dondafolio.barRow(d.business_date.slice(5), d.judge, max));
    });
  }

  function apply(p) {
    Dondafolio.text('[data-df="business-date"]', p.business_date || "—");
    const s = p.summary || {};
    renderTiles(s);
    chips(crownBox, s.crowns, CROWN_ORDER, "crown");
    chips(courseBox, s.courses, COURSE_ORDER, "course");
    renderStars(p.stars || []);
    renderNotes(p.notes_by_date || []);
  }

  // ?auto=select のときだけ、選曲画面に合わせて出し入れする。
  // **状態が読めない（null）ときは出したまま**にする。読めないだけで
  // 消えると、何が起きたのか配信中に分からない。
  function autoShow(state) {
    if (auto !== "select") return;
    root.hidden = !(state === null || state === undefined || state === "選曲画面");
  }

  Dondafolio.connect({
    onOpen: ask,
    onMessage: function (msg, conn) {
      const p = msg.payload || {};
      if (msg.type === "day.response") {
        apply(p);
      } else if (msg.type === "result.recorded" || msg.type === "day.rolled") {
        ask(conn);
      } else if (msg.type === "state.changed") {
        autoShow(p.state);
      } else if (msg.type === "error") {
        const box = document.querySelector('[data-df="error"]');
        box.textContent = p.message || "読み込めませんでした";
        box.hidden = false;
      }
    },
  });
})();
