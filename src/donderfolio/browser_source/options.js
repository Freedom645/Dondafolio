// 各ページの URL に付けられる値の表と、URL の組み立て・読み取り。画面の部品は settings.js が作る。
//
// **ページに値を足したら、ここにも足す。** 名前と初期値が app.js と違うと、テストが失敗する。
// どのページでも使える theme と ws は、表に入れない。
(function (global) {
  "use strict";

  // width と height は、OBS のソースに入れる大きさの目安。
  // options の 1 件は、URL の名前（name）、言葉（label）、app.js と同じ初期値（initial）と、部品の種類（kind）
  //   check   チェックボックス。付けたときが on、外したときが off の値。null は、URL に何も付けないこと
  //   choice  選択肢。choices は [値, 言葉] の並び
  //   number  整数。min と max は範囲
  //   date    日付。YYYY-MM-DD
  // テストが JSON として読むので、表の中にコメントを書かない
  const PAGES = {
    "keycount": { width: 400, height: 520, options: [
      { name: "bars", kind: "check", label: "プレイごとの内訳も出す", initial: "1", on: "1", off: "0" },
      { name: "plays", kind: "number", label: "内訳を出すプレイの数", initial: 8, min: 0, max: 999 },
    ] },
    "input": { width: 400, height: 160, options: [
      { name: "w", kind: "number", label: "幅", initial: 400, min: 240, max: 2000 },
      { name: "h", kind: "number", label: "高さ", initial: 140, min: 80, max: 600 },
      { name: "speed", kind: "number", label: "音符の流れる速さ（1 秒に進む画素の数）", initial: 400, min: 60, max: 4000 },
      { name: "dir", kind: "choice", label: "音符の流れる向き", initial: "right",
        choices: [["right", "右へ流す"], ["left", "左へ流す（太鼓は右）"]] },
      { name: "split", kind: "check", label: "音符の、叩いた側の半分を濃くする", initial: "0", on: "1", off: "0" },
      { name: "bg", kind: "check", label: "背景を塗る", initial: "0", on: "1", off: "0" },
      { name: "status", kind: "check", label: "「接続済み」などの状態を出す", initial: "1", on: "1", off: "0" },
    ] },
    "now-playing": { width: 400, height: 160, options: [] },
    "song-history": { width: 400, height: 440, options: [
      { name: "rows", kind: "number", label: "過去のプレイの行数（0 なら出さない）", initial: 5, min: 0, max: 50 },
    ] },
    "recent": { width: 400, height: 400, options: [] },
    "today": { width: 400, height: 1100, options: [
      { name: "filter", kind: "check", label: "更新したものだけを出す", initial: "all", on: "updated", off: "all" },
      { name: "rows", kind: "number", label: "表に出す行数", initial: 30, min: 1, max: 999 },
      { name: "date", kind: "date", label: "出す日（空なら、いまのプレイ日）", initial: null },
    ] },
    "today-stats": { width: 400, height: 760, options: [
      { name: "days", kind: "number", label: "日別の打数を出す日数", initial: 7, min: 1, max: 90 },
      { name: "date", kind: "date", label: "出す日（空なら、いまのプレイ日）", initial: null },
      { name: "auto", kind: "check", label: "選曲画面のときだけ表示する", initial: null, on: "select", off: null },
    ] },
    "tweet": { width: 400, height: 640, options: [
      { name: "from", kind: "date", label: "はじめに出す範囲の始まり（終わりと両方を選ぶ）", initial: "" },
      { name: "to", kind: "date", label: "はじめに出す範囲の終わり", initial: "" },
    ] },
    "scores": { width: 400, height: 800, options: [
      { name: "sort", kind: "choice", label: "はじめの並び", initial: "star",
        choices: [["star", "★順"], ["score", "スコア順"], ["crown", "王冠順"], ["play_count", "プレイ回数順"], ["title", "曲名順"]] },
      { name: "course", kind: "choice", label: "はじめに出す難易度", initial: "",
        choices: [["", "すべて"], ["0", "かんたん"], ["1", "ふつう"], ["2", "むずかしい"], ["3", "おに"], ["4", "おに(裏)"]] },
      { name: "limit", kind: "number", label: "1 回に読む件数", initial: 50, min: 1, max: 200 },
    ] },
    "plays": { width: 400, height: 800, options: [] },
    "log": { width: 400, height: 640, options: [
      { name: "lines", kind: "number", label: "残す行数", initial: 300, min: 1, max: 300 },
    ] },
  };

  // 表に入れず、貼り付けた URL にあれば、書かれたまま残すもの
  const KEPT = ["theme", "ws"];
  // /input/ で、絵の下に出る状態の行の高さ
  const STATUS_HEIGHT = 20;

  // 初期値を、部品と URL で使う文字列にしたもの。何も付けないときは空
  function initialText(option) {
    return option.initial === null ? "" : String(option.initial);
  }

  function initialValues(page) {
    const values = {};
    PAGES[page].options.forEach(function (o) { values[o.name] = initialText(o); });
    return values;
  }

  function isDate(text) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
    const day = new Date(text + "T00:00:00Z");
    return !isNaN(day.getTime()) && day.toISOString().slice(0, 10) === text;
  }

  // 使える値なら、そろえた文字列を返す。知らない値や、範囲の外の値なら null。空は、初期値と同じ
  function accept(option, text) {
    if (text === "") return initialText(option);
    if (option.kind === "number") {
      if (!/^\d{1,9}$/.test(text)) return null;
      const number = parseInt(text, 10);
      return number >= option.min && number <= option.max ? String(number) : null;
    }
    if (option.kind === "date") return isDate(text) ? text : null;
    const known = option.kind === "check" ? [option.on, option.off]
      : option.choices.map(function (choice) { return choice[0]; });
    return known.includes(text) ? text : null;
  }

  // URL の ? から後ろ。初期値と同じ値は入れない。使えない値も入れない。kept は、書かれたまま後ろに付ける
  function buildQuery(page, values, kept) {
    const parts = [];
    PAGES[page].options.forEach(function (o) {
      const value = accept(o, values[o.name]);
      if (value !== null && value !== initialText(o)) parts.push(o.name + "=" + encodeURIComponent(value));
    });
    const all = parts.concat(kept || []);
    return all.length ? "?" + all.join("&") : "";
  }

  // 前に作った URL を読む。ページの URL でなければ null。
  // values は全部の値、kept は theme と ws、unused は使わなかったもの、origin はホストとポート
  function parseUrl(text) {
    const trimmed = text.trim();
    let url;
    try {
      url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : "http://" + trimmed);
    } catch (e) {
      return null;
    }
    const path = url.pathname.match(/^\/([^/]+)(?:\/(?:index\.html)?)?$/);
    if (url.protocol !== "http:" || !path || !Object.keys(PAGES).includes(path[1])) return null;

    const page = path[1];
    const result = { page: page, values: initialValues(page), kept: [], unused: [], origin: url.origin };
    const seen = new Set();
    url.search.slice(1).split("&").forEach(function (part) {
      const pair = Array.from(new URLSearchParams(part))[0];
      if (!pair) return;
      const name = pair[0];
      if (KEPT.includes(name)) {
        result.kept.push(part);
        return;
      }
      const option = PAGES[page].options.find(function (o) { return o.name === name; });
      // 同じ名前が 2 つあるとき、ページは先のものを使う
      const value = option && !seen.has(name) ? accept(option, pair[1]) : null;
      seen.add(name);
      if (value === null) result.unused.push(name + "=" + pair[1]);
      else result.values[name] = value;
    });
    return result;
  }

  // OBS のソースに入れる幅と高さの目安
  function sizeOf(page, values) {
    if (page !== "input") return { width: PAGES[page].width, height: PAGES[page].height };
    const used = {};
    PAGES.input.options.forEach(function (o) { used[o.name] = accept(o, values[o.name]) || initialText(o); });
    return { width: Number(used.w), height: Number(used.h) + (used.status === "0" ? 0 : STATUS_HEIGHT) };
  }

  // `/addresses.json` から、URL のホストの選択肢を作る。base は「http://…/」
  function hostChoices(info) {
    const own = info.urls.find(function (url) { return !info.lan_urls.includes(url); });
    const many = info.lan_urls.length > 1;
    const lan = info.lan_urls.map(function (url) {
      return { base: url, label: "ほかの PC・スマホで使う" + (many ? "（" + new URL(url).hostname + "）" : "") };
    });
    return (own ? [{ base: own, label: "この PC の OBS で使う" }] : []).concat(lan);
  }

  global.DonderfolioOptions = {
    PAGES: PAGES,
    initialText: initialText,
    initialValues: initialValues,
    accept: accept,
    buildQuery: buildQuery,
    parseUrl: parseUrl,
    sizeOf: sizeOf,
    hostChoices: hostChoices,
  };
})(globalThis);
