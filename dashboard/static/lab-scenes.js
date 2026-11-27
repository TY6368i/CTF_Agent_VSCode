import * as THREE from './three.module.js';
import { buildModel } from './lab-models.js';

function disposeModel(group) {
  const geometries = new Set();
  const materials = new Set();
  const textures = new Set();
  group.traverse(object => {
    if (object.geometry) geometries.add(object.geometry);
    if (object.material) {
      for (const material of [].concat(object.material)) materials.add(material);
    }
  });
  for (const material of materials) {
    for (const value of Object.values(material)) {
      if (value?.isTexture) textures.add(value);
    }
    material.dispose();
  }
  for (const texture of textures) texture.dispose();
  for (const geometry of geometries) geometry.dispose();
}

function selectionCorners() {
  const vertices = [];
  for (const x of [-1, 1]) {
    for (const z of [-1, 1]) {
      vertices.push(x * .65, 0, z, x, 0, z, x, 0, z, x, 0, z * .65);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  const marker = new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({
    color: 0xffe0a0, depthTest: false, depthWrite: false,
  }));
  marker.renderOrder = 10;
  marker.visible = false;
  return marker;
}

// Project each part separately so empty corners of a large world-space box
// don't add excess padding to a long, diagonally arranged model.
function cameraBounds(group, camera) {
  const bounds = new THREE.Box3();
  const part = new THREE.Box3();
  const transform = new THREE.Matrix4();
  group.updateMatrixWorld(true);
  group.traverseVisible(object => {
    const geometry = object.geometry;
    if (!geometry) return;
    if (!geometry.boundingBox) geometry.computeBoundingBox();
    transform.multiplyMatrices(camera.matrixWorldInverse, object.matrixWorld);
    bounds.union(part.copy(geometry.boundingBox).applyMatrix4(transform));
  });
  return bounds;
}

function makeView(kind, stage, angle, onSelect) {
  const canvas = document.createElement('canvas');
  canvas.className = 'lab-canvas';
  canvas.setAttribute('aria-hidden', 'true');
  const renderer = new THREE.WebGLRenderer({
    canvas, alpha: true, antialias: true, powerPreference: 'low-power',
  });
  renderer.setClearColor(0x000000, 0);
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xf0f8ff, 0xa0b2cc, 1.8));
  const sun = new THREE.DirectionalLight(0xfff7e7, 2.1);
  sun.position.set(-4, 9, 6);
  scene.add(sun);
  const marker = selectionCorners();
  scene.add(marker);
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, .1, 100);
  const pointer = new THREE.Vector2();
  const ray = new THREE.Raycaster();
  let model;
  let alternateAngle = false;
  let lost = false;
  let selectedKey;
  let bounds;
  let lastWidth = 0;
  let lastHeight = 0;

  function showWebGL(visible) {
    stage.classList.toggle('has-webgl', visible);
    canvas.hidden = !visible;
    if (angle) angle.hidden = !visible;
  }

  function frameModel() {
    const overhead = alternateAngle && kind !== 'latency';
    if (overhead) camera.position.set(0, 24, 0);
    else if (alternateAngle) camera.position.set(0, 0, 24);
    else camera.position.set(8, 11.2, 19.2);
    camera.up.set(0, overhead ? 0 : 1, overhead ? -1 : 0);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    bounds = cameraBounds(model.group, camera);
  }

  function draw() {
    if (!model || lost) return;
    const w = stage.clientWidth;
    const h = stage.clientHeight;
    if (!w || !h) return;
    try {
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      if (ratio !== renderer.getPixelRatio()) renderer.setPixelRatio(ratio);
      if (w !== lastWidth || h !== lastHeight) {
        renderer.setSize(w, h, false);
        lastWidth = w;
        lastHeight = h;
      }
      if (!bounds) frameModel();
      if (bounds.isEmpty()) {
        showWebGL(false);
        return;
      }
      const center = bounds.getCenter(new THREE.Vector3());
      const size = bounds.getSize(new THREE.Vector3());
      const halfHeight = Math.max(size.y, size.x * h / w, .1) * .56;
      const halfWidth = halfHeight * w / h;
      camera.left = center.x - halfWidth;
      camera.right = center.x + halfWidth;
      camera.bottom = center.y - halfHeight;
      camera.top = center.y + halfHeight;
      camera.updateProjectionMatrix();
      renderer.render(scene, camera);
      showWebGL(!renderer.getContext().isContextLost());
    } catch {
      showWebGL(false);
    }
  }

  function markSelected() {
    const target = model?.targets.find(item => item.userData.key === selectedKey);
    marker.visible = !!target;
    if (!target) return;
    const box = new THREE.Box3().setFromObject(target);
    const size = box.getSize(new THREE.Vector3());
    box.getCenter(marker.position);
    marker.position.y = box.min.y + .04;
    marker.scale.set(size.x * .5 + .08, 1, size.z * .5 + .08);
  }

  canvas.addEventListener('click', event => {
    if (!model || lost) return;
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    pointer.set((event.clientX - rect.left) * 2 / rect.width - 1,
      1 - (event.clientY - rect.top) * 2 / rect.height);
    ray.setFromCamera(pointer, camera);
    for (const hit of ray.intersectObjects(model.targets, true)) {
      let object = hit.object;
      while (object && object.userData.key === undefined) object = object.parent;
      if (object) {
        onSelect(kind, object.userData.key);
        return;
      }
    }
  });
  canvas.addEventListener('webglcontextlost', event => {
    event.preventDefault();
    lost = true;
    showWebGL(false);
  });
  canvas.addEventListener('webglcontextrestored', () => {
    lost = false;
    draw();
  });
  if (angle) angle.textContent = kind === 'latency' ? '정면 비교' : '위에서 보기';
  angle?.addEventListener('click', () => {
    alternateAngle = !alternateAngle;
    angle.textContent = alternateAngle ? '입체 보기' : kind === 'latency' ? '정면 비교' : '위에서 보기';
    bounds = null;
    draw();
  });
  showWebGL(false);
  stage.append(canvas);
  if (typeof ResizeObserver !== 'undefined') new ResizeObserver(draw).observe(stage);
  else window.addEventListener('resize', draw);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) draw(); });

  return {
    update(report) {
      if (model) {
        scene.remove(model.group);
        disposeModel(model.group);
        model = null;
      }
      try {
        model = buildModel(THREE, kind, report);
        scene.add(model.group);
        bounds = null;
        markSelected();
        draw();
      } catch {
        showWebGL(false);
      }
    },
    select(key) {
      if (key === selectedKey) return;
      selectedKey = key;
      markSelected();
      draw();
    },
  };
}

export function mountLabScenes({ onSelect }) {
  const views = new Map();
  for (const kind of ['site', 'flow', 'latency', 'verdict']) {
    const stage = document.querySelector(`[data-stage="${kind}"]`);
    if (!stage) continue;
    const angle = document.querySelector(`[data-angle="${kind}"]`);
    try {
      views.set(kind, makeView(kind, stage, angle, onSelect));
    } catch {
      stage.classList.remove('has-webgl');
      if (angle) angle.hidden = true;
    }
  }
  return {
    update(report) { for (const view of views.values()) view.update(report); },
    select(kind, key) { views.get(kind)?.select(key); },
  };
}
