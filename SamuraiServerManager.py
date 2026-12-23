#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Samurai Server Manager • Local Minecraft Java server control panel."""
import collections, datetime, hmac, http.server, json, os, re, secrets, shutil, socket, subprocess, sys, threading, time, urllib.parse, urllib.request, webbrowser, zipfile
from pathlib import Path

APP = 'Samurai Server Manager'
VERSION = '8.0.0'
BASE = Path(os.environ.get('APPDATA') or Path.home())
ROOT = Path(os.environ.get('SAMURAI_DATA_DIR', BASE / 'SamuraiServerManager'))
LEGACY = BASE / 'SamuraiLegacyServerManager'
# Read the existing location to preserve all old worlds, settings, and jars.
if 'SAMURAI_DATA_DIR' not in os.environ and not (ROOT / 'servers').exists() and (LEGACY / 'servers').is_dir():
    ROOT = LEGACY
SERVERS = ROOT / 'servers'; BACKUPS = ROOT / 'backups'; CFG = ROOT / 'config.json'
for directory in (SERVERS, BACKUPS): directory.mkdir(parents=True, exist_ok=True)
TOKEN = secrets.token_urlsafe(32)
LOCK = threading.RLock(); PROCS = {}; STARTED = {}; READY = {}; HISTORY = {}; JOBS = {}; BUSY = set(); FILE_BUSY = set(); CREATING = set(); SETTINGS = {'java':'java','ram':'2G','theme':'crimson','animations':True}
try: SETTINGS.update(json.loads(CFG.read_text(encoding='utf-8')))
except (OSError, ValueError): pass
RAMS = ['1G','2G','3G','4G','6G','8G','12G','16G','24G','32G']
SOFTWARE = ['Paper','Purpur','Fabric','Vanilla']; THEMES = ['crimson','ocean','violet','jade','light','midnight']

def json_write(path, data):
    tmp = path.with_suffix(path.suffix + '.tmp'); tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8'); tmp.replace(path)

def path_for(name, exists=True):
    if not isinstance(name,str) or not re.fullmatch(r'[\w -]{1,60}',name) or name != name.strip() or name.upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}: raise ValueError('Use a server name containing letters, numbers, spaces, underscores or hyphens.')
    p = SERVERS / name
    if p.is_symlink() or p.resolve().parent != SERVERS.resolve(): raise ValueError('Invalid server directory.')
    if exists and not p.is_dir(): raise ValueError('Server not found.')
    return p

def info(p):
    try: return json.loads((p/'server_info.json').read_text(encoding='utf-8'))
    except (OSError, ValueError): return {}

def props(p):
    try: return dict(line.split('=',1) for line in (p/'server.properties').read_text(encoding='utf-8',errors='replace').splitlines() if '=' in line and not line.startswith('#'))
    except OSError: return {}

def set_props(p, changes):
    d=props(p); d.update(changes); (p/'server.properties').write_text('# Samurai Server Manager\n'+'\n'.join(f'{k}={v}' for k,v in sorted(d.items()))+'\n',encoding='utf-8')

def addon_dir(p):
    d=p/('mods' if info(p).get('software')=='Fabric' else 'plugins'); d.mkdir(exist_ok=True)
    if d.is_symlink(): raise ValueError('Linked add-on directories are not supported.')
    return d

def state(name):
    proc=PROCS.get(name)
    if proc is None or proc.poll() is not None: return 'offline'
    if name in BUSY: return 'stopping'
    return 'online' if READY.get(name) else 'starting'

def log(name,line):
    with LOCK: HISTORY.setdefault(name,collections.deque(maxlen=1500)).append(str(line).rstrip())

def local_ip():
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s: s.connect(('192.0.2.1',80)); return s.getsockname()[0]
    except OSError: return '127.0.0.1'

def status():
    with LOCK:
        rows=[]
        for p in sorted(SERVERS.iterdir(),key=lambda x:x.name.casefold()):
            if not p.is_dir() or p.is_symlink() or p.name in CREATING: continue
            try: path_for(p.name)
            except ValueError: continue
            meta=info(p); settings=props(p); st=state(p.name)
            rows.append({'name':p.name,'software':meta.get('software','Unknown'),'version':meta.get('version','—'),'ram':meta.get('ram',SETTINGS['ram']), 'port':settings.get('server-port','25565'),'state':st,'uptime':int(time.monotonic()-STARTED.get(p.name,time.monotonic())) if st!='offline' else 0,'addons':len(list(addon_dir(p).glob('*.jar'))),'props':settings,'backups':len(list(BACKUPS.glob(p.name+'__*.zip')))})
        return {'servers':rows,'settings':SETTINGS.copy(),'jobs':list(JOBS.values())[-15:],'ip':local_ip(),'root':str(ROOT),'version':VERSION}

def job(label, fn):
    id=secrets.token_hex(6); entry={'id':id,'label':label,'progress':0,'state':'running','detail':''}
    with LOCK: JOBS[id]=entry
    def update(progress=None,detail=None):
        with LOCK:
            if progress is not None: entry['progress']=max(0,min(100,round(progress)))
            if detail is not None: entry['detail']=str(detail)
    def run():
        try: fn(update); update(100,'Completed'); entry['state']='done'
        except Exception as e: update(detail=str(e)); entry['state']='error'
    threading.Thread(target=run,daemon=True).start(); return entry.copy()

def get_json(url):
    req=urllib.request.Request(url,headers={'User-Agent':'SamuraiServerManager/8.0 (local desktop application)','Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=25) as r: return json.load(r)

def download(url,path,progress):
    if urllib.parse.urlparse(url).scheme!='https': raise ValueError('Only HTTPS downloads are supported.')
    tmp=path.with_suffix(path.suffix+'.part')
    try:
        req=urllib.request.Request(url,headers={'User-Agent':'SamuraiServerManager/8.0 (local desktop application)'})
        with urllib.request.urlopen(req,timeout=90) as r, tmp.open('wb') as f:
            length=int(r.headers.get('Content-Length') or 0); count=0
            while True:
                chunk=r.read(128*1024)
                if not chunk: break
                f.write(chunk); count+=len(chunk)
                if length: progress(count/length*95,'Downloading')
        if not zipfile.is_zipfile(tmp): raise ValueError('Downloaded file is not a valid JAR archive.')
        tmp.replace(path)
    finally: tmp.unlink(missing_ok=True)

def versions(soft):
    if soft=='Paper':
        try: return list(dict.fromkeys(v for vs in get_json('https://fill.papermc.io/v3/projects/paper')['versions'].values() for v in vs))[:60]
        except Exception: return get_json('https://api.papermc.io/v2/projects/paper')['versions'][::-1][:60]
    if soft=='Purpur': return get_json('https://api.purpurmc.org/v2/purpur')['versions'][::-1][:60]
    if soft=='Fabric': return [v['version'] for v in get_json('https://meta.fabricmc.net/v2/versions/game') if v.get('stable')][:60]
    if soft=='Vanilla': return [v['id'] for v in get_json('https://piston-meta.mojang.com/mc/game/version_manifest_v2.json')['versions'] if v['type']=='release'][:60]
    raise ValueError('Unsupported software.')

def jar_url(soft,ver):
    if not re.fullmatch(r'[\w.\-]{1,40}',ver): raise ValueError('Invalid Minecraft version.')
    if soft=='Paper':
        try:
            bs=get_json(f'https://fill.papermc.io/v3/projects/paper/versions/{ver}/builds'); bs=bs if isinstance(bs,list) else bs['builds']; b=next((x for x in bs if x.get('channel')=='STABLE'),bs[0]); return b['downloads']['server:default']['url']
        except Exception:
            b=get_json(f'https://api.papermc.io/v2/projects/paper/versions/{ver}')['builds'][-1]; return f'https://api.papermc.io/v2/projects/paper/versions/{ver}/builds/{b}/downloads/paper-{ver}-{b}.jar'
    if soft=='Purpur': return f'https://api.purpurmc.org/v2/purpur/{ver}/latest/download'
    if soft=='Fabric':
        loader=get_json('https://meta.fabricmc.net/v2/versions/loader'); inst=get_json('https://meta.fabricmc.net/v2/versions/installer'); l=next((x for x in loader if x.get('stable')),loader[0])['version']; i=next((x for x in inst if x.get('stable')),inst[0])['version']; return f'https://meta.fabricmc.net/v2/versions/loader/{ver}/{l}/{i}/server/jar'
    if soft=='Vanilla':
        entry=next((v for v in get_json('https://piston-meta.mojang.com/mc/game/version_manifest_v2.json')['versions'] if v['id']==ver),None)
        if not entry: raise ValueError('Version not found.')
        return get_json(entry['url'])['downloads']['server']['url']
    raise ValueError('Unsupported software.')

def create(d):
    n=d.get('name',''); p=path_for(n,False); soft=d.get('software'); ver=d.get('version',''); ram=d.get('ram',SETTINGS['ram']); port=int(d.get('port',25565)); local=d.get('localJar','').strip()
    if soft not in SOFTWARE+['Spigot','Custom'] or not ver or not re.fullmatch(r'[\w.\-]{1,40}',ver) or ram not in RAMS or not 1<=port<=65535: raise ValueError('Check software, version, RAM and port.')
    if d.get('eula') is not True: raise ValueError('Accept the Minecraft EULA before creating a server.')
    if local and (not Path(local).is_file() or Path(local).suffix.lower()!='.jar' or not zipfile.is_zipfile(local)): raise ValueError('Choose an existing valid Java server JAR.')
    if not local and soft not in SOFTWARE: raise ValueError('This software requires your own server JAR.')
    with LOCK:
        p.mkdir(exist_ok=False); CREATING.add(n); FILE_BUSY.add(n)
    def work(update):
        try:
            update(2,'Preparing server')
            if local: shutil.copy2(local,p/'server.jar')
            else: download(jar_url(soft,ver),p/'server.jar',update)
            (p/'eula.txt').write_text('eula=true\n',encoding='utf-8')
            set_props(p,{'server-port':str(port),'motd':'Samurai Server','max-players':'20','online-mode':'true','difficulty':'easy','gamemode':'survival','view-distance':'10','spawn-protection':'0','pvp':'true','white-list':'false','allow-flight':'false','server-ip':'127.0.0.1'})
            json_write(p/'server_info.json',{'name':n,'software':soft,'version':ver,'jar':'server.jar','ram':ram,'created':datetime.datetime.now().isoformat()}); addon_dir(p)
        except Exception: shutil.rmtree(p,ignore_errors=True); raise
        finally:
            with LOCK: CREATING.discard(n); FILE_BUSY.discard(n)
    return job('Create '+n,work)

def start(n):
    p=path_for(n)
    with LOCK:
        if state(n)!='offline' or n in BUSY or n in FILE_BUSY: raise ValueError('Server is busy.')
        meta=info(p); ram=meta.get('ram',SETTINGS['ram']); ram=ram if ram in RAMS else '2G'; jar=p/Path(meta.get('jar','server.jar')).name
        if not jar.is_file(): jar=next(iter(p.glob('*.jar')),None)
        if not jar: raise ValueError('No server JAR found.')
        if not (p/'eula.txt').exists() or not re.search(r'^eula\s*=\s*true\s*$',(p/'eula.txt').read_text(errors='replace'),re.M): raise ValueError('The Minecraft EULA has not been accepted for this server.')
        ready=props(p); port=ready.get('server-port','25565')
        for other in PROCS:
            if other!=n and state(other)!='offline' and props(path_for(other)).get('server-port','25565')==port: raise ValueError('Another running server already uses this port.')
        proc=subprocess.Popen([SETTINGS['java'], '-Xms512M','-Xmx'+ram,'-jar',jar.name,'nogui'],cwd=p,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',bufsize=1,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        PROCS[n]=proc; READY[n]=False; STARTED[n]=time.monotonic(); HISTORY[n]=collections.deque(maxlen=1500); log(n,'[Samurai] Java process started.')
    def reader():
        try:
            for line in proc.stdout:
                log(n,line)
                if 'Done (' in line and 'For help' in line:
                    with LOCK:
                        if PROCS.get(n) is proc: READY[n]=True
        finally:
            proc.wait(); log(n,f'[Samurai] Process exited with code {proc.returncode}.')
            with LOCK:
                if PROCS.get(n) is proc: READY[n]=False
    threading.Thread(target=reader,daemon=True).start()

def send(n,cmd):
    if not isinstance(cmd,str) or not cmd.strip() or len(cmd)>1500 or any(c in cmd for c in '\r\n\x00'): raise ValueError('Enter one Minecraft console command.')
    with LOCK:
        if state(n) not in ('online','starting'): raise ValueError('Server is not running.')
        proc=PROCS[n]; proc.stdin.write(cmd.strip().lstrip('/')+'\n'); proc.stdin.flush(); log(n,'> '+cmd)

def stop(n,force=False):
    with LOCK:
        if state(n)=='offline': return
        if n in BUSY: raise ValueError('Server is already stopping.')
        proc=PROCS[n]; BUSY.add(n)
    try:
        if force: proc.kill()
        else:
            try: proc.stdin.write('stop\n'); proc.stdin.flush()
            except (OSError,ValueError): pass
        try: proc.wait(timeout=45)
        except subprocess.TimeoutExpired: raise ValueError('The server did not stop in time. You can try Force stop.')
    finally:
        with LOCK: BUSY.discard(n)

def backup(n,update):
    p=path_for(n)
    if state(n)!='offline': raise ValueError('Stop the server before making a consistent backup.')
    files=[f for f in p.rglob('*') if f.is_file() and not f.is_symlink()]; dest=BACKUPS/(n+'__'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.zip'); tmp=dest.with_suffix('.part')
    try:
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
            for i,f in enumerate(files):
                if f.resolve().is_relative_to(p.resolve()): z.write(f,f.relative_to(p))
                update((i+1)/max(1,len(files))*98,'Archiving world files')
        tmp.replace(dest)
    finally: tmp.unlink(missing_ok=True)

def search(n,q):
    p=path_for(n); meta=info(p); soft=meta.get('software'); ver=meta.get('version'); loader={'Paper':'paper','Purpur':'paper','Fabric':'fabric','Spigot':'spigot'}.get(soft)
    if not loader: raise ValueError('This server software does not support the add-on catalog.')
    facets=[[f'project_type:{"mod" if soft=="Fabric" else "plugin"}'],[f'categories:{loader}']]
    if ver: facets.append([f'versions:{ver}'])
    params=urllib.parse.urlencode({'query':q[:100],'limit':24,'index':'downloads','facets':json.dumps(facets)})
    return [{k:h.get(k) for k in ('title','description','downloads','project_id','slug','author')} for h in get_json('https://api.modrinth.com/v2/search?'+params).get('hits',[])]

def install(n,pid,update):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',pid): raise ValueError('Invalid project.')
    p=path_for(n); meta=info(p); loader={'Paper':'paper','Purpur':'paper','Fabric':'fabric','Spigot':'spigot'}.get(meta.get('software')); ver=meta.get('version')
    if not loader or not ver: raise ValueError('Unknown platform or Minecraft version.')
    query=urllib.parse.urlencode({'loaders':json.dumps([loader]),'game_versions':json.dumps([ver])})
    vs=get_json(f'https://api.modrinth.com/v2/project/{pid}/version?'+query)
    if not vs: raise ValueError('No compatible add-on release found.')
    latest=next((v for v in vs if v.get('version_type')=='release'),vs[0]); files=[f for f in latest.get('files',[]) if f.get('filename','').endswith('.jar')]
    if not files: raise ValueError('No JAR file found.')
    f=next((f for f in files if f.get('primary')),files[0]); dest=addon_dir(p)/Path(f['filename']).name
    if dest.exists(): raise ValueError('This add-on is already installed.')
    download(f['url'],dest,update)

def java_check():
    p=subprocess.run([SETTINGS['java'],'-version'],capture_output=True,text=True,timeout=10,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)); return (p.stderr or p.stdout).strip()

def open_folder(p):
    p.mkdir(parents=True,exist_ok=True)
    if sys.platform=='win32': os.startfile(str(p))
    elif sys.platform=='darwin': subprocess.Popen(['open',str(p)])
    else: subprocess.Popen(['xdg-open',str(p)])

HTML = r'''<!doctype html><html lang="en" data-theme="crimson"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Samurai Server Manager</title><style>
:root{color-scheme:dark;--bg:#0e1016;--side:#13151e;--panel:#171a24;--layer:#202330;--line:#2c303e;--text:#f4f4f6;--muted:#9c9eac;--accent:#fa4a55;--accent2:#f97a63;--good:#49d9a1;--warn:#ffc46d;--shadow:#0005;--radius:18px;font-family:'Segoe UI',Inter,system-ui,sans-serif;font-size:14px}
[data-theme=ocean]{--bg:#0a1322;--side:#0e1a2c;--panel:#12223a;--layer:#182e4a;--line:#263c59;--accent:#38aaff;--accent2:#51e2e8;--text:#eff6ff;--muted:#98aac5}
[data-theme=violet]{--bg:#12101e;--side:#181427;--panel:#201b32;--layer:#2c2342;--line:#3a3150;--accent:#a68aff;--accent2:#ea8bd9;--text:#f6f1ff;--muted:#b2a7c7}
[data-theme=jade]{--bg:#081713;--side:#0b211a;--panel:#102b22;--layer:#193a2e;--line:#27503e;--accent:#32dba1;--accent2:#9be36b;--text:#e9fff4;--muted:#9bbcaf}
[data-theme=midnight]{--bg:#08090b;--side:#101115;--panel:#17191e;--layer:#222429;--line:#36383f;--accent:#e5b15b;--accent2:#f5dc9a;--text:#f9f7f3;--muted:#aaa8a1}
[data-theme=light]{color-scheme:light;--bg:#f4f6fb;--side:#fff;--panel:#fff;--layer:#eef1f7;--line:#dce1ed;--text:#151a29;--muted:#626d83;--accent:#cf314c;--accent2:#f67c74;--good:#09835e;--warn:#96540a;--shadow:#243a5a16}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);min-height:100vh;overflow-x:hidden}button,input,select{font:inherit}button{cursor:pointer;color:var(--text);border:1px solid var(--line);background:var(--layer);border-radius:11px;padding:10px 15px;font-weight:600;transition:background .2s,transform .2s,border .2s,box-shadow .2s}button:hover{border-color:var(--accent);transform:translateY(-2px);box-shadow:0 6px 20px var(--shadow)}button:active{transform:scale(.97)}button:disabled{opacity:.45;cursor:not-allowed;transform:none;box-shadow:none}.primary{background:var(--accent);border-color:var(--accent);color:#fff}.primary:hover{background:color-mix(in srgb,var(--accent),white 16%);border-color:transparent}.green{color:var(--good);border-color:color-mix(in srgb,var(--good),var(--line) 75%)}.danger{color:#ff737f}.quiet{background:transparent}.icon{display:inline-grid;place-items:center;width:34px;height:34px;border-radius:10px;background:var(--layer);font-size:17px;color:var(--accent);flex:none}.shell{display:grid;grid-template-columns:252px minmax(0,1fr);min-height:100vh}.side{position:sticky;top:0;height:100dvh;background:var(--side);border-right:1px solid var(--line);display:flex;flex-direction:column;padding:23px 15px;overflow:auto}.brand{display:flex;gap:12px;align-items:center;margin:0 6px 28px}.emblem{position:relative;width:44px;height:44px;display:grid;place-items:center;border-radius:14px;background:linear-gradient(145deg,var(--accent),var(--accent2));box-shadow:0 7px 25px color-mix(in srgb,var(--accent),transparent 74%);font-size:23px;font-weight:900;color:#fff}.brand b{font-size:17px;letter-spacing:1.6px}.brand small{display:block;color:var(--muted);font-size:10px;letter-spacing:.8px;margin-top:3px}.side .primary{width:100%;margin-bottom:20px}.nav{color:var(--muted);display:flex;align-items:center;gap:12px;text-align:left;background:none;border-color:transparent;font-weight:550;padding:11px 12px;width:100%;border-radius:10px;margin:2px 0}.nav i{font-style:normal;width:21px;text-align:center}.nav.active{color:var(--text);background:var(--layer);border-color:var(--line);border-left:3px solid var(--accent)}.nav:hover{transform:none;background:var(--layer)}.section-label{color:var(--muted);font-size:10px;font-weight:700;letter-spacing:1.5px;padding:20px 10px 8px}.server-nav{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#687081;margin-right:8px;vertical-align:1px}.dot.online{background:var(--good);box-shadow:0 0 0 4px color-mix(in srgb,var(--good),transparent 87%);animation:pulse 2s infinite}.dot.starting,.dot.stopping{background:var(--warn);animation:pulse 1.6s infinite}.side-bottom{margin-top:auto;padding-top:16px;border-top:1px solid var(--line)}.local{font-size:12px;line-height:1.7;color:var(--muted);padding:8px}.local b{display:block;color:var(--text)}.main{padding:27px clamp(19px,4vw,48px) 38px;max-width:1700px;width:100%;margin:auto}.topbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:26px;gap:12px}.crumb{color:var(--muted);font-size:13px}.topright{display:flex;align-items:center;gap:10px}.topright select{width:auto}.live-pill{border:1px solid var(--line);color:var(--muted);border-radius:99px;padding:8px 13px;font-size:12px;white-space:nowrap}.live-pill .dot{background:var(--good)}.hero{position:relative;overflow:hidden;padding:32px 32px 30px;border-radius:23px;min-height:210px;border:1px solid color-mix(in srgb,var(--accent),var(--line) 60%);background:radial-gradient(ellipse at 87% 45%,color-mix(in srgb,var(--accent),transparent 78%),transparent 57%),linear-gradient(112deg,var(--panel),var(--side));display:flex;align-items:center}.hero h1{font-size:clamp(29px,4vw,42px);letter-spacing:-1.6px;line-height:1.1;margin:0 0 13px}.hero p{color:var(--muted);margin:0 0 24px;line-height:1.6;max-width:470px}.hero-copy{position:relative;z-index:2;max-width:71%}.hero-art{position:absolute;right:4%;top:50%;transform:translateY(-50%);width:218px;height:218px;display:grid;place-items:center;opacity:.8}.ring{position:absolute;width:185px;height:185px;border-radius:50%;border:1px solid color-mix(in srgb,var(--accent),transparent 38%);animation:orbit 12s linear infinite}.ring:after{content:'';position:absolute;top:15px;left:25px;border-radius:50%;width:7px;height:7px;background:var(--accent2);box-shadow:0 0 14px var(--accent)}.ring:nth-child(2){width:149px;height:149px;border-style:dashed;animation-direction:reverse;animation-duration:19s}.ring:nth-child(3){width:109px;height:109px;animation-duration:8s}.sigil{width:85px;height:85px;border-radius:26px;display:grid;place-items:center;background:linear-gradient(135deg,var(--accent),var(--accent2));box-shadow:0 0 50px color-mix(in srgb,var(--accent),transparent 55%);font-size:46px;color:white;transform:rotate(-8deg)}@keyframes orbit{to{transform:rotate(360deg)}}@keyframes pulse{50%{box-shadow:0 0 0 7px transparent;opacity:.7}}@keyframes arrive{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:translateY(0)}}@keyframes toastIn{from{opacity:0;transform:translateX(20px)}to{opacity:1;transform:translateX(0)}}.animate{animation:arrive .34s cubic-bezier(.16,1,.3,1) both}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px;margin:20px 0 28px}.stat,.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);box-shadow:0 7px 20px var(--shadow)}.stat{padding:17px;min-width:0}.stat-top{display:flex;justify-content:space-between;align-items:center;color:var(--muted);font-size:12px;gap:5px}.number{font-size:30px;font-weight:750;letter-spacing:-1px;margin-top:12px}.muted{color:var(--muted)}.good{color:var(--good)}.warn{color:var(--warn)}.title-row{display:flex;align-items:center;justify-content:space-between;margin:20px 0 12px;gap:12px}.title-row h2{margin:0;font-size:20px;letter-spacing:-.4px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px}.server-card{padding:19px;transition:transform .23s,border .23s}.server-card:hover{transform:translateY(-3px);border-color:var(--accent)}.server-head{display:flex;gap:12px;align-items:center;margin-bottom:20px}.server-head .icon{width:43px;height:43px}.server-head h3{margin:0 0 4px;font-size:16px}.server-head small{color:var(--muted)}.status{margin-left:auto;font-size:11px;background:var(--layer);border:1px solid var(--line);padding:6px 9px;border-radius:99px;white-space:nowrap;text-transform:capitalize}.server-meta{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:0 0 15px}.server-meta span{display:block;color:var(--muted);font-size:11px;margin-bottom:5px}.server-meta b{font-size:13px}.row{display:flex;align-items:center;gap:9px;flex-wrap:wrap}.row button.flex,.row .flex{flex:1}.empty{padding:40px 25px;text-align:center;border-style:dashed}.empty .icon{width:55px;height:55px;font-size:25px;margin-bottom:10px}.empty h3{margin:8px}.empty p{color:var(--muted);margin-bottom:24px}.page-head{display:flex;gap:14px;justify-content:space-between;align-items:center;flex-wrap:wrap;margin-bottom:20px}.page-head h1{font-size:32px;letter-spacing:-1px;margin:4px 0}.page-head p{margin:4px 0;color:var(--muted)}.tabs{display:flex;gap:6px;overflow-x:auto;border-bottom:1px solid var(--line);margin:10px 0 20px;padding-bottom:8px}.tab{background:transparent;border-color:transparent;color:var(--muted);white-space:nowrap;padding:9px 13px}.tab.active{background:var(--layer);border-color:var(--line);color:var(--accent)}.panel{padding:23px;margin-bottom:16px}.panel h2,.panel h3{margin:0 0 7px;letter-spacing:-.25px}.panel h3{font-size:17px}.panel p{color:var(--muted);line-height:1.6;margin:0 0 18px}.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:17px}.field{display:flex;flex-direction:column;gap:8px;font-size:12px;color:var(--muted);font-weight:600}.field.full{grid-column:1/-1}input:not([type=checkbox]),select{min-width:0;width:100%;padding:11px 12px;background:var(--layer);border:1px solid var(--line);border-radius:10px;color:var(--text);outline:none}input:focus,select:focus{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent),transparent 86%)}input[type=checkbox]{accent-color:var(--accent);width:16px;height:16px}label.check{font-size:13px;display:flex;gap:9px;align-items:center;color:var(--text);font-weight:500;line-height:1.5}.checks{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:16px 0}a{color:var(--accent2)}.software{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin:14px 0 24px}.soft{padding:17px;text-align:left;display:flex;gap:10px;align-items:center}.soft b{display:block}.soft.active{border-color:var(--accent);background:color-mix(in srgb,var(--accent),var(--layer) 86%)}.terminal{height:400px;max-height:52vh;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;background:#0b0e13;color:#b7c8d6;padding:17px;border-radius:13px;border:1px solid var(--line);font:12px/1.65 Consolas,'Cascadia Mono',monospace;margin:14px 0}.terminal-head{display:flex;align-items:center;gap:6px}.terminal-head i{width:9px;height:9px;border-radius:50%;background:#fe5e68}.terminal-head i:nth-child(2){background:#ffc96e}.terminal-head i:nth-child(3){background:#48d6a0}.theme-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-top:17px}.theme{padding:14px;background:var(--panel);text-align:left}.theme.active{border-color:var(--accent)}.theme-preview{height:58px;border-radius:8px;display:grid;grid-template-columns:1fr 2fr;gap:6px;padding:7px;margin-bottom:10px}.theme-preview div{border-radius:4px}.theme-preview div:nth-child(2){display:flex;align-items:center;padding:9px}.theme-preview i{width:100%;height:13px;border-radius:4px}.job{padding:12px 0;border-bottom:1px solid var(--line)}.job:last-child{border-bottom:0}.job span{font-size:12px;color:var(--muted)}.bar{height:6px;background:var(--layer);border-radius:10px;overflow:hidden;margin-top:10px}.bar i{display:block;background:linear-gradient(90deg,var(--accent),var(--accent2));height:100%;transition:width .35s ease;border-radius:10px}.activity{margin-top:24px}.activity .panel{padding:17px 20px}.toast-stack{position:fixed;right:22px;bottom:22px;z-index:99;display:grid;gap:9px;max-width:min(420px,90vw)}.toast{animation:toastIn .25s ease;padding:15px 19px;border:1px solid var(--line);border-left:4px solid var(--good);background:var(--panel);box-shadow:0 12px 30px var(--shadow);border-radius:12px;overflow-wrap:anywhere}.toast.error{border-left-color:#ff6876}.result-list{display:grid;gap:10px;margin-top:18px}.result{display:flex;align-items:center;gap:13px;background:var(--layer);border:1px solid var(--line);border-radius:12px;padding:13px}.result-body{flex:1;min-width:0}.result-body strong{display:block;margin-bottom:4px;overflow-wrap:anywhere}.result-body small{display:block;color:var(--muted);line-height:1.5}.statusline{margin:10px 0;color:var(--muted);font-size:12px}.spacer{flex:1}.hide{display:none!important}.subtle-rule{border:0;border-top:1px solid var(--line);margin:22px 0}.modal{position:fixed;inset:0;display:grid;place-items:center;background:#0009;backdrop-filter:blur(5px);z-index:100;padding:25px}.modal .card{max-width:470px;width:100%;padding:23px}.modal h2{margin-top:0}.modal p{line-height:1.55;color:var(--muted)}.modal .row{justify-content:flex-end;margin-top:17px}.footer{color:var(--muted);font-size:11px;margin-top:26px}.no-motion *, .no-motion *:before,.no-motion *:after{animation:none!important;transition:none!important}@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}@media(max-width:1000px){.shell{grid-template-columns:205px minmax(0,1fr)}.main{padding:20px}.hero-art{right:1%;transform:translateY(-50%) scale(.75)}.stats{grid-template-columns:repeat(2,1fr)}}@media(max-width:740px){.shell{display:block}.side{position:relative;height:auto;padding:13px;display:block}.side .brand{margin-bottom:10px}.side .primary{width:auto;margin:5px 0}.side nav{display:flex;flex-wrap:wrap}.side .nav{width:auto}.section-label,.side-bottom{display:none}#serverNav{display:flex;flex-wrap:wrap}.hero{padding:24px}.hero-copy{max-width:100%}.hero-art{display:none}.theme-grid,.software{grid-template-columns:repeat(2,1fr)}.topbar{flex-wrap:wrap}.form-grid{grid-template-columns:1fr}.stats{gap:9px}.main{padding:16px}.panel{padding:16px}.checks{grid-template-columns:1fr}.cards{grid-template-columns:1fr}}
</style></head><body><div class="shell"><aside class="side"><div class="brand"><div class="emblem">侍</div><div><b>SAMURAI</b><small>SERVER MANAGER</small></div></div><button class="primary" id="newBtn">＋ &nbsp; New server</button><nav><button class="nav active" data-page="dashboard"><i>▦</i> Dashboard</button><button class="nav" data-page="appearance"><i>◐</i> Appearance</button><button class="nav" data-page="preferences"><i>⚙</i> Preferences</button><button class="nav" data-page="backups"><i>▣</i> Backups</button></nav><div class="section-label">YOUR SERVERS</div><div id="serverNav"></div><div class="side-bottom"><div class="local"><b><span class="dot online"></span>Local manager</b><span id="sideIP">Connecting…</span></div><button class="nav" id="exitBtn"><i>↪</i> Exit manager</button></div></aside><main class="main"><header class="topbar"><div class="crumb" id="breadcrumb">Workspace / Dashboard</div><div class="topright"><div class="live-pill"><span class="dot" id="linkDot"></span><span id="connection">Connecting</span></div><select id="quickTheme" aria-label="Theme"><option value="crimson">Crimson</option><option value="ocean">Ocean</option><option value="violet">Violet</option><option value="jade">Jade</option><option value="midnight">Midnight</option><option value="light">Light</option></select></div></header><div id="view"></div><section class="activity hide" id="activity"><div class="title-row"><h2>Activity</h2></div><div class="card panel" id="jobList"></div></section><div class="footer">Samurai Server Manager &nbsp;·&nbsp; v8.0.0 &nbsp;·&nbsp; Local Java Edition server management</div></main></div><div class="toast-stack" id="toasts"></div><div id="modal"></div><script>
'use strict';
const TOKEN='__TOKEN__', $=s=>document.querySelector(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])), e=esc;
let data={servers:[],settings:{theme:'crimson',animations:true,ram:'2G'},jobs:[],ip:'127.0.0.1'},page='dashboard',selected='',tab='overview',software='Paper',knownJobs=new Map(),seq=0,logCache='',busy=false;
const themes=[['crimson','Crimson','#0e1016','#fa4a55'],['ocean','Ocean','#0a1322','#38aaff'],['violet','Violet','#12101e','#a68aff'],['jade','Jade','#081713','#32dba1'],['midnight','Midnight','#08090b','#e5b15b'],['light','Light','#f4f6fb','#cf314c']];
const rams=['1G','2G','3G','4G','6G','8G','12G','16G','24G','32G']; const softIcons={Paper:'▤',Purpur:'✧',Fabric:'◫',Vanilla:'⬡',Spigot:'◆',Custom:'▧'};
const current=()=>data.servers.find(s=>s.name===selected); const opt=(arr,v)=>arr.map(x=>`<option value="${e(x)}" ${x===v?'selected':''}>${e(x)}</option>`).join(''); const status=s=>`<span class="status"><span class="dot ${e(s.state)}"></span>${e(s.state)}</span>`;
async function api(path,body){let r=await fetch(path,{method:body?'POST':'GET',headers:{'X-Samurai-Token':TOKEN,...(body?{'Content-Type':'application/json'}:{})},...(body?{body:JSON.stringify(body)}:{})});let d=await r.json();if(!r.ok||d?.error)throw Error(d.error||'Request failed');return d}
const action=(a,props={})=>api('/api/action',{action:a,...props});
function toast(msg,error=false){let el=document.createElement('div');el.className='toast'+(error?' error':'');el.textContent=msg;$('#toasts').append(el);setTimeout(()=>el.remove(),5500)}
function confirmBox(title,detail,onYes,label='Confirm'){let m=$('#modal');m.innerHTML=`<div class="modal"><div class="card animate"><h2>${e(title)}</h2><p>${e(detail)}</p><div class="row"><button id="cancelModal">Cancel</button><button class="primary" id="yesModal">${e(label)}</button></div></div></div>`;$('#cancelModal').onclick=()=>m.innerHTML='';$('#yesModal').onclick=()=>{m.innerHTML='';onYes()}}
function setTheme(theme){document.documentElement.dataset.theme=theme;$('#quickTheme').value=theme} function setMotion(value){document.documentElement.classList.toggle('no-motion',!value)}
async function savePref(d){try{await action('settings',{settings:d});Object.assign(data.settings,d);setTheme(data.settings.theme);setMotion(data.settings.animations);if(page==='appearance')render();toast('Preferences saved')}catch(err){toast(err.message,true)}}
function nav(p,n){page=p;selected=n||'';tab='overview';render();updateNav()}
function updateNav(){document.querySelectorAll('[data-page]').forEach(x=>x.classList.toggle('active',x.dataset.page===page));$('#serverNav').innerHTML=data.servers.length?data.servers.map(s=>`<button class="nav server-nav ${s.name===selected?'active':''}" data-server="${e(s.name)}"><span class="dot ${e(s.state)}"></span>${e(s.name)}</button>`).join(''):'<div class="local muted">No servers yet</div>';$('#sideIP').textContent=data.ip;document.querySelectorAll('[data-server]').forEach(b=>b.onclick=()=>nav('server',b.dataset.server))}
const duration=s=>`${Math.floor(s/3600).toString().padStart(2,'0')}:${Math.floor(s%3600/60).toString().padStart(2,'0')}:${(s%60).toString().padStart(2,'0')}`;
function stats(s){return `<div class="stats">${s.map(([name,value,icon,cls])=>`<div class="stat"><div class="stat-top">${e(name)}<div class="icon">${icon}</div></div><div class="number ${cls||''}">${e(value)}</div></div>`).join('')}</div>`}
function card(s){return `<article class="card server-card"><div class="server-head"><div class="icon">${softIcons[s.software]||'⬡'}</div><div><h3>${e(s.name)}</h3><small>${e(s.software)} &nbsp;·&nbsp; ${e(s.version)}</small></div>${status(s)}</div><div class="server-meta"><div><span>Port</span><b>${e(s.port)}</b></div><div><span>RAM</span><b>${e(s.ram)}</b></div><div><span>Add-ons</span><b>${s.addons}</b></div></div><div class="row"><button class="flex" data-open="${e(s.name)}">Manage</button><button class="${s.state==='offline'?'green':'danger'}" data-quick="${e(s.name)}" data-act="${s.state==='offline'?'start':'stop'}" ${s.state==='stopping'?'disabled':''}>${s.state==='offline'?'▶ Start':'■ Stop'}</button></div></article>`}
function dashboard(){return `<section class="hero"><div class="hero-copy"><h1>Your server.<br>Your command.</h1><p>Create, configure and run your Minecraft Java servers from one control panel.</p><button class="primary" data-create>＋ Create server</button></div><div class="hero-art" aria-hidden="true"><div class="ring"></div><div class="ring"></div><div class="ring"></div><div class="sigil">侍</div></div></section><div id="dashStats">${dashStats()}</div><div class="title-row"><h2>Servers</h2><button data-create>＋ Add server</button></div><div id="serverCards">${serverCards()}</div>`}
function dashStats(){return stats([['Total servers',data.servers.length,'▦'],['Online',data.servers.filter(x=>x.state==='online').length,'●','good'],['Add-ons',data.servers.reduce((a,x)=>a+x.addons,0),'▧'],['Backups',data.servers.reduce((a,x)=>a+x.backups,0),'▣']])}
function serverCards(){return data.servers.length?`<div class="cards">${data.servers.map(card).join('')}</div>`:`<div class="card empty"><div class="icon">▦</div><h3>No servers in this workspace</h3><p>Create a Paper, Purpur, Fabric or Vanilla server, or import your own JAR.</p><button class="primary" data-create>Get started</button></div>`}
function createPage(){return `<div class="page-head"><div><h1>Create a server</h1><p>Choose software and configure a new instance.</p></div><button data-dashboard>Cancel</button></div><form id="createForm" class="card panel"><h3>Server software</h3><div class="software">${Object.keys(softIcons).map(x=>`<button type="button" class="soft ${x===software?'active':''}" data-soft="${x}"><span class="icon">${softIcons[x]}</span><b>${x}</b></button>`).join('')}</div><div class="form-grid"><label class="field">Server name<input id="newName" required maxlength="60" value="MyServer"></label><label class="field">Minecraft version<input id="newVersion" list="versionList" placeholder="Choose or enter a version" required><datalist id="versionList"></datalist><span id="versionStatus" class="muted"></span></label><label class="field">Memory (maximum heap)<select id="newRam">${opt(rams,data.settings.ram)}</select></label><label class="field">Server port<input id="newPort" type="number" min="1" max="65535" value="25565" required></label><label class="field full">Optional existing server JAR path<input id="newJar" placeholder="C:\\Servers\\server.jar"><span>Required for Spigot or Custom. Leave blank for automatic download.</span></label></div><hr class="subtle-rule"><label class="check"><input type="checkbox" id="acceptEula" required> I have read and accept the <a href="https://www.minecraft.net/eula" target="_blank" rel="noreferrer">Minecraft EULA</a>.</label><p class="statusline">New servers bind to this computer by default and use authenticated player accounts.</p><button class="primary" type="submit">Create server</button></form>`}
async function loadVersions(){let request=++seq;let s=$('#versionStatus');if(!s)return;$('#versionList').innerHTML='';if(!['Paper','Purpur','Fabric','Vanilla'].includes(software)){s.textContent='Enter the Minecraft version manually.';return}s.textContent='Loading available versions…';try{let vs=await api('/api/versions?software='+encodeURIComponent(software));if(request!==seq||!$('#versionList'))return;$('#versionList').innerHTML=vs.map(v=>`<option value="${e(v)}"></option>`).join('');if(!$('#newVersion').value&&vs.length)$('#newVersion').value=vs[0];$('#versionStatus').textContent=vs.length+' versions available'}catch(err){if(request===seq&&$('#versionStatus'))$('#versionStatus').textContent='Version service unavailable. Enter a version manually.'}}
function serverPage(s){return `<div class="page-head"><div><div class="row"><h1>${e(s.name)}</h1><div id="serverStatus">${status(s)}</div></div><p>${e(s.software)} &nbsp;·&nbsp; Minecraft ${e(s.version)}</p></div><div class="row" id="serverActions">${serverActions(s)}</div></div><div id="serverStats">${serverStats(s)}</div><div class="tabs">${['overview','settings','console','players','addons','logs','backups'].map(x=>`<button data-tab="${x}" class="tab ${x===tab?'active':''}">${({addons:'Add-ons'})[x]||x[0].toUpperCase()+x.slice(1)}</button>`).join('')}</div><div id="tabContent">${tabContent(s)}</div>`}
function serverStats(s){return stats([['Server port',s.port,'◎'],['Memory limit',s.ram,'▤'],['Uptime',duration(s.uptime),'◷'],['Add-ons',s.addons,'▧']])}
function serverActions(s){return `<button class="primary" data-op="start" ${s.state!=='offline'?'disabled':''}>▶ Start</button><button data-op="stop" ${s.state==='offline'||s.state==='stopping'?'disabled':''}>■ Stop</button><button data-op="restart" ${s.state==='offline'||s.state==='stopping'?'disabled':''}>↻ Restart</button>`}
function tabContent(s){let p=s.props||{};if(tab==='overview')return `<section class="card panel"><h3>Connection</h3><p>Local Java server address</p><div class="row"><input id="address" class="flex" readonly value="${e(p['server-ip']==='127.0.0.1'?'localhost':data.ip)}:${e(s.port)}"><button id="copyIP">Copy address</button><button data-op="folder">Open folder</button></div></section><section class="card panel"><h3>Quick commands</h3><p>Send common commands to the running server.</p><div class="row">${[['Day','time set day'],['Night','time set night'],['Clear weather','weather clear'],['Save world','save-all'],['List players','list'],['Creative','gamemode creative @a'],['Survival','gamemode survival @a']].map(([l,c])=>`<button data-command="${e(c)}">${l}</button>`).join('')}</div></section><section class="card panel"><h3>Maintenance</h3><p>Back up your world while offline. Force stop only if normal stop fails.</p><div class="row"><button data-op="backup">Create backup</button><button class="danger" data-op="force">Force stop</button><button class="danger" data-op="delete">Delete server</button></div></section>`;
if(tab==='settings'){const field=(l,k,v,t='text')=>`<label class="field">${l}<input name="${k}" type="${t}" value="${e(p[k]??v)}"></label>`,sel=(l,k,arr,v)=>`<label class="field">${l}<select name="${k}">${opt(arr,p[k]??v)}</select></label>`,check=(l,k,v)=>`<label class="check"><input name="${k}" type="checkbox" ${(p[k]??v)==='true'?'checked':''}> ${l}</label>`;return `<form class="card panel" id="propForm"><h3>Server properties</h3><p>Stop your server before saving changes.</p><div class="form-grid">${field('MOTD','motd','Samurai Server')}${field('Player slots','max-players','20','number')}${field('Port','server-port','25565','number')}${field('View distance','view-distance','10','number')}${sel('Game mode','gamemode',['survival','creative','adventure','spectator'],'survival')}${sel('Difficulty','difficulty',['peaceful','easy','normal','hard'],'easy')}<label class="field">Memory limit<select id="serverRam">${opt(rams,s.ram)}</select></label><label class="field">Listen address<select name="server-ip"><option value="127.0.0.1" ${(p['server-ip']??'127.0.0.1')==='127.0.0.1'?'selected':''}>Local computer only</option><option value="" ${p['server-ip']===''?'selected':''}>All network interfaces</option></select></label></div><div class="checks">${check('Whitelist','white-list','false')}${check('Authenticated players','online-mode','true')}${check('Allow flight','allow-flight','false')}${check('PvP','pvp','true')}</div><button class="primary" type="submit">Save configuration</button></form>`}
if(tab==='console'||tab==='logs')return `<section class="card panel"><div class="row terminal-head"><i></i><i></i><i></i><strong style="margin-left:7px">${tab==='console'?'Live console':'latest.log'}</strong><div class="spacer"></div><button id="copyLogs">Copy</button>${tab==='logs'?'<button data-op="logfolder">Open logs</button>':''}</div><div class="terminal" id="terminal" role="log" aria-label="Server log">Loading…</div>${tab==='console'?'<form id="cmdForm" class="row"><input id="cmdInput" class="flex" placeholder="Enter a Minecraft command…" autocomplete="off"><button type="submit" class="primary">Send</button></form>':''}</section>`;
if(tab==='players')return `<section class="card panel"><h3>Player administration</h3><p>Run a server command for a named player. Requires a running server.</p><label class="field">Minecraft username<input id="playerName" placeholder="Player name" maxlength="16"></label><div class="row" style="margin-top:17px">${[['Kick','kick'],['Ban','ban'],['Pardon','pardon'],['Operator','op'],['Remove operator','deop'],['Whitelist add','whitelist add'],['Whitelist remove','whitelist remove']].map(([l,c])=>`<button data-player="${c}">${l}</button>`).join('')}</div></section>`;
if(tab==='addons')return `<section class="card panel"><h3>Installed add-ons</h3><p>Install a compatible plug-in or mod. Restart the server to apply changes.</p><form id="importForm" class="row"><input class="flex" id="addonPath" placeholder="Existing local .jar path"><button>Import JAR</button></form><div class="result-list" id="installed">Loading…</div></section><section class="card panel"><h3>Modrinth catalog</h3><p>Search releases matching the server software and Minecraft version.</p><form id="searchForm" class="row"><input class="flex" id="query" placeholder="Search plug-ins and mods…"><button class="primary">Search</button></form><div id="results" class="result-list"></div></section>`;
return `<section class="card panel"><h3>World backups</h3><p>${s.backups} archive(s) saved. Shut down the server before creating a backup.</p><div class="row"><button class="primary" data-op="backup">Create ZIP backup</button><button data-op="backupfolder">Open backup folder</button></div></section>`}
function appearance(){return `<div class="page-head"><div><h1>Appearance</h1><p>Choose a visual style for your control panel.</p></div></div><section class="card panel"><h3>Color theme</h3><div class="theme-grid">${themes.map(([id,n,bg,accent])=>`<button class="theme ${data.settings.theme===id?'active':''}" data-theme-id="${id}"><div class="theme-preview" style="background:${bg}"><div style="background:${accent}35"></div><div style="background:${accent}22"><i style="background:${accent}"></i></div></div>${n} ${data.settings.theme===id?' ✓':''}</button>`).join('')}</div></section><section class="card panel"><h3>Motion</h3><p>Page transitions, button feedback and status animations.</p><label class="check"><input id="animations" type="checkbox" ${data.settings.animations?'checked':''}> Enable animations</label></section>`}
function preferences(){return `<div class="page-head"><div><h1>Preferences</h1><p>Configure the Java runtime and default server memory.</p></div></div><form class="card panel" id="prefsForm"><div class="form-grid"><label class="field full">Java executable<input id="javaPath" required value="${e(data.settings.java||'java')}"><span>Use java from PATH or an absolute path to java.exe.</span></label><label class="field">Default RAM<select id="defaultRam">${opt(rams,data.settings.ram)}</select></label></div><div class="row" style="margin-top:17px"><button class="primary">Save preferences</button><button type="button" id="testJava">Check Java version</button></div><div class="statusline" id="javaResult"></div></form><section class="card panel"><h3>Data folder</h3><p>${e(data.root||'')}</p><button id="backupFolder">Open backups folder</button></section>`}
function backups(){return `<div class="page-head"><div><h1>Backups</h1><p>ZIP archives of your server files and worlds.</p></div><button id="backupFolder">Open backups folder</button></div><section class="card panel">${data.servers.length?data.servers.map(s=>`<div class="result"><div class="icon">▣</div><div class="result-body"><strong>${e(s.name)}</strong><small>${s.backups} backup(s)</small></div><button data-backup="${e(s.name)}" ${s.state!=='offline'?'disabled':''}>Create backup</button></div>`).join(''):'<p>No servers available to back up.</p>'}</section>`}
function render(){let s=current();if(page==='server'&&!s){page='dashboard';selected=''}let name={dashboard:'Dashboard',create:'New server',appearance:'Appearance',preferences:'Preferences',backups:'Backups',server:selected}[page];$('#breadcrumb').textContent='Workspace / '+name;let html=page==='dashboard'?dashboard():page==='create'?createPage():page==='server'?serverPage(s):page==='appearance'?appearance():page==='preferences'?preferences():backups();$('#view').innerHTML=`<div class="animate">${html}</div>`;bind();if(page==='create')loadVersions();if(page==='server'){if(tab==='console'||tab==='logs'){logCache='';loadLogs()}if(tab==='addons')loadInstalled()}}
async function op(a,n=selected){try{if(a==='folder'||a==='logfolder'||a==='backupfolder'){await action('folder',{name:n,where:a==='logfolder'?'logs':a==='backupfolder'?'backups':'server'});return}let doIt=async()=>{try{let x=await action(a,{name:n,...(a==='delete'?{confirm:n}:{})});toast(x.label?x.label+' started':a==='delete'?'Server deleted':'Request accepted');await poll();if(a==='delete')nav('dashboard')}catch(err){toast(err.message,true)}};if(a==='delete')confirmBox('Delete '+n+'?','This permanently deletes the server directory and world. Existing backups remain.',doIt,'Delete');else if(a==='force')confirmBox('Force stop '+n+'?','This can interrupt world saving. Use only if normal stop fails.',doIt,'Force stop');else doIt()}catch(err){toast(err.message,true)}}
async function command(c){try{await action('command',{name:selected,command:c});toast('Command sent');loadLogs()}catch(err){toast(err.message,true)}}
function bind(){document.querySelectorAll('[data-create]').forEach(b=>b.onclick=()=>nav('create'));document.querySelectorAll('[data-dashboard]').forEach(b=>b.onclick=()=>nav('dashboard'));document.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>nav('server',b.dataset.open));document.querySelectorAll('[data-quick]').forEach(b=>b.onclick=()=>op(b.dataset.act,b.dataset.quick));document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{tab=b.dataset.tab;render()});document.querySelectorAll('[data-op]').forEach(b=>b.onclick=()=>op(b.dataset.op));document.querySelectorAll('[data-command]').forEach(b=>b.onclick=()=>command(b.dataset.command));document.querySelectorAll('[data-backup]').forEach(b=>b.onclick=()=>op('backup',b.dataset.backup));document.querySelectorAll('[data-theme-id]').forEach(b=>b.onclick=()=>{setTheme(b.dataset.themeId);savePref({theme:b.dataset.themeId})});document.querySelectorAll('[data-soft]').forEach(b=>b.onclick=()=>{software=b.dataset.soft;document.querySelectorAll('[data-soft]').forEach(x=>x.classList.toggle('active',x.dataset.soft===software));$('#newVersion').value='';loadVersions()});document.querySelectorAll('[data-player]').forEach(b=>b.onclick=()=>{let name=$('#playerName').value.trim();if(!/^[a-zA-Z0-9_]{1,16}$/.test(name))return toast('Enter a valid Minecraft username.',true);command(b.dataset.player+' '+name)});
if($('#createForm'))$('#createForm').onsubmit=async ev=>{ev.preventDefault();let b=ev.submitter;b.disabled=true;try{let x=await action('create',{name:$('#newName').value.trim(),software,version:$('#newVersion').value.trim(),ram:$('#newRam').value,port:+$('#newPort').value,localJar:$('#newJar').value,eula:$('#acceptEula').checked});toast(x.label+' started');nav('dashboard');poll()}catch(err){toast(err.message,true);b.disabled=false}};
if($('#animations'))$('#animations').onchange=ev=>savePref({animations:ev.target.checked});if($('#prefsForm'))$('#prefsForm').onsubmit=async ev=>{ev.preventDefault();await savePref({java:$('#javaPath').value.trim(),ram:$('#defaultRam').value})};if($('#testJava'))$('#testJava').onclick=async()=>{let target=$('#javaResult');target.textContent='Checking saved Java executable…';try{target.textContent=await api('/api/java')}catch(err){target.textContent=err.message}};
if($('#backupFolder'))$('#backupFolder').onclick=()=>op('backupfolder');if($('#copyIP'))$('#copyIP').onclick=()=>copy($('#address').value);if($('#copyLogs'))$('#copyLogs').onclick=()=>copy($('#terminal').textContent);if($('#cmdForm'))$('#cmdForm').onsubmit=ev=>{ev.preventDefault();let i=$('#cmdInput');if(i.value.trim()){command(i.value.trim());i.value=''}};
if($('#propForm'))$('#propForm').onsubmit=async ev=>{ev.preventDefault();let props={};for(let el of ev.target.elements){if(el.name)props[el.name]=el.type==='checkbox'?String(el.checked):el.value}try{await action('properties',{name:selected,props,ram:$('#serverRam').value});toast('Server configuration saved');poll()}catch(err){toast(err.message,true)}};
if($('#importForm'))$('#importForm').onsubmit=async ev=>{ev.preventDefault();try{await action('import-addon',{name:selected,path:$('#addonPath').value.trim()});toast('Add-on imported');$('#addonPath').value='';loadInstalled();poll()}catch(err){toast(err.message,true)}};if($('#searchForm'))$('#searchForm').onsubmit=ev=>{ev.preventDefault();searchAddons()}}
async function copy(v){try{await navigator.clipboard.writeText(v);toast('Copied')}catch{toast('Clipboard unavailable. Select and copy the text.',true)}}
async function loadLogs(){let n=selected,t=tab,el=$('#terminal');if(!el)return;try{let lines=await api('/api/logs?name='+encodeURIComponent(n)+'&source='+(t==='logs'?'disk':'live'));if(selected!==n||tab!==t||!$('#terminal'))return;let txt=lines.join('\n')||'No log messages yet.';let box=$('#terminal');if(txt!==logCache){let atBottom=box.scrollHeight-box.scrollTop-box.clientHeight<45;box.textContent=txt;logCache=txt;if(atBottom)box.scrollTop=box.scrollHeight}}catch(err){if($('#terminal'))$('#terminal').textContent=err.message}}
async function loadInstalled(){let n=selected;try{let items=await api('/api/addons?name='+encodeURIComponent(n));if(selected!==n||!$('#installed'))return;$('#installed').innerHTML=items.length?items.map(x=>`<div class="result"><div class="icon">▧</div><div class="result-body"><strong>${e(x.name)}</strong><small>${(x.size/1048576).toFixed(2)} MB</small></div><button class="danger" data-remove="${e(x.name)}">Remove</button></div>`).join(''):'<div class="muted">No add-ons installed.</div>';document.querySelectorAll('[data-remove]').forEach(b=>b.onclick=()=>confirmBox('Remove add-on?',b.dataset.remove,async()=>{try{await action('remove-addon',{name:n,file:b.dataset.remove});toast('Add-on removed');loadInstalled();poll()}catch(err){toast(err.message,true)}},'Remove'))}catch(err){if($('#installed'))$('#installed').textContent=err.message}}
async function searchAddons(){let n=selected,q=$('#query').value;$('#results').textContent='Searching compatible releases…';try{let items=await api('/api/search?name='+encodeURIComponent(n)+'&q='+encodeURIComponent(q));if(selected!==n||!$('#results'))return;$('#results').innerHTML=items.length?items.map(x=>`<div class="result"><div class="icon">▧</div><div class="result-body"><strong>${e(x.title)}</strong><small>${e(x.description)}</small><small>${Number(x.downloads||0).toLocaleString()} downloads</small></div><button data-install="${e(x.project_id)}">Install</button></div>`).join(''):'<div class="muted">No compatible projects found.</div>';document.querySelectorAll('[data-install]').forEach(b=>b.onclick=()=>confirmBox('Install add-on?','Only install add-ons you trust. Add-ons execute code inside your Minecraft server.',async()=>{try{await action('install',{name:n,id:b.dataset.install});toast('Download started');poll()}catch(err){toast(err.message,true)}},'Install'))}catch(err){if($('#results'))$('#results').textContent=err.message}}
function updateJobs(){let jobs=data.jobs.slice().reverse();$('#activity').classList.toggle('hide',!jobs.length);$('#jobList').innerHTML=jobs.map(j=>`<div class="job"><div class="row"><strong>${e(j.label)}</strong><div class="spacer"></div><span class="${j.state==='error'?'danger':j.state==='done'?'good':'warn'}">${e(j.state)} · ${j.progress}%</span></div><div class="bar"><i style="width:${Number(j.progress)}%"></i></div><span>${e(j.detail)}</span></div>`).join('');for(let j of jobs){let old=knownJobs.get(j.id);if(old&&old!==j.state&&j.state!=='running'){toast(j.label+': '+j.detail,j.state==='error');if(page==='server'&&tab==='addons')loadInstalled()}knownJobs.set(j.id,j.state)}}
async function poll(){if(busy)return;busy=true;try{let first=!data.root;data=await api('/api/status');$('#connection').textContent='Connected';$('#linkDot').style.background='var(--good)';if(first){setTheme(data.settings.theme);setMotion(data.settings.animations);render()}updateNav();updateJobs();if(page==='dashboard'&&$('#dashStats')){$('#dashStats').innerHTML=dashStats();$('#serverCards').innerHTML=serverCards();bind()}if(page==='server'&&current()){let s=current();$('#serverStatus').innerHTML=status(s);$('#serverStats').innerHTML=serverStats(s);$('#serverActions').innerHTML=serverActions(s);bind();if(tab==='console'||tab==='logs')loadLogs()}else if(page==='server'&&!current())nav('dashboard')}catch(err){$('#connection').textContent='Disconnected';$('#linkDot').style.background='var(--warn)'}finally{busy=false}}
$('#newBtn').onclick=()=>nav('create');document.querySelectorAll('[data-page]').forEach(b=>b.onclick=()=>nav(b.dataset.page));$('#quickTheme').onchange=ev=>{setTheme(ev.target.value);savePref({theme:ev.target.value})};$('#exitBtn').onclick=()=>confirmBox('Close manager?','Stop all running servers before exiting.',async()=>{try{await action('exit');$('#view').innerHTML='<div class="card empty"><h2>Manager closed</h2><p>You can close this browser tab.</p></div>';toast('Manager closed')}catch(err){toast(err.message,true)}},'Exit');render();poll();setInterval(poll,1800);
</script></body></html>
'''

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send_data(self,data,code=200,typ='application/json; charset=utf-8'):
        raw=data.encode('utf-8') if isinstance(data,str) else json.dumps(data,ensure_ascii=False).encode('utf-8'); self.send_response(code); self.send_header('Content-Type',typ); self.send_header('Content-Length',str(len(raw))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('X-Frame-Options','DENY'); self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; form-action 'none'; frame-ancestors 'none'"); self.end_headers(); self.wfile.write(raw)
    def allowed(self):
        return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def auth(self): return self.allowed() and hmac.compare_digest(self.headers.get('X-Samurai-Token',''),TOKEN)
    def do_GET(self):
        if not self.allowed(): return self.send_data({'error':'Invalid host'},403)
        url=urllib.parse.urlparse(self.path); q=urllib.parse.parse_qs(url.query); val=lambda k,default='':q.get(k,[default])[0]
        if url.path=='/':
            if not hmac.compare_digest(val('token'),TOKEN): return self.send_data('Open the Samurai launcher to access this panel.',403,'text/plain; charset=utf-8')
            return self.send_data(HTML.replace('__TOKEN__',TOKEN),typ='text/html; charset=utf-8')
        if not self.auth(): return self.send_data({'error':'Session expired'},403)
        try:
            if url.path=='/api/status': result=status()
            elif url.path=='/api/versions': result=versions(val('software'))
            elif url.path=='/api/logs':
                p=path_for(val('name')); latest=p/'logs'/'latest.log'
                if val('source')=='disk' and latest.exists():
                    with latest.open('rb') as f: f.seek(max(0,latest.stat().st_size-250000)); result=f.read().decode('utf-8','replace').splitlines()[-1000:]
                else:
                    with LOCK: result=list(HISTORY.get(p.name,[]))
            elif url.path=='/api/addons': result=[{'name':f.name,'size':f.stat().st_size} for f in sorted(addon_dir(path_for(val('name'))).glob('*.jar'))]
            elif url.path=='/api/search': result=search(val('name'),val('q'))
            elif url.path=='/api/java': result=java_check()
            else: return self.send_data({'error':'Not found'},404)
            self.send_data(result)
        except Exception as e: self.send_data({'error':str(e)},400)
    def do_POST(self):
        if not self.auth() or self.headers.get('Origin') not in (None,f'http://127.0.0.1:{self.server.server_port}'): return self.send_data({'error':'Not authorized'},403)
        try:
            length=int(self.headers.get('Content-Length','0')); assert 0<length<1000000,'Invalid request size'; d=json.loads(self.rfile.read(length)); a=d['action']; n=d.get('name',''); result={'ok':True}
            if a=='create': result=create(d)
            elif a=='start': start(n)
            elif a in ('stop','force','restart'):
                path_for(n)
                def op(update):
                    update(10,'Stopping Java process'); stop(n,a=='force')
                    if a=='restart': update(65,'Starting Java process'); start(n)
                result=job(a.capitalize()+' '+n,op)
            elif a=='command': path_for(n); send(n,d['command'])
            elif a=='settings':
                with LOCK:
                    for k,v in d.get('settings',{}).items():
                        if k=='theme' and v in THEMES or k=='ram' and v in RAMS or k=='animations' and isinstance(v,bool) or k=='java' and isinstance(v,str) and v.strip() and len(v)<500: SETTINGS[k]=v
                    json_write(CFG,SETTINGS)
            elif a=='properties':
                p=path_for(n); allowed={'motd','max-players','difficulty','gamemode','white-list','online-mode','allow-flight','pvp','server-port','view-distance','server-ip'}; vals=d.get('props',{})
                if state(n)!='offline': raise ValueError('Stop the server before editing properties.')
                if set(vals)-allowed or any(not isinstance(v,str) or len(v)>500 or '\n' in v or '\r' in v for v in vals.values()): raise ValueError('Invalid properties.')
                if not 1<=int(vals.get('server-port','25565'))<=65535 or not 1<=int(vals.get('max-players','20'))<=10000 or not 2<=int(vals.get('view-distance','10'))<=32: raise ValueError('Check port, player slots and view distance.')
                ram=d.get('ram');
                if ram not in RAMS: raise ValueError('Invalid RAM.')
                set_props(p,vals); meta=info(p); meta['ram']=ram; json_write(p/'server_info.json',meta)
            elif a=='backup':
                path_for(n)
                with LOCK:
                    if state(n)!='offline' or n in FILE_BUSY: raise ValueError('Stop the server and wait for current jobs before backing up.')
                    FILE_BUSY.add(n)
                def do_backup(u):
                    try: backup(n,u)
                    finally:
                        with LOCK: FILE_BUSY.discard(n)
                result=job('Backup '+n,do_backup)
            elif a=='delete':
                p=path_for(n)
                if state(n)!='offline' or n in BUSY or n in FILE_BUSY: raise ValueError('Stop the server and wait for other jobs before deleting it.')
                if d.get('confirm')!=n: raise ValueError('Confirmation required.')
                shutil.rmtree(p)
            elif a=='install': path_for(n); result=job('Install add-on',lambda u:install(n,d['id'],u))
            elif a=='remove-addon':
                p=path_for(n); fn=d['file']; f=addon_dir(p)/Path(fn).name
                if state(n)!='offline' or f.name!=fn or f.suffix!='.jar' or f.is_symlink(): raise ValueError('Stop the server and select a valid JAR.')
                f.unlink()
            elif a=='import-addon':
                p=path_for(n); f=Path(d['path']); dest=addon_dir(p)/f.name
                if not f.is_file() or f.suffix.lower()!='.jar' or not zipfile.is_zipfile(f) or dest.exists(): raise ValueError('Choose a valid, uninstalled JAR file.')
                shutil.copy2(f,dest)
            elif a=='folder': open_folder(BACKUPS if d.get('where')=='backups' else path_for(n)/'logs' if d.get('where')=='logs' else path_for(n))
            elif a=='exit':
                if any(state(x)!='offline' for x in PROCS) or any(j['state']=='running' for j in JOBS.values()): raise ValueError('Stop all servers and wait for active jobs before closing the manager.')
                threading.Thread(target=self.server.shutdown,daemon=True).start()
            else: raise ValueError('Unknown action.')
            self.send_data(result)
        except Exception as e: self.send_data({'error':str(e)},400)


def main():
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    url=f'http://127.0.0.1:{server.server_port}/?token={TOKEN}'
    if '--no-browser' in sys.argv: print(url,flush=True)
    else:
        if not webbrowser.open(url):
            try:
                import tkinter.messagebox as mb; mb.showinfo(APP,'Open this address in your browser:\n'+url)
            except Exception: pass
    try: server.serve_forever()
    finally: server.server_close()

if __name__=='__main__':
    try: main()
    except Exception as e:
        if sys.stderr: print(e,file=sys.stderr)
        try:
            import tkinter.messagebox as mb; mb.showerror(APP,str(e))
        except Exception: pass
