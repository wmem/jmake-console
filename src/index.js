import {spawn} from 'node:child_process';
import {parseEnv} from 'node:util';
import {isatty} from 'node:tty';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {writeSync} from 'node:fs';
import {constants} from 'node:fs';
import fs from 'node:fs/promises';
const backend=fileURLToPath(new URL('../native/terminal.py',import.meta.url));
export const defaultBaud=115200;
export class ConsoleError extends Error {constructor(message,stage='session',details={}){super(message);this.name='ConsoleError';this.stage=stage;Object.assign(this,details)}}
const fd=(stream,fallback)=>{const descriptor=stream===undefined?fallback:typeof stream==='number'?stream:stream?.fd;if(!Number.isInteger(descriptor)||descriptor<0)throw new ConsoleError('stdio requires real nonnegative file descriptors or fd-backed streams','preflight');return descriptor};
async function portLock(port) {
 const info=await fs.stat(port,{bigint:true});if(!info.isCharacterDevice())throw new ConsoleError('port must be a character device','preflight');
 const directory=`/tmp/jmake-console-${process.getuid()}`;await fs.mkdir(directory,{mode:0o700}).catch(error=>{if(error.code!=='EEXIST')throw error});const owner=await fs.lstat(directory);
 if(!owner.isDirectory()||owner.isSymbolicLink()||owner.uid!==process.getuid()||(owner.mode&0o077))throw new ConsoleError('unsafe console lock directory','lock');
 const handle=await fs.open(path.join(directory,`${info.rdev}.lock`),constants.O_RDWR|constants.O_CREAT|constants.O_NOFOLLOW,0o600);
 const lock=await handle.stat();if(!lock.isFile()||lock.uid!==process.getuid()||lock.nlink!==1){await handle.close();throw new ConsoleError('unsafe console lock file','lock')}return handle;
}
export async function resolveSettings(domain={},overrides={},context,projectDir=context?.paths?.projectDir??process.cwd()) {
 if(!domain||typeof domain!=='object'||Array.isArray(domain))throw new ConsoleError('console configuration must be an object','config');
 if(domain.settings!==undefined&&typeof domain.settings!=='function')throw new ConsoleError('console.settings must be a function','config');
 const allowed=new Set(['port','baud','keepConfiguration','dtr','rts']);
 for(const key of Object.keys(domain))if(key!=='settings'&&!allowed.has(key))throw new ConsoleError(`unknown console configuration field ${key}`,'config');
 let settings;try{settings=domain.settings?await domain.settings(context):{}}catch(error){throw new ConsoleError(`console settings failed: ${error.message}`,'settings',{cause:error})}
 if(!settings||typeof settings!=='object'||Array.isArray(settings))throw new ConsoleError('console.settings must return an object','config');
 for(const layer of [settings,overrides])for(const key of Object.keys(layer))if(!allowed.has(key))throw new ConsoleError(`unknown console configuration field ${key}`,'config');
 const defined=value=>Object.fromEntries(Object.entries(value).filter(([,item])=>item!==undefined));
 const values={keepConfiguration:false,...defined(settings),...defined(domain),...defined(overrides)};delete values.settings;
 if(values.port===undefined)values.port=process.env.JMAKE_CONSOLE_PORT;
 if(values.baud===undefined)values.baud=process.env.JMAKE_CONSOLE_BAUD;
 if(values.port===undefined||values.baud===undefined){
  const envFile=path.join(projectDir,'.env');
  let local={};
  try {
   local=parseEnv(await fs.readFile(envFile,'utf8'));
  } catch(error) {
   if(error.code!=='ENOENT')throw new ConsoleError(`cannot read ${envFile}`,'settings',{cause:error});
  }
  if(values.port===undefined)values.port=local.JMAKE_CONSOLE_PORT;
  if(values.baud===undefined)values.baud=local.JMAKE_CONSOLE_BAUD??defaultBaud;
 }
 if(typeof values.port!=='string'||!values.port.trim()||values.port.includes('\0'))throw new ConsoleError('console port is required','config');
 const baud=values.baud;
 if(!(typeof baud==='number'&&Number.isSafeInteger(baud)&&baud>0)&&!(typeof baud==='string'&&/^[1-9][0-9]*$/.test(baud)&&Number.isSafeInteger(Number(baud))))throw new ConsoleError('baud must be a positive decimal integer','config');
 values.baud=Number(baud);
 for(const key of ['keepConfiguration','dtr','rts'])if(values[key]!==undefined&&typeof values[key]!=='boolean')throw new ConsoleError(`${key} must be boolean`,'config');
 return Object.fromEntries(['port','baud','keepConfiguration','dtr','rts'].filter(key=>values[key]!==undefined).map(key=>[key,values[key]]));
}
export async function openSession(config={},options={}) {
 if(process.platform!=='linux')throw new ConsoleError('jmake-console supports Linux only','platform');
 const stdin=fd(options.stdin,0),stdout=fd(options.stdout,1),stderr=fd(options.stderr,2);
 if(!isatty(stdin))throw new ConsoleError('interactive TTY stdin required','preflight');
 const projectDir=options.projectDir??options.context?.paths?.projectDir??process.cwd();
 const settings=await resolveSettings(config,options.overrides??{},options.context,projectDir);settings.port=path.resolve(projectDir,settings.port);options.signal?.throwIfAborted();
 let lock;try{lock=await portLock(settings.port)}catch(error){throw error instanceof ConsoleError?error:new ConsoleError(error.message,'preflight',{cause:error})}try{options.signal?.throwIfAborted()}catch(error){await lock.close();throw error}
 return await new Promise((resolve,reject)=>{
  let child;try{child=spawn(options.python??'python3',[backend,'monitor',Buffer.from(JSON.stringify(settings)).toString('base64')],{stdio:[stdin,stdout,stderr,'pipe',lock.fd],detached:false})}catch(error){lock.close().finally(()=>reject(new ConsoleError(error.message,'spawn')));return}
  let snapshot,result,reportedError,buffer='',ready=false,settled=false,abortTimer;
  const send=value=>{if(child.stdio[3]?.writable)child.stdio[3].write(JSON.stringify(value)+'\n')};
  const abort=()=>{send({stop:true});if(!abortTimer){abortTimer=setTimeout(()=>child.kill('SIGKILL'),1500);abortTimer.unref()}};options.signal?.addEventListener('abort',abort,{once:true});
  child.stdio[3]?.on('error',()=>{});child.stdio[3]?.setEncoding('utf8');child.stdio[3]?.on('data',data=>{
   buffer+=data;let newline;
   while((newline=buffer.indexOf('\n'))>=0) {
    const line=buffer.slice(0,newline);buffer=buffer.slice(newline+1);let message;
    try{message=JSON.parse(line)}catch{reportedError=new ConsoleError('invalid monitor protocol','protocol');abort();continue}
    if(message.event==='snapshot'){snapshot=message.snapshot;send(options.signal?.aborted?{stop:true}:{allow:true})}
    if(message.event==='ready'){ready=true;try {options.onReady?.({...message,monitorPid:child.pid,port:settings.port,baud:settings.baud});writeSync(stderr,`jmake-console: ${settings.port}; ${settings.baud} 8N1; Ctrl+C exits\n`)}catch(error){reportedError=new ConsoleError(error.message,'ready');abort()}}
    if(message.event==='diagnostic')reportedError=new ConsoleError(message.error,message.stage);
    if(message.event==='error')reportedError=new ConsoleError(message.error,message.stage);
    if(message.event==='closed')result=message;
   }
  });
  child.on('error',error=>{reportedError=new ConsoleError(error.message,'spawn')});
  child.on('close',async(code,signal)=>{
   if(settled)return;settled=true;if(abortTimer)clearTimeout(abortTimer);options.signal?.removeEventListener('abort',abort);
   try {
   let recovery;
   if(snapshot&&!result) {
    recovery=await new Promise(done=>{const helper=spawn(options.python??'python3',[backend,'recover',Buffer.from(JSON.stringify({...snapshot,ready})).toString('base64')],{stdio:[stdin,'ignore',stderr,'ignore',lock.fd],detached:false});helper.once('error',error=>done({code:1,error:error.message}));helper.once('close',code=>done({code}))});
   }
   if(options.signal?.aborted){const error=new ConsoleError('console cancelled','cancelled',{reason:options.signal.reason,recovery});error.name='AbortError';throw error}
   if(reportedError||!result||result.code!==0||result.restoreErrors?.length||recovery?.code)throw reportedError??new ConsoleError(!result?`console monitor exited unexpectedly (${signal??code}); recovery ${recovery?.code===0?'completed':'failed'}`:`console ${result.reason}${result.restoreErrors?.length?': '+result.restoreErrors.join('; '):''}`,'session',{result,recovery});
   await lock.close();resolve({...result,port:settings.port,baud:settings.baud});
   }catch(error){await lock.close().catch(()=>{});reject(error)}
  });
 });
}
export const commands={console:{summary:'Linux foreground raw serial console',configKey:'console',options:{port:{type:'string'},baud:{type:'string'},'keep-configuration':{type:'boolean'},dtr:{type:'boolean'},rts:{type:'boolean'}},async run(ctx,config={}) {
 if(ctx.args.length)throw new ConsoleError('console does not accept positional arguments','config');
 if(ctx.options.json)throw new ConsoleError('--json is not supported by the interactive byte console','config');
 const overrides=Object.fromEntries(Object.entries(ctx.options).filter(([key])=>key!=='json'));if(Object.hasOwn(overrides,'keep-configuration')){overrides.keepConfiguration=overrides['keep-configuration'];delete overrides['keep-configuration']}
 return openSession(config,{overrides,context:ctx,projectDir:ctx.paths.projectDir,signal:ctx.signal});
}}};
