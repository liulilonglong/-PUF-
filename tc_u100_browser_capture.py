"""通过浏览器的摄像头接口预览 TC-U100 Pro，并将截图保存到 test。"""

from __future__ import annotations

import json
import secrets
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


OUTPUT_DIR = Path(__file__).resolve().parent.parent / "test"
PAGE = r'''<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TC-U100 Pro 图像采集</title>
<style>
body{font:16px/1.5 "Microsoft YaHei",sans-serif;max-width:900px;margin:30px auto;padding:0 18px;color:#18202d}
h1{font-size:27px;margin-bottom:6px} .hint{color:#526070;margin:0 0 18px}
video{display:block;background:#111;width:100%;max-height:580px;object-fit:contain;border-radius:8px}
button{font:inherit;padding:9px 16px;margin:12px 10px 0 0;cursor:pointer}
button:disabled{opacity:.45;cursor:default}#status{margin-top:16px;white-space:pre-wrap}
</style>
<h1>TC-U100 Pro 图像采集</h1>
<p class="hint">请先关闭 Windows 摄像头设置页和其他采集程序。首次使用时允许浏览器访问摄像头。</p>
<video id="preview" autoplay playsinline muted></video>
<button id="connect">连接 TC-U100 Pro</button><button id="capture" disabled>采集并保存</button>
<p id="status">尚未连接。程序只保存 TC-U100 Pro 的图像。</p>
<script>
const video=document.getElementById('preview'), status=document.getElementById('status');
const connect=document.getElementById('connect'), capture=document.getElementById('capture');
let stream=null;
function stop(){if(stream){stream.getTracks().forEach(t=>t.stop());stream=null}capture.disabled=true}
async function start(){
 stop(); connect.disabled=true; status.textContent='正在查找 TC-U100 Pro…';
 try{
  if(!navigator.mediaDevices?.getUserMedia)throw Error('浏览器不支持摄像头访问');
  let devices=await navigator.mediaDevices.enumerateDevices();
  if(!devices.some(d=>d.kind==='videoinput'&&d.label)){
   // 浏览器首次授权前不会透露设备名称；短暂打开默认设备以取得授权，然后立即关闭。
   const permission=await navigator.mediaDevices.getUserMedia({video:true,audio:false});
   permission.getTracks().forEach(t=>t.stop());
   devices=await navigator.mediaDevices.enumerateDevices();
  }
  const target=devices.find(d=>d.kind==='videoinput'&&d.label.toLowerCase().includes('tc-u100 pro'));
  if(!target)throw Error('未找到 TC-U100 Pro。请检查 USB 连接和浏览器摄像头权限');
  stream=await navigator.mediaDevices.getUserMedia({video:{deviceId:{exact:target.deviceId}},audio:false});
  video.srcObject=stream;await video.play();
  const track=stream.getVideoTracks()[0];
  track.onended=()=>{stop();status.textContent='视频流已断开，请重新连接'};
  capture.disabled=false;
  status.textContent=`已连接 ${track.label} · ${video.videoWidth}×${video.videoHeight}。请确认上方就是要采集的画面。`;
 }catch(e){stop();status.textContent='连接失败：'+e.message}
 finally{connect.disabled=false}
}
connect.onclick=start;
capture.onclick=async()=>{
 if(!stream||!video.videoWidth)return;
 capture.disabled=true;status.textContent='正在保存…';
 try{
  const canvas=document.createElement('canvas');canvas.width=video.videoWidth;canvas.height=video.videoHeight;
  canvas.getContext('2d').drawImage(video,0,0);
  const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/png'));
  if(!blob)throw Error('图像编码失败');
  const response=await fetch('/capture',{method:'POST',headers:{'Content-Type':'image/png','X-Capture-Token':TOKEN},body:blob});
  const result=await response.json();if(!response.ok)throw Error(result.error||'保存失败');
  status.textContent=`已保存：${result.path}（${canvas.width}×${canvas.height}）`;
 }catch(e){status.textContent='保存失败：'+e.message}
 finally{capture.disabled=!stream}
};
window.addEventListener('beforeunload',stop);
</script></html>'''


def run_server() -> None:
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/":
                self.send_error(404)
                return
            data = PAGE.replace("TOKEN", json.dumps(token)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if self.path != "/capture" or self.headers.get("Origin") != origin or self.headers.get("X-Capture-Token") != token:
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 8 <= size <= 20_000_000 or self.headers.get("Content-Type") != "image/png":
                    raise ValueError("图像大小或格式无效")
                data = self.rfile.read(size)
                if len(data) != size or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("PNG 数据不完整")
                OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
                stem = datetime.now().strftime("TC-U100_Pro_%Y%m%d_%H%M%S_%f")
                for attempt in range(100):
                    name = f"{stem}.png" if attempt == 0 else f"{stem}_{attempt}.png"
                    path = OUTPUT_DIR / name
                    try:
                        with path.open("xb") as file:
                            file.write(data)
                        break
                    except FileExistsError:
                        continue
                else:
                    raise RuntimeError("文件名冲突")
                self.reply(200, {"path": str(path)})
            except Exception as exc:
                self.reply(400, {"error": str(exc)})

        def reply(self, code: int, obj: dict):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"采集页面：{url}", flush=True)
        print(f"保存位置：{OUTPUT_DIR}", flush=True)
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    run_server()
