'use strict';
const mix=(a,b,f)=>a.map((x,i)=>x*(1-f)+b[i]*f);
const norm=a=>{const length=Math.hypot(...a);return a.map(x=>x/length)};
function sample(track,t){
    const i=track.times.findIndex(x=>x>=t),v=track.values;
    if(i<0)return v[v.length-1];
    if(i===0)return v[0];
    let u=(t-track.times[i-1])/(track.times[i]-track.times[i-1]);
    if(track.path!=='rotation')return mix(v[i-1],v[i],u);
    const a=v[i-1],b=v[i],angle=Math.acos(Math.min(1,Math.max(0,a.reduce((s,x,j)=>s+x*b[j],0))));
    if(angle<1e-5)return norm(mix(a,b,u));
    return norm(a.map((x,j)=>x*Math.sin((1-u)*angle)+b[j]*Math.sin(u*angle)));
}
const point=(m,p)=>[0,1,2].map(i=>p[0]*m[i]+p[1]*m[i+4]+p[2]*m[i+8]+m[i+12]);
function pose(doc,sec,bone){
    const bones=doc.bones.map(x=>({...x})), output=[];
    const clip=doc.animations?.[0];
    if(clip)for(const t of clip.tracks)bones[t.bone][t.path]=sample(t,sec);
    function apply(i,p){
        const b=bones[i], [x,y,z,w]=b.rotation, s=b.scale||[1,1,1], l=b.translation||[0,0,0];
        const [a,c,d]=p.map((v,k)=>v*s[k]);
        const u=2*(y*d-z*c),v=2*(z*a-x*d),q=2*(x*c-y*a);
        const local=[a+w*u+y*q-z*v+l[0],c+w*v+z*u-x*q+l[1],d+w*q+x*v-y*u+l[2]];
        return b.parent<0?local:apply(b.parent,local);
    }
    for(const a of doc.primitives){
        const vertices=a.positions.map((p,i)=>{
            let xyz=[0,0,0],heat=0,total=0;
            a.weights[i].forEach((w,j)=>{
                if(!w)return;
                const k=a.palette[a.joints[i][j]];
                const end=apply(k,point(bones[k].inverseBindMatrix,p));
                total+=w;if(k===bone)heat+=w;
                xyz=xyz.map((e,m)=>e+w*end[m]);
            });
            return [...xyz.map(x=>x/total),...mix([.18,.77,.91],[1,.37,.16],heat/total)];
        });
        for(const k of a.indices) output.push(vertices[k]);
    }
    return output;
}
class Ripple {
    constructor(n=84){
        this.n=n;this.a=new Float32Array(n*n);this.b=new Float32Array(n*n);
    }
    impulse(x,y){
        const n=this.n,i=1+Math.round((n-3)*Math.max(0,Math.min(1,x))),
              j=1+Math.round((n-3)*Math.max(0,Math.min(1,y)));
        this.a[i+n*j]=.22;
    }
    step(){
        const {a,b,n}=this;
        for(let j=1;j<n-1;j++)for(let i=1;i<n-1;i++){
            const k=i+n*j;
            b[k]=(2*a[k]-b[k]+.37*(a[k-1]+a[k+1]+a[k-n]+a[k+n]-4*a[k]))*.992;
        }
        this.a=b;this.b=a;
    }
}
function start(){
    const $=s=>document.querySelector(s), can=$('canvas'),gl=can.getContext('webgl',{antialias:true});
    if(!gl){$('#notice').textContent='没有 WebGL 上下文，未启动实时预览。';return;}
    const pr=gl.createProgram();
    for(const [mode,code] of [
        [gl.VERTEX_SHADER,'attribute vec3 p,c;varying vec3 col;void main(){gl_Position=vec4(p.x*.536,p.y,p.z*.25,1.);gl_PointSize=5.;col=c;}'],
        [gl.FRAGMENT_SHADER,'precision mediump float;varying vec3 col;void main(){gl_FragColor=vec4(col,1.);}']]){
        let sh=gl.createShader(mode);gl.shaderSource(sh,code);gl.compileShader(sh);
        if(!gl.getShaderParameter(sh,gl.COMPILE_STATUS))throw Error(gl.getShaderInfoLog(sh));
        gl.attachShader(pr,sh);
    }
    gl.linkProgram(pr);if(!gl.getProgramParameter(pr,gl.LINK_STATUS))throw Error(gl.getProgramInfoLog(pr));
    gl.useProgram(pr);gl.bindBuffer(gl.ARRAY_BUFFER,gl.createBuffer());gl.enable(gl.DEPTH_TEST);
    for(const [name,off] of [['p',0],['c',12]]){
        let id=gl.getAttribLocation(pr,name);gl.enableVertexAttribArray(id);
        gl.vertexAttribPointer(id,3,gl.FLOAT,false,24,off);
    }
    let running=true,last=0,t=0,scene='rig',duration=2,doc=null,focus=[0,1,0],scale=.7,hit=[0,0],wave=new Ripple();
    wave.impulse(.45,.55);
    function load(d){
        doc=d;t=0;
        const low=[Infinity,Infinity,Infinity],high=low.map(x=>-x);
        for(const a of d.primitives)for(const p of a.positions)p.forEach((x,i)=>{
            low[i]=Math.min(low[i],x);high[i]=Math.max(high[i],x);
        });
        focus=mix(low,high,.5);scale=1.45/Math.max(.01,...high.map((x,i)=>x-low[i]));
        $('#joint').replaceChildren(...doc.bones.map((b,i)=>new Option(b.name,String(i))));
        $('#joint').value=String(Math.min(1,doc.bones.length-1));
        duration=Math.max(.01,...(d.animations?.[0]?.tracks||[]).map(c=>c.times[c.times.length-1]));
    }
    async function post(url,d){
        const resp=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});
        if(!resp.ok)throw Error('文件不支持或绑定数据未通过校验');
        return resp;
    }
    fetch('/sample').then(x=>x.json()).then(load);
    $('#file').onchange=async e=>{
        try{const f=e.target.files[0];if(!f||f.size>4194304)throw Error('限 4 MiB 以内的 JSON');
            const res=await post('/audit',JSON.parse(await f.text()));load((await res.json()).document);
            $('#notice').textContent='已通过校验。预览第一段动画，导出包含全部片段。';
        }catch(err){$('#notice').textContent=err.message}
    };
    $('#save').onclick=async()=>{
        if(!doc)return;
        const blob=await (await post('/export',doc)).blob(),a=document.createElement('a');
        a.href=URL.createObjectURL(blob);a.download='rig.glb';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
    };
    $('#play').onclick=()=>{running=!running;$('#play').textContent=running?'暂停':'播放'};
    $('#time').oninput=e=>t=+e.target.value*period();
    function period(){return scene==='rig'?duration:scene==='hit'?1.1:6}
    document.querySelectorAll('[data-scene]').forEach(el=>el.onclick=()=>{
        document.querySelectorAll('[data-scene]').forEach(b=>b.setAttribute('aria-pressed',String(b===el)));
        scene=el.dataset.scene;t=0;
    });
    can.onpointerdown=e=>{
        const x=e.offsetX/can.clientWidth,y=e.offsetY/can.clientHeight;
        if(scene==='water')wave.impulse((x-.5)*1.22+.5,(y-.5)*1.48+.5);
        if(scene==='hit'){hit=[(x-.5)*3.73,1-2*y];t=0}
    };
    function update(ms){
        const delta=Math.max(0,Math.min(.05,(ms-last)*.001));last=ms;
        if(running)t=(t+delta*Number($('#rate').value))%period();
        $('#time').value=t/period();$('#clock').textContent=t.toFixed(2)+' s';
        let out=[],mode=gl.TRIANGLES;
        if(scene==='rig'&&doc){
            out=pose(doc,t,+$('#joint').value).map(([x,y,z,...color])=>
                [(x-focus[0]+.25*(z-focus[2]))*scale,(y-focus[1])*scale,(z-focus[2])*scale,...color]);
        }else if(scene==='water'||scene==='cloth'){
            const water=scene==='water',n=water?wave.n:43;
            if(water&&running)wave.step();
            const mesh=[];
            for(let j=0;j<n;j++)for(let i=0;i<n;i++){
                const a=i/(n-1),b=j/(n-1),q=i+j*n;
                if(water){
                    const y=wave.a[q],slope=i>0?y-wave.a[q-1]:0,shine=Math.min(1,Math.abs(15*slope));
                    mesh.push([(a-.5)*3.05,(.5-b)*1.35+y,b,...mix([.05,.32+.12*b,.47],[.67,1,.97],shine)]);
                }else{
                    const f=Math.sin(6*a-5*t+3*b)*a;
                    mesh.push([(a-.5)*2.7,(.5-b)*1.3+.14*f-.1*a,a*f,
                        .35+.3*f,.53+.25*f,.92-.18*b]);
                }
                if(i&&j)out.push(mesh[q-n-1],mesh[q-1],mesh[q],mesh[q-n-1],mesh[q],mesh[q-n]);
            }
        }else if(scene==='hit'){
            mode=gl.POINTS;
            for(let i=0;i<180;i++){
                const a=i*2.39996,v=(.22+1.3*((i*43)%101)/100)*Math.min(1,t*2.7);
                out.push([hit[0]+Math.cos(a)*v,hit[1]+Math.sin(a)*v-.9*t*t,0,1-t*.8,.85*(1-t),.2]);
            }
        }
        gl.clearColor(.035,.075,.125,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
        gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(out.flat()),gl.DYNAMIC_DRAW);
        gl.drawArrays(mode,0,out.length);requestAnimationFrame(update);
    }
    requestAnimationFrame(update);
}
if(typeof module!=='undefined')module.exports={sample,pose,Ripple};else start();
