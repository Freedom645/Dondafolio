// /tweet/ — 日付の範囲を選んで、成果のツイート文を作る（スマホ向け）
//
// 文はサーバが作る（tweet.request）。開いたときは、一番新しいプレイ日の文を出す。
// URL に ?from=2026-12-01&to=2026-12-04 があれば、その範囲の文を出す（/plays/ から開くとき）。
// **「X の投稿画面を開く」を押すまで、外へは何も送らない。** 投稿は、開いた画面で利用者が行う。
(function () {
  "use strict";

  const TWEET_URL = "https://x.com/intent/tweet?text=";
  const DAY_HOUR = 6;  // プレイ日の変わる時刻。domain/keycount.py の BUSINESS_DAY_HOUR と同じ

  const DATE = /^\d{4}-\d{2}-\d{2}$/;

  function part(name) {
    return document.querySelector('[data-df="' + name + '"]');
  }

  const from = part("from");
  const to = part("to");
  const message = part("message");
  const box = part("text");
  const openButton = part("open");

  let conn = null;
  // 聞くたびに番号を増やし、遅れて届いた前の返事を捨てる
  let number = 0;
  // まだ返事の無い問い合わせ。つなぎ直したら、もう一度送る。返事が済めば null
  let waiting = {};

  // 今日から ago 日前のプレイ日。YYYY-MM-DD
  function playDate(ago) {
    const now = new Date();
    const before = now.getHours() < DAY_HOUR ? 1 : 0;
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() - before - ago);
    return day.getFullYear() + "-" + String(day.getMonth() + 1).padStart(2, "0") +
      "-" + String(day.getDate()).padStart(2, "0");
  }

  // 文が null なら、欄を空にして、投稿画面を開けなくする
  function show(text, note) {
    box.value = text || "";
    box.disabled = text === null;
    openButton.disabled = text === null;
    message.textContent = note;
  }

  function send() {
    if (conn && waiting) {
      conn.send("tweet.request", Object.assign({ request_id: "df-tweet-" + number }, waiting));
    }
  }

  function ask() {
    number += 1;
    waiting = null;
    if (!from.value || !to.value) {
      show(null, "始まりと終わりの日付を選んでください");
      return;
    }
    waiting = { from: from.value, to: to.value };
    show(null, "読み込んでいます…");
    send();
  }

  function choose(first, last) {
    from.value = playDate(first);
    to.value = playDate(last);
    ask();
  }

  part("today").addEventListener("click", function () { choose(0, 0); });
  part("yesterday").addEventListener("click", function () { choose(1, 1); });
  part("week").addEventListener("click", function () { choose(6, 0); });
  from.addEventListener("change", ask);
  to.addEventListener("change", ask);

  openButton.addEventListener("click", function () {
    window.open(TWEET_URL + encodeURIComponent(box.value), "_blank", "noopener,noreferrer");
  });

  const first = Donderfolio.query("from", "");
  const last = Donderfolio.query("to", "");
  if (DATE.test(first) && DATE.test(last)) {
    from.value = first;
    to.value = last;
    waiting = { from: first, to: last };
  }

  Donderfolio.connect({
    // 返事の済んだ文は聞き直さない。利用者が直した文が消えてしまう
    onOpen: function (api) {
      conn = api;
      send();
    },
    onMessage: function (msg) {
      const p = msg.payload || {};
      if (!waiting || p.request_id !== "df-tweet-" + number) return;
      if (msg.type === "tweet.response") {
        waiting = null;
        from.value = p.from;
        to.value = p.to;
        show(p.text, p.text === null ? "この範囲にプレイがありません" : "");
      } else if (msg.type === "error") {
        waiting = null;
        show(null, "文を作れません: " + p.message);
      }
    },
  });
})();
