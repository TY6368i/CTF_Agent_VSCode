import * as THREE from './three.module.js';

const layers = [
  { code: '01', name: 'ANALYSIS', label: '분석 계층', color: '#54b6ff', face: '#174270' },
  { code: '02', name: 'EXECUTION', label: '실행 계층', color: '#ae8cff', face: '#3a3165' },
  { code: '03', name: 'EVIDENCE', label: '검증 계층', color: '#44e0ba', face: '#13494d' },
];
const devices = [
  ['input', '문제 입력', 0, -3.05, .18, '#6cc5ff'],
  ['plan', 'Codex CLI', 0, 0, -.14, '#64b9ff'],
  ['rag', '지식 검색', 0, 3.05, -.26, '#8faaff'],
  ['windows', 'Windows', 1, -2.05, .10, '#b793ff'],
  ['kali', 'Kali SSH', 1, 2.05, -.16, '#ab98ff'],
  ['evidence', '결과 수집', 2, -3.05, .10, '#59e8bd'],
  ['verdict', '결과 검증', 2, 0, -.14, '#47dcca'],
  ['report', 'Flag 보고', 2, 3.05, -.2, '#8af3bc'],
];
const statusColors = {
  analysis: '#61adff', ready: '#46e7d3', running: '#ffc857',
  success: '#6bf39c', failed: '#ff707e', replan: '#c693ff', historical: '#afbac8',
};
const statusText = { idle: '대기', analysis: '분석', ready: '연결', running: '실행 중',
  success: '성공', failed: '실패', replan: '재계획', historical: '마지막 관찰 · 실행 중' };
const routes = [
  ['input', 'plan'], ['rag', 'plan'], ['plan', 'windows'], ['plan', 'kali'],
  ['windows', 'evidence'], ['kali', 'evidence'], ['evidence', 'verdict'], ['verdict', 'report'],
];
const v = (x, y, z) => new THREE.Vector3(x, y, z);
const makeColor = val => new THREE.Color(val);

// Cutouts, edge plating and printing share the same physical board coordinates.
function perimeter(w, d, y, cut = .23) {
  return [[-w+cut,-d],[w-cut,-d],[w,-d+cut],[w,d-cut],[w-cut,d],[-w+cut,d],[-w,d-cut],[-w,-d+cut]]
    .map(([x,z]) => v(x,y,z));
}

function solid(parent, geometry, color, x=0, y=0, z=0, options={}) {
  const material = new THREE.MeshStandardMaterial({
    color, roughness: .5, metalness: .32, ...options,
  });
  const mesh = new THREE.Mesh(geometry,material);
  mesh.position.set(x,y,z);
  parent.add(mesh);
  return mesh;
}

function chipBox(parent, x, y, z, width, height, depth, color, options) {
  return solid(parent,new THREE.BoxGeometry(width,height,depth),color,x,y,z,options);
}

function line(parent, points, color, opacity = 1, loop = false) {
  const material = new THREE.LineBasicMaterial({color, transparent:true, opacity, depthWrite:false});
  const geometry = new THREE.BufferGeometry().setFromPoints(points);
  const mesh = loop ? new THREE.LineLoop(geometry,material) : new THREE.Line(geometry,material);
  parent.add(mesh);
  return mesh;
}

function segments(parent, paths, color, opacity) {
  const points = [];
  for (const path of paths) {
    for(let i=1; i<path.length; i++) points.push(path[i-1],path[i]);
  }
  const mesh=new THREE.LineSegments(new THREE.BufferGeometry().setFromPoints(points),
    new THREE.LineBasicMaterial({color, transparent:true, opacity, depthWrite:false}));
  parent.add(mesh);
}

function printTexture(parent, width, height, draw, linear = true) {
  const canvas = document.createElement('canvas');
  canvas.width=width;
  canvas.height=height;
  draw(canvas.getContext('2d'));
  const texture=new THREE.CanvasTexture(canvas);
  texture.colorSpace=THREE.SRGBColorSpace;
  if(linear) texture.anisotropy=4;
  const material = new THREE.MeshBasicMaterial({map:texture,transparent:true,depthWrite:false,
    side:THREE.DoubleSide, toneMapped:false});
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1,1),material);
  parent.add(mesh);
  return mesh;
}

function boardLight(parent,color){
  const spill=printTexture(parent,96,96,ctx=>{
    const gradient=ctx.createRadialGradient(48,48,1,48,48,48);
    gradient.addColorStop(0,'rgba(255,255,255,.9)');
    gradient.addColorStop(.4,'rgba(255,255,255,.44)');
    gradient.addColorStop(.75,'rgba(255,255,255,.14)');
    gradient.addColorStop(1,'rgba(255,255,255,0)');
    ctx.fillStyle=gradient;ctx.fillRect(0,0,96,96);
  });
  spill.material.blending=THREE.AdditiveBlending;
  spill.material.color.set(color);
  spill.material.opacity=.54;
  spill.scale.set(2.9,2.04,1);
  spill.rotation.x=-Math.PI/2;
  spill.position.y=.036;
  spill.renderOrder=3;
}

function board(layer) {
  const group=new THREE.Group(), width=4.62, depth=1.45;
  const rim=perimeter(width,depth,.02);
  const shape=new THREE.Shape(rim.map(p=>new THREE.Vector2(p.x,-p.z)));
  const geo=new THREE.ExtrudeGeometry(shape, {depth:.14,bevelEnabled:false});
  geo.rotateX(-Math.PI/2);
  solid(group,geo,layer.face,0,-.14,0,{transparent:true, opacity:.79,
    side:THREE.DoubleSide, metalness:.18, roughness:.64, emissive:layer.face,emissiveIntensity:.20});
  line(group,rim,layer.color,.93,true);
  line(group,perimeter(width,depth,-.14),layer.color,.44,true);
  line(group,perimeter(width-.075,depth-.075,.015),layer.color,.27,true);
  // Edge-lit acrylic: a bright core strip over a wider translucent fascia.
  const fringe=chipBox(group,0,-.086,depth+.003,2*width-.51,.073,.017,layer.color,
    {transparent:true,opacity:.15,depthWrite:false,emissive:layer.color,emissiveIntensity:1.2});
  fringe.renderOrder=2;
  const lip=chipBox(group,0,-.065,depth+.016,2*width-.52,.013,.017,layer.color,lit(layer.color,.85));
  lip.renderOrder=3;

  const grid=[], traces=[];
  for(let x=-4; x<=4; x+=.4) grid.push([v(x,.012,-1.27),v(x,.012,1.27)]);
  for(let z=-1.2; z<=1.21; z+=.4) grid.push([v(-4.40,.012,z),v(4.40,.012,z)]);
  segments(group,grid,layer.color,.11);
  // Parallel traces terminate at pads and fan out at 45 degrees like PCB tracks.
  for (const sign of [-1,1]){
    for(let k=0;k<5;k++){
      const x=sign*(4.28-.09*k), z=-1.12+.07*k;
      traces.push([v(x,.026,.62),v(x,.026,z+.56),v(x-sign*.56,.026,z),
        v(sign*(1.45+.12*k),.026,z),v(sign*1.12,.026,z+.33+.12*k)]);
    }
  }
  for(let i=0;i<48;i++){
    const x=-3.91+i*.165;
    traces.push([v(x,.024,1.31),v(x,.024,i%6===0?1.08:1.23)]);
  }
  segments(group,traces,layer.color,.52);
  for(const x of [-4.28,4.28])for(const z of [-1.10,1.10]){
    const ring=solid(group,new THREE.TorusGeometry(.091,.019,4,12),layer.color,x,.036,z);
    ring.rotation.x=-Math.PI/2;
    solid(group,new THREE.CylinderGeometry(.044,.044,.025,8),'#091521',x,.028,z);
  }
  const tag=printTexture(group,640,86,ctx=>{
    ctx.fillStyle=layer.color;
    ctx.fillRect(4,10,74,62);
    ctx.font='bold 42px Consolas, monospace';
    ctx.fillStyle='#101a29';
    ctx.fillText(layer.code,16,56);
    ctx.fillStyle='#daefff';
    ctx.font='bold 43px Consolas, monospace';
    ctx.fillText(layer.name,96,57);
  });
  tag.scale.set(2.50,.34,1);tag.rotation.x=-Math.PI/2;tag.position.set(-2.97,.035,-1.05);
  tag.renderOrder=4;
  return group;
}

const chassis='#182e47', steel='#38536e', dark='#0a182c';
function lit(color,intensity=.32){return {emissive:color,emissiveIntensity:intensity};}

function disk(parent,r,h,y,color,segments=32) {
  return solid(parent,new THREE.CylinderGeometry(r,r,h,segments),color,0,y,0,lit(color,.12));
}
function buildDevice(id,color) {
  const body=new THREE.Group(), c=makeColor(color);
  const pale=c.clone().lerp(makeColor('#ffffff'),.28);
  const alloy=c.clone().lerp(makeColor('#27405c'),.67);
  boardLight(body,color);
  // Common socket and luminous edge distinguish the board from the mounted device.
  chipBox(body,0,.066,0,1.52,.11,1.10,chassis);
  const pad=line(body,perimeter(.76,.55,.13,.08),color,.9,true);
  const indicator=chipBox(body,.0,.067,.559,.52,.035,.012,color,lit(color,.40));
  switch(id){
    case 'input':{
      for(let i=0;i<3;i++){
        chipBox(body,(i-1)*.065,.23+i*.145,0,.98,.122,.69,alloy);
        chipBox(body,(i-1)*.065,.244+i*.145,.351,.72,.027,.014,pale,lit(color));
      }
      chipBox(body,-.14,.609,-.08,.51,.02,.043,pale);
      chipBox(body,-.22,.609,.05,.35,.02,.043,pale);
      break;
    }
    case 'plan':{
      for(let pin=-.43;pin<=.44;pin+=.14){
        for(const side of [-1,1]){
          chipBox(body,pin,.21,side*.51,.056,.081,.18,alloy);
          chipBox(body,side*.58,.21,pin,.15,.081,.046,alloy);
        }
      }
      chipBox(body,0,.38,0,1.12,.41,.94,alloy);
      chipBox(body,0,.598,0,.91,.035,.74,pale,lit(color,.22));
      chipBox(body,0,.631,0,.60,.04,.50,color,lit(color,.49));
      line(body,perimeter(.23,.17,.657,.018), '#edfcff',.82,true);
      break;
    }
    case 'rag':
    case 'evidence':{
      const n=id==='rag'?3:2;
      for(let i=0;i<n;i++){
        disk(body,.495,.182,.232+i*.215,alloy);
        disk(body,.5,.032,.323+i*.215,pale);
      }
      disk(body,.40,.005,.34+(n-1)*.215,color);
      if(id==='evidence'){
        chipBox(body,.42,.23,.31,.56,.20,.38,chassis);
        chipBox(body,.42,.34,.31,.42,.025,.27,pale,lit(color));
      }
      break;
    }
    case 'windows':{
      for(let i=0;i<3;i++){
        const h=.24+i*.189;
        chipBox(body,0,h,0,1.15,.16,.77,alloy);
        chipBox(body,0,h,.392,1.02,.105,.023,dark);
        for(let x=0;x<4;x++) chipBox(body,-.36+x*.12,h,.41,.065,.021,.018,color,lit(color,.4));
        chipBox(body,.40,h,.412,.05,.043,.02,'#dffaff',lit(color));
      }
      break;
    }
    case 'kali':{
      chipBox(body,0,.19,.10,1.09,.10,.76,alloy);
      const display=new THREE.Group();
      display.position.set(0,.57,-.17);
      display.rotation.x=-.13;
      body.add(display);
      chipBox(display,0,0,0,1.07,.72,.105,pale);
      chipBox(display,0,0,.062,.92,.58,.019,dark);
      line(display,[v(-.33,.13,.081),v(-.23,.047,.081),v(-.33,-.035,.081)],color);
      chipBox(display,-.09,-.036,.082,.15,.023,.012,color,lit(color,.9));
      break;
    }
    case 'verdict':{
      disk(body,.48,.14,.24,alloy,6);
      const shield=new THREE.Shape();
      shield.moveTo(-.36,.32);shield.lineTo(0,.44);shield.lineTo(.36,.32);
      shield.lineTo(.34,-.055);shield.lineTo(0,-.34);shield.lineTo(-.34,-.055);
      shield.closePath();
      const coat=solid(body,new THREE.ExtrudeGeometry(shield,{depth:.11,bevelEnabled:false}),alloy,0,.60,-.12);
      const outline=shield.getPoints().map(p=>v(p.x,p.y,.12));
      line(coat,outline,color,1,true);
      line(coat,[v(-.16,.055,.14),v(-.039,-.055,.14),v(.18,.18,.14)],'#defff4');
      break;
    }
    case 'report':{
      chipBox(body,0,.22,0,.70,.16,.54,alloy);
      solid(body,new THREE.CylinderGeometry(.032,.042,.89,8),pale,-.27,.71,0);
      const flag=new THREE.Shape();
      flag.moveTo(0,0);flag.lineTo(.63,-.015);flag.lineTo(.47,-.19);
      flag.lineTo(.63,-.35);flag.lineTo(0,-.345);flag.closePath();
      solid(body,new THREE.ExtrudeGeometry(flag,{depth:.046,bevelEnabled:false}),color,-.25,1.11,-.02,lit(color,.26));
      break;
    }
  }
  return {body,pad,indicator};
}

function routePoints(a,b) {
  if(Math.abs(a.y-b.y)<.03){
    const lane=Math.min(a.z,b.z)-.78;
    return [a,v(a.x,a.y,lane),v(b.x,b.y,lane),b];
  }
  const lane=Math.min(a.z,b.z)-1.04;
  return [a,v(a.x,a.y,lane),v(b.x,a.y,lane),v(b.x,b.y,lane),b];
}

export function mountScene(host,{onSelect}) {
  const renderer=new THREE.WebGLRenderer({alpha:true,antialias:true,powerPreference:'low-power'});
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1,2));
  renderer.setClearColor(0,0);
  renderer.outputColorSpace=THREE.SRGBColorSpace;
  const canvas=renderer.domElement;
  canvas.style.cssText='width:100%;height:100%;position:absolute;inset:0;display:block';
  canvas.setAttribute('aria-hidden','true');
  host.append(canvas);
  const scene=new THREE.Scene();
  scene.add(new THREE.HemisphereLight('#f1fbff','#6381a2',1.65));
  const key=new THREE.DirectionalLight('#effaff',2.25);
  key.position.set(-4,9,4);scene.add(key);
  const rim=new THREE.DirectionalLight('#89a9ff',1.35);
  rim.position.set(6,4,-3);scene.add(rim);
  const camera=new THREE.OrthographicCamera(-7,7,6,-6,.1,120);
  const boards=layers.map(board);
  scene.add(...boards);

  const style=document.createElement('style');
  style.textContent=`
    .pcb-tag {position:absolute;z-index:2;transform:translate(-50%,0);display:flex;align-items:center;
      gap:4px;border:1px solid transparent;border-radius:3px;background:rgba(8,20,34,.86);
      font:600 clamp(10px, .83vw, 12px)/1.2 Inter, 'Malgun Gothic', sans-serif;color:#dfeeff;
      white-space:nowrap;padding:3px 5px;cursor:pointer;box-shadow:none}
    .pcb-tag::before {content:'';width:4px;height:4px;border-radius:1px;background:var(--accent);opacity:.8}
    .pcb-tag:is(:hover,:focus-visible,[aria-pressed="true"]) {border-color:var(--accent);background:#112337;color:#fff;z-index:3}
    .pcb-tag:focus-visible {outline:2px solid #fff;outline-offset:2px}
    .pcb-tier {position:absolute;z-index:1;display:flex;align-items:center;gap:7px;
      transform:translate(-100%,-50%);pointer-events:none;white-space:nowrap;
      font:600 11px/1.2 Inter,'Malgun Gothic',sans-serif;color:var(--layer)}
    .pcb-tier[hidden] {display:none}
    .pcb-tier::after {content:'';display:block;width:23px;border-top:1px solid var(--layer);opacity:.5}
  `;
  host.append(style);
  const captions=layers.map(layer=>{
    const caption=document.createElement('span');
    caption.className='pcb-tier';caption.textContent=layer.label;
    caption.style.setProperty('--layer',layer.color);
    host.append(caption);
    return caption;
  });
  const nodes=new Map();
  const objects=[];
  for(const [id,name,layer,x,z,color] of devices){
    const {body,pad,indicator}=buildDevice(id,color);
    body.position.set(x,.04,z); boards[layer].add(body);
    body.traverse(obj=>{if(obj.isMesh){obj.userData.node=id;objects.push(obj);}});
    const button=document.createElement('button');
    button.type='button';button.className='pcb-tag';button.dataset.node=id;button.dataset.status='idle';button.textContent=name;
    button.style.setProperty('--accent',color);
    button.setAttribute('aria-pressed','false');button.setAttribute('aria-label',name+' · 대기');
    button.addEventListener('click',()=>onSelect(id));
    host.append(button);
    nodes.set(id,{body,pad,indicator,button,color,name,status:'idle'});
  }
  const pick=new THREE.Raycaster(), mouse=new THREE.Vector2();
  function pickNode(event) {
    const bounds=canvas.getBoundingClientRect();
    mouse.set((event.clientX-bounds.left)/bounds.width*2-1,1-(event.clientY-bounds.top)/bounds.height*2);
    pick.setFromCamera(mouse,camera);
    return pick.intersectObjects(objects,false)[0]?.object.userData.node;
  }
  const click=e=>{const id=pickNode(e);if(id)onSelect(id);};
  const hover=e=>{canvas.style.cursor=pickNode(e)?'pointer':'';};
  canvas.addEventListener('click',click);canvas.addEventListener('pointermove',hover);

  const connections=new THREE.Group();
  scene.add(connections);
  const flowLine=line(scene,[],'#ffcc79',.9);
  const packet=solid(scene,new THREE.SphereGeometry(.091,12,8),'#fff6d9',0,0,0,
    {emissive:'#ffbb48',emissiveIntensity:.7});
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)');
  let view='iso', width=0,height=0, frame=0,disposed=false;
  let activeFlow=null, activeKey=null, started=0;
  flowLine.visible=packet.visible=false;
  function socket(id){
    const body=nodes.get(id).body;
    return body.localToWorld(v(0,.11,-.55));
  }
  function routeGeometry(){
    for(const child of [...connections.children]){
      child.geometry.dispose();child.material.dispose();connections.remove(child);
    }
    for(const [a,b] of routes){
      const cross=nodes.get(a).body.parent!==nodes.get(b).body.parent;
      const route=line(connections,routePoints(socket(a),socket(b)),cross?'#9bd0fa':'#b4dceb',cross ? .32 : .53);
      if(cross){
        route.material.dispose();
        route.material=new THREE.LineDashedMaterial({color:'#a4cceb',dashSize:.077,gapSize:.07,
          transparent:true,opacity:.44,depthWrite:false});
        route.computeLineDistances();
      }
    }
    if(activeFlow) buildFlow();
  }
  function buildFlow(){
    const points=routePoints(socket(activeFlow.from),socket(activeFlow.to));
    flowLine.geometry.dispose();
    flowLine.geometry=new THREE.BufferGeometry().setFromPoints(points);
    const curve=new THREE.CurvePath();
    for(let i=1;i<points.length;i++) if(points[i].distanceToSquared(points[i-1])>.00001)
      curve.add(new THREE.LineCurve3(points[i-1],points[i]));
    activeFlow.path=curve;
  }
  function arrange(){
    const stacked=view==='iso';
    camera.position.set(...(stacked?[8.6,9.4,16]:[3.2,16,12]));
    boards.forEach((b,i)=>{
      b.position.set((1-i)*(stacked?-.55:0),stacked?(1-i)*2.32:0,
        (i-1)*(stacked?.50:3.73));
    });
    scene.updateMatrixWorld(true);
    camera.lookAt(0,.42,0);camera.updateMatrixWorld(true);
    routeGeometry();
  }
  function fit(){
    width=host.clientWidth;height=host.clientHeight;
    if(width===0||height===0)return;
    renderer.setSize(width,height,false);
    const points=boards.flatMap(b=>[
      ...perimeter(4.63,1.46,-.16),...perimeter(4.63,1.46,.88),
    ].map(p=>p.add(b.position).applyMatrix4(camera.matrixWorldInverse)));
    const box=new THREE.Box3().setFromPoints(points);
    const center=box.getCenter(v(0,0,0)), size=box.getSize(v(0,0,0));
    const ratio=width/height;
    const half=Math.max(size.y/2+0.34,(size.x/2+.30)/ratio);
    camera.left=center.x-half*ratio;camera.right=center.x+half*ratio;
    camera.top=center.y+half;camera.bottom=center.y-half;
    camera.updateProjectionMatrix();
    for(const {body,button} of nodes.values()){
      const p=body.localToWorld(v(0,.03,.80)).project(camera);
      button.style.left=((p.x+1)*width/2)+'px';
      button.style.top=((1-p.y)*height/2)+'px';
    }
    captions.forEach((caption,i)=>{
      const anchor=boards[i].localToWorld(v(-4.61,-.05,1.12)).project(camera);
      const x=(anchor.x+1)*width/2-4;
      caption.hidden=width<590||x<84;
      caption.style.left=x+'px';
      caption.style.top=((1-anchor.y)*height/2)+'px';
    });
    render();
  }
  function render(t=performance.now()){
    if(disposed||!width||!height)return;
    cancelAnimationFrame(frame);
    const transferDuration=1300;
    const progress=(t-started)/transferDuration;
    flowLine.visible=Boolean(activeFlow)&&progress<1;
    packet.visible=flowLine.visible&&!reduced.matches;
    if(packet.visible&&activeFlow.path.curves.length){
      packet.position.copy(activeFlow.path.getPoint(Math.min(1,Math.max(0,progress))));
    }
    renderer.render(scene,camera);
    if(flowLine.visible){
      // A static trace honors reduced motion and still expires with the event.
      if(reduced.matches) {
        clearTimeout(activeFlow.timer);
        activeFlow.timer=setTimeout(()=>render(),Math.max(20,(1-progress)*transferDuration+5));
      }else frame=requestAnimationFrame(render);
    }
  }
  function update({statuses={},selected=null,flow=null}={}){
    let dirty=false;
    for(const [id,node] of nodes){
      const status=statuses[id] || 'idle';
      const chosen=selected===id;
      if(status===node.status && chosen===(node.button.getAttribute('aria-pressed')==='true'))continue;
      const accent=statusColors[status]||node.color;
      node.status=status;
      node.pad.material.color.set(accent);
      node.pad.material.opacity=chosen||status!=='idle'?1:.73;
      node.indicator.material.color.set(accent);
      node.indicator.material.emissive.set(accent);
      node.indicator.material.emissiveIntensity=status==='idle' ? .4 : 1.4;
      node.button.style.setProperty('--accent',accent);
      node.button.dataset.status=status;
      node.button.setAttribute('aria-pressed',String(chosen));
      node.button.setAttribute('aria-label',node.name+' · '+(statusText[status]||status));
      dirty=true;
    }
    if(flow&&nodes.has(flow.from)&&nodes.has(flow.to)&&flow.from!==flow.to&&activeKey!==flow.key){
      clearTimeout(activeFlow?.timer);
      activeKey=flow.key;activeFlow={...flow};started=performance.now();
      buildFlow();dirty=true;
    }else if(!flow&&activeFlow){
      clearTimeout(activeFlow.timer);activeFlow=null;activeKey=null;dirty=true;
    }
    if(dirty)render();
  }
  function setView(next){
    view=next==='spread'?'spread':'iso';arrange();fit();
  }
  arrange();fit();
  const observer=new ResizeObserver(fit);
  observer.observe(host);
  return {update,setView,destroy(){
    disposed=true;observer.disconnect();cancelAnimationFrame(frame);clearTimeout(activeFlow?.timer);
    canvas.removeEventListener('click',click);canvas.removeEventListener('pointermove',hover);
    scene.traverse(o=>{o.geometry?.dispose();o.material?.map?.dispose();o.material?.dispose();});
    renderer.dispose();canvas.remove();style.remove();
    for(const {button} of nodes.values())button.remove();
    for(const caption of captions)caption.remove();
  }};
}
