// Donderfolio ブラウザソース共通フレームワーク
//
// 各ソースで共通する
//   - WebSocket 接続管理（指数バックオフ再接続）
//   - テーマ CSS の差し替え
//   - 接続状態の表示
//   - 難易度・王冠・判定の見せ方
// をまとめる。利用側は Donderfolio.connect({ onMessage }) を呼ぶだけ。
//
// 接続先は URL クエリで上書きできる:
//   ?ws=ws://127.0.0.1:14516/v1&theme=http://127.0.0.1:8000/theme.css
// OBS 用のページでは、表示する場面を選べる（省けば、いつも表示する）:
//   ?show=select,result   select 選曲画面 / play プレイ中 / result プレイ終了 / idle 待機
//   ?auto=select          前からある書き方。show=select と同じ。両方あれば show を使う
(function (global) {
  "use strict";

  const params = new URLSearchParams(location.search);
  const defaultWs = (location.protocol === "https:" ? "wss" : "ws") +
    "://" + (location.hostname || "127.0.0.1") +
    ":" + (location.port || "14516") + "/v1";
  const wsUrl = params.get("ws") || defaultWs;

  const themeUrl = params.get("theme");
  if (themeUrl) {
    const link = document.getElementById("custom-theme");
    if (link) link.setAttribute("href", themeUrl);
  }

  // スマホなどでは背景を暗くする。OBS の中では、タッチの PC でも透過のままにする
  if (!global.obsstudio && global.matchMedia("(hover: none) and (pointer: coarse)").matches) {
    document.documentElement.classList.add("df-touch");
  }

  // 接続状態。未接続（切断・エラー）は赤太字にして配信中でも気づけるようにする。
  function setStatus(text, connected) {
    const el = document.querySelector('[data-df="ws-status"]');
    if (!el) return;
    el.textContent = text;
    el.style.color = connected ? "" : "#ff5555";
    el.style.fontWeight = connected ? "" : "bold";
  }

  function text(sel, value) {
    const el = document.querySelector(sel);
    if (el) el.textContent = value;
  }

  // URL クエリの読み出し。表示条件（?filter= / ?rows= など）を
  // ブラウザソースごとに OBS 側で変えられるようにするため。
  function query(name, fallback) {
    const v = params.get(name);
    return (v === null || v === "") ? fallback : v;
  }

  function intQuery(name, fallback) {
    const v = parseInt(params.get(name), 10);
    return isNaN(v) ? fallback : v;
  }

  // 数字の見せ方。無い値は「—」。0 は 0 のまま出す（無いのとは違う）。
  function num(v) {
    return (v == null) ? "—" : Number(v).toLocaleString();
  }

  // 秒 -> "1時間23分" / "23分" / "45秒"。演奏時間の表示に使う。
  function duration(sec) {
    if (sec == null) return "—";
    const s = Math.round(sec);
    if (s < 60) return s + "秒";
    const m = Math.floor(s / 60);
    if (m < 60) return m + "分";
    return Math.floor(m / 60) + "時間" + (m % 60) + "分";
  }

  // day.request を投げる。**サーバは押し出さない**ので、result.recorded を
  // 受けたら投げ直すのが約束。
  function askDay(conn, opts) {
    return conn.send("day.request",
      Object.assign({ request_id: "df-day" }, opts || {}));
  }

  // ------------------------------------------------------------ 判定
  //
  // 太鼓の判定は 良 / 可 / 不可 と 連打。色は common.css の .df-good 等。
  const JUDGE_KEYS = ["good", "ok", "bad", "renda"];
  const JUDGE_LABELS = { good: "良", ok: "可", bad: "不可", renda: "連打" };

  function judgeTotal(judge) {
    const j = judge || {};
    if (j.total != null) return j.total;
    return JUDGE_KEYS.reduce(function (a, k) { return a + (j[k] || 0); }, 0);
  }

  // 判定 4 種の積み上げ棒。max はグラフ全体で共通の分母（本数をそろえるため）。
  function stackedBar(judge, max) {
    const bar = document.createElement("div");
    bar.className = "df-bar";
    const j = judge || {};
    if (!max || max <= 0) return bar;
    JUDGE_KEYS.forEach(function (k) {
      const v = j[k] || 0;
      if (!v) return;
      const seg = document.createElement("div");
      seg.className = "df-bar-seg df-bar-" + k;
      seg.style.width = (v * 100 / max) + "%";
      seg.title = JUDGE_LABELS[k] + " " + v.toLocaleString();
      bar.appendChild(seg);
    });
    return bar;
  }

  // 棒 1 本ぶんの行（見出し・棒・値）。0 の行も残す（横軸を欠かさない）。
  function barRow(label, judge, max, valueText) {
    const row = document.createElement("div");
    const total = judgeTotal(judge);
    row.className = "df-bar-row" + (total ? "" : " df-empty");
    row.setAttribute("data-df", "bar-row");

    const lbl = document.createElement("span");
    lbl.className = "lbl";
    lbl.textContent = label;
    row.appendChild(lbl);
    row.appendChild(stackedBar(judge, max));

    const val = document.createElement("span");
    val.className = "val";
    val.textContent = (valueText !== undefined) ? valueText : num(total);
    row.appendChild(val);
    return row;
  }

  // 集計タイル（見出し + 数字）を 1 個作る。
  function tile(parent, label, value, unit) {
    const box = document.createElement("div");
    box.className = "df-tile";
    box.setAttribute("data-df", "tile");
    box.dataset.dfTile = label;

    const lbl = document.createElement("span");
    lbl.className = "lbl";
    lbl.textContent = label;
    box.appendChild(lbl);

    const val = document.createElement("span");
    val.className = "val";
    val.textContent = value;
    if (unit) {
      const u = document.createElement("span");
      u.className = "unit";
      u.textContent = unit;
      val.appendChild(u);
    }
    box.appendChild(val);
    parent.appendChild(box);
    return box;
  }

  // ------------------------------------------------------------ 難易度
  //
  // course は 0=かんたん 1=ふつう 2=むずかしい 3=おに 4=おに(裏)。
  // CSS のクラス名に日本語を使わないための対応表。色は common.css。
  const COURSE_CLASS = ["easy", "normal", "hard", "oni", "ura"];

  function courseClass(course) {
    const name = COURSE_CLASS[course];
    return name ? "df-course df-course-" + name : "";
  }

  // 難易度ラベル。例: "おに ★8"。★が分からなければ難易度名だけ。
  function courseLabel(music) {
    if (!music) return "";
    const name = music.course_name || "";
    if (!music.star) return name;
    return (name ? name + " " : "") + "★" + music.star;
  }

  // 幅の狭い一覧で使う、難易度の短い名前。★が分かれば続ける。例: "おに★8"
  const COURSE_SHORT = ["かんたん", "ふつう", "むず", "おに", "裏"];

  function shortCourse(music) {
    const name = music && COURSE_SHORT[music.course];
    if (!name) return "—";
    return name + (music.star ? "★" + music.star : "");
  }

  // 全角で max 文字ぶんを超える曲名を「…」で切る。半角は 0.5 文字と数える。
  function shortTitle(title, max) {
    let width = 0;
    let cut = "";
    for (const c of title || "") {
      width += /[ -~｡-ﾟ]/.test(c) ? 0.5 : 1;
      if (width > max) return cut.trimEnd() + "…";
      cut += c;
    }
    return cut || "—";
  }

  // 難易度のセル（色付き）。
  function courseCell(td, music) {
    td.textContent = courseLabel(music);
    const cls = music ? courseClass(music.course) : "";
    if (cls) td.className = (td.className ? td.className + " " : "") + cls;
  }

  // ------------------------------------------------------------ 王冠
  //
  // 王冠は CSS で描く（画像は同梱しない）。値は result.json の crown と同じ:
  //   -1 未プレイ（何も出さない） 0 未クリア 2 クリア（銀）
  //   3 フルコンボ（金） 4 ドンダフルコンボ（虹）
  const CROWN_CLASS = { 0: "failed", 2: "clear", 3: "fc", 4: "dfc" };
  const CROWN_NAMES = { 0: "未クリア", 2: "クリア", 3: "フルコンボ", 4: "ドンダフル" };

  function crownClass(crown) {
    const name = CROWN_CLASS[crown];
    return name ? "df-crown df-crown-" + name : "";
  }

  function crownIcon(crown) {
    const cls = crownClass(crown);
    if (!cls) return null;
    const icon = document.createElement("span");
    icon.className = cls;
    icon.title = CROWN_NAMES[crown] || "";
    icon.setAttribute("aria-label", CROWN_NAMES[crown] || "");
    return icon;
  }

  // 王冠のセル。withName なら名前も添える（スマホの一覧など、色だけで足りない所）。
  function crownCell(td, crown, withName) {
    td.textContent = "";
    const icon = crownIcon(crown);
    if (icon) td.appendChild(icon);
    if (withName && CROWN_NAMES[crown]) {
      td.appendChild(document.createTextNode(" " + CROWN_NAMES[crown]));
    }
    if (!icon && !withName) td.textContent = "";
  }

  // スコアのセル。自己ベストを更新したプレイには NEW を付ける。
  // **色ではなくバッジで示す**（難易度や判定の色と紛れないように）。
  function scoreCell(td, e) {
    td.textContent = "";
    if (e && e.new_best) {
      const badge = document.createElement("span");
      badge.className = "df-new";
      badge.textContent = "NEW";
      badge.title = "自己ベスト更新";
      td.appendChild(badge);
    }
    td.appendChild(document.createTextNode(
      (e && e.score != null) ? e.score.toLocaleString() : "—"));
  }

  // 更新のバッジ。自己ベスト（NEW）と王冠（王冠）を並べる。
  function updateCell(td, e) {
    td.textContent = "";
    function badge(cls, label, title) {
      const el = document.createElement("span");
      el.className = cls;
      el.textContent = label;
      el.title = title;
      td.appendChild(el);
    }
    if (e && e.new_best) badge("df-new", "NEW", "自己ベスト更新");
    if (e && e.new_crown) badge("df-new df-new-crown", "王冠", "王冠更新");
  }

  // 幅 400 ほどに収める一覧の 1 行。王冠とスコアを先に、大きく出す。
  // 列は 王冠・スコア・更新・難易度・曲名 の 5 つ。
  const PLAY_COLUMNS = 5;
  const TITLE_LETTERS = 12;

  function playRow(e, name) {
    const m = e.music;
    const tr = document.createElement("tr");
    tr.setAttribute("data-df", name);
    tr.dataset.dfNewBest = e.new_best ? "true" : "false";
    tr.dataset.dfNewCrown = e.new_crown ? "true" : "false";
    crownCell(cell(tr, "crown"), e.crown);
    cell(tr, "score", "df-num").textContent = num(e.score);
    updateCell(cell(tr, "update"), e);
    const course = cell(tr, "course", m ? courseClass(m.course) : "");
    course.textContent = shortCourse(m);
    const title = cell(tr, "title");
    title.textContent = shortTitle(m && m.title, TITLE_LETTERS);
    title.title = (m && m.title) || "";
    return tr;
  }

  // 伸びた点数。自己ベスト更新で、前の記録が分かるときだけ出す。
  function gainText(e) {
    if (!e || !e.new_best) return "";
    const before = (e.best_before || {}).score;
    const after = (e.best_after || {}).score;
    if (before == null || after == null) return "";
    const gain = after - before;
    return gain > 0 ? "+" + gain.toLocaleString() : "";
  }

  // ------------------------------------------------------------ 時刻

  function pad(n) { return String(n).padStart(2, "0"); }

  // "2026-12-04T21:15:04.123+09:00" -> "12/04 21:15"
  function shortTime(iso) {
    const dt = new Date(iso);
    if (isNaN(dt.getTime())) return iso || "";
    return pad(dt.getMonth() + 1) + "/" + pad(dt.getDate()) + " " +
      pad(dt.getHours()) + ":" + pad(dt.getMinutes());
  }

  // "2026-12-04T21:15:04.123+09:00" -> "21:15"
  function clockTime(iso) {
    const dt = new Date(iso);
    if (isNaN(dt.getTime())) return iso || "";
    return pad(dt.getHours()) + ":" + pad(dt.getMinutes());
  }

  // "2026-12-04T21:15:04.123+09:00" -> "12/04"
  function shortDate(iso) {
    const dt = new Date(iso);
    if (isNaN(dt.getTime())) return iso || "";
    return pad(dt.getMonth() + 1) + "/" + pad(dt.getDate());
  }

  // 表のセルを 1 個作って行に足す。data-df は差し替えテーマ用の目印。
  function cell(tr, name, cls) {
    const el = document.createElement("td");
    el.setAttribute("data-df", name);
    if (cls) el.className = cls;
    tr.appendChild(el);
    return el;
  }

  // 表を「○○がありません」の 1 行にする。
  function emptyRow(tbody, columns, message) {
    tbody.textContent = "";
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = columns;
    td.setAttribute("data-df", "empty-row");
    td.textContent = message;
    tr.appendChild(td);
    tbody.appendChild(tr);
  }

  // ------------------------------------------------------------ リザルトの画像
  //
  // 番号だけで頼む。見せてよいかと、プレイヤー名を隠すかは、サーバが決める。

  // 画像のあるプレイの行にする。place の先頭に印を付け、行を押すと大きく出す。
  function shotRow(tr, place, id) {
    const mark = document.createElement("button");
    mark.type = "button";
    mark.className = "df-shot-mark";
    mark.setAttribute("data-df", "shot-mark");
    mark.setAttribute("aria-label", "リザルト画像を開く");
    mark.textContent = "画像";
    place.insertBefore(mark, place.firstChild);
    tr.classList.add("df-has-shot");
    tr.addEventListener("click", function () { openShot(id); });
  }

  function openShot(id) {
    const base = "/shots/" + Number(id);
    const img = openImage(base + ".png", { note: "長押しで保存できます", failed: "画像を表示できません" });
    img.width = 1920;
    img.height = 1080;
    img.style.backgroundImage = 'url("' + base + '/small.jpg")';
  }

  // 画面いっぱいに出す。長押しで保存できるよう、ふつうの img のままにし、画像を押しても閉じない。
  // words は、下に出す文。loading（届くまで。省ける）、note（届いたら）、failed（届かないとき）。
  // extra は、画像が届いたら文の下に出す部品（省ける）。
  function openImage(src, words, extra) {
    const box = document.createElement("div");
    box.className = "df-shot";
    box.setAttribute("data-df", "shot");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "リザルト画像");

    const img = document.createElement("img");
    img.alt = "リザルト画像";
    const note = document.createElement("p");
    note.textContent = words.loading || words.note;
    if (extra) extra.hidden = true;
    img.addEventListener("load", function () {
      note.textContent = words.note;
      if (extra) extra.hidden = false;
    });
    img.addEventListener("error", function () {
      img.remove();
      note.textContent = words.failed;
    });
    img.src = src;

    const button = document.createElement("button");
    button.type = "button";
    button.className = "df-more";
    button.textContent = "閉じる";

    function close() {
      document.removeEventListener("keydown", onKey);
      box.remove();
    }
    function onKey(ev) { if (ev.key === "Escape") close(); }
    button.addEventListener("click", close);
    box.addEventListener("click", function (ev) { if (ev.target === box) close(); });
    document.addEventListener("keydown", onKey);

    box.append(img, note);
    if (extra) box.appendChild(extra);
    box.appendChild(button);
    document.body.appendChild(box);
    button.focus();
    return img;
  }

  // ------------------------------------------------------------ 表示する場面

  // URL に書く語と、state.changed の state の語
  const SCENES = { select: "選曲画面", play: "プレイ中", result: "プレイ終了", idle: "待機" };
  // 場面を選べない、スマホ用のページ（data-df-source の値）
  const PHONE_PAGES = ["tweet", "scores", "plays", "log"];

  // 表示する場面の state の並び。空なら、いつも表示する。知らない語は無視する
  function readScenes(show, auto) {
    const words = show ? show.split(",") : (auto === "select" ? ["select"] : []);
    return Object.keys(SCENES)
      .filter(function (word) { return words.includes(word); })
      .map(function (word) { return SCENES[word]; });
  }

  // 今、表示するか。**つながっていない間と、場面が分からない（null）間は、いつも表示する。**
  // 消えたままだと、切れていることに配信中に気付けない。
  function isShown(scenes, connected, state) {
    return !scenes.length || !connected || state == null || scenes.includes(state);
  }

  function pageScenes() {
    const root = document.querySelector('[data-df="root"]');
    if (!root || PHONE_PAGES.includes(root.dataset.dfSource)) return [];
    return readScenes(params.get("show"), params.get("auto"));
  }

  // ------------------------------------------------------------ 接続

  function connect(opts) {
    const onMessage = (opts && opts.onMessage) || function () {};
    const onOpen = (opts && opts.onOpen) || function () {};
    let ws = null;
    let reconnectDelay = 500;
    // **上限を短くしてある。** アプリを開き直したときや、設定を変えたときに、長く待たせない。
    // 相手は自分の PC（か LAN）なので、2 秒おきに叩いても負荷にならない。
    const maxDelay = 2000;
    const scenes = pageScenes();

    // 隠すときも透明にするだけで、受け取りと集計は続ける。state は、届いていなければ null
    function showFor(connected, state) {
      document.documentElement.classList.toggle("df-away", !isShown(scenes, connected, state));
    }

    function open() {
      setStatus("接続しています…", false);
      try {
        ws = new WebSocket(wsUrl);
      } catch (e) {
        setStatus("未接続（接続失敗: " + e.message + "）", false);
        schedule();
        return;
      }
      ws.onopen = function () {
        reconnectDelay = 500;
        setStatus("接続済み", true);
        try { onOpen(api); } catch (e) { /* noop */ }
      };
      ws.onmessage = function (ev) {
        let msg;
        try { msg = JSON.parse(ev.data); } catch (e) { return; }
        try { onMessage(msg, api); } catch (e) { console.error(e); }
        if (msg.type === "state.changed") showFor(true, (msg.payload || {}).state);
      };
      ws.onerror = function () { setStatus("未接続（エラー）", false); };
      ws.onclose = function () {
        showFor(false, null);
        setStatus("未接続（" + (reconnectDelay / 1000) + "秒後に再接続）", false);
        schedule();
      };
    }

    function schedule() {
      setTimeout(open, reconnectDelay);
      reconnectDelay = Math.min(maxDelay, reconnectDelay * 2);
    }

    const api = {
      send: function (typeName, payload) {
        if (!ws || ws.readyState !== WebSocket.OPEN) return false;
        ws.send(JSON.stringify({
          type: typeName,
          ts: new Date().toISOString(),
          schema: "v1",
          payload: payload || {},
        }));
        return true;
      },
    };

    open();
    return api;
  }

  global.Donderfolio = {
    connect: connect,
    readScenes: readScenes,
    isShown: isShown,
    text: text,
    cell: cell,
    emptyRow: emptyRow,
    query: query,
    intQuery: intQuery,
    num: num,
    duration: duration,
    askDay: askDay,
    JUDGE_KEYS: JUDGE_KEYS,
    JUDGE_LABELS: JUDGE_LABELS,
    judgeTotal: judgeTotal,
    stackedBar: stackedBar,
    barRow: barRow,
    tile: tile,
    COURSE_CLASS: COURSE_CLASS,
    courseClass: courseClass,
    courseLabel: courseLabel,
    courseCell: courseCell,
    shortCourse: shortCourse,
    shortTitle: shortTitle,
    PLAY_COLUMNS: PLAY_COLUMNS,
    playRow: playRow,
    CROWN_CLASS: CROWN_CLASS,
    CROWN_NAMES: CROWN_NAMES,
    crownClass: crownClass,
    crownIcon: crownIcon,
    crownCell: crownCell,
    scoreCell: scoreCell,
    updateCell: updateCell,
    gainText: gainText,
    shortTime: shortTime,
    clockTime: clockTime,
    shortDate: shortDate,
    shotRow: shotRow,
    openImage: openImage,
  };
})(window);
