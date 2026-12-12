/* Keyword search for geneve2061.ch.
   Runs entirely in the visitor's browser: on first use it loads assets/search-fr.json or
   assets/search-en.json (written by build.py) and searches titles, summaries and page text.
   Accents and capitals are ignored, so "geneve" also finds "Genève". */
(function () {
  var box = document.getElementById("search");
  var btn = document.getElementById("search-open");
  if (!box || !btn) return;
  var input = box.querySelector("input");
  var list = box.querySelector(".search-results");
  var status = box.querySelector(".search-status");
  var root = box.getAttribute("data-root");
  var L = {
    none: box.getAttribute("data-none"),
    one: box.getAttribute("data-one"),
    many: box.getAttribute("data-many"),
    error: box.getAttribute("data-error")
  };
  var data = null, loading = null, timer = null;

  // Lower case without accents, keeping a map back to the original positions for highlighting
  function fold(s) {
    var out = "", map = [];
    for (var i = 0; i < s.length; i++) {
      var c = s[i].normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
      if (c === "’" || c === "‘") c = "'";
      for (var j = 0; j < c.length; j++) { out += c[j]; map.push(i); }
    }
    return { s: out, map: map };
  }
  function esc(s) {
    return s.replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; });
  }
  // Wrap every occurrence of the search words in <mark>
  function mark(text, words) {
    if (!text) return "";
    var f = fold(text), hits = [];
    words.forEach(function (w) {
      var from = 0, k;
      while ((k = f.s.indexOf(w, from)) !== -1) {
        hits.push([f.map[k], f.map[k + w.length - 1] + 1]);
        from = k + w.length;
      }
    });
    if (!hits.length) return esc(text);
    hits.sort(function (a, b) { return a[0] - b[0]; });
    var html = "", pos = 0;
    hits.forEach(function (h) {
      if (h[0] < pos) return;
      html += esc(text.slice(pos, h[0])) + "<mark>" + esc(text.slice(h[0], h[1])) + "</mark>";
      pos = h[1];
    });
    return html + esc(text.slice(pos));
  }
  // A short passage of the page text around the first search word found in it
  function excerpt(text, words) {
    var f = fold(text), at = -1;
    for (var i = 0; i < words.length && at < 0; i++) at = f.s.indexOf(words[i]);
    if (at < 0) return "";
    var start = Math.max(0, f.map[at] - 70), end = Math.min(text.length, f.map[at] + 150);
    if (start > 0) { var sp = text.indexOf(" ", start); if (sp > 0 && sp < f.map[at]) start = sp + 1; }
    if (end < text.length) { var sp2 = text.lastIndexOf(" ", end); if (sp2 > f.map[at]) end = sp2; }
    return (start > 0 ? "… " : "") + text.slice(start, end) + (end < text.length ? " …" : "");
  }

  function load() {
    if (data) return Promise.resolve(data);
    if (!loading) {
      loading = fetch(box.getAttribute("data-index"))
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (d) {
          data = d.map(function (e) {
            e.ft = fold(e.t).s; e.fid = (e.id || "").toLowerCase(); e.fth = fold(e.th || "").s;
            e.fs = fold(e.s || "").s; e.fx = fold(e.x || "").s;
            return e;
          });
          return data;
        })
        .catch(function (err) { loading = null; throw err; });
    }
    return loading;
  }

  function run() {
    var q = fold(input.value.trim()).s;
    var words = q.split(/[\s,;:.!?«»"()]+/).filter(function (w) { return w.length > 0; });
    if (!words.length || (words.length === 1 && words[0].length < 2)) {
      list.innerHTML = ""; status.textContent = ""; return;
    }
    load().then(function (d) {
      var found = [];
      d.forEach(function (e) {
        var score = 0;
        for (var i = 0; i < words.length; i++) {
          var w = words[i], s = 0;
          if (e.fid === w) s += 50;
          else if (e.fid.indexOf(w) === 0) s += 20;
          if (e.ft.indexOf(w) !== -1) s += 12;
          if (e.fth.indexOf(w) !== -1) s += 3;
          if (e.fs.indexOf(w) !== -1) s += 4;
          if (e.fx.indexOf(w) !== -1) s += 1 + Math.min(e.fx.split(w).length - 2, 4) * 0.25;
          if (!s) return; // every word must appear somewhere
          score += s;
        }
        if (e.k === "theme") score += 2;
        found.push([score, e]);
      });
      found.sort(function (a, b) { return b[0] - a[0] || (a[1].id < b[1].id ? -1 : 1); });
      var n = found.length;
      status.textContent = n === 0 ? L.none : (n === 1 ? L.one : L.many.replace("{n}", n));
      list.innerHTML = found.slice(0, 30).map(function (r) {
        var e = r[1];
        var ex = e.fs.indexOf(words[0]) !== -1 || !e.x ? e.s : excerpt(e.x, words) || e.s;
        var meta = e.k === "idea" ? '<span class="sr-code">' + esc(e.id) + "</span> " + esc(e.th) :
                   e.k === "theme" ? '<span class="sr-code">' + esc(e.id) + "</span>" : "";
        return '<li><a href="' + root + e.u + '"><span class="sr-meta">' + meta + "</span>" +
               '<span class="sr-title">' + mark(e.t, words) + "</span>" +
               (ex ? '<span class="sr-text">' + mark(ex, words) + "</span>" : "") + "</a></li>";
      }).join("");
    }).catch(function () { status.textContent = L.error; });
  }

  function open() {
    box.hidden = false; btn.setAttribute("aria-expanded", "true");
    input.focus(); input.select(); load().catch(function () {});
  }
  function close() {
    box.hidden = true; btn.setAttribute("aria-expanded", "false"); btn.focus();
  }
  btn.addEventListener("click", function () { box.hidden ? open() : close(); });
  box.querySelector(".search-close").addEventListener("click", close);
  input.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(run, 120); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && !box.hidden) { close(); }
    else if (ev.key === "/" && box.hidden && !/input|textarea|select/i.test(document.activeElement.tagName)) {
      ev.preventDefault(); open();
    } else if (ev.key === "ArrowDown" && !box.hidden && document.activeElement === input) {
      var first = list.querySelector("a"); if (first) { ev.preventDefault(); first.focus(); }
    }
  });
  list.addEventListener("keydown", function (ev) {
    var links = Array.prototype.slice.call(list.querySelectorAll("a"));
    var i = links.indexOf(document.activeElement);
    if (ev.key === "ArrowDown" && i < links.length - 1) { ev.preventDefault(); links[i + 1].focus(); }
    if (ev.key === "ArrowUp") { ev.preventDefault(); (i > 0 ? links[i - 1] : input).focus(); }
  });
  document.addEventListener("click", function (ev) {
    if (!box.hidden && !box.contains(ev.target) && !btn.contains(ev.target)) close();
  });
})();
