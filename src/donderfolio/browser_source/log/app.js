// /log/ — ツールのログと今の状態
//
// **ツールの状態を見る窓。** スマホや別 PC から
// 開ける前提で作ってある（ページの一覧の QR コード）。
//
//   ?lines=300   画面に残す行数（既定 300。サーバが溜めている数が上限）
//
// 接続すると溜めてある分がまとめて 1 通で来て、以後は 1 行ずつ流れる
// （どちらも log.appended で、形は同じ）。
//
// 画面状態も並べる。ログだけだと「今どうなっているか」が
// 直前の行からしか読み取れないため。
(function () {
  "use strict";

  const box = document.querySelector('[data-df="lines"]');
  const follow = document.querySelector('[data-df="follow"]');
  const max = Donderfolio.intQuery("lines", 300);

  function atBottom() {
    return box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  }

  function append(lines) {
    if (!lines || !lines.length) return;
    // 追っているあいだだけ下へ送る。読み返している最中に飛ばされると困る
    const stick = follow.checked && atBottom();
    lines.forEach(function (line) {
      const el = document.createElement("div");
      el.className = "df-log-line";
      el.setAttribute("data-df", "log-line");

      const ts = document.createElement("span");
      ts.className = "ts";
      ts.textContent = Donderfolio.clockTime(line.ts);
      el.appendChild(ts);

      const text = document.createElement("span");
      text.className = "txt";
      // 改行を含む 1 件（トレースバック）もそのまま 1 行として扱う
      text.textContent = line.text || "";
      if (/失敗|エラー|Traceback/.test(line.text || "")) {
        el.classList.add("df-log-warn");
      }
      el.appendChild(text);
      box.appendChild(el);
    });
    while (box.childElementCount > max) {
      box.removeChild(box.firstChild);
    }
    if (stick) box.scrollTop = box.scrollHeight;
  }

  follow.addEventListener("change", function () {
    if (follow.checked) box.scrollTop = box.scrollHeight;
  });

  Donderfolio.connect({
    // つなぎ直すと溜めてある分がもう一度来るので、同じ行を重ねない
    onOpen: function () { box.textContent = ""; },
    onMessage: function (msg) {
      const p = msg.payload || {};
      if (msg.type === "log.appended") {
        append(p.lines);
      } else if (msg.type === "state.changed") {
        const el = document.querySelector('[data-df="state"]');
        el.textContent = p.state || "—";
        el.dataset.dfState = p.state || "";
      }
    },
  });
})();
