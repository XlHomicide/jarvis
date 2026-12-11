// City environment – a separate, procedural background layer behind the interactive JARVIS City: sky dome, layered megacity skyline, megatowers, elevated
// highways with traffic, communication towers, distant city lights, aircraft, haze, clouds, light beams, floating particles and optional rain.
// It is never part of the pickable scene (nothing here can be clicked or intercept a click), every layer is world-space geometry (no stretched images),
// and far layers follow the camera target by a large fraction so distant scenery moves less than the city (parallax). Presets switch live.
export const PRESETS = {
  night: { label: "Futuristic night", top: "#02030c", mid: "#0b1038", hor: "#17307a", fogN: "#050a24", fogD: "#1c2a68", glow: 0x27d7ff, glow2: 0xa066ff, win: [0x27d7ff, 0x58f0c8, 0xa066ff, 0xffd24d], stars: 1, clouds: 0.35, haze: 0.5, beams: 0.7, rain: false, tower: 0x070b24 },
  neon: { label: "Neon midnight", top: "#05000f", mid: "#220a4a", hor: "#7a1a7e", fogN: "#10042a", fogD: "#3a1470", glow: 0xff4fd8, glow2: 0x27d7ff, win: [0xff4fd8, 0x27d7ff, 0xa066ff, 0xff8a2e], stars: 0.7, clouds: 0.4, haze: 0.7, beams: 1, rain: false, tower: 0x0b0720 },
  blue: { label: "Atmospheric blue", top: "#03122e", mid: "#0a3a78", hor: "#2f8fd8", fogN: "#06224a", fogD: "#2a6aa8", glow: 0x58c8ff, glow2: 0x3d8bff, win: [0x58c8ff, 0xffffff, 0x3d8bff, 0x58f0c8], stars: 0.5, clouds: 0.6, haze: 0.9, beams: 0.5, rain: false, tower: 0x061630 },
  rain: { label: "Rainy cyberpunk", top: "#02040a", mid: "#0a1226", hor: "#1b2a4a", fogN: "#080e1e", fogD: "#26324e", glow: 0x27d7ff, glow2: 0xff4fd8, win: [0x27d7ff, 0xff4fd8, 0xffb02e, 0x58f0c8], stars: 0.05, clouds: 0.9, haze: 1, beams: 0.9, rain: true, tower: 0x05070f },
  evening: { label: "Clear futuristic evening", top: "#0b1250", mid: "#6a2a8a", hor: "#ff7a5a", fogN: "#2a1a52", fogD: "#7a4a9a", glow: 0xffa070, glow2: 0x27d7ff, win: [0xffd24d, 0x27d7ff, 0xff8a5a, 0xffffff], stars: 0.45, clouds: 0.18, haze: 0.6, beams: 0.3, rain: false, tower: 0x0a0a22 },
};
const rnd = (a, b) => a + Math.random() * (b - a);

export function createEnvironment({ THREE, scene, camera, controls, cfg, mobile = false }) {
  const disp = []; const track = (o) => { disp.push(o); return o; };
  const root = new THREE.Group(); root.name = "environment"; scene.add(root);
  const noPick = (o) => { o.raycast = () => {}; return o; };           // nothing in the environment can ever be hit by a click
  let low = mobile, preset = PRESETS[cfg.env] ? cfg.env : "night", P = PRESETS[preset], light = 0, time = 0, frame = 0;
  const K = () => (low ? 0.38 : 1);
  const layers = { sky: new THREE.Group(), far: new THREE.Group(), mid: new THREE.Group(), infra: new THREE.Group(), near: new THREE.Group() };
  const FOLLOW = { sky: 0.985, far: 0.9, mid: 0.72, infra: 0.55, near: 0.35 };      // fraction of the camera pan each layer follows (1 = at infinity)
  for (const [k, g] of Object.entries(layers)) { g.name = `env-${k}`; root.add(g); }
  const uniforms = { uTime: { value: 0 }, uTop: { value: new THREE.Color() }, uMid: { value: new THREE.Color() }, uHor: { value: new THREE.Color() }, uStars: { value: 1 }, uLight: { value: 0 }, uGlow: { value: new THREE.Color() }, uGlow2: { value: new THREE.Color() }, uHaze: { value: 0.5 } };

  // ---------------------------------------------------------------- sky dome (gradient + procedural stars), always centred on the camera
  const skyMat = track(new THREE.ShaderMaterial({ side: THREE.BackSide, depthWrite: false, fog: false, uniforms,
    vertexShader: "varying vec3 vP; void main(){ vP = position; vec4 p = modelViewMatrix * vec4(position,1.0); gl_Position = projectionMatrix * p; }",
    fragmentShader: `varying vec3 vP; uniform vec3 uTop,uMid,uHor,uGlow,uGlow2; uniform float uStars,uTime,uLight;
      float h(vec2 p){ return fract(sin(dot(p, vec2(127.1,311.7))) * 43758.5453); }
      void main(){ vec3 d = normalize(vP); float y = clamp(d.y, -0.2, 1.0); vec3 c = mix(uHor, uMid, smoothstep(0.0, 0.32, y)); c = mix(c, uTop, smoothstep(0.25, 0.9, y));
        float band = exp(-pow((y-0.04)*9.0, 2.0)); c += uGlow * band * 0.28 + uGlow2 * exp(-pow((y-0.10)*7.0, 2.0)) * 0.12 * (0.5 + 0.5*sin(atan(d.z,d.x)*3.0 + uTime*0.05));
        vec2 g = floor(vec2(atan(d.z,d.x)*80.0, d.y*160.0)); float s = step(0.9965, h(g)) * smoothstep(0.12, 0.5, d.y) * (0.6 + 0.4*sin(uTime*1.5 + h(g+7.0)*20.0)); c += vec3(s) * uStars * (1.0 - 0.8*uLight);
        c += vec3(0.07,0.11,0.2) * uLight; gl_FragColor = vec4(c, 1.0); }` }));
  const dome = noPick(new THREE.Mesh(track(new THREE.SphereGeometry(1900, 24, 16)), skyMat)); dome.renderOrder = -20; dome.frustumCulled = false; layers.sky.add(dome);

  // ---------------------------------------------------------------- textures
  const winTex = (cols, seed) => { const c = document.createElement("canvas"); c.width = 64; c.height = 256; const x = c.getContext("2d"); x.fillStyle = "#04061a"; x.fillRect(0, 0, 64, 256); let s = seed; const r = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
    for (let yy = 6; yy < 250; yy += 16) for (let xx = 6; xx < 58; xx += 14) if (r() < 0.38) { x.fillStyle = "#" + cols[Math.floor(r() * cols.length)].toString(16).padStart(6, "0"); x.globalAlpha = 0.5 + r() * 0.5; x.fillRect(xx, yy, 8, 9); } x.globalAlpha = 1; const t = track(new THREE.CanvasTexture(c)); t.colorSpace = THREE.SRGBColorSpace; t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 4; return t; };
  const blob = (() => { const c = document.createElement("canvas"); c.width = c.height = 128; const x = c.getContext("2d"), g = x.createRadialGradient(64, 64, 0, 64, 64, 64); g.addColorStop(0, "rgba(255,255,255,.9)"); g.addColorStop(0.5, "rgba(255,255,255,.25)"); g.addColorStop(1, "rgba(255,255,255,0)"); x.fillStyle = g; x.fillRect(0, 0, 128, 128); const t = track(new THREE.CanvasTexture(c)); return t; })();

  // ---------------------------------------------------------------- skyline layers (instanced towers by height class, windows are lit textures; no stretching)
  const wins = [winTex(P.win, 11), winTex(P.win, 29)]; const towerMats = [];
  function skyline(group, n, r0, r1, h0, h1, wMin, wMax, mirror) {
    const classes = 4, per = Math.ceil(n / classes); const beacons = [];
    for (let k = 0; k < classes; k++) {
      const hc = h0 + ((h1 - h0) * (k + 0.5)) / classes, geo = track(new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0)), uv = geo.attributes.uv; for (let i = 0; i < uv.count; i++) uv.setY(i, uv.getY(i) * (hc / 70));
      const mat = track(new THREE.MeshBasicMaterial({ map: wins[k % 2], color: 0xffffff })); towerMats.push(mat); const m = new THREE.InstancedMesh(geo, mat, per); const d = new THREE.Object3D(), col = new THREE.Color();
      for (let i = 0; i < per; i++) { const a = Math.random() * Math.PI * 2, r = rnd(r0, r1), w = rnd(wMin, wMax), hh = hc * rnd(0.8, 1.25); d.position.set(Math.cos(a) * r, 0, Math.sin(a) * r); d.scale.set(w, hh, w * rnd(0.8, 1.3)); d.rotation.y = 0; d.updateMatrix(); m.setMatrixAt(i, d.matrix); col.setHSL(0.6 + Math.random() * 0.12, 0.4, 0.26 + Math.random() * 0.3); m.setColorAt(i, col); if (hh > h1 * 0.7 && Math.random() < 0.5) beacons.push([d.position.x, hh + 2, d.position.z]); }
      m.instanceMatrix.needsUpdate = true; m.frustumCulled = false; noPick(m); group.add(m);
    }
    return beacons;
  }
  let beaconPts = [];
  beaconPts.push(...skyline(layers.far, Math.round(240 * K()), 1000, 1900, 260, 760, 34, 80));
  beaconPts.push(...skyline(layers.mid, Math.round(170 * K()), 680, 1000, 140, 400, 26, 56));
  beaconPts.push(...skyline(layers.near, Math.round(90 * K()), 470, 640, 70, 220, 18, 40));
  // megatowers: tiered hero skyscrapers with spires, glowing bands and holo rings
  const mega = []; (function () { const mat = track(new THREE.MeshBasicMaterial({ map: wins[0], color: 0xdde6ff })), band = track(new THREE.MeshBasicMaterial({ color: P.glow })); const n = Math.round(10 * Math.max(0.5, K()));
    for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2 + rnd(-0.15, 0.15), r = rnd(820, 1350), g = new THREE.Group(); let y = 0, w = rnd(46, 80); const tiers = 3 + Math.floor(Math.random() * 3); const H = rnd(420, 760);
      for (let t = 0; t < tiers; t++) { const th = (H / tiers) * rnd(0.8, 1.2), geo = track(new THREE.BoxGeometry(w, th, w * rnd(0.85, 1.15))); const uv = geo.attributes.uv; for (let q = 0; q < uv.count; q++) uv.setY(q, uv.getY(q) * (th / 30)); const m = noPick(new THREE.Mesh(geo, mat)); m.position.y = y + th / 2; g.add(m); const b = noPick(new THREE.Mesh(track(new THREE.BoxGeometry(w * 1.04, 2.2, w * 1.04)), band)); b.position.y = y + th; g.add(b); y += th; w *= rnd(0.7, 0.86); }
      const sp = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(0.5, 2.4, 90, 6)), band)); sp.position.y = y + 45; g.add(sp); g.position.set(Math.cos(a) * r, 0, Math.sin(a) * r); g.userData.top = y + 90; layers.far.add(g); mega.push(g); beaconPts.push([g.position.x, y + 92, g.position.z]); } })();
  // communication towers (lattice masts with rings and blinking tips)
  (function () { const mat = track(new THREE.MeshBasicMaterial({ color: 0x1a2a5a })), ring = track(new THREE.MeshBasicMaterial({ color: P.glow2 })); const n = Math.round(7 * Math.max(0.5, K())); for (let i = 0; i < n; i++) { const a = (i / n) * Math.PI * 2 + 0.3, r = rnd(400, 540), H = rnd(150, 260), g = new THREE.Group();
    const mast = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(1.2, 6, H, 4, 1, true)), track(new THREE.MeshBasicMaterial({ color: 0x24366e, wireframe: true })))); mast.position.y = H / 2; g.add(mast); for (let k = 1; k < 5; k++) { const rg = noPick(new THREE.Mesh(track(new THREE.TorusGeometry(6 - k * 1.1, 0.25, 4, 16)), ring)); rg.rotation.x = Math.PI / 2; rg.position.y = (H * k) / 5.4; g.add(rg); }
    g.position.set(Math.cos(a) * r, 0, Math.sin(a) * r); layers.mid.add(g); beaconPts.push([g.position.x, H + 3, g.position.z]); } })();

  // ---------------------------------------------------------------- blinking lights (aviation beacons + lit windows) in one shader-driven Points object
  const pointMat = (size, additive = true) => track(new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: additive ? THREE.AdditiveBlending : THREE.NormalBlending, fog: false, uniforms: { uTime: uniforms.uTime, uSize: { value: size }, uK: { value: 1 } },
    vertexShader: "attribute float aPhase; attribute float aSpeed; attribute vec3 aCol; varying vec3 vC; varying float vA; uniform float uTime,uSize; void main(){ vC = aCol; float b = 0.5 + 0.5*sin(uTime*aSpeed + aPhase*6.28); vA = pow(b, 3.0); vec4 mv = modelViewMatrix*vec4(position,1.0); gl_PointSize = clamp(uSize*(0.35+vA)*(900.0/-mv.z), 1.5, 26.0); gl_Position = projectionMatrix*mv; }",
    fragmentShader: "varying vec3 vC; varying float vA; void main(){ float d = length(gl_PointCoord-0.5); float a = smoothstep(0.5,0.0,d) * (0.25+0.75*vA); gl_FragColor = vec4(vC*(0.6+vA), a); }" }));
  function pointsFrom(list, color, size, speed) { const n = list.length, pos = new Float32Array(n * 3), ph = new Float32Array(n), sp = new Float32Array(n), cl = new Float32Array(n * 3); const c = new THREE.Color(color); list.forEach((p, i) => { pos.set(p, i * 3); ph[i] = Math.random(); sp[i] = speed * rnd(0.6, 1.4); cl.set([c.r, c.g, c.b], i * 3); });
    const g = track(new THREE.BufferGeometry()); g.setAttribute("position", new THREE.BufferAttribute(pos, 3)); g.setAttribute("aPhase", new THREE.BufferAttribute(ph, 1)); g.setAttribute("aSpeed", new THREE.BufferAttribute(sp, 1)); g.setAttribute("aCol", new THREE.BufferAttribute(cl, 3)); const o = noPick(new THREE.Points(g, pointMat(size))); o.frustumCulled = false; return o; }
  const beacons = pointsFrom(beaconPts, 0xff3040, 7, 2.2); layers.far.add(beacons);
  const winLights = []; for (let i = 0; i < Math.round(420 * K()); i++) { const a = Math.random() * 6.283, r = rnd(480, 1300); winLights.push([Math.cos(a) * r, rnd(10, 300), Math.sin(a) * r]); }
  const twinkle = pointsFrom(winLights, 0xffe9b0, 4, 0.6); layers.mid.add(twinkle);
  // distant city lights on the ground, out to the horizon
  const cityLights = (() => { const list = []; for (let i = 0; i < Math.round(1500 * K()); i++) { const a = Math.random() * 6.283, r = rnd(620, 2500); list.push([Math.cos(a) * r, 1.5, Math.sin(a) * r]); } const o = pointsFrom(list, 0xffc888, 3.2, 0.3); const col = o.geometry.attributes.aCol; for (let i = 0; i < list.length; i++) { const c = new THREE.Color(P.win[i % P.win.length]); col.setXYZ(i, c.r, c.g, c.b); } col.needsUpdate = true; layers.far.add(o); return o; })();
  const ground = noPick(new THREE.Mesh(track(new THREE.CircleGeometry(2600, 48).rotateX(-Math.PI / 2)), track(new THREE.MeshBasicMaterial({ color: 0x03041a })))); ground.position.y = -0.4; layers.far.add(ground);

  // ---------------------------------------------------------------- elevated highways with moving traffic
  const roads = []; (function () { const defs = [[520, 54, 0], [700, 92, 1.3], [900, 130, 2.6]], pillarGeo = track(new THREE.CylinderGeometry(1.6, 2.2, 1, 6).translate(0, 0.5, 0)), pillarMat = track(new THREE.MeshBasicMaterial({ color: 0x0a1030 }));
    defs.forEach(([R, Hh, ph], idx) => { const pts = []; for (let i = 0; i < 32; i++) { const a = (i / 32) * Math.PI * 2, rr = R + Math.sin(a * 3 + ph) * 40 + Math.sin(a * 5 + idx) * 22; pts.push(new THREE.Vector3(Math.cos(a) * rr, Hh + Math.sin(a * 2 + ph) * 8, Math.sin(a) * rr)); }
      const curve = new THREE.CatmullRomCurve3(pts, true), deck = noPick(new THREE.Mesh(track(new THREE.TubeGeometry(curve, 220, 3.4, 4, true)), track(new THREE.MeshBasicMaterial({ color: 0x0c1438 })))); (idx === 0 ? layers.infra : layers.far).add(deck);
      const edge = (off, col) => { const p = curve.getSpacedPoints(260).map((q, i, a) => { const t = curve.getTangentAt(i / 260); return new THREE.Vector3(q.x - t.z * off, q.y + 3.6, q.z + t.x * off); }); const l = noPick(new THREE.LineLoop(track(new THREE.BufferGeometry().setFromPoints(p)), track(new THREE.LineBasicMaterial({ color: col })))); return l; };
      const grp = idx === 0 ? layers.infra : layers.far; grp.add(edge(3.2, P.glow), edge(-3.2, P.glow2));
      const pn = Math.round(40 * K()), pm = new THREE.InstancedMesh(pillarGeo, pillarMat, pn), d = new THREE.Object3D(); for (let i = 0; i < pn; i++) { const q = curve.getPointAt(i / pn); d.position.set(q.x, 0, q.z); d.scale.set(1, q.y - 3, 1); d.updateMatrix(); pm.setMatrixAt(i, d.matrix); } pm.frustumCulled = false; noPick(pm); grp.add(pm);
      const n = Math.round(46 * K()), pos = new Float32Array(n * 3), col = new Float32Array(n * 3), ph2 = new Float32Array(n), ph3 = new Float32Array(n), cars = []; for (let i = 0; i < n; i++) { cars.push({ t: Math.random(), v: (i % 2 ? 1 : -1) * rnd(0.004, 0.008) * (900 / R), lane: i % 2 ? 1.5 : -1.5 }); const c = new THREE.Color(i % 2 ? 0xfff2c0 : 0xff4050); col.set([c.r, c.g, c.b], i * 3); ph2[i] = Math.random(); ph3[i] = 0.2; }
      const g = track(new THREE.BufferGeometry()); g.setAttribute("position", new THREE.BufferAttribute(pos, 3)); g.setAttribute("aPhase", new THREE.BufferAttribute(ph2, 1)); g.setAttribute("aSpeed", new THREE.BufferAttribute(ph3, 1)); g.setAttribute("aCol", new THREE.BufferAttribute(col, 3)); const pts2 = noPick(new THREE.Points(g, pointMat(6))); pts2.frustumCulled = false; grp.add(pts2); roads.push({ curve, cars, g, pos }); }); })();

  // ---------------------------------------------------------------- aircraft (silhouettes with blinking lights and a light trail)
  const planes = []; (function () { const mat = track(new THREE.MeshBasicMaterial({ color: 0x9fb4ff })); const n = mobile ? 2 : 4; for (let i = 0; i < n; i++) { const g = new THREE.Group(); const body = noPick(new THREE.Mesh(track(new THREE.BoxGeometry(2, 1.4, 10)), mat)), wing = noPick(new THREE.Mesh(track(new THREE.BoxGeometry(14, 0.3, 3)), mat)); g.add(body, wing);
    const lt = pointsFrom([[7, 0, 0], [-7, 0, 0], [0, 1, -5]], i % 2 ? 0xff3040 : 0x30ff90, 12, 3); g.add(lt); const trail = noPick(new THREE.Mesh(track(new THREE.PlaneGeometry(2, 60)), track(new THREE.MeshBasicMaterial({ color: P.glow, transparent: true, opacity: 0.25, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide })))); trail.rotation.x = Math.PI / 2; trail.position.z = -36; g.add(trail);
    g.userData = { r: rnd(520, 900), h: rnd(190, 330), a: Math.random() * 6.283, v: rnd(0.012, 0.025) * (i % 2 ? 1 : -1), tilt: rnd(-0.25, 0.25) }; layers.sky.add(g); planes.push(g); } })();

  // ---------------------------------------------------------------- atmosphere: haze wall, clouds, low fog, dust particles, searchlight beams, rain
  const hazeMat = track(new THREE.ShaderMaterial({ transparent: true, depthWrite: false, side: THREE.BackSide, blending: THREE.AdditiveBlending, fog: false, uniforms: { uGlow: uniforms.uGlow, uGlow2: uniforms.uGlow2, uHaze: uniforms.uHaze, uTime: uniforms.uTime },
    vertexShader: "varying vec3 vP; void main(){ vP = position; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }", fragmentShader: "varying vec3 vP; uniform vec3 uGlow,uGlow2; uniform float uHaze,uTime; void main(){ float y = vP.y / 340.0; float a = smoothstep(1.0, 0.0, y) * smoothstep(-0.05, 0.1, y); float a2 = a * (0.55 + 0.45*sin(atan(vP.z,vP.x)*5.0 + uTime*0.08)); gl_FragColor = vec4(mix(uGlow, uGlow2, 0.5+0.5*sin(atan(vP.z,vP.x)*2.0)) * a2 * 0.5 * uHaze, 1.0); }" }));
  const haze = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(1500, 1500, 340, 40, 1, true).translate(0, 160, 0)), hazeMat)); haze.renderOrder = -10; haze.frustumCulled = false; layers.sky.add(haze);
  const clouds = []; for (let i = 0; i < Math.round(14 * K()); i++) { const s = new THREE.Sprite(track(new THREE.SpriteMaterial({ map: blob, color: 0x6a7ad0, transparent: true, opacity: 0.12, depthWrite: false, fog: false }))); const a = Math.random() * 6.283, r = rnd(700, 1400); s.position.set(Math.cos(a) * r, rnd(300, 520), Math.sin(a) * r); s.scale.set(rnd(420, 800), rnd(110, 200), 1); s.userData = { a, r, sp: rnd(0.0006, 0.0016), y: s.position.y }; noPick(s); layers.sky.add(s); clouds.push(s); }
  const lowFog = []; for (let i = 0; i < Math.round(9 * K()); i++) { const s = new THREE.Sprite(track(new THREE.SpriteMaterial({ map: blob, color: P.glow, transparent: true, opacity: 0.06, depthWrite: false, depthTest: false }))); const a = Math.random() * 6.283, r = rnd(70, 230); s.position.set(Math.cos(a) * r, rnd(3, 22), Math.sin(a) * r); s.scale.set(rnd(120, 260), rnd(24, 44), 1); s.userData = { a, r, sp: rnd(0.003, 0.008) * (Math.random() < 0.5 ? 1 : -1) }; s.renderOrder = -5; noPick(s); layers.near.add(s); lowFog.push(s); }
  const dust = (() => { const n = Math.round(260 * K()), list = []; for (let i = 0; i < n; i++) list.push([rnd(-240, 240), rnd(2, 95), rnd(-240, 240)]); const o = pointsFrom(list, 0x9fe8ff, 2.4, 0.8); o.userData.base = list.map((p) => p.slice()); layers.near.add(o); return o; })();
  const beams = []; (function () { const mat = track(new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide, fog: false, uniforms: { uCol: { value: new THREE.Color(P.glow) }, uTime: uniforms.uTime }, vertexShader: "varying float vY; void main(){ vY = position.y; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }", fragmentShader: "varying float vY; uniform vec3 uCol; void main(){ float t = clamp((vY+130.0)/260.0,0.0,1.0); gl_FragColor = vec4(uCol * (1.0-t) * 0.35, 1.0); }" }));
    const n = Math.round(6 * Math.max(0.5, K())); for (let i = 0; i < n; i++) { const g = new THREE.Group(), cone = noPick(new THREE.Mesh(track(new THREE.CylinderGeometry(0.8, 15, 260, 12, 1, true)), mat)); cone.position.y = 130; g.add(cone); const a = (i / n) * Math.PI * 2 + 0.5, r = rnd(500, 900); g.position.set(Math.cos(a) * r, 0, Math.sin(a) * r); g.userData = { ph: Math.random() * 6.28, sp: rnd(0.05, 0.12), lean: rnd(0.25, 0.5), dir: rnd(0, 6.28), mat }; layers.mid.add(g); beams.push(g); } })();
  const rainMat = track(new THREE.ShaderMaterial({ transparent: true, depthWrite: false, fog: false, uniforms: { uTime: uniforms.uTime, uAlpha: { value: 0 } },
    vertexShader: "attribute float aSeed; attribute float aEnd; varying float vA; uniform float uTime; void main(){ vec3 p = position; float h = 220.0; float y = mod(p.y - uTime*(110.0+aSeed*60.0), h); p.y = y + aEnd*3.2; p.x += sin(uTime*0.4+aSeed*30.0)*1.5 + aEnd*0.35; vA = smoothstep(0.0, 14.0, y) * smoothstep(h, h-30.0, y); gl_Position = projectionMatrix*modelViewMatrix*vec4(p,1.0); }",
    fragmentShader: "varying float vA; uniform float uAlpha; void main(){ gl_FragColor = vec4(0.62,0.85,1.0, vA*0.42*uAlpha); }" }));
  const rain = (() => { const n = Math.round((mobile ? 420 : 1100) * (low ? 0.4 : 1)), pos = new Float32Array(n * 6), seed = new Float32Array(n * 2), end = new Float32Array(n * 2); for (let i = 0; i < n; i++) { const x = rnd(-260, 260), y = rnd(0, 220), z = rnd(-260, 260), s = Math.random(); pos.set([x, y, z, x, y, z], i * 6); seed[i * 2] = seed[i * 2 + 1] = s; end[i * 2] = 0; end[i * 2 + 1] = 1; }
    const g = track(new THREE.BufferGeometry()); g.setAttribute("position", new THREE.BufferAttribute(pos, 3)); g.setAttribute("aSeed", new THREE.BufferAttribute(seed, 1)); g.setAttribute("aEnd", new THREE.BufferAttribute(end, 1)); const o = noPick(new THREE.LineSegments(g, rainMat)); o.frustumCulled = false; o.visible = false; layers.near.add(o); return o; })();

  // ---------------------------------------------------------------- presets, lighting, per-frame update
  function applyPreset(name) {
    if (!PRESETS[name]) return; preset = name; P = PRESETS[name]; uniforms.uTop.value.set(P.top); uniforms.uMid.value.set(P.mid); uniforms.uHor.value.set(P.hor); uniforms.uGlow.value.set(P.glow); uniforms.uGlow2.value.set(P.glow2); uniforms.uStars.value = P.stars; uniforms.uHaze.value = P.haze * (cfg.fx.atmosphere === false ? 0 : 1);
    towerMats.forEach((m) => m.color.set(0xffffff)); lowFog.forEach((s) => s.material.color.set(P.glow)); clouds.forEach((s) => s.material.color.set(name === "rain" ? 0x2a3550 : name === "evening" ? 0xc07ab0 : name === "neon" ? 0x8a4ab8 : 0x5a6ac8));
    beams.forEach((b) => b.userData.mat.uniforms.uCol.value.set(P.glow)); roads.forEach(() => {}); applyFlags(); setLight(light); }
  function applyFlags() { const atm = cfg.fx.atmosphere !== false; rain.visible = !!(cfg.fx.rain || P.rain) && atm; rainMat.uniforms.uAlpha.value = rain.visible ? 1 : 0; haze.visible = atm; clouds.forEach((c) => (c.visible = atm)); lowFog.forEach((c) => (c.visible = atm)); dust.visible = atm; beams.forEach((b) => (b.visible = atm)); planes.forEach((p) => (p.visible = cfg.fx.aircraft !== false)); layers.far.visible = layers.mid.visible = layers.near.visible = cfg.fx.skyline !== false; layers.infra.visible = cfg.fx.skyline !== false; uniforms.uHaze.value = P.haze * (atm ? 1 : 0); }
  const fogA = new THREE.Color(), fogB = new THREE.Color();
  function setLight(f) { light = f; uniforms.uLight.value = f; fogA.set(P.fogN); fogB.set(P.fogD); scene.fog.color.copy(fogA).lerp(fogB, f * 0.7); scene.background = null; }
  const tgt = new THREE.Vector3();
  function update(dt) {
    time += dt; frame++; uniforms.uTime.value = time; tgt.copy(controls.target);
    layers.sky.position.set(camera.position.x, 0, camera.position.z); dome.position.y = 0;                                                    // the sky is always centred on the viewer: it can never show an edge
    for (const k of ["far", "mid", "infra", "near"]) layers[k].position.set(tgt.x * FOLLOW[k], 0, tgt.z * FOLLOW[k]);                         // nearer layers follow the camera less → parallax
    layers.sky.children.forEach((c) => { if (c.userData && c.userData.sp && c.isSprite) { c.userData.a += c.userData.sp * dt; c.position.x = Math.cos(c.userData.a) * c.userData.r; c.position.z = Math.sin(c.userData.a) * c.userData.r; } });
    if (cfg.fx.aircraft !== false) for (const p of planes) { const u = p.userData; u.a += u.v * dt; p.position.set(Math.cos(u.a) * u.r, u.h + Math.sin(u.a * 3) * 8, Math.sin(u.a) * u.r); p.rotation.y = -u.a + (u.v > 0 ? 0 : Math.PI); p.rotation.z = u.tilt; }
    if (frame % 2 === 0) for (const rd of roads) { const a = rd.g.attributes.position; rd.cars.forEach((c, i) => { c.t = (c.t + c.v * dt * 2 + 1) % 1; const q = rd.curve.getPointAt(c.t), tt = rd.curve.getTangentAt(c.t); a.setXYZ(i, q.x - tt.z * c.lane, q.y + 4.2, q.z + tt.x * c.lane); }); a.needsUpdate = true; }
    if (cfg.fx.atmosphere !== false) { lowFog.forEach((s) => { s.userData.a += s.userData.sp * dt; s.position.x = Math.cos(s.userData.a) * s.userData.r; s.position.z = Math.sin(s.userData.a) * s.userData.r; });
      const dp = dust.geometry.attributes.position, base = dust.userData.base; if (frame % 2 === 0) for (let i = 0; i < base.length; i++) { dp.setXYZ(i, base[i][0] + Math.sin(time * 0.3 + i) * 3, base[i][1] + ((time * (1.5 + (i % 5) * 0.4)) % 95), base[i][2] + Math.cos(time * 0.27 + i * 1.7) * 3); if (dp.getY(i) > 97) dp.setY(i, 2); } dp.needsUpdate = true;
      beams.forEach((b) => { const u = b.userData; b.rotation.z = Math.sin(time * u.sp + u.ph) * u.lean; b.rotation.x = Math.cos(time * u.sp * 0.8 + u.ph) * u.lean * 0.6; }); rain.position.set(tgt.x, 0, tgt.z); }
  }
  function setLow(v) { low = !!v; }
  noPick(dome);
  applyPreset(preset);
  const api = { preset: () => preset, presets: () => Object.keys(PRESETS), layers: () => Object.fromEntries(Object.entries(layers).map(([k, g]) => [k, { x: g.position.x, z: g.position.z, children: g.children.length, visible: g.visible }])), follow: FOLLOW,
    counts: () => ({ megatowers: mega.length, beacons: beaconPts.length, windows: winLights.length, cityLights: cityLights.geometry.attributes.position.count, highways: roads.length, highwayCars: roads.reduce((s, r) => s + r.cars.length, 0), aircraft: planes.length, clouds: clouds.length, dust: dust.geometry.attributes.position.count, beams: beams.length, rainStreaks: rain.geometry.attributes.position.count / 2 }),
    rainActive: () => rain.visible, aircraft: () => planes.map((p) => [p.position.x, p.position.y, p.position.z]), skyColors: () => [uniforms.uTop.value.getHexString(), uniforms.uMid.value.getHexString(), uniforms.uHor.value.getHexString()], fogColor: () => scene.fog.color.getHexString(), dust: () => Array.from(dust.geometry.attributes.position.array.slice(0, 6)),
    pickable: () => { let n = 0; root.traverse((o) => { if (o.raycast && o.raycast.toString().length > 12 && (o.isMesh || o.isPoints || o.isLine)) { const hit = []; try { o.raycast({ ray: { intersectsSphere() { return true; } } }, hit); } catch { /* ignore */ } n += hit.length; } }); return n; }, time: () => time, mobile: () => mobile, low: () => low };
  return { root, layers, update, applyPreset, applyFlags, setLight, setLow, api, preset: () => preset, dispose() { scene.remove(root); disp.forEach((d) => d.dispose?.()); } };
}
