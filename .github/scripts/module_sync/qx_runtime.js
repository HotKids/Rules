// Generic QX API facade. The original script is appended unchanged by the compiler.
// Request context is local-only, bounded, and matched by the platform's real ID.
function createQxRuntime(native, mode, namespace, options) {
  'use strict';
  const own = (value, key) => value != null && Object.prototype.hasOwnProperty.call(value, key);
  const clone = value => value && typeof value === 'object' ? Object.assign({}, value) : value;
  const requestFields = ['id', 'url', 'scheme', 'path', 'method', 'headers', 'body', 'bodyBytes', 'sessionIndex'];
  const responseFields = ['url', 'method', 'status', 'statusCode', 'headers', 'body', 'bodyBytes', 'sessionIndex'];
  const cloneHost = (value, fields = []) => {
    if (!value || typeof value !== 'object') return value;
    let keys = [];
    try { keys = Object.keys(value); } catch (_) {}
    try {
      keys = keys.concat(Object.getOwnPropertySymbols(value).filter(key =>
        Object.prototype.propertyIsEnumerable.call(value, key)));
    } catch (_) {}
    for (const key of fields) if (!keys.includes(key)) keys.push(key);
    const result = {};
    for (const key of keys) {
      // Native script objects may expose documented fields as prototype getters
      // or non-enumerable properties. One failed getter must not discard others.
      try {
        const item = value[key];
        if (typeof item !== 'undefined' || key in value) Object.defineProperty(result, key,
          {value: item, writable: true, enumerable: true, configurable: true});
      } catch (_) {}
    }
    return result;
  };
  const viewBytes = value => {
    if (value == null || typeof value !== 'object') return null;
    try {
      if (ArrayBuffer.isView(value)) return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
      if (Object.prototype.toString.call(value) === '[object ArrayBuffer]') return new Uint8Array(value);
    } catch (_) {}
    return null;
  };
  const copyBytes = value => {
    const view = viewBytes(value);
    try { return view && new Uint8Array(view); } catch (_) { return null; }
  };
  function utf8Text(value) {
    // Follow UTF-8 replacement decoding without depending on browser TextDecoder.
    // The separate byte view always retains the original, potentially non-text data.
    let code = 0, needed = 0, seen = 0, lower = 128, upper = 191, chunk = '';
    const parts = [];
    const flush = () => { if (chunk.length >= 8192) { parts.push(chunk); chunk = ''; } };
    const append = point => { chunk += String.fromCodePoint(point); flush(); };
    for (let index = 0; index < value.length; index++) {
      const byte = value[index];
      if (needed === 0) {
        if (byte < 128) {
          // ASCII runs dominate JSON and protobuf text: convert them in bulk,
          // bounded so the argument list stays far below engine limits.
          let end = index + 1;
          while (end < value.length && value[end] < 128) end++;
          if (end - index < 16) { append(byte); continue; }
          for (let start = index; start < end; start += 8192) {
            chunk += String.fromCharCode.apply(null, value.subarray(start, Math.min(end, start + 8192)));
            flush();
          }
          index = end - 1;
        } else if (byte >= 194 && byte <= 223) { needed = 1; code = byte & 31; }
        else if (byte >= 224 && byte <= 239) {
          needed = 2; code = byte & 15;
          if (byte === 224) lower = 160;
          if (byte === 237) upper = 159;
        } else if (byte >= 240 && byte <= 244) {
          needed = 3; code = byte & 7;
          if (byte === 240) lower = 144;
          if (byte === 244) upper = 143;
        } else append(65533);
        continue;
      }
      if (byte < lower || byte > upper) {
        code = needed = seen = 0; lower = 128; upper = 191;
        append(65533); index--;
        continue;
      }
      lower = 128; upper = 191;
      code = (code << 6) | (byte & 63);
      if (++seen === needed) { append(code); code = needed = seen = 0; }
    }
    if (needed) append(65533);
    parts.push(chunk);
    const text = parts.join('');
    return text.charCodeAt(0) === 65279 ? text.slice(1) : text;
  }
  const exposeBody = (value, copiedBytes) => {
    if (!value || typeof value !== 'object') return value;
    // The text snapshot reads the host's own bytes, which the facade never hands
    // to the script; an asynchronous HTTP reply supplies a private copy instead.
    const data = copiedBytes || viewBytes(value.bodyBytes) || viewBytes(value.body);
    if (data) {
      // The script gets its own buffer: changing bodyBytes must not change body
      // or the native object.
      value.bodyBytes = new Uint8Array(data).buffer;
      if (typeof value.body !== 'string') {
        let text, resolved = false;
        Object.defineProperty(value, 'body', {
          enumerable: true, configurable: true,
          get() {
            if (!resolved) { text = utf8Text(data); resolved = true; }
            return text;
          },
          set(next) { text = next; resolved = true; },
        });
      }
    }
    return value;
  };
  const nativeBody = value => {
    if (!own(value, 'body') && own(value, 'bodyBytes')) {
      const data = copyBytes(value.bodyBytes);
      if (!data) throw new TypeError('Invalid binary body');
      value.body = data;
    } else if (own(value, 'body')) {
      const data = copyBytes(value.body);
      if (data) value.body = data;
    }
    delete value.bodyBytes;
    return value;
  };
  const stage = String(mode || '').replace(/-body$/, '');
  const originalRequest = cloneHost(native.request, requestFields);
  const request = exposeBody(clone(originalRequest));
  const response = exposeBody(cloneHost(native.response, responseFields));
  // Script hosts need not provide the browser URL API. Keep the exact origin
  // and request target, including the raw query but excluding any fragment.
  const origin = request && typeof request.url === 'string'
    && /^(https?):\/\/[^/?#@\\\s]+(?=[/?#]|$)/i.exec(request.url);
  if (origin) {
    const target = request.url.slice(origin[0].length).split('#', 1)[0];
    request.scheme = origin[1].toLowerCase();
    request.path = target.startsWith('/') ? target : '/' + target;
  }
  if (request && request.headers) request.headers = cloneHost(request.headers);
  if (response && response.headers) response.headers = cloneHost(response.headers);
  const store = native.persistentStore;
  const contextPrefix = 'HotKidsQxRequestContextV1_';
  // 64 slots x ~320 KiB bounds the store near 20 MiB, as 16 x ~1.1 MiB did, while
  // concurrent requests rarely share a slot. API request bodies are a few KiB.
  const slots = 64;
  const ttl = 180000;
  const maxBody = 262144;
  const maxHeaders = 32768;
  const maxRecord = maxBody + maxHeaders + 32768;
  const useContext = !options || options.context !== false;
  const read = key => {
    try { return store && typeof store.read === 'function' ? store.read(key) : null; }
    catch (_) { return null; }
  };
  const write = (value, key) => {
    try { return !!(store && typeof store.write === 'function' && store.write(value, key)); }
    catch (_) { return false; }
  };
  const absent = key => { const value = read(key); return value == null || value === ''; };
  const remove = key => {
    const first = write('', key);
    if (absent(key)) return first;
    const second = write(null, key);
    return absent(key) && second;
  };
  const bytes = text => {
    let size = 0;
    for (const char of text) {
      const value = char.codePointAt(0);
      size += value < 128 ? 1 : value < 2048 ? 2 : value < 65536 ? 3 : 4;
    }
    return size;
  };
  // A UTF-16 unit encodes to at most three UTF-8 bytes and at least one, so
  // most strings are classified by length without walking them.
  const exceeds = (text, limit) => text.length > limit
    || text.length * 3 > limit && bytes(text) > limit;
  const numericSession = value => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
    || typeof value === 'string' && /^\d{1,24}$/.test(value);
  let stableId = null, session = request && request.sessionIndex;
  if (numericSession(session)) {
    stableId = 'session:' + String(session);
  } else if (native.platform === 'surge' && request && typeof request.id === 'string'
             && request.id.length > 0 && request.id.length <= 512) {
    stableId = 'id:' + request.id;
    if (session === undefined) session = request.id;
  }
  // Pair on exact IDs before conversion. QX exposes only a number, never
  // an opaque Surge identifier, a rounded integer or an echo session.
  const replySession = response && response.sessionIndex !== undefined ? response.sessionIndex : session;
  const consistentIds = session === undefined || String(replySession) === String(session);
  const exposeSession = (target, value) => {
    if (!target) return;
    if (stage !== 'echo' && numericSession(value) && Number.isSafeInteger(Number(value))) {
      target.sessionIndex = Number(value);
    } else delete target.sessionIndex;
  };
  exposeSession(request, session);
  exposeSession(response, replySession);
  if (response && !own(response, 'statusCode') && own(response, 'status')) response.statusCode = response.status;
  const scope = typeof namespace === 'string' && namespace.length > 0 && namespace.length <= 256 ? namespace : null;
  let contextKey = null;
  if (useContext && scope && stableId && consistentIds && request && typeof request.url === 'string' && request.url.length <= 8192) {
    // This chooses a storage slot, never a synthetic public sessionIndex.
    let slot = 0;
    for (const char of scope + '\0' + stableId) slot = (slot * 31 + char.codePointAt(0)) % slots;
    contextKey = contextPrefix + slot;
  }
  function restoreContext() {
    if (!contextKey) return;
    const raw = read(contextKey);
    if (typeof raw !== 'string' || !raw) return;
    // Nothing this runtime writes is larger; an earlier, wider limit may have been.
    if (raw.length > maxRecord) { remove(contextKey); return; }
    let record;
    try { record = JSON.parse(raw); } catch (_) { return; }
    if (!record || record.version !== 1) return;
    const age = Date.now() - record.time;
    const dated = Number.isFinite(record.time) && Number.isFinite(age);
    if (record.namespace !== scope || record.id !== stableId) {
      // Another request's record: leave it while its response may still arrive,
      // and clear it once no response can use it (the response never ran).
      if (!dated || age >= ttl) remove(contextKey);
      return;
    }
    remove(contextKey);
    const needHeaders = typeof request.headers === 'undefined';
    if (!dated || age < 0 || age >= ttl || record.url !== request.url
        || typeof record.method !== 'string' || !record.method
        || own(request, 'method') && String(request.method).toUpperCase() !== record.method
        || typeof record.body !== 'string' || exceeds(record.body, maxBody)
        || !record.headers || typeof record.headers !== 'object' || Array.isArray(record.headers)
        || needHeaders && exceeds(JSON.stringify(record.headers), maxHeaders)) return;
    const body = Object.getOwnPropertyDescriptor(request, 'body');
    if (!body || own(body, 'value') && typeof body.value === 'undefined') request.body = record.body;
    if (needHeaders) request.headers = record.headers;
    if (typeof request.method === 'undefined') request.method = record.method;
  }
  if (stage === 'response') restoreContext();
  function rememberContext(result) {
    if (!contextKey || !originalRequest || result.response || result.abort) return;
    const original = originalRequest;
    const body = own(result, 'body') ? result.body : original.body;
    const headers = own(result, 'headers') ? result.headers : original.headers;
    const url = own(result, 'url') ? result.url : original.url;
    const method = String(original.method || '').toUpperCase();
    if (typeof body !== 'string' || exceeds(body, maxBody) || typeof url !== 'string' || url.length > 8192
        || !method || !headers || typeof headers !== 'object' || Array.isArray(headers)) return;
    try {
      const encoded = JSON.stringify(headers);
      if (typeof encoded !== 'string' || exceeds(encoded, maxHeaders)) return;
      const value = JSON.stringify({version: 1, namespace: scope, id: stableId,
        time: Date.now(), url, method, body}).slice(0, -1) + ',"headers":' + encoded + '}';
      if (value.length <= maxRecord) write(value, contextKey);
    } catch (_) {}
  }
  const status = value => {
    if (typeof value === 'number' && Number.isInteger(value) && value >= 100 && value <= 599) return value;
    if (typeof value === 'string') {
      const match = /^(?:HTTP\/\d(?:\.\d)?\s+)?([1-5]\d\d)(?:\s|$)/i.exec(value.trim());
      if (match) return Number(match[1]);
    }
    return null;
  };
  const normalize = value => {
    const result = nativeBody(value && typeof value === 'object' ? clone(value) : {});
    if (own(result, 'status')) {
      const number = status(result.status);
      if (number == null) return {};
      result.status = number;
    }
    return result;
  };
  let completed = false;
  function done(value) {
    if (completed) return;
    completed = true;
    let result;
    try {
      result = normalize(mode === 'response-body' && typeof value === 'string' ? {body: value} : value);
      if (own(result, 'path')) {
        // A QX path replaces the whole request target on the original host.
        // Honor an explicit native URL rewrite and never interpret a new host.
        const path = result.path;
        delete result.path;
        if (stage === 'request' && origin && !result.abort && !result.response && !own(result, 'status')
            && (!own(result, 'url') || result.url === originalRequest.url)
            && typeof path === 'string' && /^\/(?!\/)/.test(path) && !/[\\#\x00-\x20\x7f]/.test(path)) {
          result.url = origin[0] + path;
        }
      }
      if (stage === 'echo' && Object.keys(result).length && !result.response
          || stage === 'request' && own(result, 'status') && !result.response) {
        if (!own(result, 'status')) result.status = 200;
        result = {response: result};
      } else if (result.response && typeof result.response === 'object') {
        result.response = normalize(result.response);
      }
      if (stage === 'request') rememberContext(result);
    } catch (_) { result = {}; }
    native.done(result);
  }
  const prefs = {
    valueForKey: read,
    setValueForKey: write,
    removeValueForKey: remove,
  };
  function notify(title, subtitle, message, options) {
    if (!native.notification || typeof native.notification.post !== 'function') return;
    let mapped = options;
    if (typeof options === 'string') mapped = {url: options};
    else if (options && typeof options === 'object') {
      mapped = clone(options);
      const url = options.url || options.openUrl || options['open-url'];
      if (url) mapped.url = url;
    }
    native.notification.post(title || '', subtitle || '', message || '', mapped);
  }
  const task = {fetch: options => new Promise((resolve, reject) => {
    const outgoing = typeof options === 'string' ? {url: options} : clone(options);
    if (!outgoing || typeof outgoing.url !== 'string') return reject({error: 'Invalid HTTP request'});
    if (outgoing.headers) outgoing.headers = clone(outgoing.headers);
    try { nativeBody(outgoing); }
    catch (_) { return reject({error: 'Invalid binary body'}); }
    if (outgoing.opts && typeof outgoing.opts === 'object') {
      if (!own(outgoing, 'policy') && own(outgoing.opts, 'policy')) outgoing.policy = outgoing.opts.policy;
      if (!own(outgoing, 'auto-redirect') && own(outgoing.opts, 'redirection')) outgoing['auto-redirect'] = outgoing.opts.redirection;
    }
    const method = String(outgoing.method || 'GET').toLowerCase();
    if (!native.httpClient || typeof native.httpClient[method] !== 'function') return reject({error: 'Unsupported HTTP method'});
    try {
      native.httpClient[method](outgoing, (error, reply, data) => {
        if (error || !reply) return reject({error: String(error || 'No HTTP response')});
        const result = cloneHost(reply, responseFields);
        if (result.headers) result.headers = cloneHost(result.headers);
        if (!own(result, 'statusCode')) result.statusCode = result.status;
        if (!own(result, 'status')) result.status = result.statusCode;
        if (typeof data === 'string') result.body = data;
        else if (data != null) {
          const binary = copyBytes(data);
          if (binary) {
            delete result.bodyBytes;
            result.body = binary;
            exposeBody(result, binary);
          } else if (!own(result, 'body')) result.body = '';
        } else if (!own(result, 'body')) result.body = '';
        resolve(result);
      });
    } catch (error) { reject({error: String(error)}); }
  })};
  return {request, response, prefs, notify, task, done};
}
