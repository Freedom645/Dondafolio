// ページの一覧に「設定」を足す。値を選ぶと、URL とプレビューを作り直す。値の表と URL の組み立ては options.js。
//
// 作った URL は保存しない。OBS に貼ったものを「作った URL を貼り付けて直す」に貼れば、続きから直せる。
// ホストは `/addresses.json` の値だけを使う。貼り付けた URL のホストは使わない。
(function (global) {
  "use strict";

  const Options = global.DonderfolioOptions;
  const PREVIEW_WAIT = 300;   // 数を打っている間に、プレビューを何度も読み直さない（ミリ秒）

  function make(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  function button(label, onClick) {
    const el = make("button", "", label);
    el.type = "button";
    el.addEventListener("click", onClick);
    return el;
  }

  function select(choices) {
    const el = make("select");
    choices.forEach(function (choice) {
      const item = make("option", "", choice[1]);
      item.value = choice[0];
      el.append(item);
    });
    return el;
  }

  // 場面を選ぶ部品。read と write は、コンマで並べた文字列でやり取りする
  function sceneField(option, onChange) {
    const row = make("div", "field scenes");
    row.setAttribute("role", "group");
    row.setAttribute("aria-label", option.label);
    row.append(make("span", "", option.label));
    const boxes = option.choices.map(function (choice) {
      const label = make("label");
      const control = make("input");
      control.type = "checkbox";
      control.value = choice[0];
      control.addEventListener("change", onChange);
      label.append(control, make("span", "", choice[1]));
      row.append(label);
      return control;
    });
    return {
      option: option,
      row: row,
      read: function () {
        return boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }).join(",");
      },
      write: function (text) {
        boxes.forEach(function (b) { b.checked = text.split(",").includes(b.value); });
      },
    };
  }

  // 値 1 つの部品。read と write は、URL に書く文字列でやり取りする
  function field(option, onChange) {
    if (option.kind === "scenes") return sceneField(option, onChange);
    const row = make("label", "field");
    let control;
    if (option.kind === "check") {
      control = make("input");
      control.type = "checkbox";
      row.append(control, make("span", "", option.label));
    } else {
      control = option.kind === "choice" ? select(option.choices) : make("input");
      const range = option.kind === "number" ? "（" + option.min + "〜" + option.max + "）" : "";
      if (option.kind !== "choice") control.type = option.kind;
      if (option.kind === "number") {
        control.min = option.min;
        control.max = option.max;
      }
      row.append(make("span", "", option.label + range), control);
    }
    control.addEventListener(option.kind === "number" ? "input" : "change", onChange);
    return {
      option: option,
      row: row,
      read: function () {
        if (option.kind === "check") return (control.checked ? option.on : option.off) || "";
        // 数として読めない字を打った欄は、値が空になる。空けた欄と分ける
        if (control.validity && control.validity.badInput) return "?";
        return control.value;
      },
      write: function (text) {
        if (option.kind === "check") control.checked = text === option.on;
        else control.value = text;
      },
    };
  }

  // 1 ページ分の「設定」。details を閉じている間は、プレビューを読み込まない
  function createPanel(page, hosts, firstHost) {
    const box = make("details", "settings");
    const body = make("div", "settings-body");
    box.append(make("summary", "", "設定"), body);

    let kept = [];
    let timer = null;
    let shown = null;       // プレビューに出している URL
    const notes = make("div", "notes");
    notes.setAttribute("role", "status");
    const keptNote = make("p", "warn");
    const invalid = make("p", "warn");
    const fields = Options.PAGES[page].options.map(function (o) { return field(o, update); });

    const host = select(hosts.map(function (h) { return [h.base, h.label]; }));
    host.value = firstHost;
    host.addEventListener("change", update);
    const hostRow = make("label", "field");
    hostRow.append(make("span", "", "使う場所"), host);
    hostRow.hidden = hosts.length < 2;

    const url = make("input", "url");
    url.type = "text";
    url.readOnly = true;
    url.setAttribute("aria-label", "作った URL");
    const copied = make("p", "hint");
    copied.setAttribute("role", "status");
    const open = make("a", "", "開く");
    open.target = "_blank";
    open.rel = "noopener";
    const buttons = make("div", "buttons");
    buttons.append(button("URL をコピー", copy), open, button("初期値に戻す", reset));
    const size = make("p", "hint");
    const preview = make("div", "preview");

    body.append(notes);
    if (!fields.length) body.append(make("p", "hint", "このページには、選べる値がありません。"));
    fields.forEach(function (f) { body.append(f.row); });
    body.append(hostRow, invalid, url, buttons, copied, keptNote, size,
      make("p", "hint", "プレビュー" + (Options.hasScenes(page) ? "（選んだ場面に関係なく、いつも表示します）" : "")), preview);

    function values() {
      const result = {};
      fields.forEach(function (f) { result[f.option.name] = f.read(); });
      return result;
    }

    function write(chosen) {
      fields.forEach(function (f) { f.write(chosen[f.option.name]); });
    }

    function update() {
      const now = values();
      url.value = host.value + page + "/" + Options.buildQuery(page, now, kept);
      open.href = url.value;
      copied.textContent = "";

      const wrong = fields.filter(function (f) { return Options.accept(f.option, now[f.option.name]) === null; });
      invalid.textContent = wrong.length
        ? "使えない値なので、URL に入れていません: " + wrong.map(function (f) { return f.option.label; }).join("、") : "";
      keptNote.textContent = kept.length
        ? "URL に書かれていた theme と ws は、そのまま残しています。プレビューには使いません。" : "";

      const wanted = Options.sizeOf(page, now);
      size.textContent = "OBS のソースの大きさの目安: 幅 " + wanted.width + "、高さ " + wanted.height +
        (page === "input" ? "" : "（高さは、出す行の数に合わせて変えてください）");

      clearTimeout(timer);
      if (box.open) timer = setTimeout(showPreview, shown === null ? 0 : PREVIEW_WAIT);
    }

    // プレビューは、このページと同じ場所から読む。theme と ws は、よそへ読みに行くことがあるので付けない。
    // show も付けない。監視していないと `待機` なので、付けると空白になることがある
    function showPreview() {
      if (!box.open) return;
      const now = values();
      const src = "./" + page + "/" + Options.buildQuery(page, Object.assign({}, now, { show: "" }), []);
      if (src === shown) return;
      shown = src;
      const wanted = Options.sizeOf(page, now);
      // src を書き換えると「戻る」の履歴が増えるので、作り直す
      const frame = make("iframe");
      frame.title = "プレビュー";
      frame.width = wanted.width;
      frame.height = wanted.height;
      frame.src = src;
      preview.replaceChildren(frame);
    }

    function removePreview() {
      clearTimeout(timer);
      shown = null;
      preview.replaceChildren();
    }

    async function copy() {
      try {
        await navigator.clipboard.writeText(url.value);
        copied.textContent = "コピーしました";
      } catch (e) {
        // http://192.168.x.x で開くと、ブラウザが書き込みを許さない
        url.focus();
        url.select();
        copied.textContent = "自動でコピーできません。上の URL を選んであるので、手でコピーしてください。";
      }
    }

    function reset() {
      notes.replaceChildren();
      write(Options.initialValues(page));
      update();
    }

    // 貼り付けた URL の値を入れて開く。pasted は parseUrl の結果
    function load(pasted) {
      const messages = [];
      const known = hosts.find(function (h) { return new URL(h.base).origin === pasted.origin; });
      const name = new URL(pasted.origin);
      if (known) {
        host.value = known.base;
      } else if (name.hostname === "localhost" && name.port === new URL(hosts[0].base).port) {
        host.value = hosts[0].base;
      } else {
        messages.push("URL の " + name.host + " は、今の Donderfolio のアドレスと違うので、使いません。");
      }
      if (pasted.unused.length) {
        messages.push("知らない値か、範囲の外の値なので、使いません: " + pasted.unused.join("、"));
      }
      notes.replaceChildren(...messages.map(function (text) { return make("p", "warn", text); }));
      kept = pasted.kept;
      write(pasted.values);
      box.open = true;
      update();
      box.scrollIntoView({ block: "nearest" });
    }

    box.addEventListener("toggle", function () {
      if (box.open) showPreview();
      else removePreview();
    });
    write(Options.initialValues(page));
    update();
    return { box: box, load: load };
  }

  // 一覧の各ページに「設定」を足す。info は `/addresses.json` の中身
  function start(info) {
    const hosts = Options.hostChoices(info);
    if (!hosts.length) return;
    // ほかの PC から開いているなら、はじめから、そのアドレスを選んでおく
    const here = hosts.find(function (h) { return new URL(h.base).origin === location.origin; }) || hosts[0];
    const panels = {};
    Object.keys(Options.PAGES).forEach(function (page) {
      panels[page] = createPanel(page, hosts, here.base);
      document.querySelector('a[href="./' + page + '/"]').parentElement.append(panels[page].box);
    });

    const pasted = document.getElementById("pasted");
    const message = document.getElementById("pasted-message");
    pasted.addEventListener("input", function () {
      message.textContent = "";
      if (!pasted.value.trim()) return;
      const found = Options.parseUrl(pasted.value);
      if (found) panels[found.page].load(found);
      else message.textContent = "Donderfolio のページの URL ではないので、何も変えていません。";
    });
    document.getElementById("fix").hidden = false;
  }

  global.DonderfolioSettings = { start: start };
})(globalThis);
