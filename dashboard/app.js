/* DARPA Dashboard — dynamic frontend (Chart.js). */
(function () {
  "use strict";

  var ENDPOINT = "/api/data";
  var REFRESH_MS = 60000;
  var charts = [];
  var DATA = null;
  var SPEND_RANGE = "30";
  var spendChart = null;
  var hiddenCampaigns = {};
  var ATTRIB_RANGE = "30";
  var ATTRIB_METRIC = "revenue"; // "revenue" | "margin"
  var attribChart = null;
  var donutChart = null;
  var hiddenAttribCampaigns = {};
  var MARGIN_RANGE = "30";
  var marginChart = null;
  var hiddenMarginSeries = {};

  function $(id) { return document.getElementById(id); }
  function esc(v) {
    if (v === null || v === undefined) return "";
    return String(v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(v) { return (typeof v === "number" && isFinite(v)) ? v : null; }
  function money(v) {
    if (num(v) === null) return "—";
    return "$" + v.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
  }
  function int(v) {
    if (num(v) === null) return "—";
    return v.toLocaleString("en-US", { maximumFractionDigits: 0 });
  }
  function shortDate(d) {
    if (!d) return "";
    var p = String(d).split("-");
    return p.length === 3 ? p[1] + "-" + p[2] : String(d);
  }
  function destroyCharts() {
    charts.forEach(function (c) { try { c.destroy(); } catch (e) {} });
    charts = [];
  }
  function makeChart(id, config) {
    var el = $(id);
    if (!el) return null;
    var c = new Chart(el, config);
    charts.push(c);
    return c;
  }
  var PALETTE = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f", "#edc949", "#af7aa1", "#ff9da7",
    "#9c755f", "#bab0ab", "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
    "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"];
  function colorFor(name, i) {
    return PALETTE[(i || 0) % PALETTE.length];
  }

  if (window.Chart) {
    Chart.defaults.color = "#8b98a5";
    Chart.defaults.borderColor = "rgba(139,152,165,0.15)";
    Chart.defaults.font.family = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif";
    Chart.defaults.plugins.legend.labels.boxWidth = 12;
    Chart.defaults.plugins.legend.labels.boxHeight = 12;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
  }

  var TEAL = "#2dd4bf", BLUE = "#5b8cff";

  function kpi(label, value, sub) {
    return '<div class="kpi"><div class="k-label">' + esc(label) + '</div>' +
      '<div class="k-value">' + value + '</div>' +
      (sub ? '<div class="k-sub">' + sub + '</div>' : '') + '</div>';
  }
  function yMoneyTicks(v) { return "$" + (v / 1000) + "k"; }
  function cutoffDate(range) {
    if (range === "all") return null;
    if (range === "ytd") { var n = new Date(); return new Date(Date.UTC(n.getFullYear(), 0, 1)); }
    var d = new Date();
    d.setUTCDate(d.getUTCDate() - parseInt(range, 10));
    return d;
  }

  // ============ View 1: spend (stacked area by campaign) ============
  function pivotSpend(rows) {
    var cutoff = cutoffDate(SPEND_RANGE);
    var cutoffStr = cutoff ? cutoff.toISOString().slice(0, 10) : null;
    var filtered = rows.filter(function (r) { return !cutoffStr || r.date >= cutoffStr; });
    var dates = Array.from(new Set(filtered.map(function (r) { return r.date; }))).sort();
    var campaignNames = Array.from(new Set(filtered.map(function (r) { return r.campaign; })));
    if (campaignNames.indexOf("Meta Ads") === -1) {
      campaignNames.push("Meta Ads");
    }
    function total(c) {
      return filtered.filter(function (r) { return r.campaign === c; }).reduce(function (s, r) { return s + (num(r.spend) || 0); }, 0);
    }
    campaignNames.sort(function (a, b) { return total(a) - total(b); });

    var datasets = campaignNames.map(function (cam, i) {
      var col = colorFor(cam, i);
      return {
        label: cam,
        data: dates.map(function (d) {
          var row = filtered.find(function (r) { return r.date === d && r.campaign === cam; });
          return row ? num(row.spend) : 0;
        }),
        backgroundColor: col, borderColor: "#0b0f14", borderWidth: 1,
        fill: true, stack: "spend", tension: 0, pointRadius: 0, pointHitRadius: 6,
        hidden: !!hiddenCampaigns[cam]
      };
    });
    return { labels: dates.map(shortDate), datasets: datasets, campaignNames: campaignNames };
  }

  function renderSpendLegend(campaignNames) {
    var legend = $("spend-legend");
    if (!legend) return;
    legend.innerHTML = campaignNames.map(function (cam, i) {
      var col = colorFor(cam, i);
      var off = hiddenCampaigns[cam] ? " off" : "";
      return '<span class="legend-item' + off + '" data-campaign="' + esc(cam) + '">' +
        '<span class="swatch" style="background:' + col + '"></span>' + esc(cam) + '</span>';
    }).join("");
    legend.querySelectorAll(".legend-item").forEach(function (el) {
      el.addEventListener("click", function () {
        var cam = el.getAttribute("data-campaign");
        hiddenCampaigns[cam] = !hiddenCampaigns[cam];
        renderSpendStacked();
      });
    });
  }

  function renderSpendStacked() {
    if (!DATA) return;
    var rows = (DATA.database && DATA.database.spend_by_campaign) || [];
    var p = pivotSpend(rows);
    if (spendChart) { try { spendChart.destroy(); } catch (e) {} spendChart = null; }
    renderSpendLegend(p.campaignNames);
    spendChart = makeChart("chart-spend-stacked", {
      type: "line",
      data: { labels: p.labels, datasets: p.datasets },
      options: {
        responsive: true, maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          title: { display: true, text: "Campaign spend (USD) vs Time (days)", color: "#e6edf3", font: { size: 14, weight: "600" } },
          legend: { display: false },
          tooltip: { callbacks: { label: function (ctx) { return ctx.dataset.label + ": $" + (ctx.parsed.y || 0).toLocaleString(); } } }
        },
        scales: {
          x: { stacked: true, title: { display: true, text: "Time (days)" }, ticks: { maxTicksLimit: 12, font: { size: 10 } } },
          y: { stacked: true, title: { display: true, text: "Campaign spend (USD)" }, ticks: { callback: function (v) { return "$" + v.toLocaleString(); } } }
        }
      }
    });
  }

  function renderSpendTable(cfg) {
    cfg = cfg || {};
    var ads = cfg.google_ads || {};
    var campaigns = (ads.campaigns || []).slice().sort(function (a, b) {
      return (num(b.daily_budget_usd) || 0) - (num(a.daily_budget_usd) || 0);
    });
    var rows = campaigns.map(function (c) {
      return "<tr><td>" + esc(c.name) + "</td><td>" + esc(c.channel) + "</td><td>" +
        esc(c.bidding_strategy) + "</td><td class='num'>" + money(c.daily_budget_usd) + "</td><td>" +
        esc(c.target || "—") + "</td></tr>";
    }).join("");
    $("table-spend").innerHTML =
      "<thead><tr><th>Campaign</th><th>Channel</th><th>Bidding</th><th class='num'>Budget</th><th>Target</th></tr></thead>" +
      "<tbody>" + rows + "</tbody>";
  }

  // ============ View 2: database / streaming ============
  var MARGIN_SERIES = [
    { label: "Revenue", key: "revenue", color: BLUE },
    { label: "Contribution margin", key: "contribution_margin", color: TEAL }
  ];

  function renderMargin(db) {
    db = db || {};
    var daily = (db.daily || []).slice().sort(function (a, b) { return a.date < b.date ? -1 : 1; });
    var cutoff = cutoffDate(MARGIN_RANGE);
    var cutoffStr = cutoff ? cutoff.toISOString().slice(0, 10) : null;
    var filtered = daily.filter(function (r) { return !cutoffStr || r.date >= cutoffStr; });

    var datasets = MARGIN_SERIES.map(function (s) {
      return {
        label: s.label,
        data: filtered.map(function (r) { return num(r[s.key]); }),
        borderColor: s.color, backgroundColor: s.color,
        borderWidth: 2, pointRadius: 0, pointHitRadius: 6, tension: 0.25, fill: false,
        hidden: !!hiddenMarginSeries[s.label]
      };
    });

    if (marginChart) { try { marginChart.destroy(); } catch (e) {} marginChart = null; }
    renderMarginLegend();
    marginChart = makeChart("chart-margin-time", {
      type: "line",
      data: { labels: filtered.map(function (r) { return shortDate(r.date); }), datasets: datasets },
      options: {
        responsive: true, maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          title: { display: true, text: "Revenue & contribution margin (USD) vs Time (days)", color: "#e6edf3", font: { size: 14, weight: "600" } },
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: function (ctx) { return ctx.dataset.label + ": $" + (ctx.parsed.y || 0).toLocaleString("en-US", { maximumFractionDigits: 2 }); }
            }
          }
        },
        scales: {
          x: { title: { display: true, text: "Time (days)" }, ticks: { maxTicksLimit: 12, font: { size: 10 } } },
          y: { title: { display: true, text: "Revenue & contribution margin (USD)" }, ticks: { callback: function (v) { return "$" + v.toLocaleString(); } } }
        }
      }
    });
  }

  function renderMarginLegend() {
    var legend = $("margin-legend");
    if (!legend) return;
    legend.innerHTML = MARGIN_SERIES.map(function (s) {
      var off = hiddenMarginSeries[s.label] ? " off" : "";
      return '<span class="legend-item' + off + '" data-series="' + esc(s.label) + '">' +
        '<span class="swatch" style="background:' + s.color + '"></span>' + esc(s.label) + '</span>';
    }).join("");
    legend.querySelectorAll(".legend-item").forEach(function (el) {
      el.addEventListener("click", function () {
        var lbl = el.getAttribute("data-series");
        hiddenMarginSeries[lbl] = !hiddenMarginSeries[lbl];
        renderMargin(DATA.database);
      });
    });
  }

  function marginReverseSelection() {
    if (!DATA) return;
    MARGIN_SERIES.forEach(function (s) { hiddenMarginSeries[s.label] = !hiddenMarginSeries[s.label]; });
    renderMargin(DATA.database);
  }

  // ============ View 3: attribution ============
  function renderAttribDonut() {
    if (!DATA) return;
    var attr = DATA.attribution || {};
    var rows = attr.daily_status || [];
    var cutoff = cutoffDate(ATTRIB_RANGE);
    var cutoffStr = cutoff ? cutoff.toISOString().slice(0, 10) : null;
    var f = rows.filter(function (r) { return !cutoffStr || r.date >= cutoffStr; });
    var att = f.reduce(function (s, r) { return s + (num(r.attributed_bookings) || 0); }, 0);
    var unatt = f.reduce(function (s, r) { return s + (num(r.unattributed_bookings) || 0); }, 0);
    var attRev = f.reduce(function (s, r) { return s + (num(r.attributed_revenue) || 0); }, 0);
    var unattRev = f.reduce(function (s, r) { return s + (num(r.unattributed_revenue) || 0); }, 0);
    var total = att + unatt;
    var pct = total ? Math.round(att / total * 100) : 0;

    $("attribution-kpis").innerHTML = [
      kpi("Attributed", int(att) + " (" + pct + "%)", money(attRev)),
      kpi("Unattributed", int(unatt) + " (" + (100 - pct) + "%)", money(unattRev)),
      kpi("Total sold trips", int(total))
    ].join("");

    $("donut-center").innerHTML = '<div class="donut-num">' + int(total) + '</div><div class="donut-label">trips</div>';

    if (donutChart) { try { donutChart.destroy(); } catch (e) {} donutChart = null; }
    donutChart = makeChart("chart-attributed-donut", {
      type: "doughnut",
      data: {
        labels: ["Attributed", "Unattributed"],
        datasets: [{
          data: [att, unatt],
          backgroundColor: ["#4e79a7", "#f28e2b"],
          borderColor: "#0b0f14", borderWidth: 2
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        cutout: "72%",
        plugins: {
          legend: { position: "bottom" },
          tooltip: { callbacks: { label: function (ctx) { return ctx.label + ": " + int(ctx.parsed) + " trips"; } } }
        }
      }
    });
  }

  function renderAttribution(attr) {
    renderAttribDonut();
    renderAttribStacked();
  }

  function pivotAttrib(rows) {
    var cutoff = cutoffDate(ATTRIB_RANGE);
    var cutoffStr = cutoff ? cutoff.toISOString().slice(0, 10) : null;
    var filtered = rows.filter(function (r) { return !cutoffStr || r.date >= cutoffStr; });
    var dates = Array.from(new Set(filtered.map(function (r) { return r.date; }))).sort();
    var campaignNames = Array.from(new Set(filtered.map(function (r) { return r.campaign; })));
    function total(c) {
      return filtered.filter(function (r) { return r.campaign === c; }).reduce(function (s, r) { return s + (num(r[ATTRIB_METRIC]) || 0); }, 0);
    }
    campaignNames.sort(function (a, b) { return total(a) - total(b); });

    var datasets = campaignNames.map(function (cam, i) {
      var col = colorFor(cam, i);
      return {
        label: cam,
        data: dates.map(function (d) {
          var row = filtered.find(function (r) { return r.date === d && r.campaign === cam; });
          return row ? num(row[ATTRIB_METRIC]) : 0;
        }),
        backgroundColor: col, borderColor: "#0b0f14", borderWidth: 1,
        fill: true, stack: "attrib", tension: 0, pointRadius: 0, pointHitRadius: 6,
        hidden: !!hiddenAttribCampaigns[cam]
      };
    });
    return { labels: dates.map(shortDate), datasets: datasets, campaignNames: campaignNames };
  }

  function renderAttribLegend(campaignNames) {
    var legend = $("attrib-legend");
    if (!legend) return;
    legend.innerHTML = campaignNames.map(function (cam, i) {
      var col = colorFor(cam, i);
      var off = hiddenAttribCampaigns[cam] ? " off" : "";
      return '<span class="legend-item' + off + '" data-campaign="' + esc(cam) + '">' +
        '<span class="swatch" style="background:' + col + '"></span>' + esc(cam) + '</span>';
    }).join("");
    legend.querySelectorAll(".legend-item").forEach(function (el) {
      el.addEventListener("click", function () {
        var cam = el.getAttribute("data-campaign");
        hiddenAttribCampaigns[cam] = !hiddenAttribCampaigns[cam];
        renderAttribStacked();
      });
    });
  }

  function renderAttribStacked() {
    if (!DATA) return;
    var rows = (DATA.attribution && DATA.attribution.by_campaign_day) || [];
    var p = pivotAttrib(rows);
    if (attribChart) { try { attribChart.destroy(); } catch (e) {} attribChart = null; }
    renderAttribLegend(p.campaignNames);
    var metricLabel = ATTRIB_METRIC === "revenue" ? "Revenue" : "Margin";
    attribChart = makeChart("chart-campaign-stacked", {
      type: "line",
      data: { labels: p.labels, datasets: p.datasets },
      options: {
        responsive: true, maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          title: { display: true, text: "Attributed " + metricLabel.toLowerCase() + " (USD) vs Time (days), by campaign", color: "#e6edf3", font: { size: 14, weight: "600" } },
          legend: { display: false },
          tooltip: { callbacks: { label: function (ctx) { return ctx.dataset.label + ": $" + (ctx.parsed.y || 0).toLocaleString(); } } }
        },
        scales: {
          x: { stacked: true, title: { display: true, text: "Time (days)" }, ticks: { maxTicksLimit: 12, font: { size: 10 } } },
          y: { stacked: true, title: { display: true, text: "Attributed " + metricLabel.toLowerCase() + " (USD)" }, ticks: { callback: function (v) { return "$" + v.toLocaleString(); } } }
        }
      }
    });
  }

  function reverseSelection() {
    if (!DATA) return;
    var rows = (DATA.database && DATA.database.spend_by_campaign) || [];
    var all = Array.from(new Set(rows.map(function (r) { return r.campaign; })));
    all.forEach(function (cam) { hiddenCampaigns[cam] = !hiddenCampaigns[cam]; });
    renderSpendStacked();
  }
  function reverseAttribSelection() {
    if (!DATA) return;
    var rows = (DATA.attribution && DATA.attribution.by_campaign_day) || [];
    var all = Array.from(new Set(rows.map(function (r) { return r.campaign; })));
    all.forEach(function (cam) { hiddenAttribCampaigns[cam] = !hiddenAttribCampaigns[cam]; });
    renderAttribStacked();
  }

  // ============ render all + load ============
  function renderAll() {
    destroyCharts();
    $("meta").textContent = "Updated " + new Date(DATA.generated_at).toLocaleString();
    renderSpendStacked();
    renderSpendTable(DATA.config);
    renderMargin(DATA.database);
    renderAttribution(DATA.attribution);
  }

  var TOKEN = (new URLSearchParams(location.search).get("t")) || window.DASH_TOKEN || "";
  function load() {
    fetch(ENDPOINT + (TOKEN ? "?t=" + encodeURIComponent(TOKEN) : ""), { credentials: "same-origin", cache: "no-store" })
      .then(function (r) {
        if (r.status === 401) throw new Error("Session expired — reload to sign in.");
        if (!r.ok) throw new Error("GET " + ENDPOINT + " returned HTTP " + r.status);
        return r.json();
      })
      .then(function (data) { DATA = data; renderAll(); })
      .catch(function (err) {
        var m = (err && err.message) ? err.message : "Could not load dashboard data.";
        ["database-kpis", "attribution-kpis"].forEach(function (id) {
          var el = $(id); if (el) el.innerHTML = '<div class="error">' + esc(m) + "</div>";
        });
      });
  }

  function wireRange(selId, onSet) {
    var sel = $(selId);
    if (!sel) return;
    sel.querySelectorAll("button").forEach(function (b) {
      b.addEventListener("click", function () {
        sel.querySelectorAll("button").forEach(function (x) { x.classList.remove("active"); });
        b.classList.add("active");
        onSet(b.getAttribute("data-range"));
      });
    });
  }
  function wireReverse(id, fn) {
    var b = $(id);
    if (b) b.addEventListener("click", fn);
  }
  function wireMetric() {
    var rev = $("metric-revenue"), mar = $("metric-margin");
    function set(m) {
      ATTRIB_METRIC = m;
      if (rev) rev.classList.toggle("active", m === "revenue");
      if (mar) mar.classList.toggle("active", m === "margin");
      renderAttribStacked();
    }
    if (rev) rev.addEventListener("click", function () { set("revenue"); });
    if (mar) mar.addEventListener("click", function () { set("margin"); });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      wireRange("range-selector", function (r) { SPEND_RANGE = r; renderSpendStacked(); });
      wireReverse("reverse-selection", reverseSelection);
      wireRange("attrib-range-selector", function (r) { ATTRIB_RANGE = r; renderAttribDonut(); renderAttribStacked(); });
      wireReverse("attrib-reverse", reverseAttribSelection);
      wireRange("margin-range-selector", function (r) { MARGIN_RANGE = r; renderMargin(DATA.database); });
      wireReverse("margin-reverse-selection", marginReverseSelection);
      wireMetric();
      load();
      setInterval(load, REFRESH_MS);
    });
  } else {
    wireRange("range-selector", function (r) { SPEND_RANGE = r; renderSpendStacked(); });
    wireReverse("reverse-selection", reverseSelection);
    wireRange("attrib-range-selector", function (r) { ATTRIB_RANGE = r; renderAttribStacked(); });
    wireReverse("attrib-reverse", reverseAttribSelection);
    wireMetric();
    load();
    setInterval(load, REFRESH_MS);
  }
})();
