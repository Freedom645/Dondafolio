// /input/ — キー入力（ドン / カッ）を太鼓と流れる音符で見せる
//
// サーバの input.hit（1 打ごとに 1 通、side = kl / dl / dr / kr）を受けて、
//   - 左の太鼓の、叩いた側の面（ドン）か縁（カッ）を光らせる
//   - 判定枠から音符を出して右へ流す。左右ほぼ同時のドン（カッ）は大音符にする
// 設定で「入力表示を使用する」をオンにしたときだけ、選んだ場面（初期値はプレイ中だけ）で届く。
// 図形はすべて canvas に自前で描く（画像ファイルは使わない）。
//
// **性能のための決まりごと**（OBS のブラウザソースは常時動き、重いと配信全体がカクつく）:
//   - **毎コマの描画は drawImage と clearRect だけ。** 円・パスの塗り・文字は、起動時に
//     1 度だけ部品（スプライト）の canvas に描いておき、それを貼る。パスの塗りや文字の
//     描画は GPU プロセスの負荷が高く、音符が重なるほど増えて OBS 全体を巻き込むため
//   - 動かない絵（レーン・判定枠・太鼓）も 1 枚の部品にしておく。打/秒の文字も部品で、
//     **文字が変わったときだけ**作り直す
//   - 見える canvas は 1 枚だけ。重ねると合成の手間が増える（実測でかえって重くなった）
//   - 描くのは何かが動いている間だけ。止まったら requestAnimationFrame を止める
//   - 音符は配列を使い回す（1 打ごとに DOM も配列も作らない）。上限 MAX_NOTES
//   - 貼る位置はデバイスピクセルに丸める（端数の位置だと貼るたびに補間が入る）
//
//   ?w=400&h=140    大きさ（CSS ピクセル）
//   ?speed=400      音符の流れる速さ（px/秒）
//   ?dir=left       音符を左へ流す（太鼓は右に置く）
//   ?split=1        音符を左右別に出す。叩いた側の半分は濃く、反対の半分は半透明にする。
//                   大音符は全体を濃く描く。左右は手の左右で、?dir=left でも入れ替えない。
//                   左右別の部品は、指定したときだけ起動時に作る
//   ?bg=1           背景を塗る（既定は透明）
//   ?status=0       接続状態の行を消す
(function () {
  "use strict";

  const W = clamp(Donderfolio.intQuery("w", 400), 240, 2000);
  const H = clamp(Donderfolio.intQuery("h", 140), 80, 600);
  const SPEED = clamp(Donderfolio.intQuery("speed", 400), 60, 4000);
  const LEFTWARD = Donderfolio.query("dir", "right") === "left";
  const SPLIT = Donderfolio.query("split", "0") === "1";
  const BG = Donderfolio.query("bg", "0") === "1";
  if (Donderfolio.query("status", "1") === "0") {
    document.querySelector('[data-df="root"]').classList.add("df-no-status");
  }

  const MAX_NOTES = 64;
  const BIG_WINDOW = 40;       // ms。左右がこの間に揃えば大音符
  const FLASH_MS = 140;
  const RATE_WINDOW = 1000;    // 打/秒を数える幅

  const FAINT_ALPHA = 0.3;     // ?split=1 で、叩いていない側の半分の不透明度

  const COLOR_DON = "#ff4a32";
  const COLOR_KA = "#2eb4e6";

  const dpr = Math.max(1, Math.min(window.devicePixelRatio || 1, 3));

  // 配置。太鼓 → 判定枠 → レーン
  const cy = H / 2;
  const drumR = Math.min(H * 0.38, 56);
  const drumX = LEFTWARD ? W - drumR - 14 : drumR + 14;
  const judgeX = LEFTWARD ? drumX - drumR - 34 : drumX + drumR + 34;
  const noteR = Math.min(H * 0.16, 22);
  const laneTop = cy - noteR * 1.6;
  const laneH = noteR * 3.2;

  // ------------------------------------------------------------ canvas

  function setup(canvas) {
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    canvas.style.width = W + "px";
    canvas.style.height = H + "px";
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    return g;
  }

  const ctx = setup(document.querySelector('[data-df="canvas"]'));
  // 見えない canvas。動かない絵と文字を描いておき、毎コマ貼る
  const bgLayer = document.createElement("canvas");
  const bgCtx = setup(bgLayer);
  const TEXT_H = 24;
  const textLayer = document.createElement("canvas");
  textLayer.width = Math.round(W * dpr);
  textLayer.height = Math.round(TEXT_H * dpr);
  const textCtx = textLayer.getContext("2d");
  textCtx.setTransform(dpr, 0, 0, dpr, 0, 0);

  // 部品（スプライト）用の canvas。大きさは CSS ピクセル、中身はデバイスピクセル
  function sprite(w, h, paint) {
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.ceil(w * dpr));
    c.height = Math.max(1, Math.ceil(h * dpr));
    const g = c.getContext("2d");
    g.scale(dpr, dpr);
    paint(g);
    return { img: c, w: c.width / dpr, h: c.height / dpr };
  }

  function circle(g, x, y, r, fill, stroke, lw) {
    g.beginPath();
    g.arc(x, y, r, 0, Math.PI * 2);
    if (fill) { g.fillStyle = fill; g.fill(); }
    if (stroke) { g.lineWidth = lw; g.strokeStyle = stroke; g.stroke(); }
  }

  // デバイスピクセルに丸める
  function snap(v) { return Math.round(v * dpr) / dpr; }

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  // ------------------------------------------------------------ 部品

  // 音符。縁の黒（r + 3）まで入る正方形に、中心を合わせて描く
  function noteSprite(kind, big) {
    const r = big ? noteR * 1.45 : noteR;
    const R = r + 3;
    const s = sprite(R * 2 + 2, R * 2 + 2, function (g) {
      const c = R + 1;
      circle(g, c, c, R, "#111");
      circle(g, c, c, r, "#fff");
      circle(g, c, c, r * 0.8, kind === "don" ? COLOR_DON : COLOR_KA);
    });
    s.r = r;
    return s;
  }
  const NOTE_SPRITES = {
    don: noteSprite("don", false), donBig: noteSprite("don", true),
    ka: noteSprite("ka", false), kaBig: noteSprite("ka", true),
  };

  // 叩いた側の半分だけが濃い音符。円ごとに薄くすると下の円が透けるので、描き上がった絵を半分ずつ写す
  function splitSprite(whole, left) {
    const img = whole.img;
    const size = (whole.r + 3) * 2 + 2;              // noteSprite と同じ大きさ
    const mid = Math.round(size / 2 * dpr);          // 継ぎ目が出ないよう、デバイスピクセルの境目で分ける
    const s = sprite(size, size, function (g) {
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.globalAlpha = left ? 1 : FAINT_ALPHA;
      g.drawImage(img, 0, 0, mid, img.height, 0, 0, mid, img.height);
      g.globalAlpha = left ? FAINT_ALPHA : 1;
      g.drawImage(img, mid, 0, img.width - mid, img.height, mid, 0, img.width - mid, img.height);
    });
    s.r = whole.r;
    return s;
  }
  if (SPLIT) {
    NOTE_SPRITES.donLeft = splitSprite(NOTE_SPRITES.don, true);
    NOTE_SPRITES.donRight = splitSprite(NOTE_SPRITES.don, false);
    NOTE_SPRITES.kaLeft = splitSprite(NOTE_SPRITES.ka, true);
    NOTE_SPRITES.kaRight = splitSprite(NOTE_SPRITES.ka, false);
  }

  // 音符に使う部品の名前。side は先に叩いた側（kl / dl / dr / kr）
  function noteSpriteName(kind, side, big, split) {
    const don = kind === "don";
    if (big) return don ? "donBig" : "kaBig";
    if (!split) return don ? "don" : "ka";
    if (side === "dl" || side === "kl") return don ? "donLeft" : "kaLeft";
    return don ? "donRight" : "kaRight";
  }

  // 太鼓の光る部分（片側の面か縁）。太鼓と同じ大きさの正方形に描き、太鼓に重ねて貼る
  const DRUM_BOX = drumR * 2 + 4;
  function halfSprite(left, ring, color) {
    return sprite(DRUM_BOX, DRUM_BOX, function (g) {
      const c = DRUM_BOX / 2;
      g.beginPath();
      const a0 = left ? Math.PI / 2 : -Math.PI / 2;
      const a1 = left ? Math.PI * 1.5 : Math.PI / 2;
      if (ring) {
        g.arc(c, c, drumR, a0, a1);
        g.arc(c, c, drumR * 0.72, a1, a0, true);
      } else {
        g.moveTo(c, c);
        g.arc(c, c, drumR * 0.68, a0, a1);
      }
      g.closePath();
      g.fillStyle = color;
      g.fill();
    });
  }
  // **太鼓が右にあるとき（?dir=left）も、左手は左**。画面の左右と手の左右を合わせる
  const FLASH_SPRITES = {
    kl: halfSprite(true, true, COLOR_KA),
    kr: halfSprite(false, true, COLOR_KA),
    dl: halfSprite(true, false, COLOR_DON),
    dr: halfSprite(false, false, COLOR_DON),
  };
  const SIDES = ["kl", "kr", "dl", "dr"];   // 縁を先、面を後に重ねる
  const drumLeft = snap(drumX - DRUM_BOX / 2);
  const drumTop = snap(cy - DRUM_BOX / 2);

  // ------------------------------------------------------------ 動かない絵

  function drawStatic() {
    const g = bgCtx;
    g.clearRect(0, 0, W, H);
    if (BG) { g.fillStyle = "#202024"; g.fillRect(0, 0, W, H); }
    // レーン
    g.fillStyle = "rgba(0,0,0,0.45)";
    const x0 = LEFTWARD ? 0 : judgeX - noteR * 1.6;
    const x1 = LEFTWARD ? judgeX + noteR * 1.6 : W;
    g.fillRect(x0, laneTop, x1 - x0, laneH);
    circle(g, judgeX, cy, noteR * 1.25, null, "rgba(255,255,255,0.55)", 2);   // 判定枠
    circle(g, judgeX, cy, noteR * 0.9, null, "rgba(255,255,255,0.25)", 1.5);
    // 太鼓
    circle(g, drumX, cy, drumR, "#3a2a20", "#111", 3);            // 縁
    circle(g, drumX, cy, drumR * 0.70, "#f3e6c8", "#111", 2);     // 面
    g.beginPath();                                                 // 真ん中の線
    g.moveTo(drumX, cy - drumR); g.lineTo(drumX, cy + drumR);
    g.strokeStyle = "rgba(0,0,0,0.35)"; g.lineWidth = 1.5; g.stroke();
  }

  // ------------------------------------------------------------ 状態

  // 音符の使い回し。{alive, kind("don"|"ka"), big, t0, side}
  const notes = [];
  for (let i = 0; i < MAX_NOTES; i++) notes.push({ alive: false, kind: "", big: false, t0: 0, side: "" });
  let nextNote = 0;
  const flash = { kl: -1e9, dl: -1e9, dr: -1e9, kr: -1e9 };
  const recent = [];           // 打/秒のための時刻（古いものから捨てる）
  let total = 0;
  let running = false;
  let drawnLast = true;        // 前のコマで音符か光を描いたか（消すために 1 度描き直す要否）
  let shownText = null;        // いま文字の部品に描いてある文字

  function hit(side, now) {
    flash[side] = now;
    total++;
    recent.push(now);
    const kind = (side === "dl" || side === "dr") ? "don" : "ka";
    // 直前の同じ色の音符が反対側で BIG_WINDOW 以内なら、大音符にまとめる
    const prev = notes[(nextNote + MAX_NOTES - 1) % MAX_NOTES];
    if (prev.alive && !prev.big && prev.kind === kind && prev.side !== side &&
        now - prev.t0 <= BIG_WINDOW) {
      prev.big = true;
    } else {
      const n = notes[nextNote];
      n.alive = true; n.kind = kind; n.big = false; n.t0 = now; n.side = side;
      nextNote = (nextNote + 1) % MAX_NOTES;
    }
    if (!running) {
      running = true;
      requestAnimationFrame(frame);
    }
  }

  // ------------------------------------------------------------ 毎コマ

  // 音符を 1 つ貼る。画面の外へ出たら false（使い終わり）
  function drawNote(n, now) {
    const s = NOTE_SPRITES[noteSpriteName(n.kind, n.side, n.big, SPLIT)];
    const x = judgeX + (LEFTWARD ? -1 : 1) * (now - n.t0) / 1000 * SPEED;
    if ((LEFTWARD && x < -s.w) || (!LEFTWARD && x > W + s.w)) {
      n.alive = false;
      return false;
    }
    ctx.drawImage(s.img, snap(x - s.w / 2), snap(cy - s.h / 2), s.w, s.h);
    return true;
  }

  // 打/秒と合計の文字。**変わったときだけ部品を描き直し、true を返す**
  function updateRate(now) {
    while (recent.length && now - recent[0] > RATE_WINDOW) recent.shift();
    const text = recent.length + " 打/秒   合計 " + total;
    if (text === shownText) return false;
    shownText = text;
    const g = textCtx;
    g.clearRect(0, 0, W, TEXT_H);
    g.font = "bold 13px sans-serif";
    g.textBaseline = "top";
    g.textAlign = LEFTWARD ? "left" : "right";
    g.lineWidth = 3;
    g.strokeStyle = "#000";
    const x = LEFTWARD ? 6 : W - 6;
    g.strokeText(text, x, 4);
    g.fillStyle = "#fff";
    g.fillText(text, x, 4);
    return true;
  }

  function anyLit(now) {
    for (let i = 0; i < SIDES.length; i++) {
      if (now - flash[SIDES[i]] < FLASH_MS) return true;
    }
    return false;
  }

  function anyNote() {
    for (let i = 0; i < MAX_NOTES; i++) {
      if (notes[i].alive) return true;
    }
    return false;
  }

  // 1 コマ描く。音符か光が残っていれば true
  function draw(now) {
    ctx.clearRect(0, 0, W, H);
    ctx.drawImage(bgLayer, 0, 0, W, H);
    let moving = false;
    // 古い順に描いて、新しい音符（判定枠の側）を上に重ねる
    for (let k = 0; k < MAX_NOTES; k++) {
      const n = notes[(nextNote + k) % MAX_NOTES];
      if (n.alive && drawNote(n, now)) moving = true;
    }
    let lit = false;
    for (let i = 0; i < SIDES.length; i++) {
      const a = 1 - (now - flash[SIDES[i]]) / FLASH_MS;
      if (a <= 0) continue;
      lit = true;
      ctx.globalAlpha = Math.min(1, a);
      const s = FLASH_SPRITES[SIDES[i]];
      ctx.drawImage(s.img, drumLeft, drumTop, s.w, s.h);
    }
    ctx.globalAlpha = 1;
    ctx.drawImage(textLayer, 0, 0, W, TEXT_H);
    return moving || lit;
  }

  function frame(now) {
    const textChanged = updateRate(now);
    // 音符も光も無く、文字も変わらないコマは描き直さない（打/秒が 0 に戻るのを待つ間）
    if (drawnLast || textChanged || anyNote() || anyLit(now)) {
      drawnLast = draw(now);
    }
    // **動くものが無くなったら回すのをやめる**（最後に描いた止まった絵が残る）
    if (drawnLast || recent.length > 0) {
      requestAnimationFrame(frame);
    } else {
      running = false;
    }
  }

  Donderfolio.connect({
    onMessage: function (msg) {
      if (msg.type === "input.hit") {
        const side = (msg.payload || {}).side;
        if (side in flash) hit(side, performance.now());
      }
    },
  });
  drawStatic();
  updateRate(performance.now());
  draw(performance.now());
})();
