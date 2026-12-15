import { lookup } from 'node:dns/promises';
import { isIP } from 'node:net';
const GOOGLE_ENDPOINT='https://www.googleapis.com/pagespeedonline/v5/runPagespeed';
const TTL=3600000, MAX=300, cache=new Map(), inflight=new Map();
function publicIp(ip){
 const f=isIP(ip);
 if(f===4){const [a,b,c]=ip.split('.').map(Number);return !(a===0||a===10||a===127||a>=224||(a===100&&b>=64&&b<=127)||(a===169&&b===254)||(a===172&&b>=16&&b<=31)||(a===192&&(b===168||(b===0&&(c===0||c===2))) )||(a===198&&(b===18||b===19||(b===51&&c===100)))||(a===203&&b===0&&c===113));}
 if(f===6){const v=ip.toLowerCase();return (v.startsWith('2')||v.startsWith('3'))&&!v.startsWith('2001:db8:')&&!v.startsWith('2001:0:')&&!v.startsWith('2002:')&&!v.startsWith('3fff:');}
 return false;
}
export async function validateTargetUrl(raw,lookupFn=lookup){
 if(typeof raw!=='string'||!raw.trim()||raw.length>2048)throw Object.assign(new Error('A public website URL is required.'),{statusCode:400});
 let u;try{u=new URL(raw);}catch(_){throw Object.assign(new Error('Enter a valid absolute website URL.'),{statusCode:400});}
 const h=u.hostname.toLowerCase().replace(/\.$/,'');
 if(!['http:','https:'].includes(u.protocol)||u.username||u.password||u.port||!h.includes('.')||h==='localhost'||h.endsWith('.localhost')||h.endsWith('.local')||h.endsWith('.internal')||h.endsWith('.test')||h.endsWith('.invalid')||isIP(h)||!/^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i.test(h))throw Object.assign(new Error('Only public HTTP or HTTPS website URLs are allowed.'),{statusCode:400});
 let ips;try{ips=await lookupFn(h,{all:true,verbatim:true});}catch(_){throw Object.assign(new Error('The target domain could not be resolved to a public address.'),{statusCode:400});}
 if(!ips.length||ips.some(x=>!publicIp(x.address)))throw Object.assign(new Error('The target domain resolves to a non-public or restricted network address.'),{statusCode:400});
 u.hash='';return u.toString();
}
function metricsOf(p){
 const r=p?.lighthouseResult||{},c=r.categories||{},a=r.audits||{},f=p?.loadingExperience?.metrics||p?.originLoadingExperience?.metrics||{};
 const fv=id=>f[id]?.percentile??null, lab=id=>a[id]?.numericValue??null;
 return {speed:typeof c.performance?.score==='number'?Math.round(c.performance.score*100):null,seo:typeof c.seo?.score==='number'?Math.round(c.seo.score*100):null,
 vitals:{lcp_ms:fv('LARGEST_CONTENTFUL_PAINT_MS')??lab('largest-contentful-paint'),inp_ms:fv('INTERACTION_TO_NEXT_PAINT')??fv('EXPERIMENTAL_INTERACTION_TO_NEXT_PAINT'),cls:fv('CUMULATIVE_LAYOUT_SHIFT_SCORE')??lab('cumulative-layout-shift'),fcp_ms:fv('FIRST_CONTENTFUL_PAINT_MS')??lab('first-contentful-paint'),ttfb_ms:fv('EXPERIMENTAL_TIME_TO_FIRST_BYTE')??lab('server-response-time'),tbt_ms:lab('total-blocking-time'),source:p?.loadingExperience?.metrics?'CrUX field data':'Lighthouse lab data'},fetched_at:new Date().toISOString()};
}
function send(res,status,body,headers={}){for(const [k,v] of Object.entries({'Access-Control-Allow-Origin':'*','Access-Control-Allow-Methods':'GET, OPTIONS','Access-Control-Allow-Headers':'Content-Type','Cache-Control':'no-store','Content-Type':'application/json; charset=utf-8',...headers}))res.setHeader(k,v);return res.status(status).json(body);}
async function queryGoogle(target){
 const u=new URL(GOOGLE_ENDPOINT);u.searchParams.set('url',target);u.searchParams.set('strategy','mobile');u.searchParams.append('category','performance');u.searchParams.append('category','seo');
 const key=String(process.env.PAGESPEED_API_KEY||process.env.GOOGLE_API_KEY||'').trim();if(key)u.searchParams.set('key',key);
 const ac=new AbortController(),timer=setTimeout(()=>ac.abort(),30000);
 try{const r=await fetch(u.toString(),{headers:{Accept:'application/json'},signal:ac.signal});const p=await r.json().catch(()=>({}));
 if(!r.ok)throw Object.assign(new Error(String(p?.error?.message||'Google PageSpeed returned HTTP '+r.status).slice(0,350)),{statusCode:r.status===429?429:502,upstreamStatus:r.status});
 const m=metricsOf(p);if(m.speed===null||m.seo===null)throw Object.assign(new Error('Google response did not include mobile performance and SEO scores.'),{statusCode:502});return m;
 }finally{clearTimeout(timer);}
}
export default async function handler(req,res){
 if(req.method==='OPTIONS')return send(res,204,{});
 if(req.method!=='GET')return send(res,405,{success:false,error:'Use GET with ?url=.'},{Allow:'GET, OPTIONS'});
 try{const target=await validateTargetUrl(String(req.query?.url||'')),key=target+'|mobile|performance,seo',hit=cache.get(key);
 if(hit&&hit.expiresAt>Date.now())return send(res,200,{success:true,cached:true,...hit.value},{'Cache-Control':'public, max-age=0, s-maxage=3600, stale-while-revalidate=300','X-PageSpeed-Cache':'HIT'});
 if(inflight.has(key)){const v=await inflight.get(key);return send(res,200,{success:true,cached:true,...v},{'Cache-Control':'public, max-age=0, s-maxage=3600, stale-while-revalidate=300','X-PageSpeed-Cache':'COALESCED'});}
 const pending=queryGoogle(target);inflight.set(key,pending);
 try{const v=await pending;if(cache.size>=MAX)cache.delete(cache.keys().next().value);cache.set(key,{value:v,expiresAt:Date.now()+TTL});return send(res,200,{success:true,cached:false,...v},{'Cache-Control':'public, max-age=0, s-maxage=3600, stale-while-revalidate=300','X-PageSpeed-Cache':'MISS'});}finally{inflight.delete(key);}
 }catch(e){return send(res,Number.isInteger(e.statusCode)?e.statusCode:502,{success:false,error:String(e.message||'PageSpeed measurement is unavailable.').slice(0,400),...(e.upstreamStatus?{upstream_status:e.upstreamStatus}:{})});}
}
