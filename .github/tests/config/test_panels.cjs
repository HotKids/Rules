const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const root = path.resolve(__dirname, '../../..');
const read = name => fs.readFileSync(path.join(root, 'Surge/Module/Scripts', name), 'utf8');
const quiet = {log(){},error(){}};

async function tile(service, response, {client="stash", argument="", store=new Map(), now, environment, scriptMeta, intercept, timers, source}={}) {
  const requests = [], logs = [], notifications = [];
  let deadline;
  try {
    const output = await Promise.race([
      new Promise((resolve, reject) => {
        const request = (options, cb) => {
          requests.push(options);
          if(intercept && intercept(options,cb))return;
          const r = typeof response === 'function' ? response(options) : response;
          if(r.throw)throw r.throw;
          const nativeResponse=Object.prototype.hasOwnProperty.call(r,'rawResponse')?r.rawResponse:
            {status:r.status ?? 200,headers:r.headers || {},url:r.url,responseURL:r.responseURL};
          cb(r.error || null, nativeResponse,
            r.body == null ? '' : typeof r.body === 'string' ? r.body : JSON.stringify(r.body));
        };
        const ctx = {$environment:environment??(client==='stash'?{'stash-version':'1.1.5'}:{'surge-version':'5'}),
          $script:{type:client==='stash'?'tile':'generic',...scriptMeta},
          $argument:`service=${service}&mode=collapsed&notify=false&nfprice=false&${argument}`,
          $httpClient:{get:request,post:request},$done:resolve,console:{...quiet,log:(...args)=>logs.push(args.join(' '))},
          $notification:{post:(...args)=>notifications.push(args)},
          $persistentStore:{read:k=>store.get(k)||null,write:(v,k)=>{store.set(k,v);return true;}}};
        if(now)ctx.Date=class extends Date {static now(){return now();}};
        // 默认不提供计时器以覆盖 Android；时限测试注入虚拟时钟。
        if(timers)Object.assign(ctx,timers);
        try {vm.runInNewContext(source || read('media-check.js'),ctx,{timeout:1000});} catch(e){reject(e);}
      }),
      new Promise((_,reject)=>{deadline=setTimeout(()=>reject(Error('tile did not finish')),2000);})
    ]);
    return {output,requests,logs,notifications};
  } finally {clearTimeout(deadline);}
}

test('Spotify locale, no JS timers, brand color', async()=>{
  const {output,requests}=await tile('spotify',{body:'<link rel="canonical" href="https://www.spotify.com/hk-zh/premium/">'});
  assert.equal(output.content,'HK');assert.equal(output.backgroundColor,'#117C39');
  assert.equal(requests[0].timeout,8);
});
test('Unavailable service uses NO and grey',async()=>{
  const {output}=await tile('spotify',{body:'Spotify is not available in your country'});
  assert.equal(output.content,'NO');assert.equal(output.backgroundColor,'#8E8E93');
});
test('HTTP 503 remains an error',async()=>{
  const {output}=await tile('spotify',{status:503});
  assert.equal(output.content,'ER');assert.equal(output.backgroundColor,'#8E8E93');
});
test('Missing timer error is not mislabeled timeout',async()=>{
  const {output}=await tile('spotify',{error:'ReferenceError: setTimeout is not defined'});
  assert.equal(output.content,'ER');
});
test('Media display normalizes shared status labels while preserving result details',()=>{
  const source=read('media-check.js'),entry=source.lastIndexOf('(async () => {');
  assert.ok(entry>0,'media script entry must exist');
  const ctx={$environment:{},console:quiet};vm.createContext(ctx);
  vm.runInContext(source.slice(0,entry)+'\nglobalThis.format=Utils.buildContent.bind(Utils);globalThis.status=STATUS;',ctx);
  const {FAIL,ERROR,TIMEOUT,OK,COMING}=ctx.status;
  for(const [status,region,expected] of [
    [FAIL,undefined,'NO'],[FAIL,'','NO'],[FAIL,'No','NO'],[FAIL,'no','NO'],[FAIL,'NO','NO'],
    [ERROR,undefined,'ER'],[ERROR,'','ER'],[ERROR,'Error','ER'],[ERROR,'error','ER'],
    [TIMEOUT,'Timeout','TO'],[ERROR,'Invalid Key','Invalid Key'],
    [FAIL,'HK (Originals)','HK (Originals)'],[OK,'ER','ER'],[OK,'HK','HK'],
    [COMING,'Web Only','Web Only']
  ]) assert.equal(ctx.format({status,region}),expected,`${status}: ${region}`);
  assert.equal(ctx.format({status:OK,region:'HK'},'118 HKD'),'HK | 118 HKD');
});
test('Surge summary and Stash cards share NO ER and TO display labels',async()=>{
  for(const [response,expected] of [
    [{body:'Spotify is not available in your country'},'NO'],
    [{status:503},'ER'],[{error:'request timed out'},'TO']
  ]) for(const client of ['stash','surge']) {
    const {output}=await tile('spotify',response,{client});
    if(client==='stash') assert.equal(output.content,expected);
    else assert.match(output.content,new RegExp(`Spotify\\s+➟ ${expected}(?:\\n|$)`));
  }
});

test('YouTube explicit unsupported country beats country code',async()=>{
  const {output,requests}=await tile('youtube',{body:'"countryCode":"HK" YouTube Premium is not available in your country'});
  assert.equal(requests.length,1);assert.equal(output.content,'NO');
});

test('Komari preserves regex and token equals signs',()=>{
  const code=read('komari-traffic.js');const ctx={$argument:'nodes=^(?=.*HK)&token=abc==&url=https%3A%2F%2Fexample.invalid'};
  vm.createContext(ctx);vm.runInContext(code.slice(code.indexOf('const args ='),code.indexOf('const clean ='))+'\nglobalThis.parsed=args;',ctx);
  assert.equal(ctx.parsed.nodes,'^(?=.*HK)');assert.equal(ctx.parsed.token,'abc==');
  assert.equal(ctx.parsed.url,'https://example.invalid');
});
test('Komari keeps later arguments after a malformed percent sequence',()=>{
  const code=read('komari-traffic.js');const ctx={$argument:'title=100%&url=https%3A%2F%2Fexample.invalid'};
  vm.createContext(ctx);vm.runInContext(code.slice(code.indexOf('const args ='),code.indexOf('const clean ='))+'\nglobalThis.parsed=args;',ctx);
  assert.equal(ctx.parsed.title,'100%');assert.equal(ctx.parsed.url,'https://example.invalid');
});

function komariPanel({argument,store=new Map(),status,trigger}) {
  return new Promise(resolve=>{
    const calls=[],GB=2**30;
    const nodes={result:{u1:{uuid:'u1',name:'HK',weight:1,traffic_limit:100*GB,traffic_limit_type:'sum',ipv4:'192.0.2.4'}}};
    const handler=(options,cb)=>{
      calls.push(options.url);
      if(options.body&&options.body.includes('getNodesLatestStatus'))return cb(null,{status:200},JSON.stringify({result:status}));
      if(options.body)return cb(null,{status:200},JSON.stringify(nodes));
      if(options.url.includes('records/load'))return cb(null,{status:200},JSON.stringify({data:{records:[
        {time:'2020-01-01 00:00:00',net_total_up:0,net_total_down:0},
        {time:new Date(Date.now()-60000).toISOString(),net_total_up:10*GB,net_total_down:5*GB}]}}));
      cb('unexpected');
    };
    const ctx={$argument:argument,$httpClient:{get:handler,post:handler},$done:output=>resolve({output,calls,store}),
      setTimeout:()=>0,Date,console:quiet,$notification:{post(){}},
      $persistentStore:{read:key=>store.has(key)?store.get(key):null,write:(value,key)=>{store.set(key,value);return true;}}};
    if(trigger!==undefined)ctx.$trigger=trigger;
    vm.createContext(ctx);vm.runInContext(read('komari-traffic.js'),ctx);
  });
}
const komariStatus=(up,down)=>({u1:{online:true,net_total_up:up*2**30,net_total_down:down*2**30,uptime:1000}});
test('Komari cycle usage reuses the stored baseline and recalibrates after a gap',async()=>{
  const argument='url=https%3A%2F%2Fexample.invalid&usage=cycle';
  let run=await komariPanel({argument,status:komariStatus(10,5)});
  assert.equal(run.calls.filter(url=>url.includes('records/load')).length,1);
  assert.match(run.output.content,/周期 ⇅ 15\.00 \/ 100GB/);
  run=await komariPanel({argument,status:komariStatus(12,6),store:run.store});
  assert.equal(run.calls.filter(url=>url.includes('records/load')).length,0);
  assert.match(run.output.content,/周期 ⇅ 18\.00 \/ 100GB/);
  // 计数器回落（重启）时增量取新值
  run=await komariPanel({argument,status:komariStatus(1,1),store:run.store});
  assert.equal(run.calls.filter(url=>url.includes('records/load')).length,0);
  assert.match(run.output.content,/周期 ⇅ 20\.00 \/ 100GB/);
  const state=JSON.parse(run.store.get('komariCycleState'));state.u1.t-=31*60000;
  run.store.set('komariCycleState',JSON.stringify(state));
  run=await komariPanel({argument,status:komariStatus(1,1),store:run.store});
  assert.equal(run.calls.filter(url=>url.includes('records/load')).length,1);
});
test('Komari IP mask toggles on a tap reported by $trigger only',async()=>{
  const argument='url=https%3A%2F%2Fexample.invalid&ip=true';
  let run=await komariPanel({argument,status:komariStatus(1,1),trigger:'auto-interval'});
  assert.match(run.output.content,/192\.\*\*\*\.\*\*\*\.4/);
  run=await komariPanel({argument,status:komariStatus(1,1),store:run.store,trigger:'button'});
  assert.match(run.output.content,/192\.0\.2\.4/);
  run=await komariPanel({argument,status:komariStatus(1,1),store:run.store,trigger:'auto-interval'});
  assert.match(run.output.content,/192\.0\.2\.4/);
  assert.equal(run.store.has('komariIpLastRun'),false);
  // 无 $trigger 时回退时间判定：首次运行只记录基线
  run=await komariPanel({argument,status:komariStatus(1,1)});
  assert.match(run.output.content,/192\.\*\*\*\.\*\*\*\.4/);assert.equal(run.store.has('komariIpLastRun'),true);
});

function airportPanel(argument,handler) {
  return new Promise(resolve=>{
    const calls=[];
    const client=method=>(options,cb)=>{calls.push([method,options.timeout]);handler(method,options,cb);};
    const ctx={$argument:argument,$httpClient:{get:client('get'),head:client('head')},
      $done:output=>resolve({output,calls}),setTimeout:()=>0,Date,console:quiet};
    vm.createContext(ctx);vm.runInContext(read('airport-traffic.js'),ctx);
  });
}
const airportHeaders={'Subscription-Userinfo':'upload=1073741824; download=1073741824; total=10737418240; expire=0'};
test('Airport panel reads the header with HEAD and survives malformed arguments',async()=>{
  const {output,calls}=await airportPanel('sub=A%23https%3A%2F%2Fexample.invalid&title=100%',
    (method,options,cb)=>cb(null,{status:200,headers:airportHeaders}));
  assert.deepEqual(calls.map(call=>call[0]),['head']);
  assert.ok(calls[0][1]>=1&&calls[0][1]<=9,'timeout is in seconds');
  assert.match(output.title,/^100% \|/);assert.match(output.content,/A\n用量：2\.00 GB ｜ 8\.00 GB/);
});
test('Airport panel falls back to GET and isolates request failures',async()=>{
  let run=await airportPanel('sub=https%3A%2F%2Fexample.invalid',
    (method,options,cb)=>method==='head'?cb(null,{status:405,headers:{}}):cb(null,{status:200,headers:airportHeaders}));
  assert.deepEqual(run.calls.map(call=>call[0]),['head','get']);
  assert.ok(run.calls[1][1]<=9,'timeout is in seconds');assert.match(run.output.content,/2\.00 GB/);
  run=await airportPanel('sub=https%3A%2F%2Fexample.invalid',()=>{throw new Error('boom');});
  assert.match(run.output.content,/获取失败/);
});
test('Airport panel shows the expiry day as expiring today',async()=>{
  const now=new Date(),day=`${now.getFullYear()}${String(now.getMonth()+1).padStart(2,'0')}${String(now.getDate()).padStart(2,'0')}`;
  const {output}=await airportPanel(`sub=https%3A%2F%2Fexample.invalid&expire=${day}`,
    (method,options,cb)=>cb(null,{status:200,headers:airportHeaders}));
  assert.match(output.content,/今日到期/);
});

test('friDay capture skips the store write when the token is unchanged',async()=>{
  const code=read('friday-checkin.js');
  const part=code.slice(code.indexOf('async function Capture('),code.indexOf('// 用 fet-token 换 accessToken'));
  const run=async store=>{
    let writes=0;
    const ctx={store,today:()=> '2026-09-29',notify(){},doSign:async()=>'',
      $request:{url:'https://vbmspxy.video.friday.tw/apiv2/member/get',headers:{Authorization:'Bearer token-a'}},
      $:{debug(){},setjson(){writes++;},name:'test'}};
    vm.createContext(ctx);await vm.runInContext(part+'\nCapture(store)',ctx);
    return writes;
  };
  assert.equal(await run({signedDate:'2026-09-29',accessToken:'token-a'}),0);
  assert.equal(await run({signedDate:'2026-09-29',accessToken:'token-old'}),1);
});

async function friday(response, rejected=false) {
  const code=read('friday-checkin.js');
  const part=code.slice(code.indexOf('async function doSign('),code.indexOf('function req('))+
    code.slice(code.indexOf('function Checkin('),code.indexOf('function Points('));
  const ctx={store:{},CODE:{OK:'0000',SIGNED:'2302'},today:()=> '2026-09-29',
    req:()=>rejected?Promise.reject(Error('timeout')):Promise.resolve(response),Points:async()=>'',
    $:{debug(){},toStr:JSON.stringify,error(){},setjson(){},name:'test'}};
  vm.createContext(ctx);await vm.runInContext(part+'\ndoSign("token",store)',ctx);
  return ctx.store;
}
test('friDay failures leave retry available',async()=>{
  for(const r of [{status:500,data:{}},{status:200,data:{code:'9999'}},{status:401,data:{}}])
    assert.equal((await friday(r)).signedDate,undefined);
  assert.equal((await friday(null,true)).signedDate,undefined);
});
test('friDay success and already-signed save the date',async()=>{
  for(const code of ['0000','2302']) assert.equal((await friday({status:200,data:{code}})).signedDate,'2026-09-29');
});
test('Unknown risk never renders a numeric score',()=>{
  const code=read('ip-security.js');const part=code.slice(code.indexOf('function riskText('),code.indexOf('function maskIP('));
  const ctx={CONFIG:{riskLevels:[{max:100,label:'Risk',color:'#123456'}]},t:value=>value};
  vm.createContext(ctx);vm.runInContext(part,ctx);
  assert.equal(ctx.formatRisk({score:null,source:'Unavailable'}),'未知（检测失败）');
  assert.equal(ctx.riskText(null).color,'#9E9E9E');
  assert.match(ctx.formatRisk({score:0,source:'Test'}),/^0%/);
});

test('Surge skips legacy unknown or erroneous IP type caches and retries IPPure',async()=>{
  const now=100000000, ip='198.51.100.10';
  for(const partial of [
    {ipType:'机房 IP',ipSrc:'未知'},
    {ipType:'未知',ipSrc:'原生 IP'},
    {ipType:'Error',ipSrc:'原生 IP'},
    {ipType:'住宅 IP',ipSrc:'Timeout'}
  ]) {
    const store=new Map([['ipTypeCache',JSON.stringify({ip,...partial,ts:now/1000})]]);
    const r=await ipPanel({client:'surge',store,now,
      ippureData:{ip,isResidential:false,isBroadcast:false,fraudScore:0}});
    assert.ok(r.requests.some(o=>o.url==='https://my.ippure.com/v1/info'));
    assert.match(r.output.content,/IP 类型：机房 IP \| 原生 IP/);
    const saved=surgeCached(store,'ipTypeCache');
    assert.equal(saved.ipType,'机房 IP');assert.equal(saved.ipSrc,'原生 IP');
  }
});

test('Surge ProxyCheck partial type stays visible without a cache and is retried next refresh',async()=>{
  const store=new Map(), now=100000000;
  const failed=await ipPanel({client:'surge',store,now,intercept(o,cb){
    if(o.url.includes('ippure')) {cb(null,{status:503},'');return true;}
    if(o.url.includes('proxycheck')) {
      cb(null,{status:200},JSON.stringify({'198.51.100.10':{risk:12,type:'Hosting'}}));return true;
    }
  }});
  assert.match(failed.output.content,/IP 类型：机房 IP \| 未知/);
  assert.equal(store.has('ipTypeCache'),false);
  const recovered=await ipPanel({client:'surge',store,now:now+600000,
    ippureData:{ip:'198.51.100.10',isResidential:false,isBroadcast:false,fraudScore:12}});
  assert.ok(recovered.requests.some(o=>o.url==='https://my.ippure.com/v1/info'));
  assert.match(recovered.output.content,/IP 类型：机房 IP \| 原生 IP/);
  assert.equal(surgeCached(store,'ipTypeCache').ipSrc,'原生 IP');
});

test('IPPure diagnostics identify IPv6 info against the panel IPv4 and expose the card failure',async()=>{
  const store=new Map(), infoIP='2001:db8::44';
  const r=await ipPanel({client:'surge',store,now:100000000,
    ippureData:{ip:infoIP,countryCode:'HK'},intercept(o,cb){
      if(o.url==='https://my.ippure.com/v1/card') {
        cb(null,{status:400,headers:{'content-type':'text/plain'}},
          'Too many redirects\nPlease go to https://my.ippure.com/v1/card manually');return true;
      }
    }});
  const log=r.logs.filter(line=>line.startsWith('IPPure ')).join('\n');
  assert.match(log,/返回地址: 2001:db8::44; 地址族=IPv6/);
  assert.match(log,/info=2001:db8::44; 面板出口IPv4=198\.51\.100\.10; 不一致/);
  assert.match(log,/HTTP=400; Content-Type=text\/plain; 正文类型=\[object String\]/);
  assert.match(log,/Too many redirects/);assert.match(log,/返回地址: 未取得有效 IP/);
  assert.deepEqual(r.requests.filter(o=>o.url.startsWith('https://my.ippure.com/')).map(o=>o.url),[
    'https://my.ippure.com/v1/info','https://my.ippure.com/v1/card'
  ]);
  assert.match(r.output.content,/IP 类型：住宅 IP \| 未知/);
  assert.equal(store.has('ipTypeCache'),false);
});

test('IPPure diagnostics confirm a matching IPv4 without changing a valid zero and false result',async()=>{
  const store=new Map();
  const r=await ipPanel({client:'surge',store,now:100000000,argument:'risk_api=ippure',
    ippureData:{ip:'198.51.100.10',fraudScore:0,isResidential:false,isBroadcast:false}});
  const log=r.logs.filter(line=>line.startsWith('IPPure ')).join('\n');
  assert.match(log,/返回地址: 198\.51\.100\.10; 地址族=IPv4/);
  assert.match(log,/info=198\.51\.100\.10; 面板出口IPv4=198\.51\.100\.10; 一致/);
  assert.match(r.output.content,/0% 极度纯净 \(IPPure\)/);
  assert.match(r.output.content,/IP 类型：机房 IP \| 原生 IP/);
  assert.equal(surgeCached(store,'riskScoreCache').score,0);
  assert.equal(r.requests.filter(o=>o.url.startsWith('https://my.ippure.com/')).length,1);
});

test('IPPure diagnostics mark missing IPs and mask response addresses and credentials',async()=>{
  const privateValues=['INFO-TOKEN','INFO-KEY','INFO-COOKIE','URL-TOKEN','URL-TRACE'];
  for(const mask of [1,2]) {
    const r=await ipPanel({client:'surge',now:100000000,argument:`mask_ip=${mask}`,
      ippureData:{code:429,message:'rate limit',token:privateValues[0],api_key:privateValues[1],cookie:privateValues[2]},
      intercept(o,cb){
        if(o.url==='https://my.ippure.com/v1/card') {
          cb(null,{status:400,headers:{'Content-Type':'text/plain','Set-Cookie':'HEADER-COOKIE'}},
            'Too many redirects: 198.51.100.41 / 2001:db8::41 '+
            'https://my.ippure.com/v1/card?token='+privateValues[3]+'&trace='+privateValues[4]);return true;
        }
      }});
    const log=r.logs.filter(line=>line.startsWith('IPPure ')).join('\n');
    assert.match(log,/返回地址: 未返回有效 IP; 地址族=无法确认/);
    assert.match(log,/IPPure IP 对照: info=未取得 IP; .*无法确认/);
    if (mask===1) assert.match(log,/响应摘要: .*"code":429.*rate limit/);
    else assert.doesNotMatch(log,/正文摘要|响应摘要/);
    assert.doesNotMatch(log,/198\.51\.100\.41|2001:db8::41|HEADER-COOKIE/);
    for(const value of privateValues)assert.equal(log.includes(value),false,value);
    if(mask===1)assert.match(log,/198\.\*\*\*\.\*\*\*\.41/);
    else assert.doesNotMatch(log,/198\.51\.100\.10|2001:|198\.\*\*\*\.\*\*\*\.41/);
    const bodySummary=r.logs.find(line=>line.startsWith('IPPure /v1/card 正文摘要: '));
    if(mask===1)assert.ok(bodySummary.length<=630);
  }
});

// Mirror the SVG text labels returned by IPPure. Only the address field identifies the visitor.
function purityCard(ip, tags, score=42, extra='') {
  const fields=['IP地址：',ip,'IP风险系数：',score+'% 微风险','IP标签：',...tags];
  return '<svg xmlns="http://www.w3.org/2000/svg">'+extra+
    fields.map(text=>'<text x="20">\n'+text+'\n</text>').join('')+'</svg>';
}

test('Surge accepts verified IPv4 card fields after info fails and shares one request for score and type',async()=>{
  for(const tags of [['住宅 IP','原生 IP'],['机房 IP','广播 IP']]) {
    const store=new Map(),ip='198.51.100.10';
    const r=await ipPanel({client:'surge',store,now:100000000,argument:'risk_api=ippure',intercept(o,cb){
      if(o.url.endsWith('/v1/info')) {cb(null,{status:503},'unavailable');return true;}
      if(o.url.endsWith('/v1/card')) {cb(null,{status:200},purityCard(ip,tags,0));return true;}
    }});
    assert.deepEqual(r.requests.filter(o=>o.url.startsWith('https://my.ippure.com/')).map(o=>o.url),[
      'https://my.ippure.com/v1/info','https://my.ippure.com/v1/card'
    ]);
    assert.ok(r.output.content.includes('IP 类型：'+tags.join(' | ')));
    assert.match(r.output.content,/0% 极度纯净 \(IPPure\)/);
    const saved=surgeCached(store,'ipTypeCache');
    assert.equal(saved.ipType,tags[0]);assert.equal(saved.ipSrc,tags[1]);
    assert.equal(surgeCached(store,'riskScoreCache').score,0);
  }
});

test('Surge rejects 400, maintenance pages and ambiguous or wrong-address cards before ProxyCheck',async()=>{
  const ip='198.51.100.10',other='2001:db8::44',tags=['机房 IP','广播 IP'];
  for(const [status,error,body] of [
    [400,null,'Too many redirects'],[400,null,purityCard(ip,tags)], [200,'native error',purityCard(ip,tags)],
    [200,null,'<html>Maintenance, hosting</html>'], [200,null,''],[200,null,'住宅 IP · 广播 IP'],
    [200,null,purityCard(other,tags,94,'<title>'+ip+'</title>')],
    [200,null,purityCard('',tags)],
  ]) {
    const r=await ipPanel({client:'surge',now:100000000,argument:'risk_api=ippure',
      ippureData:{ip:other,fraudScore:94,isResidential:false,isBroadcast:true},intercept(o,cb){
        if(o.url.endsWith('/v1/card')) {cb(error,{status},body);return true;}
      }});
    assert.match(r.output.content,/IP 类型：住宅 IP \| 未知/);
    assert.ok(r.requests.some(o=>o.url.includes('proxycheck')));
    assert.equal(r.store.has('ipTypeCache'),false);
    const risk=surgeCached(r.store,'riskScoreCache');
    assert.equal(risk.source,'ProxyCheck');
    assert.notEqual(risk.score,94);
  }
});

test('Surge keeps verified partial fields and treats missing or nonboolean source values as unknown',async()=>{
  const ip='198.51.100.10';
  for(const invalid of [undefined,null,'false']) {
    const result=await ipPanel({client:'surge',ippureData:{ip,isResidential:false,isBroadcast:invalid}});
    assert.match(result.output.content,/IP 类型：机房 IP \| 未知/);
    assert.equal(result.store.has('ipTypeCache'),false);
    assert.ok(result.requests.some(o=>o.url.endsWith('/v1/card')));
  }
  const result=await ipPanel({client:'surge',argument:'risk_api=ippure',ippureData:{ip,fraudScore:8,isResidential:true},intercept(o,cb){
    if(o.url.endsWith('/v1/card')) {cb(null,{status:200},purityCard(ip,['原生 IP']));return true;}
  }});
  assert.match(result.output.content,/IP 类型：住宅 IP \| 原生 IP/);
  assert.equal(result.requests.some(o=>o.url.includes('proxycheck')),false);
});

test('Surge complete info is never used without a matching address and legacy verified-looking caches are refreshed',async()=>{
  const ip='198.51.100.10',ts=100000;
  for(const address of [undefined,'198.51.100.11','2001:db8::44']) {
    const store=new Map(Object.entries({
      ipTypeCache:JSON.stringify({ip,ts,ipType:'住宅 IP',ipSrc:'原生 IP'}),
      riskScoreCache:JSON.stringify({ip,ts,source:'IPPure',score:94,api:'ippure',hasKey:false}),
      lastNetworkInfoEvent:JSON.stringify({localIP:'203.0.113.2',outIP:ip,outIPv6:null,complete:true})
    }));
    const r=await ipPanel({client:'surge',now:ts*1000,store,virtualTimers:true,
      argument:'TYPE=EVENT&event_delay=0.001&risk_api=ippure',
      ippureData:{ip:address,isResidential:true,isBroadcast:false,fraudScore:94},intercept(o,cb) {
        if(o.url.endsWith('/v1/card')) {cb(null,{status:200},purityCard(ip,['广播 IP','机房 IP'],40));return true;}
      }});
    assert.match(r.notifications[0][2],/40% 一般 \(IPPure\).*机房 IP · 广播 IP/);
    assert.ok(r.requests.some(o=>o.url.endsWith('/v1/card')));
    assert.equal(surgeCached(store,'riskScoreCache').score,40);
    assert.equal(surgeCached(store,'ipTypeCache').ipSrc,'广播 IP');
  }
});

test('Surge failed card responses cannot supply a score or complete an event',async()=>{
  const r=await ipPanel({client:'surge',now:100000000,virtualTimers:true,
    argument:'TYPE=EVENT&event_delay=0.001&risk_api=ippure',ippureData:{},intercept(o,cb){
      if(o.url.endsWith('/v1/card')) {cb(null,{status:400},purityCard('198.51.100.10',['机房 IP','广播 IP']));return true;}
    }});
  assert.match(r.notifications[0][2],/风控：12% 极度纯净 \(ProxyCheck\) \| 类型：住宅 IP · 未知/);
  for(const key of ['ipTypeCache','lastNetworkInfoEvent'])assert.equal(r.store.has(key),false,key);
});

test('Surge mask_ip=2 hides rDNS and IPs in panel, diagnostic data and default logs',async()=>{
  const ip='198.51.100.10', reverseDNS='host-198-51-100-10.example';
  const r=await ipPanel({client:'surge',now:100000000,argument:'mask_ip=2',outIPv6:'2001:db8::44',
    recentRequests:[{URL:'https://1.1.1.1/cdn-cgi/trace',policyName:'Node 192.0.2.1',remoteAddress:'192.0.2.1:443 (Proxy)'}],
    ippureData:{ip,message:reverseDNS},intercept(o,cb) {
      if(o.url.endsWith('/v1/card')) {cb(null,{status:400},'Error for '+reverseDNS);return true;}
      if(o.url.includes('ipinfo.io')) {cb(null,{status:200},JSON.stringify({country:'SG',hostname:reverseDNS}));return true;}
    }});
  assert.doesNotMatch(r.output.content,/rDNS/);
  assert.ok(!r.logs.some(line=>line.includes('反向 DNS:')));
  const visible=[r.output.title,r.output.content,...r.logs].join('\n');
  for(const value of [ip,'203.0.113.2','192.0.2.1','2001:db8::44',reverseDNS])
    assert.equal(visible.includes(value),false,value);
});

test('Surge all-failed type and risk probes remain visibly unknown without caching',async()=>{
  const store=new Map();
  const r=await ipPanel({client:'surge',store,now:100000000,riskFailure:true,intercept(o,cb){
    if(o.url==='https://my.ippure.com/v1/card') {cb('request failed',{status:503},'');return true;}
  }});
  assert.match(r.output.content,/未知（检测失败）/);
  assert.match(r.output.content,/IP 类型：未知 \| 未知/);
  assert.equal(store.has('ipTypeCache'),false);assert.equal(store.has('riskScoreCache'),false);
});

test('Surge ignores invalid legacy risk cache values and sources before querying fresh results',async()=>{
  const now=100000000;
  for(const invalid of [
    {score:null,source:'ProxyCheck'},
    {score:'未知',source:'ProxyCheck'},
    {score:'42',source:'ProxyCheck'},
    {score:-1,source:'ProxyCheck'},
    {score:101,source:'ProxyCheck'},
    {score:0,source:'Unavailable'},
    {score:0,source:'Error'}
  ]) {
    const store=new Map([['riskScoreCache',JSON.stringify({
      ip:'198.51.100.10',api:'',hasKey:false,ts:now/1000,...invalid
    })]]);
    const r=await ipPanel({client:'surge',store,now});
    assert.ok(r.requests.some(o=>o.url.includes('proxycheck')));
    assert.match(r.output.content,/12% 极度纯净 \(ProxyCheck\)/);
    const saved=surgeCached(store,'riskScoreCache');
    assert.equal(saved.score,12);assert.equal(saved.source,'ProxyCheck');
  }
});

test('Surge reuses successful zero risk and complete false type results',async()=>{
  const store=new Map(), now=100000000;
  await ipPanel({client:'surge',store,now,
    ippureData:{ip:'198.51.100.10',isResidential:false,isBroadcast:false,fraudScore:0},
    intercept(o,cb){
      if(o.url.includes('proxycheck')) {
        cb(null,{status:200},JSON.stringify({'198.51.100.10':{risk:0,type:'Hosting'}}));return true;
      }
    }});
  const cached=await ipPanel({client:'surge',store,now:now+600000,riskFailure:true});
  assert.match(cached.output.content,/0% 极度纯净 \(ProxyCheck\)/);
  assert.match(cached.output.content,/IP 类型：机房 IP \| 原生 IP/);
  assert.equal(cached.requests.some(o=>/ippure|proxycheck|scamalytics|ipqualityscore/.test(o.url)),false);
});

test('Stash skips unknown or error risk fields while keeping a valid false field',async()=>{
  const now=100000000, key='stash.ip-security.last-good.v1', id='risk:198.51.100.10';
  const store=new Map([[key,JSON.stringify({[id]:{ts:now,fields:{
    score:{value:'未知',ts:now},isResidential:{value:'Error',ts:now},isBroadcast:{value:false,ts:now}
  }}})]]);
  const r=await ipPanel({store,now:now+600000,argument:'tile=risk&mode=collapsed',
    ippureData:{ip:'198.51.100.10',fraudScore:'Error',isResidential:'未知'}});
  assert.match(r.output.content,/类型未知 · 原生 IP/);
  const fields=JSON.parse(store.get(key))[id].fields;
  assert.deepEqual(Object.keys(fields),['isBroadcast']);assert.equal(fields.isBroadcast.value,false);
  assert.equal(fields.isBroadcast.ts,now);
});

test('Generated Mihomo scripts run with both subscription variants',()=>{
  for(const name of fs.readdirSync(path.join(root,'Clash/Script')).filter(n=>n.endsWith('.js'))){
    const code=fs.readFileSync(path.join(root,'Clash/Script',name),'utf8');
    const main=new Function(code+'\nreturn main;')();
    for(const input of [{proxies:[{name:'HK01',type:'ss',server:'1.2.3.4'}]},
      {proxies:[{name:'US 02',type:'vmess',server:'n.example'}],dns:{'proxy-server-nameserver':['https://p.example/dq']},hosts:{'n.example':'1.2.3.4'}}]) {
      const output=main(input);
      assert.ok(output['proxy-groups'].length);assert.ok(output.rules.length);
    }
  }
});

// Surge 评分/类型缓存按出口 IP 保存多条，取出指定 IP 的那一条。
function surgeCached(store, key, ip='198.51.100.10') {
  return JSON.parse(store.get(key))[ip];
}

async function ipPanel({client='stash', argument='', store=new Map(), outIP='198.51.100.10',
  outIPv6=null, localIP='203.0.113.2', riskFailure=false, missingNotification=false,
  notificationThrows=false, ipFailure=false, timers=false, ippureData, dnsFailure=false,
  scriptType='tile', intercept, now, storageThrows=false, system, virtualTimers=false, recentRequests, apiIntercept, network, trigger, onSchedule}={}) {
  const requests=[], rawRequests=[], notifications=[], apiCalls=[], outputs=[], handles=[], logs=[], requestEvents=[], timerEvents=[];
  const nativeNow=Date.now.bind(Date);
  const clockStart=now===undefined?100000000:now;
  let clockTime=clockStart, nextTimer=0, timerPump=false, finishedAt;
  const activeTimers=new Map();
  const testNow=()=>virtualTimers?clockTime:now===undefined?nativeNow():now;
  const schedule=(fn,ms)=>{
    timerEvents.push({at:testNow(),delay:ms});
    if(onSchedule)onSchedule(fn,ms);
    if(!virtualTimers){const handle=setTimeout(fn,ms);handles.push(handle);return handle;}
    const handle=++nextTimer;activeTimers.set(handle,{at:clockTime+ms,fn});
    if(!timerPump){timerPump=true;setImmediate(pumpTimers);}
    return handle;
  };
  const cancel=handle=>{if(virtualTimers)activeTimers.delete(handle);else clearTimeout(handle);};
  const pumpTimers=()=>{
    timerPump=false;
    const next=[...activeTimers.entries()].sort((a,b)=>a[1].at-b[1].at)[0];
    if(!next)return;
    activeTimers.delete(next[0]);clockTime=next[1].at;next[1].fn();
    if(activeTimers.size&&!timerPump){timerPump=true;setImmediate(pumpTimers);}
  };
  let deadline;
  try {
    const output=await Promise.race([
      new Promise((resolve,reject)=>{
        const request=(raw,cb)=>{
          rawRequests.push(raw);
          const options=typeof raw==='string'?{url:raw,headers:{}}:{headers:{},...raw};
          requests.push(options);
          requestEvents.push({url:options.url,at:testNow(),timeout:options.timeout,rawType:typeof raw});
          if(intercept && intercept(options,cb,{schedule,now:testNow})) return;
          const url=options.url;
          let body, status=200;
          if(url.includes('bilibili')) body={data:{addr:localIP,country:'中国',province:'广东',city:'深圳',isp:'电信'}};
          else if(url.includes('2606:4700') || url.includes('api-ipv6') || url.includes('api6.ipify.org')) {
            if(outIPv6) body=url.includes('trace')?`ip=${outIPv6}\nloc=SG`:{ip:outIPv6};
            else status=503;
          }
          else if(url.includes('cdn-cgi/trace') || url.includes('api-ipv4')) {
            if(ipFailure) status=503;
            else body=url.includes('trace')?`ip=${outIP}\nloc=SG`:{ip:outIP,country_code:'SG'};
          }
          else if(url.includes('api.ipify.org')) {
            if(ipFailure) status=503;
            else body={ip:outIP};
          }
          else if(url.includes('proxycheck')) {
            if(riskFailure) status=503;
            else body={[outIP]:{risk:12,type:'Residential'}};
          }
          else if(url.includes('ippure') || url.includes('scamalytics')) {
            if(riskFailure) {status=503;body='<html>service unavailable</html>';}
            else body=ippureData===undefined?{ip:ipFailure?null:outIP,isResidential:true,isBroadcast:false,fraudScore:12}:ippureData;
          }
          else if(url.includes('edns')) {if(dnsFailure)status=503;else body={dns:{ip:'203.0.113.53',geo:'China - Example DNS'}};}
          else if(url.includes('opendata.baidu')) body={status:'0',data:[{location:'广东省深圳市 电信'}]};
          else if(url.includes('ip-api.com')) body={status:'success',country:'台湾',countryCode:'TW',regionName:'台湾',city:'台北市',isp:'Example Telecom',org:'Example'};
          else if(url.includes('ipinfo')) body={country:'SG',city:'Singapore',org:'AS64500 Example'};
          else if(url.includes('ip.sb')) body={country_code:'CN',country:'China',city:'Shenzhen',isp:'Example'};
          else throw Error(`unexpected request: ${url}`);
          cb(null,{status},typeof body==='string'?body:JSON.stringify(body||{}));
        };
        const ctx={$argument:argument,$httpClient:{get:request},console:{log:(...v)=>logs.push(v.join(' ')),error:(...v)=>logs.push(v.join(' '))},
          $persistentStore:{read:k=>{if(storageThrows)throw Error("store unavailable");return store.get(k)||null;},write:(v,k)=>{if(storageThrows)throw Error("store unavailable");store.set(k,v);return true;}},
          $done:o=>{outputs.push(o);finishedAt=testNow();resolve(o);}};
        if(client==='stash') {
          ctx.$environment={'stash-version':'1.1.5',system};ctx.$script={type:scriptType};
          // No $httpAPI; no JS timers unless explicitly requested.
        } else {
          ctx.$input={purpose:'panel'};
          if(network)ctx.$network=network;
          if(trigger!==undefined)ctx.$trigger=trigger;
          ctx.$httpAPI=(method,path,body,cb)=>{
            apiCalls.push(path);
            if(apiIntercept && apiIntercept(method,path,cb,{schedule,now:testNow}))return;
            cb(path==='/v1/traffic'?{interface:{en0:{in:2048,out:1024}}}:
              {requests:recentRequests ?? [{URL:'https://1.1.1.1/cdn-cgi/trace',policyName:'Test Proxy',remoteAddress:'192.0.2.1:443 (Proxy)'}]});
          };
        }
        if(now!==undefined||virtualTimers)ctx.Date=class extends Date{static now(){return testNow();}};
        if(timers || virtualTimers || client==='surge') {
          ctx.setTimeout=schedule;ctx.clearTimeout=cancel;
        }
        if(!missingNotification) ctx.$notification={post:(...args)=>{
          if(notificationThrows) throw Error('notification unavailable');notifications.push(args);
        }};
        try {vm.runInNewContext(read('ip-security.js'),ctx,{timeout:1000});} catch(e){reject(e);}
      }),
      new Promise((_,reject)=>{deadline=setTimeout(()=>reject(Error('IP panel did not finish')),2000);})
    ]);
    // Drain continuations to catch accidental second completion.
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(outputs.length,1);
    return {output,requests,rawRequests,notifications,apiCalls,store,logs,requestEvents,timerEvents,elapsed:finishedAt-clockStart};
  } finally {clearTimeout(deadline);handles.forEach(clearTimeout);activeTimers.clear();}
}

test('IP shared logs combine card and notification runs without changing their results',async()=>{
  const store=new Map();
  for(const tile of ['summary','outbound','local','risk']) {
    const r=await ipPanel({argument:`tile=${tile}&mode=${tile==='summary'?'home':'collapsed'}&notify=false&log=shared`,store});
    assert.equal(r.logs.length,0);assert.ok(r.output.content);
    assert.ok(store.has('stash_ip_security_log_v1:'+tile));
  }
  const monitor=await ipPanel({argument:'task=monitor&notify=true&log=shared',store});
  assert.equal(monitor.logs.length,0);assert.ok(store.has('stash_ip_security_log_v1:notify'));
  const snapshots=new Map(store);
  const collect=await ipPanel({argument:'task=logs',store,timers:true});
  assert.equal(collect.requests.length,0);assert.equal(collect.notifications.length,0);
  assert.equal(collect.timerEvents.length,0);
  for(const scope of ['summary','outbound','local','risk','notify'])assert.ok(collect.logs.some(line=>line.includes(`[${scope}]`)),scope);
  for(const [key,value] of snapshots)assert.equal(store.get(key),value);
  assert.equal((await ipPanel({argument:'task=logs',store})).logs.length,0);
  await ipPanel({argument:'tile=local&mode=collapsed&notify=false&log=shared',store});
  const fresh=await ipPanel({argument:'task=logs',store});
  assert.ok(fresh.logs.length>0);assert.ok(fresh.logs.every(line=>line.includes('[local]')));
});
test('IP shared log queues stay bounded and storage failures preserve the card',async()=>{
  const store=new Map();
  for(let i=0;i<24;i++)await ipPanel({argument:'tile=local&mode=collapsed&notify=false&log=shared',store});
  const entries=JSON.parse(store.get('stash_ip_security_log_v1:local'));
  assert.equal(entries.length,60);assert.equal(new Set(entries.map(e=>e.id)).size,60);
  assert.equal((await ipPanel({argument:'task=logs',store})).logs.length,60);
  const failed=await ipPanel({argument:'tile=local&mode=collapsed&notify=false&log=shared',storageThrows:true});
  assert.ok(failed.output.content);assert.ok(failed.logs.length>0);
});

test('Stash home summary keeps full geography and organization in the approved dual-stack layout',async()=>{
  const {output,requests,notifications,apiCalls,store}=await ipPanel({
    argument:'tile=summary&mode=home&notify=true&proxy=HK%20%E8%8A%82%E7%82%B9',
    outIPv6:'2001:db8:85a3::8a2e:370:7334',
    ippureData:{ip:'198.51.100.10',fraudScore:42,isResidential:true,isBroadcast:false},
    intercept(o,cb) {
      if(o.url.includes('ip-api.com')) {
        cb(null,{status:200},JSON.stringify({status:'success',country:'香港',countryCode:'HK',
          regionName:'東區',city:'Kai Tsui Court',isp:'Fallback ISP'}));return true;
      }
      if(o.url.includes('ipinfo')) {
        cb(null,{status:200},JSON.stringify({country:'HK',org:'AS64500 HKT Limited'}));return true;
      }
    }
  });
  assert.equal(output.title,'IP 信息卡');assert.equal(output.backgroundColor,'#FFC107');
  assert.equal(output.content,[
    'IP 风险系数：42% 微风险','IP 类型：住宅 IP · 原生 IP','',
    '本地 IP：203.0.113.2','地区：🇨🇳 中国 广东 深圳','运营商：中国电信','',
    '出口 IP⁴：198.51.100.10','出口 IP⁶：2001:db8:85a3::8a2e:370:7334',
    '地区：🇭🇰 Kai Tsui Court, 東區, 香港','运营商：HKT Limited','',
    'DNS 解析器：查询失败','指定策略：HK 节点'
  ].join('\n'));
  assert.equal(output.url,'https://ippure.com');assert.equal(requests.length,7);
  assert.equal(requests.filter(r=>r.url.includes('ippure')).length,1);
  assert.equal(output.icon,undefined); // Preserve the IPPure icon supplied by the override.
  assert.deepEqual(apiCalls,[]);assert.deepEqual(notifications,[]);
  assert.ok(![...store.keys()].some(key=>/monitor|lastNetworkInfoEvent/.test(key)));
  for(const r of requests) assert.equal(r.headers['X-Stash-Selected-Proxy'],
    /bilibili|opendata|api\.ip\.sb\/geoip\//.test(r.url)?'DIRECT':encodeURIComponent('HK 节点'));
});

test('Stash home and risk tiles use the same localized risk label',async()=>{
  const ippureData={ip:'198.51.100.10',fraudScore:2,isResidential:true,isBroadcast:false};
  for(const [lang,label,level,type] of [
    ['zh-Hans','IP 风险系数','极度纯净','住宅 IP · 原生 IP'],
    ['zh-Hant','IP 風險係數','極度純淨','住宅 IP · 原生 IP'],
    ['en','IP risk score','Very clean','Residential IP · Native IP']]) {
    const run=arg=>ipPanel({system:'Windows',argument:arg+'&lang='+lang,ippureData});
    const summary=await run('tile=summary&mode=home');
    const tile=await run('tile=risk&mode=collapsed');
    assert.equal(summary.output.content.split('\n')[0],label+(lang==='en'?': ':'：')+'2% '+level);
    assert.equal(tile.output.title,label+'\n2% '+level);
    assert.equal(tile.output.content,type);
  }
});

test('Stash summary and purity keep dynamic colors at all six Surge risk boundaries',async()=>{
  for(const [score,label,color] of [[0,'极度纯净','#0D6E3D'],[15,'极度纯净','#0D6E3D'],[16,'纯净','#2E9F5E'],[25,'纯净','#2E9F5E'],[26,'一般','#8BC34A'],[40,'一般','#8BC34A'],[41,'微风险','#FFC107'],[50,'微风险','#FFC107'],[51,'一般风险','#FF9800'],[70,'一般风险','#FF9800'],[71,'极度风险','#F44336'],[100,'极度风险','#F44336'],[null,'暂无有效评分','#9E9E9E'],[101,'暂无有效评分','#9E9E9E']]) {
    const ippureData={ip:'198.51.100.10',fraudScore:score,isResidential:false,isBroadcast:true};
    const summary=await ipPanel({argument:'tile=summary&mode=home',ippureData});
    const collapsed=await ipPanel({argument:'tile=risk&mode=collapsed',ippureData});
    assert.equal(summary.output.backgroundColor,collapsed.output.backgroundColor);
    assert.equal(summary.output.backgroundColor,color);assert.ok(collapsed.output.title.includes(label));
    const [scoreLine,typeLine]=summary.output.content.split('\n');
    assert.equal(scoreLine,'IP 风险系数：'+collapsed.output.title.split('\n')[1]);
    assert.equal(typeLine,'IP 类型：'+collapsed.output.content);
    assert.match(summary.output.content,/IP 类型：机房 IP · 广播 IP/);
  }
});

test('Stash home summary retains independent results, hides absent IPv6 and honors masking',async()=>{
  for(const failure of [{riskFailure:true},{localIP:null},{ipFailure:true},
    {riskFailure:true,localIP:null,ipFailure:true}]) {
    const {output}=await ipPanel({argument:'tile=summary&mode=home',...failure});
    assert.equal(output.title,'IP 信息卡');
    assert.match(output.content,failure.riskFailure?/IP 风险系数：暂无有效评分/:/IP 风险系数：12% 极度纯净/);
    assert.match(output.content,failure.localIP===null?/本地 IP：查询失败/:/本地 IP：203\.0\.113\.2/);
    assert.match(output.content,failure.ipFailure?/出口 IP：查询失败/:/出口 IP：198\.51\.100\.10/);
    assert.doesNotMatch(output.content,/出口 IP[⁴⁶]|IPv6/);
    assert.equal(output.backgroundColor,failure.riskFailure?'#9E9E9E':'#0D6E3D');
  }
  const {output}=await ipPanel({argument:'tile=summary&mode=home&mask_ip=2',outIPv6:'2001:db8::10'});
  assert.doesNotMatch(JSON.stringify(output),/203\.0|198\.51|2001:/);
  assert.match(output.content,/出口 IP⁴：\[IP 已隐藏\]\n出口 IP⁶：\[IP 已隐藏\]/);
});

test('Stash home summary starts local and IPPure concurrently and shares the official IPPure response',async()=>{
  const pending=new Map();
  const result=await ipPanel({argument:'tile=summary&mode=home',intercept(o,cb) {
    const kind=o.url.includes('ippure')?'risk':o.url.includes('bilibili')?'local':null;
    if(!kind)return false;
    pending.set(kind,cb);
    if(pending.size===2) {
      pending.get('risk')(null,{status:200},JSON.stringify({ip:'198.51.100.10',fraudScore:12}));
      pending.get('local')(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2'}}));
    }
    return true;
  }});
  assert.equal(pending.size,2);assert.match(result.output.content,/IP 风险系数：12% 极度纯净/);
  assert.match(result.output.content,/出口 IP：198\.51\.100\.10/);
  assert.equal(result.requests.filter(o=>o.url.includes('ippure')).length,1);
  assert.ok(!result.requests.some(o=>/api\.ipify.org|cdn-cgi\/trace|api-ipv4/.test(o.url)));
});

test('Stash keeps IPPure geography when optional DNS and rDNS lookups fail',async()=>{
  for(const [fields,location] of [[{city:'Test City',region:'Test Region',country:'美国'},'Test City, Test Region, 美国'],
    [{region:'Test Region',country:'美国'},'Test Region, 美国'],[{country:'美国'},'美国'],[{},'US']]) {
    const result=await ipPanel({argument:'remote_geoapi=ippure&tile=summary&mode=home',timers:true,
      ippureData:{ip:'198.51.100.10',countryCode:'US',...fields,asOrganization:'Example Network Limited',fraudScore:42,isResidential:true,isBroadcast:false},
      intercept(o,cb) {if(/ip-api.com|ipinfo/.test(o.url)){cb('timeout',null,null);return true;}}
    });
    assert.match(result.output.content,/IP 风险系数：42% 微风险/);
    assert.ok(result.output.content.includes(`地区：🇺🇸 ${location}\n运营商：Example Network Limited`));
    assert.equal(result.requests.filter(o=>o.url.includes('ippure')).length,1);
    assert.ok(!result.requests.some(o=>/api\.ipify|api-ipv4|cdn-cgi\/trace/.test(o.url)));
    assert.ok(!result.requests.some(o=>o.url.startsWith('http://ip-api.com/json/')));
    assert.equal(result.requests.filter(o=>o.url.includes('ipinfo')).length,1);
  }
  const partial=await ipPanel({argument:'remote_geoapi=ippure&mode=collapsed',ippureData:{ip:'198.51.100.10',asOrganization:'IPPure ISP'},
    intercept(o,cb){if(o.url.includes('ipinfo')){cb(null,{status:200},'{"country":"SG"}');return true;}}
  });
  assert.equal(partial.output.content,'🇹🇼 台北 · Example Telecom');
  assert.equal(partial.requests.filter(o=>o.url.includes('ip-api.com')).length,1);
  assert.equal(partial.requests.filter(o=>o.url.includes('ipinfo')).length,1);
  const orgFallback=await ipPanel({argument:'remote_geoapi=ippure&mode=collapsed',ippureData:{ip:'198.51.100.10',asOrganization:'IPPure ISP'},
    intercept(o,cb){
      if(o.url.includes('ip-api.com')){cb('timeout',null,null);return true;}
      if(o.url.includes('ipinfo')){cb(null,{status:200},'{"country":"SG"}');return true;}
    }
  });
  assert.equal(orgFallback.output.content,'🇸🇬 SG · 运营商未知');
  assert.equal(orgFallback.requests.filter(o=>o.url.includes('ipinfo')).length,1);
});

test('Stash bounds ipinfo to five seconds on both home and collapsed cards',async()=>{
  for(const mode of ['home','collapsed']) {
    const r=await ipPanel({virtualTimers:true,argument:`remote_geoapi=ippure&tile=outbound&mode=${mode}`,
      ippureData:{ip:'198.51.100.10',countryCode:'US',country:'美国',region:'Pure Region',city:'Pure City',
        asOrganization:'Pure ISP',fraudScore:12},
      intercept(o,cb){return /ip-api.com|ipinfo/.test(o.url);}
    });
    assert.equal(r.elapsed,5000);assert.equal(r.output.backgroundColor,'#1565C0');
    assert.match(r.output.content,/Pure City[\s\S]*Pure ISP/);
    assert.ok(!r.requests.some(o=>o.url.startsWith('http://ip-api.com/json/')));
    assert.equal(r.requests.filter(o=>o.url.includes('ipinfo')).length,1);
    assert.equal(r.requests.filter(o=>o.url.includes('ippure')).length,1);
  }
});

test('Stash ipinfo organization overrides IPPure without replacing the selected IPPure geography',async()=>{
  const r=await ipPanel({argument:'remote_geoapi=ippure&mode=collapsed',
    ippureData:{ip:'198.51.100.10',countryCode:'US',country:'美国',region:'Pure Region',city:'Pure City',asOrganization:'Old Pure ISP'},
    intercept(o,cb){
      if(o.url.includes('ipinfo')){
        cb(null,{status:200},JSON.stringify({country:'SG',city:'Wrong City',org:'AS64500 Supplemental ISP'}));return true;
      }
    }});
  assert.equal(r.output.content,'🇺🇸 Pure City · Supplemental ISP');
  assert.equal(r.requests.filter(o=>o.url.includes('ipinfo')).length,1);
  assert.ok(!r.requests.some(o=>o.url.includes('ip-api.com')));
  assert.doesNotMatch(r.output.content,/🇸🇬|Wrong/);
});

test('Stash fills both missing metadata fields in parallel for a valid official IP or a fallback address',async()=>{
  for(const riskFailure of [false,true]) {
    let pendingGeo, pendingOrg;
    const r=await ipPanel({argument:'mode=collapsed',riskFailure,intercept(o,cb){
      if(o.url.includes('ip-api.com'))pendingGeo=cb;
      else if(o.url.includes('ipinfo'))pendingOrg=cb;
      else return false;
      if(pendingGeo&&pendingOrg){
        pendingGeo(null,{status:200},JSON.stringify({status:'success',countryCode:'TW',country:'台湾',city:'台北市'}));
        pendingOrg(null,{status:200},JSON.stringify({country:'TW',org:'AS64500 Supplemental ISP'}));
      }
      return true;
    }});
    assert.equal(r.output.content,'🇹🇼 台北 · Supplemental ISP');
    assert.equal(r.requests.filter(o=>o.url.includes('ip-api.com')).length,1);
    assert.equal(r.requests.filter(o=>o.url.includes('ipinfo')).length,1);
  }
});

test('Stash invalid IPPure responses do not affect its independently probed exit or supply metadata',async()=>{
  for(const response of [{error:'timeout'}, {status:503,body:'{}'}, {body:'<html>bad JSON</html>'},
    {body:{ip:'999.1.1.1',city:'Wrong City',asOrganization:'Wrong ISP'}},
    {body:{ip:'2001:db8::2',city:'IPv6 City',asOrganization:'IPv6 ISP'}}, {body:null}]) {
    const result=await ipPanel({argument:'mode=collapsed',intercept(o,cb){
      if(o.url.includes('ippure')) {
        cb(response.error||null,{status:response.status||200},typeof response.body==='string'?response.body:JSON.stringify(response.body));return true;
      }
      if(/ip-api.com|ipinfo/.test(o.url)){cb('timeout',null,null);return true;}
    }});
    assert.equal(result.output.title,'出口 IP\n198.51.100.10');
    assert.equal(result.output.content,'地区查询失败 · 运营商未知');
    assert.doesNotMatch(result.output.content,/Wrong|IPv6 City|IPv6 ISP/);
    assert.equal(result.requests.filter(o=>o.url.includes('ippure')).length,1);
    assert.equal(result.requests.filter(o=>o.url==='https://api.ipify.org?format=json').length,1);
    assert.ok(!result.requests.some(o=>/cdn-cgi\/trace|api-ipv4/.test(o.url)));
  }
});

test('Stash rejects invalid or wrong-family fallback addresses without using a previous IP',async()=>{
  for(const ip of ['2001:db8::1','999.1.1.1','bad-ip',null,42]) {
    const store=new Map();await ipPanel({store,argument:'mode=collapsed'});
    const r=await ipPanel({store,argument:'mode=collapsed',ipFailure:true,riskFailure:true,intercept(o,cb){
      if(o.url.includes('api.ipify.org')){cb(null,{status:200},JSON.stringify({ip}));return true;}
    }});
    assert.equal(r.output.content,'无法获取出口 IPv4');assert.equal(r.output.backgroundColor,'#9E9E9E');
  }
  for(const ip of ['198.51.100.10','2001:::1',null]) {
    const r=await ipPanel({argument:'tile=summary&mode=home',intercept(o,cb){
      if(o.url.includes('api6.ipify.org')){cb(null,{status:200},JSON.stringify({ip}));return true;}
    }});
    assert.match(r.output.content,/出口 IP：198\.51\.100\.10/);assert.doesNotMatch(r.output.content,/出口 IP⁶/);
  }
});

test('Stash accepts official IPPure IPv6 risk without using its metadata for the fallback IPv4',async()=>{
  for(const timers of [false,true]) {
    const r=await ipPanel({argument:'tile=summary&mode=home',timers,outIPv6:'2001:db8::99',
      ippureData:{ip:'2001:DB8::2',city:'IPv6 City',asOrganization:'IPv6 ISP',fraudScore:42}});
    assert.match(r.output.content,/出口 IP⁴：198\.51\.100\.10\n出口 IP⁶：2001:db8::2/);
    assert.match(r.output.content,/IP 风险系数：42% 微风险/);
    assert.doesNotMatch(r.output.content,/IPv6 City|IPv6 ISP/);
    assert.equal(r.requests.filter(o=>o.url.includes('ippure')).length,1);
    assert.equal(r.requests.filter(o=>o.url==='https://api.ipify.org?format=json').length,1);
    assert.equal(r.requests.filter(o=>o.url==='https://api6.ipify.org?format=json').length,0);
    assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv/.test(o.url)));
  }
});

test('Stash uses one IPv4 ipify fallback after official IPPure fails and never requests Cloudflare or ip.sb probes',async()=>{
  for(const timers of [false,true]) {
    const r=await ipPanel({argument:'tile=summary&mode=home&proxy=HK%20%E8%8A%82%E7%82%B9',
      timers,outIPv6:'2001:db8::10',riskFailure:true});
    assert.match(r.output.content,/出口 IP⁴：198\.51\.100\.10\n出口 IP⁶：2001:db8::10/);
    for(const url of ['https://api.ipify.org?format=json','https://api6.ipify.org?format=json'])
      assert.equal(r.requests.filter(o=>o.url===url).length,1);
    assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv[46]/.test(o.url)));
    const probes=r.requests.filter(o=>/ipify/.test(o.url));
    assert.ok(probes.every(o=>o.headers['X-Stash-Selected-Proxy']===encodeURIComponent('HK 节点')));
    assert.ok(probes.every(o=>o.timeout>0 && o.timeout<=5));
    assert.equal(probes.find(o=>o.url.includes('api6.ipify.org')).timeout,3);
    assert.match(r.output.content,/IP 风险系数：暂无有效评分/);
  }
});

test('Stash ipify fallback success avoids Cloudflare, ip.sb and IPv6 probes in a collapsed tile',async()=>{
  for(const timers of [false,true]) {
    // Freeze elapsed-time accounting: a 1 ms clock tick must not fail the five-second budget assertion.
    const r=await ipPanel({now:100000000,timers,riskFailure:true,argument:'mode=collapsed'});
    assert.equal(r.output.title,'出口 IP\n198.51.100.10');
    assert.equal(r.requests.filter(o=>o.url==='https://api.ipify.org?format=json').length,1);
    assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv|api6\.ipify/.test(o.url)));
    assert.equal(r.requests.find(o=>o.url.includes('api.ipify.org')).timeout,5);
  }
});

test('Stash native IPPure with no callback reaches the script deadline without starting a fallback',async()=>{
  const r=await ipPanel({virtualTimers:true,argument:'mode=collapsed',intercept(o,cb){
    return o.url.includes('ippure');
  }});
  const probes=r.requestEvents.filter(o=>/ippure|api\.ipify\.org/.test(o.url));
  assert.deepEqual(probes.map(o=>o.url),[
    'https://my.ippure.com/v1/info'
  ]);
  assert.equal(probes[0].timeout,undefined);
  assert.equal(probes[0].rawType,'string');
  assert.equal(r.elapsed,19750);
  assert.equal(r.output.content,'无法获取出口 IPv4');assert.equal(r.output.backgroundColor,'#9E9E9E');
  assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv[46]/.test(o.url)));
  assert.match(r.logs.join('\n'),/脚本等待期限已到/);
  assert.doesNotMatch(r.logs.join('\n'),/请求超时/);
});

test('Stash uses native URL-string IPPure requests for collapsed tiles and adds only explicit manual proxy headers',async()=>{
  for(const timers of [false,true]) {
    const collapsed=await ipPanel({timers,argument:'tile=risk&mode=collapsed&proxy=ignored'});
    assert.deepEqual(collapsed.rawRequests,['https://my.ippure.com/v1/info']);
    assert.equal(collapsed.requests[0].timeout,undefined);
    assert.equal(collapsed.requests[0].headers['X-Stash-Selected-Proxy'],undefined);
    const manual=await ipPanel({timers,argument:'tile=risk&mode=home&proxy=HK%20%E8%8A%82%E7%82%B9'});
    assert.equal(typeof manual.rawRequests[0],'object');
    assert.equal(manual.rawRequests[0].url,'https://my.ippure.com/v1/info');
    assert.equal(manual.rawRequests[0].headers['X-Stash-Selected-Proxy'],encodeURIComponent('HK 节点'));
    assert.equal(manual.rawRequests[0].timeout,undefined);
    assert.equal(manual.requests.length,1);
  }
});

test('Stash starts the five-second IPv4 fallback only after a native IPPure HTTP timeout',async()=>{
  for(const stalledFallback of [false,true]) {
    const r=await ipPanel({virtualTimers:true,argument:'mode=collapsed',intercept(o,cb,{schedule}){
      if(o.url.includes('ippure')){schedule(()=>cb('request timed out',null,null),5000);return true;}
      return stalledFallback&&o.url.includes('api.ipify.org');
    }});
    const fallback=r.requestEvents.find(o=>o.url.includes('api.ipify.org'));
    assert.equal(fallback.at-r.requestEvents[0].at,5000);assert.equal(fallback.timeout,5);
    assert.equal(r.elapsed,stalledFallback?10000:5000);
    assert.equal(r.requests[0].timeout,undefined);
    assert.match(r.logs.join('\n'),/my\.ippure\.com\/v1\/info：请求超时/);
    if(stalledFallback){
      assert.equal(r.output.content,'无法获取出口 IPv4');
      assert.match(r.logs.join('\n'),/api\.ipify\.org：脚本等待期限已到/);
    }else assert.equal(r.output.title,'出口 IP\n198.51.100.10');
    assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv[46]/.test(o.url)));
  }
});

test('Stash limits a fallback started near the script deadline to the remaining time',async()=>{
  const r=await ipPanel({virtualTimers:true,argument:'mode=collapsed',intercept(o,cb,{schedule}){
    if(o.url.includes('ippure')){schedule(()=>cb('request timed out',null,null),19000);return true;}
    return o.url.includes('api.ipify.org');
  }});
  const fallback=r.requestEvents.find(o=>o.url.includes('api.ipify.org'));
  assert.equal(fallback.at-r.requestEvents[0].at,19000);assert.equal(fallback.timeout,1);
  assert.equal(r.elapsed,19750);assert.equal(r.output.content,'无法获取出口 IPv4');
});

test('Stash optional IPv6 has one three-second attempt and cannot hold back an otherwise complete summary',async()=>{
  const r=await ipPanel({virtualTimers:true,argument:'tile=summary&mode=home',intercept(o,cb){
    return o.url.includes('api6.ipify.org');
  }});
  assert.equal(r.elapsed,3000);
  assert.match(r.output.content,/出口 IP：198\.51\.100\.10/);
  assert.doesNotMatch(r.output.content,/出口 IP[⁴⁶]/);
  const ipv6=r.requests.filter(o=>/2606:4700|api-ipv6|api6\.ipify/.test(o.url));
  assert.equal(ipv6.length,1);assert.equal(ipv6[0].timeout,3);
  assert.match(r.output.content,/IP 风险系数：12% 极度纯净/);
  const stalledPure=await ipPanel({virtualTimers:true,argument:'tile=summary&mode=home',intercept(o,cb,{schedule}){
    if(o.url.includes('ippure')){schedule(()=>cb('request timed out',null,null),5000);return true;}
    return o.url.includes('api6.ipify');
  }});
  assert.equal(stalledPure.elapsed,8000);
  assert.match(stalledPure.output.content,/出口 IP：198\.51\.100\.10/);
  assert.doesNotMatch(stalledPure.output.content,/出口 IP[⁴⁶]/);
  const fallback6=stalledPure.requestEvents.find(o=>o.url.includes('api6.ipify.org'));
  assert.equal(fallback6.at-stalledPure.requestEvents[0].at,5000);assert.equal(fallback6.timeout,3);
  assert.equal(stalledPure.requests.filter(o=>o.url.includes('ippure')).length,1);
});

test('Stash native IPPure can succeed after six seconds and ignores duplicate callbacks',async()=>{
  let delayedCalls=0;
  const r=await ipPanel({virtualTimers:true,argument:'tile=summary&mode=home',intercept(o,cb,{schedule}){
    if(o.url.includes('ippure')) {
      schedule(()=>{
        delayedCalls++;cb(null,{status:200},JSON.stringify({ip:'198.51.100.99',fraudScore:42,
          isResidential:false,isBroadcast:true,countryCode:'HK',country:'香港',asOrganization:'Pure ISP'}));
        cb(null,{status:200},'{"ip":"198.51.100.88","fraudScore":1}');
      },6000);return true;
    }
  }});
  assert.equal(delayedCalls,1);assert.equal(r.elapsed,6000);
  assert.match(r.output.content,/出口 IP：198\.51\.100\.99/);
  assert.match(r.output.content,/IP 风险系数：42% 微风险\nIP 类型：机房 IP · 广播 IP/);
  assert.doesNotMatch(JSON.stringify(r.output),/198\.51\.100\.88/);
  assert.equal(r.requests.filter(o=>o.url.includes('ippure')).length,1);
  assert.ok(!r.requests.some(o=>o.url.includes('api.ipify.org')));
  assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv[46]/.test(o.url)));
});

test('Stash unavailable risk never triggers an auxiliary IP or scoring request',async()=>{
  for(const ippureData of [null,{ip:'999.1.1.1',fraudScore:null}]) {
    const r=await ipPanel({virtualTimers:true,argument:'tile=risk&mode=collapsed',
      riskFailure:ippureData===null,ippureData});
    assert.equal(r.output.backgroundColor,'#9E9E9E');
    assert.doesNotMatch(JSON.stringify(r.output),/12%|999\.1\.1\.1/);
    assert.deepEqual(r.requests.map(o=>o.url),['https://my.ippure.com/v1/info']);
  }
});

test('Stash official risk does not require cross-endpoint IP equality or an independent exit probe',async()=>{
  for(const ip of ['203.0.113.2','2001:db8::10']) {
    const r=await ipPanel({argument:'tile=risk&mode=collapsed',ipFailure:true,
      ippureData:{ip,fraudScore:6,isResidential:true,isBroadcast:false}});
    assert.equal(r.output.title,'IP 风险系数\n6% 极度纯净');assert.equal(r.output.content,'住宅 IP · 原生 IP');
    assert.equal(r.requests.length,1);assert.equal(r.requests[0].url,'https://my.ippure.com/v1/info');
    assert.doesNotMatch(r.logs.join('\n'),/未对应|203\.0\.113\.2|2001:db8/);
  }
});

test('Stash official fresh risk remains usable without a valid IP but cannot borrow or save an IP cache',async()=>{
  const store=new Map();await ipPanel({store,argument:'tile=risk&mode=collapsed'});
  const before=JSON.stringify([...store]);
  for(const ip of [undefined,null,'','999.1.1.1']) {
    const r=await ipPanel({store,argument:'tile=risk&mode=collapsed',
      ippureData:{ip,fraudScore:'0',isResidential:false,isBroadcast:false}});
    assert.equal(r.output.title,'IP 风险系数\n0% 极度纯净');assert.equal(r.output.content,'机房 IP · 原生 IP');
    assert.equal(r.output.backgroundColor,'#0D6E3D');assert.equal(r.output.url,'https://ippure.com');
    assert.equal(r.requests.length,1);assert.equal(JSON.stringify([...store]),before);
  }
});

test('Stash native risk missing HTTP callback finishes at the script deadline without auxiliary requests',async()=>{
  const r=await ipPanel({virtualTimers:true,argument:'tile=risk&mode=collapsed',intercept(o,cb){
    return o.url.includes('ippure');
  }});
  assert.equal(r.elapsed,19750);assert.equal(r.requests.length,1);
  assert.equal(r.output.backgroundColor,'#9E9E9E');assert.match(r.output.content,/风险评分检测失败/);
  assert.match(r.logs.join('\n'),/脚本等待期限已到/);
});

test('Stash risk opens the current official IPPure address only when IP masking is disabled',async()=>{
  for(const ip of ['198.51.100.10','2001:db8::10'])for(const mask of [0,1,2])for(const mode of ['home','collapsed']) {
    const r=await ipPanel({system:'iOS',argument:`tile=risk&mode=${mode}&mask_ip=${mask}`,
      ippureData:{ip,fraudScore:12,isResidential:true,isBroadcast:false}});
    assert.equal(r.output.url,mask===0?'https://ippure.com/?ip='+encodeURIComponent(ip):'https://ippure.com');
    if(mask!==0)assert.doesNotMatch(JSON.stringify(r.output),/198\.51\.100\.10|2001:db8/);
    assert.equal(r.requests.length,1);
  }
});

test('Stash official IPPure response supplies the same exit, score, types and metadata without auxiliary queries',async()=>{
  const store=new Map(),now=100000000;
  // A fresh response for this same address must replace its older score.
  await ipPanel({store,now,argument:'tile=risk&mode=collapsed',outIP:'203.0.113.2'});
  const options={store,now:now+600000,system:'iOS',
    ippureData:{ip:'203.0.113.2',fraudScore:6,isResidential:true,isBroadcast:false,
      countryCode:'HK',country:'香港',city:'Hong Kong',asOrganization:'China Mobile'},
    intercept(o,cb){if(/ip-api.com|ipinfo/.test(o.url)){cb('timeout',null,null);return true;}}
  };
  const summary=await ipPanel({...options,argument:'tile=summary&mode=home&proxy=HK%20%E8%8A%82%E7%82%B9'});
  assert.match(summary.output.content,/本地 IP：203\.0\.113\.2/);
  assert.match(summary.output.content,/出口 IP：203\.0\.113\.2/);
  assert.match(summary.output.content,/IP 风险系数：6% 极度纯净\nIP 类型：住宅 IP · 原生 IP/);
  assert.match(summary.output.content,/香港[\s\S]*China Mobile/);
  assert.doesNotMatch(summary.output.content,/198\.51\.100\.10|暂无有效评分/);
  const direct=summary.requests.filter(o=>/bilibili|opendata|api\.ip\.sb\/geoip\//.test(o.url));
  assert.ok(direct.length>0 && direct.every(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT'));
  assert.equal(summary.requests.find(o=>o.url==='https://my.ippure.com/v1/info').headers['X-Stash-Selected-Proxy'],encodeURIComponent('HK 节点'));
  assert.equal(summary.requests.filter(o=>o.url.includes('ippure')).length,1);
  assert.ok(!summary.requests.some(o=>/api\.ipify|cdn-cgi\/trace|api-ipv|proxycheck/.test(o.url)));
  const outbound=await ipPanel({...options,argument:'mode=collapsed&proxy=ignored'});
  assert.equal(outbound.output.title,'🅟 203.0.113.2');
  assert.match(outbound.output.content,/🇭🇰.*中国移动/);
  assert.ok(outbound.requests.every(o=>!o.headers?.['X-Stash-Selected-Proxy']));
  const risk=await ipPanel({...options,argument:'tile=risk&mode=collapsed'});
  assert.equal(risk.output.title,'IP 风险系数 6% 极度纯净');assert.equal(risk.output.content,'住宅 IP · 原生 IP');
  assert.equal(risk.output.backgroundColor,'#0D6E3D');assert.equal(risk.requests.length,1);
  const records=JSON.parse(store.get('stash.ip-security.last-good.v1'));
  assert.equal(records['risk:203.0.113.2'].fields.score.value,6);
  assert.equal(records['risk:198.51.100.10'],undefined);
});

test('Stash permits equal direct and outbound addresses when the selected route really is direct',async()=>{
  const r=await ipPanel({argument:'tile=summary&mode=home&proxy=DIRECT',outIP:'203.0.113.2'});
  assert.match(r.output.content,/本地 IP：203\.0\.113\.2/);
  assert.match(r.output.content,/出口 IP：203\.0\.113\.2/);
  assert.match(r.output.content,/IP 风险系数：12% 极度纯净/);
  assert.ok(r.requests.every(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT'));
});

test('Stash rejects wrong-family and malformed primary probes before using a valid fallback',async()=>{
  for(const badIPv4 of ['999.1.1.1','2001:db8::1','bad-ip']) {
    const r=await ipPanel({argument:'mode=collapsed',ippureData:{ip:badIPv4}});
    assert.equal(r.output.title,'出口 IP\n198.51.100.10');
    assert.equal(r.requests.filter(o=>o.url.includes('api.ipify.org')).length,1);
    assert.ok(!r.requests.some(o=>/cdn-cgi\/trace|api-ipv[46]/.test(o.url)));
  }
  const ipv6=await ipPanel({argument:'tile=summary&mode=home',intercept(o,cb){
    if(o.url.includes('api6.ipify.org')){cb(null,{status:200},'{"ip":"2001:::1"}');return true;}
  }});
  assert.doesNotMatch(ipv6.output.content,/出口 IP⁶/);
  assert.equal(ipv6.requests.filter(o=>o.url.includes('api6.ipify.org')).length,1);
  assert.ok(!ipv6.requests.some(o=>/2606:4700|api-ipv6/.test(o.url)));
});

test('Surge keeps Cloudflare IPv4 and IPv6 probes plus the ip.sb fallback',async()=>{
  for(const failedPrimary of [false,true]) {
    const r=await ipPanel({client:'surge',outIPv6:'2001:db8::1',intercept(o,cb){
      if(failedPrimary && o.url.includes('cdn-cgi/trace')){cb('timeout',null,null);return true;}
    }});
    assert.match(r.output.content,/出口 IP⁴：198\.51\.100\.10\n出口 IP⁶：2001:db8::1/);
    assert.ok(r.requests.some(o=>o.url==='https://1.1.1.1/cdn-cgi/trace'));
    assert.ok(r.requests.some(o=>o.url.includes('2606:4700')));
    assert.equal(r.requests.some(o=>o.url.includes('api-ipv4.ip.sb')),failedPrimary);
    assert.equal(r.requests.some(o=>o.url.includes('api-ipv6.ip.sb')),failedPrimary);
    assert.ok(!r.requests.some(o=>o.url.includes('ipify')));
  }
});

test('Stash outbound tile uses Chinese geography without timers or Surge API',async()=>{
  const {output,requests,apiCalls}=await ipPanel({argument:'tile=outbound&proxy=SG%20%E8%8A%82%E7%82%B9&mask_ip=2',outIPv6:'2001:db8::10'});
  assert.equal(output.title,'出口 IP');assert.equal(output.backgroundColor,'#1565C0');
  assert.match(output.content,/🇹🇼/);assert.match(output.content,/台北市/);
  assert.match(output.content,/IPv6：\[IP 已隐藏\]/);assert.doesNotMatch(output.content,/198\.51|203\.0|2001:|流量统计|入口 IP/);
  assert.equal(output['icon-color'],undefined);assert.deepEqual(apiCalls,[]);
  assert.ok(requests.some(r=>r.url.includes('lang=zh-CN')));
  assert.ok(!requests.some(r=>/proxycheck|scamalytics|edns|opendata/.test(r.url)));
  for(const req of requests){
    if(req.url.includes('ippure'))assert.equal(req.timeout,undefined);
    else assert.ok(req.timeout>0 && req.timeout<=5);
    assert.equal(req.policy,undefined);
    assert.equal(req.headers['X-Stash-Selected-Proxy'],req.url.includes('bilibili')?'DIRECT':encodeURIComponent('SG 节点'));
  }
});
test('Stash ignores legacy scoring preferences in both the query and the native form',async()=>{
  for(const risk_api of ['proxycheck','scamalytics','ipqs','null','ippure']) {
    for(const arg of ['&risk_api='+risk_api,stashForm({risk_api})]) {
      const result=await ipPanel({argument:'tile=risk&ipqs_key=unused'+arg});
      assert.deepEqual(result.requests.map(o=>o.url),['https://my.ippure.com/v1/info']);
      assert.equal(result.output.title,'IP 风险系数');
      assert.equal(result.output.content,'住宅 IP · 原生 IP\n12% 极度纯净');
      assert.equal(result.output.backgroundColor,'#0D6E3D');assert.equal(result.notifications.length,0);
    }
  }
});
test('Stash purity preserves classifications without a score and never invents missing types',async()=>{
  for(const [isResidential,isBroadcast,label] of [
    [true,false,'住宅 IP · 原生 IP'], [true,true,'住宅 IP · 广播 IP'],
    [false,false,'机房 IP · 原生 IP'], [false,true,'机房 IP · 广播 IP'],
    [undefined,undefined,'类型未知 · 来源未知'],
    ['true','false','类型未知 · 来源未知']
  ]) {
    for(const fraudScore of [null,12]) {
      const {output,requests,notifications}=await ipPanel({argument:'tile=risk&mode=collapsed',
        outIP:'192.0.2.22',ippureData:{ip:'192.0.2.22',isResidential,isBroadcast,fraudScore}});
      assert.equal(output.title,'IP 风险系数\n'+(fraudScore===null?'暂无有效评分':'12% 极度纯净'));
      assert.doesNotMatch(output.title+'\n'+output.content,/192\.0\.2\.22/);
      assert.equal(output.content,label);assert.equal(output.backgroundColor,fraudScore===null?'#9E9E9E':'#0D6E3D');
      assert.equal(output.url,'https://ippure.com/?ip=192.0.2.22');
      assert.equal(requests.length,1);assert.equal(requests[0].url,'https://my.ippure.com/v1/info');
      assert.equal(notifications.length,0);
    }
  }
});
test('Stash local tile reuses the direct bilibili probe without querying Baidu or the exit IP',async()=>{
  const {output,requests,notifications}=await ipPanel({argument:'tile=local'});
  assert.equal(output.title,'本地 IP');assert.equal(output.backgroundColor,'#00796B');assert.match(output.content,/203\.0\.113\.2/);
  assert.match(output.content,/中国 广东 深圳/);assert.match(output.content,/中国电信/);
  assert.equal(output.url,'https://ippure.com/?ip=203.0.113.2');
  assert.equal(requests.length,2);assert.equal(requests.filter(r=>r.url.includes('bilibili')).length,1);
  assert.ok(requests.every(r=>r.headers['X-Stash-Selected-Proxy']==='DIRECT'));
  assert.equal(notifications.length,0);
});
test('Stash local card links to the direct IP in every masking mode without changing visible masking',async()=>{
  for(const mask of [0,1,2]) {
    const {output,requests}=await ipPanel({system:'Windows',localIP:'203.0.113.42',outIP:'198.51.100.99',
      argument:'tile=local&mode=collapsed&mask_ip='+mask});
    assert.equal(output.url,'https://ippure.com/?ip=203.0.113.42');
    assert.equal(output.title,'本地 IP\n'+['203.0.113.42','203.***.***.42','[IP 已隐藏]'][mask]);
    assert.doesNotMatch(output.content,/203\.0\.113\.42|198\.51\.100\.99/);
    assert.ok(requests.every(r=>!r.url.includes('ippure.com')));
  }
});
test('Stash DNS tile displays resolver and Chinese geography without declaring a leak',async()=>{
  const {output,requests,notifications}=await ipPanel({argument:'tile=dns'});
  assert.equal(output.title,'DNS 解析器');assert.match(output.content,/203\.0\.113\.53/);
  assert.match(output.content,/🇹🇼/);assert.match(output.content,/Example Telecom/);assert.doesNotMatch(output.content,/泄露/);
  assert.equal(requests.length,2);assert.equal(notifications.length,0);
});
const monitor = (options={}) => ipPanel({...options, scriptType:'cron',
  argument:'task=monitor&notify=true&'+(options.argument||'')});
test('Stash scheduled notifications establish independent field baselines',async()=>{
  const store=new Map(), argument='mask_ip=2';
  const first=await monitor({store,argument});
  assert.equal(first.notifications.length,0);
  assert.ok(!first.requests.some(r=>/ip-api.com|ipinfo|opendata/.test(r.url)));
  assert.equal((await monitor({store,argument})).notifications.length,0);
  const changed=await monitor({store,argument,outIP:'198.51.100.11',localIP:null});
  assert.equal(changed.notifications.length,1);assert.equal(changed.notifications[0][0],'🔄 网络已切换');
  assert.doesNotMatch(changed.notifications[0].join('\n'),/198\.51|203\.0/);
  assert.deepEqual(JSON.parse(JSON.stringify(changed.output)),{});
  assert.equal(changed.requests.filter(r=>r.url.includes('ippure')).length,1);
  assert.equal(changed.requests.filter(r=>r.url.includes('bilibili')).length,1);
  assert.equal((await monitor({store,argument,outIP:'198.51.100.11'})).notifications.length,0);
  const localChanged=await monitor({store,localIP:'203.0.113.3',ipFailure:true});
  assert.equal(localChanged.notifications.length,1);
  assert.equal(localChanged.notifications[0][1],'Ⓓ 203.0.113.3 🅟 查询失败');
  assert.match(localChanged.notifications[0][2],/\n🅟 查询失败 .*\nⒹ 203\.0\.113\.3 /);
  assert.match(localChanged.notifications[0][2],/IP 风险系数：未知（检测失败）/);
  const disabled=await monitor({store,argument:'notify=false',outIP:'198.51.100.12'});
  assert.equal(disabled.notifications.length,0);assert.equal(disabled.requests.length,0);
});
test('Stash node testing never changes scheduled notification baselines',async()=>{
  const store=new Map();await monitor({store});
  const key=[...store.keys()].find(k=>k.includes('monitor.v2'));
  const baseline=store.get(key);
  for(const mode of ['collapsed','home'])for(const outIP of ['198.51.100.20','198.51.100.30']) {
    const result=await ipPanel({store,outIP,argument:`mode=${mode}&notify=true`});
    assert.equal(result.notifications.length,0);assert.equal(store.get(key),baseline);
    assert.equal(result.output.icon,undefined);
    if(mode==='collapsed') {
      assert.equal(result.output.title,`出口 IP\n${outIP}`);
      assert.ok(!result.requests.some(r=>/bilibili|ipv6|2606:4700|api6\.ipify/.test(r.url)));
    }
    for(const req of result.requests)assert.equal(req.headers?.['X-Stash-Selected-Proxy'],undefined);
  }
  const wrongContext=await ipPanel({store,argument:'task=monitor&notify=true',outIP:'198.51.100.99'});
  assert.equal(wrongContext.notifications.length,0);assert.equal(wrongContext.requests.length,0);
  assert.equal(store.get(key),baseline);
  assert.equal((await monitor({store,outIP:'198.51.100.11'})).notifications.length,1);
});
test('Stash changed-IP notifications use the Surge layout and the current detection snapshot',async()=>{
  const store=new Map();await monitor({store});
  const r=await monitor({store,localIP:'203.0.113.3',outIP:'198.51.100.11',outIPv6:'2001:db8::11'});
  assert.equal(r.notifications.length,1);
  const [title,subtitle,body]=r.notifications[0];
  assert.equal(title,'🔄 网络已切换');
  assert.equal(subtitle,'Ⓓ 203.0.113.3 🅟 198.51.100.11');
  const lines=body.split('\n');
  assert.equal(lines[0],'🅟 IP 风险系数：12% 极度纯净 | 类型：住宅 IP · 原生 IP');
  assert.match(lines[1],/^🅟 198\.51\.100\.11 .*Example$/);
  assert.equal(lines[2],'🅟 IPv6：2001:db8::11');
  assert.equal(lines[3],'Ⓓ 203.0.113.3 🇨🇳 中国 广东 深圳 · 中国电信');
  assert.doesNotMatch(body,/203\.0\.113\.2|198\.51\.100\.10|Unknown|入口|策略/);
  assert.equal(r.requests.filter(o=>o.url.includes('bilibili')).length,1);
  assert.equal(r.requests.filter(o=>o.url.includes('ippure')).length,1);
  assert.deepEqual(r.apiCalls,[]);
  assert.ok(r.requests.filter(o=>/bilibili|opendata|ip.sb\/geoip/.test(o.url))
    .every(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT'));
});
test('Stash changed-IP notifications survive missing metadata and never attach another IP score',async()=>{
  const store=new Map();await monitor({store});
  const r=await monitor({store,outIP:'198.51.100.11',
    ippureData:{ip:'2001:db8::99',fraudScore:99,isResidential:false,isBroadcast:true},
    intercept(o,cb){if(/ip-api.com|ipinfo|opendata|ip.sb\/geoip/.test(o.url)){cb('timeout',null,null);return true;}}});
  assert.equal(r.notifications.length,1);
  assert.equal(r.notifications[0][1],'Ⓓ 203.0.113.2 🅟 198.51.100.11');
  assert.match(r.notifications[0][2],/\n🅟 198\.51\.100\.11 地区查询失败 · 运营商未知\n/);
  assert.match(r.notifications[0][2],/IP 风险系数：未知（检测失败） \| 类型：类型未知 · 来源未知/);
  assert.doesNotMatch(r.notifications[0].join('\n'),/99%|机房|198\.51\.100\.10/);
});
test('Stash notification details respect masking and explicit route selection',async()=>{
  for(const mask of [1,2]) {
    const store=new Map(),argument=`mask_ip=${mask}&proxy=US%20Test`;
    await monitor({store,argument});
    const r=await monitor({store,argument,localIP:'203.0.113.3',outIPv6:'2001:db8::11'});
    assert.equal(r.notifications[0][0],'🔄 网络已切换 | US Test');
    assert.equal(r.notifications[0][1],mask===1?'Ⓓ 203.***.***.3 🅟 198.***.***.10':'Ⓓ [IP 已隐藏] 🅟 [IP 已隐藏]');
    const lines=r.notifications[0][2].split('\n');
    assert.match(lines[0],/^🅟 IP 风险系数：/);
    assert.ok(lines[1].startsWith(mask===1?'🅟 198.***.***.10 ':'🅟 [IP 已隐藏] '));
    assert.match(lines[2],/^🅟 IPv6：/);
    assert.ok(lines[3].startsWith(mask===1?'Ⓓ 203.***.***.3 ':'Ⓓ [IP 已隐藏] '));
    assert.doesNotMatch(r.notifications[0].join('\n'),/203\.0\.113\.3|198\.51\.100\.10|2001:db8::11/);
    assert.ok(r.requests.filter(o=>!/bilibili|opendata|ip.sb\/geoip/.test(o.url))
      .every(o=>o.headers['X-Stash-Selected-Proxy']==='US%20Test'));
  }
});
test('Stash collapsed IP summaries keep essential information visible and respect masking',async()=>{
  const outbound=await ipPanel({system:'Android',argument:'tile=outbound&mode=collapsed'});
  assert.equal(outbound.output.title,'出口 IP\n198.51.100.10');
  assert.equal(outbound.output.content,'🇹🇼 台北 · Example');
  assert.equal(outbound.output.url,'https://ippure.com');
  const local=await ipPanel({system:'Android',argument:'tile=local&mode=collapsed'});
  assert.equal(local.output.title,'本地 IP\n203.0.113.2');
  assert.equal(local.output.content,'🇨🇳 深圳 · 中国电信');
  assert.equal(local.output.url,'https://ippure.com/?ip=203.0.113.2');
  const risk=await ipPanel({system:'Android',argument:'tile=risk&mode=collapsed'});
  assert.equal(risk.output.title,'IP 风险系数\n12% 极度纯净');
  assert.doesNotMatch(risk.output.title+'\n'+risk.output.content,/198\.51\.100\.10/);
  assert.equal(risk.output.content,'住宅 IP · 原生 IP');
  assert.equal(risk.output.url,'https://ippure.com/?ip=198.51.100.10');
  for(const service of ['outbound','local','risk']) {
    const {output}=await ipPanel({system:'Android',argument:`tile=${service}&mode=collapsed&mask_ip=2`});
    if(['outbound','local'].includes(service)) assert.match(output.title,/\[IP 已隐藏\]/);
    assert.doesNotMatch(output.title+'\n'+output.content,/198\.51\.100\.10|203\.0\.113\.2/);
    assert.doesNotMatch(output.content,/\n/);
    assert.equal(output.url,service==='local'?'https://ippure.com/?ip=203.0.113.2':'https://ippure.com');
  }
});

test('Stash iOS uses single-line marker titles, short carrier names and the existing masking',async()=>{
  for(const system of ['iOS','iPadOS',' ios ']) {
    const outbound=await ipPanel({system,argument:'tile=outbound&mode=collapsed',outIP:'255.255.255.255'});
    assert.equal(outbound.output.title,'🅟 255.255.255.255');
    assert.equal(outbound.output.content,'🇹🇼 台北 · Example');
    const local=await ipPanel({system,argument:'tile=local&mode=collapsed'});
    assert.equal(local.output.title,'Ⓓ 203.0.113.2');
    assert.equal(local.output.content,'🇨🇳 深圳 · 中国电信');
    const risk=await ipPanel({system,argument:'tile=risk&mode=collapsed'});
    assert.equal(risk.output.title,'IP 风险系数 12% 极度纯净');
    assert.equal(risk.output.content,'住宅 IP · 原生 IP');
    for(const tile of ['local','outbound','risk']) {
      const {output}=await ipPanel({system,argument:`tile=${tile}&mode=collapsed&mask_ip=2`});
      assert.doesNotMatch(output.title,/\n/);assert.doesNotMatch(output.content,/\n/);
      assert.doesNotMatch(output.title+'\n'+output.content,/203\.0\.113\.2|198\.51\.100\.10/);
      assert.equal(output.url,tile==='local'?'https://ippure.com/?ip=203.0.113.2':'https://ippure.com');
    }
  }
  for(const [organization,expected] of [
    ['AS64500 China Mobile International Limited','中国移动'],
    ['AS64500 China Unicom Global Limited','中国联通'],
    ['AS64500 China Telecom Corporation','中国电信'],
    ['AS64500 China Broadnet Network Co., Ltd.','中国广电']
  ]) {
    const {output}=await ipPanel({system:'iOS',argument:'mode=collapsed',intercept(o,cb){
      if(o.url.includes('ip-api.com')) {
        cb(null,{status:200},JSON.stringify({status:'success',country:'香港',countryCode:'HK',city:'香港'}));return true;
      }
      if(o.url.includes('ipinfo')) {
        cb(null,{status:200},JSON.stringify({country:'HK',org:organization}));return true;
      }
    }});
    assert.equal(output.content,'🇭🇰 香港 · '+expected);
  }
  for(const tile of ['summary','local','outbound','risk']) {
    const ios=await ipPanel({system:'iOS',argument:`tile=${tile}&mode=home`});
    const android=await ipPanel({system:'Android',argument:`tile=${tile}&mode=home`});
    assert.equal(JSON.stringify(ios.output),JSON.stringify(android.output));
  }
});
test('Stash risk stays unknown when IPPure fails or returns invalid scores',async()=>{
  const failedRisk=await ipPanel({argument:'tile=risk',riskFailure:true});
  assert.equal(failedRisk.output.backgroundColor,'#9E9E9E');assert.match(failedRisk.output.content,/风险评分检测失败/);
  assert.equal(failedRisk.requests.length,1);assert.equal(failedRisk.store.size,0);
  for(const data of [{},{fraudScore:null},{fraudScore:''},{fraudScore:false},{fraudScore:101},{fraudScore:-1}]) {
    const bad=await ipPanel({argument:'tile=risk',ippureData:data});
    assert.equal(bad.output.backgroundColor,'#9E9E9E');assert.match(bad.output.content,/暂无有效评分/);
  }
  for(const [score,color] of [[0,'#0D6E3D'],[40,'#8BC34A'],[70,'#FF9800']]) {
    const valid=await ipPanel({argument:'tile=risk',ippureData:{ip:'198.51.100.10',fraudScore:score}});
    assert.equal(valid.output.backgroundColor,color);
  }
  const failedIP=await ipPanel({ipFailure:true});assert.equal(failedIP.output.title,'出口 IP');
  assert.equal(failedIP.output.backgroundColor,'#9E9E9E');assert.match(failedIP.output.content,/无法获取出口/);
  const localFailure=await ipPanel({argument:'tile=local',localIP:null});
  assert.match(localFailure.output.content,/无法获取直连公网/);assert.equal(localFailure.requests.length,1);
  assert.equal(localFailure.output.url,'https://ippure.com');
  const dnsFailure=await ipPanel({argument:'tile=dns',dnsFailure:true});
  assert.equal(dnsFailure.output.backgroundColor,'#9E9E9E');assert.equal(dnsFailure.requests.length,1);
});
test('Stash failed notifications retain changes for a later retry',async()=>{
  for(const options of [{missingNotification:true},{notificationThrows:true}]) {
    const store=new Map();await monitor({store});
    const key=[...store.keys()].find(k=>k.includes('monitor.v2')), before=store.get(key);
    const result=await monitor({...options,store,outIP:'198.51.100.11',timers:true});
    assert.equal(result.notifications.length,0);assert.equal(store.get(key),before);
    assert.equal((await monitor({store,outIP:'198.51.100.11'})).notifications.length,1);
    assert.equal((await monitor({store,outIP:'198.51.100.11'})).notifications.length,0);
  }
});
test('Stash transient IPv6 failure does not report a network change',async()=>{
  const store=new Map();await monitor({store,outIPv6:'2001:db8::10'});
  assert.equal((await monitor({store})).notifications.length,0);
  assert.equal((await monitor({store,outIPv6:'2001:db8::10'})).notifications.length,0);
  assert.equal((await monitor({store,outIPv6:'2001:db8::11'})).notifications.length,1);
});
test('Surge IP panel retains policy, entrance, traffic and request routing',async()=>{
  const {output,requests,apiCalls}=await ipPanel({client:'surge'});
  assert.equal(output.title,'代理策略：Test Proxy');assert.equal(output.icon,'leaf.fill');
  assert.equal(output.backgroundColor,undefined);assert.equal(output['icon-color'],'#0D6E3D');
  assert.match(output.content,/入口 IP：192\.0\.2\.1/);assert.match(output.content,/流量统计：↑ 1 KB  ↓ 2 KB/);
  assert.ok(apiCalls.includes('/v1/traffic'));assert.ok(apiCalls.includes('/v1/requests/recent'));
  assert.ok(!requests.some(r=>r.url.includes('opendata.baidu')));
  assert.ok(requests.some(r=>r.url.includes('lang=zh-CN')));
  assert.ok(requests.some(r=>r.url.includes('proxycheck'))); // Surge retains its risk fallback chain.
  assert.match(output.content,/🇨🇳/); // Only Stash defaults its Taiwan flag to tw.
  assert.equal(requests.find(r=>r.url.includes('bilibili')).policy,'DIRECT');
  assert.equal(requests.find(r=>r.url.includes('edns')).policy,'Test Proxy');
  assert.ok(requests.every(r=>!r.headers?.['X-Stash-Selected-Proxy']));
});
test('Surge policy comes only from the exit probe, not newer direct-routed local geography lookups',async()=>{
  const local='203.0.113.2';
  const lookups=['https://opendata.baidu.com/api.php?query='+local,'https://api.ip.sb/geoip/'+local,
    'https://ipinfo.io/'+local+'/json','http://ip-api.com/json/'+local,'https://geolite.info/geoip/v2.1/city/'+local]
    .map(URL=>({URL,policyName:'🔘 DIRECT',remoteAddress:'198.18.0.1:443'}));
  for(const probe of ['https://1.1.1.1/cdn-cgi/trace','1.1.1.1:443','https://api-ipv4.ip.sb/geoip']) {
    const order=[];
    const {output}=await ipPanel({client:'surge',
      recentRequests:[...lookups,{URL:probe,policyName:'🇭🇰 HK Node',remoteAddress:'192.0.2.1:443 (Proxy)'}],
      apiIntercept(method,path){order.push(path);},
      intercept(o){if(/ip-api\.com\/json|ipinfo\.io|opendata\.baidu/.test(o.url))order.push('geo');}});
    assert.equal(output.title,'代理策略：🇭🇰 HK Node',probe);
    assert.match(output.content,/入口 IP：192\.0\.2\.1/);
    // The probe record is read before later lookups can push it out of the recent window.
    assert.ok(order.indexOf('/v1/requests/recent')>=0&&order.indexOf('/v1/requests/recent')<order.indexOf('geo'),order.join(','));
  }
  const store=new Map([['lastProxyPolicy','🇭🇰 HK Node']]);
  const missing=await ipPanel({client:'surge',virtualTimers:true,store,recentRequests:lookups});
  assert.equal(missing.output.title,'代理策略：🇭🇰 HK Node');
  assert.equal(store.get('lastProxyPolicy'),'🇭🇰 HK Node');
});
test('Surge EVENT retries an unknown type on the same IP and deduplicates only after recovery',async()=>{
  const store=new Map();
  const options={client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store};
  const failed=await ipPanel({...options,intercept(o,cb){
    if(o.url.includes('ippure')) {cb(null,{status:503},'');return true;}
    if(o.url.includes('proxycheck')) {
      cb(null,{status:200},JSON.stringify({'198.51.100.10':{risk:12,type:'Hosting'}}));return true;
    }
  }});
  assert.match(failed.notifications[0][2],/类型：机房 IP · 未知/);
  assert.equal(store.has('lastNetworkInfoEvent'),false);
  const recovered=await ipPanel(options);
  assert.ok(recovered.requests.some(o=>o.url==='https://my.ippure.com/v1/info'));
  assert.equal(recovered.notifications.length,0);
  assert.equal(surgeCached(store,'ipTypeCache').ipSrc,'原生 IP');
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).complete,true);
  const skipped=await ipPanel({...options,riskFailure:true});
  assert.equal(skipped.notifications.length,0);
  assert.ok(skipped.logs.includes('网络信息未变化，跳过'));
  assert.equal(skipped.requests.some(o=>/ippure|proxycheck|scamalytics/.test(o.url)),false);
});

test('Surge EVENT retries an unknown risk score even when its IP type is complete',async()=>{
  const store=new Map();
  const options={client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store};
  const failed=await ipPanel({...options,ippureData:{ip:'198.51.100.10',isResidential:true,isBroadcast:false},intercept(o,cb){
    if(/proxycheck|scamalytics/.test(o.url)) {cb(null,{status:503},'unavailable');return true;}
  }});
  assert.match(failed.notifications[0][2],/风控：未知（检测失败） \| 类型：住宅 IP · 原生 IP/);
  assert.equal(store.has('lastNetworkInfoEvent'),false);
  const recovered=await ipPanel(options);
  assert.ok(recovered.requests.some(o=>o.url.includes('proxycheck')));
  assert.equal(recovered.notifications.length,0);
  assert.equal(surgeCached(store,'riskScoreCache').score,12);
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).complete,true);
});

test('Surge EVENT refreshes a legacy same-IP baseline once before deduplicating',async()=>{
  const store=new Map([['lastNetworkInfoEvent',JSON.stringify({
    localIP:'203.0.113.2',outIP:'198.51.100.10',outIPv6:null
  })]]);
  const options={client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store};
  const refreshed=await ipPanel(options);
  assert.ok(refreshed.requests.some(o=>o.url==='https://my.ippure.com/v1/info'));
  assert.equal(refreshed.notifications.length,1);
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).complete,true);
  const skipped=await ipPanel(options);
  assert.equal(skipped.notifications.length,0);
  assert.equal(skipped.requests.some(o=>o.url.includes('ippure')),false);
});

test('Surge EVENT failures on a changed IP preserve the last successful event baseline',async()=>{
  const store=new Map();
  const options={client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store};
  await ipPanel(options);
  const previous=store.get('lastNetworkInfoEvent');
  const failed=await ipPanel({...options,outIP:'198.51.100.11',riskFailure:true});
  assert.match(failed.notifications[0][2],/未知（检测失败）/);
  assert.equal(store.get('lastNetworkInfoEvent'),previous);
  const recovered=await ipPanel({...options,outIP:'198.51.100.11'});
  assert.ok(recovered.requests.some(o=>o.url.includes('ippure')));
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).outIP,'198.51.100.11');
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).complete,true);
});

test('Surge EVENT missing IPPure responses do not block retries or save a complete baseline',async()=>{
  const store=new Map();
  const options={client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store};
  const timedOut=await ipPanel({...options,intercept(o){
    if(o.url==='https://my.ippure.com/v1/info') return true;
  }});
  assert.ok(timedOut.elapsed<10000);assert.equal(timedOut.notifications.length,1);
  assert.equal(store.has('lastNetworkInfoEvent'),false);
  const recovered=await ipPanel(options);
  assert.ok(recovered.requests.some(o=>o.url.includes('ippure')));
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).complete,true);
});

test('Surge MANUAL refresh bypasses event deduplication without changing its baseline',async()=>{
  const store=new Map();
  await ipPanel({client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store});
  const previous=store.get('lastNetworkInfoEvent');
  store.delete('ipTypeCache');
  const manual=await ipPanel({client:'surge',virtualTimers:true,store});
  assert.ok(manual.requests.some(o=>o.url==='https://my.ippure.com/v1/info'));
  assert.match(manual.output.content,/IP 类型：住宅 IP \| 原生 IP/);
  assert.equal(store.get('lastNetworkInfoEvent'),previous);
});

test('Surge notifications summarize both IPs then order risk, outbound, entrance and local details',async()=>{
  for(const [mask,ips] of [
    [0,['203.0.113.2','192.0.2.1','198.51.100.10']],
    [1,['203.***.***.2','192.***.***.1','198.***.***.10']],
    [2,['[IP 已隐藏]','[IP 已隐藏]','[IP 已隐藏]']]
  ]) {
    const r=await ipPanel({client:'surge',argument:`TYPE=EVENT&event_delay=0.001&mask_ip=${mask}`});
    assert.equal(r.notifications.length,1);
    const [title,subtitle,body]=r.notifications[0];
    assert.equal(title,'🔄 网络已切换 | Test Proxy');
    assert.equal(subtitle,`Ⓓ ${ips[0]} 🅟 ${ips[2]}`);
    const lines=body.split('\n');
    assert.match(lines[0],/^🅟 风控：12% 极度纯净 \(ProxyCheck\) \| 类型：住宅 IP · 原生 IP$/);
    assert.ok(lines[1].startsWith(`🅟 ${ips[2]} `));
    assert.ok(lines[2].startsWith(`Ⓔ ${ips[1]} `));
    for(const line of lines.slice(1,3))assert.match(line,/台北.* · Example$/);
    assert.equal(lines[3],`Ⓓ ${ips[0]} 🇨🇳 深圳, 中国 · 中国电信`);
    if(mask)assert.doesNotMatch(body,/203\.0\.113\.2|192\.0\.2\.1|198\.51\.100\.10/);
  }
  const disabled=await ipPanel({client:'surge',argument:'TYPE=EVENT&event_delay=0.001&notify=false'});
  assert.deepEqual(disabled.notifications,[]);
});

test('Surge notifications omit unavailable policy names while preserving IP and risk details',async()=>{
  const request={URL:'https://1.1.1.1/cdn-cgi/trace'};
  for(const options of [
    {recentRequests:[]},
    {recentRequests:[request]},
    {recentRequests:[{...request,policyName:'Unknown'}]},
    {recentRequests:[{...request,policyName:'  '}]},
    {recentRequests:[],store:new Map([['lastProxyPolicy','Unknown']])}
  ]) {
    const previousPolicy=options.store?.get('lastProxyPolicy');
    const r=await ipPanel({client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,...options});
    assert.equal(r.notifications.length,1);
    assert.equal(r.store.get('lastProxyPolicy'),previousPolicy);
    const [title,subtitle,body]=r.notifications[0];
    assert.equal(title,'🔄 网络已切换');
    assert.equal(subtitle,'Ⓓ 203.0.113.2 🅟 198.51.100.10');
    assert.match(body,/^🅟 风控：12% 极度纯净 \(ProxyCheck\)/);
    assert.match(body,/\n🅟 198\.51\.100\.10 /);
    assert.match(body,/\nⒹ 203\.0\.113\.2 /);
  }
  const cached=await ipPanel({client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,
    recentRequests:[],store:new Map([['lastProxyPolicy','HK HKT']])});
  assert.equal(cached.notifications[0][0],'🔄 网络已切换 | HK HKT');
});

test('Surge preserves the last valid policy through incomplete request records',async()=>{
  const store=new Map();
  const request={URL:'https://1.1.1.1/cdn-cgi/trace',remoteAddress:'192.0.2.1:443 (Proxy)'};
  const options={client:'surge',argument:'TYPE=EVENT&event_delay=0.001',virtualTimers:true,store};
  const first=await ipPanel({...options,recentRequests:[{...request,policyName:'HK HKT'}]});
  assert.equal(first.notifications[0][0],'🔄 网络已切换 | HK HKT');
  assert.equal(store.get('lastProxyPolicy'),'HK HKT');
  for(const [index,policyName] of [undefined,null,'','  ','Unknown',' unknown '].entries()) {
    const outIP='198.51.100.'+(11+index);
    const r=await ipPanel({...options,outIP,recentRequests:[{...request,policyName}]});
    assert.equal(r.notifications[0][0],'🔄 网络已切换 | HK HKT');
    assert.equal(r.notifications[0][1],'Ⓓ 203.0.113.2 🅟 '+outIP);
    assert.doesNotMatch(r.notifications[0][2],/Ⓔ|192\.0\.2\.1/);
    assert.equal(store.get('lastProxyPolicy'),'HK HKT');
  }
  const missing=await ipPanel({...options,outIP:'198.51.100.12',recentRequests:[]});
  assert.equal(missing.notifications[0][0],'🔄 网络已切换 | HK HKT');
  const panel=await ipPanel({...options,argument:'',recentRequests:[request]});
  assert.equal(panel.output.title,'代理策略：HK HKT');
  for(const [index,policyName] of ['US Node','DIRECT'].entries()) {
    const r=await ipPanel({...options,outIP:'198.51.100.'+(20+index),recentRequests:[{...request,policyName}]});
    assert.equal(r.notifications[0][0],'🔄 网络已切换 | '+policyName);
    assert.equal(store.get('lastProxyPolicy'),policyName);
  }
});

const spotifyConfig = market => `<script type="text/plain" id="appServerConfig">${Buffer.from(JSON.stringify({market,label:'地区'})).toString('base64')}</script>`;
test('Spotify reads market without atob and ignores alternate country links',async()=>{
  const primary=await tile('spotify',{body:spotifyConfig('HK')+'<a href="https://www.spotify.com/us/">US</a>'});
  assert.equal(primary.output.content,'HK');assert.equal(primary.requests.length,1);
  const fallback=await tile('spotify',o=>o.url.includes('open.spotify')?{body:'<html>changed</html>'}:
    {body:'<link rel="alternate" href="https://www.spotify.com/us/premium/"><link rel="canonical" href="https://www.spotify.com/hk-zh/premium/">'});
  assert.equal(fallback.output.content,'HK');
  for(const body of ['<a href="https://www.spotify.com/us/">US</a>','<script id="appServerConfig">bad encoding!</script>','<html>unknown</html>'])
    assert.equal((await tile('spotify',{body})).output.content,'ER');
});
test('Gemini maps ISO regions and keeps availability without a country',async()=>{
  for(const [code,expected] of [['KOR','KR'],['AUT','AT'],['CHE','CH'],['CHN','CN'],['HKG','HK | API: NO'],['SGP','SG'],['US','US'],['XXX','OK']]) {
    const result=await tile('gemini',{body:`45617354,null,true ,2,1,200,"${code}"`});
    assert.equal(result.output.content,expected);
  }
  assert.equal((await tile('gemini',{body:'45631641,null,true'})).output.content,'OK');
  assert.equal((await tile('gemini',{body:'<html>unknown</html>'})).output.content,'NO');
});
test('Gemini accepts supported homepage regions without the legacy availability flags on both clients',async()=>{
  for(const [client,environment] of [
    ['stash',{'stash-version':'3.6.0',system:'Android'}],
    ['stash',{'stash-version':'3.6.0',system:'iOS'}],
    ['surge',{'surge-version':'5',system:'iOS'}]
  ])for(const [code,expected] of [['USA','US'],['SGP','SG'],['KOR','KR'],['US','US'],['HKG','HK | API: NO'],['HK','HK | API: NO']]) {
    const body=`<!doctype html><html><head><title>Gemini</title></head><body><script>AF_initDataCallback({key:'ds:0',data:[null,2,1,200,"${code}"]});</script></body></html>`;
    const r=await tile('gemini',{body},{client,environment});
    if(client==='stash')assert.equal(r.output.content,expected);
    else {
      const escaped=expected.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
      assert.match(r.output.content,new RegExp(`^Gemini[ \\t]+➟ ${escaped}$`,'m'));
    }
    assert.equal(r.requests.filter(o=>o.url.includes('gemini.google.com')).length,1);
    assert.doesNotMatch(r.logs.join('\n'),/匿名兜底/);
  }
});
test('Gemini Hong Kong homepage success does not call the configured API or anonymous fallback',async()=>{
  for(const [client,environment] of [
    ['stash',{'stash-version':'3.6.0',system:'Android'}],
    ['stash',{'stash-version':'3.6.0',system:'iOS'}],
    ['surge',{'surge-version':'5',system:'iOS'}]
  ])for(const code of ['HKG','HK']) {
    const r=await tile('gemini',o=>o.url==='https://gemini.google.com'?
      {body:`,2,1,200,"${code}"`}:{status:503,body:'Unexpected fallback request'},
      {client,environment,argument:'geminiapikey=example'});
    if(client==='stash')assert.equal(r.output.content,'HK | API: NO');
    else assert.match(r.output.content,/^Gemini[ \t]+➟ HK \| API: NO$/m);
    assert.equal(r.requests.filter(o=>o.url.includes('gemini.google.com')).length,1);
    assert.ok(r.requests.every(o=>!o.url.includes('generativelanguage.googleapis.com')));
    assert.doesNotMatch(r.logs.join('\n'),/匿名兜底/);
  }
});
test('Gemini does not accept unsupported regions, failed responses or explicit restrictions from a country code alone',async()=>{
  for(const [response,expected] of [
    [{body:',2,1,200,"CHN"'},'NO'],
    [{body:',2,1,200,"XXX"'},'NO'],
    [{status:403,body:',2,1,200,"HKG"'},'ER'],
    [{status:429,body:',2,1,200,"HKG"'},'ER'],
    [{body:'<title>Just a moment...</title>,2,1,200,"HKG"'},'ER'],
    [{body:'unsupported_country ,2,1,200,"HKG"'},'NO'],
    [{body:'Gemini is not available in your country ,2,1,200,"HKG"'},'NO'],
    [{body:'<title>Just a moment...</title>,2,1,200,"USA"'},'ER'],
    [{status:429,body:',2,1,200,"USA"'},'ER'],
    [{status:403,body:',2,1,200,"USA"'},'ER'],
    [{body:'unsupported_country ,2,1,200,"USA"'},'NO'],
    [{body:'Gemini is not available in your country ,2,1,200,"USA"'},'NO']
  ]) {
    const r=await tile('gemini',response);
    assert.equal(r.output.content,expected);
    assert.equal(r.requests.length,1);
  }
});
test('Gemini restores the original single homepage and default browser headers on Surge and Stash',async()=>{
  for(const [client,environment] of [
    ['stash',{'stash-version':'3.6.0',system:'Android'}],
    ['stash',{'stash-version':'3.6.0',system:'iOS'}],
    ['surge',{'surge-version':'5',system:'iOS'}]
  ]) {
    const r=await tile('gemini',{body:'45617354,null,true ,2,1,200,"SGP"'},{client,environment,now:()=>100000});
    if(client==='stash')assert.equal(r.output.content,'SG');
    else assert.match(r.output.content,/Gemini\s+➟ SG/);
    const requests=r.requests.filter(o=>o.url.includes('gemini.google.com'));
    assert.equal(requests.length,1);
    assert.equal(requests[0].url,'https://gemini.google.com');
    assert.match(requests[0].headers['User-Agent'],/Macintosh.*Chrome\/131\.0\.0\.0/);
    assert.equal(requests[0].headers['Accept-Language'],'en');
    assert.equal(requests[0].headers.Accept,undefined);
    assert.equal(requests[0]['auto-redirect'],true);
    assert.equal(requests[0]['auto-cookie'],false);
    assert.equal(requests[0].timeout,client==='stash'&&environment.system==='iOS'?2:8);
  }
});
test('Gemini no longer requests the application page or diagnostic redirects on non-iOS-Stash clients',async()=>{
  for(const [client,environment] of [
    ['stash',{'stash-version':'3.6.0',system:'Android'}],
    ['stash',{'stash-version':'3.6.0'}],
    ['surge',{'surge-version':'5',system:'iOS'}]
  ])for(const [response,expected] of [
    [{body:'<title>Google Gemini</title><a href="/app">Try Gemini</a>'},'NO'],
    [{error:'client error (SendRequest)'},'ER'],
    [{status:302,headers:{Location:'/app?hl=en'}},'ER']
  ]) {
    const r=await tile('gemini',response,{client,environment});
    const requests=r.requests.filter(o=>o.url.includes('gemini.google.com'));
    assert.equal(requests.length,1);
    assert.equal(requests[0].url,'https://gemini.google.com');
    assert.equal(requests[0].timeout,8);
    if(client==='stash')assert.equal(r.output.content,expected);
    else assert.match(r.output.content,new RegExp(`Gemini\\s+➟ ${expected}(?:\\n|$)`));
  }
});
test('Gemini original flags, explicit regional restrictions and unknown responses keep their results',async()=>{
  for(const [response,expected] of [
    [{body:'45631641,null,true ,2,1,200,"USA"'},'US'],
    [{body:'45617354,null,true'},'OK'],
    [{body:'not available in your country'},'NO'],
    [{status:429,body:'not available in your country'},'ER'],
    [{body:'45631641,null,false 45617354,null,false ,2,1,200,"SGP"'},'SG'],
    [{body:',2,1,200,"SGP"'},'SG'],
    [{body:'<title>Just a moment...</title>45631641,null,true'},'ER'],
    [{status:429,body:'rate limited'},'ER'],
    [{status:403,body:'Forbidden'},'ER'],
    [{status:503},'ER'],
    [{error:'request timed out'},'TO']
  ]) {
    const r=await tile('gemini',response);
    assert.equal(r.output.content,expected);
    assert.equal(r.requests.length,1);
  }
});
test('Gemini original optional API follows one failed homepage and shares the default timeout',async()=>{
  for(const [response,expected] of [[{body:{models:[]}},'OK'],[{status:429,body:'rate limited'},'ER'],
    [{status:400,body:'API_KEY_INVALID'},'Invalid Key'],[{status:400,body:'User location is not supported'},'NO']]) {
    const r=await tile('gemini',o=>o.url.includes('generativelanguage')?response:{body:'unknown page'},
      {argument:'geminiapikey=example'});
    assert.equal(r.output.content,expected);
    assert.equal(r.requests.length,2);
    assert.deepEqual(r.requests.map(o=>o.timeout),[8,8]);
  }
  const key='SECRET-KEY';
  const api=await tile('gemini',o=>o.url.includes('generativelanguage')?
    {error:`failed https://generativelanguage.googleapis.com/v1beta/models?key=${key}`}:{body:'unknown'},
    {argument:`geminiapikey=${key}`});
  assert.equal(api.output.content,'ER');assert.match(api.logs.join('\n'),/API失败；阶段=callback.*failed/);
  assert.doesNotMatch(api.logs.join('\n'),/SECRET-KEY|key=/);
  // 首页超时后不再追加 API 探测；其它首页错误仍会探测。
  for(const client of ['stash','surge'])for(const [error,count,expected] of [['Timeout',1,'TO'],['request timed out',1,'TO'],['connection reset',2,'OK']]) {
    const r=await tile('gemini',o=>o.url.includes('generativelanguage')?{body:{models:[]}}:{error},
      {client,argument:'geminiapikey=example'});
    assert.equal(r.requests.filter(o=>/gemini\.google|generativelanguage/.test(o.url)).length,count,error);
    if(client==='stash')assert.equal(r.output.content,expected);
    else assert.match(r.output.content,new RegExp(`Gemini\\s+➟ ${expected}(?:\\n|$)`));
  }
});
const stashIOS = {'stash-version':'3.6.0','stash-build':'1316',system:'iOS'};
const geminiFrames = frames => ")]}'\n\n" + JSON.stringify(frames).length + '\n' + JSON.stringify(frames) + '\n';
const geminiLocation = (name='Washington, USA',source='SWML_DESCRIPTION_FROM_YOUR_INTERNET_ADDRESS') =>
  geminiFrames([['wrb.fr','K4WWud',JSON.stringify([[name,source,false]])]]);
function geminiGenerated(options, transform=text=>text, extra=[]) {
  const payload=JSON.parse(new URLSearchParams(options.body).get('f.req'));
  const token=JSON.parse(payload[1])[0][0].match(/CHECK_[A-F0-9]{8}/)[0];
  return geminiFrames([['wrb.fr',null,JSON.stringify([null,null,null,null,[['rc_test_reply',[transform(token)]]]])],...extra]);
}
function geminiAnonymousResponse(options) {
  if(options.url.includes('/StreamGenerate'))return {body:geminiGenerated(options)};
  if(options.url.includes('/batchexecute'))return {body:geminiLocation()};
  return {error:'client error (SendRequest)'};
}
test('Gemini anonymous fallback runs after one Stash iOS homepage fails',async()=>{
  const store=new Map();
  const r=await tile('gemini',geminiAnonymousResponse,{environment:stashIOS,store,now:()=>100000000});
  assert.equal(r.output.content,'US');assert.equal(r.output.backgroundColor,'#386EDB');
  assert.equal(r.requests.length,3);
  assert.equal(r.requests[0].url,'https://gemini.google.com');
  assert.equal(r.requests[0].timeout,2);
  assert.ok(r.requests[1].url.includes('/StreamGenerate'));
  assert.ok(r.requests[2].url.includes('rpcids=K4WWud'));
  assert.ok(r.requests[1].timeout>0 && r.requests[1].timeout<=6);
  assert.equal(r.requests[2].timeout,1.5);
  for(const o of r.requests.slice(1)) {
    assert.equal(new URL(o.url).hostname,'gemini.google.com');
    assert.equal(o['auto-redirect'],false);assert.equal(o['auto-cookie'],false);
    assert.equal(o.policy,undefined);
    assert.equal(o.headers['User-Agent'],undefined);assert.equal(o.headers['Accept-Language'],undefined);
    assert.ok(!Object.keys(o.headers).some(key=>/cookie|authorization|key|proxy/i.test(key)));
    assert.deepEqual([...new URLSearchParams(o.body).keys()],['f.req']);
    assert.doesNotMatch(o.url,/otAQ7b|f\.sid|\bbl=/);
  }
  assert.equal(store.size,0);
  assert.match(r.logs.join('\n'),/首页未确认.*Stash iOS 匿名兜底/);
  assert.match(r.logs.join('\n'),/候选回复=1; 本次校验词匹配=true; RPC错误码=无/);
  assert.match(r.logs.join('\n'),/匿名文本回复验证成功；地区=US/);
  assert.doesNotMatch(r.logs.join('\n'),/CHECK_[A-F0-9]{8}|f\.req=/);
});
test('Gemini verified Hong Kong anonymous reply shows the API availability note without an API request',async()=>{
  const r=await tile('gemini',o=>o.url.includes('/batchexecute')?
    {body:geminiLocation('Hong Kong')}:geminiAnonymousResponse(o),{environment:stashIOS});
  assert.equal(r.output.content,'HK | API: NO');
  assert.equal(r.output.backgroundColor,'#386EDB');
  assert.equal(r.requests.length,3);
  assert.ok(r.requests.every(o=>!o.url.includes('generativelanguage.googleapis.com')));
  assert.match(r.logs.join('\n'),/本次校验词匹配=true/);
  assert.match(r.logs.join('\n'),/匿名文本回复验证成功；地区=HK/);
});
test('Gemini successful and explicitly blocked original results never start anonymous generation',async()=>{
  for(const [body,expected] of [
    ['45631641,null,true ,2,1,200,"SGP"','SG'],
    ['Gemini is not available in your country','NO'],
    ['unsupported_country ,2,1,200,"USA"','NO']
  ]) {
    const r=await tile('gemini',{body},{environment:stashIOS});
    assert.equal(r.output.content,expected);assert.equal(r.requests.length,1);
  }
  const app=await tile('gemini',o=>o.url.includes('/_/')?geminiAnonymousResponse(o):{body:'unrecognized home'},
    {environment:stashIOS});
  assert.equal(app.output.content,'US');assert.equal(app.requests.length,3);
  assert.ok(app.requests.every(o=>!o.url.includes('/app?')));
  const api=await tile('gemini',o=>o.url.includes('generativelanguage')?{body:{models:[]}}:{error:'SendRequest'},
    {environment:stashIOS,argument:'geminiapikey=TEST-OPTIONAL-KEY'});
  assert.equal(api.output.content,'OK');assert.equal(api.requests.length,2);
  assert.ok(api.requests[1].timeout>0 && api.requests[1].timeout<=2);
  assert.ok(api.requests.every(o=>!o.url.includes('/StreamGenerate')));
});
test('Gemini keeps an unrecognized homepage as NO when the Stash iOS anonymous fallback cannot verify a reply',async()=>{
  for(const response of [{body:'unrecognized RPC response'},{status:403,body:'Forbidden'},{error:'SendRequest'}]) {
    const r=await tile('gemini',o=>o.url.includes('/_/')?response:{body:'<html>unknown homepage</html>'},
      {environment:stashIOS});
    assert.equal(r.output.content,'NO');
    assert.equal(r.requests.length,3);
    assert.match(r.logs.join('\n'),/首页未确认（NO）.*Stash iOS 匿名兜底/);
    assert.match(r.logs.join('\n'),/保留原结果：NO/);
  }
  const network=await tile('gemini',{error:'SendRequest'},{environment:stashIOS});
  assert.equal(network.output.content,'ER');
  assert.equal(network.requests.length,3);
});
test('Gemini Android, Surge iOS and unknown platforms keep the original failure behavior',async()=>{
  for(const [client,environment] of [
    ['stash',{'stash-version':'3.6.0',system:'Android'}],
    ['stash',{'stash-version':'3.6.0',system:'macOS'}],
    ['stash',{'stash-version':'3.6.0'}],
    ['surge',{'surge-version':'5',system:'iOS'}]
  ]) {
    const r=await tile('gemini',{error:'client error (SendRequest)'},{client,environment});
    assert.equal(r.requests.filter(o=>o.url.includes('gemini.google.com')).length,1);
    assert.doesNotMatch(r.logs.join('\n'),/匿名兜底/);
  }
});
test('Gemini fallback also handles timeouts and unknown pages while retaining failure when no reply is verified',async()=>{
  for(const primary of [{error:'Timeout'},{body:'unrecognized page'}]) {
    const r=await tile('gemini',o=>o.url.includes('/_/')?geminiAnonymousResponse(o):primary,{environment:stashIOS});
    assert.equal(r.output.content,'US');
    const failed=await tile('gemini',o=>o.url.includes('/_/')?{error:'Timeout'}:primary,{environment:stashIOS});
    assert.equal(failed.output.content,'TO');
    assert.match(failed.logs.join('\n'),/匿名回复超时，未确认可用/);
  }
});
test('Gemini fallback preserves home proxy selection and collapsed node context',async()=>{
  const proxy='US Test';
  for(const mode of ['home','collapsed']) {
    const r=await tile('gemini',geminiAnonymousResponse,
      {environment:stashIOS,argument:`mode=${mode}&proxy=${encodeURIComponent(proxy)}`});
    assert.equal(r.output.content,'US');
    assert.ok(r.requests.every(o=>!o.policy&&o.headers?.['X-Stash-Selected-Proxy']===(mode==='home'?encodeURIComponent(proxy):undefined)));
  }
});
test('Gemini sends both anonymous requests in parallel within the remaining budget and ignores duplicate callbacks',async()=>{
  let clock=100000;
  const pending=[];
  const promise=tile('gemini',()=>{clock+=900;return {error:'SendRequest'};},
    {environment:stashIOS,now:()=>clock,intercept:(o,cb)=>{
      if(!o.url.includes('/_/'))return false;
      pending.push({o,cb});return true;
    }});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(pending.length,2);
  assert.deepEqual(pending.map(({o})=>o.timeout),[5.1,1.5]);
  pending[1].cb(null,{status:200,headers:{}},geminiLocation());
  pending[0].cb(null,{status:200,headers:{}},geminiGenerated(pending[0].o));
  pending[0].cb('late duplicate error',null,null);
  const r=await promise;
  assert.equal(r.output.content,'US');assert.equal(r.requests.length,3);
  assert.doesNotMatch(r.logs.join('\n'),/late duplicate error/);
});
async function timedGemini(route) {
  let clock=100000,serial=0,elapsed;
  const tasks=new Map();
  const schedule=(fn,delay)=>{const id=++serial;tasks.set(id,{at:clock+delay,fn});return id;};
  const promise=tile('gemini',geminiAnonymousResponse,{
    environment:stashIOS,now:()=>clock,timers:{setTimeout:schedule,clearTimeout:id=>tasks.delete(id)},
    intercept(o,cb){
      const result=route(o);
      if(result!==null)schedule(()=>{
        const body=typeof result.body==='function'?result.body(o):result.body;
        cb(result.error||null,{status:result.status||200,headers:{}},body||'');
      },result.delay||0);
      return true;
    }
  }).then(r=>{elapsed=clock-100000;return r;});
  await new Promise(resolve=>setImmediate(resolve));
  for(let step=0;tasks.size && step<30;step++) {
    const [id,task]=[...tasks].sort((a,b)=>a[1].at-b[1].at || a[0]-b[0])[0];
    tasks.delete(id);clock=task.at;task.fn();
    await new Promise(resolve=>setImmediate(resolve));
  }
  return {...await promise,elapsed};
}
const fastGeminiResponse=o=>o.url.includes('/StreamGenerate')?{delay:2903,body:geminiGenerated}:
  o.url.includes('/batchexecute')?{delay:726,body:geminiLocation()}:{delay:904,error:'client error (SendRequest)'};
test('Stash iOS Gemini reproduces the verified fast probe timings in the production script',async()=>{
  for(const [homeDelay,replyDelay,total] of [[904,2903,3807],[893,3817,4710]]) {
    const r=await timedGemini(o=>({...fastGeminiResponse(o),delay:o.url.includes('/StreamGenerate')?replyDelay:
      o.url.includes('/batchexecute')?726:homeDelay}));
    assert.equal(r.output.content,'US');assert.equal(r.elapsed,total);assert.equal(r.requests.length,3);
    assert.equal(r.requests[0].timeout,2);
    assert.equal(r.requests[1].timeout,(6000-homeDelay)/1000);assert.equal(r.requests[2].timeout,1.5);
  }
});
test('Stash iOS Gemini ends at the shared six-second deadline and ignores late replies',async()=>{
  for(const reply of [null,{delay:8000,body:geminiGenerated}]) {
    const r=await timedGemini(o=>o.url.includes('/StreamGenerate')?reply:fastGeminiResponse(o));
    assert.equal(r.elapsed,6000);assert.equal(r.output.content,'TO');
    assert.equal(r.output.backgroundColor,'#8E8E93');
    assert.doesNotMatch(r.logs.join('\n'),/匿名文本回复验证成功/);
    assert.equal(r.logs.filter(line=>line.includes('Stash iOS 检测结束')).length,1);
  }
});
test('Stash iOS Gemini reserves four seconds after a silent homepage and bounds optional region lookup',async()=>{
  const home=await timedGemini(o=>o.url==='https://gemini.google.com'?null:fastGeminiResponse(o));
  assert.equal(home.output.content,'US');assert.equal(home.elapsed,4903);assert.equal(home.requests[1].timeout,4);
  const geo=await timedGemini(o=>o.url.includes('/batchexecute')?null:o.url.includes('/StreamGenerate')?
    {delay:1000,body:geminiGenerated}:fastGeminiResponse(o));
  assert.equal(geo.output.content,'OK');assert.equal(geo.elapsed,2404);
});
test('Stash iOS Gemini starts no RPC after the total budget elapsed during a suspended callback',async()=>{
  let clock=100000;
  const r=await tile('gemini',()=>{clock+=7000;return {error:'SendRequest'};},
    {environment:stashIOS,now:()=>clock});
  assert.equal(r.output.content,'TO');assert.equal(r.requests.length,1);
});
test('Gemini requires a current structured reply, not request reflection, stale data, quota or an RPC error',async()=>{
  for(const bodyOf of [
    o=>geminiGenerated(o,()=> 'CHECK_OLD00000'),
    o=>new URLSearchParams(o.body).get('f.req'),
    o=>geminiGenerated(o,token=>'Your token is '+token),
    o=>geminiGenerated(o,text=>text,[['wrb.fr',null,null,null,null,[13]]]),
    ()=>geminiFrames([['wrb.fr','aPya6c','[false,0,[]]']]),
    ()=>geminiLocation(),
    ()=>geminiFrames([['wrb.fr',null,'not-json']]),
    ()=>'<html>Sign in to Gemini</html>',
    ()=> 'x'.repeat(524289),
    ()=>''
  ]) {
    const r=await tile('gemini',o=>o.url.includes('/StreamGenerate')?{body:bodyOf(o)}:geminiAnonymousResponse(o),
      {environment:stashIOS});
    assert.equal(r.output.content,'ER');assert.equal(r.output.backgroundColor,'#8E8E93');
  }
  for(const response of [{status:403},{status:302},{status:429},{error:'SendRequest'}]) {
    const r=await tile('gemini',o=>o.url.includes('/StreamGenerate')?{body:geminiGenerated(o),...response}:geminiAnonymousResponse(o),
      {environment:stashIOS});
    assert.equal(r.output.content,'ER');
  }
});
test('Gemini location failure never invalidates a verified anonymous reply or fabricates a country',async()=>{
  for(const response of [
    {error:'Timeout'}, {status:403,body:geminiLocation()},
    {body:geminiLocation('Washington, USA','DEVICE_PRECISE_LOCATION')},
    {body:geminiLocation('Unknown place')},
    {body:geminiLocation()+geminiLocation()},
    {body:geminiFrames([['wrb.fr','K4WWud',JSON.stringify([['Washington, USA','SWML_DESCRIPTION_FROM_YOUR_INTERNET_ADDRESS']]),null,null,[13]]])}
  ]) {
    const r=await tile('gemini',o=>o.url.includes('/batchexecute')?response:geminiAnonymousResponse(o),{environment:stashIOS});
    assert.equal(r.output.content,'OK');assert.equal(r.output.backgroundColor,'#386EDB');
  }
  for(const [name,code] of [['Washington, USA','US'],['United States','US'],['United Kingdom','GB'],['Singapore','SG'],['Tokyo, Japan','JP'],['KOR','KR']]) {
    const r=await tile('gemini',o=>o.url.includes('/batchexecute')?{body:geminiLocation(name)}:geminiAnonymousResponse(o),{environment:stashIOS});
    assert.equal(r.output.content,code);
  }
});
test('Gemini anonymous fallback diagnostics join the existing shared log',async()=>{
  const store=new Map();
  const r=await tile('gemini',geminiAnonymousResponse,{environment:stashIOS,store,argument:'log=shared'});
  assert.equal(r.output.content,'US');assert.equal(r.logs.length,0);
  assert.ok([...store.keys()].every(key=>key.startsWith('stash_media_check_log_v1:')));
  const collected=await tile('logs',{throw:Error('no network expected')},{store,environment:stashIOS});
  assert.match(collected.logs.join('\n'),/\[gemini\].*匿名文本回复验证成功/);
});

test('Media request diagnostics preserve native errors and identify the failing phase',async()=>{
  const malformedHeaders={status:200};
  Object.defineProperty(malformedHeaders,'headers',{get(){throw new TypeError('headers conversion failed');}});
  for(const [response,phase,detail,expected] of [
    [{error:'Connection reset by peer'},'callback',/Connection reset by peer/,'ER'],
    [{error:{domain:'NSURLErrorDomain',code:-1200,localizedDescription:'TLS handshake failed'}},'callback',/code=-1200; domain=NSURLErrorDomain/,'ER'],
    [{error:{domain:'NSURLErrorDomain',code:-1001}},'callback',/code=-1001/,'TO'],
    [{rawResponse:null},'response',/missing response/,'ER'],
    [{rawResponse:{}},'response',/missing HTTP status/,'ER'],
    [{status:0},'response',/missing HTTP status/,'ER'],
    [{rawResponse:malformedHeaders},'response',/TypeError.*headers conversion failed/,'ER'],
    [{throw:new TypeError('native request conversion failed')},'request',/TypeError.*native request conversion failed/,'ER'],
  ]) {
    const r=await tile('gemini',response),log=r.logs.join('\n');
    assert.equal(r.output.content,expected);assert.equal(r.requests.length,1);
    assert.match(log,new RegExp(`阶段=${phase}`));assert.match(log,detail);
    assert.match(log,/Gemini v\d+(?:\.\d+)*.*首页失败/);
    assert.match(log,/Gemini.*检测完成/);
  }
});
test('Media runtime logs include supplied platform metadata without changing successful requests',async()=>{
  for(const [system,build] of [['iOS','4321'],['Android','5432']]) {
    const r=await tile('gemini',{body:'45631641,null,true'},
      {environment:{'stash-version':'3.4.0','stash-build':build,system},scriptMeta:{name:'hotkids-media-check-gemini'}});
    assert.equal(r.output.content,'OK');assert.equal(r.requests.length,1);
    assert.equal(r.requests[0].url,'https://gemini.google.com');
    assert.equal(r.requests[0]['auto-redirect'],true);assert.equal(r.requests[0]['auto-cookie'],false);
    assert.match(r.logs.join('\n'),new RegExp(`客户端=Stash; 版本=3\\.4\\.0; 构建=${build}; 系统=${system}`));
    assert.match(r.logs.join('\n'),/脚本=hotkids-media-check-gemini; 类型=tile; 模式=collapsed/);
    assert.match(r.logs.join('\n'),/脚本未指定策略/);
  }
  const surge=await tile('gemini',{body:'45631641,null,true'},
    {client:'surge',environment:{'surge-version':'5.15.0','surge-build':9999,system:'macOS'},scriptMeta:{name:'MediaPanel'}});
  assert.match(surge.output.content,/Gemini\s+➟ OK/);
  assert.match(surge.logs.join('\n'),/客户端=Surge; 版本=5\.15\.0; 构建=9999; 系统=macOS/);
  assert.match(surge.logs.join('\n'),/脚本=MediaPanel; 类型=generic; 模式=home/);
  const missing=await tile('gemini',{body:'45631641,null,true'},{environment:{}});
  assert.equal(missing.output.content,'OK');assert.match(missing.logs.join('\n'),/版本=未提供; 构建=未提供; 系统=未提供/);
  const key='PRIVATE-API-KEY',metadata=await tile('gemini',{body:'45631641,null,true'},
    {argument:`geminiapikey=${key}`,environment:{'stash-version':'3.4.0',system:'iOS',privateToken:'NEVER-LOG-ENV'},
      scriptMeta:{name:`//PRIVATE-USER:PRIVATE-PASSWORD@example.invalid/panel?key=${key}`}});
  assert.equal(metadata.output.content,'OK');assert.equal(metadata.requests.length,1);
  assert.doesNotMatch(metadata.logs.join('\n'),/PRIVATE-API-KEY|PRIVATE-USER|PRIVATE-PASSWORD|NEVER-LOG-ENV|key=/);
});
test('Media error logs retain bounded causes and survive cycles and unsafe getters without exposing private fields',async()=>{
  const nested={message:'Request failed',cause:{message:'connection error',source:{domain:'NSURLErrorDomain',code:-1200,
    localizedDescription:'TLS handshake failed',underlyingError:{message:'deep retained',cause:{message:'OUT-OF-BOUND'}}}}},
    cycle={message:'Native failure'};
  cycle.cause=cycle;
  const throwing={message:'Native getter failure'};
  Object.defineProperty(throwing,'cause',{get(){throw Error('GETTER-PRIVATE');}});
  const functionSource={message:'Native source unavailable',source(){throw Error('FUNCTION-BODY-PRIVATE');}};
  for(const [error,details] of [
    [nested,/cause=.*connection error.*source=.*code=-1200.*deep retained/],
    [cycle,/Circular error/],
    [throwing,/Native getter failure/],
    [functionSource,/Native source unavailable/],
  ]) {
    const r=await tile('gemini',{error});
    assert.equal(r.output.content,'ER');assert.equal(r.requests.length,1);
    const log=r.logs.join('\n');assert.match(log,details);
    assert.match(log,/错误类型=object/);
    assert.doesNotMatch(log,/OUT-OF-BOUND|GETTER-PRIVATE|FUNCTION-BODY-PRIVATE|function source/);
  }
  const timeout=await tile('gemini',{error:{message:'Native failure',cause:{source:{domain:'NSURLErrorDomain',code:-1001}}}});
  assert.equal(timeout.output.content,'TO');assert.equal(timeout.requests.length,1);
  assert.match(timeout.logs.join('\n'),/code=-1001/);
  const token='PRIVATE-API-KEY';
  const privateError=await tile('spotify',{error:{message:
    `failure https://PRIVATE-USER:PRIVATE-PASSWORD@example.invalid/path?token=PRIVATE-QUERY `+
    'source //PRIVATE-USER:PRIVATE-PASSWORD@example.invalid/path?private=PRIVATE-QUERY '+
    'Authorization: Bearer PRIVATE-BEARER; Authorization=Basic PRIVATE-BASIC; cookie=PRIVATE-COOKIE',
    cause:{message:`key=${token}; source detail`},headers:{Authorization:'NEVER-LOG-HEADER'},body:'NEVER-LOG-BODY'}},
    {argument:`geminiapikey=${token}`});
  assert.equal(privateError.output.content,'ER');assert.equal(privateError.requests.length,1);
  assert.match(privateError.logs.join('\n'),/source detail/);
  assert.doesNotMatch(privateError.logs.join('\n'),/PRIVATE-USER|PRIVATE-PASSWORD|PRIVATE-QUERY|PRIVATE-BEARER|PRIVATE-BASIC|PRIVATE-COOKIE|PRIVATE-API-KEY|NEVER-LOG-HEADER|NEVER-LOG-BODY/);
});
test('All media services log a result, including routine successes',async()=>{
  const source=read('media-check.js');
  const ctx={};vm.createContext(ctx);
  vm.runInContext(source.slice(source.indexOf('const SERVICES ='),source.indexOf('async function checkService'))+'\nglobalThis.services=SERVICES;',ctx);
  for(const [service,definition] of Object.entries(ctx.services)) {
    const r=await tile(service,{body:'unknown page'});
    const log=r.logs.join('\n');
    assert.ok(log.includes(`[${definition.title}] 检测开始`),service);
    assert.ok(log.includes(`[${definition.title}] 检测完成`),service);
  }
  const ok=await tile('spotify',{body:spotifyConfig('SG')});
  assert.equal(ok.output.content,'SG');assert.match(ok.logs.join('\n'),/Spotify.*检测完成：SG/);
});
test('Shared media logs merge services, retain records and do not request the network when collected',async()=>{
  const store=new Map();
  const spotify=await tile('spotify',{body:spotifyConfig('SG')},{argument:'log=shared',store});
  const gemini=await tile('gemini',{error:{domain:'NSURLErrorDomain',code:-1200,message:'TLS handshake failed'}},{argument:'log=shared',store});
  assert.equal(spotify.output.content,'SG');assert.equal(gemini.output.content,'ER');
  assert.deepEqual(spotify.logs,[]);assert.deepEqual(gemini.logs,[]);
  const before=new Map(store);
  const collected=await tile('logs',{throw:new Error('collector must not send HTTP')},{store});
  assert.equal(collected.requests.length,0);
  const log=collected.logs.join('\n');
  assert.match(log,/\[spotify\].*检测完成：SG/);
  assert.match(log,/\[gemini\].*code=-1200/);
  assert.match(log,/\[gemini\].*阶段=callback/);
  for(const [key,value] of before)assert.equal(store.get(key),value); // The collector never clears service queues.
  assert.equal((await tile('logs',{}, {store})).logs.length,0);
  await tile('spotify',{body:spotifyConfig('HK')},{argument:'log=shared',store});
  const next=await tile('logs',{}, {store});
  assert.match(next.logs.join('\n'),/Spotify.*检测完成：HK/);
  assert.doesNotMatch(next.logs.join('\n'),/检测完成：SG|code=-1200/);
});
test('Shared media logging stays bounded, redacts keys and survives unavailable storage',async()=>{
  const store=new Map(),key='SECRET-KEY';
  for(let index=0;index<18;index++)await tile('gemini',o=>o.url.includes('generativelanguage')?
    {error:`TLS failure at https://generativelanguage.googleapis.com/v1beta/models?key=${key}&token=hidden`}:
    {body:'unknown'}, {argument:`log=shared&geminiapikey=${key}`,store});
  const entries=JSON.parse(store.get('stash_media_check_log_v1:gemini'));
  assert.equal(entries.length,60);assert.equal(new Set(entries.map(e=>e.id)).size,entries.length);
  assert.doesNotMatch(JSON.stringify(entries),/SECRET-KEY|key=|token=hidden/);
  const collected=await tile('logs',{}, {store});
  assert.equal(collected.logs.length,60);assert.doesNotMatch(collected.logs.join('\n'),/SECRET-KEY|key=|token=hidden/);
  const unavailable=new Map();unavailable.get=()=>{throw Error('storage unavailable');};
  const fallback=await tile('spotify',{body:spotifyConfig('SG')},{argument:'log=shared',store:unavailable});
  assert.equal(fallback.output.content,'SG');assert.match(fallback.logs.join('\n'),/检测完成：SG/);
});
// 记录每个键的写入次数，用于确认一次运行只写一次。
class CountingStore extends Map {
  writes=[];
  set(key,value){this.writes.push(key);return super.set(key,value);}
  count(match){return this.writes.filter(key=>key.includes(match)).length;}
}
const mediaSummaryResponse=o=>o.url.includes('spotify')?{body:spotifyConfig('SG')}:
  o.url.includes('netflix.com')?{body:'<title>Watch Example | Netflix</title>'}:{body:'unknown page'};
test('Shared media logs are buffered and written once per run on every exit path',async()=>{
  const queue='stash_media_check_log_v1:';
  const store=new CountingStore();
  const r=await tile('gemini',o=>o.url.includes('generativelanguage')?{error:'TLS failure'}:{body:'unknown'},
    {argument:'log=shared&geminiapikey=example',store});
  assert.equal(r.output.content,'ER');assert.deepEqual(r.logs,[]);
  assert.deepEqual(store.writes,[queue+'gemini']);
  const entries=JSON.parse(store.get(queue+'gemini'));
  assert.ok(entries.length>=6);
  assert.match(entries[0].text,/\[Gemini\] 检测开始/);assert.match(entries.at(-1).text,/\[Gemini\] 检测完成：ER/);
  for(const [index,entry] of entries.entries()) {
    assert.deepEqual(Object.keys(entry),['id','time','text']);
    assert.match(entry.id,new RegExp(`^${entry.time}:[a-z0-9]+:[a-z0-9]+:${String(index).padStart(6,'0')}$`));
  }
  // 未知服务、通知分支和脚本异常都经过同一出口。
  const notify=new CountingStore();
  await tile('spotify',{body:spotifyConfig('SG')},{argument:'log=shared&mode=home&notify=true',store:notify});
  assert.equal(notify.count(queue),1);assert.equal(notify.count('notify'),1);
  const source=read('media-check.js').replace('const settled = await Promise.allSettled(checks);',
    'const settled = await Promise.allSettled(checks); throw null;');
  assert.notEqual(source,read('media-check.js'));
  const crashed=new CountingStore();
  const failure=await tile('all',mediaSummaryResponse,{argument:'log=shared',store:crashed,source});
  assert.equal(failure.output.title,'❌ 检测失败');assert.equal(failure.output.content,'错误: null');
  assert.deepEqual(crashed.writes,[queue+'summary']);
  assert.match(JSON.parse(crashed.get(queue+'summary')).at(-1).text,/脚本异常/);
  const monitor=new CountingStore();
  const cron=await tile('monitor',mediaSummaryResponse,{argument:'log=shared&mode=home&notify=true',store:monitor,scriptMeta:{type:'cron'}});
  assert.deepEqual(JSON.parse(JSON.stringify(cron.output)),{});assert.deepEqual(cron.logs,[]);
  assert.equal(monitor.count(queue),1);
  // 写入失败时整批改用原生日志。
  const readonly=new CountingStore();
  readonly.set=key=>{if(key.startsWith(queue))throw Error('read-only storage');};
  const fallback=await tile('spotify',{body:spotifyConfig('SG')},{argument:'log=shared',store:readonly});
  assert.equal(fallback.output.content,'SG');
  assert.match(fallback.logs[0],/\[Spotify\] 检测开始/);assert.match(fallback.logs.at(-1),/检测完成：SG/);
});
test('Shared summary log queue holds a full run and stays bounded for the collector',async()=>{
  const key='stash_media_check_log_v1:summary',store=new CountingStore();
  const first=await tile('all',mediaSummaryResponse,{argument:'log=shared&geminiapikey=example',store});
  assert.match(first.output.content,/Spotify\s+➟ SG/);
  assert.deepEqual(store.writes,[key]);
  const run=JSON.parse(store.get(key));
  assert.ok(run.length>60,`one summary run logged ${run.length} lines`);
  for(const title of ['Netflix','Disney+','HBO Max','YouTube Premium','Spotify','TikTok','ChatGPT','Claude','Gemini','Meta AI','Reddit'])
    for(const stage of ['检测开始','检测完成'])assert.ok(run.some(e=>e.text.includes(`[${title}] ${stage}`)),title+stage);
  const once=await tile('logs',{throw:Error('no network expected')},{store});
  assert.equal(once.logs.length,run.length);assert.ok(once.logs.every(line=>line.includes('[summary]')));
  assert.equal((await tile('logs',{}, {store})).logs.length,0);
  for(let index=0;index<4;index++)await tile('all',mediaSummaryResponse,{argument:'log=shared&geminiapikey=example',store});
  const entries=JSON.parse(store.get(key));
  assert.equal(entries.length,240);assert.equal(new Set(entries.map(e=>e.id)).size,240);
  assert.equal(store.count(key),5);
  // 收集器只输出尚未确认的记录，确认列表与队列等长。
  const collected=await tile('logs',{}, {store});
  assert.ok(collected.logs.length>0&&collected.logs.length<=240);
  assert.equal(JSON.parse(store.get('stash_media_check_log_v1:ack:summary')).length,240);
  assert.equal((await tile('logs',{}, {store})).logs.length,0);
});
test('Corrupt media log queues and acknowledgements recover on the next run',async()=>{
  const key='stash_media_check_log_v1:spotify',ack='stash_media_check_log_v1:ack:spotify';
  for(const broken of ['{broken','null','{"id":1}','[1,null,{"id":"x"}]']) {
    const store=new Map([[key,broken]]);
    const empty=await tile('logs',{}, {store});
    assert.deepEqual(empty.logs,[],broken);
    await tile('spotify',{body:spotifyConfig('SG')},{argument:'log=shared',store});
    const entries=JSON.parse(store.get(key));
    assert.ok(Array.isArray(entries)&&entries.length>=4&&entries.every(e=>typeof e.text==='string'),broken);
    const collected=await tile('logs',{}, {store});
    assert.equal(collected.logs.length,entries.length);
    assert.doesNotMatch(collected.logs.join('\n'),/无法读取日志队列/);
    // 损坏的确认记录只会重复输出一次。
    store.set(ack,'{broken');
    const repeated=await tile('logs',{}, {store});
    assert.equal(repeated.logs.length,entries.length);
    assert.doesNotMatch(repeated.logs.join('\n'),/无法读取日志队列/);
    assert.deepEqual(JSON.parse(store.get(ack)),entries.map(e=>e.id));
    assert.equal((await tile('logs',{}, {store})).logs.length,0);
  }
});
test('Disney returns a decisive API answer without waiting for the homepage',async()=>{
  const session=flag=>({body:{extensions:{sdk:{session:{inSupportedLocation:flag,location:{countryCode:'SG'}}}}}});
  for(const [api,expected] of [[session(true),'SG'],[session(false),'NO'],[{status:403,body:'forbidden-location'},'NO']]) {
    // 主页请求永不回调；tile 会在 2 秒内因未结束而失败。
    const r=await tile('disney',api,{intercept:o=>!o.url.includes('graphql')});
    assert.equal(r.output.content,expected);
    assert.deepEqual(r.requests.map(o=>o.url.includes('graphql')).sort(),[false,true]);
  }
  // API 不明确时仍等待主页兜底，判定不变。
  for(const [api,home,expected] of [
    [session(undefined),{body:'Region: SG CNBL: 1'},'SG'],
    [{error:'Timeout'},{body:'Region: JP CNBL: 2'},'JP'],
    [{status:403,body:'Forbidden'},{body:'Sorry, Disney+ is not available in your region.'},'NO'],
    [{error:'Timeout'},{status:403,body:'Forbidden'},'TO'],
    [{body:{errors:[{}],extensions:{sdk:{session:{inSupportedLocation:true}}}}},{error:'Timeout'},'ER']]) {
    const r=await tile('disney',o=>o.url.includes('graphql')?api:home);
    assert.equal(r.output.content,expected);assert.equal(r.requests.length,2);
  }
});
test('Kosovo XK and XKX are recognised as a Gemini region',async()=>{
  for(const code of ['XK','XKX'])
    assert.equal((await tile('gemini',{body:`<html>,2,1,200,"${code}"</html>`})).output.content,'XK');
  assert.equal((await tile('claude',o=>o.url.endsWith('/trace')?{body:'loc=XK\n'}:{body:'<title>Claude</title>'})).output.content,'XK');
});
test('Summary price and Viu placement follow service ids when SERVICES is reordered',async()=>{
  const original=read('media-check.js');
  const line=name=>original.match(new RegExp(`\\n  ${name}: \\{[^\\n]*`))[0];
  // Netflix 移到 Spotify 之后，YouTube 移到最前。
  const netflix=line('netflix'),youtube=line('youtube'),spotify=line('spotify'),reddit=line('reddit');
  const source=original.replace(netflix,'').replace(youtube,'').replace(spotify,spotify+netflix)
    .replace('const SERVICES = {','const SERVICES = {'+youtube.replace(/,?$/,','))
    .replace(reddit,reddit.replace(/,?$/,''));
  assert.notEqual(source,original);
  const response=o=>o.url.includes('latest.json')?{body:[{country_code:'HK',currency:'HKD',plans:[{name:'premium',price:118}]}]}:
    o.url.includes('netflix.com')?{body:'<title>Watch Example</title> "id":"hk","countryName":"Hong Kong"'}:
    o.url.includes('youtube')?{body:'ad-free "countryCode":"SG"'}:
    o.url.includes('viu.com')?{url:'https://www.viu.com/ott/sg/',body:'Page'}:
    o.url.includes('spotify')?{body:spotifyConfig('JP')}:{status:503};
  const options={client:'surge',argument:'nfprice=true&viu=true'};
  const current=(await tile('all',response,options)).output.content.split('\n');
  assert.deepEqual(current.slice(0,5),['Netflix     ➟ HK | 118 HKD','Disney+     ➟ ER','HBO Max     ➟ ER','YouTube     ➟ SG','Viu         ➟ SG']);
  const moved=(await tile('all',response,{...options,source})).output.content.split('\n');
  assert.deepEqual(moved.slice(0,2),['YouTube     ➟ SG','Viu         ➟ SG']);
  assert.equal(moved[moved.indexOf('Spotify     ➟ JP')+1],'Netflix     ➟ HK | 118 HKD');
  assert.deepEqual([...moved].sort(),[...current].sort());
});
test('Media notification baseline is only rewritten when it changes',async()=>{
  for(const [client,service,key,options] of [
    ['surge','all','mediaCheckNotifyState',{}],
    ['stash','monitor','stash_media_check_notify_v1:["monitor","routing"]:monitor',{scriptMeta:{type:'cron'}}]]) {
    const store=new CountingStore();
    const run=region=>tile(service,o=>o.url.includes('spotify')?(region?{body:spotifyConfig(region)}:{error:'Timeout'}):{status:503},
      {client,store,argument:'mode=home&notify=true',...options});
    assert.equal((await run('SG')).notifications.length,0);
    assert.equal(store.count(key),1);
    const baseline=store.get(key);
    for(const region of ['SG','','SG'])assert.equal((await run(region)).notifications.length,0);
    assert.equal(store.count(key),1);assert.equal(store.get(key),baseline);
    assert.match((await run('JP')).notifications[0][2],/Spotify 区域变化 SG → JP/);
    assert.equal(store.count(key),2);assert.equal(JSON.parse(store.get(key)).Spotify,'1:JP');
  }
});
test('AI services keep unknown HTTP failures and missing regional evidence as Error',async()=>{
  for(const service of ['chatgpt','claude','gemini'])for(const [status,body,expected] of [
    [403,'<title>Just a moment...</title>','ER'],[429,'too many requests','ER'],
    [403,'Forbidden','ER']]) {
    const result=await tile(service,o=>o.url.includes('trace')?{error:'Timeout'}:{status,body});
    assert.equal(result.output.content,expected,service);assert.equal(result.output.backgroundColor,'#8E8E93');
  }
});
test('ChatGPT keeps one result and only uses Only labels for confirmed restrictions',async()=>{
  for(const [web,app,expected] of [[false,false,'SG'],[false,true,'Web Only'],[true,false,'Mobile Only'],[true,true,'NO']]) {
    const result=await tile('chatgpt',o=>o.url.includes('trace')?{body:'loc=SG\n'}:
      o.url.includes('ios.chat')?(app?{status:403,body:{error:{code:'unsupported_country_region_territory'}}}:{body:'App landing'}):
      web?{status:403,body:'unsupported_country'}:{body:{requires_cookie_consent:false}});
    assert.equal(result.output.title,'ChatGPT');assert.equal(result.output.content,expected);
  }
  for(const body of ['disallowed isp','You have been blocked','blocked_why_headline','{"cf_details":"blocked (1)"}']) {
    const result=await tile('chatgpt',o=>o.url.includes('trace')?{error:'Timeout'}:o.url.includes('ios.chat')?{status:403,body}:{body:'{}'});
    assert.equal(result.output.content,'Web Only');
  }
  const unknown=await tile('chatgpt',o=>o.url.includes('ios.chat')?{error:'Timeout'}:{body:'{}'});
  assert.equal(unknown.output.content,'TO');
});
test('Netflix needs a title page and independent original-title confirmation',async()=>{
  for(const body of ['', '<html>generic home</html>', '<title>Just a moment...</title>']) {
    const r=await tile('netflix',{body});assert.notEqual(r.output.content,'US');assert.equal(r.output.backgroundColor,'#8E8E93');
  }
  assert.equal((await tile('netflix',{body:'<title>Watch Example | Netflix</title>'})).output.content,'OK');
  const originals=await tile('netflix',o=>o.url.includes('80197526')?
    {body:'<title>Watch Original | Netflix</title>',headers:{'X-Originating-Url':o.url.replace('/title/','/hk/title/')}}:
    {status:404,body:'Not found'});
  assert.equal(originals.output.content,'HK (Originals)');assert.equal(originals.requests.length,3);
  const denied=await tile('netflix',{status:404,body:'Not found'});assert.equal(denied.output.content,'NO');
});
test('Netflix prices have a short timeout and use cached data on refresh failure',async()=>{
  const key='stash_media_check_nf_prices_v2',old=JSON.stringify({ts:1,prices:{HK:'118 HKD'}});
  const store=new Map([[key,old]]);
  const page={body:'<title>Watch Example | Netflix</title> "id":"hk","countryName":"Hong Kong"'};
  const r=await tile('netflix',o=>o.url.includes('latest.json')?{error:'Timeout'}:page,
    {argument:'nfprice=true',store});
  assert.equal(r.requests.find(o=>o.url.includes('latest.json')).timeout,2);
  assert.equal(r.output.content,'HK | 118 HKD');assert.equal(store.get(key),old);
  // 旧版 {ts, body} 缓存不再读取：刷新失败时不显示价格，也不改写旧键。
  const row={country_code:'HK',currency:'HKD',plans:[{name:'premium',price:118}]};
  for(const [client,legacy] of [['stash','stash_media_check_nf_prices_v1'],['surge','media_check_nf_prices']]) {
    const body=JSON.stringify({ts:Date.now(),body:JSON.stringify([row])}),legacyStore=new Map([[legacy,body]]);
    const ignored=await tile('netflix',o=>o.url.includes('latest.json')?{error:'Timeout'}:
      o.url.includes('netflix.com')?page:{status:503},{client,argument:'nfprice=true',store:legacyStore});
    assert.match(ignored.output.content,client==='stash'?/^HK$/:/Netflix\s+➟ HK\n/);
    assert.equal(legacyStore.get(legacy),body);assert.equal(legacyStore.size,1);
  }
});
test('Netflix price cache keeps only the reduced region map and hits it without the upstream body',async()=>{
  const rows=[{country_code:'HK',currency:'HKD',plans:[{name:'basic',price:73},{name:'premium',price:118}],padding:'x'.repeat(5000)},
    {country_code:'SG',currency:'SGD',plans:[{name:'premium',price:25.98}]}];
  for(const client of ['stash','surge']) {
    const key=client==='stash'?'stash_media_check_nf_prices_v2':'media_check_nf_prices_v2';
    const legacy=client==='stash'?'stash_media_check_nf_prices_v1':'media_check_nf_prices';
    const store=new Map([[legacy,JSON.stringify({ts:1,body:JSON.stringify(rows)})]]);
    const response=o=>o.url.includes('latest.json')?{body:rows}:
      o.url.includes('netflix.com')?{body:'<title>Watch Example</title> "id":"sg","countryName":"Singapore"'}:{status:503};
    const first=await tile('netflix',response,{client,store,now:()=>1000,argument:'nfprice=true'});
    assert.match(first.output.content,/SG \| 25\.98 SGD/);
    assert.deepEqual(JSON.parse(store.get(key)),{ts:1000,prices:{HK:'118 HKD',SG:'25.98 SGD'}});
    assert.equal(store.get(legacy),''); // 旧的完整正文在成功更新后清空一次。
    // 命中缓存时不请求上游，也不经过原始价格表的校验函数。
    const source=read('media-check.js').replace('static netflixPrices(body) {','static netflixPrices(body) { throw Error("raw validation on cache hit");');
    assert.notEqual(source,read('media-check.js'));
    const cached=store.get(key);
    const hit=await tile('netflix',response,{client,store,source,now:()=>2000,argument:'nfprice=true'});
    assert.match(hit.output.content,/SG \| 25\.98 SGD/);
    assert.equal(hit.requests.filter(o=>o.url.includes('latest.json')).length,0);
    assert.equal(store.get(key),cached);
    // 过期后刷新失败：继续使用旧价格，不改写时间戳。
    const stale=await tile('netflix',o=>o.url.includes('latest.json')?{status:200,body:'<html>error</html>'}:response(o),
      {client,store,now:()=>1000+86400000,argument:'nfprice=true'});
    assert.match(stale.output.content,/SG \| 25\.98 SGD/);assert.equal(store.get(key),cached);
  }
  // 结构不符的缓存一律视为无效并重新下载。
  for(const prices of [null,[],{},{HK:118},{hk:'118 HKD'},{HK:''},'HK']) {
    const store=new Map([['stash_media_check_nf_prices_v2',JSON.stringify({ts:999,prices})]]);
    const r=await tile('netflix',o=>o.url.includes('latest.json')?{body:rows}:
      {body:'<title>Watch Example</title> "id":"hk","countryName":"Hong Kong"'},{store,now:()=>1000,argument:'nfprice=true'});
    assert.equal(r.output.content,'HK | 118 HKD');
    assert.equal(r.requests.filter(o=>o.url.includes('latest.json')).length,1);
    assert.deepEqual(JSON.parse(store.get('stash_media_check_nf_prices_v2')).prices,{HK:'118 HKD',SG:'25.98 SGD'});
  }
});
test('Disney requires explicit support flags and does not invent coming status',async()=>{
  for(const [flag,expected] of [[true,'SG'],[false,'NO'],['true','SG'],['false','NO'],[undefined,'ER']]) {
    const r=await tile('disney',o=>o.url.includes('graphql')?
      {body:{extensions:{sdk:{session:{inSupportedLocation:flag,location:{countryCode:'SG'}}}}}}:
      {status:403,body:'Forbidden'});
    assert.equal(r.output.content,expected);
  }
});
const hboLegacyPage=pageProps=>'<script id="__NEXT_DATA__">'+JSON.stringify({props:{pageProps}})+'</script>';
test('Prime Video reports the page territory and keeps restricted regions apart from unknown pages',async()=>{
  for(const [body,content] of [['{"currentTerritory":"SG"}','SG'],['"currentTerritory" : "jp"','JP']]) {
    const r=await tile('primevideo',{body});
    assert.equal(r.output.content,content);
    assert.equal(r.output.backgroundColor,'#0779FF');
    assert.equal(r.requests.length,1);
    assert.equal(r.requests[0].url,'https://www.primevideo.com/');
  }
  // 明确受限：页面标记或未开放地区。
  for(const response of [{body:'{"isServiceRestricted":true,"currentTerritory":"SG"}'},{status:403,body:'isServiceRestricted'},
    ...['CN','CU','IR','KP','SY'].map(code=>({body:`{"currentTerritory":"${code}"}`}))]) {
    const r=await tile('primevideo',response);
    assert.equal(r.output.content,'NO');
    assert.equal(r.output.backgroundColor,'#8E8E93');
  }
  // 验证页、HTTP 错误和缺少地区都属于未知，不能判为受限。
  for(const response of [{body:'<title>Just a moment...</title>'},{status:503,body:'{"currentTerritory":"SG"}'},
    {body:'<html>Welcome</html>'},{body:'{"currentTerritory":"ZZ"}'},{body:''}]) {
    assert.equal((await tile('primevideo',response)).output.content,'ER');
  }
  assert.equal((await tile('primevideo',{error:'request timed out'})).output.content,'TO');
});
test('HBO Max preserves explicit legacy availability and partner results',async()=>{
  for(const [pageProps,expected] of [
    [{userCountry:'SG',isUserOutOfRegion:false},'SG'],
    [{userCountry:'HK',isUserOutOfRegion:true},'NO'],
    [{userCountry:'JP',isUserOutOfRegion:true},'JP (U-NEXT)'],
    [{userCountry:'CA',isUserOutOfRegion:true},'CA (Crave)'],
    [{userCountry:'KR',isUserOutOfRegion:true},'KR (Coupang Play)']]) {
    const r=await tile('hbomax',{body:hboLegacyPage(pageProps)});
    assert.equal(r.output.title,'HBO Max');
    assert.equal(r.output.content,expected);
  }
});
test('HBO Max distinguishes unavailable page data and HTTP errors from request timeouts',async()=>{
  for(const response of [
    {body:'<html>Welcome</html>'},
    {body:hboLegacyPage(null)},
    {body:'<script id="__NEXT_DATA__">{invalid JSON</script>'},
    {body:hboLegacyPage({userCountry:'SG',isUserOutOfRegion:false,isCMSErrorPage:true})},
    ...[403,429,500,503].map(status=>({status,body:hboLegacyPage({userCountry:'SG',isUserOutOfRegion:false})}))]) {
    const r=await tile('hbomax',response);
    assert.equal(r.output.content,'ER');
    assert.equal(r.output.backgroundColor,'#8E8E93');
  }
  const timeout=await tile('hbomax',{error:'request timed out'});
  assert.equal(timeout.output.content,'TO');
  assert.equal(timeout.output.backgroundColor,'#8E8E93');
});
test('HBO Max never takes legacy availability or country from nested navigation data',async()=>{
  for(const pageProps of [
    {navigation:{userCountry:'SG',isUserOutOfRegion:false}},
    {userCountry:'SG',navigation:{isUserOutOfRegion:false}},
    {isUserOutOfRegion:false,footer:{userCountry:'SG'}},
    {userCountry:'SG',isUserOutOfRegion:'false'},
    {isUserOutOfRegion:false}]) {
    assert.equal((await tile('hbomax',{body:hboLegacyPage(pageProps)})).output.content,'ER');
  }
  const r=await tile('hbomax',{body:hboLegacyPage({
    userCountry:'SG',isUserOutOfRegion:false,
    navigation:{userCountry:'US',isUserOutOfRegion:true},footer:{countryCode:'JP'}
  })});
  assert.equal(r.output.content,'SG');
});
const hboGeoPage=({brand={},pageLocales={},pageProps={}}={})=>hboLegacyPage({
  geoData:JSON.stringify({
    brand:{defaultLang:{sg:'en'},region:{asia:['sg']},territory:{},...brand},
    pageLocales:{availableLocales:['sg/en'],canBeOutOfRegion:false,pathname:'/',...pageLocales}
  }),...pageProps
});
test('HBO Max reads the viewer country from first and later response cookies with one eight-second request',async()=>{
  for(const cookies of [
    'countryCode=SG; Path=/; Secure',
    'session=opaque; Path=/, countryCode=sg; Path=/',
    ['session=opaque; Path=/','countryCode=SG; Path=/'],
    'session=opaque; Expires=Wed, 21 Oct 2026 07:28:00 GMT; Path=/, countryCode=SG; Path=/',
    ['session=opaque; Expires=Wed, 21 Oct 2026 07:28:00 GMT; Path=/','countryCode=SG; Path=/'],
    ['countryCode=SG; Path=/','countryCode=sg; Path=/']]) {
    const r=await tile('hbomax',{body:hboGeoPage(),headers:{'Set-Cookie':cookies}});
    assert.equal(r.output.content,'SG');
    assert.equal(r.requests.length,1);
    assert.equal(r.requests[0].timeout,8);
    assert.equal(r.requests[0]['auto-cookie'],false);
  }
});
test('HBO Max rejects missing ambiguous and embedded country cookies without borrowing static countries',async()=>{
  const body=hboGeoPage({pageProps:{supportedCountries:[{countryCode:'SG'}],navigation:{countryCode:'SG'}}});
  for(const cookies of [undefined,'session=opaque; Path=/',
    'session=countryCode=SG; Path=/', 'othercountryCode=SG; Path=/',
    'session=opaque; Path=/countryCode=SG', 'countryCode=SGP; Path=/',
    'countryCode=; Path=/', ['countryCode=SG; Path=/','countryCode=US; Path=/']]) {
    const r=await tile('hbomax',{body,headers:cookies===undefined?{}:{'Set-Cookie':cookies}});
    assert.equal(r.output.content,'ER');
  }
});
test('HBO Max requires a valid serialized geoData configuration',async()=>{
  for(const geoData of ['{invalid JSON','null','{}',{brand:{},pageLocales:{}}]) {
    const r=await tile('hbomax',{body:hboLegacyPage({geoData}),headers:{'Set-Cookie':'countryCode=SG'}});
    assert.equal(r.output.content,'ER');
  }
});
test('HBO Max keeps explicit geoData unavailability and partner hints separate from unknown locales',async()=>{
  for(const [country,expected] of [['DE','NO'],['JP','JP (U-NEXT)'],['CA','CA (Crave)'],['KR','KR (Coupang Play)']]) {
    const r=await tile('hbomax',{body:hboGeoPage(),headers:{'Set-Cookie':`countryCode=${country}`}});
    assert.equal(r.output.content,expected);
  }
  const unavailable=await tile('hbomax',{
    body:hboGeoPage({pageLocales:{pathname:'/geo-availability'}}),headers:{'Set-Cookie':'countryCode=SG'}
  });
  assert.equal(unavailable.output.content,'NO');
  for(const canBeOutOfRegion of [false,true]) {
    const unknown=await tile('hbomax',{
      body:hboGeoPage({pageLocales:{availableLocales:['us/en'],canBeOutOfRegion}}),
      headers:{'Set-Cookie':'countryCode=SG'}
    });
    assert.equal(unknown.output.content,'ER');
  }
});
test('HBO Max uses territory aliases for locale routing while displaying the actual viewer country',async()=>{
  const r=await tile('hbomax',{
    body:hboGeoPage({brand:{defaultLang:{},region:{americas:['us']},territory:{us:['pr']}},
      pageLocales:{availableLocales:['us/en']}}),
    headers:{'Set-Cookie':'countryCode=PR'}
  });
  assert.equal(r.output.content,'PR');
  assert.match(r.logs.join('\n'),/访问地区=PR; 路由地区=us; locale=us\/en/);
});
test('HBO Max requires the current viewer locale publication window to be valid',async()=>{
  const now=Date.parse('2026-11-09T12:00:00Z');
  const before=new Date(now-60000).toISOString(),after=new Date(now+60000).toISOString();
  for(const [windows,expected] of [
    [{'sg/en':[before,after]},'SG'],
    [{'sg/en':[before,null]},'SG'],
    [{'sg/en':[null,after]},'SG'],
    [{'sg/en':[after,null]},'ER'],
    [{'sg/en':[null,before]},'ER'],
    [{'sg/en':['invalid date',after]},'ER'],
    [{'sg/en':[before,'invalid date']},'ER'],
    [{'sg/en':'not a window'},'ER'],
    [{'sg/en':[before,after,after]},'ER'],
    [{'sg/en':[before,123]},'ER'],
    ['not a windows map','ER']]) {
    const r=await tile('hbomax',{
      body:hboGeoPage({pageLocales:{windows}}),headers:{'Set-Cookie':'countryCode=SG'}
    },{now:()=>now});
    assert.equal(r.output.content,expected);
  }
});
test('HBO Max unknown geoData and timeout results preserve the last valid notification baseline',async()=>{
  const store=new Map(),argument='mode=home&notify=false'+stashForm({notify:true});
  const run=response=>tile('monitor',o=>o.url.includes('hbomax')?response:{status:503,body:''},
    {store,argument,scriptMeta:{type:'cron'}});
  const first=await run({body:hboGeoPage(),headers:{'Set-Cookie':'countryCode=SG'}});
  assert.equal(first.notifications.length,0);
  const key=[...store.keys()].find(k=>k.startsWith('stash_media_check_notify_v1:'));
  assert.equal(JSON.parse(store.get(key))['HBO Max'],'1:SG');
  for(const response of [{body:hboGeoPage()},{error:'Timeout'}]) {
    const unknown=await run(response);
    assert.equal(unknown.notifications.length,0);
    assert.equal(JSON.parse(store.get(key))['HBO Max'],'1:SG');
  }
  const changed=await run({
    body:hboGeoPage({brand:{defaultLang:{us:'en'},region:{americas:['us']}},pageLocales:{availableLocales:['us/en']}}),
    headers:{'Set-Cookie':'countryCode=US'}
  });
  assert.equal(changed.notifications.length,1);
  assert.match(changed.notifications[0][2],/HBO Max 区域变化 SG → US/);
});
test('YouTube uses one normal request and can recover a failed primary probe',async()=>{
  const primary=await tile('youtube',{body:'ad-free "INNERTUBE_CONTEXT_GL": "HK"'});
  assert.equal(primary.output.content,'HK');assert.equal(primary.requests.length,1);
  for(const failed of [{error:'connection reset'},{status:403,body:'Forbidden'},{body:'<html>consent</html>'}]) {
    const fallback=await tile('youtube',o=>o.headers.Cookie?{body:'purchaseButtonOverride "contentRegion":"SG"'}:failed);
    assert.equal(fallback.output.content,'SG');assert.equal(fallback.requests.length,2);
  }
  for(const body of ['"contentRegion":"SG"','<html>unknown</html>'])
    assert.equal((await tile('youtube',{body})).output.content,'ER');
});
test('YouTube and TikTok do not spend a second timeout on a dead route',async()=>{
  for(const service of ['youtube','tiktok'])for(const error of ['Timeout','The request timed out.',{domain:'NSURLErrorDomain',code:-1001}]) {
    let calls=0;
    const r=await tile(service,()=>calls++?{body:'ad-free "contentRegion":"SG" "region":"SG"'}:{error});
    assert.equal(r.output.content,'TO',service);assert.equal(r.requests.length,1,service);
  }
  // 其它错误仍会尝试第二个入口。
  const tiktok=await tile('tiktok',o=>o.url.endsWith('/explore')?{error:'connection reset'}:{body:'"region":"SG"'});
  assert.equal(tiktok.output.content,'SG');assert.equal(tiktok.requests.length,2);
});
test('Meta AI shows legal redirect region and tolerates a failed optional lookup',async()=>{
  for(const legal of [{url:'https://www.meta.com/sg/legal/',body:'Legal'},
    {body:'<link rel="canonical" href="https://www.meta.com/sg/legal/">'}]) {
    const r=await tile('metaai',o=>o.url.endsWith('/ajax')?pixelResponses['meta-ajax']:legal);
    assert.equal(r.output.title,'Meta AI');assert.equal(r.output.content,'SG');assert.equal(r.output.backgroundColor,'#0866FF');
    assert.equal(r.requests[1].timeout,1);
  }
  const failed=await tile('metaai',o=>o.url.endsWith('/ajax')?{status:400,body:'Bad request'}:{error:'Timeout'});
  assert.equal(failed.output.content,'TO');
  assert.equal(failed.requests[1].url,'https://www.meta.ai/');
});
test('Meta AI home fallback requires evidence and distinguishes blocked/rate-limited pages',async()=>{
  for(const [home,expected] of [[{body:'KadabraRootContainer "code":"en_US"'},'US'],
    [{body:'GeoBlockedErrorRoot'},'NO'],[{body:'AbraRateLimitedErrorRoot'},'ER'],
    [{status:403,body:'Forbidden'},'ER'],[{body:'<title>Just a moment...</title>'},'ER'],[{body:'generic home'},'ER']]) {
    const r=await tile('metaai',o=>o.url.endsWith('/ajax')?{status:403,body:'Forbidden'}:home);
    assert.equal(r.output.content,expected);
  }
  assert.equal((await tile('metaai',{status:429,body:'slow down'})).output.content,'ER');
});
test('TikTok checks fallback status, regions and explicit Hong Kong restriction',async()=>{
  const first=await tile('tiktok',{body:'"region":"SG"'});assert.equal(first.output.content,'SG');assert.equal(first.requests.length,1);
  const fallback=await tile('tiktok',o=>o.url.endsWith('/explore')?{body:'unknown'}:{body:'"region": "US"'});
  assert.equal(fallback.output.content,'US');assert.equal(fallback.requests.length,2);
  for(const response of [{status:200,body:'https://www.tiktok.com/hk/notfound'},
    {status:404,url:'https://www.tiktok.com/hk/notfound',body:'Not found'}])assert.equal((await tile('tiktok',response)).output.content,'NO');
  const rejected=await tile('tiktok',o=>o.url.endsWith('/explore')?{body:'unknown'}:{status:403,body:'"region":"US"'});
  assert.equal(rejected.output.content,'ER');
  assert.equal((await tile('tiktok',{body:'<title>Just a moment...</title>'})).output.content,'ER');
});
test('Summaries keep the service order; Prime Video is a Stash card and optional on Surge',async()=>{
  const response=o=>{
    const u=o.url;
    if(u.includes('netflix'))return {body:'<title>Watch Example | Netflix</title>'};
    if(u.includes('graphql'))return {body:{extensions:{sdk:{session:{inSupportedLocation:true,location:{countryCode:'SG'}}}}}};
    if(u.includes('disneyplus'))return {body:'Region: SG CNBL: 1'};
    if(u.includes('hbomax'))return {body:'<script id="__NEXT_DATA__">{"props":{"pageProps":{"userCountry":"SG","isUserOutOfRegion":false}}}</script>'};
    if(u.includes('primevideo'))return {body:'{"currentTerritory":"SG"}'};
    if(u.includes('youtube'))return {body:'ad-free "countryCode":"SG"'};
    if(u.includes('spotify'))return {body:spotifyConfig('SG')};
    if(u.includes('trace'))return {body:'loc=SG\n'};
    if(u.includes('gemini'))return {body:'45631641,null,true ,2,1,200,"SGP"'};
    if(u.includes('meta.ai'))return {body:'KadabraRootContainer "code":"en_SG"'};
    if(u.includes('tiktok'))return {body:'"region":"SG"'};
    if(u.includes('viu'))return {body:'/ott/hk/'};
    return {body:'<html>Welcome</html>'};
  };
  const base=['Netflix','Disney+','HBO Max','YouTube','Spotify','TikTok','ChatGPT','Claude','Gemini','Meta AI','Reddit'];
  const withPrime=[...base.slice(0,3),'Prime Video',...base.slice(3)];
  const names=r=>r.output.content.split('\n').map(line=>line.split('➟')[0].trim());
  for(const [client,expected] of [['stash',withPrime],['surge',base]]) {
    const r=await tile('all',response,{client});
    assert.deepEqual(names(r),expected);
    assert.match(r.output.title,new RegExp(`${expected.length}/${expected.length}`));
    assert.ok(r.output[client==='stash'?'backgroundColor':'icon-color']);
    assert.equal(r.requests.some(o=>o.url.includes('primevideo')),client==='stash');
  }
  const viu=await tile('all',response,{client:'surge',argument:'viu=true'});
  assert.match(viu.output.title,/12\/12/);assert.match(viu.output.content.split('\n')[4],/^Viu/);
  // Surge 可选项：开启后紧随 HBO Max，与 Viu 可同时启用；不可用时隐藏。
  const prime=await tile('all',response,{client:'surge',argument:'primevideo=true'});
  assert.deepEqual(names(prime),withPrime);assert.match(prime.output.title,/12\/12/);
  const both=await tile('all',response,{client:'surge',argument:'primevideo=true&viu=true'});
  assert.deepEqual(names(both),[...withPrime.slice(0,5),'Viu',...withPrime.slice(5)]);assert.match(both.output.title,/13\/13/);
  const hidden=await tile('all',o=>o.url.includes('primevideo')?{body:'{"currentTerritory":"CN"}'}:response(o),
    {client:'surge',argument:'primevideo=true'});
  assert.deepEqual(names(hidden),base);assert.match(hidden.output.title,/11\/11/);
});
test('IP metadata starts while IPv6 is still pending',async()=>{
  let pending, geoStarted=false;
  const r=await ipPanel({argument:'mode=home',intercept:(o,cb)=>{
    if(o.url.includes('api6.ipify.org')){pending=cb;return true;}
    if(o.url.includes('ip-api.com')){geoStarted=true;assert.equal(typeof pending,'function');pending(null,{status:503},'');}
  }});
  assert.ok(geoStarted);assert.match(r.output.content,/198\.51\.100\.10/);
});
test('Stash queries geography and organization every refresh and tolerates unavailable storage',async()=>{
  for(const tile of ['local','outbound']) {
    const store=new Map(),now=100000000,argument=`tile=${tile}&mode=collapsed`;
    for(const time of [now,now+600000,now+21600001]) {
      const r=await ipPanel({store,now:time,argument});
      assert.equal(r.requests.length,tile==='local'?2:3);
      assert.ok(r.requests.some(o=>o.url.includes(tile==='local'?'bilibili':'ipinfo')));
      assert.ok(r.requests.some(o=>o.url.includes(tile==='local'?'ip.sb':'ip-api.com')));
    }
    assert.equal(store.has('stash.ip-security.geo.v1'),false);
    assert.equal(store.has('stash.ip-security.last-good.v1'),false);
    assert.match((await ipPanel({argument,storageThrows:true})).output.content,tile==='local'?/深圳/:/台北/);
  }
});

test('Surge and Stash default mainland geography prefers bilibili, then Baidu, then ip.sb',async()=>{
  for(const client of ['surge','stash']) for(const mode of ['home','collapsed']) {
    for(const source of ['bilibili','baidu','ipsb']) {
      const r=await ipPanel({client,argument:`tile=local&mode=${mode}`,intercept(o,cb){
        if(o.url.includes('bilibili') && source!=='bilibili') {
          cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2'}}));return true;
        }
        if(o.url.includes('opendata.baidu')) {
          assert.ok(o.url.includes('203.0.113.2'));
          if(source==='baidu') cb(null,{status:200},JSON.stringify({data:[{location:'百度地区 百度运营商'}]}));
          else cb('request timed out',null,null);
          return true;
        }
        if(o.url.includes('ip.sb')) {
          assert.ok(o.url.includes('203.0.113.2'));
          cb(null,{status:200},JSON.stringify({country_code:'CN',country:'China',city:'Selected City',organization:'Selected ISP'}));return true;
        }
      }});
      const expected={baidu:/百度地区[\s\S]*百度运营商/,bilibili:/深圳[\s\S]*中国电信/,ipsb:/Selected City[\s\S]*Selected ISP/};
      assert.match(r.output.content,expected[source]);
      for(const other of Object.keys(expected).filter(key=>key!==source))assert.doesNotMatch(r.output.content,expected[other]);
      assert.equal(r.requests.filter(o=>o.url.includes('bilibili')).length,1);
      const order=['bilibili','baidu','ipsb'];
      assert.deepEqual(r.logs.filter(line=>line.startsWith('本地地区：尝试 ')).map(line=>line.split(' ').at(-1)),
        order.slice(0,order.indexOf(source)+1));
      assert.equal(r.requests.filter(o=>o.url.includes('opendata.baidu')).length,source==='bilibili'?0:1);
      if(client==='stash') {
        assert.equal(r.output.backgroundColor,'#00796B');assert.equal(r.requests.length,source==='bilibili'?2:3);
        assert.ok(r.requests.every(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT'));
      }
    }
  }
});

test('Stash local fallback preserves roaming country and can use the same-IP geo lookup',async()=>{
  for(const country of ['新加坡',null]) {
    const r=await ipPanel({argument:'tile=local&mode=collapsed',intercept:(o,cb)=>{
      if(o.url.includes('bilibili')) {cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2',country,isp:'Singtel'}}));return true;}
      if(/ip-api\.com\/json\/|ipinfo\.io/.test(o.url)) {cb('timeout',null,null);return true;}
      if(o.url.includes('ip.sb')) {
        cb(null,{status:200},JSON.stringify({ip:'203.0.113.2',country_code:'SG',country:'Singapore',city:'Singapore',organization:'Singtel'}));return true;
      }
    }});
    assert.equal(r.output.backgroundColor,'#00796B');assert.match(r.output.content,/🇸🇬.*Singtel/);
    assert.doesNotMatch(r.output.content,/🇨🇳|中国/);
    assert.ok(r.requests.some(o=>o.url.includes('ipinfo.io/203.0.113.2/json')));
    assert.ok(!r.requests.some(o=>o.url.includes('opendata.baidu')));
  }
});
test('Stash exit geography switches to ipinfo before using probe metadata',async()=>{
  for(const mode of ['home','collapsed']) {
    const r=await ipPanel({argument:`tile=outbound&mode=${mode}&mask_ip=2`,
      ippureData:{ip:'198.51.100.10',countryCode:'US',country:'US',city:'Probe City',asOrganization:'Probe ISP'},
      intercept(o,cb){
        if(o.url.includes('ip-api.com')){cb(null,{status:403},'denied');return true;}
        if(o.url.includes('ipinfo')){
          cb(null,{status:200},JSON.stringify({country:'CA',city:'Fallback City',org:'AS64500 Selected ISP'}));return true;
        }
      }});
    assert.equal(r.output.backgroundColor,'#1565C0');
    assert.match(r.output.content,/🇨🇦[\s\S]*Fallback City[\s\S]*Selected ISP/);
    assert.doesNotMatch(JSON.stringify(r.output),/198\.51\.100\.10|Probe City|Probe ISP|🇺🇸/);
    assert.ok(r.requests.every(o=>!o.headers?.['X-Stash-Selected-Proxy']));
  }
});

test('Stash outbound retains only known country when both detailed geo sources fail',async()=>{
  const r=await ipPanel({argument:'mode=collapsed',ippureData:{ip:'198.51.100.10',countryCode:'SG',country:'SG'},intercept:(o,cb)=>{
    if(/ip-api.com|ipinfo/.test(o.url)){cb('timeout',null,null);return true;}
  }});
  assert.equal(r.output.title,'出口 IP\n198.51.100.10');assert.equal(r.output.backgroundColor,'#1565C0');
  assert.equal(r.output.content,'🇸🇬 SG · 运营商未知');assert.equal(r.requests.length,4);
  assert.ok(r.requests.some(o=>o.url.includes('lang=zh-CN')));
});
test('Stash keeps current IP and unknown geography when every metadata source is empty',async()=>{
  for(const service of ['local','outbound']) {
    const r=await ipPanel({argument:`tile=${service}&mode=collapsed`,intercept:(o,cb)=>{
      if(o.url.includes('bilibili')) {cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2'}}));return true;}
      if(o.url==='https://1.1.1.1/cdn-cgi/trace') {cb(null,{status:200},'ip=198.51.100.10\n');return true;}
      if(/ip-api.com|ipinfo|opendata|ip.sb/.test(o.url)){cb('timeout',null,null);return true;}
    }});
    assert.equal(r.output.backgroundColor,'#9E9E9E');assert.match(r.output.content,/地区查询失败/);
    assert.match(r.output.title,/203\.0\.113\.2|198\.51\.100\.10/);
    assert.doesNotMatch(r.output.content,/🇨🇳|🇸🇬|台北|深圳/);
  }
});

const failedGeography = (localIP='203.0.113.2') => (o,cb) => {
  if(o.url.includes('bilibili')) {cb(null,{status:200},JSON.stringify({data:{addr:localIP}}));return true;}
  if(/ip-api.com|ipinfo|opendata|ip.sb\/geoip\//.test(o.url)){cb('timeout',null,null);return true;}
};
test('Stash summary keeps risk cache independent and never revives old geography after current lookups fail',async()=>{
  const store=new Map(),now=100000000;
  for(const service of ['local','outbound','risk'])await ipPanel({store,now,argument:`tile=${service}&mode=collapsed`});
  const r=await ipPanel({store,now:now+600000,argument:'tile=summary&mode=home',
    intercept:failedGeography(),ippureData:{ip:'198.51.100.10'}});
  assert.match(r.output.content,/IP 风险系数：12% 极度纯净\nIP 类型：住宅 IP · 原生 IP/);
  assert.doesNotMatch(r.output.content,/台北|深圳|Example|中国电信/);
  assert.match(r.output.content,/本地 IP：203\.0\.113\.2\n地区：查询失败/);
  assert.match(r.output.content,/出口 IP：198\.51\.100\.10\n地区：查询失败/);
});

test('Stash ignores legacy geography caches and uses current fallback data',async()=>{
  const now=100000000;
  const oldField=value=>({value,ts:now-1000});
  const store=new Map([
    ['stash.ip-security.geo.v1',JSON.stringify({
      'baidu:203.0.113.2':{ts:now-1000,data:{data:[{location:'OldLocation OldISP'}]}},
      'ipapi-zh:198.51.100.10':{ts:now-1000,data:{status:'success',country:'OldLocation',countryCode:'TW',isp:'OldISP'}},
      'ipinfo:198.51.100.10':{ts:now-1000,data:{country:'TW',city:'OldLocation',org:'OldISP'}}
    })],
    ['stash.ip-security.last-good.v1',JSON.stringify(Object.fromEntries(
      ['local:203.0.113.2','outbound:198.51.100.10','outbound:ipapi-zh:198.51.100.10'].map(key=>
        [key,{ts:now-1000,fields:{location:oldField('OldLocation'),shortLocation:oldField('OldLocation'),
          countryCode:oldField('TW'),organization:oldField('OldISP')}}]))) ]
  ]);
  const before=[...store];
  for(const service of ['local','outbound']) {
    const r=await ipPanel({store,now,argument:`tile=${service}&mode=collapsed`,
      ippureData:{ip:'198.51.100.10',countryCode:'US',country:'US',city:'Probe City',asOrganization:'Probe ISP'},
      intercept(o,cb){
        if(/ip-api.com|opendata/.test(o.url)){cb('timeout',null,null);return true;}
        if(o.url.includes('ip.sb')){cb(null,{status:200},JSON.stringify({country_code:'CN',country:'China',city:'Fresh City',organization:'Fresh ISP'}));return true;}
      }});
    assert.doesNotMatch(r.output.content,/OldLocation|OldISP/);
    assert.match(r.output.content,service==='local'?/深圳.*中国电信/:/🇸🇬 SG.*Example/);
  }
  assert.deepEqual([...store],before);
});

test('Stash failed node changes never borrow metadata, including after returning to the previous IP',async()=>{
  for(const service of ['local','outbound']) {
    const store=new Map(), now=100000000, argument=`tile=${service}&mode=collapsed`;
    const initial=await ipPanel({store,now,argument});
    const next=await ipPanel({store,now:now+7*3600000,argument,outIP:'198.51.100.11',
      intercept:failedGeography('203.0.113.3')});
    assert.doesNotMatch(next.output.content,/深圳|台北|Example|中国电信/);
    assert.match(next.output.title,service==='local'?/203\.0\.113\.3/:/198\.51\.100\.11/);
    const back=await ipPanel({store,now:now+8*3600000,argument,intercept:failedGeography()});
    assert.doesNotMatch(back.output.content,/深圳|台北|Example|中国电信/);
  }
});
test('Stash fresh geography respects masking and flags without retaining old IPv6',async()=>{
  const store=new Map(), now=100000000;
  await ipPanel({store,now,argument:'mode=home',outIPv6:'2001:db8::10'});
  const r=await ipPanel({store,now:now+7*3600000,argument:'mode=home&mask_ip=2&tw_flag=cn'});
  assert.equal(r.output.title,'出口 IP');assert.match(r.output.content,/🇨🇳/);assert.doesNotMatch(r.output.content,/🇹🇼|198\.51|2001:|IPv6/);
  const localStore=new Map();await ipPanel({store:localStore,now,argument:'tile=local&mode=collapsed'});
  const local=await ipPanel({store:localStore,now:now+7*3600000,argument:'tile=local&mode=home&mask_ip=2'});
  assert.equal(local.output.url,'https://ippure.com/?ip=203.0.113.2');
  assert.doesNotMatch(local.output.title+'\n'+local.output.content,/203\.0\.113\.2/);
});
test('Stash purity reuses missing fields only for IPPure current IP and accepts fresh zero/false',async()=>{
  const store=new Map(), now=100000000, argument='tile=risk&mode=collapsed';
  const initial=await ipPanel({store,now,argument});
  const same=await ipPanel({store,now:now+600000,argument,ippureData:{ip:'198.51.100.10'}});
  assert.equal(same.output.content,initial.output.content);assert.equal(same.output.title,initial.output.title);
  const fresh=await ipPanel({store,now:now+1200000,argument,
    ippureData:{ip:'198.51.100.10',fraudScore:0,isResidential:false,isBroadcast:false}});
  assert.equal(fresh.output.content,'机房 IP · 原生 IP');assert.equal(fresh.output.title,'IP 风险系数\n0% 极度纯净');
  for(const ip of ['198.51.100.11',undefined,'','Unknown','999.1.1.1']) {
    const next=await ipPanel({store,now:now+1800000,argument,outIP:'198.51.100.10',ippureData:{ip}});
    assert.equal(next.output.backgroundColor,'#9E9E9E');assert.match(next.output.content,/类型未知/);
    assert.equal(next.requests.filter(o=>o.url.includes('ippure')).length,1);
    assert.equal(next.requests.length,1);
  }
  const failed=await ipPanel({store,now:now+1800000,argument,riskFailure:true});
  assert.equal(failed.output.content,'风险评分检测失败');assert.equal(failed.requests.length,1);
});
test('Stash failed refreshes do not renew old fields and all-expired geography stays unknown',async()=>{
  const store=new Map(), now=100000000, argument='tile=risk&mode=collapsed';
  await ipPanel({store,now,argument});
  await ipPanel({store,now:now+23*3600000,argument,ippureData:{ip:'198.51.100.10',fraudScore:90}});
  const partial=await ipPanel({store,now:now+25*3600000,argument,ippureData:{ip:'198.51.100.10'}});
  assert.equal(partial.output.title,'IP 风险系数\n90% 极度风险');assert.match(partial.output.content,/类型未知 · 来源未知/);
  for(const service of ['local','outbound']) {
    const geoStore=new Map(), arg=`tile=${service}&mode=collapsed`;
    await ipPanel({store:geoStore,now,argument:arg});
    await ipPanel({store:geoStore,now:now+3600000,argument:arg}); // successful refresh followed by failed lookups cannot revive old geography
    await ipPanel({store:geoStore,now:now+23*3600000,argument:arg,intercept:failedGeography()});
    const expired=await ipPanel({store:geoStore,now:now+25*3600000,argument:arg,intercept:failedGeography()});
    assert.doesNotMatch(expired.output.content,/台北|深圳|Example|中国电信/);
  }
});
test('Stash cache survives unavailable/corrupt storage and caps saved IPs',async()=>{
  const key='stash.ip-security.last-good.v1';
  for(const value of ['invalid','[]','null']) {
    const store=new Map([[key,value]]);
    assert.match((await ipPanel({store,argument:'tile=risk'})).output.content,/12% 极度纯净/);
  }
  assert.match((await ipPanel({storageThrows:true,argument:'tile=risk'})).output.content,/12% 极度纯净/);
  const store=new Map();
  for(let i=1;i<=35;i++)await ipPanel({store,now:100000000+i,argument:'tile=risk',outIP:`198.51.100.${i}`});
  const records=JSON.parse(store.get(key));assert.equal(Object.keys(records).length,32);
  assert.ok(!records['risk:198.51.100.1']);assert.ok(records['risk:198.51.100.35']);
});
test('Stash IP lookup failure never reuses a last-success address',async()=>{
  for(const service of ['local','outbound']) {
    const store=new Map(), argument=`tile=${service}&mode=collapsed`;
    await ipPanel({store,argument});
    const failed=await ipPanel({store,argument,localIP:null,ipFailure:true});
    assert.equal(failed.output.backgroundColor,'#9E9E9E');assert.match(failed.output.content,/无法获取/);
    assert.doesNotMatch(JSON.stringify(failed.output),/198\.51\.100|203\.0\.113|台北|深圳/);
  }
  const store=new Map(), now=100000000, argument='tile=risk&mode=collapsed';
  await ipPanel({store,now,argument,outIPv6:'2001:db8::1',ippureData:{ip:'2001:db8::1',fraudScore:0,isResidential:false,isBroadcast:false}});
  const same=await ipPanel({store,now:now+600000,argument,outIPv6:'2001:db8::1',ippureData:{ip:'2001:DB8::1'}});
  assert.equal(same.output.title,'IP 风险系数\n0% 极度纯净');assert.match(same.output.content,/机房 IP · 原生 IP/);
  const changed=await ipPanel({store,now:now+600000,argument,ippureData:{ip:'2001:db8::2'}});
  assert.equal(changed.output.backgroundColor,'#9E9E9E');
  for(const ip of ['2001:::1',':2001::1','2001::1:']) {
    const invalidStore=new Map();
    await ipPanel({store:invalidStore,now,argument,ippureData:{ip,fraudScore:12}});
    assert.equal(invalidStore.size,0);
  }
});

test('Netflix accepts known video markup and prioritizes request country',async()=>{
  for(const marker of ['<meta property="og:video" content="video">','<div data-uia="episodes">','"playableVideo":{}']) {
    const r=await tile('netflix',{body:marker+' "preferredLocale":{"country":"US"},"requestCountry":{"id":"SG"}'});
    assert.equal(r.output.content,'SG');assert.equal(r.requests.length,1);
  }
});
test('Reddit distinguishes rate limiting, explicit blocks and unknown responses',async()=>{
  for(const [status,body,expected] of [[429,'slow down','ER'],[403,'You have been blocked','NO'],
    [403,'Forbidden','ER'],[200,'<title>Just a moment...</title>','ER'],[200,'Welcome','OK']]) {
    assert.equal((await tile('reddit',{status,body})).output.content,expected);
  }
});
test('Surge Viu changes SG → NO → SG notify twice while NO stays hidden',async()=>{
  const store=new Map(), options={client:'surge',store,argument:'mode=home&viu=true&notify=true'};
  for (const [location,notification] of [['sg',null],['no-service','Viu 解锁失效'],['sg','Viu 已解锁']]) {
    const r=await tile('all',o=>o.url==='https://www.viu.com/' ?
      {url:'https://www.viu.com/ott/'+location+'/',body:'Page'}:{status:500,body:''},options);
    assert.equal(r.output.content.includes('Viu'),location==='sg');
    assert.deepEqual(r.notifications.map(n=>n[2].includes(notification)),notification ? [true] : []);
  }
});

test('Surge Viu recognizes final region and no-service before body country links',async()=>{
  // Invoke the real optional checker without making unrelated service requests.
  const source=read('media-check.js');
  const entry=source.lastIndexOf('(async () => {');
  assert.ok(entry>0,'media script entry must exist');
  const declarations=source.slice(0,entry);
  for(const [url,body,expectedStatus,region] of [
    ['https://www.viu.com/ott/sg/','Welcome',1,'SG'],
    ['https://www.viu.com/ott/no-service','<a href="/ott/hk/">Hong Kong</a>',0,'NO']]) {
    const ctx={$environment:{'surge-version':'5'},console:quiet,
      $httpClient:{get:(o,cb)=>cb(null,{status:200,url,headers:{}},body)}};
    vm.createContext(ctx);
    const result=await vm.runInContext(declarations+'\nServiceChecker.checkViu()',ctx);
    assert.equal(result.status,expectedStatus);assert.equal(result.region,region);
  }
});

// Redacted responses captured through Pixel Stash on 2026-09-30.
const pixelResponses=JSON.parse(fs.readFileSync(path.join(__dirname,'../fixtures/media_pixel_20260930.json'),'utf8'));
for(const service of ['chatgpt','claude']) {
  test('Stash Windows accepts integer trace timeout for '+service+' regional fallback',async()=>{
    const r=await tile(service,o=>{
      // Stash 5.1.0 on Windows rejects fractional seconds before opening a connection.
      if(!Number.isInteger(o.timeout)) return {error:'invalid type: floating point, expected u64'};
      if(o.url.endsWith('/cdn-cgi/trace')) return {body:'loc=US\n'};
      if(service==='claude') return pixelResponses['claude-login'];
      return pixelResponses[o.url.includes('ios.chat')?'gpt-app':'gpt-web'];
    },{environment:{'stash-version':'5.1.0',system:'Windows'},argument:'log=shared'});
    assert.equal(r.output.content,'US');
    assert.deepEqual(r.requests.filter(o=>o.url.endsWith('/cdn-cgi/trace')).map(o=>o.timeout),[5]);
  });
}
test('Pixel generic App probe denial must not become a false Web Only result',async()=>{
  for(const client of ['stash','surge']) {
    const r=await tile('chatgpt',o=>o.url.includes('/trace')?{body:'loc=US\n'}:
      pixelResponses[o.url.includes('ios.chat')?'gpt-app':'gpt-web'],{client});
    if(client==='stash') assert.equal(r.output.content,'US');
    else assert.match(r.output.content,/ChatGPT.*US/);
  }
});
test('Claude retains regional fallback for a browser challenge, without treating generic 403 as success',async()=>{
  for(const [trace,expected] of [[{body:'loc=US\n'},'US'],[{body:'loc=HK\n'},'ER'],[{error:'Timeout'},'ER']]) {
    const r=await tile('claude',o=>o.url.includes('/trace')?trace:pixelResponses['claude-login']);
    assert.equal(r.output.content,expected);
  }
  for(const login of [{status:403,body:'Forbidden'},{status:429,body:'<title>Just a moment...</title>'}]) {
    const r=await tile('claude',o=>o.url.includes('/trace')?{body:'loc=US\n'}:login);
    assert.equal(r.output.content,'ER');
  }
  const restricted=await tile('claude',o=>o.url.includes('/trace')?{body:'loc=US\n'}:{status:403,body:'app-unavailable-in-region'});
  assert.equal(restricted.output.content,'NO');
});
test('Ordinary challenge-platform script inclusion is not a verification page',async()=>{
  const r=await tile('claude',o=>o.url.includes('/trace')?{body:'loc=US\n'}:
    {body:'<title>Claude</title><script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>'});
  assert.equal(r.output.content,'US');
});
test('Meta AI accepts the captured endpoint authentication response, not arbitrary 401 errors',async()=>{
  const r=await tile('metaai',o=>o.url.endsWith('/ajax')?pixelResponses['meta-ajax']:{error:'Timeout'});
  assert.equal(r.output.content,'OK');
  const region=await tile('metaai',o=>o.url.endsWith('/ajax')?pixelResponses['meta-ajax']:
    {body:'<link rel="canonical" href="https://www.meta.com/us/legal/">'});
  assert.equal(region.output.content,'US');
  const bad=await tile('metaai',{status:401,body:'Unauthorized'});assert.equal(bad.output.content,'ER');
});
test('TikTok HK about page is unavailable; infrastructure ALISG is never a user region',async()=>{
  const r=await tile('tiktok',pixelResponses['tiktok-explore']);
  assert.equal(r.output.content,'NO');assert.equal(r.requests.length,1);
  assert.equal((await tile('tiktok',pixelResponses['tiktok-home'])).output.content,'ER');
  assert.equal((await tile('tiktok',pixelResponses['tiktok-sg'])).output.content,'SG');
});

test('Stash summary and notifications never substitute third-party scores or Surge cache',async()=>{
  const ip='198.51.100.11', now=100000000;
  const original=JSON.stringify({ip,score:33,source:'ProxyCheck',api:'proxycheck',hasKey:false,ts:now/1000});
  const store=new Map([['riskScoreCache',original]]);
  const legacy='risk_api=proxycheck&ipqs_key=fixture-secret'+stashForm({risk_api:'scamalytics'});
  const options={store,now,outIP:ip,ippureData:{ip,isResidential:true,isBroadcast:false}};
  await monitor({store,now,argument:legacy});
  const notification=await monitor({...options,argument:legacy});
  const summary=await ipPanel({...options,argument:'tile=summary&mode=home&'+legacy});
  assert.equal(summary.output.content.split('\n')[0],'IP 风险系数：暂无有效评分');
  assert.equal(notification.notifications.length,1);
  assert.match(notification.notifications[0][2],/IP 风险系数：未知（检测失败） \| 类型：住宅 IP · 原生 IP/);
  assert.equal(store.get('riskScoreCache'),original);
  for(const r of [summary,notification]) {
    assert.equal(r.requests.filter(o=>o.url==='https://my.ippure.com/v1/info').length,1);
    assert.ok(!r.requests.some(o=>/ipqualityscore|proxycheck|scamalytics|\/v1\/card/.test(o.url)));
    assert.doesNotMatch(r.logs.join('\n'),/fixture-secret/);
  }
});

test('Surge and Stash explicit mainland geography selection skips Baidu and respects the selected source',async()=>{
  for(const client of ['surge','stash']) for(const source of ['bilibili','ipsb']) {
    const r=await ipPanel({client,now:100000000,argument:`tile=local&local_geoapi=${source}`,intercept(o,cb){
      if(o.url.includes('ip.sb')){cb(null,{status:200},JSON.stringify({country_code:'CN',country:'China',city:'Selected City',organization:'Selected ISP'}));return true;}
    }});
    assert.ok(!r.requests.some(o=>o.url.includes('opendata')));
    assert.match(r.output.content,source==='ipsb'?/Selected City[\s\S]*Selected ISP/:/深圳[\s\S]*中国电信/);
    if(client==='stash')assert.equal(r.requests.find(o=>o.url.includes('ip.sb')).timeout,5);
  }
});

const ipApiGeoRequests=requests=>requests.filter(({url})=>{
  const target=new URL(url);
  return target.hostname==='ip-api.com'&&target.pathname.startsWith('/json/');
});

test('Non-mainland local geography follows the exit source order for the local IP and reuses shared lookups',async()=>{
  const localIP='203.0.113.2';
  for(const client of ['surge','stash']) for(const localSource of ['auto','bilibili','baidu','ipsb'])
  for(const [lang,sameIP,source,infoFails] of [
    ['zh-Hans',true,'auto',false],['en',false,'auto',false],
    ['zh-Hant',false,'ipinfo',false],['zh-Hans',false,'ipinfo',true]
  ]) {
    const outIP=sameIP?localIP:'198.51.100.10';
    const r=await ipPanel({client,localIP,outIP,argument:`tile=summary&lang=${lang}&local_geoapi=${localSource}&remote_geoapi=${source}`,
      recentRequests:[{URL:'https://1.1.1.1/cdn-cgi/trace',policyName:'DIRECT'}],
      intercept(o,cb){
        const url=new URL(o.url);
        let data;
        if(url.hostname.includes('bilibili'))data={data:{addr:localIP,country:'中国',province:'香港特别行政区',isp:'Local Probe ISP'}};
        else if(url.hostname==='api.ip.sb')data={country_code:'HK',country:'Hong Kong',organization:'Local Probe ISP'};
        else if(['ip-api.com','ipinfo.io'].includes(url.hostname)){
          const local=url.pathname.includes(localIP), prefix=local?'Local':'Exit', cc=local?'HK':'US';
          if(url.hostname==='ipinfo.io') {
            if(local&&infoFails){cb('timeout',null,null);return true;}
            data={country:cc,city:prefix+' Info City',region:prefix+' Region',org:'AS42 '+prefix+' Info ISP'};
          }else{
            data={status:'success',countryCode:cc,country:cc,city:prefix+' API City',regionName:prefix+' Region',isp:prefix+' API ISP'};
          }
        }else return;
        cb(null,{status:200},JSON.stringify(data));return true;
      }});
    const [local,exit]=r.output.content.split('\n\n').filter(block=>/^(?:本[地機] IP|出口 IP|Local IP|Outbound IP)/.test(block));
    const city=source==='ipinfo'&&!infoFails?'Info':'API', isp=infoFails?'API':'Info';
    assert.ok(local.includes('Local '+city+' City, Local Region, HK'),local);
    assert.ok(local.includes('Local '+isp+' ISP'),local);
    if(sameIP) {
      assert.deepEqual(local.split('\n').slice(1),exit.split('\n').slice(1));
      assert.ok(!r.requests.some(o=>o.url.includes('api.ip.sb/geoip/')));
    }
    else assert.match(exit,/Exit .* City, Exit Region, US[\s\S]*Exit Info ISP/);
    assert.equal(r.requests.filter(o=>o.url==='https://ipinfo.io/'+localIP+'/json').length,1);
    const queries=ipApiGeoRequests(r.requests).filter(o=>o.url.includes(localIP));
    if(city==='Info')assert.equal(queries.length,0);
    else assert.deepEqual(queries.map(o=>new URL(o.url).searchParams.get('lang')),[lang==='en'?'en':'zh-CN']);
    assert.ok(!r.requests.some(o=>o.url.includes('opendata.baidu')));
  }
});

test('Network-change notifications reuse the Hong Kong exit lookup even with a fixed local source',async()=>{
  for(const client of ['surge','stash']) {
    const store=new Map(),ip='203.0.113.6';
    const argument=(client==='surge'?'TYPE=EVENT&event_delay=0.001':'task=monitor')+
      '&notify=true&local_geoapi=bilibili&remote_geoapi=ipinfo';
    const options={client,store,argument,scriptType:'cron',virtualTimers:client==='surge'};
    await ipPanel(options);
    const r=await ipPanel({...options,localIP:ip,outIP:ip,
      recentRequests:[{URL:'https://1.1.1.1/cdn-cgi/trace',policyName:'DIRECT'}],
      intercept(o,cb) {
        if(o.url.includes('bilibili')) {
          cb(null,{status:200},JSON.stringify({data:{addr:ip,country:'香港特别行政区'}}));return true;
        }
        if(o.url.includes('ipinfo.io')) {
          cb(null,{status:200},JSON.stringify({country:'HK',city:'大埔墟',org:'AS64500 Example ISP'}));return true;
        }
      }});
    assert.equal(r.notifications.length,1);
    const lines=r.notifications[0][2].split('\n').filter(line=>line.includes(ip));
    assert.equal(lines.length,2);
    for(const line of lines)assert.match(line,/大埔墟.*Example ISP/);
    assert.equal(r.requests.filter(o=>o.url==='https://ipinfo.io/'+ip+'/json').length,1);
    assert.equal(ipApiGeoRequests(r.requests).length,0);
  }
});

test('Every local geography preference requires mainland evidence before using mainland sources',async()=>{
  const localIP='203.0.113.2';
  for(const client of ['surge','stash']) for(const [code,country,province,localSource,usesLocal] of [
    ['', '中国','广东省','auto',true],['XX','中国','广东省','auto',true],['XX','中国','香港特别行政区','auto',false],
    ['', '中国','澳门特别行政区','auto',false],['', '中国','台湾省','auto',false],
    ['ZZ','','','auto',false],['HK','中国','香港特别行政区','baidu',false],
    ['CN','中国','香港特别行政区','bilibili',false],['CN','中國','澳門','ipsb',false],
    ['CN','中国','臺灣','baidu',false],['CN','新加坡','','baidu',false],
    ['HK','','','ipsb',false],['','','','baidu',false],['CN','','','baidu',true]
  ]) {
    const r=await ipPanel({client,localIP,argument:`tile=local&mode=home&local_geoapi=${localSource}`,intercept(o,cb){
      if(o.url.includes('bilibili')){cb(null,{status:200},JSON.stringify({data:{addr:localIP,country,province}}));return true;}
      if(o.url.includes('api.ip.sb/geoip/')){cb(null,{status:200},JSON.stringify({country_code:code}));return true;}
    }});
    assert.equal(r.requests.some(o=>o.url.includes('opendata.baidu')),usesLocal && localSource==='baidu');
    assert.equal(r.requests.some(o=>o.url==='https://ipinfo.io/'+localIP+'/json'),!usesLocal);
    if(province==='广东省')assert.match(r.output.content,/🇨🇳/);
  }
});

test('Stash uses preferred IPPure geography for the local IP only when the response shows that IP',async()=>{
  const localIP='203.0.113.2';
  for(const outIP of [localIP,'198.51.100.10']) {
    const r=await ipPanel({localIP,outIP,argument:'tile=summary&mode=home&remote_geoapi=ippure',
      ippureData:{ip:outIP,countryCode:'US',city:'Pure City',asOrganization:'Pure ISP'},intercept(o,cb){
        if(o.url.includes('bilibili')){cb(null,{status:200},JSON.stringify({data:{addr:localIP,country:'美国'}}));return true;}
        if(o.url.includes('api.ip.sb/geoip/')){cb(null,{status:200},'{"country_code":"US"}');return true;}
        if(o.url.includes('ipinfo.io')){cb('timeout',null,null);return true;}
      }});
    const local=r.output.content.split('\n\n').find(block=>block.startsWith('本地 IP'));
    if(outIP===localIP)assert.match(local,/Pure City[\s\S]*Pure ISP/);
    else {assert.match(local,/台北[\s\S]*Example Telecom/);assert.doesNotMatch(local,/Pure City|Pure ISP/);}
    const probes=r.requests.filter(o=>o.url==='https://my.ippure.com/v1/info');
    const direct=probes.filter(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT');
    assert.equal(probes.length-direct.length,1);
    assert.equal(direct.length,outIP===localIP?0:1);
  }
});

test('Stash standalone local geography accepts only the matching direct IPPure probe',async()=>{
  const localIP='203.0.113.2';
  for(const probeIP of [localIP,'2001:db8::9']) {
    const r=await ipPanel({localIP,argument:'tile=local&mode=home&remote_geoapi=ippure&proxy=UserProxy'+stashForm({local_geoapi:'baidu'}),intercept(o,cb){
      if(o.url.includes('bilibili')){cb(null,{status:200},JSON.stringify({data:{addr:localIP,country:'美国'}}));return true;}
      if(o.url.includes('api.ip.sb/geoip/')){cb(null,{status:200},'{"country_code":"US"}');return true;}
      if(o.url==='https://my.ippure.com/v1/info'){
        cb(null,{status:200},JSON.stringify({ip:probeIP,countryCode:'US',city:'Direct Pure City',asOrganization:'Direct Pure ISP'}));return true;
      }
      if(o.url.includes('ipinfo.io')){cb('timeout',null,null);return true;}
    }});
    if(probeIP===localIP)assert.match(r.output.content,/Direct Pure City[\s\S]*Direct Pure ISP/);
    else {assert.match(r.output.content,/台北[\s\S]*Example Telecom/);assert.doesNotMatch(r.output.content,/Direct Pure/);}
    assert.ok(r.requests.every(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT'));
    assert.equal(r.requests.filter(o=>o.url==='https://my.ippure.com/v1/info').length,1);
    assert.ok(!r.requests.some(o=>/ipify|cdn-cgi\/trace|api-ipv[46]/.test(o.url)));
  }
});

test('Simplified Chinese automatic mainland geography matches explicit bilibili on both clients',async()=>{
  for(const client of ['surge','stash']) for(const tile of client==='surge'?['summary']:['summary','local','outbound','risk']) {
    const argument=`tile=${tile}&mode=${tile==='summary'?'home':'collapsed'}&notify=false`;
    const before=await ipPanel({client,now:100000000,argument:argument+'&local_geoapi=bilibili&remote_geoapi=ipapi-zh'});
    const after=await ipPanel({client,now:100000000,argument:argument+'&lang=zh-Hans&local_geoapi=auto&remote_geoapi=auto'});
    assert.equal(JSON.stringify(after.output),JSON.stringify(before.output));
    const route=o=>JSON.stringify([o.url.replace(/\/\/[^/]+\.edns\.ip-api\.com(?=\/|$)/,'//[probe].edns.ip-api.com'),o.policy,o.headers]);
    assert.deepEqual(after.requests.map(route).sort(),before.requests.map(route).sort());
  }
});
test('IP language automatic geography preferences follow language on Surge and Stash',async()=>{
  for(const client of ['surge','stash']) for(const lang of ['zh-Hans','zh-Hant','en']) {
    const r=await ipPanel({client,argument:`tile=summary&mode=home&notify=false&lang=${lang}&local_geoapi=auto&remote_geoapi=auto`});
    assert.ok(!r.requests.some(o=>o.url.includes('opendata.baidu')));
    assert.ok(r.logs.includes('本地地区：采用 '+(lang==='en'?'ipsb':'bilibili')));
    const queries=ipApiGeoRequests(r.requests);
    assert.ok(queries.length>0);
    assert.ok(queries.every(o=>new URL(o.url).searchParams.get('lang')===(lang==='en'?'en':'zh-CN')));
    assert.ok(r.requests.some(o=>o.url.includes('ip.sb')));
    const localRequest=r.requests.find(o=>o.url.includes('bilibili'));
    assert.equal(client==='surge'?localRequest.policy:localRequest.headers['X-Stash-Selected-Proxy'],'DIRECT');
  }
});
test('IP language leaves explicitly selected geography sources and returned names unchanged',async()=>{
  for(const client of ['surge','stash']) for(const [lang,local,remote] of [
    ['en','baidu','ipapi-zh'],['zh-Hans','ipsb','ipapi'],['zh-Hant','ipsb','ipapi']]) {
    const r=await ipPanel({client,
      argument:`tile=summary&mode=home&notify=false&lang=${lang}&local_geoapi=${local}&remote_geoapi=${remote}`});
    assert.equal(r.requests.some(o=>o.url.includes('opendata.baidu')),local==='baidu');
    assert.ok(ipApiGeoRequests(r.requests).every(o=>
      new URL(o.url).searchParams.get('lang')===(remote==='ipapi-zh'?'zh-CN':'en')));
    assert.match(r.output.content,local==='baidu'?/广东省深圳市/:/Shenzhen/);
    assert.match(r.output.content,/Example/);
  }
});
test('IP language native Stash form overrides static language and automatic source preferences',async()=>{
  const r=await ipPanel({
    argument:'tile=summary&mode=home&notify=false&lang=zh-Hans&local_geoapi=baidu&remote_geoapi=ipapi-zh'+
      stashForm({lang:'en',local_geoapi:'auto',remote_geoapi:'auto'})
  });
  assert.ok(!r.requests.some(o=>o.url.includes('opendata.baidu')));
  assert.ok(ipApiGeoRequests(r.requests).every(o=>new URL(o.url).searchParams.get('lang')==='en'));
  assert.match(r.output.content,/Shenzhen/);
});
test('IP language renders English panel labels while preserving custom source geography and policy names',async()=>{
  for(const client of ['surge','stash']) {
    const r=await ipPanel({client,
      argument:'tile=summary&mode=home&notify=false&lang=en&local_geoapi=baidu&remote_geoapi=ipapi-zh'});
    for(const label of ['Local IP','Outbound IP','Location','ISP','IP risk score','IP type']) {
      assert.ok(r.output.content.includes(label+': '),label);
    }
    assert.match(r.output.content,/广东省深圳市/);
    assert.doesNotMatch(r.output.content,/IP 风控值|IP 风险系数|IP 类型|住宅 IP|机房 IP|广播 IP|原生 IP/);
    if(client==='surge') {
      assert.equal(r.output.title,'Proxy policy: Test Proxy');
      assert.match(r.output.content,/Entry IP: 192\.0\.2\.1/);
    }
  }
});
test('IP language traditional automatic geography is rendered without altering explicit source names',async()=>{
  for(const client of ['surge','stash']) {
    const run=sources=>ipPanel({client,
      argument:'tile=summary&mode=home&notify=false&lang=zh-Hant&'+sources});
    const automatic=await run('local_geoapi=auto&remote_geoapi=auto');
    assert.match(automatic.output.content,/地區：/);
    assert.match(automatic.output.content,client==='surge'?/深圳, 廣東, 中國/:/中國 廣東 深圳/);
    assert.match(automatic.output.content,/(?:臺|台)灣/);
    const explicit=await run('local_geoapi=baidu&remote_geoapi=ipapi-zh');
    assert.match(explicit.output.content,/地區：/);
    assert.match(explicit.output.content,/广东省深圳市/);
    assert.match(explicit.output.content,/台湾/);
    assert.match(automatic.output.content,/Example/);
    assert.match(explicit.output.content,/Example/);
  }
});
test('IP language never translates user policy names or provider organization names',async()=>{
  const policy='住宅 IP · 香港',organization='广播 IP Telecom';
  for(const lang of ['zh-Hans','zh-Hant','en']) {
    const r=await ipPanel({client:'surge',argument:`lang=${lang}&notify=false`,
      recentRequests:[{URL:'https://1.1.1.1/cdn-cgi/trace',policyName:policy,remoteAddress:'192.0.2.1:443 (Proxy)'}],
      intercept(o,cb){
        if(o.url.includes('ipinfo')) {
          cb(null,{status:200},JSON.stringify({country:'SG',city:'Singapore',org:'AS64500 '+organization}));return true;
        }
      }});
    assert.ok(r.output.title.endsWith(policy));
    assert.ok(r.output.content.includes(organization));
  }
});
test('IP language does not rewrite risk and type caches or change their identity and Taiwan flag settings',async()=>{
  const now=100000000,ip='198.51.100.10';
  const cached={riskScoreCache:JSON.stringify({ip,score:12,source:'ProxyCheck',api:'',hasKey:false,ts:now/1000-60}),
    ipTypeCache:JSON.stringify({version:2,ip,ipType:'机房 IP',ipSrc:'广播 IP',ts:now/1000-60})};
  const store=new Map(Object.entries(cached));
  for(const lang of ['zh-Hans','zh-Hant','en']) {
    const r=await ipPanel({client:'surge',store,now,
      argument:`lang=${lang}&local_geoapi=baidu&remote_geoapi=ipapi-zh&tw_flag=tw&notify=false`});
    for(const [key,value] of Object.entries(cached))assert.equal(store.get(key),value);
    assert.ok(!r.requests.some(o=>/ippure|proxycheck|scamalytics|ipqualityscore/.test(o.url)));
    assert.match(r.output.title,/Test Proxy$/);
    assert.match(r.output.content,/12%/);assert.match(r.output.content,/ProxyCheck/);
    assert.match(r.output.content,/🇹🇼/);
    assert.equal(r.output['icon-color'],'#0D6E3D');
  }
});
test('IP language changes alone never reset notification baselines or create network-change alerts',async()=>{
  const stashStore=new Map();
  const first=await ipPanel({store:stashStore,scriptType:'cron',argument:'task=monitor&notify=true&lang=zh-Hans'});
  assert.equal(first.notifications.length,0);
  const stashKey=[...stashStore.keys()].find(k=>k.includes('monitor.v2'));
  const stashBaseline=stashStore.get(stashKey);
  for(const lang of ['zh-Hant','en']) {
    const r=await ipPanel({store:stashStore,scriptType:'cron',argument:`task=monitor&notify=true&lang=${lang}`});
    assert.equal(r.notifications.length,0);assert.equal(stashStore.get(stashKey),stashBaseline);
  }
  const surgeStore=new Map(),argument='TYPE=EVENT&event_delay=0.001&notify=true';
  await ipPanel({client:'surge',store:surgeStore,virtualTimers:true,argument:argument+'&lang=zh-Hans'});
  const surgeBaseline=surgeStore.get('lastNetworkInfoEvent');
  assert.equal(JSON.parse(surgeBaseline).complete,true);
  for(const lang of ['zh-Hant','en']) {
    const r=await ipPanel({client:'surge',store:surgeStore,virtualTimers:true,argument:argument+'&lang='+lang});
    assert.equal(r.notifications.length,0);assert.equal(surgeStore.get('lastNetworkInfoEvent'),surgeBaseline);
  }
});
test('IP language real network changes use English and traditional notification labels',async()=>{
  for(const client of ['surge','stash']) for(const [lang,title,risk,type,level] of [
    ['en','🔄 Network changed','Risk: ','Type: ','Very clean'],
    ['zh-Hant','🔄 網路已切換','風險：','類型：','極度純淨']]) {
    const store=new Map(),argument=(client==='surge'?'TYPE=EVENT&event_delay=0.001':'task=monitor')+
      '&notify=true&lang='+lang;
    const run=options=>ipPanel({client,store,argument,scriptType:'cron',virtualTimers:client==='surge',...options});
    await run({outIP:'198.51.100.10'});
    const changed=await run({outIP:'198.51.100.11'});
    assert.equal(changed.notifications.length,1);
    const [heading,subtitle,body]=changed.notifications[0];
    assert.equal(heading,title+(client==='surge'?' | Test Proxy':''));
    assert.match(subtitle,/198\.51\.100\.11/);
    const firstLine=body.split('\n')[0];
    const label=client==='surge'?risk:(lang==='en'?'IP risk score: ':'IP 風險係數：');
    assert.ok(firstLine.startsWith('🅟 '+label));
    assert.ok(firstLine.includes(' | '+type));
    assert.ok(firstLine.includes(level));
    assert.match(firstLine,/12%/);
    if(lang==='en')assert.match(firstLine,/Residential.*Native/);
  }
});
test('IP language unknown risk and type notification labels stay localized after a real IP change',async()=>{
  for(const client of ['surge','stash']) for(const [lang,title,risk,type,unknown] of [
    ['en','🔄 Network changed','Risk: ','Type: ','Unknown (check failed)'],
    ['zh-Hant','🔄 網路已切換','風險：','類型：','未知（檢測失敗）']]) {
    const store=new Map(),argument=(client==='surge'?'TYPE=EVENT&event_delay=0.001':'task=monitor')+
      '&notify=true&lang='+lang;
    const run=options=>ipPanel({client,store,argument,scriptType:'cron',virtualTimers:client==='surge',...options});
    await run({outIP:'198.51.100.10'});
    const changed=await run({outIP:'198.51.100.11',riskFailure:true,intercept(o,cb){
      if(o.url.includes('ippure')) {cb(null,{status:503},'');return true;}
    }});
    assert.equal(changed.notifications.length,1);
    const [heading,,body]=changed.notifications[0];
    assert.equal(heading,title+(client==='surge'?' | Test Proxy':''));
    const firstLine=body.split('\n')[0];
    const label=client==='surge'?risk:(lang==='en'?'IP risk score: ':'IP 風險係數：');
    assert.ok(firstLine.startsWith('🅟 '+label+unknown));
    assert.ok(firstLine.includes(' | '+type));
    assert.doesNotMatch(firstLine,/\d+%/);
    if(client==='stash') {
      assert.ok(firstLine.includes(lang==='en'?'Unknown type':'類型未知'));
      assert.ok(firstLine.includes(lang==='en'?'Unknown origin':'來源未知'));
    } else assert.ok(firstLine.endsWith(lang==='en'?'Unknown · Unknown':'未知 · 未知'));
  }
});

test('Both mainland selectors try the preferred source then every remaining source once',async()=>{
  const orders={baidu:['baidu','bilibili','ipsb'],bilibili:['bilibili','baidu','ipsb'],ipsb:['ipsb','bilibili','baidu']};
  for(const client of ['surge','stash']) for(const [preferred,order] of Object.entries(orders)) {
    for(let success=0;success<order.length;success++) {
      const working=new Set(order.slice(success));
      const r=await ipPanel({client,argument:`tile=local&mode=home&local_geoapi=${preferred}`,intercept(o,cb){
        if(o.url.includes('bilibili')) {
          cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2',...(working.has('bilibili')?
            {country:'中国',city:'Bili City',isp:'Bili ISP'}:{})}}));return true;
        }
        if(o.url.includes('opendata.baidu')) {
          cb(null,{status:200},JSON.stringify({data:[{location:working.has('baidu')?'BaiduCity BaiduISP':'   '}]}));return true;
        }
        if(o.url.includes('api.ip.sb/geoip/203.0.113.2')) {
          cb(null,{status:200},JSON.stringify(working.has('ipsb')?
            {country_code:'CN',country:'China',city:'Sb City',organization:'Sb ISP'}:{}));return true;
        }
      }});
      if(!working.has('bilibili') && !working.has('ipsb')) {
        // Baidu alone cannot establish mainland eligibility.
        assert.ok(!r.requests.some(o=>o.url.includes('opendata.baidu')));
        assert.ok(r.requests.some(o=>o.url==='https://ipinfo.io/203.0.113.2/json'));
        continue;
      }
      assert.deepEqual(r.logs.filter(line=>line.startsWith('本地地区：尝试 ')).map(line=>line.split(' ').at(-1)),order.slice(0,success+1));
      const expected={baidu:/BaiduCity[\s\S]*BaiduISP/,bilibili:/Bili City[\s\S]*Bili ISP/,ipsb:/Sb City[\s\S]*Sb ISP/};
      assert.match(r.output.content,expected[order[success]]);
      assert.equal(r.requests.filter(o=>o.url.includes('bilibili')).length,1);
      assert.equal(r.requests.filter(o=>o.url.includes('api.ip.sb/geoip/203.0.113.2')).length,1);
      if(client==='stash')assert.ok(r.requests.every(o=>o.headers['X-Stash-Selected-Proxy']==='DIRECT'));
    }
  }
});

test('Exit selectors try the preferred source then the supported remaining stages without repeated requests',async()=>{
  const orders={
    'ipapi-zh':['ipapi-zh','ipapi','ipinfo','maxmind'],
    ipapi:['ipapi','ipapi-zh','ipinfo','maxmind'],
    ipinfo:['ipinfo','ipapi-zh','ipapi','maxmind'],
    maxmind:['maxmind','ipapi-zh','ipapi','ipinfo'],
    'maxmind-zh':['maxmind-zh','ipapi-zh','ipapi','ipinfo']
  };
  for(const client of ['surge','stash']) for(const [preferred,configuredOrder] of Object.entries(orders)) {
    if(client==='stash'&&preferred.startsWith('maxmind'))continue;
    const order=client==='stash'?configuredOrder.filter(source=>!source.startsWith('maxmind')):configuredOrder;
    for(let success=0;success<order.length;success++) {
      const working=new Set(order.slice(success));
      const r=await ipPanel({client,argument:`tile=outbound&mode=home&remote_geoapi=${preferred}&maxmind_key=123%3Afixture-key`,
        intercept(o,cb){
          if(!o.url.includes('198.51.100.10'))return false;
          const source=o.url.includes('ip-api.com/json/')?(o.url.includes('lang=zh-CN')?'ipapi-zh':'ipapi'):
            o.url.includes('ipinfo')?'ipinfo':o.url.includes('geolite.info')?(preferred==='maxmind-zh'?'maxmind-zh':'maxmind'):null;
          if(!source)return false;
          assert.ok(!o.policy && !o.headers?.['X-Stash-Selected-Proxy']);
          if(source.startsWith('maxmind')) assert.equal(o.headers.Authorization,'Basic MTIzOmZpeHR1cmUta2V5');
          if(!working.has(source)) {cb(null,{status:200},JSON.stringify({status:'success'}));return true;}
          const data=source==='ipinfo'?{country:'US',city:'Info City',org:'AS1 Info ISP'}:
            source.startsWith('maxmind')?{country:{iso_code:'US',names:{en:'US'}},city:{names:{en:'Maxmind City','zh-CN':'Maxmind中文'}}}:
            {status:'success',countryCode:'US',country:'US',city:source==='ipapi-zh'?'Chinese City':'English City',isp:'Geo ISP'};
          cb(null,{status:200},JSON.stringify(data));return true;
        }});
      assert.deepEqual(r.logs.filter(line=>line.startsWith('出口地区：尝试 ')).map(line=>line.split(' ').at(-1)),order.slice(0,success+1));
      const expected={'ipapi-zh':/Chinese City/,ipapi:/English City/,ipinfo:/Info City/,maxmind:/Maxmind City/,'maxmind-zh':/Maxmind中文/};
      const content=r.output.content.split('出口 IP')[1];
      assert.match(client==='surge'?content:r.output.content,expected[order[success]]);
      assert.equal(r.requests.filter(o=>o.url.includes('ipinfo.io/198.51.100.10/')).length,1);
      assert.ok(r.requests.filter(o=>o.url.includes('geolite.info')&&o.url.includes('198.51.100.10')).length<=1);
      assert.doesNotMatch(r.logs.join('\n'),/fixture-key|MTIzOmZpeHR1cmUta2V5/);
    }
  }
});

test('Geography deadlines advance the exit chain and ignore late responses in both clients',async()=>{
  for(const client of ['surge','stash']) {
    const r=await ipPanel({client,virtualTimers:true,argument:'tile=outbound&mode=home&maxmind_key=123%3Atest',
      ippureData:{ip:'198.51.100.10',countryCode:'US',city:'Probe City',fraudScore:12},intercept(o,cb,{schedule}){
      if(!o.url.includes('198.51.100.10'))return false;
      if(o.url.includes('ip-api.com/json/')) {
        if(o.url.includes('lang=zh-CN')) {
          schedule(()=>cb(null,{status:200},JSON.stringify({status:'success',countryCode:'JP',city:'Late City'})),3000);
        }
        return true;
      }
      if(o.url.includes('ipinfo'))return true;
      if(o.url.includes('geolite.info')) {cb(null,{status:200},JSON.stringify({country:{iso_code:'US',names:{en:'US'}},city:{names:{en:'Final City'}}}));return true;}
    }});
    // Surge 的 ipinfo 只等 2.5 秒，轮到它时已放弃；Stash 仍等满 5 秒。
    assert.equal(r.elapsed,client==='surge'?4000:5000);assert.match(r.output.content,client==='surge'?/Final City/:/Probe City/);
    assert.doesNotMatch(r.output.content,/Late City|API 请求超时/);
    assert.deepEqual(r.logs.filter(line=>line.startsWith('出口地区：尝试 ')).map(line=>line.split(' ').at(-1)),client==='surge'?['ipapi-zh','ipapi','ipinfo','maxmind']:['ipapi-zh','ipapi','ipinfo']);
  }
});

test('Missing MaxMind credentials skip that stage and all failed exit sources retain only current probe geography',async()=>{
  for(const client of ['surge','stash']) for(const preferred of ['ipapi-zh','maxmind','maxmind-zh']) {
    const r=await ipPanel({client,argument:`tile=outbound&mode=home&remote_geoapi=${preferred}`,
      ippureData:{ip:'198.51.100.10',countryCode:'SG',country:'SG'},intercept(o,cb){
        if(/ip-api.com\/json\/|ipinfo/.test(o.url)){cb('timeout',null,null);return true;}
      }});
    assert.ok(!r.requests.some(o=>o.url.includes('geolite.info')));
    if(client==='surge')assert.match(r.logs.join('\n'),/跳过 maxmind/);
    assert.deepEqual(r.logs.filter(line=>line.startsWith('出口地区：尝试 ')).map(line=>line.split(' ').at(-1)),['ipapi-zh','ipapi','ipinfo']);
    assert.match(client==='surge'?r.output.content.split('出口 IP')[1]:r.output.content,/🇸🇬/);
  }
});

test('Surge retains all four scoring preferences and their fallback order',async()=>{
  const orders={ipqs:['ipqs','proxycheck','ippure','scamalytics'],proxycheck:['proxycheck','ipqs','ippure','scamalytics'],
    ippure:['ippure','ipqs','proxycheck','scamalytics'],scamalytics:['scamalytics','ipqs','proxycheck','ippure']};
  for(const [preferred,order] of Object.entries(orders)) {
    for(let success=0;success<order.length;success++) {
      const working=new Set(order.slice(success)), scores={ipqs:22,proxycheck:33,ippure:44,scamalytics:55};
      const r=await ipPanel({client:'surge',argument:`tile=risk&mode=home&risk_api=${preferred}&ipqs_key=fixture-key`,
        ippureData:{ip:'198.51.100.10',isResidential:true,fraudScore:working.has('ippure')?44:null},intercept(o,cb){
          const source=o.url.includes('ipqualityscore')?'ipqs':o.url.includes('proxycheck')?'proxycheck':o.url.includes('scamalytics')?'scamalytics':null;
          if(!source)return false;
          assert.ok(o.url.includes('198.51.100.10'));
          if(!working.has(source)){cb('timeout',null,null);return true;}
          cb(null,{status:200},source==='scamalytics'?'<div class="score">Fraud Score: 55</div>':
            JSON.stringify(source==='ipqs'?{success:true,fraud_score:22}:{'198.51.100.10':{risk:33}}));return true;
        }});
      const selected=order[success], label={ipqs:'IPQS',proxycheck:'ProxyCheck',ippure:'IPPure',scamalytics:'Scamalytics'}[selected];
      assert.ok(r.output.content.includes(scores[selected]+'%'),r.output.content);
      assert.ok(r.output.content.includes('('+label+')'),r.output.content);
      assert.equal(r.requests.filter(o=>o.url==='https://my.ippure.com/v1/info').length,1);
      assert.doesNotMatch(r.logs.join('\n'),/fixture-key/);
    }
  }
});

test('Stash defaults to Chinese ip-api geography even when IPPure returns a complete English location',async()=>{
  for(const argument of ['tile=summary&mode=home','tile=outbound&mode=collapsed']) {
    const r=await ipPanel({argument,ippureData:{ip:'218.102.158.45',countryCode:'HK',country:'HK',
      city:'Hong Kong',asOrganization:'HKT Limited',fraudScore:42,isResidential:true,isBroadcast:false},
      intercept(o,cb){
        if(o.url.includes('ip-api.com/json/')) {
          assert.ok(o.url.includes('/218.102.158.45?'));
          assert.ok(o.url.includes('lang=zh-CN'));
          cb(null,{status:200},JSON.stringify({status:'success',countryCode:'HK',country:'香港',city:'香港'}));
          return true;
        }
      }});
    assert.match(r.output.content,/🇭🇰 香港/);
    assert.doesNotMatch(r.output.content,/Hong Kong/);
    assert.equal(r.requests.filter(o=>o.url.includes('ip-api.com/json/')).length,1);
    if(argument.includes('summary'))assert.equal(r.output.backgroundColor,'#FFC107');
  }
});

test('Stash never calls credential-only providers even when legacy arguments include credentials',async()=>{
  for(const source of ['maxmind','maxmind-zh']) {
    const r=await ipPanel({argument:`tile=summary&risk_api=ipqs&remote_geoapi=${source}&ipqs_key=secret-one&maxmind_key=123%3Asecret-two`,
      ippureData:{ip:'198.51.100.10',countryCode:'US'},intercept(o,cb){
        assert.ok(!/ipqualityscore|geolite.info/.test(o.url));
        if(o.url.includes('ip-api.com/json/')){cb('timeout',null,null);return true;}
      }});
    assert.equal(r.output.content.split('\n')[0],'IP 风险系数：暂无有效评分');
    assert.match(r.output.content,/地区：🇸🇬 Singapore, SG/);
    assert.doesNotMatch(r.logs.join('\n'),/secret-one|secret-two/);
  }
});

test('Stash explicit remote geography replaces complete IPPure location and shares ipinfo requests',async()=>{
  for(const source of ['ipinfo','ipapi','ipapi-zh']) {
    const r=await ipPanel({argument:`tile=outbound&remote_geoapi=${source}&maxmind_key=123%3Atest`,
      ippureData:{ip:'198.51.100.10',countryCode:'US',city:'Pure City',asOrganization:'Pure ISP'},intercept(o,cb){
        if(o.url.includes('geolite.info')){assert.equal(o.headers.Authorization,'Basic MTIzOnRlc3Q=');cb(null,{status:200},JSON.stringify({country:{iso_code:'JP',names:{en:'Japan','zh-CN':'日本'}},city:{names:{en:'Tokyo','zh-CN':'东京'}}}));return true;}
      }});
    assert.doesNotMatch(r.output.content,/Pure City/);
    assert.match(r.output.content,source==='ipinfo'?/Singapore/:source==='maxmind'?/Tokyo/:source==='maxmind-zh'?/东京/:/台北/);
    assert.equal(r.requests.filter(o=>o.url.includes('ipinfo')).length,1);
    assert.ok(r.requests.filter(o=>/ipinfo|geolite|ip-api/.test(o.url)).every(o=>o.url.includes('198.51.100.10')));
    if(source==='ipapi'||source==='ipapi-zh')assert.ok(r.requests.some(o=>o.url.includes(source==='ipapi'?'lang=en':'lang=zh-CN')));
  }
  const fallback=await ipPanel({argument:'remote_geoapi=maxmind'});
  assert.match(fallback.output.content,/台北/);assert.ok(!fallback.requests.some(o=>o.url.includes('geolite')));
});

function ipInfoWithHostname(hostname) {
  return (o,cb)=>{
    if(!o.url.includes('ipinfo.io'))return;
    cb(null,{status:200},JSON.stringify({country:'SG',city:'Singapore',hostname,org:'AS1 Example'}));
    return true;
  };
}

function assertRDNS(content,expected) {
  const lines=content.split('\n').filter(line=>line.startsWith('rDNS'));
  assert.deepEqual(lines,expected?['rDNS：'+expected]:[]);
}

test('Surge rDNS panel and logs respect the effective mask after a manual refresh',async()=>{
  const hostname='n1985110010.pool.netvigator.com';
  const opts={client:'surge',argument:'mask_ip=0',store:new Map(),intercept:ipInfoWithHostname(hostname)};
  const initial=await ipPanel({...opts,now:100000000});
  assertRDNS(initial.output.content,hostname);
  const masked=await ipPanel({...opts,now:100001000});
  assertRDNS(masked.output.content,'*.netvigator.com');
  assert.ok(masked.logs.some(line=>line.includes('反向 DNS: *.netvigator.com')));
  assert.equal(masked.logs.join('\n').includes(hostname),false);
});

test('Stash summary displays measured resolver and rDNS while masking addresses and preserving route context',async()=>{
  const hostname='n1985110010.pool.netvigator.com';
  for(const mask of [0,1,2]) {
    const r=await ipPanel({argument:`tile=summary&mask_ip=${mask}&proxy=Test%20Proxy`,intercept:ipInfoWithHostname(hostname)});
    assert.match(r.output.content,/DNS 地区：China - Example DNS/);
    assert.match(r.output.content,/指定策略：Test Proxy/);assert.doesNotMatch(r.output.content,/泄露|入口 IP|流量统计/);
    assertRDNS(r.output.content,[hostname,'*.netvigator.com',null][mask]);
    if(mask)assert.doesNotMatch(r.output.content,/203\.0\.113\.53|n1985110010/);
    assert.equal(r.requests.find(o=>o.url.includes('edns')).headers['X-Stash-Selected-Proxy'],'Test%20Proxy');
  }
  const collapsed=await ipPanel({argument:'mode=collapsed&proxy=Ignored'});
  assert.ok(collapsed.requests.every(o=>!o.headers['X-Stash-Selected-Proxy']));
});

test('Stash outbound home rDNS keeps operator suffixes and omits unsafe or fully hidden values',async()=>{
  for(const [hostname,mask,visible] of [
    ['client.pool.isp.co.uk.',1,'*.isp.co.uk'],['client.isp.com.hk',1,'*.isp.com.hk'],
    ['198.51.100.10',1,null],['2001:db8::2',1,null],['10.100.51.198.in-addr.arpa',1,null],
    ['0.a.ip6.arpa',1,null],['localhost',1,null],['bad..isp.com',1,null],
    ['host-198-51-100-10.example',1,null],['pool.host-198-51-100-10.example',1,null],
    ['client.isp.com.hk',2,null]
  ]) {
    const r=await ipPanel({argument:`tile=outbound&mode=home&mask_ip=${mask}`,intercept:ipInfoWithHostname(hostname)});
    assertRDNS(r.output.content,visible);
  }
});

test('Stash summary, standalone cards and notifications share the Surge geography and organization priorities',async()=>{
  for(const entry of ['summary','home','collapsed','notify']) {
    for(const [geoWorks,orgState,region,organization] of [
      [true,'ok','Geo City','Info ISP'],[true,'empty','Geo City','Geo ISP'],
      [true,'failed','Geo City','Geo ISP'],[false,'ok','Info City','Info ISP'],
      [false,'failed','Probe City','Probe ISP']
    ]) {
      const store=new Map();
      const argument=entry==='notify'?'task=monitor&notify=true':
        entry==='summary'?'tile=summary&mode=home':`tile=outbound&mode=${entry}`;
      const scriptType=entry==='notify'?'cron':'tile';
      if(entry==='notify')await ipPanel({store,argument,scriptType,outIP:'198.51.100.9'});
      const r=await ipPanel({store,argument,scriptType,
        ippureData:{ip:'198.51.100.10',countryCode:'US',country:'US',city:'Probe City',
          asOrganization:'Probe ISP',fraudScore:42,isResidential:true,isBroadcast:false},
        intercept(o,cb){
          if(o.url.includes('ip-api.com/json/')) {
            cb(geoWorks?null:'timeout',{status:200},JSON.stringify({status:'success',countryCode:'US',country:'US',city:'Geo City',isp:'Geo ISP'}));return true;
          }
          if(o.url.includes('ipinfo')) {
            cb(orgState==='failed'?'timeout':null,{status:200},JSON.stringify({country:'CA',city:'Info City',org:orgState==='empty'?'':'AS64500 Info ISP'}));return true;
          }
        }});
      const content=entry==='notify'?r.notifications[0]?.[2]:r.output.content;
      assert.ok(content?.includes(region),`${entry}/${geoWorks}/${orgState}: ${content}`);
      assert.ok(content.includes(organization));if(geoWorks)assert.doesNotMatch(content,/Info City/);
      assert.equal(r.requests.filter(o=>o.url.includes('ipinfo')).length,1);
      if(entry==='summary')assert.equal(r.output.backgroundColor,'#FFC107');
    }
  }
});

const stashForm = values => '&stash_options=' + JSON.stringify(values);

test('Clients without override parameter expansion retain static panel arguments', async()=>{
  const ip=await ipPanel({argument:'tile=summary&mode=home&mask_ip=2&notify=false&stash_options={"mask_ip":${args.mask_ip|json},"stash_api":${args.stash_api|json}}'});
  assert.doesNotMatch(ip.output.content,/198\.51\.100\./);
  assert.ok(ip.output.backgroundColor);
  assert.equal(ip.notifications.length,0);
  assert.ok(ip.requests.every(o=>!o.url.includes('127.0.0.1')));
  const media=await tile('netflix',{body:'<title>Watch Example | Netflix</title>'},
    {argument:'nfprice=false&stash_options={"nfprice":${args.nfprice|json}}'});
  assert.equal(media.output.content,'OK');
  assert.ok(media.requests.every(o=>!o.url.includes('latest.json')));
});

test('Media monitor only runs from an enabled Stash cron; collapsed tiles keep node context', async()=>{
  for(const options of [
    {scriptMeta:{type:'cron'},argument:'notify=false'},
    {scriptMeta:{type:'cron'},argument:'notify=true'+stashForm({notify:false})},
    {scriptMeta:{type:'tile'},argument:'notify=true'},
  ]) {
    const store=new Map();
    const r=await tile('monitor',{throw:Error('disabled monitor must not request')},{store,...options});
    assert.deepEqual(JSON.parse(JSON.stringify(r.output)),{});
    assert.equal(r.requests.length,0);assert.equal(r.notifications.length,0);assert.equal(store.size,0);
  }
  const store=new Map();
  const r=await tile('spotify',{body:spotifyConfig('SG')},{store,
    argument:'proxy=Wrong'+stashForm({notify:true,service:'monitor',mode:'home'})});
  assert.equal(r.output.content,'SG');assert.equal(r.notifications.length,0);
  assert.ok(![...store.keys()].some(k=>k.includes('notify')));
  assert.ok(r.requests.every(o=>!o.headers['X-Stash-Selected-Proxy'] && !o.policy));
});

test('Media notification form enables combined change checks with an isolated baseline and no price fetch', async()=>{
  const store=new Map();
  const argument='mode=home&notify=false&nfprice=true&proxy=Wrong'+stashForm({notify:true});
  const run=response=>tile('monitor',o=>o.url.includes('spotify')?response:{status:503,body:''},
    {store,argument,scriptMeta:{type:'cron'}});
  const first=await run({body:spotifyConfig('SG')});
  assert.equal(first.notifications.length,0);
  assert.ok(first.requests.length>=11);
  assert.ok(first.requests.every(o=>!o.url.includes('latest.json')&&!o.url.includes('viu.com')));
  assert.ok(first.requests.every(o=>!o.headers['X-Stash-Selected-Proxy']&&!o.policy));
  const key=[...store.keys()].find(k=>k.startsWith('stash_media_check_notify_v1:'));
  assert.equal(key,'stash_media_check_notify_v1:["monitor","routing"]:monitor');
  assert.equal(JSON.parse(store.get(key)).Spotify,'1:SG');
  // 手动首页和节点检测均不改写定时任务的基线。
  await tile('spotify',{body:spotifyConfig('JP')},{store,argument:'mode=home&notify=true'});
  assert.equal(JSON.parse(store.get(key)).Spotify,'1:SG');
  const unknown=await run({error:'Timeout'});
  assert.equal(unknown.notifications.length,0);
  assert.equal(JSON.parse(store.get(key)).Spotify,'1:SG');
  const changed=await run({body:spotifyConfig('HK')});
  assert.equal(changed.notifications.length,1);
  assert.equal(changed.notifications[0][0],'🎬 解锁状态变化');
  assert.match(changed.notifications[0][2],/Spotify 区域变化 SG → HK/);
  assert.equal((await run({body:spotifyConfig('HK')})).notifications.length,0);
});
const stashAPIDefaults = {stash_api:true, stash_api_url:'http://127.0.0.1:9090', stash_api_secret:'local-secret'};
const localAPI = url => url.startsWith('http://127.0.0.1:9090/');

test('Stash native form changes display settings without changing task or adding notification side effects',async()=>{
  const argument='tile=summary&mode=home&notify=false'+stashForm({mask_ip:'2',notify:true,task:'monitor',tile:'risk'});
  const r=await ipPanel({argument});
  assert.equal(r.output.title,'IP 信息卡');
  assert.ok(!r.output.content.includes('198.51.100.10'));
  assert.ok(!r.output.content.includes('203.0.113.2'));
  assert.equal(r.notifications.length,0);
  assert.equal(r.requests.some(o=>localAPI(o.url)),false);
  const legacy=await ipPanel({argument:'tile=local&mask_ip=0&stash_options={"mask_ip":${args.mask_ip|json}}'});
  assert.ok(legacy.output.content.includes('203.0.113.2'));
});

test('Optional Stash control API separates route predictions from measured IP and keeps risk colour',async()=>{
  const secret='key&mask_ip=0="quoted"+value';
  const baseline=await ipPanel({argument:'tile=summary&mode=home'});
  const r=await ipPanel({argument:'tile=summary&mode=home'+stashForm({...stashAPIDefaults,stash_api_secret:secret}),intercept(o,cb){
    if(!localAPI(o.url))return;
    assert.equal(o.headers.Authorization,'Bearer '+secret);
    assert.equal(o.headers['X-Stash-Selected-Proxy'],'DIRECT');
    assert.equal(o['auto-cookie'],false);assert.equal(o['auto-redirect'],false);
    assert.ok(Number.isInteger(o.timeout)&&o.timeout>0&&o.timeout<=2);
    const pathname=new URL(o.url).pathname;
    cb(null,{status:200},JSON.stringify(pathname==='/connections'?{uploadTotal:1024,downloadTotal:2048}:
      pathname==='/rules/match'?{outbound:'HK Node',chain:['Proxy','HK Node']}:{server:'192.0.2.100'}));
    return true;
  }});
  assert.match(r.output.content,/规则预测（my\.ippure\.com）：HK Node/);
  assert.match(r.output.content,/代理链：Proxy → HK Node/);
  assert.match(r.output.content,/代理服务器 IP：192\.0\.2\.100/);
  assert.match(r.output.content,/本机累计流量：↑ 1 KB  ↓ 2 KB/);
  assert.ok(r.output.content.includes('198.51.100.10'));
  assert.equal(r.output.backgroundColor,baseline.output.backgroundColor);
  assert.equal(r.requests.filter(o=>localAPI(o.url)).length,3);
  assert.ok(!JSON.stringify([r.output,r.logs,[...r.store]]).includes(secret));
});

test('Stash API credentials never leave loopback, never run in collapsed node tests or Surge',async()=>{
  const variants=[
    {argument:'tile=summary', options:{stash_api:false}},
    {argument:'tile=summary', options:{stash_api_secret:''}},
    {argument:'tile=outbound&mode=collapsed', options:{}},
    {argument:'', client:'surge', options:{}},
    ...['https://example.invalid','http://127.0.0.1:9090@evil.invalid',
      'http://127.0.0.1.evil.invalid:9090','http://127.0.0.1:65536',
      'http://127.0.0.1:9090/path'].map(stash_api_url=>({argument:'tile=summary',options:{stash_api_url}})),
    {argument:'tile=summary',options:{stash_api_secret:'one\r\nInjected: value'}}
  ];
  for(const {argument,options,client} of variants){
    const r=await ipPanel({argument:argument+stashForm({...stashAPIDefaults,...options}),client});
    assert.ok(r.requests.every(o=>!o.headers.Authorization));
    assert.ok(!JSON.stringify(r.logs).includes('local-secret'));
  }
});

test('Stash control API errors and unrecognized fields leave normal results intact',async()=>{
  for(const response of [
    {status:401,body:{message:'private-error'}},
    {status:302,headers:{Location:'https://example.invalid'},body:''},
    {status:200,body:{outbound:'Unknown',chain:[],uploadTotal:-1,downloadTotal:'2048'}},
    {status:200,body:{metadata:{destinationIP:'192.0.2.99'}}},
    {status:200,body:'not JSON'}
  ]){
    const r=await ipPanel({argument:'tile=summary'+stashForm(stashAPIDefaults),intercept(o,cb){
      if(!localAPI(o.url))return;
      cb(null,{status:response.status,headers:response.headers},typeof response.body==='string'?response.body:JSON.stringify(response.body));return true;
    }});
    assert.ok(r.output.content.includes('198.51.100.10'));
    assert.doesNotMatch(r.output.content,/规则预测|代理服务器 IP|本机累计流量/);
    assert.ok(!r.logs.join('\n').includes('private-error'));
  }
});

test('Stash API prediction follows the successful outbound probe and never substitutes a destination IP',async()=>{
  const r=await ipPanel({argument:'tile=summary&mask_ip=2'+stashForm(stashAPIDefaults),intercept(o,cb){
    if(o.url.includes('ippure')){cb('unavailable');return true;}
    if(!localAPI(o.url))return;
    const url=new URL(o.url);
    if(url.pathname==='/rules/match')assert.equal(url.searchParams.get('target'),'api.ipify.org');
    cb(null,{status:200},JSON.stringify(url.pathname==='/rules/match'?
      {outbound:'192.0.2.44',chain:['192.0.2.44']}:
      {server:'node.example.invalid',metadata:{destinationIP:'192.0.2.88'}}));
    return true;
  }});
  assert.match(r.output.content,/规则预测（api\.ipify\.org）/);
  assert.doesNotMatch(r.output.content,/192\.0\.2|代理服务器 IP/);
});

test('Stash optional API has a shared 1.5 second deadline and skips rule prediction for an explicit policy',async()=>{
  const r=await ipPanel({virtualTimers:true,argument:'tile=summary'+stashForm(stashAPIDefaults),intercept(o){
    if(localAPI(o.url))return true;
  }});
  assert.ok(r.elapsed<=1500);
  assert.ok(r.output.content.includes('198.51.100.10'));
  const forced=await ipPanel({argument:'tile=summary&proxy=Chosen'+stashForm(stashAPIDefaults),intercept(o,cb){
    if(!localAPI(o.url))return;
    assert.equal(new URL(o.url).pathname,'/connections');
    cb(null,{status:200},'{"uploadTotal":0,"downloadTotal":0}');return true;
  }});
  assert.match(forced.output.content,/指定策略：Chosen/);
  assert.doesNotMatch(forced.output.content,/规则预测/);
});

test('Stash notification keeps first-line IPs and risk/outbound/entry/local order with optional API',async()=>{
  const store=new Map(), argument='task=monitor&notify=true'+stashForm(stashAPIDefaults);
  const first=await ipPanel({argument,store,scriptType:'cron'});
  assert.equal(first.requests.some(o=>localAPI(o.url)),false);
  const r=await ipPanel({argument,store,scriptType:'cron',outIP:'198.51.100.11',intercept(o,cb){
    if(!localAPI(o.url))return;
    cb(null,{status:200},JSON.stringify(o.url.includes('/rules/match')?{outbound:'Node'}:{server:'192.0.2.77'}));return true;
  }});
  const [title,subtitle,body]=r.notifications[0];
  assert.equal(title,'🔄 网络已切换');
  assert.match(subtitle,/Ⓓ 203\.0\.113\.2 🅟 198\.51\.100\.11/);
  assert.ok(body.indexOf('🅟 风控')<body.indexOf('🅟 198.51.100.11'));
  assert.ok(body.indexOf('🅟 198.51.100.11')<body.indexOf('Ⓔ 192.0.2.77'));
  assert.ok(body.indexOf('Ⓔ 192.0.2.77')<body.indexOf('Ⓓ 203.0.113.2'));
  assert.match(body,/规则预测.*Node/);
});

test('Netflix Stash form overrides a static price default, while Surge ignores Stash form JSON',async()=>{
  const response={body:'"countryCode":"HK"'};
  const r=await tile('netflix',response,{argument:'nfprice=true'+stashForm({nfprice:false})});
  assert.equal(r.requests.length,1);
  const s=await tile('netflix',response,{client:'surge',argument:'nfprice=false'+stashForm({nfprice:true})});
  assert.ok(s.requests.every(o=>!o.url.includes('netflix-prices')));
});

const failedSurgeGeoSources = (o,cb) => {
  if(o.url.includes('bilibili')) {
    cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2'}}));return true;
  }
  if(o.url.includes('cdn-cgi/trace') && !o.url.includes('2606:4700')) {
    cb(null,{status:200},'ip=198.51.100.10\n');return true;
  }
  if(/opendata|ip-api\.com\/json\/|ipinfo\.io|api\.ip\.sb\/geoip\//.test(o.url)) {
    cb(null,{status:503},'');return true;
  }
};

test('Surge local GeoIP remains unused when current country and organization sources succeed',async()=>{
  const r=await ipPanel({client:'surge'});
  assert.equal(r.apiCalls.some(p=>p.startsWith('/v1/geoip?')),false);
  assert.match(r.output.content,/本地 IP：203\.0\.113\.2\n地区：🇨🇳 深圳, 广东, 中国\n运营商：中国电信/);
  assert.match(r.output.content,/地区：🇨🇳 台北市, 台湾\n运营商：Example/);
});

test('Surge GeoIP fallback binds local, outbound and entrance results to their exact detected IPs',async()=>{
  const byIP={
    '203.0.113.2':{country:'CN',asn:64501,organization:'Local network'},
    '198.51.100.10':{country:'US',asn:64502,organization:'Exit network'},
    '192.0.2.1':{country:'DE',asn:64503,organization:'Entry network'}
  };
  const r=await ipPanel({client:'surge',intercept:failedSurgeGeoSources,apiIntercept(method,p,cb){
    if(!p.startsWith('/v1/geoip?'))return;
    assert.equal(method,'GET');
    const ip=new URL('http://local'+p).searchParams.get('ip');
    assert.ok(byIP[ip],ip);cb({address:ip,...byIP[ip]});return true;
  }});
  const lookups=r.apiCalls.filter(p=>p.startsWith('/v1/geoip?'));
  assert.deepEqual(new Set(lookups.map(p=>new URL('http://local'+p).searchParams.get('ip'))),new Set(Object.keys(byIP)));
  assert.equal(lookups.length,3);
  assert.match(r.output.content,/本地 IP：203\.0\.113\.2\n地区：🇨🇳 CN\n运营商：Local network（ASN 组织）/);
  assert.match(r.output.content,/入口 IP：192\.0\.2\.1\n地区：🇩🇪 DE\n运营商：Entry network（ASN 组织）/);
  assert.match(r.output.content,/出口 IP：198\.51\.100\.10\n地区：🇺🇸 US\n运营商：Exit network（ASN 组织）/);
  assert.match(r.output.content,/IP 风控值：12% 极度纯净 \(ProxyCheck\)/);
  assert.match(r.output.content,/IP 类型：住宅 IP \| 原生 IP/);
  assert.equal([...r.store.keys()].some(k=>/geoip|asn/i.test(k)),false);
  for(const ip of ['198.51.100.10','192.0.2.1']) {
    const requests=r.requests.filter(o=>o.url.includes(ip));
    assert.ok(requests.some(o=>o.url.includes('ip-api.com')));
    assert.ok(requests.some(o=>o.url.includes('ipinfo.io')));
  }
});

test('Surge GeoIP only supplements absent fields and retains this run outbound probe geography',async()=>{
  const r=await ipPanel({client:'surge',intercept(o,cb){
    if(/ip-api\.com\/json\/|ipinfo\.io/.test(o.url)) {cb(null,{status:503},'');return true;}
  },apiIntercept(method,p,cb){
    if(!p.startsWith('/v1/geoip?'))return;
    const ip=new URL('http://local'+p).searchParams.get('ip');
    cb({address:ip,country:'US',asn:64502,organization:'ASN fallback'});return true;
  }});
  assert.match(r.output.content,/本地 IP：203\.0\.113\.2\n地区：🇨🇳 深圳, 广东, 中国\n运营商：中国电信/);
  assert.equal(r.apiCalls.some(p=>p.includes('203.0.113.2')),false);
  assert.match(r.output.content,/出口 IP：198\.51\.100\.10\n地区：🇸🇬 SG\n运营商：ASN fallback（ASN 组织）/);
});

test('Surge ignores unavailable, invalid and cross-IP local GeoIP responses without caching them',async()=>{
  for(const response of [null,{error:'Not Found'},'invalid JSON',
    {address:'203.0.113.99',country:'US',asn:64500,organization:'Wrong address'},
    {address:'198.51.100.10',country:'UNKNOWN',asn:0,organization:'Unknown'}]) {
    const r=await ipPanel({client:'surge',intercept:failedSurgeGeoSources,apiIntercept(method,p,cb){
      if(!p.startsWith('/v1/geoip?'))return;
      cb(response);return true;
    }});
    assert.doesNotMatch(r.output.content,/Wrong address|UNKNOWN|ASN 组织/);
    assert.notEqual(r.output.title,'检测异常');
    assert.equal([...r.store.keys()].some(k=>/geoip|asn/i.test(k)),false);
  }
  const thrown=await ipPanel({client:'surge',intercept:failedSurgeGeoSources,apiIntercept(method,p){
    if(p.startsWith('/v1/geoip?'))throw Error('unsupported endpoint');
  }});
  assert.notEqual(thrown.output.title,'检测异常');
});

test('Surge local GeoIP never-callback requests stop at 500ms and leave ordinary detection available',async()=>{
  const r=await ipPanel({client:'surge',virtualTimers:true,intercept:failedSurgeGeoSources,
    apiIntercept(method,p){return p.startsWith('/v1/geoip?');}});
  assert.notEqual(r.output.title,'检测超时');assert.notEqual(r.output.title,'检测异常');
  assert.ok(r.elapsed<=1000,r.elapsed);
  assert.equal(r.apiCalls.filter(path=>path.startsWith('/v1/geoip?')).length,3);
  assert.equal(r.elapsed,500);
  assert.match(r.output.content,/IP 类型：住宅 IP \| 原生 IP/);
});

test('Surge per-run GeoIP deduplicates the same IP but retries invalid results and respects the total deadline',async()=>{
  const code=read('ip-security.js');
  const part=code.slice(code.indexOf('// 仅限本轮、同一明确 IP；'),code.indexOf('async function getLocalGeo('))+
    code.slice(code.indexOf('function stashCacheIP('),code.indexOf('function stashFields('));
  let calls=0,now=1000,fail=false;const delays=[];
  const ctx={isStash:false,hasTimers:true,finished:false,requestDeadline:2000,
    Date:class extends Date{static now(){return now;}},IPLog:{log(){}},
    setTimeout:(fn,ms)=>{delays.push(ms);return setTimeout(fn,ms);},clearTimeout,
    $httpAPI(method,p,body,cb){calls++;cb(fail?null:{address:'203.0.113.2',country:'CN',asn:64501,organization:'Local network'});}};
  vm.createContext(ctx);vm.runInContext(part,ctx);
  await Promise.all([vm.runInContext("getSurgeLocalGeo('203.0.113.2')",ctx),vm.runInContext("getSurgeLocalGeo('203.0.113.2')",ctx)]);
  assert.equal(calls,1);assert.deepEqual(delays,[500]);
  for(const country of ['XX','ZZ','UNKNOWN']) {
    ctx.original={country_code:country,org:'Known ISP',city:'Known city'};
    const filled=await vm.runInContext("withSurgeGeoFallback('203.0.113.2',original)",ctx);
    assert.equal(filled.country_code,'CN');assert.equal(filled.org,'Known ISP');assert.equal(filled.city,'Known city');
  }
  for(const org of ['Unknown','未知','N/A','null','错误']) {
    ctx.original={country_code:'CN',org};
    const filled=await vm.runInContext("withSurgeGeoFallback('203.0.113.2',original)",ctx);
    assert.equal(filled.org,'Local network（ASN 组织）');assert.equal(filled.org_source,'surge-asn');
  }
  fail=true;
  await vm.runInContext("getSurgeLocalGeo('203.0.113.3')",ctx);
  await vm.runInContext("getSurgeLocalGeo('203.0.113.3')",ctx);
  assert.equal(calls,3);
  now=1875;await vm.runInContext("getSurgeLocalGeo('203.0.113.4')",ctx);
  assert.equal(delays.at(-1),125);
  now=1950;await vm.runInContext("getSurgeLocalGeo('203.0.113.5')",ctx);assert.equal(calls,4);
  ctx.$httpAPI=undefined;now=1000;await vm.runInContext("getSurgeLocalGeo('203.0.113.6')",ctx);assert.equal(calls,4);
  ctx.$httpAPI=()=>{throw Error('Stash must not use Surge API');};ctx.isStash=true;
  const info={country_code:'',org:''};ctx.original=info;
  assert.equal(await vm.runInContext("withSurgeGeoFallback('203.0.113.6',original)",ctx),info);
});

test('Stash geography failures never invoke the new Surge GeoIP endpoint',async()=>{
  const r=await ipPanel({argument:'tile=summary&mode=home',intercept:failedSurgeGeoSources});
  assert.deepEqual(r.apiCalls,[]);
  assert.equal(r.requests.some(o=>o.url.includes('/v1/geoip')),false);
  assert.doesNotMatch(r.output.content,/ASN 组织/);
});

test('Surge logs mask all probe and entrance addresses before and after tapping', async()=>{
  for(const mask of [0,1]){
    const store=new Map(), opts={client:'surge',argument:'mask_ip='+mask,store,outIPv6:'2001:db8::10'};
    if(!mask) await ipPanel({...opts,now:100000000});
    const r=await ipPanel({...opts,now:100001000});
    assert.doesNotMatch(r.logs.join('\n'),/203\.0\.113\.2|198\.51\.100\.10|192\.0\.2\.1|2001:db8::10/);
    assert.match(r.logs.join('\n'),/出口 IP: 198\.\*/);
  }
});

test('Surge rejects invalid or swapped trace and backup families before risk lookups',async()=>{
  for(const outIP of ['2001:db8::1','not-an-ip','999.1.1.1']){
    const r=await ipPanel({client:'surge',outIP,outIPv6:'198.51.100.10'});
    assert.match(r.output.title,/IP 获取失败/);
    assert.ok(r.requests.some(o=>o.url.includes('api-ipv4.ip.sb')));
    assert.ok(r.requests.some(o=>o.url.includes('api-ipv6.ip.sb')));
    assert.ok(!r.requests.some(o=>/ippure|proxycheck/.test(o.url)));
  }
  const r=await ipPanel({client:'surge',outIPv6:'2001:db8::10',intercept(o,cb){
    if(o.url.includes('trace')){cb(null,{status:200},'ip=bad\n');return true;}
  }});
  assert.match(r.logs.join('\n'),/IPv4=198\.51\.100\.10; IPv6=2001:db8::10/);
});

test('Surge refreshes stale or changed EVENT sources without a second notification',async()=>{
  const store=new Map(), run=(hours,source,extra={})=>ipPanel({client:'surge',store,
    now:100000000+hours*3600000,virtualTimers:true,
    argument:'TYPE=EVENT&event_delay=0.001&ipqs_key=fixture-key&risk_api='+source,...extra});
  await run(0,'ippure');
  assert.ok((await run(1,'ippure')).logs.includes('网络信息未变化，跳过'));
  const changed=await run(2,'proxycheck');
  assert.ok(changed.requests.some(o=>o.url.includes('proxycheck')));
  assert.equal(changed.notifications.length,0);
  assert.doesNotMatch(store.get('lastNetworkInfoEvent'),/fixture-key/);
  const failure=await run(48,'proxycheck',{riskFailure:true});
  assert.equal(failure.notifications.length,0);
  const refresh=await run(49,'proxycheck');
  assert.ok(refresh.requests.some(o=>o.url.includes('proxycheck')));
  assert.equal(refresh.notifications.length,0);
});

test('Stash Windows uses integer native timeouts and preserves millisecond JS deadlines',async()=>{
  const r=await ipPanel({system:'Windows',virtualTimers:true,argument:'tile=summary'+stashForm(stashAPIDefaults),
    intercept(o,cb) {
      if(o.timeout!==undefined && (!Number.isInteger(o.timeout)||o.timeout<=0)) {
        cb('invalid type: floating point, expected u64');return true;
      }
      if(localAPI(o.url)){cb(null,{status:200},'{"uploadTotal":22,"downloadTotal":400}');return true;}
    }});
  assert.ok(r.requests.every(o=>o.timeout===undefined||Number.isInteger(o.timeout)&&o.timeout>0));
  assert.match(r.output.content,/DNS 解析器：203\.0\.113\.53/);
  assert.match(r.output.content,/本机累计流量/);
  const slow=await ipPanel({system:'Windows',virtualTimers:true,argument:'tile=summary',
    intercept:o=>o.url.includes('edns.')||o.url.includes('api.ip.sb/geoip/')});
  // 直连探针已判定中国大陆，不再等 ip.sb；剩下 DNS 的 1.5 秒脚本期限（原生超时为 2 秒）。
  assert.equal(slow.elapsed,1500);
  assert.match(slow.output.content,/DNS 解析器：查询失败/);
});

test('Surge optional lookups can lose callbacks without losing the entire panel',async()=>{
  for(const target of ['/v1/traffic','/v1/requests/recent','edns.','/v1/card','/v1/info','192.0.2.1']) {
    const r=await ipPanel({client:'surge',virtualTimers:true,
      ippureData:target==='/v1/card'?{ip:'198.51.100.10'}:undefined,
      apiIntercept:(m,path)=>path===target,intercept:o=>o.url.includes(target)});
    assert.ok(r.elapsed<10000,target);
    assert.match(r.output.content,/出口 IP：198\.51\.100\.10/,target);
    if(target==='/v1/traffic')assert.doesNotMatch(r.output.content,/流量统计/);
    if(target==='edns.')assert.match(r.output.content,/DNS 检测：检测失败/);
  }
});

test('Surge DNS and entrance queries overlap after policy discovery',async()=>{
  const r=await ipPanel({client:'surge',virtualTimers:true,intercept(o,cb,{schedule}){
    if(o.url.includes('edns.')||o.url.includes('192.0.2.1')){
      schedule(()=>cb(null,{status:503},''),400);return true;
    }
  }});
  const starts=r.requestEvents.filter(e=>/edns\.|192\.0\.2\.1/.test(e.url)).map(e=>e.at);
  assert.equal(starts.length,3);assert.equal(new Set(starts).size,1);assert.equal(r.elapsed,400);
});
test('Surge traffic selects active physical interfaces independently of key order',async()=>{
  const entries=[['lo0',{in:99999}],['198.18.0.1',{in:88888,inCurrentSpeed:998}],
    ['utun1',{in:33333,inCurrentSpeed:999}],['en0',{in:8000}],['pdp_ip0',{in:2048,out:1024,inCurrentSpeed:7}]];
  for(const order of [entries,[...entries].reverse()]){
    const r=await ipPanel({client:'surge',virtualTimers:true,apiIntercept(m,path,cb){
      if(path==='/v1/traffic'){cb({interface:Object.fromEntries(order)});return true;}
    }});
    assert.match(r.output.content,/流量统计：↑ 1 KB  ↓ 2 KB/);
  }
});
test('DNS requires a valid resolver IP and never infers a leak verdict from geography',async()=>{
  for(const dns of [{},{ip:'999.1.1.1'},{ip:'0:0:0:0:0:0:0:0'},{ip:'203.0.113.53',geo:'China - Example DNS'},{ip:'2001:db8::1',geo:'Japan - Example DNS'}]) {
    const r=await ipPanel({client:'surge',virtualTimers:true,intercept(o,cb){
      if(o.url.includes('edns.')){cb(null,{status:200},JSON.stringify({dns}));return true;}
    }});
    assert.match(r.output.content,dns.geo?/DNS 解析器：.*Example DNS/:/DNS 检测：检测失败/);
    assert.doesNotMatch(r.output.content,/泄露/);
  }
});
test('Surge incomplete events retry silently, including a switch back to the last complete IP',async()=>{
  const store=new Map(),run=(outIP,riskFailure)=>ipPanel({client:'surge',store,virtualTimers:true,outIP,riskFailure,argument:'TYPE=EVENT&event_delay=0.001'});
  await run('198.51.100.10',false);
  assert.equal((await run('198.51.100.11',true)).notifications.length,1);
  const again=await run('198.51.100.11',true);
  assert.equal(again.notifications.length,0);
  assert.ok(again.requests.some(o=>o.url.includes('ippure')));
  assert.equal((await run('198.51.100.10',false)).notifications.length,1);
});

test('Media monitor preserves known regions on generic OK while still reporting a real region change',async()=>{
  const store=new Map(),run=region=>tile('monitor',o=>!o.url.includes('claude.ai')?{status:503}:
    o.url.endsWith('/trace')?(region?{body:'loc='+region}:{error:'Timeout'}):{body:'<title>Claude</title>'},
    {store,argument:'mode=home&notify=true',scriptMeta:{type:'cron'}});
  for(const region of ['US','','US',''])assert.equal((await run(region)).notifications.length,0);
  assert.match((await run('SG')).notifications[0][2],/Claude 区域变化 US → SG/);
});
test('Media probes never count an unresolved redirect or a generic Meta error as available',async()=>{
  for(const service of ['chatgpt','claude','metaai']) {
    const r=await tile(service,{status:302,headers:{Location:'https://example.org/'},body:'<html>Redirect</html>'});
    assert.equal(r.output.content,'ER');
  }
  for(const status of [400,404])assert.equal((await tile('metaai',{status,body:'Not found'})).output.content,'ER');
});
test('Rate limited probes stop without retrying or parsing denial text',async()=>{
  for(const service of ['youtube','tiktok','netflix','spotify','metaai','gemini']){
    const r=await tile(service,{status:429,body:'Oh no! Premium is not available in your country'});
    assert.equal(r.output.content,'ER',service);assert.equal(r.requests.length,1,service);
  }
});
test('Netflix malformed price tables cannot replace usable data or extend its TTL',async()=>{
  const key='stash_media_check_nf_prices_v2';
  const row={country_code:'HK',currency:'HKD',plans:[{name:'premium',price:118}]};
  const old=JSON.stringify({ts:1,prices:{HK:'118 HKD'}}),store=new Map([[key,old]]);
  for(const prices of [[],{},[null],[row,null],[row,{...row,currency:'TWD'}],[{...row,country_code:['HK']}],[{...row,currency:''}],[{...row,plans:[{name:'premium',price:null}]}]]) {
    const r=await tile('netflix',o=>o.url.includes('latest.json')?{body:prices}:
      {body:'<title>Watch Example | Netflix</title> "id":"hk","countryName":"Hong Kong"'},{store,argument:'nfprice=true'});
    assert.equal(r.output.content,'HK | 118 HKD');assert.equal(store.get(key),old);
  }
});

test('A rejected service or optional Viu check does not discard other services or overwrite its baseline',async()=>{
  const source=read('media-check.js').replace('static async checkClaude() {','static async checkClaude() { throw Error("fixture");')
    .replace('static async checkViu() {','static async checkViu() { throw Error("fixture");');
  const store=new Map([['mediaCheckNotifyState',JSON.stringify({Claude:'1:SG',Viu:'1:HK'})]]);
  const r=await tile('all',o=>o.url.includes('spotify')?{body:spotifyConfig('US')}:{status:503},
    {client:'surge',argument:'viu=true&notify=true',source,store});
  assert.match(r.output.content,/Claude\s+➟ ER/);
  assert.match(r.output.content,/Spotify\s+➟ US/);
  assert.doesNotMatch(r.output.content,/Viu/);
  assert.equal(r.notifications.length,0);
  assert.deepEqual(JSON.parse(store.get('mediaCheckNotifyState')),{Claude:'1:SG',Viu:'1:HK',Spotify:'1:US'});
});

test('Meta AJAX errors require independent Meta AI home evidence',async()=>{
  for(const status of [400,404]){
    const r=await tile('metaai',o=>o.url.endsWith('/ajax')?{status,body:'Not found'}:
      {body:'KadabraRootContainer "code":"en_US"'});
    assert.equal(r.output.content,'US');
    assert.equal(r.requests[1].url,'https://www.meta.ai/');
  }
});
test('Stash iOS stops at a rate-limited Gemini page even with a key and anonymous fallback',async()=>{
  const r=await tile('gemini',{status:429,body:'not available in your country'},
    {environment:stashIOS,argument:'geminiapikey=fixture'});
  assert.equal(r.output.content,'ER');assert.equal(r.requests.length,1);
});
test('Netflix refresh repairs a fresh but invalid cache and reuses good prices on both clients',async()=>{
  for(const client of ['stash','surge']){
    const key=client==='stash'?'stash_media_check_nf_prices_v2':'media_check_nf_prices_v2';
    const store=new Map([[key,JSON.stringify({ts:100,prices:{}})]]);
    const response=o=>o.url.includes('latest.json')?{body:[{country_code:'HK',currency:'HKD',plans:[{name:'premium',price:118}]}]}:
      o.url.includes('netflix.com')?{body:'<title>Watch Example</title> "id":"hk","countryName":"Hong Kong"'}:{status:503};
    for(const time of [101,102]){
      const r=await tile('netflix',response,{client,store,now:()=>time,argument:'nfprice=true'});
      assert.match(r.output.content,/HK \| 118 HKD/);
      assert.equal(r.requests.filter(o=>o.url.includes('latest.json')).length,time===101?1:0);
    }
  }
});

test('Surge gives the active primary interface priority over secondary interface counters',async()=>{
  const r=await ipPanel({client:'surge',virtualTimers:true,network:{v4:{primaryInterface:'en0'}},apiIntercept(m,path,cb){
    if(path!=='/v1/traffic')return;
    cb({interface:{en0:{in:2048,out:1024},pdp_ip0:{in:999999,inCurrentSpeed:300}}});return true;
  }});
  assert.match(r.output.content,/流量统计：↑ 1 KB  ↓ 2 KB/);
});
test('Surge retries a failed notification without consuming the change or notifying twice',async()=>{
  const store=new Map(),run=notificationThrows=>ipPanel({client:'surge',store,virtualTimers:true,notificationThrows,argument:'TYPE=EVENT&event_delay=0.001'});
  assert.equal((await run(true)).notifications.length,0);
  assert.equal(store.has('ipSecurityLastNotified'),false);
  assert.equal((await run(false)).notifications.length,1);
  assert.equal((await run(false)).notifications.length,0);
});

test('Gemini anonymous reply rate limiting cannot turn an inconclusive homepage into a region denial',async()=>{
  const r=await tile('gemini',o=>o.url.includes('/_/')?{status:429,body:'too many requests'}:{body:'unrecognized home'},
    {environment:stashIOS});
  assert.equal(r.output.content,'ER');
});

// ---- ip-security 6.5.17 ----
test('Surge event delay accepts zero, is clamped and stays outside the probe budget',async()=>{
  const run=(delay,extra={})=>ipPanel({client:'surge',virtualTimers:true,argument:'TYPE=EVENT&event_delay='+delay,...extra});
  const zero=await run('0');
  assert.equal(zero.elapsed,0);assert.equal(zero.notifications.length,1);
  assert.ok(!zero.logs.some(line=>line.includes('等待网络稳定')));
  assert.ok(zero.timerEvents.some(e=>e.delay===10000));
  for(const [value,seconds] of [['abc',2],['-1',2],['',2],['null',2],['0.5',0.5],['3',3],['15',15],['999',15]]) {
    const r=await run(value);
    assert.equal(r.elapsed,seconds*1000,value);assert.equal(r.notifications.length,1,value);
    // The watchdog starts after the delay and always ends before the module's 30 second event timeout.
    assert.ok(r.timerEvents.some(e=>e.at===100000000&&e.delay===seconds*1000+10000),value);
    assert.ok(r.timerEvents.every(e=>e.at+e.delay-100000000<30000),value);
  }
  // A long delay followed by slow probes used to run past the deadline that started at script load.
  const slow=await run('12',{intercept(o,cb,{schedule}){
    if(o.url==='https://1.1.1.1/cdn-cgi/trace'){schedule(()=>cb(null,{status:200},'ip=198.51.100.10\nloc=SG'),3000);return true;}
  }});
  assert.equal(slow.elapsed,15000);assert.equal(JSON.stringify(slow.output),'{}');
  assert.equal(slow.notifications.length,1);assert.match(slow.notifications[0][1],/198\.51\.100\.10/);
  assert.equal(JSON.parse(slow.store.get('lastNetworkInfoEvent')).complete,true);
});

test('Surge panel joins a slow IPv6 probe at the end while events still compare it',async()=>{
  const v6=o=>/2606:4700|api-ipv6/.test(o.url);
  const metadata=r=>r.requestEvents.filter(e=>/ip-api\.com|ipinfo|proxycheck|ippure|edns\./.test(e.url));
  const hung=await ipPanel({client:'surge',virtualTimers:true,intercept:v6});
  assert.ok(metadata(hung).length>=5);assert.ok(metadata(hung).every(e=>e.at===100000000));
  assert.equal(hung.elapsed,3000);
  assert.match(hung.output.content,/出口 IP：198\.51\.100\.10/);assert.doesNotMatch(hung.output.content,/出口 IP⁶/);
  const late=(cb,schedule)=>schedule(()=>cb(null,{status:200},'ip=2001:db8::10\nloc=SG'),1000);
  const panel=await ipPanel({client:'surge',virtualTimers:true,intercept(o,cb,{schedule}){
    if(o.url.includes('2606:4700')){late(cb,schedule);return true;}
  }});
  assert.ok(metadata(panel).every(e=>e.at===100000000));assert.equal(panel.elapsed,1000);
  assert.match(panel.output.content,/出口 IP⁴：198\.51\.100\.10\n出口 IP⁶：2001:db8::10/);
  assert.ok(panel.logs.some(line=>line.includes('IPv6=2001:db8::10')));
  // Events need the IPv6 address before deciding whether the network changed.
  const store=new Map();
  const event=await ipPanel({client:'surge',virtualTimers:true,store,argument:'TYPE=EVENT&event_delay=0',intercept(o,cb,{schedule}){
    if(o.url.includes('2606:4700')){late(cb,schedule);return true;}
  }});
  assert.ok(metadata(event).every(e=>e.at===100001000));
  assert.equal(JSON.parse(store.get('lastNetworkInfoEvent')).outIPv6,'2001:db8::10');
  assert.equal(JSON.parse(store.get('ipSecurityLastNotified')).outIPv6,'2001:db8::10');
});

test('Surge optional ipinfo and ip.sb enrichments cannot hold a settled panel',async()=>{
  // ipinfo only adds the ISP name and rDNS once ip-api has answered.
  const info=await ipPanel({client:'surge',virtualTimers:true,intercept:o=>o.url.includes('ipinfo.io')});
  assert.equal(info.elapsed,2500);assert.match(info.output.content,/台北市[\s\S]*Example Telecom/);
  // A mainland answer from the direct probe needs neither the ip.sb verdict nor its country code.
  const mainland=await ipPanel({client:'surge',virtualTimers:true,intercept:o=>o.url.includes('api.ip.sb/geoip/')});
  assert.equal(mainland.elapsed,0);assert.match(mainland.output.content,/本地 IP：203\.0\.113\.2\n地区：🇨🇳 深圳, 广东, 中国\n运营商：中国电信/);
  assert.ok(mainland.logs.includes('本地地区：采用 bilibili'));
  // A known overseas location need not wait for ip.sb. An unknown one waits at most 2.5 s.
  for(const source of ['auto','bilibili']) {
    const foreign=await ipPanel({client:'surge',virtualTimers:true,argument:'local_geoapi='+source,intercept(o,cb,{schedule}){
      if(o.url.includes('bilibili')){cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2',country:'新加坡',isp:'Singtel'}}));return true;}
      if(o.url.includes('api.ip.sb/geoip/')){schedule(()=>cb(null,{status:200},JSON.stringify({country_code:'SG',country:'Singapore'})),2000);return true;}
    }});
    assert.equal(foreign.elapsed,0,source);
    assert.ok(foreign.requests.some(o=>o.url==='https://ipinfo.io/203.0.113.2/json'),source);
    const silent=await ipPanel({client:'surge',virtualTimers:true,argument:'local_geoapi='+source,intercept(o,cb){
      if(o.url.includes('bilibili')){cb(null,{status:200},JSON.stringify({data:{addr:'203.0.113.2'}}));return true;}
      return o.url.includes('api.ip.sb/geoip/');
    }});
    assert.equal(silent.elapsed,2500,source);assert.match(silent.output.content,/本地 IP：203\.0\.113\.2/,source);
    assert.ok(silent.requests.some(o=>o.url==='https://ipinfo.io/203.0.113.2/json'),source);
  }
});

test('Surge mask toggle follows $trigger and keeps the interval heuristic only as a fallback',async()=>{
  const masked=/出口 IP：198\.\*\*\*\.\*\*\*\.10/, plain=/出口 IP：198\.51\.100\.10/;
  const store=new Map(), run=(trigger,extra={})=>ipPanel({client:'surge',argument:'mask_ip=0',store,trigger,...extra});
  // A tap toggles even on the first run and regardless of the time since the last refresh.
  assert.match((await run('button')).output.content,masked);
  assert.equal(store.get('ipMaskToggle'),'{"base":0,"mode":1}');
  for(const trigger of ['auto-interval','auto-interval','other'])assert.match((await run(trigger)).output.content,masked,trigger);
  assert.match((await run('button')).output.content,plain);
  assert.equal(store.get('ipMaskToggle'),'{"base":0,"mode":0}');
  assert.match((await run('auto-interval')).output.content,plain);
  assert.equal(store.has('ipLastRunTime'),false);
  // No $trigger: a refresh off the panel_interval grid is a tap, one on the grid is automatic.
  const legacy=new Map(), at=(seconds,argument='mask_ip=0')=>ipPanel({client:'surge',argument,store:legacy,now:(100000+seconds)*1000});
  assert.match((await at(0)).output.content,plain);
  assert.match((await at(250)).output.content,masked);
  assert.match((await at(850)).output.content,masked);
  assert.match((await at(900)).output.content,plain);
  assert.match((await at(900+120,'mask_ip=0&panel_interval=120')).output.content,plain);
  assert.equal(legacy.get('ipLastRunTime'),String(100000+1020));
});

test('Surge stored mask toggle is bound to the mask_ip value it was made under',async()=>{
  const masked=/出口 IP：198\.\*\*\*\.\*\*\*\.10/, plain=/出口 IP：198\.51\.100\.10/;
  const store=new Map([['ipMaskToggle','{"base":1,"mode":0}']]);
  const run=(mask,trigger='auto-interval',extra='')=>ipPanel({client:'surge',argument:'mask_ip='+mask+extra,store,trigger});
  assert.match((await run(1)).output.content,plain);
  assert.equal(store.get('ipMaskToggle'),'{"base":1,"mode":0}');
  // Changing the argument drops the old toggle, including after switching back.
  assert.match((await run(0)).output.content,plain);
  assert.equal(store.get('ipMaskToggle'),'{"base":0,"mode":0}');
  assert.match((await run(1)).output.content,masked);
  assert.equal(store.get('ipMaskToggle'),'{"base":1,"mode":1}');
  assert.match((await run(1,'button')).output.content,plain);
  assert.match((await run(0)).output.content,plain);
  // mask_ip=2 and events neither toggle nor rewrite the stored state.
  store.set('ipMaskToggle','{"base":0,"mode":1}');
  assert.match((await run(2,'button')).output.content,/出口 IP：\[IP 已隐藏\]/);
  await ipPanel({client:'surge',argument:'TYPE=EVENT&event_delay=0&mask_ip=1',store});
  assert.equal(store.get('ipMaskToggle'),'{"base":0,"mode":1}');
  // The legacy plain integer is honoured once and rewritten with the current base.
  for(const [value,expected] of [['1',masked],['0',plain]]) {
    store.set('ipMaskToggle',value);
    assert.match((await run(0)).output.content,expected);
    assert.equal(store.get('ipMaskToggle'),`{"base":0,"mode":${value}}`);
  }
  for(const broken of ['{bad','{"base":0,"mode":7}','[]','2']) {
    store.set('ipMaskToggle',broken);
    assert.match((await run(0)).output.content,plain,broken);
  }
});

test('Surge keeps risk and type caches for several exits so A → B → A reuses both',async()=>{
  const store=new Map(), A='198.51.100.10', B='198.51.100.20';
  const paid=r=>r.requests.filter(o=>/proxycheck|ippure|scamalytics|ipqualityscore/.test(o.url)).length;
  const run=(outIP,extra={})=>ipPanel({client:'surge',store,outIP,...extra});
  assert.ok(paid(await run(A))>0);assert.ok(paid(await run(B))>0);
  for(const ip of [A,B,A]) {
    const r=await run(ip);
    assert.equal(paid(r),0,ip);assert.match(r.output.content,/IP 风控值：12% 极度纯净 \(ProxyCheck\)/);
    assert.match(r.output.content,/IP 类型：住宅 IP \| 原生 IP/);
    assert.ok(r.logs.some(line=>line.startsWith('风险评分命中缓存'))&&r.logs.some(line=>line.startsWith('IP 类型命中缓存')));
  }
  for(const key of ['riskScoreCache','ipTypeCache'])assert.deepEqual(Object.keys(JSON.parse(store.get(key))).sort(),[A,B]);
  // Entries stay per IP: another source or an unknown result for B leaves A untouched.
  assert.ok(paid(await run(B,{argument:'risk_api=scamalytics'}))>0);
  assert.equal(paid(await run(A)),0);
  // Expired and surplus entries are pruned, newest kept.
  const old=JSON.parse(store.get('riskScoreCache'));
  old['203.0.113.99']={...old[A],ts:old[A].ts-90000};
  store.set('riskScoreCache',JSON.stringify(old));
  for(let i=0;i<14;i++)await run('198.51.100.'+(100+i));
  for(const key of ['riskScoreCache','ipTypeCache']) {
    const ips=Object.keys(JSON.parse(store.get(key)));
    assert.equal(ips.length,12,key);assert.ok(ips.includes('198.51.100.113')&&!ips.includes(A)&&!ips.includes('203.0.113.99'),key);
  }
  // A legacy single-IP value is still read, then replaced by the keyed form on the next write.
  const ts=Math.floor(Date.now()/1000)-60;
  const legacy=new Map([['riskScoreCache',JSON.stringify({ip:A,score:33,source:'ProxyCheck',api:'',hasKey:false,ts})],
    ['ipTypeCache',JSON.stringify({version:2,ip:A,ipType:'机房 IP',ipSrc:'广播 IP',ts})]]);
  const reused=await ipPanel({client:'surge',store:legacy,outIP:A});
  assert.equal(paid(reused),0);assert.match(reused.output.content,/33% 一般[\s\S]*机房 IP \| 广播 IP/);
  await ipPanel({client:'surge',store:legacy,outIP:B});
  assert.equal(surgeCached(legacy,'riskScoreCache',A).score,33);assert.equal(surgeCached(legacy,'riskScoreCache',B).score,12);
  assert.equal(paid(await ipPanel({client:'surge',store:legacy,outIP:A})),0);
});

test('Surge run already answered by the watchdog saves neither the mask toggle nor the run time',async()=>{
  for(const trigger of ['button',undefined]) {
    const store=new Map(trigger?[]:[['ipLastRunTime','1']]);
    let watchdog, fired=false;
    const r=await ipPanel({client:'surge',virtualTimers:true,store,trigger,argument:'mask_ip=0',
      onSchedule(fn,ms){if(ms===10000&&!watchdog)watchdog=fn;},
      intercept(o){if(o.url.includes('ip-api.com/json')&&!fired){fired=true;watchdog();}}});
    assert.ok(fired);assert.equal(r.output.title,'检测超时');
    assert.equal(store.has('ipMaskToggle'),false,String(trigger));
    if(!trigger)assert.equal(store.get('ipLastRunTime'),'1');
    // The same run without the early watchdog does save the toggle.
    const ok=await ipPanel({client:'surge',virtualTimers:true,store,trigger,argument:'mask_ip=0'});
    assert.match(ok.output.content,/出口 IP：198\.\*\*\*\.\*\*\*\.10/);
    assert.equal(store.get('ipMaskToggle'),'{"base":0,"mode":1}');
  }
});

test('Stash shared IP logs are buffered into one write per run and recover from a corrupt queue',async()=>{
  class CountingStore extends Map {
    writes=[];
    set(key,value){this.writes.push(key);return super.set(key,value);}
  }
  const key='stash_ip_security_log_v1:', argument=tile=>`tile=${tile}&mode=collapsed&notify=false&log=shared`;
  const store=new CountingStore();
  const r=await ipPanel({argument:argument('local'),store,timers:true});
  assert.equal(r.logs.length,0);assert.ok(r.output.content);
  assert.equal(store.writes.filter(k=>k===key+'local').length,1);
  const entries=JSON.parse(store.get(key+'local'));
  assert.ok(entries.length>3);assert.equal(new Set(entries.map(e=>e.id)).size,entries.length);
  assert.deepEqual(entries.map(e=>e.id),entries.map(e=>e.id).sort());
  assert.ok(entries.every(e=>Object.keys(e).join()==='id,time,text'));
  assert.match(entries[0].text,/^触发类型/);
  // A second run appends to the same queue, again with a single write.
  await ipPanel({argument:argument('local'),store,timers:true});
  assert.equal(store.writes.filter(k=>k===key+'local').length,2);
  assert.equal(JSON.parse(store.get(key+'local')).length,entries.length*2);
  // A run that only ends at the script deadline still flushes what it logged.
  const hung=await ipPanel({argument:argument('risk'),store,virtualTimers:true,intercept:o=>o.url.includes('ippure')});
  assert.match(hung.output.content,/风险评分检测失败/);
  assert.equal(store.writes.filter(k=>k===key+'risk').length,1);
  assert.ok(JSON.parse(store.get(key+'risk')).some(e=>e.text.includes('脚本等待期限已到')));
  // Runtimes without JS timers have no watchdog, so every line is still persisted as it is logged.
  const plain=new CountingStore();
  await ipPanel({argument:argument('local'),store:plain});
  assert.equal(plain.writes.filter(k=>k===key+'local').length,JSON.parse(plain.get(key+'local')).length);
  // Write failures fall back to native logging for the whole buffer.
  const failed=await ipPanel({argument:argument('local'),storageThrows:true,timers:true});
  assert.ok(failed.output.content);assert.equal(failed.logs.length,entries.length);
  // Invalid JSON in a queue is replaced by the next flush instead of disabling shared logs for that card.
  for(const timers of [true,false]) {
    const broken=new Map([[key+'local','{broken']]);
    const idle=await ipPanel({argument:'task=logs',store:broken});
    assert.equal(JSON.stringify(idle.output),'{}');assert.equal(idle.logs.length,0);
    const next=await ipPanel({argument:argument('local'),store:broken,timers});
    assert.equal(next.logs.length,0);
    assert.equal(JSON.parse(broken.get(key+'local')).length,entries.length);
    const collected=await ipPanel({argument:'task=logs',store:broken});
    assert.equal(collected.logs.length,entries.length);assert.ok(collected.logs.every(line=>line.includes('[local]')));
  }
});

test('Surge entrance address parsing handles IPv6 and drops values that are not IPs',async()=>{
  for(const [remoteAddress,expected] of [
    ['192.0.2.1:443 (Proxy)','192.0.2.1'],['192.0.2.1 (Proxy)','192.0.2.1'],
    ['[2001:db8::1]:443 (Proxy)','2001:db8::1'],['[2001:DB8::1] (Proxy)','2001:db8::1'],
    ['2001:db8::1 (Proxy)','2001:db8::1'],['2001:db8:0:0:0:0:0:1:443 (Proxy)','2001:db8:0:0:0:0:0:1'],
    ['proxy.example.com:443 (Proxy)',null],['[not-an-ip]:443 (Proxy)',null],['999.0.2.1:443 (Proxy)',null],[' (Proxy)',null]
  ]) {
    const r=await ipPanel({client:'surge',recentRequests:[{URL:'https://1.1.1.1/cdn-cgi/trace',policyName:'Test Proxy',remoteAddress}]});
    assert.equal(r.output.title,'代理策略：Test Proxy',remoteAddress);
    const lookups=r.requests.filter(o=>/ip-api\.com\/json\/|ipinfo\.io\//.test(o.url)&&!/198\.51\.100\.10|203\.0\.113\.2/.test(o.url));
    if(expected) {
      assert.ok(r.output.content.includes('入口 IP：'+expected+'\n'),remoteAddress);
      assert.deepEqual(lookups.map(o=>o.url.match(/(?:json|ipinfo\.io)\/([^/?]+)/)[1]),[expected,expected],remoteAddress);
    } else {
      assert.doesNotMatch(r.output.content,/入口 IP/,remoteAddress);assert.equal(lookups.length,0,remoteAddress);
      assert.ok(r.logs.some(line=>line.includes('入口地址无法识别')),remoteAddress);
    }
  }
});
