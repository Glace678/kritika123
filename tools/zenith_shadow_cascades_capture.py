"""【模块职责】从真实工坊控制项与 WebGL 调用捕获阴影轨迹和逐像素亮度。
【上游入口与下游输出】固定本机沙箱和第一方冻结工坊，写独立近远级联见证。
【线程模型与不变量】仅读原网页、程序和回环，只观察 WebGL 函数，隔离对照用新浏览上下文。
【安全修改指南】禁止无沙箱、禁止使用外部页面；不能把工坊视为原版游戏渲染。
"""
import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import sys
from threading import Thread


WATCH = """() => {
  const p=WebGL2RenderingContext.prototype, names=new WeakMap();
  const get=p.getUniformLocation;
  p.getUniformLocation=function(program,name){
    const loc=get.call(this,program,name);
    if(loc && this.canvas.id==='shadow-canvas') names.set(loc,name);
    return loc;
  };
  let state={};
  for(const key of ['uniform2f','uniform1i','uniform1f']){
    const old=p[key];
    p[key]=function(loc,...values){
      if(names.has(loc))state[names.get(loc)]=values;
      return old.call(this,loc,...values);
    };
  }
  const pairs=[['drawElements','D'],['drawArrays','G']];
  for(const [key,role] of pairs){
    const old=p[key];
    p[key]=function(...args){
      if(this.canvas.id==='shadow-canvas'){
        window.shadowDraws.push([role,args.slice(0,3),[...this.getParameter(this.VIEWPORT)],
           Number(Boolean(this.getParameter(this.FRAMEBUFFER_BINDING))),state.cameraShift,state.lightSlope,
           state.snapMap,state.level]);
      }
      return old.apply(this,args);
    };
  }
  window.shadowDraws=[];
}"""

READ = """() => {
  const gl=document.querySelector('#shadow-canvas').getContext('webgl2');
  const rgba=new Uint8Array(128*64*4), grey=new Uint8Array(128*64);
  gl.readPixels(0,0,128,64,gl.RGBA,gl.UNSIGNED_BYTE,rgba);
  if(gl.getError()) throw Error('shadow readback error');
  for(let i=0;i<grey.length;i++){
    const p=i*4; grey[i]=rgba[p];
    if(rgba[p+1]!==grey[i]||rgba[p+2]!==grey[i]||rgba[p+3]!==255) throw Error('not opaque grey');
  }
  return [btoa(String.fromCharCode(...grey)),window.shadowDraws.splice(0)];
}"""

TRAVEL = """async ([start,seed,count]) => {
  const run=(""" + READ + """);
  const x=document.querySelector('#shadow-x'),y=document.querySelector('#shadow-y');
  const images=new Uint8Array(count*8192), draws=[];
  for(let i=0;i<count;i++){
    const tick=start+i;
    x.value=(-.112+.226*tick/999).toFixed(6);
    y.value=(.081*Math.sin(tick*.021 + seed*.033)).toFixed(6);
    window.shadowDraws.length=0;
    x.dispatchEvent(new Event('input',{bubbles:true}));
    const [raw,frame]=run();
    images.set(Uint8Array.from(atob(raw),v=>v.charCodeAt(0)),i*8192);
    draws.push(frame);
  }
  const zipped=await new Response(new Blob([images]).stream().pipeThrough(new CompressionStream('gzip'))).arrayBuffer();
  const bytes=new Uint8Array(zipped), blocks=[];
  for(let i=0;i<bytes.length;i+=8192)blocks.push(String.fromCharCode(...bytes.subarray(i,i+8192)));
  return [btoa(blocks.join('')),draws];
}"""


def open_page(browser, base, empty=False):
    context = browser.new_context()
    responses = {}
    errors = []
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("(" + WATCH + ")()")

    def route(request):
        url = request.request.url
        if not url.startswith(base + "/"):
            errors.append("foreign resource")
            return request.abort()
        name = url.removeprefix(base)
        if name not in ("/zenith/sample", "/zenith/shadow-source"):
            return request.continue_()
        response = request.fetch()
        payload = response.body()
        responses[name] = sha256(payload).hexdigest()
        if not empty or name != "/zenith/sample":
            return request.fulfill(response=response)
        data = response.json()
        mesh = data["source"]
        for field in ("positions", "indices", "normals", "oct", "uv"):
            mesh[field] = []
        mesh.update(triangles=0, vertices=0)
        return request.fulfill(response=response, json=data)

    context.route("**/*", route)
    page.goto(base + "/zenith")
    from playwright.sync_api import expect
    expect(page.locator("#status")).to_contain_text("预览已就绪")
    page.get_by_text("双级联地面阴影预览").click()
    page.locator("#shadow-open").check()
    expect(page.locator("#shadow-canvas")).to_be_visible()
    return context, page, responses, errors


def trajectory(page, target, seed):
    trace = []
    with target.open("xb") as stream:
        for start in range(0, 1000, 100):
            payload, draws = page.evaluate(TRAVEL, [start, seed, 100])
            stream.write(base64.b64decode(payload, validate=True))
            trace.extend(draws)
    return trace


def light_control(page, target):
    page.locator("#shadow-snap").check()
    page.evaluate("window.shadowDraws.length=0; "
                  "document.querySelector('#shadow-x').dispatchEvent(new Event('input'))")
    before, first = page.evaluate(READ)
    page.locator("#shadow-slope").press("End")
    after, last = page.evaluate(READ)
    with target.open("xb") as out:
        out.write(base64.b64decode(before, validate=True) + base64.b64decode(after, validate=True))
    return [first, last]


def capture(browser, base, args):
    context, page, responses, errors=open_page(browser, base)
    snap=trajectory(page, args.output / (args.tag + "-snap.gz"), args.seed)
    page.locator("#shadow-snap").uncheck()
    floating=trajectory(page, args.output / (args.tag + "-float.gz"), args.seed)
    light=light_control(page, args.output / (args.tag + "-light.bin"))
    context.close()
    blank, page, _, errors_empty=open_page(browser, base, True)
    payload, draws=page.evaluate(READ)
    (args.output / (args.tag + "-empty.bin")).write_bytes(base64.b64decode(payload, validate=True))
    blank.close()
    if errors or errors_empty:
        raise RuntimeError("browser route errors: " + str(errors + errors_empty))
    return dict(browser=browser.version, source_responses=responses, snap=snap, floating=floating,
                light=light, empty=draws, challenge=args.challenge)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ("client", "browser", "output"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--tag", choices=("one", "two", "three"), required=True)
    cli.add_argument("--seed", type=float, required=True)
    cli.add_argument("--challenge", required=True)
    args=cli.parse_args()
    sys.path.insert(0, str(args.client / "model_viewer_upgrade"))
    from p9_workshop import server
    from playwright.sync_api import sync_playwright
    with server() as app, sync_playwright() as engine:
        worker=Thread(target=app.serve_forever, daemon=True)
        worker.start()
        base=f"http://127.0.0.1:{app.server_port}"
        try:
            switches=["--disable-background-networking", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            with engine.chromium.launch(executable_path=str(args.browser), headless=True,
                                        chromium_sandbox=True, args=switches) as browser:
                result=capture(browser, base, args)
            result["seed"]=args.seed
            with (args.output / (args.tag + "-draws.json")).open("x", encoding="utf-8") as out:
                json.dump(result, out, separators=(",", ":"))
        finally:
            app.shutdown()
            worker.join(timeout=5)


if __name__=="__main__":
    main()
