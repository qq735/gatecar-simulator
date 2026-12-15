import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';
import { GLTFLoader } from './vendor/GLTFLoader.js';
import { mergeGeometries } from './vendor/BufferGeometryUtils.js';

// A view adapter only. The Python simulator owns all motion and sensor state.
const FLOOR = .005;
const INTERPOLATION_DELAY_S = .08;
const TRACE_CAPACITY = 6000;
const v3 = (x, y, height = 0) => new THREE.Vector3(x, height, -y);
const closeLess = points => {
  const p = points.map(q => [Number(q[0]), Number(q[1])]);
  if (p.length > 1 && Math.hypot(p[0][0] - p.at(-1)[0], p[0][1] - p.at(-1)[1]) < 1e-8) p.pop();
  return p;
};

function shapeOf(exterior, holes = []) {
  const shape = new THREE.Shape(closeLess(exterior).map(p => new THREE.Vector2(...p)));
  for (const hole of holes) shape.holes.push(new THREE.Path(closeLess(hole).map(p => new THREE.Vector2(...p))));
  return shape;
}

function sheet(exterior, holes, thickness, material) {
  const geo = new THREE.ExtrudeGeometry(shapeOf(exterior, holes), {
    depth: thickness, steps: 1, bevelEnabled: false, curveSegments: 16,
  });
  geo.rotateX(-Math.PI / 2);
  const mesh = new THREE.Mesh(geo, material);
  mesh.receiveShadow = true;
  return mesh;
}

function circlePoints(x, y, r, n = 40) {
  return Array.from({ length: n }, (_, i) => [x + r * Math.cos(i * 2 * Math.PI / n), y + r * Math.sin(i * 2 * Math.PI / n)]);
}

function material(color, roughness = .65, metalness = 0) {
  return new THREE.MeshStandardMaterial({ color, roughness, metalness });
}

function box(w, h, d, mat, x = 0, y = 0, z = 0) {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
  mesh.position.set(x, y, z);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function cylinder(r, height, mat, segments = 32) {
  const mesh = new THREE.Mesh(new THREE.CylinderGeometry(r, r, height, segments), mat);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

function horizontalRing(r, tube, mat) {
  const mesh = new THREE.Mesh(new THREE.TorusGeometry(r, tube, 8, 48), mat);
  mesh.rotation.x = Math.PI / 2;
  mesh.castShadow = true;
  return mesh;
}

function disposeTree(tree) {
  const geometries = new Set(), materials = new Set(), textures = new Set();
  tree.traverse(o => {
    if (o.geometry) geometries.add(o.geometry);
    for (const m of (Array.isArray(o.material) ? o.material : [o.material])) {
      if (!m) continue;
      materials.add(m);
      for (const value of Object.values(m)) if (value?.isTexture) textures.add(value);
    }
  });
  geometries.forEach(g => g.dispose());
  materials.forEach(m => m.dispose());
  textures.forEach(t => t.dispose());
}

function label(text, color = '#263849') {
  const canvas = document.createElement('canvas');
  canvas.width = 256; canvas.height = 96;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, 256, 96);
  ctx.font = 'bold 44px Microsoft YaHei, sans-serif';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.lineWidth = 10; ctx.strokeStyle = '#ffffff'; ctx.strokeText(text, 128, 48);
  ctx.fillStyle = color; ctx.fillText(text, 128, 48);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: texture, depthWrite: false }));
  sprite.scale.set(.43, .16, 1);
  return sprite;
}

function rampProfile(f) {
  const theta = THREE.MathUtils.degToRad(f.slope_deg || 20), r = f.transition_radius_m || .15;
  const height = f.height_m || .12, plateau = f.flat_platform_m || .28;
  const straight = (height - 2 * r * (1 - Math.cos(theta))) / Math.sin(theta);
  const rise = [];
  for (let i = 0; i <= 16; i++) {
    const a = theta * i / 16;
    rise.push([r * Math.sin(a), r * (1 - Math.cos(a))]);
  }
  const x1 = r * Math.sin(theta), h1 = r * (1 - Math.cos(theta));
  const x2 = x1 + straight * Math.cos(theta), h2 = h1 + straight * Math.sin(theta);
  rise.push([x2, h2]);
  for (let i = 1; i <= 16; i++) {
    const a = theta * (1 - i / 16);
    rise.push([x2 + r * (Math.sin(theta) - Math.sin(a)), h2 + r * (Math.cos(a) - Math.cos(theta))]);
  }
  const approach = rise.at(-1)[0], length = 2 * approach + plateau;
  const profile = [...rise, [approach + plateau, height], ...rise.slice(0, -1).reverse().map(([x, h]) => [length - x, h])];
  return { points: profile.map(([x, h]) => [x - length / 2, h]), length };
}

function rampHeight(f, x, y) {
  const heading = f.heading_rad || 0, dx = x - f.centre[0], dy = y - f.centre[1];
  const u = dx * Math.cos(heading) + dy * Math.sin(heading), lateral = -dx * Math.sin(heading) + dy * Math.cos(heading);
  if (Math.abs(lateral) > (f.width_m || .45) / 2) return 0;
  const profile = f.__renderProfile || rampProfile(f).points;
  if (u < profile[0][0] || u > profile.at(-1)[0]) return 0;
  for (let i = 1; i < profile.length; i++) {
    if (u <= profile[i][0]) {
      const a = profile[i - 1], b = profile[i];
      return a[1] + (u - a[0]) / Math.max(1e-10, b[0] - a[0]) * (b[1] - a[1]);
    }
  }
  return 0;
}

export class ThreeView {
  constructor(container, {bufferByArrival = false} = {}) {
    this.bufferByArrival = bufferByArrival;
    if (!container) throw new Error('缺少3D视图容器。');
    this.container = container;
    this.disposed = false;
    this._needsRender = true;
    this.track = null; this.snapshot = null; this.cameraMode = 'orbit'; this.routeVisible = false;
    this.wheelAngles = [0, 0, 0]; this.lastTime = 0;
    this.poseSamples = []; this.renderTimeS = 0; this.renderYawRad = 0;
    this._lastFrameMs = performance.now(); this._fpsStartMs = this._lastFrameMs; this._fpsFrames = 0;
    this._traceCount = 0; this._traceFirst = null;
    this.collisionMarker = null;
    this._diagnostics = { engine: 'Three.js', ready: false, modelLoaded: false, modelKind: 'procedural-three-wheel-fallback',
      roadPolygons: 0, roadHoles: 0, wheelCount: 3, rampPoseIsVisualOnly: true,
      interpolationDelayMs: INTERPOLATION_DELAY_S * 1000, renderFrameCount: 0, renderFPS: 0,
      poseSampleCount: 0, traceGeometryBuilds: 0, tracePointCount: 0, collisionMarkerVisible: false,
      collisionPointM: null, collisionKind: null, collisionFeatureId: null, collisionPart: null };
    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' });
    // One device pixel is sufficient for this control/inspection viewport and
    // avoids multiplying software-WebGL fragment work on high-DPI screens.
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1));
    this.renderer.setClearColor('#dce5eb');
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.08;
    this.renderer.shadowMap.enabled = false;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.domElement.style.cssText = 'width:100%;height:100%;display:block;touch-action:none';
    container.appendChild(this.renderer.domElement);
    this._contextLost = e => {
      e.preventDefault(); this._diagnostics.contextLost = true;
      container.dispatchEvent(new CustomEvent('threeviewerror', { detail: { message: '3D显卡上下文已丢失，可切回2D或刷新。' } }));
    };
    this.renderer.domElement.addEventListener('webglcontextlost', this._contextLost);
    this._contextRestored = () => { this._needsRender = true; };
    this.renderer.domElement.addEventListener('webglcontextrestored', this._contextRestored);
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#dce5eb');
    this.camera = new THREE.PerspectiveCamera(42, 1, .02, 60);
    this.camera.position.set(8, 8, 6);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this._cameraChanged = () => { this._needsRender = true; };
    this.controls.addEventListener('change', this._cameraChanged);
    this.controls.enableDamping = true; this.controls.dampingFactor = .085;
    this.controls.minDistance = .18; this.controls.maxDistance = 26;
    this.controls.maxPolarAngle = Math.PI / 2 - .015;
    this.controls.target.set(4.465, 0, -2.49);
    this.scene.add(new THREE.HemisphereLight('#eaf4ff', '#7d8790', 2.15));
    const sun = new THREE.DirectionalLight('#fff7e7', 3.1);
    sun.position.set(1, 11, 5); sun.target.position.set(4.3, 0, -2.4);
    sun.castShadow = false;
    Object.assign(sun.shadow.camera, { left: -7, right: 7, top: 7, bottom: -7, near: .1, far: 28 });
    sun.shadow.camera.updateProjectionMatrix();
    sun.shadow.mapSize.set(1024, 1024); sun.shadow.bias = -.00008; sun.shadow.normalBias = .012;
    this.scene.add(sun, sun.target);
    this.world = new THREE.Group(); this.scene.add(this.world);
    this.vehicleRoot = new THREE.Group(); this.vehiclePitch = new THREE.Group();
    this.vehicleRoot.add(this.vehiclePitch); this.scene.add(this.vehicleRoot);
    const contactShadow = new THREE.Mesh(new THREE.CircleGeometry(1, 32), new THREE.MeshBasicMaterial({ color: '#142033', transparent: true, opacity: .17, depthWrite: false }));
    contactShadow.rotation.x = -Math.PI / 2; contactShadow.scale.set(.13, .092, 1); contactShadow.position.set(.07, .0004, 0);
    this.vehicleRoot.add(contactShadow);
    this._buildFallback(.137, .155);
    this._loadCad();
    this._loadLegacy();
    this._loadCamera();
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(container);
    this.resize(); this.fit();
    this._animate = now => {
      if (this.disposed) return;
      this.frame = requestAnimationFrame(this._animate);
      const dt = Math.max(0, Math.min(.1, (now - this._lastFrameMs) / 1000));
      this._lastFrameMs = now;
      if (!this.container.clientWidth || !this.container.clientHeight) return;
      if (this.poseSamples.length && this.renderTimeS < this.poseSamples.at(-1).t) {
        const previous = this.renderTimeS;
        this._renderBufferedPose(now);
        if (previous !== this.renderTimeS) this._needsRender = true;
      }
      if (this.cameraMode === 'follow' && this.snapshot) this._followCamera(false, dt);
      else this.controls.update();
      if (now - this._fpsStartMs >= 1000) {
        this._diagnostics.renderFPS = this._fpsFrames * 1000 / (now - this._fpsStartMs);
        this._fpsFrames = 0; this._fpsStartMs = now;
      }
      // A paused CAD view can contain hundreds of thousands of triangles. Let
      // the compositor reuse the last image while the scene and camera are still.
      if (!this._needsRender) return;
      this._needsRender = false;
      this.renderer.render(this.scene, this.camera);
      this._diagnostics.renderCalls = this.renderer.info.render.calls;
      this._diagnostics.triangles = this.renderer.info.render.triangles;
      this._diagnostics.ready = Boolean(this.track);
      this._diagnostics.renderFrameCount++;
      this._fpsFrames++;
    };
    this.frame = requestAnimationFrame(this._animate);
  }

  _loadCad() {
    new GLTFLoader().load('./assets/vehicle_threewheel.glb', gltf => {
      if (this.disposed) { disposeTree(gltf.scene); return; }
      const original = gltf.scene, groups = new Map(), parts = [];
      original.updateMatrixWorld(true);
      original.traverse(o => {
        if (!o.isMesh || Array.isArray(o.material)) return;
        parts.push(o.name);
        const m = o.material;
        const key = JSON.stringify({ color: m.color?.toArray(), emissive: m.emissive?.toArray(), roughness: m.roughness, metalness: m.metalness, opacity: m.opacity, side: m.side });
        if (!groups.has(key)) groups.set(key, { material: m.clone(), geometries: [], names: [] });
        const group = groups.get(key), geometry = o.geometry.clone();
        geometry.applyMatrix4(o.matrixWorld);
        // The shipped CAD uses POSITION/NORMAL and no textures. Strip unused
        // attributes so equal-material pieces can share one static draw call.
        for (const attribute of Object.keys(geometry.attributes)) if (!['position', 'normal'].includes(attribute)) geometry.deleteAttribute(attribute);
        group.geometries.push(geometry); group.names.push(o.name);
      });
      this.cadModel = new THREE.Group(); this.cadModel.name = 'Latest CAD, material-batched';
      for (const group of groups.values()) {
        const geometry = mergeGeometries(group.geometries, false);
        if (geometry) {
          const mesh = new THREE.Mesh(geometry, group.material);
          mesh.name = group.names.join(' | '); mesh.userData.sourcePartNames = group.names;
          this.cadModel.add(mesh);
        } else {
          for (let i = 0; i < group.geometries.length; i++) {
            const mesh = new THREE.Mesh(group.geometries[i].clone(), group.material); mesh.name = group.names[i]; this.cadModel.add(mesh);
          }
        }
        group.geometries.forEach(geometry => geometry.dispose());
      }
      disposeTree(original);
      this.vehiclePitch.add(this.cadModel);
      this._needsRender = true;
      this._syncDisplayModel();
      this._diagnostics.modelLoaded = true;
      this._diagnostics.modelKind = 'latest-solidworks-three-wheel-CAD';
      this._diagnostics.sourceMeshCount = parts.length;
      this._diagnostics.sourcePartNames = parts;
      this._diagnostics.modelMeshCount = this.cadModel.children.length;
      this._diagnostics.batchedMeshCount = this.cadModel.children.length;
      this.container.dispatchEvent(new CustomEvent('threeviewmodelloaded', { detail: this._diagnostics }));
    }, undefined, err => {
      this._diagnostics.modelLoaded = false;
      this._diagnostics.modelError = String(err?.message || '车模文件尚未加载，显示三轮简化模型。');
    });
  }

  _loadCamera() {
    new GLTFLoader().load('./assets/camera_mount.glb', gltf => {
      if (this.disposed) { disposeTree(gltf.scene); return; }
      this.cameraModel = gltf.scene;
      this.cameraModel.name = 'Seekfree camera,8x6x200mm pole and adjustable mount';
      this.vehiclePitch.add(this.cameraModel);
      this._syncDisplayModel();
      this._needsRender = true;
      let parts = 0;
      this.cameraModel.traverse(o => { if (o.isMesh) parts++; });
      this._diagnostics.cameraModelLoaded = true;
      this._diagnostics.cameraAttachmentParts = parts;
      this._diagnostics.cameraPoleXM = .064;
      this._diagnostics.cameraPrintedBaseMatchesAsset = true;
      this._diagnostics.cameraVisualOnly = true;
      if (this.cameraMode === 'follow') this._followCamera(true);
    }, undefined, err => {
      this._diagnostics.cameraModelLoaded = false;
      this._diagnostics.cameraModelError = String(err?.message || 'Camera attachment failed to load');
    });
  }

  _buildFallback(L, T) {
    if (this.fallback) { this.vehiclePitch.remove(this.fallback); disposeTree(this.fallback); }
    this.fallback = new THREE.Group(); this.vehiclePitch.add(this.fallback);
    this.fallback.visible = !this.cadModel || Math.abs(L - .137) > 1e-6;
    const teal = material('#138b8e', .5), dark = material('#263136', .55), tire = material('#12191c', .85),
      red = material('#c44827', .6), metal = material('#b7c4cb', .33, .65), copper = material('#e58d3e', .4, .5);
    const lower = sheet([[-.012, -.062], [.043, -.062], [.043, -.08], [.119, -.08], [.119, .08], [.043, .08], [.043, .062], [-.012, .062]],
      [circlePoints(.078, -.038, .0256), circlePoints(.078, .038, .0256)], .003, dark);
    lower.position.y = .0096; this.fallback.add(lower);
    const upper = sheet([[.032, -.04], [.041, -.075], [.115, -.075], [.119, -.04], [.179, -.04], [.17, 0], [.179, .04],
      [.119, .04], [.115, .075], [.041, .075], [.032, .04]],
      [circlePoints(.078, -.038, .0256), circlePoints(.078, .038, .0256),
        [[.110, -.010], [.118, -.018], [.152, -.018], [.162, -.010], [.162, .010], [.152, .018], [.118, .018], [.110, .010]]], .003, teal);
    upper.position.y = .0126; this.fallback.add(upper);
    this.fallbackWheels = [];
    for (const lateral of [T / 2, -T / 2]) {
      const pivot = new THREE.Group(); pivot.position.set(0, .032, -lateral);
      const wheel = cylinder(.032, .027, tire); wheel.rotation.x = Math.PI / 2; pivot.add(wheel);
      const rim = cylinder(.023, .028, metal); rim.rotation.x = Math.PI / 2; pivot.add(rim);
      for (let k = 0; k < 6; k++) {
        const a = k * Math.PI / 3;
        pivot.add(box(.003, .024, .029, dark, .014 * Math.cos(a), .014 * Math.sin(a), 0));
      }
      this.fallback.add(pivot); this.fallbackWheels.push(pivot);
      const motor = cylinder(.014, .044, metal); motor.rotation.x = Math.PI / 2;
      motor.position.set(.023, .026, -Math.sign(lateral) * .027); this.fallback.add(motor);
      this.fallback.add(box(.004, .039, .005, metal, .009, .032, -Math.sign(lateral) * .048));
    }
    const omni = new THREE.Group(); omni.position.set(L, .029, 0);
    const hub = cylinder(.0245, .026, red); hub.rotation.x = Math.PI / 2; omni.add(hub);
    for (const row of [-.0065, .0065]) for (let k = 0; k < 8; k++) {
      const a = k * Math.PI / 4 + (row > 0 ? Math.PI / 8 : 0);
      const roller = new THREE.Mesh(new THREE.SphereGeometry(1, 12, 8), tire);
      roller.scale.set(.006, .007, .006);
      roller.position.set(.023 * Math.cos(a), .023 * Math.sin(a), -row);
      roller.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), new THREE.Vector3(-Math.sin(a), Math.cos(a), 0));
      omni.add(roller);
    }
    this.fallback.add(omni); this.fallbackWheels.push(omni);
    this.fallback.add(box(.048, .003, .07, metal, .138, .065, 0));
    for (const x of [.118, .158]) for (const z of [-.031, .031]) {
      const post = cylinder(.004, .049, metal, 12); post.position.set(x, .04, z); this.fallback.add(post);
    }
    this.fallbackFans = [];
    for (const z of [-.038, .038]) {
      const shroud = new THREE.Mesh(new THREE.CylinderGeometry(.0277, .0277, .034, 36, 1, true), teal);
      shroud.material = shroud.material.clone(); shroud.material.side = THREE.DoubleSide;
      shroud.position.set(.078, .0376, z); shroud.castShadow = true; this.fallback.add(shroud);
      const lip = horizontalRing(.029, .0025, teal); lip.position.set(.078, .0226, z); this.fallback.add(lip);
      const motor = cylinder(.012, .068, copper); motor.position.set(.078, .0716, z); this.fallback.add(motor);
      const rotor = new THREE.Group(); rotor.position.set(.078, .029, z);
      const cap = cylinder(.006, .006, dark); rotor.add(cap);
      for (let k = 0; k < 8; k++) {
        const blade = box(.02, .0012, .004, copper, .015, 0, 0);
        const arm = new THREE.Group(); arm.rotation.y = k * Math.PI / 4; arm.add(blade); rotor.add(arm);
      }
      this.fallback.add(rotor); this.fallbackFans.push(rotor);
      for (const y of [.033, .1086]) {
        const ring = horizontalRing(.033, .0012, metal); ring.position.set(.078, y, z); this.fallback.add(ring);
      }
      for (let k = 0; k < 6; k++) {
        const a = k * Math.PI / 3, post = cylinder(.0009, .0756, metal, 8);
        post.position.set(.078 + .0327 * Math.cos(a), .0708, z + .0327 * Math.sin(a)); this.fallback.add(post);
      }
    }
  }

  setTrack(track) {
    this._needsRender = true;
    this.track = track;
    this._updateCollision(null);
    if (this.world) { this.scene.remove(this.world); disposeTree(this.world); }
    this.world = new THREE.Group(); this.scene.add(this.world);
    const blue = material(track.background_color || '#374373', .95), white = material(track.road_color || '#ffffff', .9),
      border = new THREE.LineBasicMaterial({ color: '#60778b' });
    const room = sheet(track.room.vertices, [], .018, blue); room.position.y = -.019; this.world.add(room);
    const edge = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(closeLess(track.room.vertices).map(p => v3(...p, .001))), border);
    this.world.add(edge);
    this._diagnostics.roadPolygons = track.road.polygons.length;
    this._diagnostics.roadHoles = track.road.polygons.reduce((n, p) => n + (p.holes?.length || 0), 0);
    this._diagnostics.sourceMapSHA256 = track.source_map_sha256;
    for (const p of track.road.polygons) {
      const road = sheet(p.exterior, p.holes || [], .004, white); road.position.y = .001; this.world.add(road);
    }
    this.ramps = [];
    this.bumps = [];
    this._diagnostics.featureKinds=(track.features||[]).filter(f=>!f.collision_only).map(f=>f.kind);
    this._diagnostics.environment=track.environment;
    for (const f of track.features || []) this._feature(f);
    this.routeGroup = new THREE.Group(); this.world.add(this.routeGroup);
    const positions = track.route.points.map(p => v3(...p, .010));
    this.routeGroup.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(positions), new THREE.LineBasicMaterial({ color: '#f9a152' })));
    this.routeGroup.visible = this.routeVisible;
    const traceGeometry = new THREE.BufferGeometry();
    this.tracePositions = new Float32Array(TRACE_CAPACITY * 3);
    traceGeometry.setAttribute('position', new THREE.BufferAttribute(this.tracePositions, 3).setUsage(THREE.DynamicDrawUsage));
    traceGeometry.setDrawRange(0, 0);
    this.trace = new THREE.Line(traceGeometry, new THREE.LineBasicMaterial({ color: '#f4c448' }));
    // Bounds would otherwise need rescanning the full history on every append.
    this.trace.frustumCulled = false;
    this._traceCount = 0; this._traceFirst = null;
    this._diagnostics.traceGeometryBuilds++;
    this.world.add(this.trace);
    const start = track.start;
    if (start) {
      const halo = horizontalRing(.095, .004, material('#25bda2', .7));
      halo.position.copy(v3(start.x_m, start.y_m, .008)); this.world.add(halo);
    }
    this.fit();
  }

  _feature(f) {
    const group = new THREE.Group(); group.position.copy(v3(...f.centre, FLOOR));
    group.rotation.y = f.heading_rad || 0;
    const steel = material('#9eafb7', .4, .55);
    if (f.kind === 'ramp') {
      const { points, length } = rampProfile(f); f.__renderProfile = points; this.ramps.push(f);
      const section = new THREE.Shape(); section.moveTo(-length / 2, 0);
      for (const p of points.slice(1)) section.lineTo(...p);
      section.lineTo(length / 2, 0); section.closePath();
      const geo = new THREE.ExtrudeGeometry(section, { depth: f.width_m || .45, bevelEnabled: false, steps: 1 });
      geo.translate(0, 0, -(f.width_m || .45) / 2);
      const mesh = new THREE.Mesh(geo, material('#f8f8f4', .88)); mesh.castShadow = true; mesh.receiveShadow = true; group.add(mesh);
      const railmat = new THREE.LineBasicMaterial({ color: '#85b1b4' });
      for (const z of [-(f.width_m || .45) / 2, (f.width_m || .45) / 2]) {
        group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(points.map(([x, h]) => new THREE.Vector3(x, h + .001, z))), railmat));
      }
    } else if (f.kind === 'brick' || f.kind === 'obstacle') {
      if (!f.collision_only) {
        if (f.radius_m) {
          const mesh=cylinder(f.radius_m,f.height_m||.2,material(f.color||'#ac563f',.9));
          mesh.position.y=(f.height_m||.2)/2;group.add(mesh);
        } else group.add(box(f.length_m || .24, f.height_m || .053, f.width_m || .115, material(f.color||'#ac563f', .9), 0, (f.height_m || .053) / 2, 0));
      }
    } else if (f.kind === 'cone') {
      const height = f.height_m || .12, radius = f.base_radius_m || .025;
      const cone = new THREE.Mesh(new THREE.ConeGeometry(radius, height, 24), material('#2b659b', .9));
      cone.position.y = height / 2; cone.castShadow = true; group.add(cone);
      group.add(box(radius * 2, .004, radius * 2, material('#26547d'), 0, .002, 0));
    } else if (f.kind === 'gate' && f.frame_thickness_m) {
      // Width/height are the clear opening, shared with camera and collision.
      const t=f.frame_thickness_m, w=f.width_m, h=f.height_m, frame=material(f.color||'#f5f5ef',.9);
      for(const side of [-1,1])group.add(box(t,h+t,t,frame,0,(h+t)/2,side*(w/2+t/2)));
      group.add(box(t,t,w+2*t,frame,0,h+t/2,0));
    } else if (f.kind === 'gate') {
      const width = f.width_m || .6, height = f.height_m || .5, r = .012;
      const orange = material(f.color||'#e6a24d', .45, .15);
      for (const side of [-1, 1]) {
        const post = cylinder(r, height, orange); post.position.set(0, height / 2, side * width / 2); group.add(post);
        const foot = cylinder(f.foot_radius_m || .025, .008, steel); foot.position.set(0, .004, side * width / 2); group.add(foot);
      }
      const top = cylinder(r, width + 2 * r, orange); top.rotation.x = Math.PI / 2; top.position.y = height; group.add(top);
    } else if (f.kind === 'grid') {
      const length=f.length_m, width=f.width_m, pitch=f.pitch_m||.008;
      const gridMaterial=material(f.color||'#a8adb0',.95);
      // Bounded even for imported large mats; rendering detail is not a grip model.
      for(let x=-length/2;x<=length/2;x+=Math.max(pitch,length/150))group.add(box(pitch*.18,.003,width,gridMaterial,x,.0015,0));
      for(let z=-width/2;z<=width/2;z+=Math.max(pitch,width/150))group.add(box(length,.003,pitch*.18,gridMaterial,0,.0015,z));
    } else if (f.kind === 'bump') {
      this.bumps.push(f);
      const mesh=new THREE.Mesh(new THREE.SphereGeometry(1,48,16,0,Math.PI*2,0,Math.PI/2),material(f.color||'#132b4a',.95));
      mesh.scale.set(f.radius_m,f.height_m,f.radius_m);mesh.castShadow=true;mesh.receiveShadow=true;group.add(mesh);
    } else if (f.kind === 'zebra') {
      const count = f.count || 5, bar = f.strip_width_m || .025, gap = f.gap_m || .025, length = f.strip_length_m || .1;
      for (let i = 0; i < count; i++) group.add(box(bar, .0006, length, material('#101419', .95), (i - (count - 1) / 2) * (bar + gap), .0008, 0));
    } else if (f.kind === 'portal') {
      const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, .001, -.225), new THREE.Vector3(0, .001, .225)]), new THREE.LineDashedMaterial({ color: '#efbd6b', dashSize: .025, gapSize: .015 }));
      line.computeLineDistances(); group.add(line);
    }
    if (group.children.length) this.world.add(group);
    if (['portal', 'ramp', 'brick'].includes(f.kind)) {
      const sprite = label(f.id); sprite.position.copy(v3(...f.centre, (f.height_m || .02) + .11));
      this.world.add(sprite);
    }
  }

  setSnapshot(snapshot) {
    if (!snapshot) return;
    const previous = this.snapshot; this.snapshot = snapshot;
    const s = snapshot.state, config = snapshot.config;
    const L = config.wheelbase_m || .137;
    const profileChanged = !previous || previous.config.wheelbase_m !== L || previous.config.track_width_m !== config.track_width_m;
    if (profileChanged) this._buildFallback(L, config.track_width_m || .155);
    this._syncDisplayModel();
    const sample = { t: s.time_s, x: s.x_m, y: s.y_m, yaw: THREE.MathUtils.degToRad(s.yaw_deg),
      left: s.left_m_s || 0, right: s.right_m_s || 0, speed: s.speed_m_s || 0, fan: s.fan_command || 0,
      arrivalMs: performance.now() };
    const latest = this.poseSamples.at(-1);
    const samePose = latest && Math.abs(latest.x - sample.x) < 1e-10 && Math.abs(latest.y - sample.y) < 1e-10 && Math.abs(latest.yaw - sample.yaw) < 1e-10;
    const reset = !latest || profileChanged || sample.t < latest.t - 1e-8 || (sample.t <= latest.t + 1e-8 && !samePose);
    const terminal = ['collision', 'stopped', 'completed', 'timeout', 'off_track'].includes(snapshot.status);
    if (reset || terminal) {
      if (reset || !samePose || this.renderTimeS !== sample.t || previous?.status !== snapshot.status) this._needsRender = true;
      this.poseSamples = [sample]; this.renderTimeS = sample.t;
      this.wheelAngles = [0, 0, 0]; this.lastTime = sample.t;
      this._applyPose(sample);
    } else if (sample.t > latest.t + 1e-8) {
      this.poseSamples.push(sample);
      if (this.poseSamples.length > 64) this.poseSamples.splice(0, this.poseSamples.length - 64);
      this._diagnostics.poseSampleCount++;
    }
    this._updateTrace(snapshot.trace || [], reset);
    this._updateCollision(snapshot.collision);
    this._diagnostics.latestTimeS = s.time_s;
    this._diagnostics.snapshotX = s.x_m; this._diagnostics.snapshotY = s.y_m;
  }

  _renderBufferedPose(now) {
    const samples = this.poseSamples;
    if (!samples.length) return;
    const latest = samples.at(-1);
    // Advance the display clock only as far as confirmed simulation state.
    // With no new packet (pause or a slow request), it settles at the last safe
    // pose instead of predicting through an obstacle or a stop.
    let desired = latest.t + Math.max(0, now - latest.arrivalMs) / 1000 - INTERPOLATION_DELAY_S;
    if (this.bufferByArrival && samples.length > 1) {
      // The desktop driver can run slower than wall time. Interpolate between
      // confirmed packet arrivals instead of assuming one simulated second
      // passes per real second. Never blend across a long pause.
      const target = now - INTERPOLATION_DELAY_S * 1000;
      const index = samples.findIndex(sample => sample.arrivalMs >= target);
      if (index < 0) desired = latest.t;
      else if (index === 0) desired = samples[0].t;
      else {
        const a = samples[index - 1], b = samples[index];
        const start = Math.max(a.arrivalMs, b.arrivalMs - 2 * INTERPOLATION_DELAY_S * 1000);
        const part = THREE.MathUtils.clamp((target - start) / Math.max(1, b.arrivalMs - start), 0, 1);
        desired = THREE.MathUtils.lerp(a.t, b.t, part);
      }
    }
    this.renderTimeS = Math.min(latest.t, Math.max(this.renderTimeS, desired, samples[0].t));
    while (samples.length > 2 && samples[1].t < this.renderTimeS) samples.shift();
    let a = samples[0], b = samples.at(-1);
    for (let i = 1; i < samples.length; i++) if (samples[i].t >= this.renderTimeS) { a = samples[i - 1]; b = samples[i]; break; }
    const alpha = a === b ? 1 : THREE.MathUtils.clamp((this.renderTimeS - a.t) / Math.max(1e-10, b.t - a.t), 0, 1);
    const mix = key => THREE.MathUtils.lerp(a[key], b[key], alpha);
    const deltaYaw = Math.atan2(Math.sin(b.yaw - a.yaw), Math.cos(b.yaw - a.yaw));
    this._applyPose({ t: this.renderTimeS, x: mix('x'), y: mix('y'), yaw: a.yaw + deltaYaw * alpha,
      left: mix('left'), right: mix('right'), speed: mix('speed'), fan: mix('fan') });
  }

  _applyPose(pose) {
    const L = this.snapshot?.config?.wheelbase_m || .137, yaw = pose.yaw;
    const rearHeight = this._heightAt(pose.x, pose.y), frontHeight = this._heightAt(pose.x + L * Math.cos(yaw), pose.y + L * Math.sin(yaw));
    this.vehicleRoot.position.copy(v3(pose.x, pose.y, FLOOR + rearHeight));
    this.vehicleRoot.rotation.y = yaw; this.renderYawRad = yaw;
    this.vehiclePitch.rotation.z = Math.atan2(frontHeight - rearHeight, L);
    const dt = pose.t >= this.lastTime ? Math.min(.2, pose.t - this.lastTime) : 0;
    const speeds = [pose.left, pose.right, pose.speed];
    for (let i = 0; i < 3; i++) {
      this.wheelAngles[i] -= speeds[i] * dt / (i < 2 ? .032 : .029);
      this.fallbackWheels[i].rotation.z = this.wheelAngles[i];
    }
    for (const rotor of this.fallbackFans) rotor.rotation.y = pose.t * (15 + 130 * pose.fan);
    this.lastTime = pose.t;
    this._diagnostics.renderedPose = { timeS: pose.t, x: pose.x, y: pose.y, yawDeg: THREE.MathUtils.radToDeg(yaw) };
    this._diagnostics.visualPitchRad = this.vehiclePitch.rotation.z;
  }

  _updateTrace(points, reset = false) {
    if (!this.trace) return;
    const count = Math.min(points.length, TRACE_CAPACITY), first = points[points.length - count];
    if (reset || !count) {
      if (this._traceCount) this._needsRender = true;
      this._traceCount = 0; this._traceFirst = null; this.trace.geometry.setDrawRange(0, 0);
      this._diagnostics.tracePointCount = 0;
    }
    if (!count) return;
    const sameFirst = this._traceFirst && Math.abs(first[0] - this._traceFirst[0]) < 1e-10 && Math.abs(first[1] - this._traceFirst[1]) < 1e-10;
    // During a run append only. If the server's6000-point window rolls over,
    // rewrite the existing buffer in place; never dispose/reallocate geometry.
    const start = sameFirst && count >= this._traceCount ? this._traceCount : 0;
    if (start === count) return;
    this._needsRender = true;
    for (let i = start; i < count; i++) {
      const p = points[points.length - count + i], j = i * 3;
      this.tracePositions[j] = p[0];
      this.tracePositions[j + 1] = FLOOR + .003 + this._heightAt(p[0], p[1]);
      this.tracePositions[j + 2] = -p[1];
    }
    const attribute = this.trace.geometry.getAttribute('position');
    attribute.clearUpdateRanges(); attribute.addUpdateRange(start * 3, (count - start) * 3); attribute.needsUpdate = true;
    this.trace.geometry.setDrawRange(0, count);
    this._traceCount = count; this._traceFirst = [first[0], first[1]];
    this._diagnostics.tracePointCount = count;
  }

  _updateCollision(collision) {
    const point = collision?.point_m;
    const visible = Array.isArray(point) && point.length >= 2 && point.slice(0, 2).every(Number.isFinite);
    if (!visible) {
      if (this.collisionMarker?.visible) this._needsRender = true;
      if (this.collisionMarker) this.collisionMarker.visible = false;
      Object.assign(this._diagnostics, { collisionMarkerVisible: false, collisionPointM: null,
        collisionKind: null, collisionFeatureId: null, collisionPart: null });
      return;
    }
    if (!this.collisionMarker) {
      const marker = new THREE.Group(); marker.name = 'Collision contact diagnostic';
      // A fixed diagnostic overlay stays legible when the car overlaps the
      // contact point. Allocate it once; normal frames add no geometry work.
      const red = new THREE.MeshBasicMaterial({ color: '#ef423a', depthTest: false, depthWrite: false, toneMapped: false });
      const ring = new THREE.Mesh(new THREE.RingGeometry(.055, .072, 40), red);
      ring.rotation.x = -Math.PI / 2; ring.material.side = THREE.DoubleSide; ring.renderOrder = 20;
      const dot = new THREE.Mesh(new THREE.SphereGeometry(.011, 12, 8), red);
      dot.position.y = .011; dot.renderOrder = 20;
      const stem = new THREE.Line(new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(0, .018, 0), new THREE.Vector3(0, .17, 0),
      ]), new THREE.LineBasicMaterial({ color: '#ef423a', depthTest: false, depthWrite: false, toneMapped: false }));
      stem.renderOrder = 20;
      const caption = label('接触点', '#b52828');
      caption.position.y = .23; caption.scale.set(.32, .12, 1);
      caption.material.depthTest = false; caption.material.toneMapped = false; caption.renderOrder = 21;
      marker.add(ring, dot, stem, caption);
      this.collisionMarker = marker; this.scene.add(marker);
    }
    const [x, y] = point;
    const oldPoint = this._diagnostics.collisionPointM;
    if (!oldPoint || oldPoint[0] !== x || oldPoint[1] !== y) this._needsRender = true;
    this.collisionMarker.position.copy(v3(x, y, FLOOR + .014 + this._heightAt(x, y)));
    this.collisionMarker.visible = true;
    Object.assign(this._diagnostics, { collisionMarkerVisible: true, collisionPointM: [x, y],
      collisionKind: collision.kind ?? null, collisionFeatureId: collision.id ?? null,
      collisionPart: collision.part ?? null });
  }

  _heightAt(x, y) { return Math.max(0, ...(this.ramps || []).map(f => rampHeight(f, x, y)),
    ...(this.bumps||[]).map(f=>f.height_m*Math.sqrt(Math.max(0,1-((x-f.centre[0])**2+(y-f.centre[1])**2)/f.radius_m**2)))); }

  _syncDisplayModel() {
    const L = this.snapshot?.config?.wheelbase_m || .137;
    const legacy=this.snapshot?.config?.drive_model==='front_steer';
    const custom=Boolean(this.pluginModel);
    const useCad = !custom && !legacy && Boolean(this.cadModel) && Math.abs(L - .137) < 1e-6;
    const displayModel = custom?'plugin':legacy?'front-steer':useCad ? 'cad137' : Math.abs(L - .137) > 1e-6 ? 'reference150' : 'reference137';
    if (this._diagnostics.displayModel !== displayModel) this._needsRender = true;
    if (this.cadModel) this.cadModel.visible = useCad;
    if (this.legacyModel)this.legacyModel.visible=legacy&&!custom;
    if (this.cameraModel)this.cameraModel.visible=!legacy&&!custom;
    if (this.fallback) this.fallback.visible = !custom&&!useCad&&!(legacy&&this.legacyModel);
    this._diagnostics.displayModel = displayModel;
  }

  _loadLegacy(){
    new GLTFLoader().load('/assets/vehicle_legacy.glb',g=>{
      if(this.disposed){disposeTree(g.scene);return;}
      this.legacyModel=g.scene;this.vehiclePitch.add(g.scene);this._syncDisplayModel();this._needsRender=true;
    },undefined,error=>{this._diagnostics.legacyModelError=String(error.message||error);});
  }

  async loadVehicle(url){
    const token=this.vehicleLoadToken=(this.vehicleLoadToken||0)+1;
    const model=url?(await new GLTFLoader().loadAsync(url)).scene:null;
    if(token!==this.vehicleLoadToken||this.disposed){if(model)disposeTree(model);return;}
    if(this.pluginModel){this.vehiclePitch.remove(this.pluginModel);disposeTree(this.pluginModel);}
    this.pluginModel=model;if(model)this.vehiclePitch.add(model);this._syncDisplayModel();this._needsRender=true;
  }

  setRouteVisible(visible) {
    if (this.routeVisible === Boolean(visible)) return;
    this.routeVisible = Boolean(visible);
    if (this.routeGroup) this.routeGroup.visible = this.routeVisible;
    this._needsRender = true;
  }

  setCameraMode(mode) {
    if (!['orbit', 'top', 'follow'].includes(mode)) throw new Error('未知3D镜头模式。');
    this.cameraMode = mode; this._diagnostics.cameraMode = mode;
    this.controls.enabled = mode !== 'follow'; this.controls.enableRotate = mode === 'orbit';
    this.camera.up.set(0, mode === 'top' ? 0 : 1, mode === 'top' ? -1 : 0);
    this.controls.maxPolarAngle = mode === 'top' ? Math.PI : Math.PI / 2 - .015;
    if (mode !== 'follow') this.fit();
    else this._followCamera(true);
  }

  _followCamera(immediate = false, dt = 1 / 60) {
    if (!this.snapshot) return;
    const yaw = this.renderYawRad;
    const rear = this.vehicleRoot.position;
    const targetHeight = this.cameraModel ? .12 : .06;
    const cameraHeight = this.cameraModel ? .48 : .42;
    const target = rear.clone().add(new THREE.Vector3(.07 * Math.cos(yaw), targetHeight, -.07 * Math.sin(yaw)));
    const desired = rear.clone().add(new THREE.Vector3(-.52 * Math.cos(yaw) + .3 * Math.sin(yaw), cameraHeight, .52 * Math.sin(yaw) + .3 * Math.cos(yaw)));
    if (immediate || this.camera.position.distanceToSquared(desired) > 1e-12 || !this.controls.target.equals(target)) this._needsRender = true;
    if (immediate) this.camera.position.copy(desired); else this.camera.position.lerp(desired, 1 - Math.exp(-Math.max(0, dt) / .085));
    this.camera.lookAt(target); this.controls.target.copy(target);
  }

  fit() {
    this._needsRender = true;
    if (this.cameraMode === 'follow') { this._followCamera(true); return; }
    const points = this.track?.room?.vertices || [[0, 0], [8.93, 4.987]];
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const centre = v3((minX + maxX) / 2, (minY + maxY) / 2);
    const radius = Math.hypot(maxX - minX, maxY - minY) / 2;
    const direction = this.cameraMode === 'top' ? new THREE.Vector3(0, 1, 0) : new THREE.Vector3(.04, .85, .52).normalize();
    // Fit the projected room instead of its3D bounding sphere, which leaves
    // excessive empty space for a wide, nearly flat course.
    let low = radius * .7, high = radius * 8;
    const corners = points.flatMap(p => [v3(...p, 0), v3(...p, .55)]);
    for (let i = 0; i < 24; i++) {
      const distance = (low + high) / 2;
      this.camera.position.copy(centre).addScaledVector(direction, distance);
      this.camera.lookAt(centre); this.camera.updateMatrixWorld();
      const extent = Math.max(...corners.map(p => { const q = p.clone().project(this.camera); return Math.max(Math.abs(q.x), Math.abs(q.y)); }));
      if (extent > .90) low = distance; else high = distance;
    }
    this.camera.position.copy(centre).addScaledVector(direction, high);
    this.controls.target.copy(centre); this.camera.lookAt(centre); this.controls.update();
  }

  resize() {
    const width = this.container.clientWidth, height = this.container.clientHeight;
    if (!width || !height) return;
    this._needsRender = true;
    this.renderer.setSize(width, height, false); this.camera.aspect = width / height; this.camera.updateProjectionMatrix();
  }

  diagnostics() {
    return { ...this._diagnostics, ready: Boolean(this.track && this._diagnostics.renderCalls), modelLoaded: Boolean(this.cadModel),
      cameraMode: this.cameraMode, parts: this._diagnostics.sourceMeshCount || 0, rendererType: 'WebGL',
      dynamicShadows: false, pixelRatio: this.renderer.getPixelRatio(), qualityPreset: 'balanced-material-batched',
      cadWheelbaseM: .137, configuredWheelbaseM: this.snapshot?.config?.wheelbase_m || .137 };
  }

  get modelLoaded() { return Boolean(this.cadModel); }

  dispose() {
    if (this.disposed) return;
    this.disposed = true; cancelAnimationFrame(this.frame);
    this.resizeObserver.disconnect(); this.controls.removeEventListener('change', this._cameraChanged); this.controls.dispose();
    this.renderer.domElement.removeEventListener('webglcontextlost', this._contextLost);
    this.renderer.domElement.removeEventListener('webglcontextrestored', this._contextRestored);
    disposeTree(this.scene); this.renderer.dispose(); this.renderer.domElement.remove();
  }
}
