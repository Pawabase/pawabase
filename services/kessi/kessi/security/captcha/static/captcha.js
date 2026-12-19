/*!
 * Pawabase bot protection widget. No build step, no framework, no cookies.
 *
 *   <script src="https://YOUR-API/auth/v1/captcha/widget.js?apikey=pb_pk_..." async defer></script>
 *   <form action="/contact" method="post">
 *     ...
 *     <div class="pawabase-captcha" data-action="contact"></div>
 *     <button>Send</button>
 *   </form>
 *
 * The widget solves a check in the background and puts a pass in a hidden field (pawabase-captcha-response). Your server verifies it:
 *
 *   POST https://YOUR-API/auth/v1/captcha/siteverify   (header apikey: pb_sk_...)   { "response": "<the pass>", "action": "contact" }
 *
 * Options, as data- attributes on the element (or the second argument of pawabaseCaptcha.render):
 *   data-action           what is protected: your form's name, or signup/signin/... on an auth form. Default "form".
 *   data-size             "normal" (a small badge, default), "compact", or "invisible" (nothing shown).
 *   data-theme            "auto" (default, follows the device), "light" or "dark".
 *   data-execution        "render" (start at once, default), "interaction" (first time the form is touched), "submit" (when it is sent).
 *   data-callback         a global function called with the pass.  data-expired-callback / data-error-callback likewise.
 *   data-response-field-name   the hidden field's name. Default "pawabase-captcha-response".
 *
 * JavaScript: pawabaseCaptcha.render(el, options) -> id, .execute(id) -> Promise<pass>, .getResponse(id), .reset(id), .remove(id),
 * and pawabaseCaptcha.solve(action) -> Promise<pass> with no element at all.
 */
(function () {
  "use strict";
  if (typeof window === "undefined" || (window.pawabaseCaptcha && window.pawabaseCaptcha.version)) return;

  var VERSION = "1.0.0";
  var FIELD = "pawabase-captcha-response";

  // ── where the API is ──────────────────────────────────────────────────

  var current = document.currentScript;
  if (!current) {
    var all = document.getElementsByTagName("script");
    for (var s = all.length - 1; s >= 0; s--) if (/\/captcha\/widget\.js/.test(all[s].src)) { current = all[s]; break; }
  }
  var given = window.pawabaseCaptchaConfig || {};
  var source = current && current.src ? new URL(current.src, location.href) : null;
  var config = {
    url: (given.url || (current && current.getAttribute("data-url")) || (source ? source.origin + source.pathname.replace(/\/auth\/v1\/captcha\/widget\.js$/, "") : "")).replace(/\/+$/, ""),
    apiKey: given.apiKey || (current && current.getAttribute("data-key")) || (source && source.searchParams.get("apikey")) || "",
    project: given.project || (current && current.getAttribute("data-project")) || (source && source.searchParams.get("project")) || "",
    environment: given.environment || (current && current.getAttribute("data-environment")) || (source && source.searchParams.get("environment")) || "",
  };

  function call(path, body) {
    var headers = { "content-type": "application/json", apikey: config.apiKey, "x-client-info": "pawabase-captcha/" + VERSION };
    if (config.project) headers["x-project-id"] = config.project;
    if (config.environment) headers["x-environment"] = config.environment;
    return fetch(config.url + "/auth/v1/captcha/" + path, { method: "POST", headers: headers, body: JSON.stringify(body), credentials: "omit" }).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (response.ok) return data;
        var error = new Error((data && (data.message || data.detail)) || "The security check could not be reached.");
        error.status = response.status;
        error.code = (data && data.error) || "http_" + response.status;
        error.details = data && data.details;
        error.retryAfter = (data && data.retry_after) || Number(response.headers.get("retry-after")) || 0;
        throw error;
      });
    });
  }

  // ── the built-in check: find a nonce whose SHA-256 of "salt:nonce" starts with `bits` zero bits ──
  // One self-contained function, so the same code runs in Web Workers (built from its source) and, if workers are not allowed, here.

  function searchNonce(salt, bits, start, step, count) {
    var K = [
      0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
      0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
      0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
      0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
      0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
      0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ];
    var prefix = salt + ":";
    var bytes = new Uint8Array(64);
    var w = new Int32Array(64);
    var i;
    for (i = 0; i < prefix.length; i++) bytes[i] = prefix.charCodeAt(i);
    for (var done = 0, n = start; done < count; done++, n += step) {
      var digits = String(n);
      var len = prefix.length + digits.length;
      for (i = 0; i < digits.length; i++) bytes[prefix.length + i] = digits.charCodeAt(i);
      for (i = 0; i < 16; i++) w[i] = 0;
      for (i = 0; i < len; i++) w[i >> 2] |= bytes[i] << (24 - (i & 3) * 8);
      w[len >> 2] |= 0x80 << (24 - (len & 3) * 8);
      w[15] = len * 8;
      for (i = 16; i < 64; i++) {
        var x = w[i - 15], y = w[i - 2];
        var s0 = ((x >>> 7) | (x << 25)) ^ ((x >>> 18) | (x << 14)) ^ (x >>> 3);
        var s1 = ((y >>> 17) | (y << 15)) ^ ((y >>> 19) | (y << 13)) ^ (y >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) | 0;
      }
      var a = 0x6a09e667, b = 0xbb67ae85, c = 0x3c6ef372, d = 0xa54ff53a, e = 0x510e527f, f = 0x9b05688c, g = 0x1f83d9ab, h = 0x5be0cd19;
      for (i = 0; i < 64; i++) {
        var S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        var t1 = (h + S1 + ((e & f) ^ (~e & g)) + K[i] + w[i]) | 0;
        var S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        var t2 = (S0 + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      var first = (a + 0x6a09e667) >>> 0;
      var second = (b + 0xbb67ae85) >>> 0;
      var zeros = first !== 0 ? Math.clz32(first) : 32 + (second === 0 ? 32 : Math.clz32(second));
      if (zeros >= bits) return n;
    }
    return -1;
  }

  var workerUrl = null;
  // Set once workers have been refused (a Content-Security-Policy without blob: workers), so later checks do not try again.
  var workersRefused = false;
  function workerSource() {
    return "var searchNonce = " + searchNonce.toString() + ";\n" +
      "onmessage = function (event) { var job = event.data; for (var start = job.start; ; start += job.step * job.chunk) {" +
      " var found = searchNonce(job.salt, job.bits, start, job.step, job.chunk); if (found >= 0) { postMessage({ nonce: found }); return; } } };";
  }

  /** Solve a puzzle on every spare core. Falls back to this thread, in slices that keep the page responsive, if workers are refused. */
  function solvePuzzle(challenge) {
    var salt = challenge.salt, bits = challenge.bits;
    var workers = [];
    var cores = Math.max(1, Math.min(4, (navigator.hardwareConcurrency || 2) - 1));
    return new Promise(function (resolve) {
      var finished = false;
      function finish(nonce) {
        if (finished) return;
        finished = true;
        workers.forEach(function (worker) { worker.terminate(); });
        resolve("pow1." + challenge.challenge + "." + nonce);
      }
      function onThisThread() {
        var start = 0, chunk = 4096;
        (function slice() {
          if (finished) return;
          var found = searchNonce(salt, bits, start, 1, chunk);
          if (found >= 0) return finish(found);
          start += chunk;
          setTimeout(slice, 0);
        })();
      }
      try {
        if (workersRefused || typeof Worker === "undefined" || typeof Blob === "undefined") throw new Error("no workers");
        workerUrl = workerUrl || URL.createObjectURL(new Blob([workerSource()], { type: "text/javascript" }));
        var broken = 0;
        var fellBack = false;
        for (var k = 0; k < cores; k++) {
          var worker = new Worker(workerUrl);
          worker.onmessage = function (event) { finish(event.data.nonce); };
          worker.onerror = function (event) {
            if (event && event.preventDefault) event.preventDefault();
            if (++broken === cores) { workersRefused = true; if (!finished && !fellBack) { fellBack = true; onThisThread(); } }
          };
          worker.postMessage({ salt: salt, bits: bits, start: k, step: cores, chunk: 8192 });
          workers.push(worker);
        }
        // A Content-Security-Policy can refuse blob: workers silently. If nothing answers soon, do the work here as well.
        setTimeout(function () { if (!finished && !fellBack) { fellBack = true; onThisThread(); } }, bits <= 14 ? 400 : 2500);
      } catch (e) {
        workers.forEach(function (worker) { worker.terminate(); });
        workers = [];
        onThisThread();
      }
    });
  }

  // ── hosted providers ──────────────────────────────────────────────────

  var loading = {};
  function loadScript(key, src, ready) {
    if (loading[key]) return loading[key];
    loading[key] = new Promise(function (resolve, reject) {
      var callback = "__pawabaseCaptchaReady_" + key.replace(/\W/g, "_");
      window[callback] = function () { resolve(ready()); };
      var tag = document.createElement("script");
      tag.src = src + (src.indexOf("?") >= 0 ? "&" : "?") + "onload=" + callback;
      tag.async = true;
      tag.defer = true;
      tag.onerror = function () { delete loading[key]; reject(new Error("The security check could not load. Check your connection.")); };
      document.head.appendChild(tag);
    });
    return loading[key];
  }

  /** Show the provider's widget in `mount` and resolve with its token. */
  function hostedToken(challenge, mount, theme, size) {
    var site = challenge.site_key;
    var action = challenge.provider_action || challenge.action;
    var dark = theme === "dark" || (theme === "auto" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
    return new Promise(function (resolve, reject) {
      if (challenge.provider === "turnstile") {
        loadScript("turnstile", "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit", function () { return window.turnstile; }).then(function (api) {
          mount.innerHTML = "";
          api.render(mount, {
            sitekey: site, action: action, theme: theme === "auto" ? "auto" : theme, size: size === "compact" ? "compact" : "flexible",
            appearance: size === "invisible" ? "interaction-only" : "always", callback: resolve,
            "error-callback": function () { reject(new Error("The security check did not finish.")); }, "expired-callback": function () {},
          });
        }, reject);
      } else if (challenge.provider === "hcaptcha") {
        loadScript("hcaptcha", "https://js.hcaptcha.com/1/api.js?render=explicit", function () { return window.hcaptcha; }).then(function (api) {
          mount.innerHTML = "";
          var id = api.render(mount, { sitekey: site, theme: dark ? "dark" : "light", size: size === "invisible" ? "invisible" : size === "compact" ? "compact" : "normal",
            callback: resolve, "error-callback": function () { reject(new Error("The security check did not finish.")); } });
          if (size === "invisible") api.execute(id);
        }, reject);
      } else if (challenge.provider === "recaptcha" && challenge.recaptcha_version === "v3") {
        loadScript("recaptcha3", "https://www.google.com/recaptcha/api.js?render=" + encodeURIComponent(site), function () { return window.grecaptcha; }).then(function (api) {
          api.ready(function () { api.execute(site, { action: action }).then(resolve, reject); });
        }, reject);
      } else if (challenge.provider === "recaptcha") {
        loadScript("recaptcha", "https://www.google.com/recaptcha/api.js?render=explicit", function () { return window.grecaptcha; }).then(function (api) {
          mount.innerHTML = "";
          api.render(mount, { sitekey: site, theme: dark ? "dark" : "light", size: size === "compact" ? "compact" : "normal", callback: resolve,
            "error-callback": function () { reject(new Error("The security check did not finish.")); } });
        }, reject);
      } else {
        reject(new Error("Unknown check: " + challenge.provider));
      }
    });
  }

  /** Solve one challenge: Pawabase's puzzle here, a provider's in its widget, nothing when none is required. */
  function answer(challenge, mount, theme, size) {
    if (!challenge || challenge.provider === "none") return Promise.resolve("");
    if (challenge.provider === "pawabase") return solvePuzzle(challenge);
    return hostedToken(challenge, mount, theme, size);
  }

  /** The whole exchange: challenge, solve, redeem. Retries once with the fresh challenge a failed answer comes back with. */
  function earn(action, mount, theme, size, onProgress) {
    return call("challenge", { action: action }).then(function (prepared) {
      if (prepared && prepared.unavailable) {
        var down = new Error("The security check is not available right now. Try again in a minute.");
        down.code = "captcha_unavailable";
        throw down;
      }
      var attempt = function (challenge, left) {
        if (onProgress) onProgress(challenge);
        return answer(challenge, mount, theme, size).then(function (token) {
          return call("redeem", { action: action, token: token || null });
        }).catch(function (error) {
          var fresh = error && error.details && error.details.captcha;
          if (left > 0 && fresh && (error.code === "captcha_failed" || error.code === "captcha_required")) return attempt(fresh, left - 1);
          throw error;
        });
      };
      return attempt(prepared && prepared.captcha, 1);
    });
  }

  // ── the badge ─────────────────────────────────────────────────────────

  var STYLE =
    ":host{all:initial;display:block;font:13px/1.4 ui-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color-scheme:light dark}" +
    ".box{--fg:#18181b;--muted:#6b6b66;--bg:#fff;--line:#e4e3df;--ok:#1a8a4b;--bad:#d43d2a;--brand:#ff6a00;display:flex;align-items:center;gap:10px;box-sizing:border-box;" +
    "max-width:300px;min-height:52px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--fg)}" +
    ".box.dark{--fg:#f3f1ec;--muted:#a9a59e;--bg:#17181b;--line:#33353b;--ok:#6fcf8e;--bad:#f2785c}" +
    ".box.compact{min-height:40px;padding:6px 10px;max-width:220px}" +
    ".mark{width:20px;height:20px;flex:none;display:grid;place-items:center}" +
    ".spin{width:16px;height:16px;border-radius:50%;border:2px solid var(--line);border-top-color:var(--brand);animation:s .7s linear infinite}" +
    "@keyframes s{to{transform:rotate(360deg)}}@media (prefers-reduced-motion:reduce){.spin{animation-duration:2s}}" +
    ".text{flex:1;min-width:0}.title{font-weight:600}.sub{color:var(--muted);font-size:11.5px}" +
    "button{all:unset;cursor:pointer;color:var(--brand);font-weight:600;font-size:12.5px;border-radius:6px;padding:2px 4px}button:focus-visible{outline:2px solid var(--brand);outline-offset:2px}" +
    "svg{width:18px;height:18px}";
  var ICONS = {
    ok: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" style="color:var(--ok)"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    bad: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" style="color:var(--bad)"><path d="M12 7v6M12 17h.01"/><circle cx="12" cy="12" r="9"/></svg>',
    idle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="color:var(--muted)"><path d="M12 3l7.5 3v5.5c0 4.5-3 8-7.5 9.5-4.5-1.5-7.5-5-7.5-9.5V6z"/></svg>',
  };

  var widgets = {};
  var counter = 0;

  function option(el, name, fallback, given) {
    if (given && given[name] !== undefined) return given[name];
    var attr = el.getAttribute("data-" + name.replace(/[A-Z]/g, function (m) { return "-" + m.toLowerCase(); }));
    return attr === null ? fallback : attr;
  }

  function globalFn(name) {
    if (typeof name === "function") return name;
    return typeof name === "string" && name && typeof window[name] === "function" ? window[name] : null;
  }

  function render(el, given) {
    if (typeof el === "string") el = document.querySelector(el);
    if (!el) throw new Error("pawabaseCaptcha.render: no element");
    if (el.__pawabaseCaptcha) return el.__pawabaseCaptcha;
    var id = "pbc" + ++counter;
    var action = String(option(el, "action", "form", given));
    var size = option(el, "size", "normal", given);
    var theme = option(el, "theme", "auto", given);
    var execution = option(el, "execution", "render", given);
    var fieldName = option(el, "responseFieldName", FIELD, given);
    var callbacks = {
      done: globalFn(option(el, "callback", null, given)),
      expired: globalFn(option(el, "expiredCallback", null, given)),
      error: globalFn(option(el, "errorCallback", null, given)),
    };

    var host = document.createElement("span");
    var root = host.attachShadow ? host.attachShadow({ mode: "open" }) : host;
    var mount = document.createElement("div");
    el.innerHTML = "";
    el.appendChild(host);
    el.appendChild(mount);
    if (size === "invisible") host.style.display = "none";

    var form = el.closest ? el.closest("form") : null;
    var field = null;
    if (form) {
      field = form.querySelector('input[type="hidden"][name="' + fieldName + '"]');
      if (!field) {
        field = document.createElement("input");
        field.type = "hidden";
        field.name = fieldName;
        el.appendChild(field);
      }
    }

    var state = { id: id, el: el, action: action, pass: null, expiresAt: 0, running: null, timer: null, refreshes: 0 };

    function dark() {
      return theme === "dark" || (theme === "auto" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
    }
    function paint(kind, title, sub, retry) {
      root.innerHTML = "<style>" + STYLE + "</style>" +
        '<div class="box' + (dark() ? " dark" : "") + (size === "compact" ? " compact" : "") + '" role="status" aria-live="polite">' +
        '<span class="mark">' + (kind === "busy" ? '<span class="spin"></span>' : ICONS[kind]) + "</span>" +
        '<span class="text"><div class="title"></div>' + (size === "compact" ? "" : '<div class="sub"></div>') + "</span>" +
        (retry ? '<button type="button">Try again</button>' : "") + "</div>";
      root.querySelector(".title").textContent = title;
      var subEl = root.querySelector(".sub");
      if (subEl) subEl.textContent = sub || "Protected by Pawabase";
      var button = root.querySelector("button");
      if (button) button.addEventListener("click", function () { run(); });
    }

    function emit(name, detail) {
      try { el.dispatchEvent(new CustomEvent("pawabase-captcha:" + name, { detail: detail, bubbles: true })); } catch (e) { /* old browser */ }
    }

    function clear(expired) {
      state.pass = null;
      state.expiresAt = 0;
      if (field) field.value = "";
      if (state.timer) clearTimeout(state.timer);
      if (expired) {
        emit("expired", {});
        if (callbacks.expired) callbacks.expired();
      }
    }

    function run() {
      if (state.running) return state.running;
      if (state.pass && state.expiresAt * 1000 - Date.now() > 20000) return Promise.resolve(state.pass);
      clear(false);
      paint("busy", "Checking you're a person…");
      state.running = earn(action, mount, theme, size, function () {}).then(function (granted) {
        state.running = null;
        state.pass = granted.pass;
        state.expiresAt = granted.expires_at;
        if (field) field.value = granted.pass;
        mount.innerHTML = "";
        paint("ok", "Verified");
        emit("verified", { pass: granted.pass, action: action });
        if (callbacks.done) callbacks.done(granted.pass);
        // A pass lasts five minutes. Earn a fresh one shortly before, a few times, for someone still filling the form in.
        var wait = Math.max(granted.expires_at * 1000 - Date.now() - 30000, 5000);
        state.timer = setTimeout(function () {
          clear(true);
          if (execution === "render" && state.refreshes++ < 5 && document.visibilityState !== "hidden") run();
          else paint("idle", "Verification expired", "It runs again when you send the form");
        }, wait);
        return granted.pass;
      }, function (error) {
        state.running = null;
        var blocked = error && (error.code === "too_many_attempts" || error.status === 429);
        var minutes = blocked && error.retryAfter ? Math.max(1, Math.ceil(error.retryAfter / 60)) : 0;
        paint("bad", blocked ? "Too many attempts" : "Couldn't verify", blocked ? (minutes ? "Try again in " + minutes + " min" : "Try again later") : error.message, !blocked);
        emit("error", { code: error.code, message: error.message });
        if (callbacks.error) callbacks.error(error);
        throw error;
      });
      return state.running;
    }

    // A form whose pass is missing waits for one, then submits itself.
    if (form) {
      form.addEventListener("submit", function (event) {
        if (state.pass && state.expiresAt * 1000 > Date.now() + 2000) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        var submitter = event.submitter;
        run().then(function () {
          if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
          else form.submit();
        }, function () {});
      }, true);
      if (execution === "interaction") {
        var once = function () { form.removeEventListener("focusin", once); form.removeEventListener("input", once); run().catch(function () {}); };
        form.addEventListener("focusin", once);
        form.addEventListener("input", once);
      }
    }

    state.execute = run;
    state.reset = function () { clear(false); paint("idle", "Not verified yet", "Runs when you send the form"); };
    state.remove = function () { clear(false); el.innerHTML = ""; delete widgets[id]; delete el.__pawabaseCaptcha; };
    widgets[id] = state;
    el.__pawabaseCaptcha = id;

    if (execution === "render") run().catch(function () {});
    else paint("idle", "Not verified yet", execution === "submit" ? "Runs when you send the form" : "Runs when you start typing");
    return id;
  }

  function find(id) {
    if (id === undefined) { for (var key in widgets) return widgets[key]; return null; }
    if (typeof id === "string" && widgets[id]) return widgets[id];
    var el = typeof id === "string" ? document.querySelector(id) : id;
    return el && el.__pawabaseCaptcha ? widgets[el.__pawabaseCaptcha] : null;
  }

  function scan() {
    var found = document.querySelectorAll(".pawabase-captcha");
    for (var i = 0; i < found.length; i++) if (!found[i].__pawabaseCaptcha) render(found[i]);
  }

  window.pawabaseCaptcha = {
    version: VERSION,
    config: config,
    render: render,
    execute: function (id) { var w = find(id); return w ? w.execute() : Promise.reject(new Error("No such widget.")); },
    getResponse: function (id) { var w = find(id); return w && w.pass && w.expiresAt * 1000 > Date.now() ? w.pass : ""; },
    reset: function (id) { var w = find(id); if (w) w.reset(); },
    remove: function (id) { var w = find(id); if (w) w.remove(); },
    /** Earn a pass with no element: for a fetch() your page makes. Only the built-in check and invisible providers can run this way. */
    solve: function (action) {
      var mount = document.createElement("div");
      mount.style.display = "none";
      document.body.appendChild(mount);
      return earn(action || "form", mount, "auto", "invisible").then(function (granted) { mount.remove(); return granted.pass; }, function (error) { mount.remove(); throw error; });
    },
    /** @internal exposed for tests: the same search the workers run. */
    _searchNonce: searchNonce,
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", scan);
  else scan();
  var onload = current && current.getAttribute("data-onload");
  if (onload && typeof window[onload] === "function") window[onload]();
})();
