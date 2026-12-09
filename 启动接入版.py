"""Launch the local integration server without a console child window."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def health(port):
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health',timeout=1) as r:return json.load(r)
    except Exception:return None

def main():
    import PIL
    for port in range(8776,8780):
        result=health(port)
        if result and result.get('app')=='zhumeng-integrated' and result.get('version')=='2026.12.09-crm-v3':
            webbrowser.open(f'http://127.0.0.1:{port}/crm');return
        with socket.socket() as s:
            if s.connect_ex(('127.0.0.1',port))==0:continue
        logdir=Path(os.environ.get('LOCALAPPDATA',str(Path.home())))/'DaohuaIntegration/20261209'
        logdir.mkdir(parents=True,exist_ok=True)
        with (logdir/'启动日志.txt').open('a',encoding='utf-8') as log:
            subprocess.Popen([sys.executable,str(ROOT/'接入后端.py'),'--port',str(port)],cwd=str(ROOT),stdout=log,stderr=log,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        for _ in range(40):
            if health(port):webbrowser.open(f'http://127.0.0.1:{port}/crm');return
            time.sleep(.25)
        raise RuntimeError('启动未完成，请查看 '+str(logdir/'启动日志.txt'))
    raise RuntimeError('8776—8779端口被占用，请关闭旧接入版服务后重试。')

if __name__=='__main__':
    main()
