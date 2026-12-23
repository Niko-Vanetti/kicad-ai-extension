// Animación de Trace PCB. Tiempos, curvas y distancias de TraceGlyph (TraceAgent, licencia MIT),
// llevados a escala de esta marca: el cohete es aquí la vía ámbar.
const K=0.37, WIDTH=46, VIA={x:388,y:154,r:29,w:26};
const RIGHT=[[424,262],[424,322],[376,370],[340,370],[306,336]];
const LEFT=[[206,236],[172,202],[136,202],[88,250],[88,322],[136,370],[172,370],[388,154]];
const LINK=110*K, RUN=330*K, LAUNCH=190*K, FLY=150*K, BEAM=560*K;
const T={draw:2.3,fade:1/3,sweep:2.8,rest:.5,hold:.4,erase:1.35,gap:.3};
const ease=x=>x<.5?4*x*x*x:1-(-2*x+2)**3/2, c01=x=>Math.max(0,Math.min(1,x));
// Esquinas de 45 grados con radio, como una pista bien trazada.
function measure(p,r=9){
  const q=[p[0]];
  for(let i=1;i<p.length-1;i++){const [a,b,c]=[p[i-1],p[i],p[i+1]];const u=(m,n)=>{const d=Math.hypot(n[0]-m[0],n[1]-m[1]);const k=Math.min(r,d/2)/d;return [m[0]+(n[0]-m[0])*k,m[1]+(n[1]-m[1])*k]};
    const s=u(b,a),e=u(b,c);for(let j=0;j<=12;j++){const t=j/12;q.push([0,1].map(z=>(1-t)**2*s[z]+2*t*(1-t)*b[z]+t*t*e[z]))}}
  q.push(p[p.length-1]);const l=[0];for(let i=1;i<q.length;i++)l.push(l[i-1]+Math.hypot(q[i][0]-q[i-1][0],q[i][1]-q[i-1][1]));
  return {q,l,length:l[l.length-1],at(s){s=Math.max(0,Math.min(this.length,s));let i=1;while(i<l.length-1&&l[i]<s)i++;const k=(s-l[i-1])/((l[i]-l[i-1])||1);return [0,1].map(z=>q[i-1][z]+(q[i][z]-q[i-1][z])*k)}};
}
const R=measure(RIGHT),L=measure(LEFT),OFF=R.length+LINK,END=OFF+L.length-VIA.r; // bajo el aire que rodea a la vía
const rest={from:0,to:END,via:1,pop:1,fly:0,head:0,at:END,beam:null,beamVia:0};
const drawing=(s,h)=>({...rest,to:s,via:c01((s-(END-RUN*.35))/(RUN*.35)),head:h,at:s});
function beam(t){const s=t/T.sweep*(END+BEAM),k=c01((s-END)/BEAM);if(t>T.sweep)return rest;
  return {...rest,beam:[s-BEAM,Math.min(s,END)],beamVia:s>=END?Math.max(0,1-k*1.6):0,at:Math.min(s,END),head:s<END?1:Math.max(0,1-k*3)}}
function erase(t){const reach=END+LAUNCH,f=ease(c01(t/T.erase))*reach,k=Math.max(0,(f-(END-140*K))/(LAUNCH+140*K));
  return {...rest,from:Math.min(END,f),via:1-Math.max(0,(k-.75)/.25),fly:k*k*FLY}}
const LOOP=T.draw+T.fade+T.sweep+T.rest+T.hold+T.erase+T.gap;
function frame(t){
  if(t<T.draw)return drawing(ease(t/T.draw)*END,1); t-=T.draw;
  if(t<T.fade)return {...rest,head:1-t*3}; t-=T.fade;
  if(t<T.sweep+T.rest)return beam(t); t-=T.sweep+T.rest;
  if(t<T.hold)return rest; t-=T.hold;
  if(t<T.erase)return erase(t);
  return {...rest,from:END,via:0};
}
function part(g,a,b){for(const [p,o] of [[R,0],[L,OFF]]){const s=Math.max(0,a-o),e=Math.min(p.length,b-o);if(e-s<.5)continue;
  g.beginPath();g.moveTo(...p.at(s));p.l.forEach((d,i)=>{if(d>s&&d<e)g.lineTo(...p.q[i])});g.lineTo(...p.at(e));g.stroke()}}
function via(g,f,color){const d=f.fly*Math.SQRT1_2;g.save();g.translate(VIA.x+d,VIA.y-d);const z=.55+.45*ease(c01(f.via));if(!f.fly)g.scale(z,z);g.strokeStyle=color;g.lineWidth=VIA.w;g.globalAlpha*=f.via;g.beginPath();g.arc(0,0,VIA.r,0,7);g.stroke();g.restore()}
function mark(g,f){
  const G=(a,b,c)=>{const q=g.createLinearGradient(80,170,430,400);q.addColorStop(0,a);q.addColorStop(.5,b);q.addColorStop(1,c);return q};
  g.lineCap='round';g.lineJoin='round';
  // Volumen discreto: canto oscuro, cuerpo platino y un brillo fino arriba.
  g.strokeStyle=G('#C9C5BB','#A9A69E','#85837C');g.lineWidth=WIDTH;part(g,f.from,f.to);
  g.save();g.translate(-.8,-1.6);g.strokeStyle=G('#F7F4EE','#D6D3CC','#A9A69F');g.lineWidth=WIDTH-5;part(g,f.from,f.to);g.restore();
  air(g,f);via(g,f,'#F2A93B');
}
// Aire alrededor de la vía, como la separación en una placa.
function air(g,f){if(!f.via)return;g.save();g.globalCompositeOperation='destination-out';g.beginPath();g.arc(VIA.x,VIA.y,50*Math.min(1,f.via*1.4),0,7);g.fill();g.restore()}
let tmp,ink;
function render(g,W,H,t,{scale=2.1,cx=W/2,cy=H/2,glow=true}={}){
  const f=frame(((t%LOOP)+LOOP)%LOOP);
  const canvas=()=>Object.assign(document.createElement('canvas'),{width:W,height:H});
  tmp??=canvas();ink??=canvas();const h=tmp.getContext('2d'),k=ink.getContext('2d');
  const place=c=>{c.translate(cx,cy);c.scale(scale,scale);c.translate(-263,-256)};
  h.clearRect(0,0,W,H);h.save();place(h);mark(h,f);h.restore();
  if(glow){g.save();g.globalAlpha=.16;g.filter=`blur(${12*scale*K*2.4}px)`;g.drawImage(tmp,0,0);g.restore()}
  g.drawImage(tmp,0,0);
  // El pulso de luz, solo sobre la tinta.
  if(f.beam||f.beamVia){
    k.clearRect(0,0,W,H);k.save();place(k);k.lineCap='butt';k.lineJoin='round';k.lineWidth=WIDTH+8;const n=18;
    if(f.beam)for(let i=0;i<n;i++){k.strokeStyle=`rgba(255,243,223,${((i+1)/n)**1.8})`;const w=(f.beam[1]-f.beam[0])/n;part(k,Math.max(0,f.beam[0]+i*w),Math.max(0,f.beam[0]+(i+1)*w))}
    if(f.beamVia)via(k,{...rest,via:f.beamVia},'#FFF3DF');k.restore();
    // Se suaviza y se recorta con la propia marca: la luz no se sale de la tinta.
    h.save();h.globalCompositeOperation='source-in';h.filter=`blur(${10*K*scale}px)`;h.drawImage(ink,0,0);h.restore();
    g.save();g.globalAlpha=.62;g.globalCompositeOperation='screen';g.drawImage(tmp,0,0);g.restore()}
  // La punta luminosa, apagada en el hueco entre los dos trazos.
  if(f.head>0){const d=f.at<R.length?R.length-f.at:f.at>OFF?f.at-OFF:0,v=Math.min(1,d/(70*K))**2,p=f.at<=R.length?R.at(f.at):L.at(f.at-OFF),r=46*K*2.6;
    g.save();place(g);g.globalCompositeOperation='screen';g.globalAlpha=f.head*v;const q=g.createRadialGradient(p[0],p[1],0,p[0],p[1],r);
    q.addColorStop(0,'rgba(255,255,255,.95)');q.addColorStop(.25,'rgba(241,220,180,.55)');q.addColorStop(1,'rgba(217,183,126,0)');g.fillStyle=q;g.beginPath();g.arc(p[0],p[1],r,0,7);g.fill();g.restore()}
}
