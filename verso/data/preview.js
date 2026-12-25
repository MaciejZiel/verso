"use strict";
// Preview page. Python calls window.verso.update(payload), window.verso.setDark(bool) and window.verso.setAccent(colors).
// Translated strings arrive in window.VERSO_I18N (built by render.build_page).

(function () {
  const T = Object.assign(
    {
      contents: "Contents",
      searchJson: "Search keys and values…",
      expandAll: "Expand All",
      collapseAll: "Collapse All",
      raw: "Raw",
      matches: "Matches: {count}",
      noPreview: "No preview for this file type.",
      searchTable: "Filter rows…",
      rows: "Rows: {count}",
      truncated: "Showing the first {shown} of {total} rows",
      emptyTable: "The file has no rows.",
      copyPath: "Copy Path",
      copyValue: "Copy Value",
      copied: "Copied",
      pathHint: "Text to find, or a path such as $.items[*].name to show only the matching nodes",
      badPath: "Invalid path",
      copyColumn: "Copy Column",
      copyMarkdown: "Copy as Markdown Table",
      statCount: "Count",
      statSum: "Sum",
      statMin: "Min",
      statMax: "Max",
      statMean: "Mean",
      copyLink: "Copy Link to Section",
    },
    window.VERSO_I18N || {},
  );
  const root = document.getElementById("root");
  let lastMarkdown = null;
  let current = null;
  let jsonState = { open: new Set(["$"]), raw: false, query: "", selected: null, shown: new Map() };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ---------- vendored libraries (loaded once, on demand) ----------
  const loaded = {};
  function loadScript(path) {
    if (!loaded[path]) {
      loaded[path] = new Promise((resolve, reject) => {
        const script = document.createElement("script");
        script.src = window.VERSO_VENDOR + path;
        script.onload = resolve;
        script.onerror = reject;
        document.head.append(script);
      });
    }
    return loaded[path];
  }
  function loadStyle(path) {
    if (!loaded[path]) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = window.VERSO_VENDOR + path;
      document.head.append(link);
      loaded[path] = true;
    }
  }

  function renderMath(container) {
    const nodes = container.querySelectorAll(".math");
    if (!nodes.length) return;
    loadStyle("katex/katex.min.css");
    loadScript("katex/katex.min.js").then(() => {
      nodes.forEach((node) => {
        const tex = node.textContent;
        try {
          window.katex.render(tex, node, { displayMode: node.classList.contains("math-display"), throwOnError: false });
        } catch (error) {
          node.classList.add("math-error");
          node.title = String(error);
        }
      });
    });
  }

  let mermaidTheme = null;
  function renderMermaid(container) {
    const nodes = container.querySelectorAll("pre.mermaid");
    if (!nodes.length) return;
    loadScript("mermaid/mermaid.min.js").then(() => {
      const theme = document.documentElement.classList.contains("dark") ? "dark" : "default";
      if (theme !== mermaidTheme) {
        window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme });
        mermaidTheme = theme;
      }
      window.mermaid.run({ nodes, suppressErrors: true });
    });
  }

  // ---------- Markdown ----------
  function renderMarkdown(payload) {
    let layout = document.getElementById("layout");
    if (!layout || current !== "markdown") {
      root.innerHTML = "";
      layout = el("div");
      layout.id = "layout";
      const content = el("article", "markdown");
      content.id = "content";
      const toc = el("nav");
      toc.id = "toc";
      layout.append(content, toc);
      root.append(layout);
    }
    const content = document.getElementById("content");
    const folds = foldState(content);
    content.innerHTML = payload.html || "";
    restoreFolds(content, folds);
    const features = payload.features || {};
    if (features.math) renderMath(content);
    if (features.mermaid) renderMermaid(content);
    addHeadingAnchors(content);
    lastMarkdown = payload;
    const toc = document.getElementById("toc");
    toc.innerHTML = "";
    const entries = payload.toc || [];
    toc.hidden = entries.length < 3;
    if (!toc.hidden) {
      toc.append(el("div", "toc-title", T.contents));
      const minLevel = Math.min(...entries.map((e) => e[0]));
      for (const [level, id, name] of entries) {
        const a = el("a", "", name);
        a.href = "#" + id;
        a.dataset.target = id;
        a.style.paddingInlineStart = 6 + (level - minLevel) * 12 + "px";
        toc.append(a);
      }
      highlightToc();
    }
  }

  // Folded callouts (<details>) keep what the reader opened or closed when the text changes: matched by
  // position while their number stays the same (lines added above shift data-line), else by data-line.
  // A change of the callout's own default ("[!tip]-" to "+") wins over the remembered state.
  const foldDefault = new WeakMap(); // <details> → open as rendered (kept off the DOM, so exports don't carry it)
  function foldState(content) {
    return Array.from(content.querySelectorAll("details"), (node) => ({
      line: node.dataset.line,
      initial: foldDefault.get(node),
      open: node.open && !printUnfolded.includes(node), // opened only for printing
    }));
  }

  function restoreFolds(content, previous) {
    const nodes = content.querySelectorAll("details");
    const byLine = new Map(previous.filter((p) => p.line !== undefined).map((p) => [p.line, p]));
    nodes.forEach((node, i) => {
      foldDefault.set(node, node.open);
      const before = nodes.length === previous.length ? previous[i] : byLine.get(node.dataset.line);
      if (before && before.initial === node.open) node.open = before.open;
    });
  }

  // Opens the folded callouts around node, so a link to a heading inside one shows it.
  function unfold(node) {
    for (let details = node.closest("details"); details; details = details.parentElement.closest("details")) {
      details.open = true;
    }
  }

  // Printing and PDF show folded callouts open; the preview closes them again afterwards.
  let printUnfolded = [];
  window.addEventListener("beforeprint", () => {
    printUnfolded = Array.from(document.querySelectorAll("#content details:not([open])"));
    printUnfolded.forEach((node) => (node.open = true));
  });
  window.addEventListener("afterprint", () => {
    printUnfolded.forEach((node) => (node.open = false));
    printUnfolded = [];
  });

  // A "#" link at the start of each heading (its text comes from CSS, so the heading's text stays the same).
  // Only these links copy their target: raw HTML in the file may also have class="heading-anchor", and a
  // click on it must not put text of the file's choosing on the clipboard.
  const ownAnchors = new WeakSet();
  function addHeadingAnchors(content) {
    for (const heading of content.querySelectorAll("h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]")) {
      const anchor = el("a", "heading-anchor");
      ownAnchors.add(anchor);
      anchor.href = "#" + heading.id;
      anchor.title = T.copyLink;
      heading.prepend(anchor);
    }
  }

  function highlightToc() {
    if (document.documentElement.classList.contains("outline-shown")) return; // the sidebar shows the sections
    const links = document.querySelectorAll("#toc a");
    if (!links.length) return;
    let active = links[0];
    for (const link of links) {
      const heading = document.getElementById(link.dataset.target);
      if (heading && heading.getBoundingClientRect().top < 120) active = link;
    }
    links.forEach((link) => link.classList.toggle("active", link === active));
  }
  window.addEventListener("scroll", () => requestAnimationFrame(highlightToc), { passive: true });

  // Links inside the document (footnotes, [text](#heading), the TOC) scroll the page instead of navigating.
  document.addEventListener("click", (event) => {
    const link = event.target.closest && event.target.closest('#content a[href^="#"], #toc a');
    if (!link) return;
    let target = null;
    try {
      target = document.getElementById(decodeURIComponent(link.getAttribute("href").slice(1)));
    } catch (error) {
      return; // malformed escape in the href
    }
    if (!target) return;
    event.preventDefault();
    unfold(target);
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.verso;
    if (handler && ownAnchors.has(link)) {
      handler.postMessage(JSON.stringify({ type: "copy", text: link.getAttribute("href") }));
    }
  });

  // ---------- JSON tree ----------
  // Nodes keep the file's key order: {o: [[key, node], …]} object, {a: [node, …]} array, {v: value} scalar,
  // {n: "1.10"} a number as written in the file (a JS number would round it).
  function kindOf(node) {
    if (node.o) return "object";
    if (node.a) return "array";
    if (node.n !== undefined) return "number";
    const value = node.v;
    if (value === null) return "null";
    return typeof value;
  }

  function childrenOf(node) {
    if (node.o) return node.o;
    if (node.a) return node.a.map((child, i) => [i, child]);
    return [];
  }

  function matches(text, query) {
    return query && String(text).toLowerCase().includes(query);
  }

  function withMarks(text, query) {
    const frag = document.createDocumentFragment();
    if (!query) {
      frag.append(text);
      return frag;
    }
    const lower = text.toLowerCase();
    let start = 0;
    let index;
    while ((index = lower.indexOf(query, start)) !== -1) {
      frag.append(text.slice(start, index));
      frag.append(el("mark", "", text.slice(index, index + query.length)));
      start = index + query.length;
    }
    frag.append(text.slice(start));
    return frag;
  }

  function scalarText(node) {
    if (node.n !== undefined) return node.n;
    return typeof node.v === "string" ? node.v : String(node.v);
  }

  // Paths of nodes whose subtree contains a match: they have to be expanded.
  function collectHits(node, path, query, hits) {
    const kind = kindOf(node);
    if (kind !== "object" && kind !== "array") return matches(scalarText(node), query);
    let found = false;
    childrenOf(node).forEach(([key, child], i) => {
      const keyHit = kind === "object" && matches(key, query);
      if (collectHits(child, path + "/" + i, query, hits) || keyHit) found = true;
    });
    if (found) hits.add(path);
    return found;
  }

  // Pretty-printed JSON in file order (JSON.stringify would reorder numeric-looking keys).
  function treeToText(node, indent) {
    const inner = indent + "  ";
    if (node.o) {
      if (!node.o.length) return "{}";
      return "{\n" + node.o.map(([k, v]) => inner + JSON.stringify(k) + ": " + treeToText(v, inner)).join(",\n") + "\n" + indent + "}";
    }
    if (node.a) {
      if (!node.a.length) return "[]";
      return "[\n" + node.a.map((v) => inner + treeToText(v, inner)).join(",\n") + "\n" + indent + "]";
    }
    return node.n !== undefined ? node.n : JSON.stringify(node.v);
  }

  function scalar(node, query) {
    const kind = kindOf(node);
    const text = kind === "string" ? JSON.stringify(node.v) : scalarText(node);
    const cls = { string: "jstr", number: "jnum", boolean: "jbool", null: "jnull" }[kind] || "";
    const span = el("span", cls);
    span.append(withMarks(text, query));
    return span;
  }

  // ---------- tree paths: what the status line shows, Copy Path, the $ filter, jumps to the source ----------
  let treeFormat = "";
  let treeFilter = null; // {matched, ancestors, open}: sets of position paths while a $ path filters the tree
  const IDENTIFIER = /^[A-Za-z_$][\w$]*$/;
  // XML names without their {namespace}: the URI holds "/", which a path could not read back.
  const localName = (key) => String(key).replace(/^(@?)\{[^}]*\}/, "$1");

  function rootInfo() {
    return { label: treeFormat === "xml" ? "" : "$", goto: [], gotoDone: false, inside: false };
  }

  function shownLabel(info) {
    return info.label || "/";
  }

  // JSONPath-like for JSON, YAML, TOML and INI ($.servers[2].host), XPath-like for XML (/rss/item[2]/@id).
  // goto: child positions sent to Python for the source line (for XML, among element children only).
  function childInfos(parent, entries, path) {
    const xml = treeFormat === "xml";
    const totals = new Map();
    const seen = new Map();
    const names = entries.map(([key]) => (xml ? localName(key) : key));
    if (xml) names.forEach((name) => totals.set(name, (totals.get(name) || 0) + 1));
    let elements = 0;
    return entries.map(([key], i) => {
      const info = { goto: parent.goto, gotoDone: parent.gotoDone };
      info.inside = parent.inside || (!!treeFilter && treeFilter.matched.has(path + "/" + i));
      if (!xml) {
        info.label = parent.label + (typeof key === "number" ? "[" + key + "]" : IDENTIFIER.test(key) ? "." + key : "[" + JSON.stringify(key) + "]");
        if (!parent.gotoDone) info.goto = parent.goto.concat(i);
      } else if (key[0] === "@" || key === "#text") {
        info.label = parent.label + "/" + (key === "#text" ? "text()" : names[i]);
        info.gotoDone = true; // attributes and text: the line of their element
      } else {
        const n = (seen.get(names[i]) || 0) + 1;
        seen.set(names[i], n);
        info.label = parent.label + "/" + names[i] + (totals.get(names[i]) > 1 ? "[" + n + "]" : "");
        if (!parent.gotoDone) info.goto = parent.goto.concat(elements);
        elements++;
      }
      return info;
    });
  }

  // A path expression: null when the text is not one (plain search), false when it is malformed,
  // otherwise steps {name | wild | index, desc (..), group (XML: the n-th of the same tags)}.
  // Only text starting with "$." or "$[" (or "/" in XML) is a path: "$ref" and "$schema" stay text.
  // $.a.b, $["a b"], $.items[*].name, $..id, $.list[-1]; for XML also /rss/channel/item[2]/@id and //title.
  function parsePath(text, xml) {
    const s = text.trim();
    if (xml && s[0] === "/") return parseXPath(s);
    if (!/^\$[.[]/.test(s)) return null;
    const steps = [];
    let i = 1;
    while (i < s.length) {
      let desc = false;
      if (s.startsWith("..", i)) {
        desc = true;
        i += 2;
      } else if (s[i] === ".") i += 1;
      else if (s[i] !== "[") return false;
      const rest = s.slice(i);
      let m;
      if (s[i] === "[") {
        m = /^\[\s*(?:(\*)|(-?\d+)|"((?:[^"\\]|\\.)*)"|'([^']*)')\s*\]/.exec(rest);
        if (!m) return false;
        let name = m[4];
        if (m[3] !== undefined) {
          try {
            name = JSON.parse('"' + m[3] + '"');
          } catch (error) {
            return false;
          }
        }
        steps.push({ desc, wild: !!m[1], index: m[2] !== undefined ? Number(m[2]) : undefined, name, group: xml });
      } else {
        m = /^(\*|[^.[\]\s]+)/.exec(rest);
        if (!m) return false;
        steps.push(m[1] === "*" ? { desc, wild: true } : { desc, name: m[1] });
      }
      i += m[0].length;
    }
    return steps;
  }

  function parseXPath(s) {
    const steps = [];
    let i = 0;
    while (i < s.length) {
      let desc = false;
      if (s.startsWith("//", i)) {
        desc = true;
        i += 2;
      } else if (s[i] === "/") i += 1;
      else return false;
      const m = /^([^/[\]\s]+)(?:\[(\d+)\])?/.exec(s.slice(i));
      if (!m || (m[2] !== undefined && Number(m[2]) < 1)) return false;
      i += m[0].length;
      const name = m[1] === "text()" ? "#text" : m[1];
      steps.push(name === "*" ? { desc, wild: true } : { desc, name });
      if (m[2] !== undefined) steps.push({ index: Number(m[2]) - 1, group: true });
    }
    return steps;
  }

  // Position paths ("$/0/2") of the nodes a parsed path selects.
  function evalPath(tree, steps) {
    let current = [[tree, "$"]];
    for (const step of steps) {
      let sources = current;
      if (step.desc) {
        sources = [];
        const stack = current.slice().reverse();
        while (stack.length) {
          const [node, path] = stack.pop();
          sources.push([node, path]);
          const kids = childrenOf(node);
          for (let i = kids.length - 1; i >= 0; i--) stack.push([kids[i][1], path + "/" + i]);
        }
      }
      const next = [];
      const groups = new Map();
      for (const [node, path] of sources) {
        if (step.index === undefined) {
          if (step.name === "#text" && treeFormat === "xml" && "v" in node) next.push([node, path]); // <t>text</t> is a leaf
          childrenOf(node).forEach(([key, child], i) => {
            const named = node.o ? key === step.name || (treeFormat === "xml" && localName(key) === step.name) : String(i) === step.name;
            if (step.wild || named) next.push([child, path + "/" + i]);
          });
        } else if (node.a) {
          const i = step.index < 0 ? node.a.length + step.index : step.index;
          if (i >= 0 && i < node.a.length) next.push([node.a[i], path + "/" + i]);
        } else if (step.group) {
          // XML: item[1] is the second <item> among its siblings
          const parent = path.slice(0, path.lastIndexOf("/"));
          if (!groups.has(parent)) groups.set(parent, []);
          groups.get(parent).push([node, path]);
        }
      }
      groups.forEach((group) => {
        const picked = group[step.index < 0 ? group.length + step.index : step.index];
        if (picked) next.push(picked);
      });
      const seen = new Set();
      current = next.filter(([, path]) => !seen.has(path) && seen.add(path));
    }
    return current.map(([, path]) => path);
  }

  function post(message) {
    const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.verso;
    if (handler) handler.postMessage(JSON.stringify(message));
    return !!handler;
  }

  // The app puts the text on the clipboard (navigator.clipboard needs a secure origin).
  function copyText(text) {
    if (!post({ type: "copy", text }) && navigator.clipboard) navigator.clipboard.writeText(text);
    const status = document.getElementById("json-path");
    if (status) {
      status.textContent = T.copied;
      clearTimeout(status._timer);
      status._timer = setTimeout(showSelectedPath, 1200);
    }
  }

  function showSelectedPath() {
    const status = document.getElementById("json-path");
    const row = document.querySelector(".jrow.jsel");
    if (status) status.textContent = row ? shownLabel(row.parentElement._info) : "";
  }

  function selectRow(row, jump) {
    const old = document.querySelector(".jrow.jsel");
    if (old === row) {
      if (jump) post({ type: "goto", path: row.parentElement._info.goto });
      return;
    }
    if (old) {
      old.classList.remove("jsel");
      old.querySelectorAll(".jactions").forEach((n) => n.remove());
    }
    row.classList.add("jsel");
    const info = row.parentElement._info;
    jsonState.selected = info.path;
    const actions = el("span", "jactions");
    const copyPath = el("button", "", T.copyPath);
    const copyValue = el("button", "", T.copyValue);
    copyPath.addEventListener("click", () => copyText(shownLabel(info)));
    copyValue.addEventListener("click", () => copyText(treeToText(info.node, "")));
    actions.append(copyPath, copyValue);
    row.append(actions);
    showSelectedPath();
    if (jump) post({ type: "goto", path: info.goto });
  }

  function buildNode(key, node, path, isLast, query, counter, info) {
    const kind = kindOf(node);
    const container = kind === "object" || kind === "array";
    const wrapper = el("div", container ? "jnode" : "jleaf");
    const row = el("div", "jrow");
    wrapper.append(row);
    info.node = node;
    info.path = path;
    wrapper._info = info;
    if (treeFilter && treeFilter.matched.has(path)) {
      row.classList.add("jhit");
      counter.n++;
    }

    if (key !== null) {
      const keySpan = el("span", "jkey");
      const isIndex = typeof key === "number";
      if (!isIndex && matches(key, query)) counter.n++;
      keySpan.append(withMarks(isIndex ? String(key) : JSON.stringify(key), isIndex ? "" : query));
      row.append(keySpan, el("span", "jpunct", ": "));
    }

    if (!container) {
      if (matches(scalarText(node), query)) counter.n++;
      row.append(scalar(node, query));
      if (!isLast) row.append(el("span", "jpunct", ","));
      if (path === jsonState.selected) selectRow(row, false);
      return wrapper;
    }

    const entries = childrenOf(node);
    const [open, close] = kind === "array" ? ["[", "]"] : ["{", "}"];
    const toggle = el("span", "jtoggle", "▸");
    row.prepend(toggle);
    row.append(el("span", "jpunct", open));
    // Language-neutral summary: "… 3 }" instead of a word that would need plural forms.
    const summary = el("span", "jsum");
    if (entries.length) {
      summary.append(el("span", "jellipsis", "…"), el("span", "jcount", String(entries.length)));
    }
    summary.append(el("span", "jpunct", close + (isLast ? "" : ",")));
    row.append(summary);

    const kids = el("div", "jn jkids");
    const closing = el("div", "jrow jclose");
    closing.append(el("span", "jpunct", close + (isLast ? "" : ",")));
    wrapper.append(kids, closing);

    let built = false;
    let visible = [];  // indices of the children to show (all of them, or those a path filter keeps)
    let infos = [];
    let done = 0;  // how many of them are built
    function more(until) {
      for (; done < until; done++) {
        const i = visible[done];
        // Paths use positions, not keys: XML repeats tags (<item>…<item>), and each must open on its own.
        kids.append(buildNode(entries[i][0], entries[i][1], path + "/" + i, done === visible.length - 1, query, counter, infos[i]));
      }
      if (done < visible.length) {
        // A big container shows its children in pages: 150,000 rows at once cost the page gigabytes.
        const rest = el("div", "jrow jsum jmore");
        rest.append(el("span", "jellipsis", "…"), el("span", "jcount", String(visible.length - done)));
        rest.addEventListener("click", () => {
          rest.remove();
          more(Math.min(visible.length, done + CHILDREN_PAGE));
          jsonState.shown.set(path, done); // an edit rebuilds the tree: it shows as many again
        });
        kids.append(rest);
      }
    }
    function build() {
      if (built) return;
      built = true;
      infos = childInfos(info, entries, path);
      // With a path filter, only the matches, the nodes leading to them and everything inside them.
      visible = entries.map((_entry, i) => i).filter((i) => !treeFilter || infos[i].inside || treeFilter.ancestors.has(path + "/" + i));
      // While searching, every child is there, so that each match can be shown and counted.
      let until = query ? visible.length : Math.max(CHILDREN_PAGE, jsonState.shown.get(path) || 0);
      const selected = jsonState.selected;
      if (selected && selected.startsWith(path + "/")) {
        // The selected node stays in the tree even when it sits on a later page.
        const at = visible.indexOf(parseInt(selected.slice(path.length + 1), 10));
        if (at >= until) until = (Math.floor(at / CHILDREN_PAGE) + 1) * CHILDREN_PAGE;
      }
      more(Math.min(visible.length, until));
    }
    function setOpen(state) {
      if (state) build();
      wrapper.classList.toggle("jopen", state);
      if (state) openPaths().add(path);
      else openPaths().delete(path);
    }
    wrapper._setOpen = setOpen;
    toggle.addEventListener("click", () => setOpen(!wrapper.classList.contains("jopen")));
    summary.addEventListener("click", () => setOpen(true));
    if (!entries.length) toggle.style.visibility = "hidden";
    if (path === jsonState.selected) selectRow(row, false); // after the row is complete: its buttons go last
    if (openPaths().has(path) && entries.length) setOpen(true);
    return wrapper;
  }

  // While a path filters the tree, nodes open and close in a set of their own, so clearing the
  // filter brings back what the user had open.
  function openPaths() {
    return treeFilter ? treeFilter.open : jsonState.open;
  }

  function setAll(state) {
    // Expanding goes level by level, because children are created only when a node opens.
    if (!state) {
      openPaths().clear();
      document.querySelectorAll(".jnode").forEach((n) => n._setOpen && n._setOpen(false));
      return;
    }
    let pending;
    do {
      pending = [...document.querySelectorAll(".jnode:not(.jopen)")].filter(
        (n) => n._setOpen && n.querySelector(".jtoggle").style.visibility !== "hidden",
      );
      pending.forEach((n) => n._setOpen(true));
    } while (pending.length);
  }

  const CHILDREN_PAGE = 1000; // children of a node built at once; more come with a click on "… N"

  function renderTree(payload) {
    root.innerHTML = "";
    if (payload.error) {
      root.append(el("div", "error", payload.error));
      return;
    }
    const bar = el("div");
    bar.id = "json-bar";
    const search = el("input");
    search.id = "json-search";
    search.type = "search";
    search.placeholder = T.searchJson;
    search.value = jsonState.query;
    search.title = T.pathHint;
    const count = el("span");
    count.id = "json-count";
    const status = el("span");
    status.id = "json-path";
    const expand = el("button", "", T.expandAll);
    const collapse = el("button", "", T.collapseAll);
    const raw = el("button", jsonState.raw ? "on" : "", T.raw);
    bar.append(search, count, expand, collapse);
    if (payload.note) bar.append(el("span", "table-note", payload.note));
    // "Raw" pretty-prints JSON; for YAML/TOML/XML the editor already shows the source.
    if (payload.format === "json") bar.append(raw);
    else jsonState.raw = false;
    bar.append(status);
    root.append(bar);
    treeFormat = payload.format;

    const body = el("div");
    root.append(body);

    function draw() {
      body.innerHTML = "";
      const parsed = parsePath(jsonState.query, payload.format === "xml");
      const matched = parsed ? new Set(evalPath(payload.tree, parsed)) : new Set();
      // A path that selects nothing ("/usr/bin" in XML) is searched for as text.
      const steps = matched.size ? parsed : null;
      treeFilter = null;
      if (steps) {
        const ancestors = new Set();
        matched.forEach((path) => {
          for (let i = path.indexOf("/"); i !== -1; i = path.indexOf("/", i + 1)) ancestors.add(path.slice(0, i));
        });
        treeFilter = { matched, ancestors, open: new Set(ancestors) };
      }
      const query = steps ? "" : jsonState.query.trim().toLowerCase();
      if (jsonState.raw) {
        const pre = el("pre");
        pre.id = "json-raw";
        pre.append(withMarks(treeToText(payload.tree, ""), query));
        body.append(pre);
        count.textContent = "";
        return;
      }
      if (query) {
        const hits = new Set();
        collectHits(payload.tree, "$", query, hits);
        hits.forEach((p) => jsonState.open.add(p));
      }
      const tree = el("div");
      tree.id = "json-tree";
      const counter = { n: 0 };
      const top = rootInfo();
      top.inside = !!treeFilter && treeFilter.matched.has("$");
      tree.append(buildNode(null, payload.tree, "$", true, query, counter, top));
      body.append(tree);
      if (parsed === false && !counter.n) count.textContent = T.badPath;
      else count.textContent = query || steps ? T.matches.replace("{count}", String(counter.n)) : "";
      const first = tree.querySelector(steps ? ".jhit" : "mark");
      if (first && (query || steps)) first.scrollIntoView({ block: "center" });
      // The status line shows the path of the node under the pointer, else of the selected one.
      tree.addEventListener("mouseover", (event) => {
        const row = event.target.closest(".jrow");
        if (row && row.parentElement._info) status.textContent = shownLabel(row.parentElement._info);
      });
      tree.addEventListener("mouseleave", showSelectedPath);
      tree.addEventListener("click", (event) => {
        const row = event.target.closest(".jrow");
        if (!row || event.target.closest(".jtoggle, .jsum, .jactions") || !row.parentElement._info) return;
        selectRow(row.parentElement.firstElementChild, true); // the closing bracket selects its node
      });
      showSelectedPath();
    }

    let timer = null;
    search.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        jsonState.query = search.value;
        draw();
      }, 150);
    });
    expand.addEventListener("click", () => setAll(true));
    collapse.addEventListener("click", () => setAll(false));
    raw.addEventListener("click", () => {
      jsonState.raw = !jsonState.raw;
      raw.classList.toggle("on", jsonState.raw);
      draw();
    });

    // First open: two levels expanded, and chains of single containers (XML wrappers, {"data": {...}})
    // keep opening until something with more than one child shows up.
    if (current !== payload.kind) {
      jsonState.selected = null;
      jsonState.shown = new Map();
      jsonState.open = new Set(["$"]);
      childrenOf(payload.tree).forEach((_entry, i) => jsonState.open.add("$/" + i));
      let node = payload.tree;
      let path = "$";
      for (let depth = 0; depth < 12; depth++) {
        const children = childrenOf(node);
        if (children.length !== 1 || !(children[0][1].o || children[0][1].a)) break;
        const child = children[0][1];
        path += "/0";
        jsonState.open.add(path);
        childrenOf(child).forEach((_entry, i) => jsonState.open.add(path + "/" + i));
        node = child;
      }
    }
    draw();
  }

  // A picture that cannot be shown (missing, or on the network, which the preview does not use).
  document.addEventListener("error", (event) => {
    const img = event.target;
    if (!(img instanceof HTMLImageElement) || !img.closest(".markdown") || img.classList.contains("not-shown")) return;
    const source = img.getAttribute("src") || "";
    const label = el("span", "missing-image", img.alt || source.split(/[?#]/)[0].split("/").pop() || source);
    label.title = source;
    // The picture stays, hidden: the HTML export takes it from here, and a browser can load it.
    img.classList.add("not-shown");
    img.before(label);
    measured = null;
  }, true);

  // ---------- synchronized scrolling ----------
  // Blocks carry data-line (first source line). Positions between blocks are interpolated.
  let scrollLockUntil = 0;
  // Measuring every block of a long document takes longer than a frame: done again only once the page changed.
  let measured = null;
  const forget = () => { measured = null; };
  new ResizeObserver(forget).observe(root);
  window.addEventListener("resize", forget);
  document.addEventListener("load", forget, true); // pictures
  document.addEventListener("toggle", forget, true); // folded callouts
  function lineBlocks() {
    if (measured) return measured;
    const blocks = [];
    let last = -1;
    for (const node of document.querySelectorAll("#content [data-line]")) {
      if (!node.getClientRects().length) continue; // inside a folded alert: not on screen
      const line = Number(node.dataset.line);
      if (line > last && Number.isFinite(line)) {
        blocks.push({ line, top: node.getBoundingClientRect().top + window.scrollY });
        last = line;
      }
    }
    measured = blocks;
    return blocks;
  }

  // The source line at a height of the page, between two blocks in proportion.
  function lineAt(y) {
    let prev = { line: 0, top: 0 };
    let next = null;
    for (const block of lineBlocks()) {
      if (block.top <= y) prev = block;
      else {
        next = block;
        break;
      }
    }
    let line = prev.line;
    if (next && next.top > prev.top) line += ((y - prev.top) / (next.top - prev.top)) * (next.line - prev.line);
    return line;
  }

  function scrollToLine(line, glide) {
    if (current !== "markdown") return;
    scrollLockUntil = performance.now() + 150;
    const maxY = document.documentElement.scrollHeight - window.innerHeight;
    if (line < 0) {
      window.scrollTo(0, maxY);
      return;
    }
    const blocks = lineBlocks();
    if (!blocks.length) return;
    let prev = { line: 0, top: 0 };
    let next = null;
    for (const block of blocks) {
      if (block.line <= line) prev = block;
      else {
        next = block;
        break;
      }
    }
    const endTop = document.documentElement.scrollHeight;
    const nextLine = next ? next.line : prev.line + 1;
    const nextTop = next ? next.top : endTop;
    const ratio = nextLine > prev.line ? (line - prev.line) / (nextLine - prev.line) : 0;
    const smooth = glide && !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: Math.min(maxY, prev.top + ratio * (nextTop - prev.top) - 16), behavior: smooth ? "smooth" : "instant" });
  }

  function reportScroll() {
    if (current !== "markdown" || performance.now() < scrollLockUntil) return;
    const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.verso;
    if (!handler) return;
    const maxY = document.documentElement.scrollHeight - window.innerHeight;
    const y = window.scrollY;
    // The line being read, for the outline: at the top of the window, sinking to its bottom over the last
    // page (as reading_offset in outline.py), so the last sections light up one by one.
    const last = Math.min(window.innerHeight, maxY);
    const share = last > 0 ? Math.max(0, Math.min(1, 1 - (maxY - y) / last)) : 0;
    const reading = lineAt(y + 16 + share * Math.max(0, window.innerHeight - 32));
    const line = maxY > 0 && y >= maxY - 1 ? -1 : lineAt(y + 16);
    if (!Number.isFinite(line) || !Number.isFinite(reading)) return;
    handler.postMessage(JSON.stringify({ type: "scroll", line, reading }));
  }
  window.addEventListener("scroll", () => requestAnimationFrame(reportScroll), { passive: true });

  // ---------- CSV / TSV table ----------
  let tableState = { sortColumn: -1, descending: false, query: "" };

  // Numbers as people write them: 1500, 1 500, 1,500.25 (thousands), 12,5 (decimal comma), -3.2e4.
  function sortKey(value) {
    const text = String(value).replace(/[\s\u00a0\u202f]/g, "");
    if (/^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$/.test(text)) return Number(text.replace(/,/g, ""));
    if (/^[+-]?\d+,\d+$/.test(text)) return Number(text.replace(",", "."));
    if (/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(text)) return Number(text);
    return null;
  }

  const ALL_ROWS_UP_TO = 2000; // longer tables draw only the rows in view (and around it)
  let beforePrint = null; // set by a long table
  // The app calls this before printing; beforeprint covers a print started some other way.
  window.versoBeforePrint = () => {
    if (beforePrint && current === "table") beforePrint();
  };
  window.addEventListener("beforeprint", () => window.versoBeforePrint());
  const numberFormat = new Intl.NumberFormat(undefined, { maximumFractionDigits: 6 });
  const collator = new Intl.Collator(undefined, { numeric: true });
  const COPY_ICON =
    '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path fill="currentColor" d="M5 1h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-1v-2h1V3H5v1H3V3a2 2 0 0 1 2-2zM3 5h8a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zm0 2v6h8V7z"/></svg>';

  // Count, sum, min, max and mean of the numbers in one column.
  function columnStats(rows, c) {
    let count = 0, sum = 0, min = Infinity, max = -Infinity;
    for (const row of rows) {
      const value = sortKey(row[c] || "");
      if (value === null) continue;
      count++;
      sum += value;
      if (value < min) min = value;
      if (value > max) max = value;
    }
    return count ? { count, sum, min, max, mean: sum / count } : { count };
  }

  // The rows as a Markdown table with aligned columns; numeric columns align right.
  function markdownTable(header, rows, numeric) {
    const clean = (text) => String(text || "").replace(/\|/g, "\\|").replace(/\r?\n|\r/g, "<br>");
    const lines = [header.map(clean), ...rows.map((row) => header.map((_name, c) => clean(row[c])))];
    const widths = header.map((_name, c) => Math.max(3, ...lines.map((line) => line[c].length)));
    const pad = (text, c) => (numeric[c] ? text.padStart(widths[c]) : text.padEnd(widths[c]));
    const rule = widths.map((w, c) => (numeric[c] ? "-".repeat(w - 1) + ":" : "-".repeat(w)));
    const out = [lines[0].map(pad), rule, ...lines.slice(1).map((line) => line.map(pad))];
    return out.map((cells) => "| " + cells.join(" | ") + " |").join("\n") + "\n";
  }

  function renderTable(payload) {
    // The table scrolls in its own box, made anew on each update: keep where the reader was.
    const oldWrap = current === "table" && root.querySelector(".table-wrap");
    const kept = oldWrap ? [oldWrap.scrollTop, oldWrap.scrollLeft] : null;
    root.innerHTML = "";
    if (payload.error) {
      root.append(el("div", "error", payload.error));
      return;
    }
    if (!payload.header.length) {
      root.append(el("div", "empty", T.emptyTable));
      return;
    }
    const bar = el("div");
    bar.id = "json-bar";
    const search = el("input");
    search.id = "json-search";
    search.type = "search";
    search.placeholder = T.searchTable;
    search.value = tableState.query;
    const count = el("span");
    count.id = "json-count";
    const copyMarkdown = el("button", "", T.copyMarkdown);
    copyMarkdown.id = "copy-markdown";
    const status = el("span");
    status.id = "json-path";
    bar.append(search, count);
    if (payload.total > payload.rows.length) {
      bar.append(el("span", "table-note", T.truncated.replace("{shown}", payload.rows.length).replace("{total}", payload.total)));
    }
    bar.append(status, copyMarkdown);
    root.append(bar);

    const wrap = el("div", "table-wrap");
    const table = el("table", "data-table");
    const head = el("thead");
    const headRow = el("tr");
    head.append(headRow);
    const body = el("tbody");
    const foot = el("tfoot");
    table.append(head, body, foot);
    wrap.append(table);
    root.append(wrap);

    const width = payload.header.length;
    // A column is numeric (right-aligned, sorted by value) only when all of its values are numbers.
    const numeric = payload.header.map((_name, c) => {
      let any = false;
      for (const row of payload.rows) {
        const cell = row[c] || "";
        if (cell === "") continue;
        if (sortKey(cell) === null) return false;
        any = true;
      }
      return any;
    });
    let shown = payload.rows; // the rows after filtering and sorting
    payload.header.forEach((name, column) => {
      const th = el("th", numeric[column] ? "num" : "", name || String(column + 1));
      if (!numeric[column]) th.dir = "auto";
      const copy = el("button", "th-copy");
      copy.innerHTML = COPY_ICON;
      copy.title = T.copyColumn;
      copy.setAttribute("aria-label", T.copyColumn);
      copy.addEventListener("click", (event) => {
        event.stopPropagation(); // not a sort
        copyText(shown.map((row) => row[column] || "").join("\n") + "\n");
      });
      th.append(copy);
      th.addEventListener("click", () => {
        if (tableState.sortColumn === column) tableState.descending = !tableState.descending;
        else {
          tableState.sortColumn = column;
          tableState.descending = false;
        }
        draw();
      });
      headRow.append(th);
    });
    copyMarkdown.addEventListener("click", () => copyText(markdownTable(payload.header, shown, numeric)));

    function makeRow(row, index, query) {
      const tr = el("tr", index % 2 ? "alt" : "");
      for (let i = 0; i < width; i++) {
        const cell = row[i] || "";
        const td = el("td", numeric[i] ? "num" : "");
        if (!numeric[i]) td.dir = "auto"; // Arabic or Hebrew cells read right to left
        td.append(withMarks(cell, query));
        tr.append(td);
      }
      return tr;
    }

    // Long tables: spacer rows stand in for the rows above and below the drawn window.
    let rowHeight = 0;
    let drawn = [-1, -1];
    function spacer(height) {
      const tr = el("tr", "spacer");
      const td = el("td");
      td.colSpan = width;
      td.style.height = height + "px";
      tr.append(td);
      return tr;
    }
    function drawWindow(force, all) {
      const query = tableState.query.trim().toLowerCase();
      let first = 0, last = shown.length;
      if (shown.length > ALL_ROWS_UP_TO && !all) {
        const height = rowHeight || 30;
        const top = Math.max(0, wrap.scrollTop - head.offsetHeight);
        const span = Math.ceil(wrap.clientHeight / height) + 60;
        first = Math.min(Math.max(0, Math.floor(top / height) - 30), Math.max(0, shown.length - span));
        last = Math.min(shown.length, first + span);
      }
      if (!force && first === drawn[0] && last === drawn[1]) return;
      drawn = [first, last];
      const fragment = document.createDocumentFragment();
      if (first > 0) fragment.append(spacer(first * (rowHeight || 30)));
      for (let i = first; i < last; i++) fragment.append(makeRow(shown[i], i, query));
      if (last < shown.length) fragment.append(spacer((shown.length - last) * (rowHeight || 30)));
      body.innerHTML = "";
      body.append(fragment);
      const sample = body.querySelector("tr:not(.spacer)");
      if (shown.length > ALL_ROWS_UP_TO && sample && !rowHeight && !all) {
        rowHeight = sample.getBoundingClientRect().height || 30;
        drawWindow(true); // spacers in the measured height
        return;
      }
      // Columns only grow while scrolling, so they do not jump with each window of rows.
      if (shown.length > ALL_ROWS_UP_TO) {
        for (const th of headRow.children) th.style.minWidth = Math.max(parseFloat(th.style.minWidth) || 0, th.getBoundingClientRect().width) + "px";
      }
    }
    wrap.addEventListener("scroll", () => requestAnimationFrame(() => drawWindow(false)), { passive: true });
    // Printing and PDF export need every row; the next scroll goes back to the rows in view.
    beforePrint = () => drawWindow(false, true);

    function drawStats() {
      foot.innerHTML = "";
      if (!numeric.some(Boolean)) return;
      const tr = el("tr");
      for (let c = 0; c < width; c++) {
        const td = el("td", numeric[c] ? "stats stats-num" : "stats");
        if (numeric[c]) {
          const stats = columnStats(shown, c);
          const labels = { count: T.statCount, sum: T.statSum, min: T.statMin, max: T.statMax, mean: T.statMean };
          for (const name of ["count", "sum", "min", "max", "mean"]) {
            if (stats[name] === undefined) continue;
            td.dataset[name] = String(stats[name]);
            const line = el("div");
            line.append(el("span", "stat-label", labels[name] + " "), name === "count" ? String(stats[name]) : numberFormat.format(stats[name]));
            td.append(line);
          }
        }
        tr.append(td);
      }
      foot.append(tr);
    }

    function draw() {
      const query = tableState.query.trim().toLowerCase();
      let rows = payload.rows;
      if (query) rows = rows.filter((row) => row.some((cell) => cell.toLowerCase().includes(query)));
      if (tableState.sortColumn >= 0) {
        const c = tableState.sortColumn;
        // Keys once per row, not once per comparison: this sorts 100 000 rows quickly.
        const keyed = rows.map((row) => [numeric[c] ? sortKey(row[c] || "") ?? -Infinity : row[c] || "", row]);
        const sign = tableState.descending ? -1 : 1;
        keyed.sort(numeric[c] ? (a, b) => sign * (a[0] - b[0]) : (a, b) => sign * collator.compare(a[0], b[0]));
        rows = keyed.map((pair) => pair[1]);
      }
      shown = rows;
      [...headRow.children].forEach((th, i) => {
        th.dataset.sort = i === tableState.sortColumn ? (tableState.descending ? "desc" : "asc") : "";
      });
      drawWindow(true);
      drawStats();
      count.textContent = T.rows.replace("{count}", String(rows.length));
    }

    let timer = null;
    search.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        tableState.query = search.value;
        draw();
      }, 150);
    });
    if (current !== "table") tableState = { sortColumn: -1, descending: false, query: "" };
    draw();
    if (kept) {
      [wrap.scrollTop, wrap.scrollLeft] = kept;
      drawWindow(false); // long tables: the rows at the kept position
    }
  }

  // ---------- SVG ----------
  function renderImage(payload) {
    root.innerHTML = "";
    const frame = el("div", "image-preview");
    const img = el("img");
    // As <img>, scripts inside the SVG never run.
    img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(payload.svg || "");
    img.alt = "";
    frame.append(img);
    root.append(frame);
  }

  window.verso = {
    scrollToLine,
    update(payload) {
      measured = null;
      const y = window.scrollY;
      if (payload.kind === "markdown") renderMarkdown(payload);
      else if (payload.kind === "tree") renderTree(payload);
      else if (payload.kind === "table") renderTable(payload);
      else if (payload.kind === "image") renderImage(payload);
      else {
        root.innerHTML = "";
        root.append(el("div", "empty", T.noPreview));
      }
      if (current === payload.kind) window.scrollTo(0, y);
      current = payload.kind;
    },
    setOptions(options) {
      const html = document.documentElement;
      html.classList.remove("theme-github", "theme-document", "theme-reader", "width-narrow", "width-normal", "width-wide", "width-full");
      html.classList.add("theme-" + (options.theme || "github"), "width-" + (options.width || "normal"));
      html.classList.toggle("outline-shown", !!options.outline);
    },
    setAccent(colors) {
      // The system accent colour; the style sheet falls back to Adwaita blue without it (exported pages).
      const style = document.documentElement.style;
      style.setProperty("--sys-accent", colors.accent);
      style.setProperty("--sys-link", colors.link);
    },
    setDark(dark) {
      const changed = document.documentElement.classList.contains("dark") !== !!dark;
      document.documentElement.classList.toggle("dark", !!dark);
      // Mermaid bakes colors into the SVG: redraw diagrams in the new theme.
      if (changed && current === "markdown" && lastMarkdown && (lastMarkdown.features || {}).mermaid) renderMarkdown(lastMarkdown);
    },
  };
})();
