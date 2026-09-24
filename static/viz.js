/* Charts, tables and formatted text. Used by the app and inlined in every report.
   Names and values come from people's data, so they are only ever set as text. */
const Viz = (() => {
  "use strict";

  const COLORS = ["#3b4cca", "#d2673f", "#12937f", "#d99a12", "#c2477a", "#5f8f1f"];
  const OTHER = "#8b8577";
  const FONT = '500 12px "Work Sans", system-ui, sans-serif';
  const SVG = "http://www.w3.org/2000/svg";
  let chartCount = 0;

  // Small helpers --------------------------------------------------------------

  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (key in node && typeof value !== "string") node[key] = value;
      else node.setAttribute(key, value === true ? "" : value);
    }
    node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
    return node;
  }

  function svg(tag, attrs = {}, text) {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  const pen = document.createElement("canvas").getContext("2d");
  function textWidth(text) {
    pen.font = FONT;
    return pen.measureText(text).width;
  }
  function fit(text, width) {
    if (textWidth(text) <= width) return text;
    let cut = text;
    while (cut.length > 1 && textWidth(cut + "…") > width) cut = cut.slice(0, -1);
    return cut.trimEnd() + "…";
  }

  function withUnit(text, unit) {
    if (!unit) return text;
    if (/^[$€£¥₹₩₽₺₫฿]$/.test(unit)) return text.startsWith("-") ? "-" + unit + text.slice(1) : unit + text;
    return unit === "%" ? text + "%" : text + " " + unit;
  }
  function number(value, unit = "") {
    if (value === null || value === undefined) return "No value";
    if (typeof value !== "number") return String(value);
    const digits = Number.isInteger(value) ? 0 : Math.abs(value) >= 1000 ? 0 : 2;
    return withUnit(value.toLocaleString("en", { maximumFractionDigits: digits }), unit);
  }
  function compact(value, unit, largest) {
    const options = largest >= 10000
      ? { notation: "compact", maximumFractionDigits: 1 }
      : { maximumFractionDigits: largest < 1 ? 3 : 2 };
    const short = /^([$€£¥₹₩₽₺₫฿%])$/.test(unit || "") ? unit : "";
    return withUnit(value.toLocaleString("en", options), short);
  }

  const toTime = (value) => Date.parse(String(value).replace(" ", "T") + (String(value).length > 10 ? "Z" : ""));
  function date(value, span = 0) {
    const options = span > 300 * 864e5
      ? { month: "short", year: "numeric" }
      : { day: "numeric", month: "short", ...(span ? {} : { year: "numeric" }) };
    return new Date(value).toLocaleDateString("en-GB", { ...options, timeZone: "UTC" });
  }

  function ticks(low, high, count) {
    if (low === high) { high = low === 0 ? 1 : low + Math.abs(low) * 0.5; if (low > 0) low = 0; }
    const rough = (high - low) / count;
    const power = 10 ** Math.floor(Math.log10(rough));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= rough) || 10 * power;
    const out = [];
    const last = Math.ceil(high / step - 1e-9);
    for (let i = Math.floor(low / step + 1e-9); i <= last; i++) out.push(+(i * step).toPrecision(12));
    return out;
  }

  // Formatted text -------------------------------------------------------------

  function inline(text) {
    return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).filter(Boolean).map((part) => {
      if (part.startsWith("**") && part.length > 4) return el("strong", {}, part.slice(2, -2));
      if (part.startsWith("`") && part.length > 2) return el("code", {}, part.slice(1, -1));
      return part;
    });
  }
  function markdown(text) {
    const root = el("div", { class: "prose" });
    let list = null;
    let paragraph = null;
    for (const raw of String(text || "").split("\n")) {
      const line = raw.trim();
      const bullet = line.match(/^[-*•]\s+(.*)/);
      const numbered = line.match(/^\d+[.)]\s+(.*)/);
      if (bullet || numbered) {
        const tag = bullet ? "UL" : "OL";
        if (!list || list.tagName !== tag) root.append((list = el(tag)));
        list.append(el("li", {}, inline((bullet || numbered)[1])));
        paragraph = null;
      } else if (!line) {
        paragraph = null;
      } else {
        list = null;
        const heading = line.match(/^#{1,4}\s+(.*)/);
        if (heading) {
          root.append(el("p", {}, el("strong", {}, heading[1])));
          paragraph = null;
        } else if (paragraph) {
          paragraph.append(" ", ...inline(line));
        } else {
          root.append((paragraph = el("p", {}, inline(line))));
        }
      }
    }
    return root;
  }

  // Tables ---------------------------------------------------------------------

  function table(columns, rows, { caption, limit = 200 } = {}) {
    const numeric = columns.map((_, i) => {
      const values = rows.map((r) => r[i]).filter((v) => v !== null);
      return values.length > 0 && values.every((v) => typeof v === "number");
    });
    // Years and ids read wrongly with thousands separators.
    const plain = columns.map((c) => /(^|_)(id|year|yr)$/i.test(c));
    const cell = (value, i) => {
      if (value === null) return el("td", { class: numeric[i] ? "empty num" : "empty" }, "None");
      const text = typeof value === "number" && !plain[i] ? number(value)
        : typeof value === "object" ? JSON.stringify(value) : String(value);
      return el("td", { class: numeric[i] ? "num" : null }, text);
    };
    const shown = rows.slice(0, limit);
    return el("div", { class: "table-wrap", tabindex: "0", role: "region", "aria-label": caption || "Table" },
      el("table", {},
        el("thead", {}, el("tr", {}, columns.map((c, i) => el("th", { scope: "col", class: numeric[i] ? "num" : null }, c)))),
        el("tbody", {}, shown.map((row) => el("tr", {}, row.map(cell))))),
      rows.length > limit && el("p", { class: "table-note" }, `Showing the first ${limit} of ${rows.length.toLocaleString("en")} rows.`));
  }

  // Charts ---------------------------------------------------------------------

  function prepare(chart) {
    const at = Object.fromEntries(chart.columns.map((c, i) => [c, i]));
    const points = chart.rows.map((row) => ({
      x: chart.x ? row[at[chart.x]] : null,
      y: row[at[chart.y]],
      s: chart.series ? row[at[chart.series]] : null,
    }));
    const names = chart.series ? [...new Set(points.map((p) => p.s))] : [null];
    let next = 0;
    const series = names.map((name) => ({
      key: name,
      name: name === null ? (chart.series ? "None" : chart.y) : String(name),
      color: String(name).toLowerCase() === "other" ? OTHER : COLORS[next++ % COLORS.length],
      points: points.filter((p) => p.s === name),
    }));
    return { points, series };
  }

  function xLabel(chart, value) {
    if (value === null) return "None";
    return chart.x_kind === "date" ? date(toTime(value)) : chart.x_kind === "number" ? String(value) : String(value);
  }

  function showTip(tip, box, x, y, heading, rows) {
    tip.replaceChildren(
      el("p", { class: "tip-head" }, heading),
      ...rows.map((r) => {
        const key = el("i", { class: "tip-key" });
        key.style.background = r.color;
        return el("p", { class: "tip-row" }, key, el("b", {}, r.value), el("span", {}, r.name));
      }));
    tip.hidden = false;
    const left = x + 14 + tip.offsetWidth > box.clientWidth ? x - tip.offsetWidth - 14 : x + 14;
    tip.style.left = Math.max(0, Math.min(left, box.clientWidth - tip.offsetWidth)) + "px";
    tip.style.top = Math.max(0, y - tip.offsetHeight / 2) + "px";
  }

  // Lets the arrow keys and the pointer choose the same marks.
  function interact(node, count, locate, show, hide) {
    let current = -1;
    const go = (i) => { current = Math.max(0, Math.min(count - 1, i)); show(current); };
    node.setAttribute("tabindex", "0");
    node.addEventListener("pointermove", (e) => {
      const box = node.getBoundingClientRect();
      const i = locate(e.clientX - box.left, e.clientY - box.top);
      if (i >= 0) go(i); else hide();
    });
    node.addEventListener("pointerleave", hide);
    node.addEventListener("blur", hide);
    node.addEventListener("keydown", (e) => {
      const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
      if (step) { e.preventDefault(); go(current < 0 ? (step > 0 ? 0 : count - 1) : current + step); }
      if (e.key === "Escape") hide();
    });
  }

  function yAxis(root, steps, scale, left, right, unit) {
    const largest = Math.max(...steps.map(Math.abs));
    for (const t of steps) {
      const y = scale(t);
      root.append(svg("line", { x1: left, x2: right, y1: y, y2: y, class: t === 0 ? "axis" : "grid" }));
      root.append(svg("text", { x: left - 8, y: y + 4, "text-anchor": "end", class: "tick" }, compact(t, unit, largest)));
    }
  }
  function tickSpace(steps, unit) {
    const largest = Math.max(...steps.map(Math.abs));
    return Math.max(...steps.map((t) => textWidth(compact(t, unit, largest)))) + 14;
  }

  function drawLine(chart, data, box, tip, width) {
    const height = 280, top = 14, bottom = 30;
    const scatter = chart.type === "scatter";
    const ys = data.points.map((p) => p.y).filter((v) => v !== null);
    let low = Math.min(...ys), high = Math.max(...ys);
    if (low >= 0 && low < high * 0.6) low = 0;
    const steps = ticks(low, high, 5);
    const left = tickSpace(steps, chart.unit);

    const ordinal = chart.x_kind === "text" || chart.x_kind === "boolean";
    const categories = ordinal ? [...new Set(data.points.map((p) => p.x))] : [];
    const place = (v) => (ordinal ? categories.indexOf(v) : chart.x_kind === "date" ? toTime(v) : v);
    const usable = data.points.filter((p) => p.y !== null && (ordinal || p.x !== null));
    const xs = [...new Set(usable.map((p) => place(p.x)))].sort((a, b) => a - b);
    let first = xs[0], final = xs[xs.length - 1];

    const y0 = height - bottom;
    const yScale = (v) => y0 - ((v - steps[0]) / (steps[steps.length - 1] - steps[0])) * (y0 - top);

    // Name each line at its end when the ends sit far enough apart to read.
    const ends = scatter || data.series.length < 2 || width < 520 ? [] : data.series
      .map((s) => ({ s, p: s.points.filter((p) => p.y !== null).sort((a, b) => place(a.x) - place(b.x)).pop() }))
      .filter((e) => e.p).sort((a, b) => a.p.y - b.p.y);
    const named = ends.length > 1 && ends.every((e, i) => !i || yScale(ends[i - 1].p.y) - yScale(e.p.y) >= 14);
    const right = width - (named ? Math.min(130, Math.max(...ends.map((e) => textWidth(e.s.name))) + 14) : 14);

    const xTicks = scatter ? ticks(first, final, Math.max(3, Math.floor((right - left) / 110))) : null;
    if (scatter) { first = xTicks[0]; final = xTicks[xTicks.length - 1]; }
    const xScale = (v) => (first === final ? (left + right) / 2 : left + 6 + ((v - first) / (final - first)) * (right - left - 12));

    const root = svg("svg", { width, height, viewBox: `0 0 ${width} ${height}`, role: "img" });
    yAxis(root, steps, yScale, left, right, chart.unit);

    const label = (v) => (ordinal ? String(categories[v]) : chart.x_kind === "date" ? date(v, Math.max(1, final - first)) : number(v).replace(/,/g, scatter ? "," : ""));
    const candidates = scatter ? xTicks : xs;
    const widest = Math.max(...candidates.map((v) => Math.min(110, textWidth(label(v)))));
    const every = Math.ceil(candidates.length / Math.max(1, Math.floor((right - left) / (widest + 22))));
    candidates.forEach((v, i) => {
      if (i % every) return;
      const x = xScale(v);
      const half = textWidth(label(v)) / 2;
      const anchor = x + half > width ? "end" : x - half < 0 ? "start" : "middle";
      root.append(svg("text", { x, y: height - 8, "text-anchor": anchor, class: "tick" }, fit(label(v), 110)));
    });

    const marks = svg("g");
    const cross = svg("line", { y1: top, y2: y0, class: "cross", visibility: "hidden" });
    const dots = svg("g");
    root.append(cross, marks, dots);

    if (scatter) {
      const spots = usable.map((p) => ({ p, x: xScale(p.x), y: yScale(p.y), s: data.series.find((s) => s.key === p.s) }));
      for (const spot of spots) marks.append(svg("circle", { cx: spot.x, cy: spot.y, r: 4.5, fill: spot.s.color, class: "dot" }));
      spots.forEach((s, i) => (s.node = marks.children[i]));
      const order = spots.map((_, i) => i).sort((a, b) => spots[a].x - spots[b].x);
      const hide = () => { tip.hidden = true; spots.forEach((s) => s.node.setAttribute("r", 4.5)); };
      interact(root, spots.length, (x, y) => {
        let best = -1, nearest = 28 ** 2;
        order.forEach((index, i) => {
          const gap = (spots[index].x - x) ** 2 + (spots[index].y - y) ** 2;
          if (gap < nearest) { nearest = gap; best = i; }
        });
        return best;
      }, (i) => {
        hide();
        const spot = spots[order[i]];
        spot.node.setAttribute("r", 7);
        showTip(tip, box, spot.x, spot.y, chart.series ? spot.s.name : `${chart.y} against ${chart.x}`, [
          { color: spot.s.color, value: number(spot.p.y, chart.unit), name: chart.y },
          { color: spot.s.color, value: number(spot.p.x), name: chart.x },
        ]);
      }, hide);
      return root;
    }

    for (const s of data.series) {
      const points = s.points.filter((p) => ordinal || p.x !== null).sort((a, b) => place(a.x) - place(b.x));
      let path = "", pen = false;
      for (const p of points) {
        if (p.y === null) { pen = false; continue; }
        path += `${pen ? "L" : "M"}${xScale(place(p.x)).toFixed(1)},${yScale(p.y).toFixed(1)}`;
        pen = true;
      }
      marks.append(svg("path", { d: path, stroke: s.color, class: "line" }));
      const last = points.filter((p) => p.y !== null).pop();
      if (!last) continue;
      marks.append(svg("circle", { cx: xScale(place(last.x)), cy: yScale(last.y), r: 4, fill: s.color, class: "dot" }));
      if (named) marks.append(svg("text", { x: right + 4, y: yScale(last.y) + 4, class: "end-label" }, fit(s.name, width - right - 4)));
    }
    const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); dots.replaceChildren(); };
    interact(root, xs.length, (x) => {
      let best = 0;
      xs.forEach((v, i) => { if (Math.abs(xScale(v) - x) < Math.abs(xScale(xs[best]) - x)) best = i; });
      return best;
    }, (i) => {
      const x = xScale(xs[i]);
      cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
      const here = data.series.map((s) => ({ s, p: s.points.find((p) => p.y !== null && place(p.x) === xs[i]) })).filter((r) => r.p);
      dots.replaceChildren(...here.map((r) => svg("circle", { cx: x, cy: yScale(r.p.y), r: 4.5, fill: r.s.color, class: "dot" })));
      here.sort((a, b) => b.p.y - a.p.y);
      showTip(tip, box, x, height / 2, here.length ? xLabel(chart, here[0].p.x) : "",
        here.map((r) => ({ color: r.s.color, value: number(r.p.y, chart.unit), name: r.s.name })));
    }, hide);
    return root;
  }

  // A bar with a rounded end and a square base.
  function barPath(x, y, w, h, horizontal, negative) {
    const r = Math.min(4, (horizontal ? w : h), (horizontal ? h : w) / 2);
    if (horizontal && !negative) return `M${x},${y}h${w - r}a${r},${r} 0 0 1 ${r},${r}v${h - 2 * r}a${r},${r} 0 0 1 ${-r},${r}h${r - w}z`;
    if (horizontal) return `M${x + w},${y}h${r - w}a${r},${r} 0 0 0 ${-r},${r}v${h - 2 * r}a${r},${r} 0 0 0 ${r},${r}h${w - r}z`;
    if (!negative) return `M${x},${y + h}v${r - h}a${r},${r} 0 0 1 ${r},${-r}h${w - 2 * r}a${r},${r} 0 0 1 ${r},${r}v${h - r}z`;
    return `M${x},${y}v${h - r}a${r},${r} 0 0 0 ${r},${r}h${w - 2 * r}a${r},${r} 0 0 0 ${r},${-r}v${r - h}z`;
  }

  function drawBar(chart, data, box, tip, width) {
    const groups = [...new Set(data.points.map((p) => p.x))];
    const labels = groups.map((g) => xLabel(chart, g));
    const many = data.series.length;
    const values = data.points.map((p) => p.y).filter((v) => v !== null);
    const horizontal = chart.x_kind !== "date" &&
      (groups.length > 8 || labels.some((l) => textWidth(l) > (width - 60) / groups.length - 8));
    const steps = ticks(Math.min(0, ...values), Math.max(0, ...values), horizontal && width < 480 ? 3 : 5);
    const low = steps[0], high = steps[steps.length - 1];
    const direct = many === 1 && groups.length <= (horizontal ? 30 : 14);
    const root = svg("svg", { width, role: "img" });
    const bars = [];
    let height;

    const bar = (p, s, x, y, w, h, negative, group) => {
      const node = svg("path", { d: barPath(x, y, Math.max(w, 1), Math.max(h, 1), horizontal, negative), fill: s.color, class: "bar" });
      root.append(node);
      bars.push({ p, s, node, group, x: x + w / 2, y: y + h / 2, end: horizontal ? x + w : x + w / 2 });
    };

    if (horizontal) {
      const left = Math.min(width * 0.38, Math.max(...labels.map(textWidth)) + 14);
      const pad = direct ? Math.max(...values.map((v) => textWidth(number(v, chart.unit)))) + 10 : 10;
      const padLeft = low < 0 && direct ? pad : 0;
      const thick = many === 1 ? 20 : Math.max(9, Math.min(18, 48 / many));
      const band = many * (thick + 2) + 14;
      const top = 4;
      height = top + groups.length * band + 26;
      const x0 = left + padLeft, x1 = width - pad;
      const scale = (v) => x0 + ((v - low) / (high - low)) * (x1 - x0);
      const largest = Math.max(...steps.map(Math.abs));
      for (const t of steps) {
        root.append(svg("line", { x1: scale(t), x2: scale(t), y1: top, y2: height - 26, class: t === 0 ? "axis" : "grid" }));
        root.append(svg("text", { x: scale(t), y: height - 8, "text-anchor": "middle", class: "tick" }, compact(t, chart.unit, largest)));
      }
      groups.forEach((g, gi) => {
        const start = top + gi * band + 7;
        root.append(svg("text", { x: left - 10, y: start + (many * (thick + 2) - 2) / 2 + 4, "text-anchor": "end", class: "name" }, fit(labels[gi], left - 12)));
        data.series.forEach((s, si) => {
          const p = s.points.find((q) => q.x === g);
          if (!p || p.y === null) return;
          const a = scale(Math.min(0, p.y)), b = scale(Math.max(0, p.y));
          const y = start + si * (thick + 2);
          bar(p, s, a, y, b - a, thick, p.y < 0, gi);
          if (direct) root.append(svg("text", { x: p.y < 0 ? a - 6 : b + 6, y: y + thick / 2 + 4, "text-anchor": p.y < 0 ? "end" : "start", class: "value" }, number(p.y, chart.unit)));
        });
      });
    } else {
      height = 280;
      const left = tickSpace(steps, chart.unit), top = 20, y0 = height - 30;
      const scale = (v) => y0 - ((v - low) / (high - low)) * (y0 - top);
      yAxis(root, steps, scale, left, width - 6, chart.unit);
      const band = (width - 6 - left) / groups.length;
      const thick = Math.max(2, Math.min(24, (band - 8) / many - 2));
      const span = groups.length > 1 && chart.x_kind === "date" ? Math.abs(toTime(groups[groups.length - 1]) - toTime(groups[0])) : 0;
      const short = chart.x_kind === "date" ? groups.map((g) => (g === null ? "None" : date(toTime(g), span || 1))) : labels;
      const every = Math.ceil((Math.max(...short.map(textWidth)) + 12) / band);
      const fits = direct && Math.max(...values.map((v) => textWidth(number(v, chart.unit)))) < band - 4;
      groups.forEach((g, gi) => {
        const middle = left + band * (gi + 0.5);
        if (gi % every === 0) root.append(svg("text", { x: middle, y: height - 8, "text-anchor": "middle", class: "tick" }, short[gi]));
        data.series.forEach((s, si) => {
          const p = s.points.find((q) => q.x === g);
          if (!p || p.y === null) return;
          const x = middle - (many * (thick + 2) - 2) / 2 + si * (thick + 2);
          const a = scale(Math.max(0, p.y)), b = scale(Math.min(0, p.y));
          bar(p, s, x, a, thick, b - a, p.y < 0, gi);
          if (fits) root.append(svg("text", { x: middle, y: p.y < 0 ? b + 14 : a - 6, "text-anchor": "middle", class: "value" }, number(p.y, chart.unit)));
        });
      });
    }
    root.setAttribute("height", height);
    root.setAttribute("viewBox", `0 0 ${width} ${height}`);

    const hide = () => { tip.hidden = true; root.classList.remove("picking"); bars.forEach((b) => b.node.classList.remove("on")); };
    interact(root, groups.length, (x, y) => {
      let best = -1, nearest = Infinity;
      for (const b of bars) {
        const gap = Math.abs((horizontal ? b.y : b.x) - (horizontal ? y : x));
        if (gap < nearest) { nearest = gap; best = b.group; }
      }
      return best;
    }, (i) => {
      hide();
      const here = bars.filter((b) => b.group === i);
      if (!here.length) return;
      root.classList.add("picking");
      here.forEach((b) => b.node.classList.add("on"));
      showTip(tip, box, here[0].end, here[0].y, labels[i],
        here.map((b) => ({ color: b.s.color, value: number(b.p.y, chart.unit), name: b.s.name })));
    }, hide);
    return root;
  }

  function card(chart, { action, open = false } = {}) {
    const id = `chart-${++chartCount}`;
    const data = prepare(chart);
    const body = el("div", { class: "chart-body" });
    const tip = el("div", { class: "tip", role: "status", hidden: true });
    const plot = el("div", { class: "plot" });

    if (chart.type === "number") {
      plot.append(el("p", { class: "figure" }, number(data.points[0].y, chart.unit)));
    } else {
      let drawn = 0;
      const draw = () => {
        const width = Math.floor(plot.clientWidth);
        if (!width || width === drawn) return;
        drawn = width;
        tip.hidden = true;
        const picture = (chart.type === "bar" ? drawBar : drawLine)(chart, data, plot, tip, width);
        picture.setAttribute("aria-label", `${chart.title}. ${chart.type} chart. Use the arrow keys to read the values, or open the table.`);
        plot.replaceChildren(picture, tip);
      };
      new ResizeObserver(draw).observe(plot);
      document.fonts?.ready.then(() => { drawn = 0; draw(); });
    }

    const legend = data.series.length > 1 && el("ul", { class: "legend" }, data.series.map((s) => {
      const key = el("i", { class: chart.type === "line" ? "key line-key" : "key" });
      key.style.background = s.color;
      return el("li", {}, key, s.name);
    }));
    const scatterAxes = chart.type === "scatter" && el("p", { class: "axes" }, `${chart.y} (up) against ${chart.x} (across)`);

    const ordinal = chart.type === "bar" || chart.x_kind === "text" || chart.x_kind === "boolean";
    const gaps = data.points.filter((p) => p.y === null || (p.x === null && !ordinal && chart.type !== "number")).length;
    const gapNote = gaps > 0 && el("p", { class: "axes" }, `${gaps} ${gaps === 1 ? "row has" : "rows have"} a missing value and cannot be drawn. See the table.`);

    const views = {
      Chart: [legend, scatterAxes, plot, gapNote].filter(Boolean),
      Table: [table(chart.columns, chart.rows, { caption: chart.title })],
      SQL: [el("pre", { class: "sql", tabindex: "0" }, el("code", {}, chart.sql))],
    };
    body.append(...Object.entries(views).map(([name, nodes]) => el("div", { class: "view", "data-view": name, hidden: name !== "Chart" }, nodes)));
    const buttons = Object.keys(views).map((name) => el("button", {
      type: "button", "aria-pressed": String(name === "Chart"), onclick: () => {
        for (const view of body.children) view.hidden = view.dataset.view !== name;
        for (const b of buttons) b.setAttribute("aria-pressed", String(b.textContent === name));
      },
    }, name));

    return el("figure", { class: "chart", "aria-labelledby": id, "data-chart": chart.id },
      el("figcaption", {}, el("h3", { id }, chart.title), el("div", { class: "chart-tools" }, el("div", { class: "switch", role: "group", "aria-label": "View as" }, buttons), action)),
      body);
  }

  // Reports --------------------------------------------------------------------

  function report(root, data) {
    root.append(
      el("header", { class: "report-head" }, el("h1", {}, data.title), el("p", { class: "report-meta" }, data.created), data.summary && markdown(data.summary)),
      ...data.sections.map((s) => el("section", {}, s.heading && el("h2", {}, s.heading), s.body && markdown(s.body), s.chart && card(s.chart))),
      el("footer", {}, data.sources.length > 0 && el("p", {}, `Tables loaded: ${data.sources.join(", ")}.`), el("p", {}, "Made with Spill the Tea. Every chart has its SQL.")));
  }

  return { el, card, table, markdown, report, number, date, toTime };
})();
