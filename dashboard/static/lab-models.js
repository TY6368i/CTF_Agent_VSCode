import { FLOW, ROUTES } from './lab-routes.js';

const INK = 0x152b40;
const STEEL = 0x365069;
const GRID = 0x365770;
const PASS = 0x66ecc3;
const FAIL = 0xff886f;
const IDLE = 0x647b93;

// The same small palette and chamfered enclosures tie the four instruments together.
function modelKit(T) {
  const group = new T.Group();
  const targets = [];
  const materials = new Map();
  function solid(parent, geometry, color, x, y, z, lit = false) {
    const code = [color, lit].join('/');
    if (!materials.has(code)) {
      materials.set(code, lit ? new T.MeshBasicMaterial({color}) :
        new T.MeshStandardMaterial({color, roughness: .52, metalness: .22}));
    }
    const mesh = new T.Mesh(geometry, materials.get(code));
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  }
  function box(p, w, h, d, color, x, y, z, lit = false) {
    return solid(p, new T.BoxGeometry(w, h, d), color, x, y, z, lit);
  }
  function deck(p, w, d, h, color, x, y, z, cut = .12) {
    const a = w / 2, b = d / 2, c = Math.min(cut, a, b);
    const corners = [[-a+c,-b],[a-c,-b],[a,-b+c],[a,b-c],[a-c,b],[-a+c,b],[-a,b-c],[-a,-b+c]];
    const profile = new T.Shape(corners.map(([u,v]) => new T.Vector2(u, v)));
    const geometry = new T.ExtrudeGeometry(profile, {depth:h, bevelEnabled:false});
    geometry.rotateX(-Math.PI / 2);
    return solid(p, geometry, color, x, y, z);
  }
  function cylinder(p, radius, height, color, x, y, z, lit = false) {
    return solid(p, new T.CylinderGeometry(radius, radius, height, 40), color, x, y, z, lit);
  }
  function stroke(p, points, radius, color, lit = true) {
    let a = new T.Vector3(...points[0]);
    for (const point of points.slice(1)) {
      const b = new T.Vector3(...point);
      const delta = new T.Vector3().subVectors(b, a);
      const center = new T.Vector3().addVectors(a, b).multiplyScalar(.5);
      const mesh = solid(p, new T.CylinderGeometry(radius, radius, delta.length(), 6),
        color, center.x, center.y, center.z, lit);
      mesh.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), delta.normalize());
      a = b;
    }
  }
  function target(key, x, y, z) {
    const item = new T.Group();
    item.position.set(x, y, z);
    item.userData.key = key;
    group.add(item);
    targets.push(item);
    return item;
  }
  function board(width, depth) {
    deck(group, width, depth, .14, INK, 0, 0, 0, .22);
    deck(group, width-.1, depth-.1, .045, 0x223e55, 0, .14, 0, .2);
    // A single draw call for the etched grid.
    const points = [];
    const halfW = width/2-.25, halfD = depth/2-.23;
    for (let i = -Math.floor(halfW/.5); i <= Math.floor(halfW/.5); i++) {
      points.push(new T.Vector3(i*.5, .187, -halfD), new T.Vector3(i*.5, .187, halfD));
    }
    for (let i = -Math.floor(halfD/.5); i <= Math.floor(halfD/.5); i++) {
      points.push(new T.Vector3(-halfW, .187, i*.5), new T.Vector3(halfW, .187, i*.5));
    }
    group.add(new T.LineSegments(new T.BufferGeometry().setFromPoints(points),
      new T.LineBasicMaterial({color:GRID, transparent:true, opacity:.56})));
  }
  return {T, group, targets, box, solid, deck, cylinder, stroke, target, board};
}

function rack(k, p, x, y, z, width, depth, accent, shelves) {
  k.deck(p, width+.14, depth+.14, .14, STEEL, x, y, z);
  for (let i=0; i<shelves; i++) {
    const base = y + .18 + i*.38;
    k.deck(p, width, depth, .31, 0x534c78, x, base, z);
    k.box(p, width-.18, .19, .04, INK, x, base+.16, z+depth/2);
    k.box(p, width*.38, .035, .045, 0xc3bcdf, x-width*.21, base+.17, z+depth/2+.024);
    for (let j=0; j<2; j++) {
      k.box(p, .065, .06, .045, accent, x+width*.22+j*.12, base+.16, z+depth/2+.027, true);
    }
  }
}

function routeIcon(k, p, index, color) {
  const draw = points => k.stroke(p, points.map(([x,z]) => [x,.29,z]), .036, color);
  if (index === 0) {
    draw([[-.34,.02],[0,-.27],[.34,.02]]);
    draw([[-.24,-.02],[-.24,.23],[.24,.23],[.24,-.02]]);
  } else if (index === 1) {
    draw([[-.43,.03],[-.23,.03],[-.11,-.19],[.02,.20],[.16,-.29],[.27,.03],[.43,.03]]);
  } else if (index === 2) {
    draw([[-.16,-.02],[-.16,-.15],[-.08,-.24],[.08,-.24],[.16,-.15],[.16,-.02]]);
    k.box(p,.48,.065,.31,color,0,.29,.12,true);
    k.box(p,.065,.015,.12,INK,0,.332,.12);
  } else {
    draw([[-.17,-.17],[.17,.17]]);
    draw([[.17,-.17],[-.17,.17]]);
  }
}

function siteModel(k) {
  k.board(7.15, 3.48);
  const server = new k.T.Group();
  server.position.set(-1.95,.2,-.08);
  k.group.add(server);
  rack(k, server, 0, 0, 0, 2.12, 1.48, ROUTES[0].color, 3);
  // A raised miniature portal with a browser chrome and orbital emblem.
  const window = new k.T.Group();
  window.position.set(0,1.64,-.22);
  window.rotation.x=-.1;
  server.add(window);
  k.box(window,2.04,.98,.17,0x8d83b5,0,0,0);
  k.box(window,1.86,.77,.03,0x36344f,0,-.035,.095);
  k.box(window,1.86,.12,.035,0x625b81,0,.34,.1);
  for (let i=0; i<3; i++) k.box(window,.045,.045,.04,0xe1d8f3,-.79+i*.09,.34,.12,true);
  k.solid(window,new k.T.SphereGeometry(.21,20,12),0xf7c796,.45,-.04,.13);
  const orbit = k.solid(window,new k.T.TorusGeometry(.35,.016,6,40),0xf6cfa6,.45,-.05,.15,true);
  orbit.scale.y=.48;
  orbit.rotation.z=.48;
  for (let i=0; i<2; i++) k.box(window,.56-i*.16,.045,.03,0xc7bfdc,-.47-i*.08,.015-i*.14,.12);
  ROUTES.forEach(({path,color}, i) => {
    const x = .46 + (i%2)*1.63, z = i < 2 ? -.78 : .78;
    const item = k.target(path,x,.2,z);
    k.deck(item,1.35,1.1,.09,color,0,0,0);
    k.deck(item,1.39,1.13,.14,STEEL,0,.06,0);
    k.deck(item,1.22,.96,.06,INK,0,.2,0);
    routeIcon(k,item,i,color);
  });
  for (const z of [-.78,.78]) {
    k.stroke(k.group,[[-.91,.21,0],[-.64,.21,0],[-.49,.21,z],[-.21,.21,z]],.023,0x87a1ba);
  }
}

function flowModel(k) {
  k.board(7.62, 2.62);
  const groups = FLOW.map(({key},i) => k.target(key,(i-1)*2.72,.19,0));
  const colors = FLOW.map(({color}) => color);
  groups.forEach((p,i) => {
    k.deck(p,1.75,1.48,.1,colors[i],0,0,0);
    k.deck(p,1.8,1.53,.16,STEEL,0,.055,0);
  });
  const [probe, site, store] = groups;
  k.deck(probe,1.6,1.06,.12,0x90a9ba,0,.23,.09,.08);
  for(let i=0;i<3;i++) k.box(probe,1.13,.023,.045,INK,0,.36,-.05+i*.11);
  k.box(probe,.38,.016,.15,0x526d84,0,.36,.43);
  const lid = new k.T.Group();
  lid.position.set(0,.82,-.4);
  lid.rotation.x=-.12;
  probe.add(lid);
  k.box(lid,1.53,1.02,.15,0x7490a5,0,0,0);
  k.box(lid,1.34,.83,.025,INK,0,0,.087);
  k.stroke(lid,[[-.45,.16,.108],[-.29,.03,.108],[-.45,-.1,.108]],.032,colors[0]);
  k.box(lid,.29,.042,.035,colors[0],-.035,-.12,.11,true);
  rack(k,site,0,.22,0,1.42,1.0,colors[1],3);
  for(let i=0;i<3;i++) {
    const y=.35+i*.33;
    k.cylinder(store,.64,.28,0x34716e,0,y,0);
    k.cylinder(store,.665,.075,colors[2],0,y+.128,0);
  }
  k.cylinder(store,.5,.025,0x387775,0,1.19,0);
  for (let i=0;i<2;i++) {
    const cx = (i-.5)*2.72;
    k.stroke(k.group,[[cx-.46,.28,0],[cx+.4,.28,0]],.045,colors[i]);
    k.stroke(k.group,[[cx+.12,.28,-.19],[cx+.4,.28,0],[cx+.12,.28,.19]],.045,colors[i]);
  }
}

function latencyModel(k, rows) {
  k.board(6.9,2.65);
  const values = ROUTES.map(({path}) => rows.get(path)?.elapsed_ms);
  const peak = Math.max(0,...values.filter(v => Number.isFinite(v) && v >= 0));
  const foot = .21, baseline = foot + .09, range = 2.38;
  for (let i=0; i<=4; i++) {
    k.stroke(k.group,[[-3.04,baseline+i*range/4,-.68],[3.04,baseline+i*range/4,-.68]],.009,GRID,false);
  }
  for (const x of [-3.04,3.04]) {
    k.stroke(k.group,[[x,baseline,-.68],[x,baseline+range,-.68]],.02,STEEL);
  }
  ROUTES.forEach(({path,color}, i) => {
    const p=k.target(path,(i-1.5)*1.52,foot,0);
    const v=values[i], measured = Number.isFinite(v) && v>=0;
    k.deck(p,1.08,1.08,.09,measured ? color : IDLE,0,0,.04,.1);
    if (measured && v>0) {
      const height = range * (v / peak);
      k.deck(p,.84,.8,height,color,0,.09,.03,.09);
      k.box(p,.53,.012,.52,0xcde6e7,0,.09+height,.03);
    }
  });
}

function annularSegment(k, parent, start, end, inner, outer, y, h, color) {
  const shape = new k.T.Shape();
  shape.absarc(0,0,outer,start,end,false);
  shape.absarc(0,0,inner,end,start,true);
  shape.closePath();
  const geometry = new k.T.ExtrudeGeometry(shape,{depth:h,bevelEnabled:false,curveSegments:32});
  geometry.rotateX(-Math.PI/2);
  return k.solid(parent,geometry,color,0,y,0);
}

function verdictModel(k, rows) {
  const scores = ROUTES.map(({path}) => {
    const obs = rows.get(path);
    return Number.isInteger(obs?.status) && Number.isInteger(obs?.expected_status) ?
      obs.status === obs.expected_status : null;
  });
  k.cylinder(k.group,2.14,.17,INK,0,.085,0);
  k.cylinder(k.group,2.055,.11,STEEL,0,.22,0);
  ROUTES.forEach(({path},i) => {
    const p=k.target(path,0,0,0), result=scores[i];
    const color = result === null ? IDLE : result ? PASS : FAIL;
    const start=(i-1)*Math.PI/2+.05, end=start+Math.PI/2-.1;
    annularSegment(k,p,start,end,1.0,1.96,.275,.32,color);
    annularSegment(k,p,start,end,1.78,1.85,.595,.017,result===null ? 0x8392a4 : 0xd9ece8);
    const angle=(start+end)/2, x=Math.cos(angle)*1.43, z=-Math.sin(angle)*1.43;
    const mark = points => k.stroke(p,points.map(([a,b])=>[x+a,.618,z+b]),.033,INK);
    if (result === false) {
      mark([[-.11,-.11],[.11,.11]]);
      mark([[.11,-.11],[-.11,.11]]);
    } else if (result === true) {
      mark([[-.15,0],[-.045,.11],[.15,-.12]]);
    } else {
      mark([[-.12,0],[.12,0]]);
    }
  });
  k.cylinder(k.group,.83,.23,INK,0,.39,0);
  k.cylinder(k.group,.68,.12,0x344c60,0,.55,0);
  const complete = scores.every(v => v !== null);
  const mismatch = scores.includes(false);
  const color = mismatch ? FAIL : complete ? PASS : IDLE;
  if (mismatch) {
    k.stroke(k.group,[[0,.68,-.32],[0,.68,.085]],.075,color);
    k.cylinder(k.group,.078,.075,color,0,.68,.30,true);
  } else if (complete) {
    k.stroke(k.group,[[-.34,.68,.02],[-.1,.68,.24],[.34,.68,-.24]],.083,color);
  } else {
    k.stroke(k.group,[[-.27,.68,0],[.27,.68,0]],.065,color);
  }
}

export function buildModel(THREE, kind, report) {
  const kit = modelKit(THREE);
  const rows = new Map((report?.observations ?? []).map(row => [row.path,row]));
  switch (kind) {
    case 'site': siteModel(kit); break;
    case 'flow': flowModel(kit); break;
    case 'latency': latencyModel(kit,rows); break;
    case 'verdict': verdictModel(kit,rows); break;
    default: throw new Error('Unknown lab model: ' + kind);
  }
  for (const item of kit.targets) {
    item.traverse(child => { if (child.isMesh) child.userData.key = item.userData.key; });
  }
  return {group:kit.group,targets:kit.targets};
}
