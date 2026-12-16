/******************************************************
 * Surge Panel - 机场流量监控
 *
 * 作者: HotKids&Claude
 * 参考: @mieqq 的优秀实现
 *
 * 功能特性:
 * - 支持单机场/多机场并发查询
 * - 与 vps-traffic 同款配置语法（; 分隔多机场，名称:值 逐机覆盖）
 * - 自动从订阅获取流量和到期信息
 * - 支持手动配置到期日期和重置日
 *
 * 配置参数:
 * - sub: 订阅列表，格式：名称#订阅URL;名称#订阅URL（URL 需单独 URL encode；名称省略时自动编号）
 * - expire: 到期日期(YYYYMMDD/YYYY-MM-DD/Unix时间戳)，默认值;名称:值 逐机覆盖
 * - reset: 每月重置日(1-31)，默认值;名称:值 逐机覆盖
 * - title: 面板标题(默认:机场流量信息)
 * - icon: 图标(默认:airplane.departure)
 * - color: 颜色(默认:#007AFF)
 *****************************************************/

// 输出去重 + 超时兜底：任一订阅请求挂起时，看门狗先于 Surge 的脚本超时输出面板，
// 未返回的机场标注超时、其余正常显示
let finished = false;
function done(o) {
  if (finished) return;
  finished = true;
  $done(o);
}

// 看门狗 9 秒输出；单个机场的 HEAD + GET 回退合计须在此之前结束（$httpClient 的 timeout 单位为秒）
const WATCHDOG_MS = 9000;
const REQUEST_BUDGET_MS = 8500;
const HEAD_TIMEOUT_MS = 4000;

(async () => {
  const args = getArgs();
  const title = args.title || "机场流量信息";
  const icon = args.icon || "airplane.departure";
  const color = args.color || "#007AFF";

  // 订阅列表: 名称#URL;名称#URL（名称省略时自动编号）
  const entries = toStr(args.sub).split(";").map(s => s.trim()).filter(Boolean).map((raw, i) => {
    const at = raw.indexOf("#");
    const name = at === -1 ? "" : raw.slice(0, at).trim();
    const url = at === -1 ? raw : raw.slice(at + 1).trim();
    return { name: name || `Airport-${i + 1}`, url };
  });

  if (!entries.length) {
    done({
      title: title,
      content: "未配置订阅链接",
      icon: "antenna.radiowaves.left.and.right",
      "icon-color": "#FA8072"
    });
    return;
  }

  const expireMap = parseKeyedMap(toStr(args.expire));
  const resetMap = parseKeyedMap(toStr(args.reset));

  const results = new Array(entries.length);
  const finish = () => {
    entries.forEach((e, i) => { if (results[i] === undefined) results[i] = `${e.name}\n用量：请求超时`; });
    const now = new Date();
    const time = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
    done({
      title: `${title} | ${time}`,
      content: "\n" + results.join("\n\n"),
      icon: icon,
      "icon-color": color
    });
  };
  setTimeout(finish, WATCHDOG_MS);

  // 并发请求所有机场
  await Promise.all(entries.map((entry, i) =>
    fetchAirportInfo(entry, expireMap, resetMap)
      .catch(() => buildErrorBlock(entry.name))
      .then(r => { results[i] = r; })
  ));
  finish();
})().catch(err => {
  // 任何未预期异常都输出面板，避免空白等到脚本超时
  done({
    title: "机场流量信息",
    content: `脚本异常：${err && err.message ? err.message : err}`,
    icon: "antenna.radiowaves.left.and.right",
    "icon-color": "#FA8072"
  });
});

// ========================================
// 核心函数
// ========================================

/**
 * 请求订阅并取出 subscription-userinfo 响应头
 * 只需要响应头：先发 HEAD 省去整份订阅的下载；机场不支持 HEAD 或不带该头时回退 GET
 */
function requestUserInfo(url, method, timeoutMs) {
  return new Promise((resolve) => {
    const seconds = Math.floor(timeoutMs / 1000);
    if (seconds < 1) return resolve("");
    try {
      $httpClient[method](
        { url, headers: { "User-Agent": "Quantumult%20X" }, timeout: seconds },
        (error, response) => {
          if (error || !response || response.status !== 200) return resolve("");
          // 查找订阅信息头(不区分大小写)
          const headers = response.headers || {};
          const headerKey = Object.keys(headers).find(
            key => key.toLowerCase() === "subscription-userinfo"
          );
          resolve(headerKey ? String(headers[headerKey] || "") : "");
        }
      );
    } catch (e) {
      resolve("");
    }
  });
}

/**
 * 获取单个机场的流量信息
 */
async function fetchAirportInfo(entry, expireMap, resetMap) {
  const name = entry.name;
  const expire = expireMap[name] !== undefined ? expireMap[name] : (expireMap.default || "");
  const resetDay = resetMap[name] !== undefined ? resetMap[name] : (resetMap.default || "");
  const deadline = Date.now() + REQUEST_BUDGET_MS;

  let info = parseUserInfo(await requestUserInfo(entry.url, "head", HEAD_TIMEOUT_MS));
  if (!info || info.total === 0) {
    info = parseUserInfo(await requestUserInfo(entry.url, "get", deadline - Date.now()));
  }
  if (!info || info.total === 0) return buildErrorBlock(name);

  // 构建显示内容
  return buildDisplayContent(name, info, expire, resetDay);
}

/**
 * 构建显示内容
 */
function buildDisplayContent(name, info, expire, resetDay) {
  const used = info.upload + info.download;
  const remain = Math.max(info.total - used, 0);

  let result = `${name}\n用量：${bytesToSize(used)} ｜ ${bytesToSize(remain)}`;

  // 添加重置日期
  if (resetDay) {
    const daysLeft = getRemainingDays(parseInt(resetDay));
    if (daysLeft !== undefined) {
      result += `\n重置：每月 ${resetDay} 日（剩 ${daysLeft} 天）`;
    }
  }

  // 添加到期日期
  const expireTs = getExpireTimestamp(expire, info.expire);
  if (expireTs > 0) {
    const expireDate = formatDate(expireTs * 1000);
    const daysLeft = calcDaysRemaining(expireTs);
    const status = daysLeft < 0 ? "已过期" : daysLeft === 0 ? "今日到期" : `剩 ${daysLeft} 天`;
    result += `\n到期：${expireDate}（${status}）`;
  }

  return result;
}

// ========================================
// 参数解析
// ========================================

/**
 * 解析 URL 参数并 decode
 */
function getArgs() {
  const obj = {};
  if (typeof $argument !== "string" || !$argument) return obj;
  $argument.split("&").forEach(item => {
    const at = item.indexOf("=");
    const k = (at < 0 ? item : item.slice(0, at)).trim();
    const v = at < 0 ? "" : item.slice(at + 1);
    if (!k) return;
    // 逐项解码：单个参数含非法 % 序列（如标题「100%」）时保留原文，不影响其余参数
    try { obj[k] = decodeURIComponent(v); } catch (e) { obj[k] = v; }
  });
  return obj;
}

/**
 * 转字符串(处理 null/undefined)
 */
function toStr(v) {
  if (v === undefined || v === null || v === "null" || v === "undefined") {
    return "";
  }
  return String(v);
}

/**
 * 解析「默认值;名称:值」式参数映射（与 vps-traffic 同款语法）
 * - 不含 ":" 的片段视为默认值 → map.default
 * - "名称:值" 逐机覆盖 → map[名称]
 */
function parseKeyedMap(str) {
  const map = {};
  if (!str) return map;

  str.split(";").forEach(item => {
    item = item.trim();
    if (!item) return;
    const at = item.indexOf(":");
    if (at === -1) {
      map.default = item;
    } else {
      const k = item.slice(0, at).trim();
      const v = item.slice(at + 1).trim();
      if (k && v) map[k] = v;
    }
  });

  return map;
}

// ========================================
// 数据解析
// ========================================

/**
 * 解析订阅信息头
 * 格式: upload=xxx; download=xxx; total=xxx; expire=xxx
 */
function parseUserInfo(str) {
  if (!str) return null;

  const obj = {};
  const matches = str.match(/\w+=[\d.eE+]+/g);
  if (!matches) return null;

  matches.forEach(item => {
    const [k, v] = item.split("=");
    if (k && v) obj[k] = Number(v);
  });

  return {
    upload: obj.upload || 0,
    download: obj.download || 0,
    total: obj.total || 0,
    expire: obj.expire || 0
  };
}

/**
 * 获取到期时间戳
 * 优先使用参数配置,否则使用订阅返回值
 */
function getExpireTimestamp(expire, infoExpire) {
  if (expire && expire !== "false") {
    if (/^\d{8}$/.test(expire)) {
      // YYYYMMDD 格式
      const y = expire.slice(0, 4);
      const m = expire.slice(4, 6);
      const d = expire.slice(6, 8);
      return Math.floor(Date.parse(`${y}-${m}-${d}T00:00:00`) / 1000);
    }
    if (/^[\d.]+$/.test(expire)) {
      // Unix 时间戳
      return parseInt(expire);
    }
    // ISO 日期字符串
    return Math.floor(Date.parse(expire) / 1000);
  }
  return infoExpire || 0;
}

// ========================================
// 日期计算
// ========================================

/**
 * 计算距离重置日的剩余天数
 * 重置日超过当月天数时按当月最后一天计（如 31 号重置遇 2 月 → 28/29 号）
 */
function getRemainingDays(resetDay) {
  if (!resetDay || resetDay < 1 || resetDay > 31) return;

  const now = new Date();
  const today = now.getDate();
  const month = now.getMonth();
  const year = now.getFullYear();
  const clampToMonth = (y, m) => Math.min(resetDay, new Date(y, m + 1, 0).getDate());

  const thisMonthReset = clampToMonth(year, month);
  if (thisMonthReset > today) {
    // 重置日在本月
    return thisMonthReset - today;
  } else {
    // 重置日在下月
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    return daysInMonth - today + clampToMonth(year, month + 1);
  }
}

/**
 * 计算剩余天数（向上取整，与 komari-traffic 一致）
 * 到期日当天（手动填写的日期按当日 00:00 计）返回 0 → 显示「今日到期」，次日起为负 → 「已过期」
 */
function calcDaysRemaining(ts) {
  const end = new Date(ts * 1000);
  const days = Math.ceil((end - Date.now()) / 86400000);
  if (days !== 0) return days;
  // 带具体时刻且已过的时间戳算已过期；仅日期（当日 00:00）或尚未到点的算今日到期
  const dateOnly = end.getHours() === 0 && end.getMinutes() === 0 && end.getSeconds() === 0;
  return end < Date.now() && !dateOnly ? -1 : 0;
}

// ========================================
// 格式化函数
// ========================================

/**
 * 字节转可读格式
 */
function bytesToSize(bytes) {
  if (!bytes || bytes <= 0) return "0 B";

  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB", "TB", "PB"];
  const i = Math.min(
    Math.floor(Math.log(bytes) / Math.log(k)),
    sizes.length - 1
  );

  return (bytes / Math.pow(k, i)).toFixed(2) + " " + sizes[i];
}

/**
 * 格式化日期 (YYYY-MM-DD)
 */
function formatDate(timestamp) {
  const date = new Date(timestamp);
  const year = date.getFullYear();
  const month = pad(date.getMonth() + 1);
  const day = pad(date.getDate());
  return `${year}-${month}-${day}`;
}

/**
 * 数字补零
 */
function pad(n) {
  return n < 10 ? "0" + n : String(n);
}

/**
 * 构建错误信息
 */
function buildErrorBlock(name) {
  return `${name}\n用量：获取失败`;
}
