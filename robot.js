/* Procedural 3D companion: no remote models, textures or rendering service. */
class JarvisRobot {
 constructor(container){
  this.container=container;this.state='sleeping';this.amplitude=0;this.motion=.7;this.night=true;
  this.reduced=matchMedia('(prefers-reduced-motion:reduce)').matches;
  const T=THREE;this.scene=new T.Scene();this.camera=new T.PerspectiveCamera(31,1,.1,100);this.camera.position.set(0,.32,5.8);this.camera.lookAt(0,.06,0);
  try{this.renderer=new T.WebGLRenderer({alpha:true,antialias:true,powerPreference:'low-power'});}catch(e){container.textContent='3D rendering unavailable. Chat still works.';return;}
  this.renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));this.renderer.outputColorSpace=T.SRGBColorSpace;this.renderer.toneMapping=T.ACESFilmicToneMapping;this.renderer.toneMappingExposure=1.35;container.append(this.renderer.domElement);
  this.scene.add(new T.HemisphereLight(0xf1fbff,0x344a70,2.5));for(const[x,y,z,power,color]of[[-3,4,5,3.8,0xe9f8ff],[4,1,3,2.2,0x99dfff],[-2,-1,-3,2.6,0x9383ff]]){const light=new T.DirectionalLight(color,power);light.position.set(x,y,z);this.scene.add(light);}
  this.armor=new T.MeshPhysicalMaterial({color:0xf0f6f8,roughness:.22,metalness:.22,clearcoat:.8,clearcoatRoughness:.16});
  this.dark=new T.MeshStandardMaterial({color:0x102031,roughness:.35,metalness:.75});this.silver=new T.MeshStandardMaterial({color:0x95b5c7,roughness:.25,metalness:.85});this.glass=new T.MeshPhysicalMaterial({color:0x030a10,roughness:.09,metalness:.28,clearcoat:1});this.glow=new T.MeshBasicMaterial({color:0x69e6f5});this.softGlow=new T.MeshBasicMaterial({color:0x39bbd6,transparent:true,opacity:.4});
  this.bot=new T.Group();this.scene.add(this.bot);this.head=new T.Group();this.head.position.set(0,.81,0);this.bot.add(this.head);
  this.sphere(this.head,0,0,0,.84,.69,.55,this.armor);this.sphere(this.head,0,-.02,.415,.695,.515,.245,this.glass);
  this.curve(this.head,[[-.66,-.24,.54],[-.51,-.44,.55],[0,-.53,.49],[.51,-.44,.55],[.66,-.24,.54]],this.silver,.011);
  for(const side of[-1,1]){
   const ear=new T.Mesh(new T.CylinderGeometry(.28,.28,.13,40),this.silver);ear.rotation.z=Math.PI/2;ear.position.set(side*.84,.02,0);this.head.add(ear);
   const cover=new T.Mesh(new T.CylinderGeometry(.25,.25,.16,40),this.dark);cover.rotation.z=Math.PI/2;cover.position.set(side*.9,.02,0);this.head.add(cover);
   const ring=this.torus(this.head,side*.985,.02,0,.206,.012,this.glow);ring.rotation.y=Math.PI/2;
   this.curve(this.head,[[side*.3,.63,-.07],[side*.53,.5,.28],[side*.68,.26,.36]],this.dark,.008);
  }
  this.eyes=[];for(const side of[-1,1]){const eye=this.torus(this.head,side*.255,.06,.665,.115,.019,this.glow,Math.PI*1.85);eye.rotation.z=.24;this.eyes.push(eye);this.curve(this.head,[[side*.34,.257,.627],[side*.26,.28,.651],[side*.18,.257,.643]],this.glow,.009);}
  this.smile=this.torus(this.head,0,-.18,.666,.115,.011,this.glow,Math.PI);this.smile.rotation.z=Math.PI;
  this.openMouth=this.torus(this.head,0,-.21,.667,.07,.013,this.glow);this.openMouth.scale.set(1,.55,1);this.openMouth.visible=false;
  const neck=new T.Mesh(new T.CylinderGeometry(.18,.22,.21,32),this.dark);neck.position.y=.15;this.bot.add(neck);this.torus(this.bot,0,.18,.015,.205,.022,this.silver).rotation.x=Math.PI/2;
  const profile=[[0,-.94],[.12,-.89],[.29,-.65],[.45,-.32],[.51,-.05],[.45,.1],[.22,.16],[0,.16]].map(([x,y])=>new T.Vector2(x,y));
  const body=new T.Mesh(new T.LatheGeometry(profile,48),this.armor);body.scale.z=.68;this.bot.add(body);
  this.sphere(this.bot,0,-.19,.326,.21,.21,.052,this.silver);this.sphere(this.bot,0,-.19,.369,.167,.167,.035,this.dark);this.torus(this.bot,0,-.19,.41,.127,.018,this.glow);
  this.curve(this.bot,[[-.43,-.1,.23],[-.31,-.36,.29],[0,-.58,.285],[.31,-.36,.29],[.43,-.1,.23]],this.dark,.01);
  this.curve(this.bot,[[-.31,-.53,.19],[-.19,-.77,.16],[0,-.88,.08],[.19,-.77,.16],[.31,-.53,.19]],this.glow,.009);
  this.curve(this.bot,[[-.31,.075,.26],[0,.04,.335],[.31,.075,.26]],this.silver,.009);
  for(const side of[-1,1])for(let j=0;j<3;j++)this.sphere(this.bot,side*(.32-j*.022),-.37-j*.07,.22+j*.01,.025,.012,.018,this.dark);
  this.arms=[];this.wrists=[];
  for(const side of[-1,1]){
   const arm=new T.Group();arm.position.set(side*.58,.0,0);this.bot.add(arm);this.arms.push(arm);
   this.sphere(arm,0,-.035,0,.21,.22,.22,this.dark);this.sphere(arm,side*.045,.045,.045,.245,.17,.25,this.armor);
   this.curve(arm,[[side*-.13,.08,.22],[side*.05,.16,.2],[side*.23,.01,.16]],this.silver,.01);
   this.rod(arm,new T.Vector3(side*.05,-.15,0),new T.Vector3(side*.17,-.36,.04),.09,this.dark);
   this.sphere(arm,side*.19,-.36,.05,.12,.12,.12,this.silver);this.sphere(arm,side*.19,-.36,.145,.07,.07,.018,this.dark);this.torus(arm,side*.19,-.36,.17,.055,.008,this.glow);
   this.sphere(arm,side*.28,-.51,.15,.14,.225,.14,this.armor);
   const wrist=new T.Group();wrist.position.set(side*.38,-.65,.23);wrist.rotation.z=side*.5;wrist.rotation.x=-.45;arm.add(wrist);this.wrists.push(wrist);
   this.sphere(wrist,0,0,0,.135,.08,.16,this.dark);this.sphere(wrist,0,.07,-.025,.12,.035,.09,this.armor);
   for(let j=0;j<4;j++){let x=-.09+j*.061,length=.11+(j===0||j===3?0:.04);this.rod(wrist,new T.Vector3(x,0,.1),new T.Vector3(x,-.035,.1+length),.023,this.silver);this.sphere(wrist,x,-.035,.1+length,.027,.027,.027,this.dark);this.rod(wrist,new T.Vector3(x,-.035,.1+length),new T.Vector3(x,-.08,.16+length),.02,this.armor);}
   this.rod(wrist,new T.Vector3(side*-.1,0,0),new T.Vector3(side*-.19,-.02,.1),.029,this.silver);this.sphere(wrist,side*-.19,-.02,.1,.027,.027,.027,this.armor);
  }
  this.aura=new T.Group();this.aura.position.z=-.65;this.bot.add(this.aura);this.auraLines=[];for(let j=0;j<6;j++){const points=[];for(let i=0;i<90;i++)points.push(new T.Vector3());const geometry=new T.BufferGeometry().setFromPoints(points),material=new T.LineBasicMaterial({color:j%3===1?0x9e80ec:0x54dcec,transparent:true,opacity:.2});const line=new T.Line(geometry,material);this.aura.add(line);this.auraLines.push(line);}
  this.wire=new T.Group();this.bot.add(this.wire);for(const side of[-1,1])for(let k=0;k<2;k++)this.curve(this.wire,[[side*(.22+k*.1),.04,.34],[side*(.23+k*.08),-.31,.33],[side*(.08+k*.06),-.71,.19]],this.softGlow,.004);
  this.setTheme(true);this.observer=new ResizeObserver(()=>{let r=container.getBoundingClientRect();if(r.width&&r.height){this.renderer.setSize(r.width,r.height,false);this.camera.aspect=r.width/r.height;this.camera.updateProjectionMatrix();}});this.observer.observe(container);this.last=0;requestAnimationFrame(ms=>this.animate(ms));
 }
 sphere(parent,x,y,z,sx,sy,sz,material){const m=new THREE.Mesh(new THREE.SphereGeometry(1,32,20),material);m.position.set(x,y,z);m.scale.set(sx,sy,sz);parent.add(m);return m;}
 torus(parent,x,y,z,radius,tube,material,arc=Math.PI*2){const m=new THREE.Mesh(new THREE.TorusGeometry(radius,tube,8,48,arc),material);m.position.set(x,y,z);parent.add(m);return m;}
 curve(parent,points,material,radius){const curve=new THREE.CatmullRomCurve3(points.map(p=>new THREE.Vector3(...p)));const mesh=new THREE.Mesh(new THREE.TubeGeometry(curve,28,radius,5,false),material);parent.add(mesh);return mesh;}
 rod(parent,a,b,radius,material){const delta=b.clone().sub(a),mesh=new THREE.Mesh(new THREE.CylinderGeometry(radius,radius,delta.length(),12),material);mesh.position.copy(a).add(b).multiplyScalar(.5);mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0,1,0),delta.normalize());parent.add(mesh);return mesh;}
 setTheme(night){this.night=night;if(!this.armor)return;this.armor.color.set(night?0x375274:0xeaf4f8);this.armor.metalness=night?.75:.2;this.armor.roughness=night?.16:.23;this.armor.transparent=night;this.armor.opacity=night?.82:1;this.aura.visible=night;this.wire.visible=night;}
 animate(ms){if(!this.container.isConnected){this.renderer?.dispose();this.observer?.disconnect();return;}requestAnimationFrame(next=>this.animate(next));if(document.hidden||ms-this.last<40)return;this.last=ms;let motion=this.reduced?0:this.motion,t=ms/1000*motion,speaking=this.state==='speaking',thinking=this.state==='thinking',listening=this.state==='listening',volume=speaking?this.amplitude:0;this.bot.position.y=Math.sin(t*1.3)*.035;this.bot.rotation.y=Math.sin(t*.45)*.035;this.head.rotation.z=listening?-.085+Math.sin(t*.6)*.015:Math.sin(t*.7)*.018;this.head.rotation.y=thinking?Math.sin(t*.8)*.1:Math.sin(t*.5)*.025;this.eyes.forEach(e=>e.scale.y=motion&&Math.sin(t*1.1)>.998?.1:1);this.smile.visible=!speaking||volume<.03;this.openMouth.visible=speaking&&volume>=.03;this.openMouth.scale.y=.35+volume*.9;this.arms.forEach((a,i)=>{a.rotation.z=(i?-1:1)*(.04+(speaking?volume*.15+Math.sin(t*2+i)*.025:0));});this.wrists.forEach((w,i)=>w.rotation.y=speaking?Math.sin(t*2+i)*.08:0);
 this.auraLines.forEach((line,j)=>{const position=line.geometry.attributes.position;for(let i=0;i<position.count;i++){const a=i/(position.count-1)*Math.PI*1.7+j*.45,base=1.04+j*.07,r=base+Math.sin(a*3+t*1.5+j)*(.03+volume*.12);position.setXYZ(i,Math.cos(a)*r,Math.sin(a)*r*1.03+.08,Math.sin(a*2+t*.7)*.04);}position.needsUpdate=true;line.material.opacity=.06+(speaking?volume*.35:.015);});this.renderer.render(this.scene,this.camera);}
}
