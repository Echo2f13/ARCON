{
/* Draws the moments of moments.js with ARCON's own orb. One canvas for light and one layer for words, on each device. */
const $=s=>document.querySelector(s),TAU=Math.PI*2,clamp=(x,a=0,b=1)=>Math.min(b,Math.max(a,x)),mix=(a,b,t)=>a+(b-a)*t;
const ICE='220,239,255',BLUE='58,168,255',SKY='110,196,255',AMBER='255,180,84',CORAL='255,132,116';
const still=matchMedia('(prefers-reduced-motion: reduce)'),val=(x,t)=>typeof x==='function'?x(t):x;
let where='pc',grp=0,mom=0,since=0,playing=!still.matches,white=false;
const now=()=>MOMENTS[where][grp][1][mom],part=w=>where==='both'?now()[w]:now();

/* the orb, exactly as ARCON's page draws it */
const oc=document.createElement('canvas');oc.width=oc.height=540;
const orb=Arcon.NeuralOrb.create(oc),params=new Arcon.OrbParams();
const om=document.createElement('canvas');om.width=om.height=540;const o2=om.getContext('2d');
const soft=o2.createRadialGradient(270,270,190,270,270,268);soft.addColorStop(0,'#000');soft.addColorStop(1,'transparent');
let look='idle',lookAt=0,wakeAt=-1e9,doneAt=-1e9;
const voice=(t,r)=>clamp(.25+.75*Math.abs(Math.sin(TAU*r*t))*(.6+.4*Math.sin(TAU*.7*t+1)))*(Math.sin(t*1.9)>-.75?1:.1);
function drawOrb(ms,dt){
  const lead=where==='both'?(grpLead()?now().phone:now().pc):now(),l=val(lead.look,since);
  if(l!==look){if(l==='wake')wakeAt=ms;if(l==='success')doneAt=ms;look=l;lookAt=ms}
  const t=ms/1000,amp=l==='speak'?voice(t,1.65):0,ear=l==='listen'?voice(t,1.3):0;
  if(orb){orb.render({t,dt,params:params.step(l,still.matches?.25:dt),stateAge:(ms-lookAt)/1000,amp,listen:ear,sinceWake:(ms-wakeAt)/1000,sinceDone:(ms-doneAt)/1000,accent:'#3aa8ff'});
    o2.globalCompositeOperation='copy';o2.drawImage(oc,0,0);o2.globalCompositeOperation='destination-in';o2.fillStyle=soft;o2.fillRect(0,0,540,540);
  }else{const g=o2.createRadialGradient(270,270,10,270,270,130);g.addColorStop(0,'#dff');g.addColorStop(.5,'#3aa8ff');g.addColorStop(1,'transparent');o2.clearRect(0,0,540,540);o2.fillStyle=g;o2.fillRect(0,0,540,540)}
  return Math.max(amp,ear);
}
const grpLead=()=>where==='both'&&now().id==='to-laptop';

/* drawing on whichever canvas is at hand */
let c;
const put=(x,y,R,a=1)=>{if(R<1||a<.02)return;const s=R/.24;c.globalAlpha=a;c.drawImage(om,x-s/2,y-s/2,s,s);c.globalAlpha=1};
const dot=(x,y,r,col,a)=>{c.fillStyle=`rgba(${col},${a})`;c.beginPath();c.arc(x,y,Math.max(0,r),0,TAU);c.fill()};
const blobs={},blob=col=>blobs[col]??=(()=>{const b=document.createElement('canvas');b.width=b.height=64;const x=b.getContext('2d'),g=x.createRadialGradient(32,32,0,32,32,32);g.addColorStop(0,`rgba(${col},1)`);g.addColorStop(.35,`rgba(${col},.42)`);g.addColorStop(1,`rgba(${col},0)`);x.fillStyle=g;x.fillRect(0,0,64,64);return b})();
const glow=(x,y,r,col,a)=>{if(r<=0||a<=0)return;c.globalAlpha=clamp(a);c.drawImage(blob(col),x-r,y-r,r*2,r*2);c.globalAlpha=1};
function shade(x,y,r,a){if(r<2)return;const s=c.createRadialGradient(x,y,0,x,y,r);for(let q=0;q<=1.001;q+=.1)s.addColorStop(Math.min(1,q),`rgba(5,14,34,${q>.99?0:a*Math.exp(-((q*1.95)**2.3))*(1-q**6)})`);c.fillStyle=s;c.fillRect(x-r,y-r,2*r,2*r)}
const spot=(el,x,y,ax,ay,a=1)=>{el.style.transform=`translate(${x.toFixed(1)}px,${y.toFixed(1)}px) translate(${-ax*100}%,${-ay*100}%)`;el.style.opacity=a.toFixed(2);el.style.visibility=a<.03?'hidden':''};

/* one HUD on each device */
function make(home){
  const el=document.createElement('div');el.className='hud';el.innerHTML='<canvas aria-hidden="true"></canvas><div class="ui"></div>';home.append(el);
  return{el,cv:el.firstChild,ui:el.lastChild,g:{},W:1,H:1,k:1,ease(key,to,dt,tau=.3){const g=this.g;return g[key]=g[key]===undefined?to:g[key]+(to-g[key])*(1-Math.exp(-dt/tau))}};
}
const P=make($('#pc')),F=make($('.screen'));
P.ui.innerHTML='<div class="labs"></div><div class="cap"></div><div class="more"></div>';
const labBox=P.ui.children[0],cap=P.ui.children[1],more=P.ui.children[2],nerves={};let ox=0,oy=0;
Object.assign(P.g,{R:0,x:0,y:0,shade:0,sr:0,a:1});Object.assign(F.g,{x:195,y:930,R:0,side:0,a:1});

/* ---------- PC: the living web ---------- */
const rnd=()=>Math.random();
function grow(id){const el=document.createElement('div');el.className='lab';labBox.append(el);
  return nerves[id]={v:0,el,ex:0,ey:0,q:[],fr:0,dim:1,strands:Array.from({length:5},()=>[rnd()*6,rnd()*6,(rnd()-.5)*2]),twigs:Array.from({length:9},()=>[.16+rnd()*.76,rnd()*TAU,.4+rnd()*.6])}}
function pcEnds(u,x,y,R,m){
  const W=P.W,tight=W<600,wide=Math.max(120,...Object.values(nerves).map(n=>n.w||0)),far=Math.min(u*.43,W/2-(tight?74:wide+44));
  return{r1:[far,-u*.17],l1:[-far,m.list?-u*.13:u*.015],r2:[far*(m.list?1:.86),u*.2],l2:[-far*.92,u*.2],out:[W-x-14,-u*.02],in:[W-x-Math.min(300,W*.3),-u*.06]};
}
function drawNerve(n,x,y,R,u,t,tuck){
  const k=n.k,v=n.v,ex=n.ex,ey=n.ey,d=Math.sign(ex)||1,len=Math.hypot(ex,ey),A=n.dim;
  const col=k.kind==='ask'?AMBER:k.kind==='broken'?CORAL:BLUE,hot=k.kind==='ask'?AMBER:k.kind==='broken'?CORAL:ICE,mid=k.kind==='ask'?AMBER:k.kind==='broken'?CORAL:SKY;
  const ca=Math.cos(Math.atan2(ey*.5,ex)),sa=Math.sin(Math.atan2(ey*.5,ex)),sx=ca*R*.7,sy=sa*R*.7+ey*.12,reach=clamp(v)*(k.kind==='broken'?.66:1),amp=clamp(len/(u*.36),.22,1);
  const at=q=>[x+sx+(ex-sx)*q,y+sy+(ey-sy)*(q*q*(3-2*q))];
  const wob=(q,f)=>{const e=Math.sin(Math.PI*q)*amp,fr=k.kind==='broken'?clamp((q-.42)/.24)**2*n.fr:0;return[Math.sin(q*7+f[0]+t*.5)*5*e+f[2]*9*e*Math.sin(q*4+f[1])+fr*f[2]*14,Math.cos(q*6+f[1]+t*.42)*8*e+f[2]*13*e+fr*f[2]*46]};
  if(k.kind==='wait'){c.setLineDash([2,7]);c.lineCap='round';c.beginPath();for(let q=.05;q<=reach;q+=.03)c.lineTo(...at(q));c.strokeStyle=`rgba(${ICE},${.6*A})`;c.lineWidth=2;c.stroke();c.setLineDash([]);const [px,py]=at(reach);dot(px,py,4.6,'6,14,26',.9);c.strokeStyle=`rgba(${ICE},${.8*A})`;c.lineWidth=1.5;c.beginPath();c.arc(px,py,4.6,0,TAU);c.stroke();return}
  n.strands.forEach((f,j)=>{c.beginPath();for(let q=0;q<=reach;q+=.025){const [px,py]=at(q),[wx,wy]=wob(q,f);c.lineTo(px+wx,py+wy)}
    c.strokeStyle=`rgba(${col},${.1*A})`;c.lineWidth=7*Math.max(.5,amp);c.stroke();c.strokeStyle=`rgba(${j?col:hot},${(j?.42:.8)*A})`;c.lineWidth=j?1:1.6;c.stroke()});
  if(!tuck)n.twigs.forEach(([q,w,l])=>{if(q>reach)return;const [px,py]=at(q),L=l*u*.045,X=px+Math.cos(w+.5)*L,Y=py+Math.sin(w+.5)*L;c.beginPath();c.moveTo(px,py);c.quadraticCurveTo(px+Math.cos(w)*L*.5+4,py+Math.sin(w)*L*.5,X,Y);c.strokeStyle=`rgba(${col},${.34*A})`;c.lineWidth=1;c.stroke();dot(X,Y,1.5,hot,.7*A)});
  const back=k.kind==='done';
  if(k.kind!=='broken')for(let m=0;m<(tuck?1:back?5:3);m++){let q=(t*(back?.9:.34)+m/(back?5:3)+n.strands[0][0])%1;if(back)q=1-q;if(q>reach)continue;const [px,py]=at(q),[wx,wy]=wob(q,n.strands[0]),s=Math.sin(Math.PI*q);glow(px+wx,py+wy,tuck?8:13,mid,.9*s*A);dot(px+wx,py+wy,1.7,hot,s*A)}
  const count=k.did+(back?0:1),rad=tuck?.62:1;
  for(let m=0;m<count;m++){const live=m===k.did,to=live?(tuck?.92:.9):.3+.5*(m+.5)/Math.max(count-.5,1.5);n.q[m]=n.q[m]===undefined?(live?.9:.86):mix(n.q[m],to,.06);const q=n.q[m]*(k.kind==='broken'?.62:1);if(q>reach)continue;
    const [px,py]=at(q),[wx,wy]=wob(q,n.strands[0]),X=px+wx,Y=py+wy;
    if(!live){glow(X,Y,17*rad,col,.9*A);dot(X,Y,4.6*rad,hot,A)}
    else if(k.kind!=='broken'){const pu=.5+.5*Math.sin(t*4);glow(X,Y,(18+6*pu)*rad,mid,.95*A);dot(X,Y,4*rad,hot,A);c.strokeStyle=`rgba(${hot},${(.85-.5*pu)*A})`;c.lineWidth=1.5;c.beginPath();c.arc(X,Y,(8+5*pu)*rad,0,TAU);c.stroke()}}
  n.q.length=count;
  if(tuck||reach<.95||k.kind==='broken')return;
  const [px,py]=at(1);
  if(k.end==='phone'&&k.slot!=='out'){const X=px+d*7,Y=py;glow(X,Y,26,mid,.7*A);c.beginPath();c.roundRect(X-8,Y-15,16,30,4);c.fillStyle='rgba(6,14,30,.9)';c.fill();c.strokeStyle=`rgba(${ICE},${A})`;c.lineWidth=1.8;c.stroke();dot(X,Y-11,1.2,ICE,A);if(k.did){c.lineCap='round';c.beginPath();c.moveTo(X-3.6,Y+1);c.lineTo(X-.8,Y+4);c.lineTo(X+4,Y-3);c.stroke()}}
  else{glow(px,py,15,mid,.9*A);dot(px,py,2.6,hot,A)}
}
function pc(dt,t,level){
  const m=part('pc'),{W,H,g,}=P,u=Math.min(W*.86,H*1.02),tight=W<600,s=since,small=m.shade==='small',withPanel=!!m.panel;
  const R=P.ease('R',u*val(m.R,s)*(withPanel&&tight?.62:1),dt,.28);
  const px=withPanel&&!tight?W*.25:W/2,py=withPanel?(tight?H*.15:H*.4):m.keys?H*.47:H*.41;
  const x=P.ease('x',px,dt,.3)+ox,y=P.ease('y',py,dt,.3)+oy;
  P.ease('shade',small?.74:withPanel?.7:.87,dt);P.ease('sr',u*(small?(m.nerves?.24:.15):withPanel?.5:.76),dt,.35);P.ease('a',m.alpha??(small?.88:1),dt);
  shade(x,y+(small?0:u*.05),g.sr,g.shade*(m.alpha??1));
  // nerves
  const want=(val(m.nerves,s)||[]),ends=pcEnds(u,x,y,R,m);
  if(withPanel&&!tight)want.push({id:'panel',slot:'panel',did:0,kind:'done',name:'',now:''});
  if(m.keys)m.keys.forEach((k,i)=>{const w=-Math.PI+Math.PI*(i+.5)/m.keys.length+(i-2)*.1;want.push({id:'key'+i,slot:'key',did:0,kind:'done',name:'',now:'',xy:[Math.cos(w)*(tight?W*.36:u*.31),Math.sin(w)*u*.27]})});
  for(const k of want){const n=nerves[k.id]||grow(k.id);n.k=k;n.want=true}
  for(const id in nerves){const n=nerves[id],k=n.k;n.v+=((n.want?1:0)-n.v)*(1-Math.exp(-dt/(n.want?.34:.22)));
    let [ex,ey]=k.xy||(k.slot==='panel'?[more.firstChild?more.firstChild.offsetLeft-x-2:W*.2,-H*.05]:ends[k.slot]);
    if(m.tuck){const i=want.indexOf(k),w=[-.5,Math.PI+.12,.55][i]??0;ex=Math.cos(w)*R*2.5;ey=Math.sin(w)*R*2.1}
    if(!n.set||n.v<.05){n.ex=ex;n.ey=ey;n.set=1}else{n.ex=mix(n.ex,ex,1-Math.exp(-dt/.3));n.ey=mix(n.ey,ey,1-Math.exp(-dt/.3))}
    n.fr=mix(n.fr,k.kind==='broken'?1:0,1-Math.exp(-dt/.5));n.dim=mix(n.dim,m.dim&&k.kind!=='ask'?.5:1,1-Math.exp(-dt/.3));
    if(n.v>.015)drawNerve(n,x,y,R,u,t,m.tuck);
    if(!n.want&&n.v<.02){n.el.remove();delete nerves[id];continue}
    // its name, beside the end or under it
    const h=k.name?`<b>${k.name}</b>`+(m.list&&k.steps?`<ul>${k.steps.map(x=>`<li>${x}</li>`).join('')}</ul>`:'')+`<span>${k.now}</span>`:'';
    if(n.h!==h){n.el.innerHTML=n.h=h;n.w=n.el.offsetWidth}
    n.el.className='lab'+(k.kind==='ask'?' ask':k.kind==='wait'?' wait':k.kind==='broken'?' bad':'');
    const d=Math.sign(n.ex)||1,a=!h||m.tuck||m.capAt===k.id?0:clamp(n.v*2-1)*(m.dim?.75:1),X=x+n.ex,Y=y+n.ey,out=k.slot==='out',gap=k.end==='phone'?26:18;
    if(tight||out){n.el.style.textAlign='center';spot(n.el,out?X-92:X,Y+(out?-20:16),.5,out?1:0,a)}
    else{n.el.style.textAlign=d<0?'right':'left';spot(n.el,X+d*gap,Y,d<0?1:0,.5,a)}
    n.want=false}
  if(m.ring)for(let i=0;i<3;i++){const q=(t*.42+i/3)%1;c.strokeStyle=`rgba(${AMBER},${(1-q)**1.6*.9})`;c.lineWidth=1+3*(1-q);c.beginPath();c.arc(x,y,R*(1.15+q*1.35),0,TAU);c.stroke()}
  put(x,y,R,g.a);
  // words
  words(cap,m,s);const text=cap.innerHTML&&!(cap.querySelector('.w')&&!cap.querySelector('.w.on'));
  cap.classList.toggle('side',!!m.capAt);cap.style.fontSize=m.small?'17px':'';
  if(m.capAt&&nerves[m.capAt]){const n=nerves[m.capAt];spot(cap,clamp(x+n.ex-cap.offsetWidth+40,28,W),y+n.ey+26,0,0,clamp(s*3))}
  else spot(cap,x,y+Math.max(R*1.5,m.keys?R*1.6:0)+(m.ring?R*.9:0)+(small?18:8),.5,0,text?1:0);
  if(m.keys)[...more.children].forEach((b,i)=>{const n=nerves['key'+i];if(n)spot(b,x+n.ex,y+n.ey-b.offsetHeight+26,.5,0,clamp(n.v*2-1))});
}
function words(el,m,s){
  if(typeof m.cap==='function'){const h=m.cap(s);if(el._h!==h)el.innerHTML=el._h=h}
  el.querySelectorAll('.w').forEach((e,i)=>e.classList.toggle('on',still.matches||i<(s-(m.from||0))*(m.rate||4)));
}

/* ---------- phone: gather ---------- */
const PR=46,per=2*(390-2*PR)+2*(844-2*PR)+TAU*PR;
/* a point on the edge of the screen; 0 is the middle of the bottom edge, going up the right side */
function rim(q){let d=((q%1)+1)%1*per;const w=390,h=844,r=PR,hw=w/2-r,q4=TAU/4*r;
  if(d<hw)return[w/2+d,h];d-=hw;if(d<q4){const a=TAU/4-d/r;return[w-r+Math.cos(a)*r,h-r+Math.sin(a)*r]}d-=q4;
  if(d<h-2*r)return[w,h-r-d];d-=h-2*r;if(d<q4){const a=-d/r;return[w-r+Math.cos(a)*r,r+Math.sin(a)*r]}d-=q4;
  if(d<w-2*r)return[w-r-d,0];d-=w-2*r;if(d<q4){const a=-TAU/4-d/r;return[r+Math.cos(a)*r,r+Math.sin(a)*r]}d-=q4;
  if(d<h-2*r)return[0,r+d];d-=h-2*r;if(d<q4){const a=-Math.PI-d/r;return[r+Math.cos(a)*r,h-r+Math.sin(a)*r]}d-=q4;return[r+d,h]}
const POWER=(195-46+72+844-92-(287-12-46))/per,hues=[BLUE,'120,205,255',BLUE,'112,120,255','58,140,255','170,225,255'];
function edge(t,level,a,o={}){
  const N=340;c.globalCompositeOperation='lighter';
  for(let i=0;i<N;i++){const q=i/N;let v=a;const [px,py]=rim(q);
    if(o.run!==undefined){const up=((q-POWER)%1+1)%1,down=1-up,f=up<1-POWER?up/(1-POWER):down/POWER,run=o.run,head=run*1.25,tail=head-.55-(run>.8?0:.3);v*=clamp((head-f)*7)*clamp((f-tail)*3.2)}
    if(o.side)v*=clamp(1.05-px/210)*clamp(1.5-Math.abs(py-422)/300);
    if(v<.01)continue;const n=.55+.45*Math.sin(q*TAU*3+t*1.6)*Math.sin(q*TAU*2-t*1.1+1),col=o.warm?AMBER:hues[Math.floor((q*6+t*.12)%6+6)%6],r=13+20*n+30*level*n;
    glow(px,py,r,col,v*(.075+.11*n));glow(px,py,8,o.warm?AMBER:SKY,v*(.14+.16*n))}
  c.globalCompositeOperation='source-over';
}
/* tasks around the camera: an arc for each, a dot for each finished step, and a pulsing one for the step it is on */
function camera(list,t,a){
  const n=list.length,x=195,y=32,r=25;if(!n)return;dot(x,y,31,'6,12,22',.92*a);
  list.forEach((k,i)=>{const gap=.2,a0=-TAU/4+i*TAU/n+gap/2,a1=-TAU/4+(i+1)*TAU/n-gap/2,warm=k.kind==='ask';c.lineCap='round';
    c.strokeStyle=`rgba(${warm?AMBER:BLUE},${.55*a})`;c.lineWidth=1.6;c.beginPath();c.arc(x,y,r,a0,a1);c.stroke();
    for(let j=0;j<=k.did;j++){const w=a0+(a1-a0)*(j+.5)/Math.max(4.2,k.did+1),X=x+Math.cos(w)*r,Y=y+Math.sin(w)*r,live=j===k.did,pu=.5+.5*Math.sin(t*4+i);glow(X,Y,live?9+3*pu:7,warm?AMBER:SKY,a);dot(X,Y,live?2.2+pu:2.5,warm?AMBER:ICE,a)}});
}
function phone(dt,t,level){
  const m=part('phone'),g=F.g,s=since,at=val(m.orb,s),late=m.run&&s<.95&&!still.matches;
  const pose={off:[195,915,0],low:[195,712,late?0:60],mid:[195,386,38],cam:[195,32,16],sheet:[195,96,34],peek:[195,800,20]}[at];
  F.ease('x',pose[0],dt,.26);F.ease('y',pose[1],dt,.26);F.ease('R',pose[2],dt,m.run?.2:.26);F.ease('a',m.alpha??1,dt);
  const list=val(m.tasks,s)||[];F.ease('cam',list.length?1:0,dt,.25);if(list.length)F.list=list;if(g.cam>.03&&F.list)camera(F.list,t,g.cam);
  if(m.run&&s<1.9&&!still.matches){const run=clamp(s);edge(t,.5,clamp((1.9-s)*2),{run:run<1?run:1+(s-1)*.9});if(s>.8&&s<1.6)glow(195,mix(844,712,clamp((s-.8)*2.4)),120,BLUE,clamp(1.6-s)*1.2)}
  if(m.pulse)edge(t,.3,.25+.75*(.5+.5*Math.sin(s*TAU*.8))**1.5,{warm:true});
  F.ease('side',val(m.side,s)||0,dt,.25);if(g.side>.02)edge(t,.7,g.side,{side:true});
  put(g.x,g.y,g.R,g.a*clamp((905-g.y)/40));
  if(m.keys){const n=m.keys.length;[...F.ui.querySelectorAll('.key')].forEach((b,i)=>{const X=14+42+i*(362-84)/(n-1),Y=844-276;c.strokeStyle=`rgba(${SKY},.7)`;c.lineWidth=1.5;for(let j=0;j<3;j++){c.beginPath();c.moveTo(g.x,g.y-g.R*.6);c.bezierCurveTo(g.x+(X-g.x)*.3+j*5,g.y-g.R-34,X+(j-1)*9,Y+64,X,Y+2);c.stroke()}})}
  if(typeof m.html==='function'){const h=m.html(s);if(F.h!==h){F.h=h;F.ui.innerHTML=h}}
  F.ui.querySelectorAll('.w').forEach((e,i)=>e.classList.toggle('on',still.matches||i<(s-(m.from||0))*(m.rate||4)));
  const text=val(m.chip,s)||'';let chip=F.ui.querySelector('.chip');if(text&&!chip){chip=document.createElement('div');chip.className='chip in';F.ui.append(chip)}if(chip){chip.hidden=!text;if(chip.textContent!==text)chip.textContent=text}
  const v=val(m.vol,s);let bar=F.ui.querySelector('.vol');if(v!=null&&!bar){bar=document.createElement('div');bar.className='vol in';bar.innerHTML='<i></i>';F.ui.append(bar)}if(bar)bar.firstChild.style.height=(v||0)*100+'%';
}

/* ---------- moving through the design ---------- */
function enter(){
  since=0;
  if(where!=='phone'){const m=part('pc');cap._h=null;cap.innerHTML=typeof m.cap==='function'?'':m.cap||'';more.innerHTML=m.panel?`<section class="panel in">${m.panel}</section>`:m.keys?m.keys.map(k=>`<button type="button" class="key">${key(k)}</button>`).join(''):''}
  if(where!=='pc'){const m=part('phone');F.h=null;F.ui.innerHTML=(typeof m.html==='function'?'':m.html||'')+(m.keys?`<div class="phonekeys in">${m.keys.map(k=>`<button type="button" class="key">${key(k)}</button>`).join('')}</div>`:'');
    const so=$('.soft'),ve=$('.veil'),half=m.soft==='half',on=!!m.soft;so.style.opacity=on?1:0;if(on){const k=half?'linear-gradient(transparent 22%,#000 58%)':'none';so.style.maskImage=so.style.webkitMaskImage=k}
    ve.style.background=half?'linear-gradient(transparent 28%,rgb(5 10 20/.66) 60%)':'rgb(5 10 20/.42)';ve.style.opacity=on?1:0;$('.home').classList.toggle('locked',!!m.locked)}
  if(where==='both')$('#w1').classList.remove('plan');
  document.querySelectorAll('.yn button').forEach(b=>b.onclick=()=>next());
  const go={Type:'typing',Conversation:'talk',Settings:'settings'};document.querySelectorAll('.key').forEach(b=>b.onclick=()=>{const id=go[b.textContent];if(id&&!jump(where,id))next();else playing=false,bar()});
  if(still.matches)since=now().secs*.7;
  bar();
}
const flat=()=>MOMENTS[where].flatMap(([,l],g)=>l.map((m,i)=>[g,i]));
function step(d){const l=flat(),i=l.findIndex(([g,k])=>g===grp&&k===mom);[grp,mom]=l[(i+d+l.length)%l.length];name();enter()}
const next=()=>step(1);
function jump(w,id){for(let g=0;g<MOMENTS[w].length;g++){const i=MOMENTS[w][g][1].findIndex(m=>m.id===id);if(i>=0){const moved=w!==where;where=w;grp=g;mom=i;if(moved)frameUp();name();enter();return true}}return false}
function name(){const n=where+'-'+now().id;if(location.hash.slice(1)!==n)history.replaceState(null,'','#'+n)}
function read(){const [w,...r]=location.hash.slice(1).split('-');where='';if(!(MOMENTS[w]&&jump(w,r.join('-'))))jump('pc','quiet')}
function frameUp(){
  $('#stage').className=where==='both'?'both':'';$('#pc').hidden=where==='phone';$('#phone').hidden=where==='pc';ox=oy=0;
  for(const id in nerves){nerves[id].el.remove();delete nerves[id]}
  Object.assign(P.g,{R:0});Object.assign(F.g,{x:195,y:915,R:0});size();P.g.x=P.W/2;P.g.y=P.H*.41;
}
function seg(id,list,on,f){const el=$(id);el.innerHTML=list.map((l,i)=>`<button type="button" aria-pressed="${i===on}">${l}</button>`).join('');[...el.children].forEach((b,i)=>b.onclick=()=>f(i))}
function bar(){
  const W=['pc','phone','both'];
  seg('#where',['PC','Phone','Both'],W.indexOf(where),i=>jump(W[i],MOMENTS[W[i]][0][1][0].id));
  seg('#groups',MOMENTS[where].map(x=>x[0]),grp,i=>{jump(where,MOMENTS[where][i][1][0].id)});$('#groups').hidden=where==='both';
  seg('#moments',MOMENTS[where][grp][1].map(x=>x.label),mom,i=>{playing=false;mom=i;name();enter()});
  $('#about').textContent=now().about;$('#play').textContent=playing?'Pause':'Play all';$('#back').textContent=white?'Dark screen behind':'White screen behind';$('#back').hidden=where==='phone';
}
$('#play').onclick=()=>{playing=!playing;bar()};
$('#back').onclick=()=>{white=!white;desk();bar()};
addEventListener('hashchange',read);

/* size */
function size(){
  const r=$('#stage').getBoundingClientRect(),dpr=Math.min(devicePixelRatio||1,1.5),pcEl=$('#pc'),ph=$('.body');let kp=1,kf=1;
  if(where==='both'){const tall=r.width<760,h=r.height-48;
    if(tall){kp=Math.min((r.width-40)/1310,h*.5/830);kf=Math.min((h-830*kp-14)/872,.62);pcEl.style.transform=`translate(${(r.width-1280*kp)/2}px,${24+14*kp}px) scale(${kp})`;ph.style.transform=`translate(${r.width/2-207*kf}px,${24+830*kp+14}px) scale(${kf})`}
    else{kf=Math.min(1,h/872,r.width*.26/414);kp=Math.min(h/832,(r.width-60-414*kf-40)/1312);const all=1312*kp+40+414*kf,l=(r.width-all)/2;pcEl.style.transform=`translate(${l+16*kp}px,${(r.height-800*kp)/2}px) scale(${kp})`;ph.style.transform=`translate(${l+1312*kp+40}px,${(r.height-868*kf)/2}px) scale(${kf})`}
    ph.style.left=ph.style.top='0';ph.style.transformOrigin='0 0';P.W=1280;P.H=800}
  else{pcEl.style.transform='';kf=Math.min(1,(r.height-28)/868,(r.width-28)/420);ph.style.left=ph.style.top='50%';ph.style.transformOrigin='';ph.style.transform=`translate(-50%,-50%) scale(${kf})`;P.W=r.width;P.H=r.height}
  F.W=390;F.H=844;for(const [h,k] of[[P,Math.max(.75,kp)*dpr],[F,Math.max(.8,kf)*dpr*1.15]]){h.k=k;h.cv.width=Math.round(h.W*k);h.cv.height=Math.round(h.H*k)}
}
const ro=new ResizeObserver(()=>size());ro.observe($('#stage'));

/* you can drag the orb on the PC */
let drag=null;const pcEl=$('#pc');
pcEl.addEventListener('pointerdown',e=>{if(where!=='pc'||e.target.closest('button,input,select,.panel'))return;const r=$('#stage').getBoundingClientRect();if(Math.hypot(e.clientX-r.left-P.g.x-ox,e.clientY-r.top-P.g.y-oy)<P.g.R*1.3+12){drag=[e.clientX-ox,e.clientY-oy];pcEl.setPointerCapture(e.pointerId);e.preventDefault()}});
pcEl.addEventListener('pointermove',e=>{if(!drag)return;ox=clamp(e.clientX-drag[0],-P.W*.4,P.W*.4);oy=clamp(e.clientY-drag[1],-P.H*.32,P.H*.4)});
for(const n of['pointerup','pointercancel'])pcEl.addEventListener(n,()=>drag=null);

/* what lies behind */
const CODE=`import asyncio
from pathlib import Path

DATA = Path("weather")   # one file per station

async def read(station):
    """Load one station's readings, newest first."""
    rows = (DATA / f"{station}.csv").read_text().splitlines()
    return [parse(row) for row in reversed(rows) if row]

def parse(row):
    when, temp, rain = row.split(",")
    return {"when": when, "temp": float(temp), "rain": float(rain)}

async def main():
    stations = sorted(p.stem for p in DATA.glob("*.csv"))
    found = await asyncio.gather(*(read(s) for s in stations))
    for station, rows in zip(stations, found):
        wettest = max(rows, key=lambda r: r["rain"])
        print(f"{station:12} {wettest['when']}  {wettest['rain']:5.1f} mm")

    # warn about stations that went silent
    for station, rows in zip(stations, found):
        if len(rows) < 24:
            print("missing hours:", station, 24 - len(rows))

if __name__ == "__main__":
    asyncio.run(main())`;
const LOG=`$ python stations.py
harbour      14 Oct   31.2 mm
hill         02 Nov   44.8 mm
mill         14 Oct   27.5 mm
old bridge   21 Sep   19.0 mm
reservoir    02 Nov   52.6 mm

missing hours: mill 3
missing hours: hill 1

$ `;
const PAPER=`<h2>Rain in the valley</h2><p>The autumn was wetter than the summer, but not evenly so. The hill station measured almost twice as much rain as the old bridge, although they stand only six kilometres apart.</p><p>Most of the water fell on a handful of days. On the second of November the reservoir took more than fifty millimetres between breakfast and dark, and the mill road was closed until the next afternoon.</p><p>The readings have gaps. The mill lost three hours in October, when its battery ran flat, and one hour is missing on the hill. Neither changes the picture, as both fell on dry days.</p><p>For the coming spring it would help to move the bridge station out from under the trees. It has read low in every season so far, and the leaves are the likely reason.</p><p>The figures for each month are in the table on the next page, together with the days on which more than twenty millimetres fell.</p>`;
const esc=s=>s.replace(/&/g,'&amp;').replace(/</g,'&lt;');
const paint=s=>esc(s).replace(/(#.*$)|("""[^]*?"""|f?"[^"\n]*")|\b(import|from|async|await|def|return|for|in|if|lambda|not)\b/gm,(m,a,b,k)=>a?`<span class="c">${a}</span>`:b?`<span class="s">${b}</span>`:`<span class="k">${k}</span>`);
function desk(){
  $('#pc').className=white?'white':'dark';const [a,b]=[$('#w1'),$('#w2')];
  a.children[0].textContent=white?'Rain in the valley':'stations.py';b.children[0].textContent=white?'Notes':'Terminal';
  a.children[1].innerHTML=white?`<article>${PAPER}</article>`:`<pre>${paint(CODE)}</pre>`;
  b.children[1].innerHTML=white?'<article><p>Ask for the bridge readings.</p><p>Table on page two needs a title.</p><p>Photo of the closed road?</p></article>':`<pre>${esc(LOG)}</pre>`;
}
$('.task').innerHTML=['#e9a05f','#d9d4e4','#7c6bd6','#4f9d8b','#d0607a','#5b88c9'].map(k=>`<i style="background:${k}"></i>`).join('');
const ICON=['M4 7h16v11H4zM4 7l8 6 8-6','M5 5h14v10H11l-4 4v-4H5z','M12 21s7-6.5 7-11a7 7 0 0 0-14 0c0 4.500 7 11 7 11zM12 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4','M4 6h16v14H4zM4 10h16M8 3v4M16 3v4','M9 18V6l10-2v12M9 18a2.500 2.500 0 1 1-5 0 2.500 2.500 0 0 1 5 0M19 16a2.500 2.500 0 1 1-5 0 2.500 2.500 0 0 1 5 0','M4 19l5-7 4 5 3-4 4 6zM15 8h.1','M5 4h14v16H5zM8 9h8M8 13h8M8 17h5','M12 4v8l5 3M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0'];
const TINT=['#d2604d','#4d9d6c','#dd9a3f','#5a78c8','#b14f86','#3f93a5','#8b6bc4','#59616f'];
const icon=i=>`<i style="background:${TINT[i%8]}"><svg viewBox="0 0 24 24"><path d="${ICON[i%8]}"/></svg></i>`;
const HOME=`<svg class="wall" viewBox="0 0 390 844" preserveAspectRatio="none"><defs><linearGradient id="dawn" x2="0" y2="1"><stop stop-color="#24345c"/><stop offset=".55" stop-color="#c77b6d"/><stop offset="1" stop-color="#f0b885"/></linearGradient></defs><path fill="url(#dawn)" d="M0 0h390v844H0z"/><circle cx="285" cy="390" r="44" fill="#ffe3b8"/><path fill="#8f4f62" d="M0 470c80-60 130-20 200-40s120-50 190-10v424H0z"/><path fill="#5a3450" d="M0 560c90-40 150 30 230 0s110-30 160-10v294H0z"/><path fill="#2f2140" d="M0 670c110-40 220 40 390-10v184H0z"/></svg><div class="clock">9:24</div><div class="day">Sunday, 27 December</div><div class="apps">${[0,1,2,3,4,5,6,7].map(icon).join('')}</div><div class="apps dock">${[1,4,2,5].map(icon).join('')}</div>`;
$('.home').innerHTML=HOME;$('.soft').innerHTML='<div>'+HOME.replaceAll('dawn','dawn2')+'</div>';

const PLAN='<h2>10K training plan</h2><p>Week one: three easy runs of 25 minutes, with a rest day after each.</p><p>Week two: the same, and the Sunday run grows to 35 minutes.</p><p>Week three: one of the runs gets six short hills.</p>';
$('.home').insertAdjacentHTML('beforeend','<div class="lock"><b>9:24</b><span>Sunday, 27 December</span></div>');
document.head.insertAdjacentHTML('beforeend','<style>.lock{display:none}.locked .lock{display:block}.locked .apps,.locked .clock,.locked .day{display:none}</style>');

/* every frame */
let last=performance.now(),lastDraw=0,plan=false;
function tick(dt,t,level){
  if(where!=='phone'){c=P.c??=P.cv.getContext('2d');c.setTransform(P.k,0,0,P.k,0,0);c.clearRect(0,0,P.W,P.H);pc(dt,t,level);
    const open=where==='both'&&!!val(now().pc.doc,since);if(open!==plan){plan=open;if(open){$('#w1').children[0].textContent='Training plan';$('#w1').children[1].innerHTML=`<article style="background:#fff;color:#23272e;height:760px">${PLAN}</article>`}else desk()}}
  else if(plan){plan=false;desk()}
  if(where!=='pc'){c=F.c??=F.cv.getContext('2d');c.setTransform(F.k,0,0,F.k,0,0);c.clearRect(0,0,390,844);phone(dt,t,level)}
}
function frame(ms){
  requestAnimationFrame(frame);
  const calmLook=look==='idle',fps=calmLook?30:60;if(ms-lastDraw<1000/fps-4)return;
  const dt=clamp((ms-last)/1000,0,.1);last=lastDraw=ms;if(!still.matches)since+=dt;
  if(playing&&since>now().secs)next();
  const level=drawOrb(still.matches?4000:ms,still.matches?.016:dt);tick(still.matches?9:dt,still.matches?4:ms/1000,level);
}
desk();read();requestAnimationFrame(frame);
window.__demo={at(id,sec){playing=false;const [w,...r]=id.split('-');jump(w,r.join('-'));const to=sec;for(since=Math.max(0,to-3);since<to;since+=.03)tick(.03,since,.5)},ids:()=>Object.entries(MOMENTS).flatMap(([w,g])=>g.flatMap(([,l])=>l.map(m=>w+'-'+m.id)))};
}
