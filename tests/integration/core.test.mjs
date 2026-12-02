import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {spawn} from 'node:child_process';
const repo=path.resolve(import.meta.dirname,'../..');
const core=process.env.JMAKE_ROOT??path.resolve(repo,'../jmake');
const cli=path.join(core,'bin/jmake.mjs');
const evidence=path.resolve(process.env.JMAKE_G4_EVIDENCE??path.join(repo,'evidence/core-integration'));
async function fixture(t,name){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),`jmake-p5-${name}-中文 '$-`));const records=[];
 const put=async(file,value)=>{await fs.mkdir(path.dirname(path.join(root,file)),{recursive:true});await fs.writeFile(path.join(root,file),value)};
 const run=async(program,args,options={})=>{const started=new Date().toISOString();const result=await new Promise((resolve,reject)=>{const child=spawn(program,args,{cwd:root,...options,stdio:['ignore','pipe','pipe']});let stdout='',stderr='';child.stdout.on('data',v=>stdout+=v);child.stderr.on('data',v=>stderr+=v);child.on('error',reject);child.on('close',(code,signal)=>resolve({pid:child.pid,code,signal,stdout,stderr}))});records.push({program,args,cwd:root,started,finished:new Date().toISOString(),...result});return result};
 const cmd=args=>run(process.execPath,[cli,'-P',root,...args]);
 t.after(async()=>{const dest=path.join(evidence,name);await fs.mkdir(dest,{recursive:true});await fs.writeFile(path.join(dest,'commands.json'),JSON.stringify({root,records},null,2));});
 const install=async(name,source='tgz',extra='')=>{
  assert.equal(name,'jmake-console');
  const dir=repo;
  const packageName='@wmem/'+name;let location;
  if(source==='git'){const r=ok(await run('git',['-C',dir,'rev-parse','HEAD']));location='git+file://'+dir+'#'+r.stdout.trim()}
  else{const r=ok(await run('npm',['pack',dir,'--pack-destination',root,'--json']));location=path.join(root,JSON.parse(r.stdout)[0].filename)}
  await put('jmake.js',`export const install={modules:{${JSON.stringify(packageName)}:${JSON.stringify(location)}}};${extra}`);ok(await cmd(['install','--json']));
  const entry=path.join(root,'.jmake/modules/node_modules',packageName,name==='jmake-pyocd'?'dist/index.js':'src/index.js');return import(pathToFileURL(entry).href);
 };
 return {root,put,run,cmd,install,save:async(name,value)=>{await fs.mkdir(path.join(evidence,name),{recursive:true});await fs.writeFile(path.join(evidence,name,'observations.json'),JSON.stringify(value,null,2))}};
}
function ok(r){assert.equal(r.code,0,r.stdout+r.stderr);return r}
test('TTY installed tgz settings use explicit/CLI precedence, defaults and no implicit session for help',async t=>{
 const f=await fixture(t,'console-settings'),api=await f.install('jmake-console','tgz',`export const console={settings(){throw Error('LAZY_MUST_NOT_RUN')}};`);ok(await f.cmd(['console','--help']));let calls=0;assert.deepEqual(await api.resolveSettings({port:'project',baud:19200,settings:()=>{calls++;return {port:'env',baud:9600}}},{port:'cli'}),{port:'cli',baud:19200,keepConfiguration:false});assert.equal(calls,1);assert.equal((await api.resolveSettings({port:'x'})).baud,115200);for(const baud of ['', ' 9600','9e3','-1',1.5])await assert.rejects(api.resolveSettings({port:'x',baud}));for(const args of [['--json'],['--bogus'],['extra']])assert.notEqual((await f.cmd(['console',...args])).code,0);
});
const ptyScript=String.raw`
import os,sys,pty,termios,fcntl,signal,subprocess,select,time,json,copy,ctypes
ctypes.CDLL(None).prctl(36,1,0,0,0)
cli,project,mode=sys.argv[1:]
def attrs(fd): return termios.tcgetattr(fd)
def plain(a): return a[:6]+[[v[0] if isinstance(v,bytes) else v for v in a[6]]]
def start(port):
 lm,ls=pty.openpty();before=attrs(ls)
 def control():
  os.setsid();fcntl.ioctl(0,termios.TIOCSCTTY,0);os.tcsetpgrp(0,os.getpgrp())
 p=subprocess.Popen(['node',cli,'-P',project,'console','--port',port],stdin=ls,stdout=ls,stderr=subprocess.PIPE,preexec_fn=control)
 return p,lm,ls,before
def ready(p):
 out=b'';deadline=time.monotonic()+5
 while b'Ctrl+C exits' not in out and time.monotonic()<deadline:
  if select.select([p.stderr],[],[],.1)[0]:
   b=os.read(p.stderr.fileno(),4096);out+=b
   if not b: break
 assert b'Ctrl+C exits' in out,(p.poll(),out)
 return out
def read(fd,n):
 out=b'';deadline=time.monotonic()+5
 while len(out)<n and time.monotonic()<deadline:
  if select.select([fd],[],[],.1)[0]: out+=os.read(fd,n-len(out))
 assert len(out)==n,(n,len(out),out)
 return out
sm,ss=pty.openpty();old=attrs(ss);expected=copy.deepcopy(old);expected[2]&=~(termios.HUPCL|termios.CRTSCTS)
port=os.ttyname(ss);p,lm,ls,local=start(port);diagnostic=ready(p)
monitor=int(open(f'/proc/{p.pid}/task/{p.pid}/children').read().split()[0]);pump=int(open(f'/proc/{monitor}/task/{monitor}/children').read().split()[0])
try:
 assert os.tcgetpgrp(lm)==p.pid and os.getpgid(pump)==p.pid
 remote=bytes(range(256));os.write(sm,remote);assert read(lm,256)==remote
 if mode=='local':
  os.write(lm,b'\x00ABC\xff\x03DROP');assert read(sm,5)==b'\x00ABC\xff';assert not select.select([sm],[],[],.1)[0]
 elif mode=='lock':
  alias=os.path.join(project,'serial-alias');os.symlink(port,alias)
  q,qm,qs,qbefore=start(alias)
  try:
   assert q.wait(timeout=5)!=0;error=q.stderr.read();assert b'busy' in error or b'locked' in error or b'use' in error,error;assert attrs(qs)==qbefore
  finally: os.close(qm);os.close(qs)
  os.write(lm,b'\x03')
 elif mode=='disconnect': os.close(sm);sm=None
 elif mode in ['SIGINT','SIGTERM']: os.kill(p.pid,getattr(signal,mode))
 else: os.kill({'node':p.pid,'monitor':monitor,'pump':pump}[mode],signal.SIGKILL)
 code=p.wait(timeout=6);deadline=time.monotonic()+5
 while attrs(ls)!=local and time.monotonic()<deadline: time.sleep(.01)
 assert attrs(ls)==local,('local not restored',mode,plain(attrs(ls)),plain(local))
 if mode!='disconnect': assert attrs(ss)==expected,('serial not restored',mode,plain(attrs(ss)),plain(expected))
 assert code==0 if mode in ['local','lock'] else code!=0,(mode,code)
 for child in [monitor,pump]:
  deadline=time.monotonic()+5
  while os.path.exists(f'/proc/{child}') and time.monotonic()<deadline:
   try: os.waitpid(child,os.WNOHANG)
   except ChildProcessError: pass
   time.sleep(.01)
  assert not os.path.exists(f'/proc/{child}'),('leftover',child)
 if mode!='disconnect':
  q,qm,qs,qbefore=start(port)
  try: ready(q);os.write(qm,b'\x03');assert q.wait(timeout=5)==0;assert attrs(qs)==qbefore
  finally:
   if q.poll() is None: q.kill();q.wait()
   os.close(qm);os.close(qs)
 print(json.dumps({'mode':mode,'code':code,'node':p.pid,'monitor':monitor,'pump':pump,'diagnostic':diagnostic.decode(),'localBefore':plain(local),'localAfter':plain(attrs(ls)),'serialBefore':plain(old),'serialAfter':None if mode=='disconnect' else plain(attrs(ss)),'remoteBytes':256,'reopened':mode!='disconnect'}))
finally:
 if p.poll() is None: p.kill();p.wait()
 for fd in [lm,ls,sm,ss]:
  if fd is not None:
   try:os.close(fd)
   except OSError:pass
`;
for(const mode of ['local','lock','SIGINT','SIGTERM','node','monitor','pump','disconnect'])test('TTY independent fixed Git foreground PTY '+mode+' restores attributes and owns all bytes',async t=>{
 const f=await fixture(t,'console-pty-'+mode);await f.install('jmake-console','git');await f.put('pty_driver.py',ptyScript);const r=ok(await f.run('python3',['pty_driver.py',cli,f.root,mode]));await f.save('console-pty-'+mode,JSON.parse(r.stdout));
});
