/**
 * 流媒体与 AI 服务检测；Surge 汇总面板 / Stash 独立卡片或汇总。
 * @version 2.3.4 (2026-12-16)
 * @changelog (latest 3 versions)
 * - 2.3.4 (2026-12-16)
 *   Disney+ 的 API 明确时不再等待主页；YouTube、TikTok、Gemini 超时后不再追加请求。
 *   Stash 共享日志改为每次运行写入一次，Netflix 价格缓存只保存地区价格表。
 * - 2.3.3 (2026-12-12)
 *   隔离单项异常，限流时停止重试，收紧重定向和 Meta AI 判据。
 *   地区暂缺时保留通知基线，校验 Netflix 价格表后再更新缓存。
 * - 2.3.2 (2026-12-12)
 *   Stash 的 ChatGPT 和 Claude 地区探针改用 5 秒整数超时，修复 Windows 拒绝小数参数导致的 ER。
 * @source https://github.com/HotKids/Rules/blob/master/Surge/Module/Scripts/media-check.js
 * @reference https://github.com/StashNetworks/misc/tree/main/collapsed-tiles
 *            https://github.com/oneclickvirt/UnlockTests/tree/main/transnation
 * @author HotKids & ChatGPT & Claude
 *
 * 参数：
 * - service：Stash 使用 SERVICES 中的服务 ID；空值 / all 汇总，logs 只收集日志，monitor 定时检查变化。
 *   Surge 始终汇总 SERVICES 中的 13 项；viu=true 可附加 Viu，仅可用时显示。
 * - mode=collapsed：保留 Stash 长按节点上下文，忽略 proxy，关闭变化通知。
 * - proxy：URL 编码的节点或策略组；留空按客户端分流。
 * - nfprice=false：关闭 Netflix 价格显示，默认开启。
 * - notify=true：可用性或地区变化时通知，默认关闭；首次只建基线，错误不更新基线。
 *   notifykey 可隔离通知分组；通知基线不用于跳过服务检测。
 * - log=shared：Stash 按服务暂存日志，由 service=logs 收集为一个日志文件。
 * - geminiapikey：可选的 Google AI API 检测凭据；API 可访问不等价于网页或 App 可用。
 *
 * Gemini：Stash iOS 首页及可选 API 最多 2 秒，未知结果使用匿名文本回复兜底，
 * 总预算 6 秒；其他客户端保持网页及可选 API 检测。明确地区限制不触发兜底；
 * 匿名对话不验证登录账号或全部模型。
 * 成功检测结果不缓存；Netflix 价格表的 24 小时缓存（仅地区价格）与通知基线分别保留。
 * 品牌色用于独立卡片；汇总面板绿色表示全部可用，黄色表示部分受限或未知。
 */

// 优先使用客户端的环境标识；tile 类型兼容未提供 Stash 版本标识的运行环境。
const ENV = typeof $environment === "object" && $environment ? $environment : {};
const IS_STASH = !!(ENV["stash-version"] || ENV["stash-build"] ||
  (!(ENV["surge-version"] || ENV["surge-build"]) && typeof $script === "object" && $script?.type === "tile"));

// 所有出口先写入本次运行暂存的共享日志，再结束脚本。
function finish(value) {
  try { MediaLog.flush(); } catch (_) {}
  $done(value);
}

function finishPanel({ backgroundColor, ...panel }) {
  panel[IS_STASH ? "backgroundColor" : "icon-color"] = backgroundColor;
  finish(panel);
}

// 全局配置常量
const CONFIG = {
  VERSION: "2.3.4",
  UA: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  TIMEOUT: 8000,
  // Windows 版 Stash 要求 HTTP 超时为整数秒，Surge 保持原有时限。
  TRACE_TIMEOUT: IS_STASH ? 5000 : 1500,
  CHROME_VERSION: "131.0.6778"
};

// 检测状态码定义
const STATUS = { OK: 1, COMING: 2, FAIL: 0, TIMEOUT: -1, ERROR: -2 };

// ISO 3166 地区映射；避免把 KOR / AUT 等三位码直接截断。XK / XKX 为科索沃的通行用户代码。
const COUNTRY_CODES = Object.fromEntries(
  "AD:AND AE:ARE AF:AFG AG:ATG AI:AIA AL:ALB AM:ARM AO:AGO AQ:ATA AR:ARG AS:ASM AT:AUT AU:AUS AW:ABW AX:ALA AZ:AZE BA:BIH BB:BRB BD:BGD BE:BEL BF:BFA BG:BGR BH:BHR BI:BDI BJ:BEN BL:BLM BM:BMU BN:BRN BO:BOL BQ:BES BR:BRA BS:BHS BT:BTN BV:BVT BW:BWA BY:BLR BZ:BLZ CA:CAN CC:CCK CD:COD CF:CAF CG:COG CH:CHE CI:CIV CK:COK CL:CHL CM:CMR CN:CHN CO:COL CR:CRI CU:CUB CV:CPV CW:CUW CX:CXR CY:CYP CZ:CZE DE:DEU DJ:DJI DK:DNK DM:DMA DO:DOM DZ:DZA EC:ECU EE:EST EG:EGY EH:ESH ER:ERI ES:ESP ET:ETH FI:FIN FJ:FJI FK:FLK FM:FSM FO:FRO FR:FRA GA:GAB GB:GBR GD:GRD GE:GEO GF:GUF GG:GGY GH:GHA GI:GIB GL:GRL GM:GMB GN:GIN GP:GLP GQ:GNQ GR:GRC GS:SGS GT:GTM GU:GUM GW:GNB GY:GUY HK:HKG HM:HMD HN:HND HR:HRV HT:HTI HU:HUN ID:IDN IE:IRL IL:ISR IM:IMN IN:IND IO:IOT IQ:IRQ IR:IRN IS:ISL IT:ITA JE:JEY JM:JAM JO:JOR JP:JPN KE:KEN KG:KGZ KH:KHM KI:KIR KM:COM KN:KNA KP:PRK KR:KOR KW:KWT KY:CYM KZ:KAZ LA:LAO LB:LBN LC:LCA LI:LIE LK:LKA LR:LBR LS:LSO LT:LTU LU:LUX LV:LVA LY:LBY MA:MAR MC:MCO MD:MDA ME:MNE MF:MAF MG:MDG MH:MHL MK:MKD ML:MLI MM:MMR MN:MNG MO:MAC MP:MNP MQ:MTQ MR:MRT MS:MSR MT:MLT MU:MUS MV:MDV MW:MWI MX:MEX MY:MYS MZ:MOZ NA:NAM NC:NCL NE:NER NF:NFK NG:NGA NI:NIC NL:NLD NO:NOR NP:NPL NR:NRU NU:NIU NZ:NZL OM:OMN PA:PAN PE:PER PF:PYF PG:PNG PH:PHL PK:PAK PL:POL PM:SPM PN:PCN PR:PRI PS:PSE PT:PRT PW:PLW PY:PRY QA:QAT RE:REU RO:ROU RS:SRB RU:RUS RW:RWA SA:SAU SB:SLB SC:SYC SD:SDN SE:SWE SG:SGP SH:SHN SI:SVN SJ:SJM SK:SVK SL:SLE SM:SMR SN:SEN SO:SOM SR:SUR SS:SSD ST:STP SV:SLV SX:SXM SY:SYR SZ:SWZ TC:TCA TD:TCD TF:ATF TG:TGO TH:THA TJ:TJK TK:TKL TL:TLS TM:TKM TN:TUN TO:TON TR:TUR TT:TTO TV:TUV TW:TWN TZ:TZA UA:UKR UG:UGA UM:UMI US:USA UY:URY UZ:UZB VA:VAT VC:VCT VE:VEN VG:VGB VI:VIR VN:VNM VU:VUT WF:WLF WS:WSM XK:XKX YE:YEM YT:MYT ZA:ZAF ZM:ZMB ZW:ZWE".split(" ").map(pair => pair.split(":"))
);

// Claude 地区回落白名单，参考 UnlockTests/model/model.go（2026-09-30）。
const CLAUDE_REGIONS = new Set("AL DZ AD AO AG AR AM AU AT AZ BS BH BD BB BE BZ BJ BT BO BA BW BR BN BG BF BI CV KH CM CA TD CL CO KM CG CR CI HR CY CZ DK DJ DM DO EC EG SV GQ EE SZ FJ FI FR GA GM GE DE GH GR GD GT GN GW GY HT HN HU IS IN ID IQ IE IL IT JM JP JO KZ KE KI KW KG LA LV LB LS LR LI LT LU MG MW MY MV MT MH MR MU MX FM MD MC MN ME MA MZ NA NR NP NL NZ NE NG MK NO OM PK PW PS PA PG PY PE PH PL PT QA RO RW KN LC VC WS SM ST SA SN RS SC SL SG SK SI SB ZA KR ES LK SR SE CH TW TJ TZ TH TL TG TO TT TN TR TM TV UG UA AE GB US UY UZ VU VA VN ZM ZW".split(" "));

// Gemini 网页地区判据：以 UnlockTests（e57504e7）为基础，香港按 Google 官方名单补充（2026-11-09）。
// https://support.google.com/gemini/answer/13575153?hl=en；此名单不用于 API 检测。
const GEMINI_REGIONS = new Set("AX AL DZ AS AD AO AI AQ AG AR AM AW AU AT AZ BH BD BB BE BZ BJ BM BT BO BA BW BR IO VG BN BG BF BI CV KH CM CA BQ KY CF TD CL CX CC CO KM CK CR CI HR CW CZ CD DK DJ DM DO EC EG SV GQ ER EE SZ ET FK FO FJ FI FR GF PF TF GA GE DE GH GI GR GL GD GP GU GT GG GN GW GY HT HM HN HK HU IS IN ID IQ IE IM IL IT JM JP JE JO KZ KE KI XK KW KG LA LV LB LS LR LY LI LT LU MG MW MY MV ML MT MH MQ MR MU YT MX FM MD MC MN ME MS MA MZ MM NA NR NP NL NC NZ NI NE NG NU NF MK MP NO OM PK PW PS PA PG PY PE PH PN PL PT PR QA CY CG RE RO RW BL SH KN LC MF PM VC WS SM ST SA SN RS SC SL SG SX SK SI SB SO ZA GS KR SS ES LK SD SR SJ SE CH TW TJ TZ TH BS GM TL TG TK TO TT TN TR TM TC TV VI UG UA AE GB US UM UY UZ VU VA VE VN WF EH YE ZM ZW".split(" "));

// 面板参数（脚本级解析一次，主流程与 checkGemini 共用）
let ARGS = {};

// Stash 保留独立服务卡片；通过一个定时脚本统一输出日志。
// 每个服务使用独立队列，收集器只记录已输出 ID，不清空正在写入的队列。
// 日志先暂存在内存，结束前由 finish 一次写入，避免每行读写整个队列。
class MediaLog {
  static PREFIX = "stash_media_check_log_v1:";
  static RUN_ID = Date.now().toString(36) + ":" + Math.random().toString(36).slice(2);
  static sequence = 0;
  static buffer = [];
  static flushed = false;

  // 汇总 / 定时检查的全部服务共用 summary 队列，一次运行就超过 60 行，按数次运行留量。
  static limit(service) {
    return service === "summary" ? 240 : 60;
  }

  static native(value) {
    try { console.log(value); } catch {}
  }

  static text(value) {
    if (typeof value === "string") return value;
    if (value instanceof Error) return value.message || String(value);
    try { return JSON.stringify(value) ?? String(value); } catch { return String(value); }
  }

  // 损坏的队列按空队列处理，下次写入时自动替换；存储本身不可用仍向上抛出。
  static readQueue(service) {
    const raw = $persistentStore.read(MediaLog.PREFIX + service);
    if (!raw) return [];
    let entries;
    try { entries = JSON.parse(raw); } catch { return []; }
    if (!Array.isArray(entries)) return [];
    return entries.filter(entry => entry && typeof entry.id === "string"
      && Number.isFinite(entry.time) && Math.abs(entry.time) <= 8640000000000000
      && typeof entry.text === "string").slice(-MediaLog.limit(service));
  }

  static log(...values) {
    let text;
    try { text = values.map(value => MediaLog.text(value)).join(" "); }
    catch { text = "[media-check] 日志内容无法格式化"; }
    // $done 之后才返回的回调已无法写入队列，直接输出。
    if (!IS_STASH || ARGS.log !== "shared" || ARGS.service === "logs" || MediaLog.flushed) {
      MediaLog.native(text);
      return;
    }
    try {
      const time = Date.now();
      MediaLog.buffer.push({
        id: `${time}:${MediaLog.RUN_ID}:${String(MediaLog.sequence++).padStart(6, "0")}`,
        time,
        text: text.slice(0, 2000)
      });
    } catch {
      MediaLog.native(text);
    }
  }

  // 每次运行只读写一次队列；写入失败时改为原生日志，不丢弃本次记录。
  static flush() {
    const pending = MediaLog.buffer;
    MediaLog.buffer = [];
    MediaLog.flushed = true;
    if (!pending.length) return;
    try {
      const service = Object.prototype.hasOwnProperty.call(SERVICES, ARGS.service)
        ? ARGS.service : "summary";
      const entries = MediaLog.readQueue(service).concat(pending).slice(-MediaLog.limit(service));
      if ($persistentStore.write(JSON.stringify(entries), MediaLog.PREFIX + service) === false) {
        throw new Error("日志存储写入失败");
      }
    } catch {
      for (const entry of pending) MediaLog.native(entry.text);
    }
  }

  static collect() {
    const pending = [];
    const queues = [];
    for (const service of [...Object.keys(SERVICES), "summary"]) {
      try {
        const entries = MediaLog.readQueue(service);
        const ackKey = MediaLog.PREFIX + "ack:" + service;
        const ack = $persistentStore.read(ackKey);
        // 损坏的确认记录视为未输出：重新输出一次并在本轮覆盖。
        let previous = null;
        try { previous = JSON.parse(ack || "[]"); } catch {}
        const seen = new Set(Array.isArray(previous) ? previous : []);
        for (const entry of entries) {
          if (!seen.has(entry.id)) pending.push({ ...entry, service });
        }
        const ids = entries.map(entry => entry.id);
        if (!Array.isArray(previous) || ids.some(id => !seen.has(id)) || seen.size !== ids.length) queues.push({ ackKey, ids });
      } catch {
        MediaLog.native(`[media-check][${service}] 无法读取日志队列`);
      }
    }
    pending.sort((a, b) => a.time - b.time || a.id.localeCompare(b.id));
    for (const entry of pending) {
      MediaLog.native(`[${new Date(entry.time).toISOString()}][${entry.service}] ${entry.text}`);
    }
    for (const queue of queues) {
      try {
        if ($persistentStore.write(JSON.stringify(queue.ids), queue.ackKey) === false) {
          throw new Error("日志确认写入失败");
        }
      } catch {
        MediaLog.native("[media-check] 无法记录日志确认，下次可能重复输出");
      }
    }
  }
}

/**
 * 解锁状态变化推送（notify=true）：与上次快照对比，变化合并为一条通知
 * 超时/错误视为未知态：不通知也不更新该服务基线，避免网络抖动刷屏
 * 首次运行仅记录基线
 */
function notifyUnlockChanges(services) {
  // 保留两端既有记录；各 Stash Tile 单独保存，避免并发写入互相覆盖。
  const scope = ARGS.service && ARGS.service !== "all" ? ":" + ARGS.service : "";
  const group = JSON.stringify([ARGS.notifykey || "home", ARGS.proxy || "routing"]);
  const key = IS_STASH ? "stash_media_check_notify_v1:" + group + scope
    : (!ARGS.notifykey && !ARGS.proxy ? "mediaCheckNotifyState"
      : "mediaCheckNotifyState:" + encodeURIComponent(group));
  const stored = $persistentStore.read(key);
  let prev = {};
  try { prev = JSON.parse(stored) || {}; } catch (e) {}
  if (!prev || typeof prev !== "object" || Array.isArray(prev)) prev = {};
  const next = { ...prev };
  // 仅地区代码参与地区比较。OK、Premium、Web Only 等仍用于面板展示。
  const regionOf = value => Utils.country(String(value || "").match(/^([A-Z]{2})(?:$| \|| \()/)?.[1]);
  const changes = [];
  services.forEach(s => {
    const st = s.result.status;
    if (st === STATUS.TIMEOUT || st === STATUS.ERROR) return;
    const avail = st === STATUS.OK || st === STATUS.COMING;
    const region = regionOf(s.result.region);
    const old = prev[s.name];
    const oldAvail = typeof old === "string" && old.startsWith("1:");
    const oldRegion = oldAvail ? regionOf(old.slice(2)) : "";
    next[s.name] = avail ? "1:" + (region || oldRegion) : "0";
    if (typeof old !== "string") return;
    if (!avail && oldAvail) changes.push(`🔴 ${s.name} 解锁失效`);
    else if (avail && !oldAvail) changes.push(`🟢 ${s.name} 已解锁${region ? `（${region}）` : ""}`);
    else if (avail && oldRegion && region && oldRegion !== region) {
      changes.push(`🔀 ${s.name} 区域变化 ${oldRegion} → ${region}`);
    }
  });
  // 基线未变时不重复写入；未检测或出错的服务保留原记录，不做清理。
  const serialized = JSON.stringify(next);
  if (serialized !== stored) $persistentStore.write(serialized, key);
  if (changes.length) $notification.post("🎬 解锁状态变化", "", changes.join("\n"));
}

// 显示图标和颜色配置
const ICONS = { SUCCESS: "🟢", WARNING: "🟡", COLORS: { SUCCESS: "#3CB371", WARNING: "#DAA520" } };

class Utils {
  /**
   * 发起 HTTP 请求（支持 GET/POST）
   * @param {Object} options - 请求配置 {url, method, headers, body, timeout, includeDefaultHeaders, autoRedirect}
   * @returns {Promise<{status: number, headers: Object, body: string}>}
   */
  static request(options) {
    return new Promise((resolve, reject) => {
      const { url, method = "GET", headers = {}, body = null, timeout = CONFIG.TIMEOUT,
        includeDefaultHeaders = true, autoRedirect = true } = options;
      const started = Date.now();
      const target = Utils.safeUrl(url);
      const finalHeaders = includeDefaultHeaders
        ? { "User-Agent": CONFIG.UA, "Accept-Language": "en", ...headers } : { ...headers };
      if (IS_STASH && ARGS.proxy) finalHeaders["X-Stash-Selected-Proxy"] = encodeURIComponent(ARGS.proxy);
      let settled = false;
      let timer;
      const settle = (error, value, phase = "callback") => {
        if (settled) return;
        settled = true;
        if (timer !== undefined && typeof clearTimeout === "function") clearTimeout(timer);
        // 先结束 Promise 再记录日志：settled 已置位，日志异常不能让请求永远挂起。
        if (error) {
          let failure;
          try {
            failure = new Error(Utils.errorMessage(error));
            if (error.status === 429) failure.status = 429;
          } catch (_) {}
          failure = failure || new Error("Unknown error");
          failure.phase = phase;
          reject(failure);
        } else resolve(value);
        try {
          if (error) MediaLog.log(`[HTTP] ${method} ${target}; 阶段=${phase}; 耗时=${Date.now() - started}ms; 错误类型=${typeof error}; ${Utils.errorDetails(error)}${phase === "callback" && typeof error === "string" ? "; 客户端未暴露底层错误链" : ""}`);
          else MediaLog.log(`[HTTP] ${method} ${target}; HTTP ${value.status}; 长度=${value.body.length}; 耗时=${Date.now() - started}ms`);
        } catch (_) {}
      };
      MediaLog.log(`[HTTP] ${method} ${target}; 开始请求; timeout=${timeout / 1000}s; auto-redirect=${autoRedirect}; auto-cookie=false; 请求头名称=${Object.keys(finalHeaders).join(",") || "无"}`);
      // Android Stash 可能没有 JS 计时器，此时依靠 HTTP 客户端自身的超时。
      // 有计时器的客户端继续保留 watchdog：JS 用毫秒，HTTP timeout 用秒。
      if (typeof setTimeout === "function") {
        timer = setTimeout(() => settle(new Error("Timeout"), null, "timeout"), timeout);
      }
      const cb = (error, response, data) => {
        if (settled) return;
        if (error) return settle(error);
        try {
          const status = Number(response && (response.status || response.statusCode));
          if (!status) return settle(new Error(response ? "Invalid Response: missing HTTP status" : "Invalid Response: missing response"), null, "response");
          // 限流页可能包含“地区不可用”等通用文案，不交给服务页解析器。
          if (status === 429 || status >= 500) return settle(Object.assign(new Error("HTTP " + status), { status }), null, "http");
          const normalizedHeaders = {};
          Object.entries(response.headers || {}).forEach(([key, value]) => {
            normalizedHeaders[key.toLowerCase()] = Array.isArray(value) ? value.join(", ") : String(value);
          });
          settle(null, { status, headers: normalizedHeaders, body: data == null ? "" : String(data),
            url: typeof response.url === "string" ? response.url : (typeof response.responseURL === "string" ? response.responseURL : "") });
        } catch (error) { settle(error, null, "response"); }
      };
      const request = { url, timeout: timeout / 1000, "auto-redirect": autoRedirect, "auto-cookie": false };
      if (Object.keys(finalHeaders).length) request.headers = finalHeaders;
      if (!IS_STASH && ARGS.proxy) request.policy = ARGS.proxy;
      if (body !== null) request.body = body;
      try {
        if (method === "POST") $httpClient.post(request, cb);
        else $httpClient.get(request, cb);
      } catch (error) { settle(error, null, "request"); }
    });
  }

  /**
   * 解析 argument 参数字符串（支持 URL 编码）
   * @param {string} argString - 参数字符串 (key1=value1&key2=value2)
   * @returns {Object} 解析后的参数对象
   */
  static parseArgs(argString) {
    const result = Object.create(null);
    const decode = value => {
      try { return decodeURIComponent(value); } catch { return value; }
    };
    const raw = String(argString || "");
    const split = IS_STASH ? raw.indexOf("&stash_options=") : -1;
    (split < 0 ? raw : raw.slice(0, split)).split("&").forEach(part => {
      const at = part.indexOf("=");
      if (at < 1) return;
      result[decode(part.slice(0, at)).trim()] = decode(part.slice(at + 1));
    });
    if (split >= 0) {
      try {
        const options = JSON.parse(raw.slice(split + "&stash_options=".length));
        for (const key of ["nfprice", "notify"]) {
          if (["string", "boolean"].includes(typeof options?.[key])) result[key] = String(options[key]);
        }
      } catch (_) {} // 旧版客户端未展开表单时使用静态默认参数。
    }
    ["nfprice", "notify", "viu"].forEach(key => {
      if (result[key] !== undefined) result[key] = result[key].trim().toLowerCase();
    });
    return result;
  }

  static safeUrl(url) {
    return String(url || "").split(/[?#]/, 1)[0].replace(/((?:https?:)?\/\/)[^/@\s]+@/gi, "$1[redacted]@")
      .replace(/[\r\n\t]/g, " ");
  }

  // Stash 的原生错误可能是字符串或对象；只提取诊断字段，不记录正文、请求头或堆栈。
  static errorMessage(error, depth = 0, seen = new Set()) {
    if (typeof error === "function") return "Error function (not inspected)";
    if (!error || typeof error !== "object") return String(error || "Unknown error");
    if (seen.has(error)) return "[Circular error]";
    seen.add(error);
    const parts = [];
    for (const key of ["name", "message", "description", "localizedDescription", "NSLocalizedDescription", "code", "domain", "reason", "error", "cause", "source", "underlyingError", "NSUnderlyingError", "NSUnderlyingErrorKey"]) {
      try {
        const value = error[key];
        if (value == null || value === "" || typeof value === "function") continue;
        if (typeof value !== "object") parts.push(`${key}=${String(value)}`);
        else if (depth < 3) parts.push(`${key}=${Utils.errorMessage(value, depth + 1, seen)}`);
      } catch (_) {}
    }
    return parts.join("; ") || "Unknown error object";
  }

  static errorDetails(error) {
    let message = Utils.errorMessage(error);
    const apiKey = String(ARGS.geminiapikey || "");
    if (apiKey && !["0", "null", "undefined"].includes(apiKey.toLowerCase())) {
      for (const secret of [apiKey, encodeURIComponent(apiKey)]) message = message.split(secret).join("[redacted]");
    }
    return message.replace(/(?:https?:)?\/\/[^\s"'<>]+/gi, url => Utils.safeUrl(url))
      .replace(/\b(?:proxy-)?authorization["']?\s*[:=]\s*["']?(?:bearer|basic)\s+[^\s;,"'}]+/gi, "[redacted]")
      .replace(/\b(?:api[_-]?key|key|token|authorization|cookie)["']?\s*[:=]\s*["']?[^\s;,"'}]+/gi, "[redacted]")
      .replace(/[\r\n\t]+/g, " ").slice(0, 1000);
  }

  static runtimeDetails() {
    const script = typeof $script === "object" && $script ? $script : {};
    const value = v => v == null || v === "" ? "未提供" : Utils.errorDetails(String(v));
    const route = ARGS.proxy ? `脚本指定策略=${value(ARGS.proxy)}`
      : IS_STASH && ARGS.mode === "collapsed" ? "线路=客户端所选节点/当前分流，脚本未指定策略"
      : "线路=当前分流，脚本未指定策略";
    return `客户端=${IS_STASH ? "Stash" : "Surge"}; 版本=${value(ENV[IS_STASH ? "stash-version" : "surge-version"])}; 构建=${value(ENV[IS_STASH ? "stash-build" : "surge-build"])}; 系统=${value(ENV.system)}; 脚本=${value(script.name)}; 类型=${value(script.type)}; 模式=${value(ARGS.mode)}; ${route}`;
  }

  static errorResult(error) {
    if (error?.status === 429) return { ...this.createResult(STATUS.ERROR, "Error"), reason: "rate-limit" };
    const message = Utils.errorMessage(error);
    return /\btimeout\b|timed.?out|超时/i.test(message) || (/NSURLErrorDomain/.test(message) && /code=-1001\b/.test(message))
      ? this.createResult(STATUS.TIMEOUT, "Timeout")
      : this.createResult(STATUS.ERROR, "Error");
  }


  // HTTP 错误、限流、验证页都属于未知；只让服务专属的明确限制进入 NO。
  static responseProblem(res) {
    if (this.isChallenge(res)) return { ...this.createResult(STATUS.ERROR, "Error"), reason: "challenge" };
    if (res.status < 200 || res.status >= 300 || !res.body.trim()) return this.createResult(STATUS.ERROR, "Error");
    return null;
  }

  static isChallenge(res) {
    // 普通页面也会加载 challenge-platform，不能仅因脚本路径出现就误判。
    return res.headers?.["cf-mitigated"] === "challenge" ||
      /<title>\s*(?:just a moment|attention required)|checking your browser|verify (?:that )?you are human/i.test(res.body) ||
      (res.status === 403 && /cf-chl|challenge-platform|__rd_verify_/i.test(res.body));
  }

  static country(code) {
    const value = String(code || "").trim().toUpperCase();
    if (Object.prototype.hasOwnProperty.call(COUNTRY_CODES, value)) return value;
    return Object.keys(COUNTRY_CODES).find(key => COUNTRY_CODES[key] === value) || "";
  }

  // Stash Android 不保证提供 atob / Buffer；只用标准 JS 解码网页内嵌配置。
  static decodeBase64(value) {
    const input = value.replace(/\s/g, "");
    if (!/^[A-Za-z0-9+/]*={0,2}$/.test(input) || input.length % 4 === 1) throw Error("Invalid base64");
    const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let bits = 0, buffer = 0, encoded = "";
    for (const c of input.replace(/=+$/, "")) {
      buffer = (buffer << 6) | alphabet.indexOf(c);
      bits += 6;
      if (bits >= 8) {
        bits -= 8;
        encoded += "%" + ((buffer >> bits) & 255).toString(16).padStart(2, "0");
      }
    }
    return decodeURIComponent(encoded);
  }

  static traceRegion(res) {
    return res?.status === 200 ? this.country(res.body.match(/^loc=([A-Z]{2})\s*$/m)?.[1]) : "";
  }

  static pageUrl(body) {
    const tags = body.match(/<(?:link|meta)\b[^>]*>/gi) || [];
    for (const tag of tags) {
      if (/\brel=["']canonical["']|\bproperty=["']og:url["']/i.test(tag)) {
        const url = tag.match(/\b(?:href|content)=["']([^"']+)/i)?.[1];
        if (url) return url;
      }
    }
    return "";
  }

  /**
   * 构建显示内容（不含服务名称）
   * @param {Object} result - 检测结果 {status, region}
   * @param {string} suffix - 额外信息（如价格）
   * @returns {string} 格式化的显示内容
   */
  static buildContent(result, suffix = "") {
    const statusMap = {
      [STATUS.OK]: result.region || "OK",
      [STATUS.COMING]: (result.region?.includes("(") || result.region?.includes(" ")) ? result.region : `${result.region || "N/A"} (Coming)`,
      [STATUS.FAIL]: !result.region || /^no$/i.test(result.region) ? "NO" : result.region,
      [STATUS.TIMEOUT]: "TO",
      [STATUS.ERROR]: !result.region || /^error$/i.test(result.region) ? "ER" : result.region
    };
    
    // FAIL 可显示服务返回的具体限制原因。
    const displayStatus = statusMap[result.status];
    
    return `${displayStatus}${suffix ? ` | ${suffix}` : ""}`;
  }

  static buildLine(name, result, suffix = "") {
    return `${name.padEnd(11)} ➟ ${this.buildContent(result, suffix)}`;
  }

  static createResult(status, region = "") {
    return { status, region };
  }


}

/**
 * 服务检测器 - 各平台解锁检测实现
 */
class ServiceChecker {
  /**
   * Netflix 解锁检测
   * 通过访问特定影片 ID 判断是否解锁，并获取地区代码
   * @returns {Promise<Object>} 检测结果
   */
  static async checkNetflix() {
    const probe = async id => {
      try {
        const res = await Utils.request({ url: `https://www.netflix.com/title/${id}` });
        if (/not available in your country|proxy or unblocker/i.test(res.body)) return { blocked: true };
        if (res.status === 404 || res.status === 410 || /Oh no!/.test(res.body)) return { available: false };
        const error = Utils.responseProblem(res);
        if (error) return { error };
        if (res.status !== 200) return { error: Utils.createResult(STATUS.ERROR, "Error") };
        const origin = res.headers["x-originating-url"] || "";
        const canonical = Utils.pageUrl(res.body);
        // 参考 UnlockTests：优先请求所在地区，避免语言菜单和 CDN 地区混入。
        const jsonRegion = res.body.match(/"requestCountry"\s*:\s*\{\s*"id"\s*:\s*"([a-z]{2})"/i)?.[1]
          || res.body.match(/"id"\s*:\s*"([a-z]{2})"[^}]*?"countryName"/i)?.[1]
          || res.body.match(/"geo"\s*:\s*\{[^}]*"country"\s*:\s*"([a-z]{2})"/i)?.[1]
          || res.body.match(/\bdata-country\s*=\s*["']([a-z]{2})["']/i)?.[1];
        const regionPath = (origin || canonical).match(/netflix\.com\/([a-z]{2})(?:-[a-z]+)?\/title\//i)?.[1];
        // /title/ 的来源头是明确的美国路径；没有地区证据时只显示 OK。
        const region = Utils.country(jsonRegion || regionPath) || (/^https?:\/\/www\.netflix\.com\/title\//i.test(origin) ? "US" : "");
        const titlePage = /<title>\s*Watch\b|"@type"\s*:\s*"(?:Movie|TVSeries|TVEpisode)"|"isPlayable"\s*:\s*true|property=["']og:video["']|data-uia=["']episodes["']|"playableVideo"\s*:/i.test(res.body)
          || origin.includes(`/title/${id}`);
        return titlePage ? { available: true, region } : { error: Utils.createResult(STATUS.ERROR, "Error") };
      } catch (error) { return { error: Utils.errorResult(error) }; }
    };
    // 两部非原创作品均明确不可用，才通过原创作品验证 Originals Only。
    for (const id of [81280792, 70143836]) {
      const result = await probe(id);
      if (result.blocked) return Utils.createResult(STATUS.FAIL, "NO");
      if (result.error) return result.error;
      if (result.available) return Utils.createResult(STATUS.OK, result.region || "OK");
    }
    const original = await probe(80197526);
    if (original.error) return original.error;
    return original.available
      ? Utils.createResult(STATUS.FAIL, original.region ? `${original.region} (Originals)` : "Originals Only")
      : Utils.createResult(STATUS.FAIL, "NO");
  }

  // 仅接受有效的 Premium 价格。空表和错误页均不可作为新数据；只在下载后校验一次。
  static netflixPrices(body) {
    try {
      const rows = JSON.parse(body);
      if (!Array.isArray(rows) || !rows.length) return null;
      const prices = new Map();
      for (const row of rows) {
        if (typeof row?.country_code !== "string" || !/^[A-Z]{2}$/.test(row.country_code) ||
            typeof row.currency !== "string" || !/^[A-Z]{3}$/.test(row.currency) ||
            !Array.isArray(row.plans) || prices.has(row.country_code)) return null;
        const plan = row.plans.find(p => p?.name === "premium" && Number.isFinite(p.price) && p.price > 0);
        if (!plan) return null;
        prices.set(row.country_code, plan.price + " " + row.currency);
      }
      return prices;
    } catch { return null; }
  }

  // 读取缓存中的 { 地区: "价格 货币" }；不再保存或重新解析上游的完整 JSON。
  static cachedNetflixPrices(prices) {
    if (!prices || typeof prices !== "object" || Array.isArray(prices)) return null;
    const entries = Object.entries(prices);
    if (!entries.length || entries.some(([region, price]) =>
      !/^[A-Z]{2}$/.test(region) || typeof price !== "string" || !price)) return null;
    return new Map(entries);
  }

  // 与服务检测并行。缓存为 { ts, prices }；上游异常时不延长过期缓存的寿命。
  // 旧版键保存完整上游正文（约 167 KB），不再读取，成功更新后清空一次。
  static async fetchNetflixPrices() {
    const key = IS_STASH ? "stash_media_check_nf_prices_v2" : "media_check_nf_prices_v2";
    let cached;
    try { cached = JSON.parse($persistentStore.read(key)); } catch {}
    const previous = this.cachedNetflixPrices(cached?.prices);
    const age = Date.now() - cached?.ts;
    if (previous && Number.isFinite(cached.ts) && age >= 0 && age < 86400000) return previous;
    try {
      const res = await Utils.request({ url: "https://raw.githubusercontent.com/tompec/netflix-prices/main/data/latest.json", timeout: 2000 });
      const fresh = res.status === 200 && this.netflixPrices(res.body);
      if (!fresh) return previous;
      try {
        $persistentStore.write(JSON.stringify({ ts: Date.now(), prices: Object.fromEntries(fresh) }), key);
        const legacy = IS_STASH ? "stash_media_check_nf_prices_v1" : "media_check_nf_prices";
        if ($persistentStore.read(legacy)) $persistentStore.write("", legacy);
      } catch {}
      return fresh;
    } catch { return previous; }
  }

  static async getNetflixPrice(pricesPromise, region) {
    const prices = await pricesPromise;
    return prices?.get(region) || "";
  }

  /**
   * Disney+ 解锁检测
   * 所有地区共用主页与 API 检测，不按地区名单特殊分类
   * @returns {Promise<Object>} 检测结果
   */
  static async checkDisney() {
    const home = Utils.request({ url: "https://www.disneyplus.com/" }).catch(error => ({ error }));
    const api = Utils.request({
      url: "https://disney.api.edge.bamgrid.com/graph/v1/device/graphql", method: "POST",
      headers: { "Authorization": "ZGlzbmV5JmJyb3dzZXImMS4wLjA.Cu56AgSfBTDag5NiRA81oLHkDZfu5L3CKadnefEAY84", "Content-Type": "application/json" },
      body: JSON.stringify({
        query: 'mutation registerDevice($input: RegisterDeviceInput!) { registerDevice(registerDevice: $input) { grant { grantType assertion } } }',
        variables: { input: { applicationRuntime: 'chrome', attributes: { browserName: 'chrome', browserVersion: CONFIG.CHROME_VERSION, operatingSystem: 'macintosh', operatingSystemVersion: '10.15.7' }, deviceFamily: 'browser', deviceLanguage: 'en', deviceProfile: 'macosx' } }
      })
    }).catch(error => ({ error }));
    // 两项并行发出；API 结果明确时直接返回，主页只作兜底，不拖慢结果。
    const apiRes = await api;
    let apiProblem = apiRes.error ? Utils.errorResult(apiRes.error) : Utils.responseProblem(apiRes);
    if (!apiRes.error && /forbidden-location|unsupported_country/i.test(apiRes.body)) return Utils.createResult(STATUS.FAIL, "NO");
    if (!apiProblem) {
      try {
        const data = JSON.parse(apiRes.body);
        const session = data?.extensions?.sdk?.session;
        if (!data.errors && (session?.inSupportedLocation === true || session?.inSupportedLocation === "true")) {
          return Utils.createResult(STATUS.OK, Utils.country(session?.location?.countryCode) || "OK");
        }
        if (!data.errors && (session?.inSupportedLocation === false || session?.inSupportedLocation === "false")) {
          return Utils.createResult(STATUS.FAIL, "NO");
        }
      } catch (_) {}
      apiProblem = Utils.createResult(STATUS.ERROR, "Error");
    }
    const homeRes = await home;
    if (!homeRes.error) {
      if (/Sorry, Disney\+ is not available/i.test(homeRes.body)) return Utils.createResult(STATUS.FAIL, "NO");
      if (!Utils.responseProblem(homeRes)) {
        const region = Utils.country(homeRes.body.match(/Region:\s*([A-Za-z]{2})[\s\S]*?CNBL:\s*[12]/)?.[1]);
        if (region) return Utils.createResult(STATUS.OK, region);
      }
    }
    return apiProblem || Utils.createResult(STATUS.ERROR, "Error");
  }

  /**
   * HBO Max 解锁检测
   * 兼容旧版 userCountry / isUserOutOfRegion，以及新版 geoData 与 countryCode Cookie。
   * 新版地区、territory、locale 和有效期判据来自官网地区跳转脚本：
   * https://www.hbomax.com/dotcom/js/geo-redirect-34b1fb1d18.js
   * 只读取明确的页面配置和本次响应 Cookie，避免误取导航菜单中的地区。
   * HTTP 异常、缺失字段及页面解析失败属于未知状态，不代表地区受限。
   * JP / CA / KR 保留第三方平台提示；此检测不验证账号播放或第三方平台解锁。
   * @returns {Promise<Object>} 检测结果
   */
  static async checkHBOMax() {
    const unknown = reason => {
      MediaLog.log("[media-check][HBO Max] " + reason);
      return Utils.createResult(STATUS.ERROR, "Error");
    };
    const unavailable = region => {
      const partners = { JP: "U-NEXT", CA: "Crave", KR: "Coupang Play" };
      return Object.prototype.hasOwnProperty.call(partners, region)
        ? Utils.createResult(STATUS.COMING, `${region} (${partners[region]})`)
        : Utils.createResult(STATUS.FAIL, "NO");
    };
    try {
      const res = await Utils.request({ url: "https://www.hbomax.com/" });
      if (res.status !== 200) return unknown("HTTP " + res.status);
      const match = res.body.match(/<script\b[^>]*\bid\s*=\s*["']__NEXT_DATA__["'][^>]*>([\s\S]*?)<\/script\s*>/i);
      if (!match) return unknown("Missing page data");
      let page;
      try { page = JSON.parse(match[1])?.props?.pageProps; }
      catch { return unknown("Invalid page data"); }
      if (!page || page.isCMSErrorPage === true) return unknown("Unavailable page data");

      const region = typeof page.userCountry === "string" ? page.userCountry.trim().toUpperCase() : "";
      const hasRegion = /^[A-Z]{2}$/.test(region);
      const outOfRegion = page.isUserOutOfRegion;
      if (outOfRegion === true) return unavailable(hasRegion ? region : "");
      if (outOfRegion === false) {
        if (!hasRegion) return unknown("Missing user country");
        return Utils.createResult(STATUS.OK, region);
      }

      // 新页面把站点地区配置序列化到 geoData；它本身不包含访问者国家。
      if (typeof page.geoData !== "string") return unknown("Missing availability flag");
      let geo;
      try { geo = JSON.parse(page.geoData); }
      catch { return unknown("Invalid geoData JSON"); }
      const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
      const brand = geo?.brand, locales = geo?.pageLocales;
      const countryMap = value => record(value) && Object.values(value).every(countries =>
        Array.isArray(countries) && countries.every(country => typeof country === "string" && /^[a-z]{2}$/.test(country)));
      if (!record(brand?.defaultLang) || !countryMap(brand?.region) || !Object.keys(brand.region).length
        || !countryMap(brand?.territory) || !record(locales) || !Array.isArray(locales.availableLocales)
        || !locales.availableLocales.every(locale => typeof locale === "string")
        || typeof locales.canBeOutOfRegion !== "boolean" || typeof locales.pathname !== "string") {
        return unknown("Invalid geoData configuration");
      }

      // Cookie 由本次官网响应提供；不使用 cookie jar、静态国家列表或其它服务的地区。
      const cookies = Array.from((res.headers["set-cookie"] || "").matchAll(
        /(?:^|[,\r\n])\s*countryCode=([^;,\s]*)/g), match => match[1]);
      if (!cookies.length || cookies.some(country => !/^[A-Za-z]{2}$/.test(country))
        || new Set(cookies.map(country => country.toLowerCase())).size !== 1) {
        return unknown("Missing or ambiguous countryCode response Cookie");
      }
      const viewerCountry = cookies[0].toUpperCase();
      const findCountry = (map, country) => Object.keys(map).find(key => map[key].includes(country));
      const routeCountry = findCountry(brand.territory, viewerCountry.toLowerCase()) || viewerCountry.toLowerCase();
      if (!/^[a-z]{2}$/.test(routeCountry)) return unknown("Invalid territory country");
      const language = brand.defaultLang[routeCountry] || "en";
      if (typeof language !== "string" || !/^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$/i.test(language)) {
        return unknown("Invalid country language");
      }
      const locale = `${routeCountry}/${language.toLowerCase()}`;
      const inBrandRegion = findCountry(brand.region, routeCountry) !== undefined;
      const geoUnavailable = /^\/geo-availability(?:\/|$)/.test(locales.pathname);
      MediaLog.log(`[media-check][HBO Max] geoData; 访问地区=${viewerCountry}; 路由地区=${routeCountry}; locale=${locale}; 品牌地区=${inBrandRegion}`);
      // 官网明确将品牌地区之外的访问者导向 /geo-availability。
      if (!inBrandRegion || geoUnavailable) return unavailable(viewerCountry);

      if (!locales.availableLocales.includes(locale)) return unknown("Missing viewer locale");
      if (locales.windows != null && !record(locales.windows)) return unknown("Invalid locale windows");
      const window = locales.windows?.[locale];
      if (window != null) {
        if (!Array.isArray(window) || window.length > 2
          || window.some(value => value != null && typeof value !== "string")) return unknown("Invalid locale window");
        const start = window[0] ? Date.parse(window[0]) : 0;
        const end = window[1] ? Date.parse(window[1]) : Infinity;
        if (Number.isNaN(start) || Number.isNaN(end)) return unknown("Invalid locale window dates");
        if (Date.now() < start || Date.now() > end) return unknown("Viewer locale outside publication window");
      }
      return Utils.createResult(STATUS.OK, viewerCountry);
    } catch (error) {
      return Utils.errorResult(error);
    }
  }

  /**
   * Prime Video 解锁检测
   * 参考 lmc999/RegionRestrictionCheck 与 UnlockTests：页面的 currentTerritory 为访问地区，
   * isServiceRestricted 表示该地区未提供服务；Amazon 验证页属于未知，不判为受限。
   * @returns {Promise<Object>} 检测结果
   */
  static async checkPrimeVideo() {
    try {
      const res = await Utils.request({ url: "https://www.primevideo.com/" });
      if (/isServiceRestricted/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
      const issue = Utils.responseProblem(res);
      if (issue) return issue;
      const region = Utils.country(res.body.match(/"currentTerritory"\s*:\s*"([a-z]{2})"/i)?.[1]);
      if (!region) return Utils.createResult(STATUS.ERROR, "Error");
      // UnlockTests 同样把这些受制裁或未开放地区视为不可用。
      return ["CN", "CU", "IR", "KP", "SY"].includes(region)
        ? Utils.createResult(STATUS.FAIL, "NO") : Utils.createResult(STATUS.OK, region);
    } catch (error) { return Utils.errorResult(error); }
  }

  /**
   * Apple TV（原 Apple TV+）解锁检测
   * tv.apple.com 按访问 IP 下发 geo Cookie，并在首页使用该地区的 storefront。
   * 地区未开放 Apple TV 时（如 CN、IR），访问 tv.apple.com/<地区> 会重定向回首页。
   * @returns {Promise<Object>} 检测结果
   */
  static async checkAppleTV() {
    try {
      const home = await Utils.request({ url: "https://tv.apple.com/" });
      const issue = Utils.responseProblem(home);
      if (issue) return issue;
      const region = Utils.country(home.headers["set-cookie"]?.match(/\bgeo=([a-z]{2})\b/i)?.[1]);
      if (!region) return Utils.createResult(STATUS.ERROR, "Error");
      const storefront = home.body.match(/"storefront"\s*:\s*"([a-z]{2})"/i)?.[1]?.toUpperCase();
      if (storefront === region) return Utils.createResult(STATUS.OK, region);
      // 首页未落到本地 storefront 时再确认该地区页面是否存在。
      const page = await Utils.request({ url: `https://tv.apple.com/${region.toLowerCase()}`, autoRedirect: false });
      if (page.status >= 300 && page.status < 400) return Utils.createResult(STATUS.FAIL, "NO");
      const pageIssue = Utils.responseProblem(page);
      if (pageIssue) return pageIssue;
      return new RegExp(`"storefront"\\s*:\\s*"${region}"`, "i").test(page.body)
        ? Utils.createResult(STATUS.OK, region) : Utils.createResult(STATUS.ERROR, "Error");
    } catch (error) { return Utils.errorResult(error); }
  }

  /**
   * YouTube Premium 解锁检测
   * 参考 RegionRestrictionCheck 的明确可用性标记；未知时回落
   * @returns {Promise<Object>} 检测结果
   */
  static async checkYoutube() {
    let unknown = Utils.createResult(STATUS.ERROR, "Error");
    // 通常一次请求即可；仅未知/异常时用最小同意 Cookie 重试，失败不覆盖有效结果。
    // 限流或超时不再重试：线路不通时避免再等一个完整超时。
    for (const headers of [{}, { Cookie: "SOCS=CAI" }]) {
      try {
        const res = await Utils.request({ url: "https://www.youtube.com/premium", headers });
        if (/premium is not available in your country/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
        const issue = Utils.responseProblem(res);
        if (issue) { unknown = issue; continue; }
        if (res.body.includes("www.google.cn")) return Utils.createResult(STATUS.FAIL, "NO");
        if (/ad-free|premiumPurchaseButton|purchaseButtonOverride|manageSubscriptionButton|Start trial/i.test(res.body)) {
          const region = Utils.country(res.body.match(/"(?:countryCode|contentRegion|INNERTUBE_CONTEXT_GL)"\s*:\s*"([A-Z]{2})"/)?.[1]);
          return Utils.createResult(STATUS.OK, region || "Premium");
        }
      } catch (error) {
        unknown = Utils.errorResult(error);
        if (unknown.reason === "rate-limit" || unknown.status === STATUS.TIMEOUT) return unknown;
      }
    }
    return unknown;
  }

  /**
   * Spotify 解锁检测
   * @returns {Promise<Object>} 检测结果
   */
  static async checkSpotify() {
    try {
      // 参考 oneclickvirt/UnlockTests：优先读取播放器实际 market，不匹配语言菜单。
      const res = await Utils.request({ url: "https://open.spotify.com/" });
      if (/not (?:yet )?available in (?:your|this) country/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
      const issue = Utils.responseProblem(res);
      if (issue) return issue;
      const encoded = res.body.match(/<script\b[^>]*\bid=["']appServerConfig["'][^>]*>([^<]+)<\/script>/i)?.[1];
      if (encoded) {
        try {
          const region = Utils.country(JSON.parse(Utils.decodeBase64(encoded)).market);
          if (region) return Utils.createResult(STATUS.OK, region);
        } catch (_) {}
      }
      // 页面结构变动时只用 canonical / og:url 回落，忽略 alternate 与页脚链接。
      const premium = await Utils.request({ url: "https://www.spotify.com/premium/" });
      if (/not (?:yet )?available in (?:your|this) country/i.test(premium.body)) return Utils.createResult(STATUS.FAIL, "NO");
      const fallbackIssue = Utils.responseProblem(premium);
      if (fallbackIssue) return fallbackIssue;
      const url = Utils.pageUrl(premium.body);
      const region = Utils.country(url.match(/^https:\/\/(?:www\.)?spotify\.com\/([a-z]{2})(?:-[a-z]{2,4})?\/(?:premium(?:\/|$))?/i)?.[1]);
      if (region) return Utils.createResult(STATUS.OK, region);
      return Utils.createResult(STATUS.ERROR, "Error");
    } catch (error) { return Utils.errorResult(error); }
  }

  /**
   * ChatGPT 解锁检测
   * 参考 lmc999/RegionRestrictionCheck：单行区分可用地区 / Web Only / Mobile Only / NO
   * @returns {Promise<Object>} 检测结果
   */
  static async checkChatGPT() {
    const probe = async (url, headers, app = false) => {
      try {
        const res = await Utils.request({ url, headers });
        const blocked = /unsupported_country|disallowed isp|been blocked|blocked_why_headline/i.test(res.body)
          || (app && /\bVPN\b|"cf_details"\s*:\s*"[^"\n]*\([12]\)/i.test(res.body));
        if (blocked) return Utils.createResult(STATUS.FAIL, "NO");
        // App 探测根路径的通用 cf_details 不是地区/ISP 封锁证据。
        if (app && res.status === 403) {
          try {
            const data = JSON.parse(res.body);
            if (data.type === "dc" && /^Request is not allowed\. Please try again later\.?$/i.test(data.cf_details || "")) {
              return { ...Utils.createResult(STATUS.ERROR, "Error"), reason: "app-probe" };
            }
          } catch (_) {}
        }
        return Utils.responseProblem(res) || Utils.createResult(STATUS.OK);
      } catch (error) { return Utils.errorResult(error); }
    };
    const [web, app, trace] = await Promise.all([
      probe("https://api.openai.com/compliance/cookie_requirements", {
        "Authorization": "Bearer null", "Content-Type": "application/json",
        "Origin": "https://platform.openai.com", "Referer": "https://platform.openai.com/"
      }),
      probe("https://ios.chat.openai.com/", {}, true),
      Utils.request({ url: "https://chatgpt.com/cdn-cgi/trace", timeout: CONFIG.TRACE_TIMEOUT }).catch(() => null)
    ]);
    const region = Utils.traceRegion(trace);
    // 保留原地区检测口径；不把这个无需登录的探测地址当作真实 App 会话。
    if (web.status === STATUS.OK && app.reason === "app-probe" && region) {
      MediaLog.log("ChatGPT: generic App probe response; regional result from Web + trace (" + region + ")");
      return Utils.createResult(STATUS.OK, region);
    }
    if (web.status === STATUS.OK && app.status === STATUS.OK) return Utils.createResult(STATUS.OK, region || "OK");
    if (web.status === STATUS.FAIL && app.status === STATUS.FAIL) return Utils.createResult(STATUS.FAIL, "NO");
    if (web.status === STATUS.OK && app.status === STATUS.FAIL) return Utils.createResult(STATUS.COMING, "Web Only");
    if (web.status === STATUS.FAIL && app.status === STATUS.OK) return Utils.createResult(STATUS.COMING, "Mobile Only");
    // 未知不能冒充另一端已被限制，也不能显示完全可用。
    return [web, app].find(r => r.status === STATUS.ERROR || r.status === STATUS.TIMEOUT);
  }

  /**
   * Claude AI 解锁检测
   * login 可用性判断与 cdn-cgi/trace 地区码提取并发请求，仅在可用时采用地区码
   * @returns {Promise<Object>} 检测结果
   */
  static async checkClaude() {
    try {
      const [login, trace] = await Promise.all([
        Utils.request({ url: "https://claude.ai/login" }),
        Utils.request({ url: "https://claude.ai/cdn-cgi/trace", timeout: CONFIG.TRACE_TIMEOUT }).catch(() => null)
      ]);
      if (login.status === 451 || /app-unavailable-in-region/i.test(login.body)) return Utils.createResult(STATUS.FAIL, "NO");
      const region = Utils.traceRegion(trace);
      // 保留原来的地区检测口径：Cloudflare 浏览器挑战不等于地区不支持。
      // 仅在 trace 确认受支持地区时回落；未知 403、限流和地区限制仍不算通过。
      if ((login.status === 403 || login.status === 200) && Utils.isChallenge(login) && CLAUDE_REGIONS.has(region)) {
        MediaLog.log("Claude: browser challenge; regional result from trace (" + region + ")");
        return Utils.createResult(STATUS.OK, region);
      }
      return Utils.responseProblem(login) || Utils.createResult(STATUS.OK, region || "OK");
    } catch (error) { return Utils.errorResult(error); }
  }

  // 香港网页已开放，API 官方地区名单仍未包含香港；注记不代表发起了 API 探测。
  // https://ai.google.dev/gemini-api/docs/available-regions
  static geminiWebResult(region) {
    return Utils.createResult(STATUS.OK, region === "HK" ? "HK | API: NO" : region || "OK");
  }

  /**
   * Gemini 解锁检测
   * Stash iOS：首页最多 2 秒，未知结果转匿名兜底，共用 6 秒预算。
   * 不覆盖明确地区限制；其他客户端保留原方案。
   * @returns {Promise<Object>} 检测结果
   */
  static async checkGemini() {
    if (!IS_STASH || !/^ios(?:\b|\d)/i.test(String(ENV.system || "").trim())) return this.checkGeminiPrimary();
    const started = Date.now(), deadline = started + 6000;
    // 每个请求使用剩余预算；系统暂停 JS 调度时，实际墙钟耗时仍可能超过预算。
    try {
      const primary = await this.checkGeminiPrimary(started + 2000);
      if (primary.reason === "rate-limit") return primary;
      if (![STATUS.ERROR, STATUS.TIMEOUT].includes(primary.status) && primary.reason !== "unrecognized-homepage") return primary;
      MediaLog.log(`[Gemini v${CONFIG.VERSION}] 首页未确认（${primary.region}），启用 Stash iOS 匿名兜底；剩余预算=${Math.max(0, deadline - Date.now())}ms；免登录、免密钥，仅发送随机校验词`);
      const fallback = await this.checkGeminiAnonymous(deadline);
      if (fallback.status === STATUS.OK || fallback.reason === "rate-limit") return fallback;
      if (fallback.status === STATUS.TIMEOUT) {
        MediaLog.log(`[Gemini v${CONFIG.VERSION}] 匿名回复超时，未确认可用`);
        return fallback;
      }
      MediaLog.log(`[Gemini v${CONFIG.VERSION}] 匿名兜底未确认可用，保留原结果：${primary.region}`);
      return primary;
    } finally {
      MediaLog.log(`[Gemini v${CONFIG.VERSION}] Stash iOS 检测结束；总耗时=${Date.now() - started}ms；预算=6000ms`);
    }
  }

  // 一次首页及可选 API；正常首页独立判断支持地区，并兼容旧版可用标记。
  // 无匹配的正常首页沿用 NO；Stash iOS 仍可用匿名回复继续确认。
  // 仅 Stash iOS 传入短时限，为已实测的匿名兜底保留预算。
  static async checkGeminiPrimary(deadline) {
    let unknown = Utils.createResult(STATUS.ERROR, "Error");
    const logError = (stage, error) => {
      MediaLog.log(`[Gemini v${CONFIG.VERSION}] ${stage}失败；阶段=${error?.phase || "parse"}；${Utils.errorDetails(error)}`);
      return Utils.errorResult(error);
    };
    try {
      const timeout = deadline === undefined ? CONFIG.TIMEOUT : deadline - Date.now();
      if (timeout <= 0) return Utils.createResult(STATUS.TIMEOUT, "Timeout");
      const res = await Utils.request({ url: "https://gemini.google.com", timeout });
      MediaLog.log(`[Gemini v${CONFIG.VERSION}] 首页: HTTP ${res.status}; 长度=${res.body.length}`);
      if (/unsupported_country|not (?:currently )?available in (?:your|this) (?:country|region)/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
      const issue = Utils.responseProblem(res);
      if (issue) unknown = issue;
      else {
        const region = Utils.country(res.body.match(/,\s*2,\s*1,\s*200,\s*"([A-Z]{2,3})"/)?.[1]);
        const available = /456(?:31641|17354),\s*null,\s*true/.test(res.body);
        const supported = res.status === 200 && GEMINI_REGIONS.has(region);
        MediaLog.log(`[Gemini v${CONFIG.VERSION}] 首页判据：地区=${region || "未取得"}; 支持地区=${supported}; 可用标记=${available}`);
        if (supported || available) {
          return this.geminiWebResult(region);
        }
        if (res.status === 200) unknown = { ...Utils.createResult(STATUS.FAIL, "NO"), reason: "unrecognized-homepage" };
      }
    } catch (error) { unknown = logError("首页", error); }
    // 首页限流或超时后不再追加 API 探测；API 仅用于首页已返回但未能确认的情况。
    if (unknown.reason === "rate-limit" || unknown.status === STATUS.TIMEOUT) return unknown;
    const apiKey = (ARGS.geminiapikey || "").trim();
    if (apiKey && !["0", "null", "undefined"].includes(apiKey.toLowerCase()) && !/[{}]/.test(apiKey)) {
      const timeout = deadline === undefined ? CONFIG.TIMEOUT : deadline - Date.now();
      if (timeout <= 0) return unknown;
      try {
        const res = await Utils.request({ url: `https://generativelanguage.googleapis.com/v1beta/models?key=${encodeURIComponent(apiKey)}`, timeout });
        MediaLog.log(`[Gemini v${CONFIG.VERSION}] API: HTTP ${res.status}; 长度=${res.body.length}`);
        if (/user location is not supported|unsupported_country/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
        if (/key not valid|api_key_invalid/i.test(res.body)) return Utils.createResult(STATUS.ERROR, "Invalid Key");
        const issue = Utils.responseProblem(res);
        if (issue) return issue;
        if (res.status === 200 && Array.isArray(JSON.parse(res.body).models)) return Utils.createResult(STATUS.OK, "OK");
      } catch (error) { unknown = logError("API", error); }
    }
    return unknown;
  }

  /**
   * Stash iOS 3.6.0 (1316) 已实测：首页 SendRequest，但这两个匿名 RPC 可用。
   * 怀疑是脚本客户端的响应头大小限制：独立 HTTP/2 实验中首页头约 26 KB，
   * CSP 单项约 19.8 KB；16 KB 头列表限制失败，64 KB 成功。RPC 头约 2.7 KB。
   * 这是可能原因，未确认 Stash 内部上限，不能据此断言其固定限制为 16 KB。
   * 旁证：https://github.com/xtekky/gpt4free/blob/5dc5e7a2e10ce2915ae24d4c01d208eb2867f207/g4f/Provider/needs_auth/Gemini.py#L83
   * 请求/回复协议：https://github.com/OEvortex/llm4free/blob/ee00a7a0621dd8efdb23681bad514a49365279a2/llm4free/llm/gemini.py#L164
   * 地区 RPC：https://github.com/Leechael/gemini-web-cli/blob/93ed70f8c9d782be8eb333c7eeec3f0daae13b9c/internal/client/protocol/rpcs/get_user_location.go
   * 只验证匿名基础文本回复，不代表登录账号、App 或全部模型可用。地区仅用于
   * 显示，不是出口 IP；HTTP 200、地区、配额或请求回显均不能替代本次真实回复。
   * 无需主页初始化、Cookie、at 或账号接口；不读写成功缓存。
   */
  static async checkGeminiAnonymous(deadline) {
    const origin = "https://gemini.google.com";
    const token = "CHECK_" + Math.floor(Math.random() * 0x100000000).toString(16).padStart(8, "0").toUpperCase();
    const log = text => MediaLog.log(`[Gemini v${CONFIG.VERSION}] 匿名兜底：${text}`);
    const framesOf = res => {
      if (!res || res.status !== 200 || Utils.responseProblem(res) || res.body.length > 524288) return [];
      const frames = [];
      // Google XSSI 前缀和长度行不属于 JSON 帧；只解析数据，不执行服务器脚本。
      for (const line of res.body.split(/\r?\n/)) {
        if (!line.trim().startsWith("[[")) continue;
        try {
          const chunk = JSON.parse(line);
          if (Array.isArray(chunk)) frames.push(...chunk.filter(frame => Array.isArray(frame) && frame[0] === "wrb.fr"));
        } catch (_) {}
      }
      return frames;
    };
    let replyFailure;
    const request = async (stage, path, payload, headers = {}, limit = 6000) => {
      try {
        const timeout = Math.min(limit, deadline - Date.now());
        if (timeout <= 0) throw new Error("Timeout");
        return await Utils.request({
          url: origin + path, method: "POST", timeout, autoRedirect: false, includeDefaultHeaders: false,
          headers: { "Content-Type": "application/x-www-form-urlencoded;charset=utf-8", ...headers },
          body: "f.req=" + encodeURIComponent(JSON.stringify(payload))
        });
      } catch (error) {
        if (stage === "匿名回复") replyFailure = Utils.errorResult(error);
        log(`${stage}失败；${Utils.errorDetails(error)}`);
        return null;
      }
    };

    const input = Array(97).fill(null);
    input[0] = ["Reply with exactly " + token + " and nothing else.", 0, null, [], null, null, 0];
    input[1] = ["en"];
    input[2] = ["", "", "", null, null, null, null, null, null, ""];
    const fields = { 6:[1], 7:1, 10:1, 11:0, 17:[[0]], 18:0, 27:1, 30:[4], 41:[1], 53:0, 61:[], 68:2, 79:1, 80:1, 91:0, 96:1 };
    for (const key of Object.keys(fields)) input[Number(key)] = fields[key];
    input[59] = "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, c => {
      const r = Math.floor(Math.random() * 16);
      return (c === "x" ? r : (r & 3) | 8).toString(16);
    }).toUpperCase();
    // 两项沿当前分流/所选节点并行发出，使用剩余总预算；地区最多等待 1.5 秒。
    const [reply, geo] = await Promise.all([
      request("匿名回复", "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate?hl=en&rt=c&_reqid=" + (Date.now() % 1000000),
        [null, JSON.stringify(input)], { Referer: origin + "/", "X-Same-Domain": "1" }),
      request("地区查询", "/_/BardChatUi/data/batchexecute?rpcids=K4WWud&hl=en&rt=c&source-path=%2Fapp",
        [[["K4WWud", JSON.stringify([[0], ["en-US"]]), null, "generic"]]], {}, 1500)
    ]);
    let candidates = 0, matched = false;
    const frames = framesOf(reply), errors = [];
    for (const frame of frames) {
      if (Array.isArray(frame[5])) errors.push(...frame[5].filter(Number.isInteger));
      if (frame[1] !== null || typeof frame[2] !== "string") continue;
      try {
        const data = JSON.parse(frame[2]);
        if (!Array.isArray(data) || !Array.isArray(data[4])) continue;
        for (const candidate of data[4]) {
          if (!Array.isArray(candidate) || typeof candidate[0] !== "string" || !/^rc_[a-zA-Z0-9_-]+$/.test(candidate[0]) ||
              !Array.isArray(candidate[1]) || typeof candidate[1][0] !== "string") continue;
          candidates++;
          if (candidate[1][0].trim() === token) matched = true;
        }
      } catch (_) {}
    }
    log(`wrb.fr=${frames.length}; 候选回复=${candidates}; 本次校验词匹配=${matched}; RPC错误码=${errors.join(",") || "无"}`);
    if (!matched || errors.length) return replyFailure || Utils.createResult(STATUS.ERROR, "Error");

    let region = "";
    const locations = framesOf(geo).filter(frame => frame[1] === "K4WWud");
    if (locations.length === 1 && typeof locations[0][2] === "string" && !locations[0][5]?.length) {
      try {
        const data = JSON.parse(locations[0][2]), row = Array.isArray(data) && data[0];
        if (Array.isArray(row) && row[1] === "SWML_DESCRIPTION_FROM_YOUR_INTERNET_ADDRESS" &&
            typeof row[0] === "string" && row[0].length <= 160) {
          const name = row[0].split(",").pop().trim();
          // Washington, USA / United States；只匹配确切国家名或 ISO 码，不从城市猜地区。
          region = Utils.country(name) || ({ "united states": "US", "united states of america": "US", "united kingdom": "GB", "uk": "GB", "hong kong": "HK" })[name.toLowerCase()] || "";
          if (!region && typeof Intl !== "undefined" && typeof Intl.DisplayNames === "function") {
            const names = new Intl.DisplayNames(["en"], { type: "region" });
            region = Object.keys(COUNTRY_CODES).find(code => names.of(code).toLowerCase() === name.toLowerCase()) || "";
          }
        }
      } catch (_) {}
    }
    log(`匿名文本回复验证成功；地区=${region || "未知"}；地区仅用于显示`);
    return { ...this.geminiWebResult(region), reason: "anonymous-text" };
  }


  /** 参考 oneclickvirt/UnlockTests/transnation/MetaAI.go，保留 AJAX 协议判据。
   * 403 及验证页不直接算可用；主页需要明确标记，地区查询不影响可用性。
   */
  static async checkMetaAI() {
    const parseHome = res => {
      if (/GeoBlockedErrorRoot|not (?:yet )?available in (?:your|this) country/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
      if (/AbraRateLimitedErrorRoot/.test(res.body)) return { ...Utils.createResult(STATUS.ERROR, "Error"), reason: "rate-limit" };
      const issue = Utils.responseProblem(res);
      if (issue) return issue;
      if (/AbraHomeRoot\.react|AbraHomeRootConversationQuery|HomeRootQuery|KadabraRootContainer/.test(res.body)) {
        const locale = res.body.match(/"code"\s*:\s*"(?:[a-z]{2}_)?([a-z]{2})"/i)?.[1];
        return Utils.createResult(STATUS.OK, Utils.country(locale) || "OK");
      }
      return Utils.createResult(STATUS.ERROR, "Error");
    };
    try {
      const ajax = await Utils.request({ url: "https://www.meta.ai/ajax", headers: { Accept: "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8" } });
      const parsed = parseHome(ajax);
      if (parsed.status === STATUS.FAIL || parsed.status === STATUS.OK || ["challenge", "rate-limit"].includes(parsed.reason)) return parsed;
      // 只有已核实的 401 登录要求可选查地区。普通 400/404 需回到 Meta AI 首页找可用证据。
      let authRequired = false;
      if (ajax.status === 401) {
        try { authRequired = JSON.parse(ajax.body).error === "Authentication required"; } catch (_) {}
      }
      if (authRequired) {
        let region = "";
        try {
          const legal = await Utils.request({ url: "https://www.meta.com/legal/", timeout: 1000 });
          if (!Utils.responseProblem(legal)) {
            const canonical = Utils.pageUrl(legal.body);
            region = [legal.url, canonical].map(url =>
              Utils.country(String(url || "").match(/meta\.com\/([a-z]{2})\/legal(?:\/|$)/i)?.[1])).find(Boolean) || "";
          }
        } catch (_) {}
        return Utils.createResult(STATUS.OK, region || "OK");
      }
      return parseHome(await Utils.request({ url: "https://www.meta.ai/" }));
    } catch (error) { return Utils.errorResult(error); }
  }

  /** 参考 oneclickvirt/UnlockTests/transnation/TikTok.go；回落时校验该次响应。 */
  static async checkTikTok() {
    let unknown = Utils.createResult(STATUS.ERROR, "Error");
    for (const url of ["https://www.tiktok.com/explore", "https://www.tiktok.com/"]) {
      try {
        const res = await Utils.request({ url });
        if (/tiktok\.com\/hk\/(?:notfound|about)|class=["'][^"']*\bhknotfound-page\b|not available in (?:your|this) country/i.test(res.body)
          || /tiktok\.com\/hk\/(?:notfound|about)/i.test(res.url)) return Utils.createResult(STATUS.FAIL, "NO");
        const issue = Utils.responseProblem(res);
        if (issue) { unknown = issue; continue; }
        const region = Utils.country(res.body.match(/"region"\s*:\s*"([a-z]{2,3})"/i)?.[1]);
        if (res.status === 200 && region) return Utils.createResult(STATUS.OK, region);
      } catch (error) {
        unknown = Utils.errorResult(error);
        if (unknown.reason === "rate-limit" || unknown.status === STATUS.TIMEOUT) return unknown;
      }
    }
    return unknown;
  }

  /**
   * Reddit 解锁检测
   * 参考 lmc999/RegionRestrictionCheck：请求主站 www.reddit.com（而非 oauth.reddit.com
   * API 网关，该域名反爬策略更激进，会对无 OAuth token 的请求普遍返回 403 造成误判）
   * @returns {Promise<Object>} 检测结果
   */
  static async checkReddit() {
    try {
      const res = await Utils.request({ url: "https://www.reddit.com/" });
      if (res.status === 403 && /been blocked/i.test(res.body)) return Utils.createResult(STATUS.FAIL, "NO");
      const issue = Utils.responseProblem(res);
      if (issue) return issue;
      return res.status === 200
        ? Utils.createResult(STATUS.OK, "OK")
        : Utils.createResult(STATUS.ERROR, "Error");
    } catch (error) { return Utils.errorResult(error); }
  }

  /** ViuCom 即 Viu，仅供 Surge 可选检测；参考 UnlockTests 的 no-service 重定向。 */
  static async checkViu() {
    try {
      const res = await Utils.request({ url: "https://www.viu.com/" });
      const finalUrl = res.url || res.headers.location || Utils.pageUrl(res.body);
      if (/\/no-service(?:[/?#]|$)/i.test(finalUrl)) return Utils.createResult(STATUS.FAIL, "NO");
      const issue = Utils.responseProblem(res);
      if (issue) return issue;
      const region = Utils.country(finalUrl.match(/viu\.com\/ott\/([a-z]{2})(?:[/?#]|$)/i)?.[1]
        || res.body.match(/\/ott\/([a-z]{2})[/"']/i)?.[1]);
      return region ? Utils.createResult(STATUS.OK, region) : Utils.createResult(STATUS.ERROR, "Error");
    } catch (error) { return Utils.errorResult(error); }
  }
}

// Stash Tile 只运行 argument.service 对应的检测；label 为汇总面板使用的短名称。
const SERVICES = {
  netflix: { title: "Netflix", check: "checkNetflix", url: "https://www.netflix.com", color: "#E50914" },
  disney: { title: "Disney+", check: "checkDisney", url: "https://www.disneyplus.com", color: "#113CCF" },
  hbomax: { title: "HBO Max", check: "checkHBOMax", url: "https://www.hbomax.com", color: "#191919" },
  primevideo: { title: "Prime Video", check: "checkPrimeVideo", url: "https://www.primevideo.com", color: "#1A98FF" },
  appletv: { title: "Apple TV", check: "checkAppleTV", url: "https://tv.apple.com", color: "#000000" },
  youtube: { title: "YouTube Premium", label: "YouTube", check: "checkYoutube", url: "https://www.youtube.com/premium", color: "#E62117" },
  spotify: { title: "Spotify", check: "checkSpotify", url: "https://www.spotify.com", color: "#117C39" },
  tiktok: { title: "TikTok", check: "checkTikTok", url: "https://www.tiktok.com/", color: "#191919" },
  chatgpt: { title: "ChatGPT", check: "checkChatGPT", url: "https://chatgpt.com", color: "#0D8A70" },
  claude: { title: "Claude", check: "checkClaude", url: "https://claude.ai", color: "#B85C3F" },
  gemini: { title: "Gemini", check: "checkGemini", url: "https://gemini.google.com", color: "#386EDB" },
  metaai: { title: "Meta AI", check: "checkMetaAI", url: "https://www.meta.ai/", color: "#0866FF" },
  reddit: { title: "Reddit", check: "checkReddit", url: "https://www.reddit.com", color: "#D93900" }
};

// 运行环境在一次运行内不变，汇总时各服务共用同一段描述。
let runtimeDetails;

async function checkService(definition) {
  if (runtimeDetails === undefined) runtimeDetails = Utils.runtimeDetails();
  MediaLog.log(`[media-check v${CONFIG.VERSION}][${definition.title}] 检测开始; ${runtimeDetails}`);
  try {
    const result = await ServiceChecker[definition.check]();
    MediaLog.log(`[media-check v${CONFIG.VERSION}][${definition.title}] 检测完成：${Utils.buildContent(result)}${result.reason ? "; 原因=" + result.reason : ""}`);
    return result;
  } catch (error) {
    MediaLog.log(`[media-check v${CONFIG.VERSION}][${definition.title}] 检测异常：${Utils.errorDetails(error)}`);
    throw error;
  }
}

async function runServiceTile(service) {
  // hasOwnProperty 防止 constructor 等继承属性被误当成服务。
  if (!Object.prototype.hasOwnProperty.call(SERVICES, service)) {
    finishPanel({ title: "检测配置错误", content: "未知服务: " + service, backgroundColor: "#CC4444" });
    return;
  }
  const definition = SERVICES[service];
  const prices = service === "netflix" && ARGS.nfprice !== "false"
    ? ServiceChecker.fetchNetflixPrices() : null;
  let result;
  try { result = await checkService(definition); }
  catch (error) { result = Utils.errorResult(error); }
  const suffix = prices && result.status === STATUS.OK
    ? await ServiceChecker.getNetflixPrice(prices, result.region) : "";
  if (ARGS.notify === "true" && ARGS.mode !== "collapsed") {
    try { notifyUnlockChanges([{ name: definition.title, result }]); }
    catch { MediaLog.log("[media-check] 通知或状态存储失败，继续显示面板。"); }
  }
  finishPanel({
    title: definition.title,
    content: Utils.buildContent(result, suffix),
    // icon 由覆写配置提供，更新状态时保留各服务的 Logo。
    // 可用或部分可用显示品牌色；不可用及检测异常显示灰色。
    backgroundColor: result.status === STATUS.OK || result.status === STATUS.COMING
      ? definition.color : "#8E8E93",
    url: definition.url
  });
}

/** 主流程：Surge 汇总；Stash 按 service 检测，并兼容旧汇总配置。 */
(async () => {
  try {
    const args = ARGS = Utils.parseArgs(typeof $argument === "string" ? $argument : "");
    args.service = IS_STASH ? String(args.service || "").trim().toLowerCase() : "";
    args.mode = IS_STASH ? String(args.mode || "home").trim().toLowerCase() : "home";
    if (IS_STASH && args.service === "logs") {
      MediaLog.collect();
      finish({});
      return;
    }
    const monitor = IS_STASH && args.service === "monitor";
    if (monitor) {
      // 通知只由定时任务检查；关闭时不请求网络，也不写入基线。
      if (typeof $script !== "object" || $script?.type !== "cron" || args.notify !== "true") {
        finish({});
        return;
      }
      args.mode = "home";
      args.proxy = "";
      args.notifykey = "monitor";
    }
    if (args.mode === "collapsed") args.proxy = "";
    if (args.service && args.service !== "all" && !monitor) {
      await runServiceTile(args.service);
      return;
    }
    // Netflix 价格表与各服务检测并行预取（仅在开启价格显示时）
    const pricesPromise = !monitor && args.nfprice !== "false" ? ServiceChecker.fetchNetflixPrices() : null;
    // 汇总与独立卡片共用服务表，顺序和新增服务只维护一次。
    const definitions = Object.entries(SERVICES);
    // Viu 也纳入同一批异常隔离，避免单项拒绝导致整个面板丢失。
    const checks = definitions.map(([, definition]) => checkService(definition));
    if (!IS_STASH && args.viu === "true") checks.push(checkService({ title: "Viu", check: "checkViu" }));
    const settled = await Promise.allSettled(checks);
    const results = settled.map(item => item.status === "fulfilled" ? item.value : Utils.errorResult(item.reason));
    const viu = results[definitions.length];
    // 按服务 ID 查找，SERVICES 调整顺序时价格和 Viu 位置不会错位。
    const services = definitions.map(([id, definition], index) => ({
      id, name: definition.label || definition.title, result: results[index]
    }));
    const netflix = services.find(s => s.id === "netflix");
    if (netflix && netflix.result.status === STATUS.OK && pricesPromise) {
      netflix.suffix = await ServiceChecker.getNetflixPrice(pricesPromise, netflix.result.region);
    }

    if (args.notify === "true" && args.mode !== "collapsed") {
      try { notifyUnlockChanges(viu ? services.concat({ name: "Viu", result: viu }) : services); }
      catch { MediaLog.log("[media-check] 通知或状态存储失败，继续显示面板。"); }
    }
    // Surge 的 Viu 紧随 YouTube，保持仅可用时显示的规则。
    if (viu && viu.status === STATUS.OK) {
      const youtube = services.findIndex(s => s.id === "youtube");
      services.splice(youtube < 0 ? services.length : youtube + 1, 0, { id: "viu", name: "Viu", result: viu });
    }

    if (monitor) {
      finish({});
      return;
    }

    const lines = services.map(s => Utils.buildLine(s.name, s.result, s.suffix));
    const totalCount = services.length;
    const goodCount = services.filter(s => s.result.status === STATUS.OK || s.result.status === STATUS.COMING).length;
    const hasFailed = services.some(s => IS_STASH ? s.result.status !== STATUS.OK
      : [STATUS.FAIL, STATUS.ERROR, STATUS.TIMEOUT].includes(s.result.status));
    
    finishPanel({
      title: `${hasFailed ? ICONS.WARNING : ICONS.SUCCESS} 可用性检测 ${goodCount}/${totalCount}`,
      content: lines.join("\n"),
      icon: "play.circle.fill",
      backgroundColor: hasFailed ? ICONS.COLORS.WARNING : ICONS.COLORS.SUCCESS
    });
  } catch (error) {
    MediaLog.log(`[media-check v${CONFIG.VERSION}] 脚本异常：${Utils.errorDetails(error)}`);
    if (IS_STASH && ARGS.service === "monitor") {
      finish({});
      return;
    }
    finishPanel({
      title: "❌ 检测失败",
      content: `错误: ${error?.message || error}`,
      icon: "exclamationmark.triangle.fill",
      backgroundColor: "#FF6B6B"
    });
  }
})();
