// FileAtlas 唯讀網頁介面（M8，D30）。不用框架、不載入外部資源。
// 所有資料都經 /ui/api（伺服器端走 AtlasService，含驗證、masking、audit）；
// 畫面一律以 textContent 建立，不把伺服器資料塞進 innerHTML。
"use strict";

(() => {
  const API = "api";
  const state = { me: null, targets: [], target: null };
  const $ = (id) => document.getElementById(id);

  // ---- 小工具 ---------------------------------------------------------------

  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat(Infinity)) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  function icon(kind) {
    const svg = document.createElementNS(SVG_NS, "svg");
    for (const [k, v] of Object.entries({ width: 18, height: 18, viewBox: "0 0 24 24", fill: "none",
      stroke: "currentColor", "stroke-width": 1.8, "stroke-linejoin": "round", "aria-hidden": "true" })) {
      svg.setAttribute(k, v);
    }
    svg.setAttribute("class", kind === "dir" ? "icon icon-dir" : "icon");
    const paths = kind === "dir"
      ? ["M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"]
      : ["M6 3h8l4 4v14H6z", "M14 3v4h4"];
    for (const d of paths) {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      svg.append(p);
    }
    return svg;
  }

  function bytes(n) {
    if (n === null || n === undefined) return "—";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    let v = n;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i += 1; }
    return (i === 0 ? v : v.toFixed(v < 10 ? 1 : 0)) + " " + units[i];
  }

  function when(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const p = (x) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  const num = (n) => (n ?? 0).toLocaleString("zh-TW");

  const CHANGE = { added: ["新增", "chip"], modified: ["修改", "chip chip-mute"], moved: ["搬移", "chip chip-path"],
    deleted: ["刪除", "chip chip-warn"], metadata: ["屬性", "chip chip-mute"] };
  const PLAN_STATUS = { suggested: ["建議（僅匯出）", "chip chip-mute"], pending_approval: ["待核准", "chip chip-warn"],
    approved: ["已核准", "chip"], rejected: ["已拒絕", "chip chip-mute"], executing: ["執行中", "chip"],
    succeeded: ["已執行", "chip chip-ok"], failed: ["失敗", "chip chip-warn"],
    partially_done: ["部分完成", "chip chip-warn"], undone: ["已還原", "chip chip-mute"] };
  const OPS = { mkdir: "建立資料夾", move: "搬移", rename: "改名", remove: "移除（入隔離區）" };
  const label = (map, key) => (map[key] || [key, "chip chip-mute"]);
  const chip = (text, cls) => h("span", { class: cls || "chip" }, text);

  function storeGet(k) { try { return sessionStorage.getItem(k); } catch { return null; } }
  function storeSet(k, v) { try { sessionStorage.setItem(k, v); } catch { /* 私密模式等情況：忽略 */ } }

  // ---- API ------------------------------------------------------------------

  class HttpError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }

  async function api(path, params, opts) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(params || {})) {
      if (v !== null && v !== undefined && v !== "") qs.set(k, v);
    }
    const url = API + path + (qs.toString() ? "?" + qs : "");
    const res = await fetch(url, { credentials: "same-origin", ...opts,
      headers: { "Accept": "application/json", "X-FileAtlas": "1", ...((opts && opts.headers) || {}) } });
    let body = null;
    try { body = await res.json(); } catch { body = null; }
    if (!res.ok) {
      const msg = body && typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`;
      if (res.status === 401 && path !== "/login") showLogin(path === "/me" ? null : msg);
      throw new HttpError(res.status, msg);
    }
    return body;
  }

  const tpath = (suffix) => `/targets/${encodeURIComponent(state.target)}${suffix}`;

  // ---- 路由 -----------------------------------------------------------------

  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [view, query] = raw.split("?");
    return { view: view || "browse", params: new URLSearchParams(query || "") };
  }

  function go(view, params) {
    const qs = new URLSearchParams(params || {}).toString();
    location.hash = "#/" + view + (qs ? "?" + qs : "");
  }

  const VIEWS = { browse: viewBrowse, file: viewFile, search: viewSearch, dups: viewDups,
    changes: viewChanges, stats: viewStats, plans: viewPlans, plan: viewPlan };
  const NAV_OF = { file: "browse", plan: "plans" };

  let renderSeq = 0;
  async function render() {
    if (!state.me) return;
    const { view, params } = parseHash();
    const fn = VIEWS[view] || viewBrowse;
    const active = NAV_OF[view] || (VIEWS[view] ? view : "browse");
    for (const a of document.querySelectorAll(".sidenav a")) {
      if (a.dataset.view === active) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
    const seq = ++renderSeq;
    const main = $("main");
    main.replaceChildren(h("p", { class: "loading" }, "載入中…"));
    try {
      const node = await fn(params);
      if (seq === renderSeq) main.replaceChildren(node);
    } catch (err) {
      if (seq !== renderSeq || err.status === 401) return;
      main.replaceChildren(h("div", { class: "card pad" }, h("p", { class: "error", role: "alert" }, err.message)));
    }
  }

  // ---- 登入 / 登出 ----------------------------------------------------------

  function showLogin(message) {
    state.me = null;
    $("app").hidden = true;
    $("login").hidden = false;
    const e = $("login-error");
    e.hidden = !message;
    e.textContent = message || "";
    $("username").focus();
  }

  async function start() {
    try {
      state.me = await api("/me");
    } catch {
      return;  // 401 時 api() 已切到登入畫面
    }
    const res = await api("/targets");
    state.targets = res.items;
    const wanted = storeGet("fa.target");
    state.target = (state.targets.find((t) => t.name === wanted) || state.targets[0] || {}).name || null;
    const sel = $("target");
    sel.replaceChildren(...state.targets.map((t) => h("option", { value: t.name }, t.name)));
    if (state.target) sel.value = state.target;
    $("who").textContent = state.me.user;
    $("login").hidden = true;
    $("app").hidden = false;
    updateMaskedChip();
    if (!state.target) {
      $("main").replaceChildren(h("div", { class: "card pad" }, "這個帳號沒有可瀏覽的 target。"));
      return;
    }
    render();
  }

  function currentTarget() { return state.targets.find((t) => t.name === state.target) || {}; }
  function masked() { return currentTarget().display === "masked"; }
  function updateMaskedChip() { $("masked-chip").hidden = !masked(); }

  $("login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = ev.submitter;
    if (btn) btn.disabled = true;
    try {
      await api("/login", null, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: $("username").value, password: $("password").value }) });
      $("password").value = "";
      $("login-error").hidden = true;
      await start();
    } catch (err) {
      $("login-error").hidden = false;
      $("login-error").textContent = err.message;
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  $("logout").addEventListener("click", async () => {
    try { await api("/logout", null, { method: "POST" }); } catch { /* 已失效也沒關係 */ }
    showLogin("已登出");
  });

  $("target").addEventListener("change", (ev) => {
    state.target = ev.target.value;
    storeSet("fa.target", state.target);
    updateMaskedChip();
    go("browse");
    render();
  });

  window.addEventListener("hashchange", render);

  // ---- 共用元件 -------------------------------------------------------------

  function table(headers, rows, emptyText) {
    if (!rows.length) return h("div", { class: "card" }, h("p", { class: "empty" }, emptyText || "沒有資料"));
    return h("div", { class: "card table-wrap" },
      h("table", { class: "tbl" },
        h("thead", null, h("tr", null, headers.map((x) => h("th", { scope: "col", class: x.cls || null }, x.label || x)))),
        h("tbody", null, rows)));
  }

  function fileLink(item) {
    return h("button", { type: "button", class: "linkbtn mono",
      onclick: () => (item.kind === "dir" ? go("browse", { path: item.path }) : go("file", { id: item.id })) },
    item.path || item.name || "/");
  }

  function kv(pairs) {
    return h("dl", { class: "kv" }, pairs.filter((p) => p).map(([k, v]) => [h("dt", null, k), h("dd", null, v)]));
  }

  function moreButton(text, onclick) {
    return h("button", { type: "button", class: "btn btn-ghost", onclick }, text);
  }

  // ---- 瀏覽 -----------------------------------------------------------------

  async function viewBrowse(params) {
    const path = params.get("path") || "";
    const res = await api(tpath("/tree"), { path });
    const node = res.tree;
    const segs = path ? path.split("/") : [];
    const crumbs = [h("button", { type: "button", class: "linkbtn mono", onclick: () => go("browse") }, state.target)];
    segs.forEach((seg, i) => {
      const sub = segs.slice(0, i + 1).join("/");
      crumbs.push(h("span", { class: "sep", "aria-hidden": "true" }, "/"));
      crumbs.push(h("button", { type: "button", class: "linkbtn mono", onclick: () => go("browse", { path: sub }) }, seg));
    });
    const kids = node.children || [];
    const rows = kids.map((k) => h("tr", null,
      h("td", null, h("div", { class: "name-cell" }, icon(k.kind),
        h("button", { type: "button", class: "linkbtn mono",
          onclick: () => (k.kind === "dir" ? go("browse", { path: k.path }) : go("file", { id: k.id })) },
        k.name + (k.kind === "dir" ? "/" : "")))),
      h("td", { class: "num mono" }, bytes(k.size)),
      h("td", { class: "nowrap mono" }, when(k.modified)),
      h("td", { class: "num" }, k.kind === "dir" ? `${num(k.files)} 檔／${num(k.dirs)} 夾` : (k.ext || "—"))));
    return h("div", { class: "stack" },
      h("nav", { class: "crumbs", "aria-label": "路徑" }, crumbs),
      h("p", { class: "hint" }, `這一層：${num(node.files)} 個檔案、${num(node.dirs)} 個資料夾（含子資料夾），共 ${bytes(node.size)}`),
      table([{ label: "名稱" }, { label: "大小", cls: "num" }, { label: "修改時間" }, { label: "內容", cls: "num" }],
        rows, "這個資料夾是空的"),
      node.more ? h("p", { class: "hint" },
        `另有 ${num(node.more.count)} 項（${bytes(node.more.size)}）未列出；資料夾在前、依大小排序。要找特定檔案請用「搜尋」並指定路徑。`) : null);
  }

  // ---- 檔案詳情 -------------------------------------------------------------

  async function viewFile(params) {
    const res = await api(tpath("/file"), { id: params.get("id") });
    const e = res.entry;
    const parent = e.path.includes("/") ? e.path.slice(0, e.path.lastIndexOf("/")) : "";
    const hash = e.hash || {};
    const basic = [
      ["路徑", h("span", { class: "mono" }, e.path)],
      ["大小", `${bytes(e.size)}（${num(e.size)} bytes）`],
      ["修改時間", when(e.modified)],
      e.created ? ["建立時間", when(e.created)] : null,
      ["MIME", h("span", { class: "mono" }, e.mime || "—")],
      e.owner ? ["擁有者", e.owner] : null,
      e.is_sensitive ? ["內容 hash", "不擷取（敏感檔只記錄存在）"]
        : ["內容 hash", h("span", { class: "mono" }, hash.xxh3_128 ? `xxh3 ${hash.xxh3_128}${hash.partial ? "（部分）" : ""}` : "—")],
      hash.sha256 ? ["SHA-256", h("span", { class: "mono" }, hash.sha256)] : null,
    ];
    const featPairs = [];
    for (const [group, values] of Object.entries(e.features || {})) {
      if (!values || group === "hash" || group === "mime") continue;
      for (const [k, v] of Object.entries(values)) {
        featPairs.push([`${group}.${k}`, typeof v === "object" ? JSON.stringify(v) : String(v)]);
      }
    }
    const flags = [];
    if (e.is_sensitive) flags.push(chip("敏感檔", "chip chip-warn"));
    if (e.is_placeholder) flags.push(chip("雲端佔位檔", "chip chip-mute"));
    if (e.needs_recheck) flags.push(chip("待重新檢查", "chip chip-mute"));
    const history = (e.recent_changes || []).map((c) => {
      const [text, cls] = label(CHANGE, c.change);
      const detail = c.change === "moved" && c.from ? `${c.from} → ${c.to}` : (c.to || c.from || "");
      return h("li", null, h("span", { class: "mono" }, when(c.at)), chip(text, cls), h("span", { class: "mono" }, detail));
    });
    return h("div", { class: "stack" },
      h("div", { class: "row" },
        h("button", { type: "button", class: "btn btn-ghost", onclick: () => go("browse", { path: parent }) }, "返回資料夾"),
        h("h1", { class: "mono" }, e.name), flags),
      h("div", { class: "grid" },
        h("section", { class: "card pad" }, h("h2", null, "基本資料"), kv(basic)),
        h("section", { class: "card pad" }, h("h2", null, "擷取特徵"),
          featPairs.length ? kv(featPairs) : h("p", { class: "hint" }, e.is_sensitive ? "敏感檔不擷取任何內容特徵。" : "沒有擷取到特徵。"),
          masked() ? h("p", { class: "note-warn" }, "masked：標題、作者、摘要等欄位不顯示。") : null,
          h("div", { class: "row" }, (e.tags || []).map((t) => chip(t))))),
      h("section", { class: "card pad" }, h("h2", null, "近期變更"),
        history.length ? h("ol", { class: "timeline" }, history) : h("p", { class: "hint" }, "沒有紀錄")),
      h("p", { class: "hint" }, "網頁不提供檔案內容、預覽或下載；要處理檔案請透過 Plan，並在主機的 CLI 核准。"));
  }

  // ---- 搜尋 -----------------------------------------------------------------

  const SEARCH_FIELDS = [
    ["name_contains", "檔名包含", "text"], ["text", "內文包含", "text"], ["ext", "副檔名", "text"],
    ["tag", "標籤", "text"], ["path", "限定路徑", "text"], ["min_size", "最小 bytes", "number"],
    ["max_size", "最大 bytes", "number"], ["modified_after", "修改日期起", "date"], ["modified_before", "修改日期迄", "date"],
  ];

  async function viewSearch(params) {
    const isMasked = masked();
    const inputs = {};
    const fields = SEARCH_FIELDS.map(([key, text, type]) => {
      const disabled = isMasked && (key === "name_contains" || key === "text");
      const input = h("input", { id: "q-" + key, name: key, type, value: params.get(key) || "", disabled,
        placeholder: disabled ? "masked 不支援" : null, min: type === "number" ? "0" : null });
      inputs[key] = input;
      return h("div", { class: "field" }, h("label", { for: "q-" + key }, text), input);
    });
    const sort = h("select", { id: "q-sort" },
      [["path", "路徑"], ["name", "名稱"], ["size", "大小"], ["modified", "修改時間"]]
        .filter(([v]) => !(isMasked && (v === "path" || v === "name")))
        .map(([v, t]) => h("option", { value: v }, t)));
    sort.value = params.get("sort") || (isMasked ? "size" : "path");
    const order = h("select", { id: "q-order" }, h("option", { value: "asc" }, "遞增"), h("option", { value: "desc" }, "遞減"));
    order.value = params.get("order") || (sort.value === "size" || sort.value === "modified" ? "desc" : "asc");
    const form = h("form", { class: "card pad form-grid", onsubmit: (ev) => {
      ev.preventDefault();
      const q = { run: "1", sort: sort.value, order: order.value };
      for (const [k, el] of Object.entries(inputs)) if (el.value && !el.disabled) q[k] = el.value;
      go("search", q);
    } },
    fields,
    h("div", { class: "field" }, h("label", { for: "q-sort" }, "排序"), sort),
    h("div", { class: "field" }, h("label", { for: "q-order" }, "方向"), order),
    h("button", { class: "btn", type: "submit" }, "搜尋"));
    const out = h("div", { class: "stack" });
    const page = h("div", { class: "stack" }, form,
      isMasked ? h("p", { class: "note-warn" }, "masked 模式不支援依檔名或內文搜尋、也不能依名稱或路徑排序；標籤只有依副檔名 / 類型產生的。") : null,
      out);
    if (params.get("run")) {
      const q = { sort: sort.value, order: order.value, limit: 50 };
      for (const [k] of SEARCH_FIELDS) if (params.get(k)) q[k] = params.get(k);
      for (const k of ["modified_after", "modified_before"]) if (q[k]) q[k] = new Date(q[k]).toISOString();
      await loadResults(out, q);
    }
    return page;
  }

  async function loadResults(out, q) {
    const res = await api(tpath("/files"), q);
    const rows = res.items.map(resultRow);
    const tbody = h("tbody", null, rows);
    const summary = h("p", { class: "hint" }, `共 ${num(res.total)} 筆`);
    out.replaceChildren(summary, res.items.length
      ? h("div", { class: "card table-wrap" }, h("table", { class: "tbl" },
        h("thead", null, h("tr", null, h("th", { scope: "col" }, "路徑"), h("th", { scope: "col", class: "num" }, "大小"),
          h("th", { scope: "col" }, "修改時間"), h("th", { scope: "col" }, "類型"))), tbody))
      : h("div", { class: "card" }, h("p", { class: "empty" }, "沒有符合的檔案")));
    let cursor = res.next_cursor;
    if (cursor) {
      const btn = moreButton("載入更多", async () => {
        btn.disabled = true;
        const next = await api(tpath("/files"), { ...q, cursor });
        tbody.append(...next.items.map(resultRow));
        cursor = next.next_cursor;
        if (cursor) btn.disabled = false; else btn.remove();
      });
      out.append(btn);
    }
  }

  function resultRow(r) {
    return h("tr", null,
      h("td", null, h("div", { class: "name-cell" }, icon(r.kind), fileLink(r))),
      h("td", { class: "num mono" }, bytes(r.size)),
      h("td", { class: "nowrap mono" }, when(r.modified)),
      h("td", { class: "mono" }, r.mime || r.ext || "—"));
  }

  // ---- 重複檔 ---------------------------------------------------------------

  async function viewDups() {
    const list = h("div", { class: "stack" });
    const page = h("div", { class: "stack" }, h("p", { class: "hint" }, "依內容 hash 分組，最浪費空間的在前。"), list);
    let cursor = null;
    const load = async () => {
      const res = await api(tpath("/duplicates"), { cursor });
      if (!res.items.length && !cursor) list.append(h("div", { class: "card" }, h("p", { class: "empty" }, "沒有重複檔")));
      for (const g of res.items) {
        list.append(h("section", { class: "card pad" },
          h("div", { class: "row" },
            h("span", null, "單檔 ", h("strong", { class: "mono" }, bytes(g.size))),
            h("span", null, `${g.copies} 份`),
            h("span", null, "浪費 ", h("strong", { class: "mono" }, bytes(g.wasted))),
            g.confidence !== "exact" ? chip("hash 為部分比對", "chip chip-mute") : null),
          h("ul", { class: "timeline" }, g.files.map((f) => h("li", null, fileLink(f), h("span", { class: "hint mono" }, when(f.modified)))))));
      }
      cursor = res.next_cursor;
      return cursor;
    };
    if (await load()) {
      const btn = moreButton("載入更多", async () => { btn.disabled = true; if (await load()) btn.disabled = false; else btn.remove(); });
      page.append(btn);
    }
    return page;
  }

  // ---- 變更歷史 -------------------------------------------------------------

  async function viewChanges(params) {
    const days = Number(params.get("days") || 7);
    const since = new Date(Date.now() - days * 86400000).toISOString();
    const res = await api(tpath("/changes"), { since });
    const daySel = h("select", { id: "days" }, [1, 7, 30, 90, 365].map((d) => h("option", { value: d }, `最近 ${d} 天`)));
    daySel.value = String(days);
    daySel.addEventListener("change", () => go("changes", { days: daySel.value }));
    const summary = Object.entries(res.summary || {}).map(([k, n]) => {
      const [text, cls] = label(CHANGE, k);
      return chip(`${text} ${num(n)}`, cls);
    });
    const row = (c) => {
      const [text, cls] = label(CHANGE, c.change);
      return h("tr", null,
        h("td", { class: "nowrap mono" }, when(c.at)),
        h("td", null, chip(text, cls)),
        h("td", { class: "mono" }, c.change === "moved" && c.old_path ? `${c.old_path} → ${c.path}` : c.path),
        h("td", { class: "num mono" }, c.kind === "dir" ? "資料夾" : bytes(c.size)));
    };
    const tbody = h("tbody", null, res.items.map(row));
    const page = h("div", { class: "stack" },
      h("div", { class: "row" }, h("div", { class: "field field-inline" }, h("label", { for: "days" }, "期間"), daySel), summary),
      res.items.length ? h("div", { class: "card table-wrap" }, h("table", { class: "tbl" },
        h("thead", null, h("tr", null, ["時間", "類型", "路徑", "大小"].map((x) => h("th", { scope: "col" }, x)))), tbody))
        : h("div", { class: "card" }, h("p", { class: "empty" }, "這段期間沒有變更")),
      masked() ? h("p", { class: "note-warn" }, "masked：搬移只顯示目前的假名路徑，不顯示原路徑。") : null);
    let cursor = res.next_cursor;
    if (cursor) {
      const btn = moreButton("載入更多", async () => {
        btn.disabled = true;
        const next = await api(tpath("/changes"), { since, cursor });
        tbody.append(...next.items.map(row));
        cursor = next.next_cursor;
        if (cursor) btn.disabled = false; else btn.remove();
      });
      page.append(btn);
    }
    return page;
  }

  // ---- 統計與掃描 -----------------------------------------------------------

  async function viewStats() {
    const [stats, scan] = await Promise.all([api(tpath("/stats")), api(tpath("/scan-status"))]);
    const s = stats.summary;
    const maxSize = Math.max(1, ...stats.by_type.map((t) => t.size));
    const kpis = [["檔案數", num(s.files)], ["資料夾數", num(s.dirs)], ["總容量", bytes(s.size)],
      [`${stats.stale.older_than_days} 天未修改`, `${bytes(stats.stale.size)}（${num(stats.stale.files)} 檔）`]];
    const runs = scan.runs.map((r) => {
      const [text, cls] = r.status === "succeeded" ? ["成功", "chip chip-ok"]
        : r.status === "running" ? ["執行中", "chip"] : [r.status, r.status === "failed" ? "chip chip-warn" : "chip chip-mute"];
      return h("tr", null,
        h("td", { class: "mono" }, `#${r.id}`),
        h("td", null, chip(text, cls)),
        h("td", null, r.mode === "full" ? "全量" : "增量"),
        h("td", null, r.trigger),
        h("td", { class: "nowrap mono" }, when(r.started)),
        h("td", { class: "num mono" }, num(r.scanned)),
        h("td", { class: "num" }, `+${num(r.added)} ~${num(r.modified)} →${num(r.moved)} −${num(r.deleted)}`),
        h("td", { class: "num" }, num(r.errors)));
    });
    const largest = stats.largest.map((f) => h("tr", null, h("td", null, fileLink(f)), h("td", { class: "num mono" }, bytes(f.size))));
    return h("div", { class: "stack" },
      h("div", { class: "kpis" }, kpis.map(([k, v]) => h("div", { class: "card pad" },
        h("div", { class: "kpi-label" }, k), h("div", { class: "kpi-value mono" }, v)))),
      h("div", { class: "grid" },
        h("section", { class: "card pad" }, h("h2", null, "依副檔名（容量）"),
          h("div", { class: "stack" }, stats.by_type.map((t) => {
            const bar = h("div", { class: "bar" });
            bar.style.width = Math.max(1, Math.round((t.size / maxSize) * 100)) + "%";
            return h("div", { class: "bar-row" }, h("span", { class: "mono" }, t.ext),
              h("div", { class: "bar-track", title: `${num(t.files)} 檔` }, bar), h("span", { class: "mono num" }, bytes(t.size)));
          }))),
        h("section", { class: "stack" }, h("h2", null, "最大的檔案"),
          table(["路徑", { label: "大小", cls: "num" }], largest, "沒有檔案"))),
      h("h2", null, "最近的掃描"),
      table(["#", "狀態", "模式", "觸發", "開始", { label: "掃描數", cls: "num" }, { label: "變動", cls: "num" },
        { label: "錯誤", cls: "num" }], runs, "還沒有掃描紀錄"),
      scan.latest_errors.length ? h("section", { class: "card pad" }, h("h2", null, "最近一次掃描的錯誤"),
        h("ul", { class: "timeline" }, scan.latest_errors.map((e) => h("li", null, chip(e.type, "chip chip-warn"),
          h("span", { class: "mono" }, e.path || "(已不存在)"), e.message ? h("p", { class: "hint full" }, e.message) : null)))) : null);
  }

  // ---- Plan -----------------------------------------------------------------

  async function viewPlans(params) {
    const res = await api(tpath("/plans"), { status: params.get("status") });
    const statusSel = h("select", { id: "plan-status" }, h("option", { value: "" }, "全部"),
      Object.entries(PLAN_STATUS).map(([k, [t]]) => h("option", { value: k }, t)));
    statusSel.value = params.get("status") || "";
    statusSel.addEventListener("change", () => go("plans", statusSel.value ? { status: statusSel.value } : {}));
    const rows = res.items.map((p) => {
      const [text, cls] = label(PLAN_STATUS, p.status);
      const ops = Object.entries(p.ops || {}).map(([op, n]) => `${OPS[op] || op} ${num(n)}`).join("、") || "—";
      return h("tr", null,
        h("td", null, h("a", { href: `#/plan?id=${p.plan_id}`, class: "mono" }, `#${p.plan_id}`)),
        h("td", null, p.title),
        h("td", null, ops),
        h("td", null, chip(text, cls)),
        h("td", { class: "nowrap mono" }, when(p.created)));
    });
    return h("div", { class: "stack" },
      h("p", { class: "hint" }, "這個 target 的 Plan，只能查看。核准、拒絕、執行、還原都要在主機上用 CLI，例如 ",
        h("code", null, "fileatlas plan approve <id>"), "。"),
      h("div", { class: "field field-inline" }, h("label", { for: "plan-status" }, "狀態"), statusSel),
      table(["#", "標題", "操作", "狀態", "提出時間"], rows, "沒有 Plan"));
  }

  async function viewPlan(params) {
    const p = await api(tpath(`/plans/${encodeURIComponent(params.get("id"))}`));
    const [text, cls] = label(PLAN_STATUS, p.status);
    const rows = p.ops.map((o) => h("tr", null,
      h("td", { class: "mono" }, o.seq),
      h("td", null, OPS[o.op] || o.op),
      h("td", { class: "mono" }, o.source || "—"),
      h("td", { class: "mono" }, o.dest || "—"),
      h("td", null, o.status, o.error ? h("div", { class: "error" }, o.error) : null)));
    return h("div", { class: "stack" },
      h("div", { class: "row" },
        h("a", { href: "#/plans", class: "btn btn-ghost" }, "返回列表"),
        h("h1", null, `#${p.plan_id} ${p.title}`), chip(text, cls)),
      h("section", { class: "card pad" }, kv([
        ["提出時間", when(p.created)],
        ["模式", p.mode],
        p.rationale ? ["理由", p.rationale] : null,
        p.next_step ? ["下一步", p.next_step] : null,
      ])),
      table(["#", "操作", "來源", "目的地", "狀態"], rows, "沒有操作"));
  }

  start();
})();
