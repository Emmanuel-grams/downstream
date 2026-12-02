// The film, frame by frame: draw(ctx, t) gives what's seen at t seconds. Nothing depends on the clock.
const W = 1280, H = 720, FPS = 24, D = 1.5;              // D: the windows were filmed at 150%
const FONT = '"Segoe UI Variable Display", "Segoe UI", sans-serif';
const BG = '#0b0d14', INK = '#f3f5fb', MUTED = '#9aa3b8';
const GRAD = ['#8b5cf6', '#4d7dff', '#22d3ee'];
const pad = n => String(n).padStart(3, '0');
const I = {};                                            // the footage

const load = (key, src) => new Promise((ok, no) => {
  const im = new Image(); im.onload = () => { I[key] = im; ok(); }; im.onerror = () => no(src); im.src = src;
});

const LOGO = parts => 'data:image/svg+xml,' + encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="640" height="640" viewBox="0 0 48 48">
<defs><linearGradient id="g1" gradientUnits="userSpaceOnUse" x1="18" y1="3" x2="18" y2="33"><stop offset="0" stop-color="#4d8aff"/><stop offset=".5" stop-color="#3b6ff5"/><stop offset="1" stop-color="#3059de"/></linearGradient>
<linearGradient id="g2" gradientUnits="userSpaceOnUse" x1="9.88" y1="16" x2="26.12" y2="45"><stop offset="0" stop-color="#9b78ff"/><stop offset=".5" stop-color="#7c4dff"/><stop offset="1" stop-color="#6539ea"/></linearGradient>
<linearGradient id="g5" gradientUnits="userSpaceOnUse" x1="41" y1="19" x2="20" y2="42"><stop offset="0" stop-color="#38d0f4"/><stop offset=".55" stop-color="#0a94da"/><stop offset="1" stop-color="#0b7cc6"/></linearGradient>
<filter id="f3" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="-.5" stdDeviation="1.2" flood-color="#0b1240" flood-opacity=".34"/></filter>
<filter id="f6" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="0" stdDeviation="1.5" flood-color="#0b1240" flood-opacity=".45"/></filter>
<clipPath id="c4"><rect x="18.6" y="2.6" width="10.8" height="32" rx="2"/></clipPath>
<clipPath id="c7"><path d="M3.2 24.4 11.4 16.2 32.2 37 24 45.2Z"/><rect x="18.6" y="2.6" width="10.8" height="32" rx="2"/></clipPath></defs>${parts}</svg>`);
const SHAFT = '<rect x="18.6" y="2.6" width="10.8" height="32" rx="2" fill="url(#g1)"/>';
const VIOLET = '<path d="M5.2 24.4 11.4 18.2 30.2 37 24 43.2Z" fill="url(#g2)" stroke="url(#g2)" stroke-width="4" stroke-linejoin="round"/>';
const CYAN = '<path d="M42.8 24.4 36.6 18.2 17.8 37 24 43.2Z" fill="url(#g5)" stroke="url(#g5)" stroke-width="4" stroke-linejoin="round"/>';
const WHOLE = SHAFT + `<g clip-path="url(#c4)"><g filter="url(#f3)">${VIOLET}</g></g>` + VIOLET + `<g clip-path="url(#c7)"><g filter="url(#f6)">${CYAN}</g></g>` + CYAN;

async function footage() {
  const jobs = [load('shaft', LOGO(SHAFT)), load('violet', LOGO(VIOLET)), load('cyan', LOGO(CYAN)), load('logo', LOGO(WHOLE))];
  for (let i = 0; i < 88; i++) jobs.push(load('run' + i, `frames/run-${pad(i)}.png`));
  for (const n of ['add-0', 'add-1', 'add-2', 'add-3', 'stream-0', 'stream-1', 'stream-2', 'stream-3', 'privacy-0', 'privacy-1', 'toast',
    'still-modern-dark', 'still-modern-light', 'still-legacy-dark', 'still-legacy-light']) jobs.push(load(n, `frames/${n}.png`));
  await Promise.all(jobs);
  await document.fonts.load('600 40px "Segoe UI Variable Display"').catch(() => 0);
}

// ------------------------------------------------------------------ time
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const part = (t, a, b) => clamp((t - a) / (b - a));
const out = x => 1 - Math.pow(1 - x, 3);                 // arrives
const inn = x => x * x * x;                              // leaves
const both = x => x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
const mix = (a, b, k) => a + (b - a) * k;

// ------------------------------------------------------------------ pieces
let backdrop;
function background(c) {
  if (!backdrop) {
    backdrop = new OffscreenCanvas(W, H);
    const b = backdrop.getContext('2d');
    b.fillStyle = BG; b.fillRect(0, 0, W, H);
    for (const [x, y, r, color] of [[110, -90, 620, 'rgba(124,77,255,.20)'], [W - 60, H + 120, 640, 'rgba(34,211,238,.13)']]) {
      const g = b.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, color); g.addColorStop(1, color.replace(/[\d.]+\)$/, '0)'));
      b.fillStyle = g; b.fillRect(0, 0, W, H);
    }
  }
  c.drawImage(backdrop, 0, 0);
}
function brand(c, x0, x1) {
  const g = c.createLinearGradient(x0, 0, x1, 0);
  GRAD.forEach((color, i) => g.addColorStop(i / 2, color));
  return g;
}
function text(c, s, x, y, size, { weight = 600, color = INK, alpha = 1, align = 'center', spacing = '-0.01em' } = {}) {
  if (alpha <= 0) return;
  c.save(); c.globalAlpha *= alpha; c.font = `${weight} ${size}px ${FONT}`; c.letterSpacing = spacing;
  c.textAlign = align; c.textBaseline = 'alphabetic'; c.fillStyle = color; c.fillText(s, x, y); c.restore();
}
// A scene's words: they come up from just below, and go.
function caption(c, t, from, to, title, sub, subAt = .35, y = 74) {
  const a = out(part(t, from, from + .5)), z = 1 - inn(part(t, to - .3, to));
  const k = a * z;
  if (k <= 0) return;
  text(c, title, W / 2, y + (1 - a) * 14, 42, { alpha: k });
  if (sub) {
    const b = out(part(t, from + subAt, from + subAt + .5));
    text(c, sub, W / 2, y + 38 + (1 - b) * 10, 21, { weight: 400, color: MUTED, alpha: b * z, spacing: '0' });
  }
}
// What's behind the words while a window is larger than the room below them.
function scrim(c, alpha) {
  if (alpha <= 0) return;
  const g = c.createLinearGradient(0, 0, 0, 190);
  g.addColorStop(0, 'rgba(11,13,20,1)'); g.addColorStop(.66, 'rgba(11,13,20,1)'); g.addColorStop(1, 'rgba(11,13,20,0)');
  c.save(); c.globalAlpha = alpha; c.fillStyle = g; c.fillRect(0, 0, W, 190); c.restore();
}
const BAR = 32;                                          // a title bar's height
const BARS = { 'modern-dark': ['#0f1015', '#f3f5fb'], 'modern-light': ['#f2f4fa', '#16181f'], 'legacy-dark': ['#202020', '#ffffff'], 'legacy-light': ['#f3f3f3', '#1a1a1a'] };
function glyphs(c, right, color, k, all) {
  c.save(); c.strokeStyle = color; c.lineWidth = 1 * k; c.globalAlpha *= .85;
  const y = BAR / 2 * k, s = 5 * k;
  let x = right - 23 * k;
  c.beginPath(); c.moveTo(x - s, y - s); c.lineTo(x + s, y + s); c.moveTo(x + s, y - s); c.lineTo(x - s, y + s); c.stroke();
  if (all) {
    x -= 46 * k; c.strokeRect(x - s, y - s, 2 * s, 2 * s);
    x -= 46 * k; c.beginPath(); c.moveTo(x - s, y); c.lineTo(x + s, y); c.stroke();
  }
  c.restore();
}
// A window: one filmed picture (or two, one wiped over the other), with the frame Windows gives it.
// fx, fy: the point of it (in its own units) that's at x, y on the screen.
function win(c, im, { x = W / 2, y = H / 2, k = 1, fx, fy, alpha = 1, main = false, look = 'modern-dark', wipe, parts } = {}) {
  if (alpha <= 0) return null;
  const w = im.width / D, h = im.height / D + BAR;
  fx = fx ?? w / 2; fy = fy ?? h / 2;
  const left = x - fx * k, top = y - fy * k, r = 8 * k;
  c.save();
  c.globalAlpha = alpha;
  c.translate(left, top);
  c.save();
  c.shadowColor = 'rgba(0,0,0,.62)'; c.shadowBlur = 54; c.shadowOffsetY = 22;
  c.fillStyle = BARS[look][0]; c.beginPath(); c.roundRect(0, 0, w * k, h * k, r); c.fill();
  c.restore();
  const paint = (picture, skin, x0, x1) => {
    const [bar, ink] = BARS[skin];
    c.save();
    c.beginPath(); c.rect(x0, 0, x1 - x0, h * k); c.clip();
    c.beginPath(); c.roundRect(0, 0, w * k, h * k, r); c.clip();
    c.fillStyle = bar; c.fillRect(0, 0, w * k, (BAR + 1) * k);
    if (main) {
      c.drawImage(I.logo, 10 * k, 8 * k, 16 * k, 16 * k);
      text(c, 'Downstream', 34 * k, 21 * k, 12 * k, { weight: 400, color: ink, align: 'left', spacing: '0' });
    }
    glyphs(c, w * k, ink, k, main);
    c.imageSmoothingQuality = 'high';
    c.drawImage(picture, 0, BAR * k, w * k, (h - BAR) * k);
    for (const [px, py, pw, ph, f] of parts || []) c.drawImage(I['run' + f], px, py, pw, ph, px / D * k, (BAR + py / D) * k, pw / D * k, ph / D * k);
    c.restore();
  };
  paint(im, look, 0, w * k);
  if (wipe && wipe.at > 0) {
    const edge = wipe.at * w * k;
    paint(wipe.im, wipe.look, 0, edge);
    if (wipe.at < 1) {
      c.save();
      c.beginPath(); c.roundRect(0, 0, w * k, h * k, r); c.clip();
      const g = c.createLinearGradient(0, 0, 0, h * k); GRAD.forEach((color, i) => g.addColorStop(i / 2, color));
      c.globalAlpha = alpha * .28; c.fillStyle = g; c.fillRect(edge - 12, 0, 24, h * k);
      c.globalAlpha = alpha; c.fillRect(edge - 1.5, 0, 3, h * k);
      c.restore();
    }
  }
  c.strokeStyle = 'rgba(255,255,255,.12)'; c.lineWidth = 1; c.beginPath(); c.roundRect(.5, .5, w * k - 1, h * k - 1, r); c.stroke();
  c.restore();
  return { at: (px, py) => [left + px / D * k, top + (BAR + py / D) * k], k };
}
const CURSOR = new Path2D('M0 0 L0 17.2 L4.1 13.4 L6.9 19.6 L9.6 18.4 L6.8 12.3 L12.3 12.3 Z');
function cursor(c, x, y, press = 0, alpha = 1) {
  if (alpha <= 0) return;
  c.save(); c.globalAlpha = alpha; c.translate(x, y);
  if (press > 0 && press < 1) {
    c.save(); c.globalAlpha = alpha * (1 - press) * .8; c.strokeStyle = '#8fb0ff'; c.lineWidth = 2.5;
    c.beginPath(); c.arc(0, 0, 5 + 20 * out(press), 0, 7); c.stroke(); c.restore();
  }
  c.scale(1.45, 1.45); c.shadowColor = 'rgba(0,0,0,.5)'; c.shadowBlur = 6; c.shadowOffsetY = 2;
  c.fillStyle = '#fff'; c.fill(CURSOR); c.shadowColor = 'transparent'; c.strokeStyle = '#111'; c.lineWidth = 1; c.stroke(CURSOR);
  c.restore();
}
function glide(t, a, b, p, q) {                          // a hand's move: a slight curve
  const k = both(part(t, a, b));
  return [mix(p[0], q[0], k), mix(p[1], q[1], k) - Math.sin(k * Math.PI) * 18];
}
// ring of light around something (in a window's own pixels)
function ring(c, w, x0, y0, x1, y1, alpha) {
  if (alpha <= 0 || !w) return;
  const [a, b] = w.at(x0, y0), [d, e] = w.at(x1, y1);
  c.save(); c.globalAlpha = alpha; c.strokeStyle = brand(c, a, d); c.lineWidth = 2.5;
  c.beginPath(); c.roundRect(a - 7, b - 7, d - a + 14, e - b + 14, 10); c.stroke(); c.restore();
}
function logo(c, x, y, size, t) {                        // folds itself together, from t = 0
  const put = (im, dx, dy, alpha) => {
    if (alpha <= 0) return;
    c.save(); c.globalAlpha *= alpha; c.drawImage(im, x - size / 2 + dx * size / 48, y - size / 2 + dy * size / 48, size, size); c.restore();
  };
  const v = out(part(t, .1, .75)), z = out(part(t, .28, .95)), s = out(part(t, .6, 1.15)), done = part(t, 1.0, 1.3);
  if (done < 1) {
    put(I.shaft, 0, -20 * (1 - s), part(t, .6, .85));
    put(I.violet, -15 * (1 - v), -15 * (1 - v), part(t, .1, .4));
    put(I.cyan, 15 * (1 - z), -15 * (1 - z), part(t, .28, .58));
  }
  put(I.logo, 0, 0, done);
}

// ------------------------------------------------------------------ scenes: [from, to, draw]
const SCENES = [
  [0, 3.5, (c, t) => {                                   // who it is
    const go = inn(part(t, 3.0, 3.45));
    c.save(); c.globalAlpha = 1 - go; c.translate(0, -26 * go);
    logo(c, W / 2, 270, 168, t);
    const a = out(part(t, 1.0, 1.6)), b = out(part(t, 1.35, 1.9));
    text(c, 'Downstream', W / 2, 446 + 16 * (1 - a), 74, { alpha: a, spacing: '-0.02em' });
    text(c, 'A download manager for Windows', W / 2, 496 + 10 * (1 - b), 26, { weight: 400, color: MUTED, alpha: b, spacing: '0' });
    c.restore();
  }],
  [3.3, 7.35, (c, t) => {                                // a link
    caption(c, t, .1, 3.95, 'Paste a link', t > 0 ? 'It’s checked before it starts' : '', 1.5);
    const a = out(part(t, .05, .6)), z = inn(part(t, 3.45, 3.85));
    const im = I[t < 1.15 ? 'add-0' : t < 1.7 ? 'add-1' : t < 2.65 ? 'add-2' : 'add-3'];
    const w = win(c, im, { y: 418 + 60 * (1 - a), k: 1.28 * (1 - .05 * z), alpha: a * (1 - z) });
    if (!w) return;
    const paste = w.at(902, 166), go = w.at(530, 520);
    let p = t < 1.3 ? glide(t, .45, 1.0, [1010, 690], paste) : glide(t, 1.95, 2.6, paste, go);
    const press = t < 2 ? part(t, 1.08, 1.5) : part(t, 3.05, 3.45);
    cursor(c, ...p, press, part(t, .4, .55) * (1 - z));
  }],
  [7.15, 15.3, (c, t) => {                               // it downloads
    const a = out(part(t, 0, .55)), z = inn(part(t, 7.75, 8.05));
    const x = Math.max(0, t - .45), moving = near => near > 0 && near < 1;
    const f = clamp(Math.floor(x * 12.5), 0, 87), over = f >= 55;   // (frame 55: the first is done, and the rows move)
    const near = both(part(t, 1.4, 2.15)) * (1 - both(part(t, 4.95, 5.65)));
    const k = mix(.82, 1.28, near);
    const tick = Math.round(t * FPS), turn = n => clamp(Math.floor(((tick - n) - ((tick - n) % 4)) / FPS * 12.5 - .45 * 12.5), over ? 55 : 0, over ? 87 : 54);
    // what moves while it runs: the banner, the downloading rows' bars and speeds, the status bar's speed
    const parts = near > 0 && near < 1 ? null : [[320, 176, 1520, 180, turn(0)], [600, 520, 1220, 170, turn(1)], [1070, 990, 300, 34, turn(2)]];
    win(c, I['run' + (parts ? (over ? 55 : 0) : f)], {
      parts, main: true, k: k * (1 - .04 * z), alpha: a * (1 - z),
      x: W / 2, y: mix(424, 470, near) + 90 * (1 - a), fx: mix(620, 705, near), fy: mix(359.5, 440, near),   // (closer: the downloading rows)
    });
    scrim(c, clamp(near * 2.4) * a * (1 - z));
    caption(c, t, .25, 5.05, 'Several connections at once', 'The best number is found for each site', 1.9);
    caption(c, t, 5.35, 8.0, 'Then the next one starts', 'Queues, a scheduler, and pausing whenever you like', .5);
    const n = out(part(t, 5.2, 5.65)) * (1 - inn(part(t, 7.25, 7.6)));
    if (n > 0) {
      const tw = I.toast.width / D, th = I.toast.height / D;
      c.save(); c.globalAlpha = n; c.shadowColor = 'rgba(0,0,0,.6)'; c.shadowBlur = 34; c.shadowOffsetY = 10;
      c.drawImage(I.toast, W - tw - 26, H - th - 22 + 24 * (1 - n), tw, th); c.restore();
    }
  }],
  [15.1, 18.75, (c, t) => {                              // a stream
    caption(c, t, .1, 3.55, 'Streams, in the quality you choose', 'The pieces are joined into one ordinary file', 1.5);
    const a = out(part(t, .05, .6)), z = inn(part(t, 3.1, 3.5));
    const w = win(c, I[t < 1.6 ? 'stream-1' : 'stream-2'], { y: 428 + 60 * (1 - a), k: 1.22 * (1 - .05 * z), alpha: a * (1 - z) });
    if (!w) return;
    ring(c, w, 162, 239, 982, 287, part(t, .95, 1.25) * (1 - z));
    const box = w.at(940, 270);
    cursor(c, ...glide(t, .5, 1.15, [1080, 690], box), part(t, 1.5, 1.9), part(t, .45, .6) * (1 - z));
  }],
  [18.55, 22.5, (c, t) => {                              // hiding
    const a = out(part(t, .05, .6)), z = inn(part(t, 3.4, 3.8));
    const w = win(c, I[t < 2.2 ? 'privacy-0' : 'privacy-1'], { k: 1.1 * (1 - .05 * z), alpha: a * (1 - z), y: 140 + 60 * (1 - a), fy: 0 });
    caption(c, t, .1, 3.85, 'Hide your address', 'With Tor, a proxy, or your VPN. Downloads wait if it drops', .45);
    if (!w) return;
    cursor(c, ...glide(t, 1.15, 1.85, [1120, 660], w.at(620, 258)), part(t, 2.1, 2.5), part(t, 1.1, 1.25) * (1 - z));
  }],
  [22.3, 27.3, (c, t) => {                               // how it looks
    const a = out(part(t, 0, .6)), z = inn(part(t, 4.6, 4.95));
    const order = ['modern-dark', 'modern-light', 'legacy-light', 'legacy-dark'], names = ['Modern, dark', 'Modern, light', 'Legacy, light', 'Legacy, dark'];
    const starts = [1.0, 2.1, 3.2];
    let i = 0, at = 0;
    starts.forEach((s, n) => { if (t >= s) { i = n; at = both(part(t, s, s + .7)); } });
    const full = at >= 1 ? i + 1 : i;
    win(c, I['still-' + order[at >= 1 ? i + 1 : i]], {
      main: true, k: .82, alpha: a * (1 - z), y: 424 + 90 * (1 - a), look: order[full],
      wipe: at > 0 && at < 1 ? { at, im: I['still-' + order[i + 1]], look: order[i + 1] } : null,
    });
    caption(c, t, .1, 4.9, 'Two looks, dark or light', null);
    const shown = at >= .5 ? i + 1 : i;
    text(c, names[shown], W / 2, 112, 21, { weight: 400, color: MUTED, alpha: part(t, .45, .8) * (1 - z), spacing: '0' });
  }],
  [27.1, 30.6, (c, t) => {                               // where it is
    const z = inn(part(t, 3.15, 3.5));
    c.save(); c.globalAlpha = 1 - z;
    const s = out(part(t, 0, .6));
    c.save(); c.globalAlpha *= s; c.drawImage(I.logo, W / 2 - 66 * (.9 + .1 * s), 178 + 12 * (1 - s), 132 * (.9 + .1 * s), 132 * (.9 + .1 * s)); c.restore();
    const a = out(part(t, .2, .75)), b = out(part(t, .45, 1.0)), d = out(part(t, .65, 1.2));
    text(c, 'Downstream', W / 2, 396 + 14 * (1 - a), 66, { alpha: a, spacing: '-0.02em' });
    text(c, 'Portable, or installed. For Windows 10 and 11.', W / 2, 446 + 10 * (1 - b), 25, { weight: 400, color: MUTED, alpha: b, spacing: '0' });
    const line = out(part(t, .7, 1.3));
    if (line > 0) { c.fillStyle = brand(c, W / 2 - 130, W / 2 + 130); c.fillRect(W / 2 - 130 * line, 484, 260 * line, 2.5); }
    text(c, 'github.com/Emmanuel-grams/downstream', W / 2, 530 + 8 * (1 - d), 21, { weight: 600, color: '#8fb0ff', alpha: d, spacing: '0' });
    c.restore();
  }],
];
const LENGTH = 30.6;
function draw(c, t) {
  background(c);
  for (const [from, to, scene] of SCENES) if (t >= from && t < to) { c.save(); scene(c, t - from); c.restore(); }
}

// ------------------------------------------------------------------ printing
const fresh = () => { const cv = new OffscreenCanvas(W, H); return [cv, cv.getContext('2d', { alpha: false, willReadFrequently: true })]; };
async function post(url, body) { const r = await fetch(url, { method: 'POST', body }); if (!r.ok) throw new Error(url + ' ' + r.status); }
async function snap(times) {
  const [cv, c] = fresh();
  for (const t of times) { draw(c, t); await post(`/snap?name=${t.toFixed(2)}`, await cv.convertToBlob({ type: 'image/png' })); }
  return times.length;
}
// Only what changed since the frame before is kept; what's still is kept once more, in better quality.
async function film({ big = .45, small = .76, still = .88, from = 0, to = LENGTH, fps = FPS, name = 'film.webp' } = {}) {
  const [cv, c] = fresh();
  const n = Math.round((to - from) * fps);
  let last = null, count = 0, bytes = 0, calm = 0, rough = null;
  await post('/start?fps=' + fps, '');
  const emit = async ([x0, y0, x1, y1], q, i) => {
    const s = new OffscreenCanvas(x1 - x0, y1 - y0);
    s.getContext('2d', { alpha: false }).drawImage(cv, x0, y0, x1 - x0, y1 - y0, 0, 0, x1 - x0, y1 - y0);
    const blob = await s.convertToBlob({ type: 'image/webp', quality: q });
    await post(`/frame?i=${i}&x=${x0}&y=${y0}&w=${x1 - x0}&h=${y1 - y0}`, blob);
    count++; bytes += blob.size;
  };
  const grow = (r, b) => !r ? b : !b ? r : [Math.min(r[0], b[0]), Math.min(r[1], b[1]), Math.max(r[2], b[2]), Math.max(r[3], b[3])];
  const area = b => (b[2] - b[0]) * (b[3] - b[1]) / (W * H);
  for (let i = 0; i < n; i++) {
    draw(c, from + i / fps);
    const now = new Uint32Array(c.getImageData(0, 0, W, H).data.buffer);
    let box = null;
    if (!last) box = [0, 0, W, H];
    else {
      let y0 = 0, y1 = H - 1;
      const same = y => { for (let p = y * W, e = p + W; p < e; p++) if (now[p] !== last[p]) return false; return true; };
      while (y0 < H && same(y0)) y0++;
      if (y0 < H) {
        while (same(y1)) y1--;
        let x0 = W, x1 = 0;
        for (let y = y0; y <= y1; y++) {
          let x = 0, e = y * W; while (x < x0 && now[e + x] === last[e + x]) x++; x0 = Math.min(x0, x);
          let z = W - 1; while (z > x1 && now[e + z] === last[e + z]) z--; x1 = Math.max(x1, z);
        }
        box = [x0 & ~1, y0 & ~1, Math.min(W, (x1 + 2) & ~1), Math.min(H, (y1 + 2) & ~1)];
      }
    }
    if (box && area(box) > .28) { await emit(box, big, i); rough = grow(rough, box); calm = 0; }   // everything's moving
    else if (rough && ++calm >= 3) { await emit(grow(rough, box), still, i); rough = null; }        // it has come to rest
    else if (box) await emit(box, area(box) < .02 ? still : small, i);
    last = now;
    window.progress = `${i + 1}/${n} frames ${count} kept, ${(bytes / 1e6).toFixed(2)} MB`;
  }
  await post('/done?frames=' + n + '&name=' + name, '');
  return window.progress;
}
// One picture of it, for people who'd rather nothing moved.
async function poster(t = 8.2) {
  const [cv, c] = fresh();
  draw(c, t);
  await post('/still?name=film-still.webp', await cv.convertToBlob({ type: 'image/webp', quality: .93 }));
}
window.ready = footage();
