/* DEMql jellyfish scene + game. Hand-rolled 3D on a 2D canvas, no libraries. */
(() => {
  'use strict';
  const $ = s => document.querySelector(s);
  const cv = $('#sea'), ctx = cv.getContext('2d');
  const TAU = Math.PI * 2, HP = Math.PI / 2;
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v)), lerp = (a, b, t) => a + (b - a) * t;
  let W = 0, H = 0, F = 0, DPR = 1, time = 0, CX = 0, CY = 0, panX = 0;

  // ---------- camera ----------
  const CAM0 = { yaw: 0.06, pitch: 0.44, dist: 10.2 };
  const cam = { ...CAM0, tx: 0, ty: 0.7, tz: 1.6 };
  let cyaw, syaw, cpit, spit, camX, camY, camZ, horizonY;
  function setCam() {
    cyaw = Math.cos(cam.yaw); syaw = Math.sin(cam.yaw); cpit = Math.cos(cam.pitch); spit = Math.sin(cam.pitch);
    camX = cam.tx + cam.dist * cpit * syaw; camY = cam.ty + cam.dist * spit; camZ = cam.tz + cam.dist * cpit * cyaw;
    CX = W / 2 - panX; CY = H * (W < H ? 0.4 : 0.54); horizonY = CY - F * spit / cpit;
  }
  function toCam(x, y, z) { const dx = x - camX, dy = y - camY, dz = z - camZ, d0 = -(dx * syaw + dz * cyaw); return [dx * cyaw - dz * syaw, dy * cpit + d0 * spit, -dy * spit + d0 * cpit]; }
  function proj(x, y, z) { const c = toCam(x, y, z); if (c[2] < 0.3) return null; const s = F / c[2]; return { x: CX + c[0] * s, y: CY - c[1] * s, s, d: c[2] }; }
  function groundAt(sx, sy) { // screen point -> ground plane y=0
    const xc = (sx - CX) / F, yv = -(sy - CY) / F, dy = yv * cpit - spit, d0 = yv * spit + cpit;
    if (dy >= -1e-4) return null;
    const dx = xc * cyaw - d0 * syaw, dz = -xc * syaw - d0 * cyaw, t = -camY / dy;
    return [camX + dx * t, 0, camZ + dz * t];
  }
  function polyPath(pts) { // world polygon -> near-clipped screen path
    const cs = pts.map(p => toCam(p[0], p[1], p[2])), out = [], N = 0.3;
    for (let i = 0; i < cs.length; i++) { const a = cs[i], b = cs[(i + 1) % cs.length], ai = a[2] >= N, bi = b[2] >= N; if (ai) out.push(a); if (ai !== bi) { const t = (N - a[2]) / (b[2] - a[2]); out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, N]); } }
    if (out.length < 3) return false;
    ctx.beginPath(); out.forEach((c, i) => { const s = F / c[2], x = CX + c[0] * s, y = CY - c[1] * s; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }); ctx.closePath(); return true;
  }
  function linePath(pts, upto = 1) { // world polyline -> screen path; returns last projected point
    ctx.beginPath(); let on = false, last = null; const n = Math.min(pts.length, Math.max(2, Math.ceil(pts.length * upto)));
    for (let i = 0; i < n; i++) { const p = proj(pts[i][0], pts[i][1], pts[i][2]); if (!p) { on = false; continue; } on ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); on = true; last = p; }
    return last;
  }

  // ---------- game state ----------
  const Q = DEM.Q, ALL_EDGES = DEM.allEdges();
  const S = { qi: 0, awake: new Set(), need: new Set(), plan: null, lit: {}, discovered: new Set(), solved: new Set(), solvedNow: false, shells: 0, hints: true, tide: 0, finale: false, vital: 0 };
  let LIFT = 0, shoreBase = -4.2;

  // ---------- jellyfish geometry ----------
  const BR = 2.9, BH = 1.55, NR = 9, NS = 32, NV = (NR + 1) * NS;
  const U = new Float32Array(NV), V = new Float32Array(NV), VP = new Array(NV);
  const breath = fi => (0.03 + 0.05 * S.vital) * Math.sin(time * 1.7 - fi * 3.2) * (0.3 + 0.7 * fi);
  function bellPt(fi, th, disp) {
    const ph = fi * HP, sr = Math.sin(ph), cr = Math.max(0, Math.cos(ph));
    let rr = BR * Math.pow(sr, 0.85); if (fi > 0.85) rr *= 1 + 0.045 * Math.cos(8 * th) * (fi - 0.85) / 0.15;
    const y = (BH * Math.pow(cr, 0.75)) * (1 - 0.11 * Math.cos(th - 0.7)) + 0.03, x = rr * Math.cos(th), z = rr * Math.sin(th);
    const nx = x, ny = (y + 0.5) * 1.6, nz = z, nl = Math.hypot(nx, ny, nz) || 1;
    return [x + 0.1 * y + nx / nl * disp, y + ny / nl * disp + LIFT, z + nz / nl * disp, nx / nl, ny / nl, nz / nl];
  }
  const vidx = (fi, th) => clamp(Math.round(fi * NR), 0, NR) * NS + ((Math.round(th / TAU * NS) % NS) + NS) % NS;
  const bellAt = (fi, th, lift) => bellPt(fi, th, U[vidx(fi, th)] + breath(fi) + lift);
  function bellImpulse(i0, j0, power) { for (let i = 0; i <= NR; i++) for (let j = 0; j < NS; j++) { let dj = Math.abs(j - j0); dj = Math.min(dj, NS - dj) * (0.25 + 0.75 * i / NR); const di = i - i0; V[i * NS + j] -= power * Math.exp(-(di * di + dj * dj * 0.5) / 3.2); } }
  function bellStep(dt) {
    for (let k = 0; k < 2; k++) { const h = dt / 2;
      for (let i = 0; i <= NR; i++) for (let j = 0; j < NS; j++) { const id = i * NS + j, u = U[id]; let sum = U[i * NS + (j + 1) % NS] + U[i * NS + (j + NS - 1) % NS], c = 2; if (i > 0) { sum += U[id - NS]; c++; } if (i < NR) { sum += U[id + NS]; c++; } V[id] += (-(i === NR ? 240 : 55) * u - 3.4 * V[id] + 230 * (sum / c - u)) * h; }
      for (let id = 0; id < NV; id++) U[id] = clamp(U[id] + V[id] * h, -0.6, 0.6);
    }
  }

  // tentacles: one per metric group
  const TREL = [-1.55, -1.05, -0.55, -0.12, 0.3, 0.75, 1.4], TLEN = [2.9, 3.2, 3.4, 3.6, 3.5, 3.3, 2.9], NPT = 30;
  const TENT = DEM.GROUPS.map((g, k) => ({ g, a: HP + TREL[k], L: TLEN[k], A: 0.22 + 0.08 * ((k * 7) % 3), fq: 1.1 + 0.17 * ((k * 5) % 4), ph: k * 1.9, kick: 0, pts: [] }));
  function tentPoint(k, s) {
    const T = TENT[k], u = s / T.L, ca = Math.cos(T.a), sa = Math.sin(T.a);
    const w = (T.A * Math.sin(s * T.fq + T.ph) + 0.16 * Math.sin(s * 2.9 + T.ph * 2)) * Math.min(1, s / 1.1) + (0.05 + 0.2 * LIFT) * Math.sin(time * 1.1 + s * 1.4 + k) * u + T.kick * 0.22 * Math.sin(s * 5 - time * 16) * u;
    return [BR * 0.95 * ca + ca * s * 0.94 - sa * w, 0.07 + 0.32 * Math.exp(-s * 2.4) + LIFT * (1 - u * 0.55), BR * 0.95 * sa + sa * s * 0.94 + ca * w];
  }
  const THREADS = Array.from({ length: 16 }, (_, i) => ({ a: i / 16 * TAU + 0.2, L: 1.4 + ((i * 37) % 10) / 6, ph: i * 2.3 }));

  // nodes
  const EPOS = { member: [0.07, 0], client: [0.34, -0.7], product: [0.34, 0.7], call: [0.66, -1.38], program: [0.6, -0.93], auth: [0.66, -0.47], claim: [0.58, 0.02], rx: [0.66, 0.5], mm: [0.6, 0.95], premium: [0.66, 1.4], provider: [0.92, -0.24], dx: [0.92, 0.27], drug: [0.92, 0.76] };
  const NODES = {}, NODE_LIST = [];
  for (const k in DEM.ENT) { const e = DEM.ENT[k]; NODES['E:' + k] = { id: 'E:' + k, kind: 'ent', key: k, label: e.short, role: e.role, fi: EPOS[k][0], th: HP + EPOS[k][1], kick: 0, pos: [0, 0, 0], p: null }; }
  DEM.GROUPS.forEach((g, gi) => { const ms = Object.keys(DEM.MET).filter(k => DEM.MET[k].grp === g.id); ms.forEach((k, j) => { NODES['M:' + k] = { id: 'M:' + k, kind: 'met', key: k, label: DEM.MET[k].label, ti: gi, s: 0.85 + (j + 0.5) * (TLEN[gi] - 0.95) / ms.length, kick: 0, pos: [0, 0, 0], p: null }; }); });
  for (const id in NODES) NODE_LIST.push(NODES[id]);

  function edgePath(eid) {
    const [a, b] = eid.split('|'), A = NODES[a], B = NODES[b], pts = [];
    let from;
    if (A.kind === 'met') { const T = TENT[A.ti], bi = Math.round(A.s / T.L * (NPT - 1)); for (let i = bi; i >= 0; i--) { const q = T.pts[i]; pts.push([q[0], q[1] + 0.05, q[2]]); } from = [1, T.a]; }
    else from = [A.fi, A.th];
    for (let i = (A.kind === 'met' ? 1 : 0); i <= 9; i++) { const f = i / 9, q = bellAt(lerp(from[0], B.fi, f), lerp(from[1], B.th, f), 0.06); pts.push(q); }
    return pts;
  }

  // ---------- scenery data ----------
  let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const SPECK = Array.from({ length: 260 }, () => ({ x: -16 + rnd() * 32, z: -5 + rnd() * 16, c: rnd() < 0.5 }));
  const GLINT = Array.from({ length: 70 }, () => ({ x: -45 + rnd() * 90, z: -6 - rnd() * rnd() * 60, ph: rnd() * 9, sp: 1 + rnd() * 2 }));
  const DECOR = [['star', -5.6, 1.4, 0.4, 0.42, '#ff9a7a'], ['star', 6.3, 4.6, 1.2, 0.33, '#ffb38a'], ['shell', -4.3, 5.6, 0.5, 0.36, '#fff3e6'], ['shell', 5.2, -1.0, 2.1, 0.3, '#ffe1d2'], ['shell', -7.2, -1.6, 1.0, 0.34, '#f5e8ff'], ['shell', 2.9, 7.2, 3.0, 0.3, '#fff3e6'], ['wood', -6.8, 3.6, 0.5, 1, '#b08a5c']]
    .map(d => ({ t: d[0], x: d[1], z: d[2], r: d[3], sz: d[4], c: d[5] }));
  for (let i = 0; i < 16; i++) DECOR.push({ t: 'peb', x: -12 + rnd() * 24, z: -3 + rnd() * 12, r: rnd() * 3, sz: 0.08 + rnd() * 0.12, c: ['#d9c3a0', '#c9b79c', '#e8d9c0', '#bfae96'][i % 4] });
  const CLOUDS = [[0.1, 0.3, 1], [0.42, 0.55, 0.7], [0.7, 0.25, 1.2], [0.95, 0.6, 0.8]];
  const swash = () => 0.55 * Math.sin(time * 0.55) + 0.2 * Math.sin(time * 1.3);
  const shoreZ = x => shoreBase + swash() + 0.18 * Math.sin(x * 0.7 + time * 0.9) + 0.1 * Math.sin(x * 1.9 - time * 1.4);

  // ---------- particles ----------
  const parts = [], texts = [];
  function burst(x, y, z, n, col, o = {}) { for (let i = 0; i < n && parts.length < 420; i++) { const a = rnd() * TAU, sp = (o.sp || 1.6) * (0.3 + rnd()); parts.push({ x, y, z, vx: Math.cos(a) * sp, vy: (o.up || 1.6) * (0.4 + rnd()), vz: Math.sin(a) * sp, g: o.g === undefined ? 5 : o.g, life: 0, max: (o.life || 0.8) * (0.6 + rnd() * 0.6), r: (o.r || 0.05) * (0.6 + rnd()), c: col }); } }
  const say = (pos, txt, c = '#0f4c5c') => texts.push({ x: pos[0], y: pos[1] + 0.35, z: pos[2], txt, c, life: 0 });

  // ---------- audio ----------
  let AC = null, master = null, soundOn = true;
  function audio() {
    if (AC) return; try {
      AC = new (window.AudioContext || window.webkitAudioContext)(); master = AC.createGain(); master.gain.value = soundOn ? 0.5 : 0; master.connect(AC.destination);
      const len = AC.sampleRate * 2, buf = AC.createBuffer(1, len, AC.sampleRate), d = buf.getChannelData(0); let b = 0; for (let i = 0; i < len; i++) { b = b * 0.98 + (Math.random() * 2 - 1) * 0.02; d[i] = b * 6; }
      const src = AC.createBufferSource(); src.buffer = buf; src.loop = true; const lp = AC.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 700; const g = AC.createGain(); g.gain.value = 0.05;
      const lfo = AC.createOscillator(), lg = AC.createGain(); lfo.frequency.value = 0.09; lg.gain.value = 0.04; lfo.connect(lg).connect(g.gain); lfo.start(); src.connect(lp).connect(g).connect(master); src.start();
    } catch (e) { AC = null; }
  }
  function blip(f, dur = 0.18, type = 'sine', vol = 0.22, slide = 1.5, delay = 0) {
    if (!AC) return; const o = AC.createOscillator(), g = AC.createGain(), t = AC.currentTime + delay; o.type = type; o.frequency.setValueAtTime(f, t); o.frequency.exponentialRampToValueAtTime(f * slide, t + dur);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + 0.012); g.gain.exponentialRampToValueAtTime(0.001, t + dur); o.connect(g).connect(master); o.start(t); o.stop(t + dur + 0.03);
  }

  // ---------- HUD ----------
  const esc = s => String(s).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  function hud() {
    $('#sShell').textContent = S.shells; $('#sRel').textContent = S.discovered.size; $('#sRelN').textContent = '/' + ALL_EDGES.length;
    $('#sTide').textContent = S.solved.size; $('#tideBar').style.width = (S.solved.size / Q.length * 100) + '%';
    const litN = S.plan.edges.filter(e => S.lit[e]).length, left = S.plan.nodes.filter(n => !S.awake.has(n)).length;
    $('#qhint').innerHTML = S.solvedNow ? 'Answered. Poke around, or move on.' : litN === 0 && S.awake.size === 0 ? (S.hints ? `Poke the <b>${S.plan.nodes.length} glowing nodes</b> to wake the nerves between them.` : `Find the <b>${S.plan.nodes.length} nodes</b> that answer this.`) : `<b>${litN} of ${S.plan.edges.length}</b> relationships connected &middot; ${left} node${left === 1 ? '' : 's'} to go`;
  }
  function loadQ(i) {
    S.qi = (i + Q.length) % Q.length; const q = Q[S.qi]; S.plan = DEM.plan(q); S.need = new Set(S.plan.nodes); S.awake = new Set(); S.lit = {}; S.solvedNow = false; auto.on = false;
    $('#qch').textContent = q.ch; $('#qnum').textContent = `Q${S.qi + 1} / ${Q.length}`; $('#qtext').textContent = q.q;
    $('#qdiff').innerHTML = [1, 2, 3].map(n => `<i class="${n <= q.d ? 'on' : ''}"></i>`).join('');
    $('#answer').classList.remove('show'); hud(); drawList();
  }
  function showAnswer() {
    const q = Q[S.qi], res = DEM.run(q), met = DEM.MET[q.m], max = Math.max(...res.rows.map(r => Math.abs(r.val)), 1e-9);
    let h = '';
    if (res.scalar) h += `<div class="big">${DEM.fmt(res.rows[0].val, res.fmt)}</div><div class="biglab">${esc(met.label)}, 2025${q.f ? ' &middot; ' + Object.entries(q.f).map(([k, v]) => esc(DEM.ATTR[k].label + ' = ' + v)).join(', ') : ''}</div>`;
    else h += `<table><tr><th>${esc(res.byLabel)}</th><th></th><th>${esc(met.label)}</th></tr>` + res.rows.map(r => `<tr><td>${esc(r.key)}</td><td class="b"><i style="width:${Math.max(3, Math.abs(r.val) / max * 100)}%"></i></td><td>${DEM.fmt(r.val, res.fmt)}</td></tr>`).join('') + '</table>';
    h += '<div class="sect">How the Jellyfishology answered it</div><div class="path">' + S.plan.nodes.map(id => { const n = NODES[id]; return `<span class="${n.kind === 'met' ? 'm' : n.role === 'dim' ? 'd' : ''}">${esc(n.kind === 'met' ? n.label : DEM.ENT[n.key].table)}</span>`; }).join('') + `</div><p class="def"><b>${esc(met.label)}:</b> ${esc(met.def)}</p>`;
    const sql = esc(DEM.sql(q)).replace(/'[^']*'/g, m => `<i>${m}</i>`).replace(/\b(WITH|SELECT|FROM|LEFT JOIN|CROSS JOIN|JOIN|ON|WHERE|AND|GROUP BY|ORDER BY|LIMIT|AS|CASE|WHEN|THEN|ELSE|END|SUM|COUNT|DISTINCT|COALESCE|NULLIF|YEAR|DATE_TRUNC|DESC|ASC|IN)\b/g, '<b>$1</b>');
    h += `<div class="sect">Generated SQL</div><pre>${sql}</pre><div class="fine">Computed live in this page from ${res.scanned.toLocaleString()} synthetic rows across ${(n => n + (n === 1 ? ' table' : ' tables'))(S.plan.nodes.filter(n => n[0] === 'E').length)}. Fictional clients. Not real Cigna data.</div>`;
    $('#ansbody').innerHTML = h; $('#ansbody').scrollTop = 0; $('#answer').classList.add('show');
  }
  function showInfo(id) {
    const n = NODES[id], el = $('#info'); let h;
    if (n.kind === 'met') { const m = DEM.MET[n.key]; h = `<div class="k">Jellyfishology &middot; metric</div><h3>${esc(m.label)}</h3><p>${esc(m.def)}</p><p class="g">Reads from ${[...new Set(m.num.concat(m.den ? [m.den] : []).map(a => DEM.ENT[a.f].label))].map(esc).join(' + ')}</p>`; }
    else { const e = DEM.ENT[n.key]; h = `<div class="k">Jellyfishology &middot; ${e.role === 'fact' ? 'fact table' : 'dimension'}</div><h3>${esc(e.label)}</h3><p><code>${e.table}</code> &middot; ${esc(e.grain)}</p><p>${esc(e.desc)}</p>${e.gotcha ? `<p class="g">Watch out: ${esc(e.gotcha)}</p>` : ''}`; }
    el.innerHTML = h; el.classList.add('show'); clearTimeout(showInfo.t); showInfo.t = setTimeout(() => el.classList.remove('show'), 9000);
  }
  function drawList() {
    const f = $('#qsearch').value.trim().toLowerCase(); let h = '', ch = '';
    Q.forEach((q, i) => { if (f && !(q.q + ' ' + q.ch + ' ' + DEM.MET[q.m].label).toLowerCase().includes(f)) return; if (q.ch !== ch) { ch = q.ch; h += `<h4>${ch}</h4>`; } h += `<div class="q${i === S.qi ? ' cur' : ''}${S.solved.has(i) ? ' done' : ''}" data-i="${i}"><em>${S.solved.has(i) ? '&#10003;' : i + 1}</em><span>${esc(q.q)}</span></div>`; });
    $('#qlist').innerHTML = h || '<p style="font-weight:700;font-size:13px">No question matches that filter.</p>';
  }
  function banner(t, p, ms = 2600) { $('#banT').textContent = t; $('#banP').textContent = p; $('#banner').classList.add('show'); clearTimeout(banner.t); banner.t = setTimeout(() => $('#banner').classList.remove('show'), ms); }

  // ---------- poking ----------
  function pokeNode(id) {
    const n = NODES[id]; n.kick = 1; showInfo(id);
    if (n.kind === 'ent') bellImpulse(Math.round(n.fi * NR), ((Math.round(n.th / TAU * NS) % NS) + NS) % NS, 1.6); else TENT[n.ti].kick = 1;
    if (S.solvedNow) { blip(520, 0.12, 'sine', 0.12, 1.2); burst(...n.pos, 6, '#ffffff', { r: 0.04, g: -1 }); return; }
    if (!S.need.has(id)) { say(n.pos, 'Not needed for this one', '#9a6b4f'); blip(170, 0.16, 'triangle', 0.2, 0.7); burst(...n.pos, 5, '#d9c3a0', { r: 0.04 }); return; }
    if (S.awake.has(id)) { blip(600, 0.08, 'sine', 0.1, 1.1); return; }
    S.awake.add(id); blip(392 * Math.pow(2, S.awake.size / 6), 0.2, 'sine', 0.24, 1.5); burst(...n.pos, 14, n.kind === 'met' ? '#ff9d8c' : '#7fe8dd', { r: 0.05, g: -0.5, up: 1.2 });
    let fresh = 0;
    for (const e of S.plan.edges) { const [a, b] = e.split('|'); if (S.awake.has(a) && S.awake.has(b) && !S.lit[e]) { S.lit[e] = time; const isNew = !S.discovered.has(e); S.discovered.add(e); S.shells += isNew ? 10 : 4; fresh++; say(NODES[b].pos, isNew ? '+10 new relationship' : '+4', '#0b7f7a'); blip(660, 0.25, 'triangle', 0.16, 1.5, 0.08 * fresh); blip(990, 0.3, 'sine', 0.12, 1.0, 0.08 * fresh + 0.09); } }
    hud();
    if (S.plan.edges.every(e => S.lit[e])) setTimeout(solve, 850, S.qi);
  }
  function solve(qi) {
    if (qi !== S.qi || S.solvedNow) return; S.solvedNow = true; const first = !S.solved.has(S.qi); S.solved.add(S.qi); if (first) S.shells += 20 * Q[S.qi].d;
    for (let id = 0; id < NV; id++) V[id] += 1.3; TENT.forEach(T => T.kick = 0.8);
    burst(0, BH + 0.3 + LIFT, 0, 60, '#ffffff', { sp: 2.6, up: 3, g: 2, life: 1.3, r: 0.06 }); burst(0, BH + LIFT, 0, 30, '#ffc24b', { sp: 2, up: 2.6, g: 2, life: 1.2 });
    [523, 659, 784, 1047].forEach((f, i) => blip(f, 0.32, 'triangle', 0.18, 1, i * 0.09));
    showAnswer(); hud(); drawList();
    if (S.solved.size === Q.length && !S.finale) { S.finale = true; banner('The tide is in', 'All 50 answered. The jelly swims again.', 6000); }
    else if (first && S.solved.size % 10 === 0) banner(`Tide rising: ${S.solved.size} of 50`, 'The water is getting closer.');
  }
  function pokeAt(x, y) {
    ptr.pokeT = 0;
    let best = null, bd = 1e9; for (const n of NODE_LIST) { if (!n.p) continue; const d = Math.hypot(n.p.x - x, n.p.y - y), r = Math.max(20, n.rad * 1.7); if (d < r && d < bd) { bd = d; best = n; } }
    if (best) return pokeNode(best.id);
    let vi = -1, vd = 1e9; for (let id = NS; id < NV; id++) { const p = VP[id]; if (!p) continue; const d = Math.hypot(p.x - x, p.y - y); if (d < vd) { vd = d; vi = id; } }
    if (vi >= 0 && vd < Math.max(18, VP[vi].s * 0.2)) { bellImpulse(Math.floor(vi / NS), vi % NS, 2.4); const w = VP[vi].w; burst(w[0], w[1], w[2], 9, '#ffffff', { r: 0.045, g: -1.5, up: 0.9, life: 1 }); blip(210, 0.22, 'sine', 0.22, 0.6); return; }
    for (let k = 0; k < TENT.length; k++) for (const q of TENT[k].pts) { const p = proj(q[0], q[1], q[2]); if (p && Math.hypot(p.x - x, p.y - y) < 13) { TENT[k].kick = 1; blip(300, 0.14, 'sine', 0.14, 0.8); return; } }
    const g = groundAt(x, y); if (!g) return;
    if (g[2] < shoreZ(g[0])) { burst(g[0], 0.05, g[2], 14, '#ffffff', { sp: 1.2, up: 2.6, r: 0.05, life: 0.7 }); blip(880, 0.1, 'sine', 0.1, 0.5); }
    else { burst(g[0], 0.03, g[2], 12, '#e6cf9f', { sp: 1.1, up: 1.8, r: 0.05, life: 0.6 }); blip(120, 0.09, 'triangle', 0.2, 0.6); }
  }

  // ---------- input ----------
  const ptr = { x: -999, y: -999, over: false, down: false, sx: 0, sy: 0, drag: false, pokeT: 1, seen: 0 };
  const touches = new Map(); let pinch = 0, hover = null;
  const auto = { on: false, wait: 0 };
  cv.addEventListener('pointerdown', e => { audio(); touches.set(e.pointerId, [e.clientX, e.clientY]); ptr.down = true; ptr.drag = false; ptr.sx = ptr.x = e.clientX; ptr.sy = ptr.y = e.clientY; ptr.over = true; ptr.seen = time; auto.on = false; try { cv.setPointerCapture(e.pointerId); } catch (_) { } if (touches.size === 2) { const t = [...touches.values()]; pinch = Math.hypot(t[0][0] - t[1][0], t[0][1] - t[1][1]); ptr.drag = true; } });
  cv.addEventListener('pointermove', e => {
    if (touches.has(e.pointerId)) touches.set(e.pointerId, [e.clientX, e.clientY]);
    if (touches.size === 2) { const t = [...touches.values()], d = Math.hypot(t[0][0] - t[1][0], t[0][1] - t[1][1]); if (pinch) cam.dist = clamp(cam.dist * pinch / d, 6.5, 18); pinch = d; return; }
    const dx = e.clientX - ptr.x, dy = e.clientY - ptr.y; ptr.x = e.clientX; ptr.y = e.clientY; ptr.over = true; ptr.seen = time;
    if (ptr.down) { if (!ptr.drag && Math.hypot(ptr.x - ptr.sx, ptr.y - ptr.sy) > 7) ptr.drag = true; if (ptr.drag) { cam.yaw = clamp(cam.yaw - dx * 0.005, -1.45, 1.45); cam.pitch = clamp(cam.pitch + dy * 0.004, 0.16, 1.0); } }
  });
  const up = e => { touches.delete(e.pointerId); pinch = 0; if (ptr.down && !ptr.drag) pokeAt(e.clientX, e.clientY); if (touches.size === 0) ptr.down = false; };
  cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', e => { touches.delete(e.pointerId); ptr.down = false; });
  cv.addEventListener('pointerleave', () => { if (!ptr.down) ptr.over = false; });
  cv.addEventListener('wheel', e => { e.preventDefault(); cam.dist = clamp(cam.dist * Math.exp(e.deltaY * 0.001), 6.5, 18); }, { passive: false });
  const startAuto = () => { audio(); if (S.solvedNow) { loadQ(S.qi + 1); } auto.on = true; auto.wait = 0.15; if (ptr.x < 0) { ptr.x = W * 0.7; ptr.y = H * 0.8; } };
  $('#bAuto').onclick = startAuto; $('#bNext').onclick = $('#ansNext').onclick = () => loadQ(S.qi + 1); $('#bPrev').onclick = () => loadQ(S.qi - 1);
  $('#bHint').onclick = e => { S.hints = !S.hints; e.currentTarget.classList.toggle('on', S.hints); e.currentTarget.textContent = S.hints ? 'Hints on' : 'Hints off'; hud(); };
  $('#bSound').onclick = e => { soundOn = !soundOn; audio(); if (master) master.gain.value = soundOn ? 0.5 : 0; e.currentTarget.classList.toggle('on', soundOn); e.currentTarget.textContent = soundOn ? 'Sound on' : 'Sound off'; };
  $('#bView').onclick = () => Object.assign(cam, CAM0);
  $('#bList').onclick = () => { drawList(); $('#drawer').classList.toggle('show'); }; $('#drClose').onclick = () => $('#drawer').classList.remove('show');
  $('#ansClose').onclick = () => $('#answer').classList.remove('show');
  $('#qsearch').oninput = drawList;
  $('#qlist').onclick = e => { const el = e.target.closest('.q'); if (el) { loadQ(+el.dataset.i); $('#drawer').classList.remove('show'); } };
  $('#bStart').onclick = () => { audio(); $('#intro').remove(); blip(440, 0.25, 'sine', 0.2, 2); };
  addEventListener('keydown', e => { if (e.target.tagName === 'INPUT') return; if ($('#intro')) { if (e.key === 'Enter' || e.key === ' ') $('#bStart').click(); return; } if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); startAuto(); } else if (e.key === 'ArrowRight') loadQ(S.qi + 1); else if (e.key === 'ArrowLeft') loadQ(S.qi - 1); else if (e.key === 'Escape') { $('#drawer').classList.remove('show'); $('#answer').classList.remove('show'); } });

  // ---------- drawing ----------
  function resize() { DPR = Math.min(2, window.devicePixelRatio || 1); W = innerWidth; H = innerHeight; cv.width = Math.round(W * DPR); cv.height = Math.round(H * DPR); F = Math.min(H * 0.95, W * (W < H ? 0.92 : 0.62)); }
  addEventListener('resize', resize);

  function drawSky() {
    const hy = Math.max(horizonY, -50); let g = ctx.createLinearGradient(0, Math.min(0, hy - 300), 0, hy);
    g.addColorStop(0, '#a9e0f5'); g.addColorStop(0.6, '#d6f2fa'); g.addColorStop(1, '#fff5dc'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, Math.max(0, hy) + 2);
    if (hy < 12) return;
    const sx = W * 0.3 - cam.yaw * W * 0.45, sy = hy * 0.5; g = ctx.createRadialGradient(sx, sy, 0, sx, sy, Math.max(140, hy * 1.5));
    g.addColorStop(0, 'rgba(255,250,225,1)'); g.addColorStop(0.12, 'rgba(255,244,200,.8)'); g.addColorStop(1, 'rgba(255,244,200,0)'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, hy);
    ctx.fillStyle = 'rgba(255,255,255,.85)';
    for (const c of CLOUDS) { const span = W + 500, x = (((c[0] * span + time * 9 * c[2] - cam.yaw * 500) % span) + span) % span - 250, y = hy * c[1], r = Math.min(34, hy * 0.2) * c[2]; ctx.beginPath(); for (const o of [[-1.5, 0.2, 0.8], [-0.6, -0.25, 1], [0.4, -0.1, 1.15], [1.4, 0.2, 0.75], [0, 0.3, 1.2]]) { ctx.moveTo(x + o[0] * r + o[2] * r, y + o[1] * r); ctx.ellipse(x + o[0] * r, y + o[1] * r, o[2] * r, o[2] * r * 0.62, 0, 0, TAU); } ctx.fill(); }
  }
  function drawBeach() {
    const hy = Math.max(horizonY, 0); let g = ctx.createLinearGradient(0, hy, 0, H); g.addColorStop(0, '#f1dcb2'); g.addColorStop(0.45, '#f8e9c9'); g.addColorStop(1, '#f1d6a4'); ctx.fillStyle = g; ctx.fillRect(0, hy, W, H - hy);
    // sea
    const xs = []; for (let x = -72; x <= 72; x += 1.5) xs.push(x);
    const shore = xs.map(x => [x, 0, shoreZ(x)]), ps = proj(0, 0, shoreBase + swash());
    const sy = ps ? ps.y : H;
    // wet sand
    const wet = xs.map(x => [x, 0, shoreBase + 1.0 + 0.2 * Math.sin(x * 0.6)]).reverse();
    if (polyPath(shore.concat(wet))) { ctx.fillStyle = 'rgba(176,142,98,.26)'; ctx.fill(); ctx.fillStyle = 'rgba(255,255,255,.1)'; ctx.fill(); }
    if (polyPath(shore.concat([[320, 0, -320], [-320, 0, -320]]))) {
      g = ctx.createLinearGradient(0, horizonY, 0, Math.max(sy, horizonY + 10)); g.addColorStop(0, '#4fb9d3'); g.addColorStop(0.45, '#73d3d9'); g.addColorStop(0.85, '#a6e9df'); g.addColorStop(1, '#d2f6ec'); ctx.fillStyle = g; ctx.fill();
      ctx.save(); ctx.clip();
      const sx = W * 0.3 - cam.yaw * W * 0.45; g = ctx.createLinearGradient(sx - 160, 0, sx + 160, 0); g.addColorStop(0, 'rgba(255,255,255,0)'); g.addColorStop(0.5, 'rgba(255,252,230,.2)'); g.addColorStop(1, 'rgba(255,255,255,0)'); ctx.fillStyle = g; ctx.fillRect(sx - 160, horizonY, 320, Math.max(0, sy - horizonY) * 0.8);
      ctx.strokeStyle = '#fff'; ctx.lineCap = 'round';
      for (const s of GLINT) { const a = Math.sin(time * s.sp + s.ph); if (a < 0.2) continue; const p = proj(s.x, 0, s.z + shoreBase + 4.2); if (!p) continue; ctx.globalAlpha = (a - 0.2) * 0.75; ctx.lineWidth = Math.max(1, p.s * 0.03); ctx.beginPath(); ctx.moveTo(p.x - p.s * 0.22, p.y); ctx.lineTo(p.x + p.s * 0.22, p.y); ctx.stroke(); }
      for (let k = 0; k < 4; k++) { const ph = (time * 0.07 + k / 4) % 1, z = lerp(-30, shoreBase - 0.7, ph * ph); ctx.globalAlpha = Math.sin(ph * Math.PI) * 0.5; ctx.lineWidth = 1 + 3 * ph; linePath(xs.map(x => [x, 0, z + 0.35 * Math.sin(x * 0.45 + k * 2 + time * 0.3)])); ctx.stroke(); }
      ctx.globalAlpha = 1; ctx.restore();
    }
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.strokeStyle = 'rgba(255,255,255,.95)'; ctx.lineWidth = Math.max(2.5, F * 0.006); linePath(shore); ctx.stroke();
    ctx.strokeStyle = 'rgba(255,255,255,.55)'; ctx.lineWidth = 2; ctx.setLineDash([10, 9]); linePath(shore.map(p => [p[0], 0, p[2] - 0.3 - 0.1 * Math.sin(p[0] * 2 + time)])); ctx.stroke();
    ctx.strokeStyle = 'rgba(255,255,255,.3)'; ctx.setLineDash([4, 12]); linePath(shore.map(p => [p[0], 0, p[2] - 0.75])); ctx.stroke(); ctx.setLineDash([]);
    // sand detail
    for (const s of SPECK) { if (s.z < shoreZ(s.x) + 0.2) continue; const p = proj(s.x, 0, s.z); if (!p) continue; ctx.fillStyle = s.c ? 'rgba(170,128,80,.3)' : 'rgba(255,255,255,.6)'; const r = Math.max(0.7, p.s * 0.018); ctx.fillRect(p.x, p.y, r * 1.6, r); }
    ctx.lineCap = 'round';
    for (const r of RIPS) { if (r.z < shoreZ(r.x) + 0.4) continue; const pts = []; for (let i = 0; i <= 8; i++) { const x = r.x + r.L * i / 8; pts.push([x, 0, r.z + 0.14 * Math.sin(x * 1.3 + r.ph)]); } ctx.strokeStyle = 'rgba(178,138,92,.1)'; ctx.lineWidth = 2; linePath(pts); ctx.stroke(); ctx.strokeStyle = 'rgba(255,255,255,.2)'; ctx.lineWidth = 1; linePath(pts.map(q => [q[0], 0, q[2] - 0.06])); ctx.stroke(); }
    for (let x = -24; x <= 24; x += 0.9) { const f = Math.sin(x * 7.3) * 0.5 + 0.5, p = proj(x + 0.3 * Math.sin(x * 3.1), 0, shoreZ(x) + 0.08 + 0.12 * f); if (!p) continue; ctx.fillStyle = `rgba(255,255,255,${0.35 + 0.4 * f})`; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(0.8, p.s * (0.02 + 0.025 * f)), 0, TAU); ctx.fill(); }
    for (const d of DECOR) {
      if (d.z < shoreZ(d.x) - 0.3) continue; const p = proj(d.x, 0, d.z); if (!p) continue; const sq = clamp(camY / p.d, 0.15, 1);
      ctx.save(); ctx.translate(p.x, p.y); ctx.scale(p.s * d.sz, p.s * d.sz * sq); ctx.rotate(d.r - cam.yaw);
      ctx.fillStyle = 'rgba(120,90,50,.18)'; ctx.beginPath(); ctx.ellipse(0.12, 0.16, 1.05, 1.05, 0, 0, TAU); ctx.fill(); ctx.fillStyle = d.c;
      if (d.t === 'star') { ctx.beginPath(); for (let i = 0; i < 10; i++) { const a = i / 10 * TAU, r = i % 2 ? 0.42 : 1; ctx.lineTo(Math.cos(a) * r, Math.sin(a) * r); } ctx.closePath(); ctx.fill(); ctx.fillStyle = 'rgba(255,255,255,.55)'; for (let i = 0; i < 5; i++) { const a = i / 5 * TAU; ctx.fillRect(Math.cos(a) * 0.5 - 0.05, Math.sin(a) * 0.5 - 0.05, 0.1, 0.1); } }
      else if (d.t === 'shell') { ctx.beginPath(); ctx.moveTo(0, 0.7); ctx.arc(0, 0, 1, Math.PI * 0.95, Math.PI * 2.05); ctx.closePath(); ctx.fill(); ctx.strokeStyle = 'rgba(200,150,130,.6)'; ctx.lineWidth = 0.06; for (let i = -3; i <= 3; i++) { ctx.beginPath(); ctx.moveTo(0, 0.7); ctx.lineTo(Math.sin(i * 0.42), -Math.cos(i * 0.42)); ctx.stroke(); } }
      else if (d.t === 'wood') { ctx.fillStyle = '#b08a5c'; ctx.beginPath(); ctx.roundRect(-1.3, -0.14, 2.6, 0.28, 0.14); ctx.fill(); ctx.fillStyle = '#c9a57a'; ctx.fillRect(-1.1, -0.1, 2.2, 0.06); }
      else { ctx.beginPath(); ctx.ellipse(0, 0, 1, 0.7, 0, 0, TAU); ctx.fill(); }
      ctx.restore();
    }
  }
  const HAIRS = Array.from({ length: 150 }, (_, i) => ({ th: i / 150 * TAU, L: 0.14 + 0.26 * ((i * 53) % 17) / 17, ph: i * 1.7 }));
  const GRAINS = Array.from({ length: 60 }, (_, i) => ({ fi: 0.12 + ((i * 0.618) % 1) * 0.85, th: (i * 2.399) % TAU, r: 0.012 + ((i * 7) % 5) * 0.005, c: i % 3 }));
  const RIPS = Array.from({ length: 22 }, (_, i) => ({ x: -15 + ((i * 0.618) % 1) * 30, z: -1.5 + ((i * 0.381) % 1) * 13, L: 0.9 + (i % 5) * 0.35, ph: i * 1.3 }));
  function drawTentacles() {
    // wet patch, moisture halo and caustic light under the jelly
    const o = proj(0.05, 0, 0);
    if (o) {
      const sq = clamp(camY / o.d, 0.1, 1), sc = 1 - LIFT * 0.4, rx = BR * 1.32 * o.s * sc, ry = rx * sq;
      ctx.save(); ctx.translate(o.x, o.y); ctx.scale(1, ry / rx);
      let g = ctx.createRadialGradient(0, 0, rx * 0.15, 0, 0, rx); g.addColorStop(0, 'rgba(140,100,62,.34)'); g.addColorStop(0.72, 'rgba(150,112,72,.24)'); g.addColorStop(1, 'rgba(150,112,72,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(0, 0, rx, 0, TAU); ctx.fill();
      ctx.globalCompositeOperation = 'lighter';
      for (let i = 0; i < 16; i++) { const a = i * 2.4 + time * 0.22 * (i % 2 ? 1 : -1), rr = rx * 0.66 * (0.2 + 0.8 * ((i * 37) % 11) / 11), cx = Math.cos(a) * rr, cy = Math.sin(a) * rr, cr = rx * (0.08 + 0.05 * Math.sin(time * 1.3 + i)); const cg = ctx.createRadialGradient(cx, cy, 0, cx, cy, cr); cg.addColorStop(0, `rgba(255,236,246,${0.2 * (1 - LIFT)})`); cg.addColorStop(1, 'rgba(255,236,246,0)'); ctx.fillStyle = cg; ctx.beginPath(); ctx.arc(cx, cy, cr, 0, TAU); ctx.fill(); }
      ctx.globalCompositeOperation = 'source-over'; ctx.restore();
      ctx.strokeStyle = `rgba(255,255,255,${0.4 * (1 - LIFT)})`; ctx.lineWidth = 1.6; ctx.beginPath(); ctx.ellipse(o.x, o.y, rx * 0.93, ry * 0.93, 0, 0, TAU); ctx.stroke();
    }
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    // long fine tentacles
    ctx.strokeStyle = 'rgba(236,190,232,.42)'; ctx.lineWidth = 1; ctx.beginPath();
    for (const t of THREADS) { let on = false; for (let i = 0; i <= 12; i++) { const s = t.L * 1.3 * i / 12, w = 0.2 * Math.sin(s * 2.2 + t.ph) + 0.05 * Math.sin(time * 1.3 + s * 2 + t.ph); const p = proj(BR * 0.98 * Math.cos(t.a) + Math.cos(t.a) * s - Math.sin(t.a) * w, 0.03 + 0.2 * Math.exp(-s * 3) + LIFT * (1 - i / 16), BR * 0.98 * Math.sin(t.a) + Math.sin(t.a) * s + Math.cos(t.a) * w); if (!p) { on = false; continue; } on ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); on = true; } }
    ctx.stroke();
    // ruffled oral arms
    TENT.forEach((T, k) => {
      T.pts.length = 0; for (let i = 0; i < NPT; i++) T.pts.push(tentPoint(k, T.L * i / (NPT - 1)));
      const Lp = [], Rp = [], Cp = [];
      for (let i = 0; i < NPT; i++) {
        const a = T.pts[Math.max(0, i - 1)], b = T.pts[Math.min(NPT - 1, i + 1)], q = T.pts[i];
        let tx = b[0] - a[0], tz = b[2] - a[2]; const tl = Math.hypot(tx, tz) || 1; tx /= tl; tz /= tl;
        const u = i / (NPT - 1), sd = T.L * u, base = (0.27 - 0.16 * u) * (1 - 0.75 * Math.pow(u, 4));
        const fl = 1 + 0.36 * Math.sin(sd * 13 + T.ph + time * 0.7) + 0.16 * Math.sin(sd * 31 + T.ph * 3);
        const fr = 1 + 0.36 * Math.sin(sd * 13 + T.ph + 1.9 + time * 0.7) + 0.16 * Math.sin(sd * 29 + T.ph * 2);
        Lp.push(proj(q[0] - tz * base * fl, q[1] + 0.02, q[2] + tx * base * fl)); Rp.push(proj(q[0] + tz * base * fr, q[1] + 0.02, q[2] - tx * base * fr)); Cp.push(proj(q[0], q[1] + 0.03, q[2]));
      }
      if (Lp.some(p => !p) || Rp.some(p => !p)) return;
      const shape = (dx, dy) => { ctx.beginPath(); Lp.forEach((p, i) => i ? ctx.lineTo(p.x + dx, p.y + dy) : ctx.moveTo(p.x + dx, p.y + dy)); for (let i = NPT - 1; i >= 0; i--) ctx.lineTo(Rp[i].x + dx, Rp[i].y + dy); ctx.closePath(); };
      ctx.fillStyle = 'rgba(120,85,50,.13)'; shape(3, 5); ctx.fill();
      const g = ctx.createLinearGradient(Cp[0].x, Cp[0].y, Cp[NPT - 1].x, Cp[NPT - 1].y);
      g.addColorStop(0, `hsla(${322 + 10 * Math.sin(k)},72%,84%,.66)`); g.addColorStop(0.6, `hsla(${300 + 8 * Math.sin(k)},62%,87%,.5)`); g.addColorStop(1, 'hsla(275,55%,90%,.28)');
      ctx.fillStyle = g; shape(0, 0); ctx.fill();
      ctx.lineWidth = 1.1; ctx.strokeStyle = 'rgba(214,104,178,.45)';
      for (const E of [Lp, Rp]) { ctx.beginPath(); E.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)); ctx.stroke(); }
      ctx.strokeStyle = 'rgba(255,255,255,.7)'; ctx.lineWidth = 0.8;
      for (const E of [Lp, Rp]) { ctx.beginPath(); E.forEach((p, i) => i ? ctx.lineTo(p.x, p.y - 1) : ctx.moveTo(p.x, p.y - 1)); ctx.stroke(); }
      ctx.strokeStyle = 'rgba(206,86,160,.42)'; ctx.lineWidth = 1.4; ctx.beginPath(); Cp.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)); ctx.stroke();
      const tip = T.pts[NPT - 1], tp = proj(tip[0] + Math.cos(T.a) * 0.5, 0, tip[2] + Math.sin(T.a) * 0.5);
      if (tp && LIFT < 0.1) { const sq = clamp(camY / tp.d, 0.2, 1); ctx.save(); ctx.translate(tp.x, tp.y); ctx.scale(1, sq + 0.25); ctx.font = `italic 800 ${Math.max(9, tp.s * 0.17)}px Georgia,"Times New Roman",serif`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillStyle = 'rgba(255,255,255,.5)'; ctx.fillText(T.g.label, 1, 1.5); ctx.fillStyle = 'rgba(138,98,56,.6)'; ctx.fillText(T.g.label, 0, 0); ctx.restore(); }
    });
  }
  const quadOrder = Array.from({ length: NR * NS }, (_, i) => i), quadDepth = new Float32Array(NR * NS);
  function drawBell() {
    for (let i = 0; i <= NR; i++) for (let j = 0; j < NS; j++) { const id = i * NS + j, fi = i / NR, w = bellPt(fi, j / NS * TAU, U[id] + breath(fi)), p = proj(w[0], w[1], w[2]); if (p) p.w = w; VP[id] = p; }
    for (let q = 0; q < NR * NS; q++) { const a = VP[q], c = VP[q + NS]; quadDepth[q] = a && c ? (a.d + c.d) / 2 : 0; }
    quadOrder.sort((a, b) => quadDepth[b] - quadDepth[a]);
    const L = [-0.42, 0.82, 0.39];
    for (const q of quadOrder) {
      const i = Math.floor(q / NS), j = q % NS, a = VP[q], b = VP[i * NS + (j + 1) % NS], c = VP[(i + 1) * NS + (j + 1) % NS], d = VP[q + NS]; if (!a || !b || !c || !d) continue;
      const n = d.w, vx = camX - n[0], vy = camY - n[1], vz = camZ - n[2], vl = Math.hypot(vx, vy, vz), facing = (n[3] * vx + n[4] * vy + n[5] * vz) / vl;
      const diff = Math.max(0, n[3] * L[0] + n[4] * L[1] + n[5] * L[2]);
            const fi = (i + 0.5) / NR, th = j / NS * TAU, fres = Math.pow(1 - Math.max(0, facing), 2.2);
      const hue = 268 + 22 * Math.sin(th * 2 + time * 0.12) - 40 * fi + 30 * fres;
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.lineTo(c.x, c.y); ctx.lineTo(d.x, d.y); ctx.closePath();
      ctx.fillStyle = `hsla(${hue},${46 + 20 * S.vital}%,${78 + 14 * diff}%,${facing > 0 ? 0.26 + 0.5 * fres + 0.08 * fi : 0.2})`; ctx.fill();
    }
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    const ctr = proj(0.05, BH * 0.35 + LIFT, 0); if (ctr) { const r = BR * ctr.s * 0.95, g = ctx.createRadialGradient(ctr.x, ctr.y - r * 0.15, 0, ctr.x, ctr.y, r); g.addColorStop(0, 'rgba(176,150,226,.2)'); g.addColorStop(0.7, 'rgba(206,170,232,.12)'); g.addColorStop(1, 'rgba(206,170,232,0)'); ctx.fillStyle = g; ctx.beginPath(); ctx.ellipse(ctr.x, ctr.y, r, r * clamp(camY / ctr.d, 0.25, 1) * 1.1, 0, 0, TAU); ctx.fill(); }
    // radial canals that branch toward the rim
    ctx.strokeStyle = 'rgba(255,255,255,.34)'; ctx.lineWidth = 1; ctx.beginPath();
    for (let j = 0; j < 16; j++) for (const br of (j % 2 ? [0] : [-1, 1])) { let on = false; for (let i = 0; i <= 10; i++) { const fi = 0.1 + 0.88 * i / 10, th = j / 16 * TAU + 0.035 * Math.sin(fi * 9 + j) + br * 0.07 * clamp((fi - 0.55) / 0.4, 0, 1), w = bellAt(fi, th, 0.012), p = proj(w[0], w[1], w[2]); if (!p) { on = false; continue; } on ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); on = true; } }
    ctx.stroke();
    // four horseshoe gonads
    ctx.save(); ctx.shadowColor = 'rgba(240,130,190,.5)'; ctx.shadowBlur = 8;
    for (let k = 0; k < 4; k++) {
      const c0 = k * HP + Math.PI / 4, pts = [];
      for (let t = 0; t <= 26; t++) { const ph = -0.8 * Math.PI + 1.6 * Math.PI * t / 26, w = bellAt(0.3 + 0.12 * Math.cos(ph), c0 + 0.42 * Math.sin(ph), 0.02); pts.push(proj(w[0], w[1], w[2])); }
      if (pts.some(p => !p)) continue; const sz = pts[13].s;
      for (const [col, wd] of [['hsla(318,58%,72%,.34)', 0.17], ['hsla(332,72%,82%,.42)', 0.09], ['rgba(255,236,246,.45)', 0.022]]) { ctx.strokeStyle = col; ctx.lineWidth = Math.max(1, wd * sz); ctx.beginPath(); pts.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)); ctx.stroke(); }
    }
    ctx.restore();
    // ring canal and frilled rim
    for (const st of [['rgba(206,150,226,.5)', 6], ['rgba(255,214,240,.65)', 2.6], ['rgba(255,255,255,.95)', 1]]) { ctx.strokeStyle = st[0]; ctx.lineWidth = st[1]; ctx.beginPath(); for (let j = 0; j <= NS; j++) { const p = VP[NR * NS + j % NS]; if (p) j ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); } ctx.stroke(); }
    // fine marginal tentacles lying on the sand
    ctx.strokeStyle = 'rgba(255,232,248,.62)'; ctx.lineWidth = 0.8; ctx.beginPath();
    for (const h of HAIRS) { const r0 = bellAt(1, h.th, 0), ca = Math.cos(h.th), sa = Math.sin(h.th); let on = false; for (let i = 0; i <= 4; i++) { const sd = h.L * i / 4, w = 0.05 * Math.sin(sd * 18 + h.ph + time * 0.9), p = proj(r0[0] + ca * sd - sa * w, Math.max(0.01, r0[1] * (1 - i / 3)), r0[2] + sa * sd + ca * w); if (!p) { on = false; continue; } on ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y); on = true; } }
    ctx.stroke();
    // sand grains stuck to the wet bell
    for (const gr of GRAINS) { const w = bellAt(gr.fi, gr.th, 0.02), p = proj(w[0], w[1], w[2]); if (!p) continue; ctx.fillStyle = gr.c === 0 ? 'rgba(186,146,98,.75)' : gr.c === 1 ? 'rgba(226,200,160,.85)' : 'rgba(255,255,255,.85)'; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(0.8, gr.r * p.s), 0, TAU); ctx.fill(); }
    // scattered wet glints where the surface catches the sun
    { const hx0 = L[0], hy0 = L[1], hz0 = L[2];
      for (let id = NS * 2; id < NV; id += 1) { const p = VP[id]; if (!p) continue; const w = p.w, vx = camX - w[0], vy = camY - w[1], vz = camZ - w[2], vl = Math.hypot(vx, vy, vz), hx = hx0 + vx / vl, hy = hy0 + vy / vl, hz = hz0 + vz / vl, hl = Math.hypot(hx, hy, hz), sp = Math.pow(Math.max(0, (w[3] * hx + w[4] * hy + w[5] * hz) / hl), 90); if (sp < 0.3) continue; const tw = 0.7 + 0.3 * Math.sin(time * 3 + id); ctx.fillStyle = `rgba(255,255,255,${sp * tw})`; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(1, p.s * 0.03 * sp), 0, TAU); ctx.fill(); } }
    // soft inner glow and a long wet highlight
    const c = proj(0.05, BH * 0.45 + LIFT, 0); if (c) { const r = BR * c.s * 0.85, g = ctx.createRadialGradient(c.x, c.y, 0, c.x, c.y, r), al = 0.1 + 0.26 * S.vital + 0.04 * Math.sin(time * 1.7); g.addColorStop(0, `rgba(255,246,252,${al})`); g.addColorStop(0.55, `rgba(255,210,236,${al * 0.45})`); g.addColorStop(1, 'rgba(255,255,255,0)'); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(c.x, c.y, r, 0, TAU); ctx.fill(); }
    const lt = Math.atan2(camZ, camX) + 0.8, hl = [];
    for (let t = 0; t <= 12; t++) { const w = bellAt(0.5 + 0.06 * Math.sin(t / 12 * Math.PI), lt - 0.55 + 1.1 * t / 12, 0.03); hl.push(proj(w[0], w[1], w[2])); }
    if (hl.every(Boolean)) { ctx.strokeStyle = 'rgba(255,255,255,.55)'; ctx.lineWidth = Math.max(2, hl[6].s * 0.06); ctx.beginPath(); hl.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y)); ctx.stroke(); ctx.strokeStyle = 'rgba(255,255,255,.9)'; ctx.lineWidth = Math.max(1, hl[6].s * 0.018); ctx.stroke(); }
  }
  function drawEdges() {
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    for (const e of ALL_EDGES) {
      const lit = S.lit[e], disc = S.discovered.has(e), isEnt = e[0] === 'E'; if (!lit && !disc && !isEnt) continue;
      const pts = edgePath(e);
      if (!lit) { ctx.strokeStyle = disc ? 'rgba(18,167,160,.5)' : 'rgba(255,255,255,.55)'; ctx.lineWidth = disc ? 2.2 : 1.2; linePath(pts); ctx.stroke(); continue; }
      const pr = clamp((time - lit) / 0.7, 0, 1);
      ctx.strokeStyle = 'rgba(255,205,90,.4)'; ctx.lineWidth = 10; const head = linePath(pts, pr); ctx.stroke();
      ctx.strokeStyle = 'rgba(255,255,255,.96)'; ctx.lineWidth = 3.4; linePath(pts, pr); ctx.stroke();
      ctx.strokeStyle = 'rgba(18,167,160,.95)'; ctx.lineWidth = 2.4; ctx.setLineDash([5, 13]); ctx.lineDashOffset = -time * 46; linePath(pts, pr); ctx.stroke(); ctx.setLineDash([]);
      if (pr < 1 && head) { const g = ctx.createRadialGradient(head.x, head.y, 0, head.x, head.y, 16); g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(1, 'rgba(255,205,90,0)'); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(head.x, head.y, 16, 0, TAU); ctx.fill(); }
    }
  }
  const COL = { met: [255, 122, 104], fact: [18, 167, 160], dim: [108, 124, 255] };
  function drawNodes() {
    for (const n of NODE_LIST) {
      if (n.kind === 'ent') { const w = bellAt(n.fi, n.th, 0.12); n.pos = [w[0], w[1], w[2]]; }
      else { const T = TENT[n.ti], f = n.s / T.L * (NPT - 1), i = Math.min(NPT - 2, Math.floor(f)), a = T.pts[i], b = T.pts[i + 1], u = f - i; n.pos = [lerp(a[0], b[0], u), lerp(a[1], b[1], u) + 0.15, lerp(a[2], b[2], u)]; }
      n.p = proj(n.pos[0], n.pos[1], n.pos[2]); n.kick *= 0.92;
    }
    const order = NODE_LIST.filter(n => n.p).sort((a, b) => b.p.d - a.p.d);
    hover = null; if (ptr.over && !ptr.drag) { let bd = 1e9; for (const n of order) { const d = Math.hypot(n.p.x - ptr.x, n.p.y - ptr.y); if (d < Math.max(20, (n.rad || 10) * 1.7) && d < bd) { bd = d; hover = n.id; } } }
    for (const n of order) {
      const p = n.p, c = COL[n.kind === 'met' ? 'met' : n.role], awake = S.awake.has(n.id), need = S.need.has(n.id) && !S.solvedNow && !awake, hov = hover === n.id;
      const r = n.rad = Math.max(5, (n.kind === 'met' ? 0.11 : n.role === 'fact' ? 0.17 : 0.14) * p.s) * (1 + 0.3 * n.kick * Math.sin(time * 34)) * (hov ? 1.15 : 1);
      const cc = awake ? [255, 192, 84] : c, lt = cc.map(v => Math.min(255, v + 95));
      let g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r * (awake ? 3.6 : 2.6));
      g.addColorStop(0, `rgba(${cc},${awake ? 0.55 : 0.3})`); g.addColorStop(1, `rgba(${cc},0)`); ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, r * 3.6, 0, TAU); ctx.fill();
      g = ctx.createRadialGradient(p.x - r * 0.3, p.y - r * 0.35, 0, p.x, p.y, r);
      g.addColorStop(0, 'rgba(255,255,255,.97)'); g.addColorStop(0.4, `rgba(${lt},.9)`); g.addColorStop(1, `rgba(${cc},.8)`);
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, TAU); ctx.fill(); ctx.strokeStyle = 'rgba(255,255,255,.8)'; ctx.lineWidth = Math.max(1, r * 0.09); ctx.stroke();
      ctx.fillStyle = 'rgba(255,255,255,.92)'; ctx.beginPath(); ctx.arc(p.x - r * 0.33, p.y - r * 0.38, r * 0.2, 0, TAU); ctx.fill();
      if (need && S.hints) { const pu = (time * 1.1 + n.pos[0] * 0.3) % 1; ctx.strokeStyle = `rgba(${c},${0.9 * (1 - pu)})`; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.arc(p.x, p.y, r * (1.2 + 1.5 * pu), 0, TAU); ctx.stroke(); ctx.strokeStyle = `rgba(${c},.9)`; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(p.x, p.y, r * 1.3, 0, TAU); ctx.stroke(); }
      if (awake) { ctx.strokeStyle = 'rgba(255,181,46,.95)'; ctx.lineWidth = 2.2; ctx.setLineDash([r * 0.6, r * 0.5]); ctx.lineDashOffset = time * 20; ctx.beginPath(); ctx.arc(p.x, p.y, r * 1.45, 0, TAU); ctx.stroke(); ctx.setLineDash([]); }
    }
    ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.lineJoin = 'round';
    for (const n of order) {
      const show = (n.kind === 'ent' && F > 520) || hover === n.id || S.awake.has(n.id) || (S.need.has(n.id) && S.hints && !S.solvedNow); if (!show) continue;
      const p = n.p, big = hover === n.id, fs = clamp(p.s * 0.15, 10, 14) + (big ? 2 : 0); ctx.font = `800 ${fs}px ui-rounded,"Segoe UI",system-ui,sans-serif`;
      const y = p.y + n.rad + 4; ctx.strokeStyle = 'rgba(255,255,255,.92)'; ctx.lineWidth = 3.5; ctx.strokeText(n.label, p.x, y); ctx.fillStyle = n.kind === 'met' ? '#b83e29' : '#0f4c5c'; ctx.fillText(n.label, p.x, y);
    }
  }
  function drawParticles(dt) {
    for (let i = parts.length - 1; i >= 0; i--) { const q = parts[i]; q.life += dt; if (q.life > q.max) { parts.splice(i, 1); continue; } q.vy -= q.g * dt; q.x += q.vx * dt; q.y += q.vy * dt; q.z += q.vz * dt; if (q.y < 0.02 && q.g > 0) { q.y = 0.02; q.vy *= -0.3; q.vx *= 0.6; q.vz *= 0.6; } const p = proj(q.x, q.y, q.z); if (!p) continue; ctx.globalAlpha = 1 - q.life / q.max; ctx.fillStyle = q.c; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(1, q.r * p.s), 0, TAU); ctx.fill(); }
    ctx.globalAlpha = 1; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.font = '900 14px ui-rounded,"Segoe UI",system-ui,sans-serif';
    for (let i = texts.length - 1; i >= 0; i--) { const t = texts[i]; t.life += dt; if (t.life > 1.5) { texts.splice(i, 1); continue; } const p = proj(t.x, t.y + t.life * 0.5, t.z); if (!p) continue; ctx.globalAlpha = clamp(1.5 - t.life, 0, 1); ctx.strokeStyle = 'rgba(255,255,255,.95)'; ctx.lineWidth = 4; ctx.strokeText(t.txt, p.x, p.y); ctx.fillStyle = t.c; ctx.fillText(t.txt, p.x, p.y); }
    ctx.globalAlpha = 1;
  }
  function drawGrade() {
    let g = ctx.createRadialGradient(W / 2, H * 0.55, Math.min(W, H) * 0.35, W / 2, H * 0.55, Math.hypot(W, H) * 0.62);
    g.addColorStop(0, 'rgba(20,60,80,0)'); g.addColorStop(1, 'rgba(20,60,80,.2)'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    g = ctx.createLinearGradient(0, 0, W, H); g.addColorStop(0, 'rgba(255,226,180,.12)'); g.addColorStop(0.5, 'rgba(255,226,180,0)'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  }
  function drawStick() {
    const touchFade = time - ptr.seen; if (!(ptr.over || auto.on) || (touches.size === 0 && !auto.on && matchMedia('(pointer:coarse)').matches && touchFade > 0.9)) return;
    const th = Math.sin(clamp(ptr.pokeT, 0, 1) * Math.PI) * 15, ux = 0.5, uy = 0.866, tx = ptr.x - ux * th, ty = ptr.y - uy * th, L = Math.min(300, H * 0.36), nx = -uy, ny = ux;
    const shape = (ox, oy) => { ctx.beginPath(); ctx.moveTo(tx + ox + nx * 2.2, ty + oy + ny * 2.2); ctx.lineTo(tx + ox + ux * L + nx * 6, ty + oy + uy * L + ny * 6); ctx.lineTo(tx + ox + ux * L - nx * 6, ty + oy + uy * L - ny * 6); ctx.lineTo(tx + ox - nx * 2.2, ty + oy - ny * 2.2); ctx.closePath(); };
    ctx.fillStyle = 'rgba(90,60,30,.14)'; shape(12, 16); ctx.fill();
    const g = ctx.createLinearGradient(tx, ty, tx + ux * L, ty + uy * L); g.addColorStop(0, '#c7a174'); g.addColorStop(1, '#8b6841'); ctx.fillStyle = g; shape(0, 0); ctx.fill();
    ctx.strokeStyle = '#a07a4e'; ctx.lineWidth = 4; ctx.lineCap = 'round'; ctx.beginPath(); ctx.moveTo(tx + ux * L * 0.55, ty + uy * L * 0.55); ctx.lineTo(tx + ux * L * 0.45 + nx * 26, ty + uy * L * 0.45 + ny * 26); ctx.stroke();
    ctx.strokeStyle = 'rgba(255,240,215,.55)'; ctx.lineWidth = 1.4; ctx.beginPath(); ctx.moveTo(tx + ux * 8 + nx * 1, ty + uy * 8 + ny * 1); ctx.lineTo(tx + ux * L * 0.9 + nx * 3, ty + uy * L * 0.9 + ny * 3); ctx.stroke();
    ctx.fillStyle = hover ? '#ffc24b' : '#e0c39c'; ctx.beginPath(); ctx.arc(tx, ty, hover ? 4.5 : 3, 0, TAU); ctx.fill();
    if (hover) { ctx.strokeStyle = 'rgba(255,194,75,.7)'; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(tx, ty, 9 + 2 * Math.sin(time * 8), 0, TAU); ctx.stroke(); }
  }

  // ---------- loop ----------
  let last = performance.now();
  function frame(now) {
    const dt = Math.min(0.04, (now - last) / 1000); last = now; time += dt;
    panX = lerp(panX, W > 1100 && $('#answer').classList.contains('show') ? Math.min(210, (W - 1100) * 0.6 + 60) : 0, Math.min(1, dt * 4));
    S.tide = lerp(S.tide, S.solved.size / Q.length, dt * 0.8); S.vital = lerp(S.vital, Math.min(1, S.solved.size / 20), dt);
    shoreBase = lerp(shoreBase, S.finale ? 11 : -4.2 + 1.4 * S.tide, dt * (S.finale ? 0.35 : 1)); LIFT = lerp(LIFT, S.finale && shoreBase > 2 ? 0.45 + 0.12 * Math.sin(time * 1.5) : 0, dt * 1.2);
    ptr.pokeT = Math.min(1, ptr.pokeT + dt * 5); for (const T of TENT) T.kick *= Math.exp(-dt * 3);
    bellStep(dt);
    if (auto.on) {
      const next = S.plan.nodes.map(id => NODES[id]).find(n => !S.awake.has(n.id));
      if (!next || S.solvedNow) auto.on = false;
      else if ((auto.wait -= dt) <= 0 && next.p) { ptr.x = lerp(ptr.x, next.p.x, Math.min(1, dt * 11)); ptr.y = lerp(ptr.y, next.p.y, Math.min(1, dt * 11)); if (Math.hypot(ptr.x - next.p.x, ptr.y - next.p.y) < 5) { ptr.pokeT = 0; pokeNode(next.id); auto.wait = 0.28; } }
    }
    ctx.setTransform(DPR, 0, 0, DPR, 0, 0); setCam();
    drawSky(); drawBeach(); drawTentacles(); drawBell(); drawEdges(); drawNodes(); drawParticles(dt); drawGrade(); drawStick();
    requestAnimationFrame(frame);
  }
  resize(); setCam(); loadQ(0); requestAnimationFrame(frame);
  window.__demql = { S, NODES, loadQ, pokeNode, cam, solve, Q };
})();
