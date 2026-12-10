(() => {
  const state = {
    funds: [],
    currentCode: "B-INNOTECH",
    range: "1Y",
    analysis: null,
    backtest: null,
    sortCol: "weight_pct",
    sortAsc: false,
    hoverIdx: -1,
    btHoverIdx: -1,
  };

  const $ = (id) => document.getElementById(id);

  function fmt(v, d = 4) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "-";
    return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function fmtSigned(v, d = 2, suffix = "%") {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "-";
    const n = Number(v);
    return `${n >= 0 ? "+" : ""}${n.toFixed(d)}${suffix}`;
  }

  function badgeClass(color) {
    return `badge badge-${color || "slate"}`;
  }

  function setStatus(msg) {
    $("statusMsg").textContent = msg;
  }

  async function apiJson(url, opts = {}) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let detail = `${res.status} ${res.statusText}`;
      try {
        const j = await res.json();
        if (j.detail) detail = j.detail;
      } catch {}
      throw new Error(detail);
    }
    return res.json();
  }

  async function loadFunds() {
    const data = await apiJson("/api/funds");
    state.funds = data.funds || [];
    renderFundPills();
  }

  function renderFundPills() {
    const nav = $("fundPills");
    nav.innerHTML = "";
    state.funds.forEach((f) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `pill-btn${f.code === state.currentCode ? " active" : ""}`;
      btn.textContent = f.code;
      btn.title = f.name_th;
      btn.onclick = () => selectFund(f.code);
      nav.appendChild(btn);
    });
  }

  const RANGE_POINTS = {
    "1W": 7,
    "2W": 14,
    "1M": 23,
    "3M": 65,
    "6M": 130,
    "1Y": 265,
    "3Y": 1000,
  };

  function getVisibleSeries() {
    const ser = (state.analysis && state.analysis.series) || [];
    const cap = RANGE_POINTS[state.range] || 265;
    return ser.length > cap ? ser.slice(-cap) : ser;
  }

  async function selectFund(code, refresh = false) {
    state.currentCode = code;
    state.hoverIdx = -1;
    renderFundPills();
    $("btnExportCsv").href = `/api/export/${encodeURIComponent(code)}?format=csv`;
    $("btnExportMd").href = `/api/export/${encodeURIComponent(code)}?format=md`;
    setStatus(`กำลังคำนวณ Pre-NAV สำหรับ ${code}...`);
    try {
      const apiRange = state.range === "3Y" ? "3Y" : "1Y";
      const data = await apiJson(
        `/api/funds/${encodeURIComponent(code)}/analysis?range=${apiRange}&refresh=${refresh}`
      );
      state.fetchedRange = apiRange;
      state.analysis = data;
      $("btLag").value = String(data.fund.typical_nav_lag_days || 2);
      renderAnalysis();
      resetSimulator();
      await loadBacktest();
      setStatus(`อัปเดตล่าสุด: ${data.latest_market_date} | L1 R²=${data.accuracy.layer1_r2.toFixed(4)}`);
    } catch (err) {
      setStatus(`เกิดข้อผิดพลาด: ${err.message}`);
    }
  }

  function renderGapTable() {
    const a = state.analysis;
    if (!a || !a.series || !a.series.length) return;
    const attr = a.attribution;
    const ser = a.series;
    let lastOffIdx = -1;
    for (let i = ser.length - 1; i >= 0; i--) {
      if (ser[i].official_nav != null) {
        lastOffIdx = i;
        break;
      }
    }
    if (lastOffIdx < 0) lastOffIdx = Math.max(0, ser.length - 1);
    const rows = ser.slice(lastOffIdx);
    const baseNav = attr.official_nav || rows[0].estimated_nav || 1;
    $("gapSub").textContent =
      attr.unannounced_days > 0
        ? `รอประกาศ ${attr.unannounced_days} วันทำการ (${attr.official_date} → ${attr.layer2_date})`
        : `อัปเดตถึงวันประกาศล่าสุด (${attr.official_date})`;

    const layerBadge = {
      official: '<span class="badge badge-blue">Official (ประกาศแล้ว)</span>',
      master_bridge: '<span class="badge badge-slate">Layer 1 (Master+FX)</span>',
      holdings_nowcast: '<span class="badge badge-amber">Layer 2 (Holdings)</span>',
      intraday_futures: '<span class="badge badge-amber">Layer 2+ (Futures)</span>',
    };

    $("gapBody").innerHTML = rows
      .map((p, idx) => {
        const isLast = idx === rows.length - 1 && p.official_nav == null;
        const prev = idx > 0 ? rows[idx - 1] : lastOffIdx > 0 ? ser[lastOffIdx - 1] : null;
        const dayRet =
          p.daily_return_pct != null
            ? p.daily_return_pct
            : prev && prev.estimated_nav > 0
            ? (p.estimated_nav / prev.estimated_nav - 1) * 100
            : null;
        const dayThb = prev ? p.estimated_nav - prev.estimated_nav : null;
        const cumPct = baseNav > 0 ? (p.estimated_nav / baseNav - 1) * 100 : 0;
        const cumThb = p.estimated_nav - baseNav;
        const dayCls = dayRet == null ? "" : dayRet >= 0 ? "text-pos" : "text-neg";
        const cumCls = cumPct >= 0 ? "text-pos" : "text-neg";
        const dayTxt =
          idx === 0
            ? dayRet != null
              ? `<span class="${dayCls}">${fmtSigned(dayRet, 2)}</span>`
              : "-"
            : `<span class="${dayCls}">${fmtSigned(dayRet, 2)}</span> <span style="color:var(--ink-muted)">(${fmtSigned(dayThb, 4, " ฿")})</span>`;
        const cumTxt =
          idx === 0
            ? '<span style="color:var(--ink-muted)">ฐานเปรียบเทียบ (T+0)</span>'
            : `<span class="${cumCls}">${fmtSigned(cumPct, 2)}</span> <span style="color:var(--ink-muted)">(${fmtSigned(cumThb, 4, " ฿")})</span>`;
        const ciTxt =
          p.official_nav == null && p.lower_ci != null
            ? `${fmt(p.lower_ci, 2)}–${fmt(p.upper_ci, 2)}` +
              (p.fx_rate != null ? ` <span style="color:var(--ink-muted)">· FX ${fmt(p.fx_rate, 2)}</span>` : "")
            : p.fx_rate != null
            ? `<span style="color:var(--ink-muted)">FX ${fmt(p.fx_rate, 2)}</span>`
            : "-";
        return `
          <tr${isLast ? ' style="background:rgba(217,119,6,0.08)"' : ""}>
            <td class="mono" style="font-weight:${isLast ? 700 : 600}">${p.date}</td>
            <td>${layerBadge[p.source_layer] || layerBadge.holdings_nowcast}</td>
            <td class="num mono" style="font-weight:${isLast ? 700 : 600}">${fmt(p.estimated_nav, 4)}</td>
            <td class="num mono">${dayTxt}</td>
            <td class="num mono">${cumTxt}</td>
            <td class="num mono">${ciTxt}</td>
          </tr>
        `;
      })
      .join("");
  }

  function renderAnalysis() {
    const a = state.analysis;
    if (!a) return;
    const f = a.fund;
    const attr = a.attribution;
    const z = a.zone;
    const acc = a.accuracy;

    $("metaFundName").textContent = `${f.code} — ${f.name_th}`;
    $("metaMasterInfo").textContent = ` | บลจ. ${f.amc} • กองทุนหลัก: ${f.master_name} (${f.master_yahoo}) • Hedge ~${acc.implied_fx_hedge_pct.toFixed(1)}% • Cut-off ${f.cutoff_time_bkk} น.`;
    const hStatus = acc.model_health_status || "healthy";
    const hLbl = acc.model_health_label_th || "แม่นยำปกติ";
    $("metaHealthBadge").className = `badge badge-health-${hStatus}`;
    $("metaHealthBadge").textContent = `${hStatus === "healthy" ? "✓" : "⚠"} ${hLbl}`;
    $("metaHealthBadge").title = acc.model_health_note_th || "";

    // KPI 1: Official
    $("kpiOfficialDate").textContent = attr.official_date;
    $("kpiOfficialNav").textContent = `${fmt(attr.official_nav, 4)} ฿`;
    $("kpiOfficialSub").innerHTML = `<span>ยังไม่ประกาศ <strong class="mono">${attr.unannounced_days}</strong> ช่วงตลาด</span><span>AUM: <span class="mono">${a.aum_thb ? (a.aum_thb / 1e9).toFixed(2) + "B ฿" : "-"}</span></span>`;

    // KPI 2: Live Pre-NAV
    $("kpiEstimateDate").textContent = attr.layer2_date;
    $("kpiEstimateNav").textContent = `${fmt(attr.layer2_nav, 4)} ฿`;
    const gapCls = attr.total_unannounced_return_pct >= 0 ? "text-pos" : "text-neg";
    $("kpiEstimateSub").innerHTML = `
      <span class="${gapCls} mono">${fmtSigned(attr.total_unannounced_return_pct, 2)} (${fmtSigned(attr.total_unannounced_diff_thb, 4, " ฿")})</span>
      <span class="mono" style="color:var(--ink-muted)">95% CI: ${fmt(attr.layer2_lower_ci, 3)}–${fmt(attr.layer2_upper_ci, 3)}</span>
    `;

    // KPI 3: Buy/Sell Zone Score
    $("kpiZoneScore").textContent = z.score.toFixed(1);
    $("kpiZoneBadge").className = badgeClass(z.signal_color);
    $("kpiZoneBadge").textContent = z.label_en;
    $("kpiScoreThumb").style.left = `${Math.max(2, Math.min(98, z.score))}%`;
    const scoreDiff = z.score - z.official_score;
    $("kpiScoreSub").innerHTML = `<span><strong>${z.label_th}</strong></span><span class="mono" style="color:var(--ink-muted)">Official Score: ${z.official_score.toFixed(1)} (${scoreDiff >= 0 ? "+" : ""}${scoreDiff.toFixed(1)})</span>`;

    // KPI 4: Price Ladder
    $("kpiDdBadge").textContent = `DD ${z.drawdown_from_52w_high_pct.toFixed(2)}%`;
    $("kpiPriceLadder").innerHTML = `
      <div class="ladder-row"><span>น่าซื้อมาก (Deep Value)</span><strong class="mono text-pos">&le; ${fmt(z.deep_value_price, 4)}</strong></div>
      <div class="ladder-row"><span>โซนทยอยสะสม (Buy)</span><strong class="mono" style="color:var(--teal)">${fmt(z.buy_zone_low, 2)}–${fmt(z.buy_zone_high, 2)}</strong></div>
      <div class="ladder-row"><span>ราคากลาง (EMA50)</span><strong class="mono">${fmt(z.fair_value_price, 4)}</strong></div>
      <div class="ladder-row"><span>ขายทำกำไร (Take Profit)</span><strong class="mono text-neg">&ge; ${fmt(z.take_profit_price, 4)}</strong></div>
      <div class="ladder-row" style="border:none"><span>RSI(14) / Z-60d</span><span class="mono">${z.rsi_14.toFixed(1)} / ${fmtSigned(z.zscore_60, 2, "σ")}</span></div>
    `;

    // Reasons
    $("reasonsBox").innerHTML = (z.reasons_th || [])
      .map((r) => `<div class="reason-item"><span class="reason-dot"></span><span>${r}</span></div>`)
      .join("");

    // Tab 1: Waterfall + Holdings
    $("valuationNote").textContent = attr.valuation_note_th;
    const maxAbsDelta = Math.max(
      0.5,
      ...attr.waterfall_steps.map((w) => Math.abs(w.delta_pct || 0))
    );
    $("waterfallList").innerHTML = attr.waterfall_steps
      .map((w) => {
        const isBase = w.kind === "base";
        const isTot = w.kind === "total";
        const barW = isBase ? 100 : Math.min(100, (Math.abs(w.delta_pct) / maxAbsDelta) * 100);
        const barColor = isBase
          ? "#64748b"
          : isTot
          ? "#1d4ed8"
          : w.delta_pct >= 0
          ? "#047857"
          : "#be123c";
        const cls = w.delta_pct > 0 ? "text-pos" : w.delta_pct < 0 ? "text-neg" : "";
        return `
          <div class="wf-row ${isTot ? "wf-total" : ""}">
            <div class="wf-label">
              <span>${w.label}</span>
              <span class="wf-sub">${w.sublabel}</span>
            </div>
            <div class="wf-bar-wrap"><div class="wf-bar" style="width:${barW.toFixed(1)}%;background:${barColor}"></div></div>
            <div class="mono" style="text-align:right">
              <div>${fmt(w.value_nav, 4)} ฿</div>
              ${isBase ? "" : `<div class="${cls}" style="font-size:11.5px">${fmtSigned(w.delta_pct, 2)} (${fmtSigned(w.delta_thb, 4, "")})</div>`}
            </div>
          </div>
        `;
      })
      .join("");

    $("holdingsSubtitle").textContent = `สัดส่วน ณ ${f.holdings_as_of || "-"} | อ้างอิง ${attr.master_date} → ${attr.layer2_date}`;
    renderGapTable();
    renderHoldingsTable();
    renderAccuracyTab();
    drawMainChart();
  }

  function renderHoldingsTable() {
    if (!state.analysis) return;
    const rows = [...(state.analysis.holdings_attribution || [])];
    rows.sort((a, b) => {
      const va = Number(a[state.sortCol] || 0);
      const vb = Number(b[state.sortCol] || 0);
      return state.sortAsc ? va - vb : vb - va;
    });
    $("holdingsBody").innerHTML = rows
      .map((h) => {
        const retCls = h.usd_return_pct >= 0 ? "text-pos" : "text-neg";
        return `
          <tr>
            <td class="mono"><strong>${h.symbol}</strong>${h.is_proxy ? ' <span class="badge badge-slate">Proxy</span>' : ""}</td>
            <td>${h.name}</td>
            <td><span class="badge badge-blue">${h.region}</span></td>
            <td class="num mono">${h.weight_pct.toFixed(1)}%</td>
            <td class="num mono">${h.price_start != null ? fmt(h.price_start, 2) : "-"}</td>
            <td class="num mono">${h.price_latest != null ? fmt(h.price_latest, 2) : "-"}</td>
            <td class="num mono">${fmtSigned(h.local_return_pct, 2)}</td>
            <td class="num mono">${fmtSigned(h.fx_return_pct, 2)}</td>
            <td class="num mono ${retCls}">${fmtSigned(h.usd_return_pct, 2)}</td>
            <td class="num mono ${retCls}">${h.contribution_bps >= 0 ? "+" : ""}${h.contribution_bps.toFixed(1)}</td>
          </tr>
        `;
      })
      .join("");
  }

  // Simulator
  let simTimer = null;
  function resetSimulator() {
    $("simUs").value = 0;
    $("simAsia").value = 0;
    $("simEu").value = 0;
    $("simFx").value = 0;
    updateSimulatorLabels();
    runSimulation();
  }

  function updateSimulatorLabels() {
    $("simUsVal").textContent = fmtSigned($("simUs").value, 2);
    $("simAsiaVal").textContent = fmtSigned($("simAsia").value, 2);
    $("simEuVal").textContent = fmtSigned($("simEu").value, 2);
    $("simFxVal").textContent = fmtSigned($("simFx").value, 2);
  }

  function runSimulation() {
    if (!state.analysis) return;
    const a = state.analysis;
    const holdings = a.holdings_attribution || [];
    let usW = 0, asW = 0, euW = 0;
    holdings.forEach((h) => {
      if (h.region === "US") usW += h.weight_pct;
      else if (h.region === "Asia") asW += h.weight_pct;
      else if (h.region === "EU") euW += h.weight_pct;
    });
    const totW = Math.max(1, usW + asW + euW);
    const sUs = Number($("simUs").value);
    const sAs = Number($("simAsia").value);
    const sEu = Number($("simEu").value);
    const sFx = Number($("simFx").value);

    const eqExp = (a.fund.equity_exposure_pct || 99) / 100.0;
    const masterShock = ((usW * sUs + asW * sAs + euW * sEu) / totW) * eqExp;
    const navDelta = a.accuracy.beta_master * masterShock + a.accuracy.beta_fx * sFx;
    const simNav = a.zone.estimated_nav * (1 + navDelta / 100.0);

    const prices = a.series.slice(-252).map((p) => p.estimated_nav);
    if (prices.length) prices[prices.length - 1] = simNav;
    const high52 = Math.max(...prices, simNav);
    const dd = high52 > 0 ? (simNav / high52 - 1) * 100 : 0;

    const r60 = prices.slice(-60);
    const m60 = r60.reduce((s, v) => s + v, 0) / Math.max(1, r60.length);
    const v60 = r60.reduce((s, v) => s + (v - m60) ** 2, 0) / Math.max(1, r60.length);
    const z60 = v60 > 1e-10 ? (simNav - m60) / Math.sqrt(v60) : 0;
    const simRsi = Math.max(5, Math.min(95, a.zone.rsi_14 + navDelta * 2.2));

    const interp = (x, pts) => {
      if (x <= pts[0][0]) return pts[0][1];
      if (x >= pts[pts.length - 1][0]) return pts[pts.length - 1][1];
      for (let i = 1; i < pts.length; i++) {
        if (x <= pts[i][0]) {
          const t = (x - pts[i - 1][0]) / (pts[i][0] - pts[i - 1][0] || 1);
          return pts[i - 1][1] + t * (pts[i][1] - pts[i - 1][1]);
        }
      }
      return pts[pts.length - 1][1];
    };
    const ddS = interp(dd, [[-20, 100], [-15, 96], [-10, 82], [-5, 58], [-2, 42], [0, 22]]);
    const rsiS = interp(simRsi, [[20, 100], [30, 92], [40, 74], [50, 50], [60, 30], [70, 12], [80, 5]]);
    const zS = interp(z60, [[-2.5, 100], [-2, 95], [-1, 76], [0, 50], [1, 26], [2, 8], [2.5, 4]]);
    const dist50 = a.zone.ema_50 > 0 ? (simNav / a.zone.ema_50 - 1) * 100 : 0;
    let trS = interp(dist50, [[-10, 96], [-5, 82], [-2, 66], [0, 50], [3, 34], [6, 18], [10, 6]]);
    if (a.zone.ema_200 > 0 && simNav > a.zone.ema_200 && dist50 < -1.5) trS = Math.min(100, trS + 6);
    const simScore = Math.max(0, Math.min(100, 0.3 * ddS + 0.25 * rsiS + 0.25 * zS + 0.2 * trS));

    let lblTh = "โซนขายทำกำไร (Take Profit)", lblEn = "Take Profit", col = "crimson";
    if (simScore >= 75) { lblTh = "โซนน่าซื้อมาก (Strong Buy)"; lblEn = "Strong Buy"; col = "emerald"; }
    else if (simScore >= 60) { lblTh = "โซนทยอยสะสม (Accumulate)"; lblEn = "Accumulate"; col = "teal"; }
    else if (simScore >= 40) { lblTh = "โซนกลาง / รอดูจังหวะ (Neutral)"; lblEn = "Neutral"; col = "slate"; }
    else if (simScore >= 25) { lblTh = "เริ่มตึงตัว / ชะลอซื้อ (Caution)"; lblEn = "Caution"; col = "amber"; }

    const dCls = navDelta >= 0 ? "text-pos" : "text-neg";
    $("simNavOut").innerHTML = `${fmt(simNav, 4)} ฿ <span class="${dCls}" style="font-size:13px">(${fmtSigned(navDelta, 2)})</span>`;
    $("simScoreOut").innerHTML = `${simScore.toFixed(1)} <span class="${badgeClass(col)}">${lblEn}</span>`;
    $("simNoteOut").textContent = `จำลองสถานการณ์: Master ${fmtSigned(masterShock, 2)} และ FX ${fmtSigned(sFx, 2)} → คาดการณ์ NAV ${fmt(simNav, 4)} บาท (${fmtSigned(navDelta, 2)}) | คะแนนโซน ${simScore.toFixed(1)}/100 (${lblTh})`;
  }

  // Backtest
  async function loadBacktest() {
    const years = $("btYears").value;
    const lag = $("btLag").value;
    const thresh = $("btThresh").value;
    const mode = $("btMode").value;
    const fee = $("btFee").value;
    try {
      const bt = await apiJson(
        `/api/funds/${encodeURIComponent(state.currentCode)}/backtest?years=${years}&lag=${lag}&buy_threshold=${thresh}&mode=${mode}&fee=${fee}`
      );
      state.backtest = bt;
      renderBacktest();
    } catch (err) {
      $("btEdgeBanner").textContent = `ไม่สามารถรัน Backtest ได้: ${err.message}`;
    }
  }

  function renderBacktest() {
    const bt = state.backtest;
    if (!bt) return;
    const sav = bt.pre_nav_vs_delayed_cost_savings_bps;
    const roiDiff = bt.pre_nav_vs_delayed_return_diff_pct;
    $("btEdgeBanner").innerHTML = `
      <div>
        <strong>ผลทดสอบ (${bt.start_date} ถึง ${bt.end_date}, ${bt.trading_days} วันทำการ):</strong>
        Pre-NAV ช่วยซื้อได้ต้นทุนเฉลี่ยดีกว่าการรอ NAV ทางการ (T+${bt.params.nav_lag_days}) อยู่
        <strong class="mono">${sav >= 0 ? "+" : ""}${sav.toFixed(1)} bps</strong>
      </div>
      <div class="mono"><strong>ส่วนต่าง ROI: ${roiDiff >= 0 ? "+" : ""}${roiDiff.toFixed(2)}%</strong> | เทียบ DCA: ${bt.pre_nav_vs_dca_cost_savings_bps >= 0 ? "+" : ""}${bt.pre_nav_vs_dca_cost_savings_bps.toFixed(1)} bps</div>
    `;

    $("btSummaryBody").innerHTML = bt.strategies
      .map((s) => {
        const roiCls = s.return_on_invested_pct >= 0 ? "text-pos" : "text-neg";
        return `
          <tr>
            <td><strong>${s.name_th}</strong></td>
            <td class="num mono">${fmt(s.total_invested_thb, 0)}</td>
            <td class="num mono"><strong>${fmt(s.final_value_thb, 0)}</strong></td>
            <td class="num mono ${roiCls}">${s.profit_thb >= 0 ? "+" : ""}${fmt(s.profit_thb, 0)}</td>
            <td class="num mono ${roiCls}">${fmtSigned(s.return_on_invested_pct, 2)}</td>
            <td class="num mono">${fmtSigned(s.cagr_pct, 2)}</td>
            <td class="num mono">${fmt(s.avg_cost_thb, 4)}</td>
            <td class="num mono text-neg">${s.max_drawdown_pct.toFixed(2)}%</td>
            <td class="num mono">${s.sharpe_ratio.toFixed(2)}</td>
            <td class="num mono">${s.num_trades}</td>
          </tr>
        `;
      })
      .join("");

    $("btTradesBody").innerHTML = (bt.trade_log || []).slice(0, 25)
      .map((t) => {
        const adv = t.advantage_bps || 0;
        const advCls = adv >= 0 ? "text-pos" : "text-neg";
        return `
          <tr>
            <td class="mono">${t.date}</td>
            <td>${t.strategy === "pre_nav" ? '<span class="badge badge-blue">Pre-NAV</span>' : '<span class="badge badge-slate">Delayed</span>'}</td>
            <td><span class="badge ${t.action === "BUY" ? "badge-emerald" : "badge-crimson"}">${t.action}</span></td>
            <td class="num mono">${t.score.toFixed(1)}</td>
            <td class="num mono">${fmt(t.trigger_nav, 4)}</td>
            <td class="num mono"><strong>${fmt(t.fill_nav, 4)}</strong></td>
            <td class="num mono">${t.delayed_ref_nav != null ? fmt(t.delayed_ref_nav, 4) : "-"}</td>
            <td class="num mono ${advCls}">${adv >= 0 ? "+" : ""}${adv.toFixed(1)}</td>
            <td class="num mono">${fmt(t.amount_thb, 0)}</td>
          </tr>
        `;
      })
      .join("");

    drawBacktestChart();
  }

  // Accuracy Tab
  function renderAccuracyTab() {
    const acc = state.analysis.accuracy;
    const f = state.analysis.fund;
    const hStatus = acc.model_health_status || "healthy";
    const hLbl = acc.model_health_label_th || "แม่นยำปกติ";
    if ($("accHealthBanner")) {
      $("accHealthBanner").innerHTML = `
        <div>
          <strong>Model Health &amp; Drift Monitor:</strong>
          <span class="badge badge-health-${hStatus}" style="margin:0 6px">${hStatus === "healthy" ? "✓" : "⚠"} ${hLbl}</span>
          <span>${acc.model_health_note_th || ""}</span>
        </div>
        <div class="mono">Holdings ณ ${f.holdings_as_of || "-"}</div>
      `;
    }
    $("accGrid").innerHTML = `
      <div class="mini-stat"><div class="mini-stat-label">Layer 1 R² (Master+FX → ไทย)</div><div class="mini-stat-val mono text-pos">${acc.layer1_r2.toFixed(4)}</div></div>
      <div class="mini-stat"><div class="mini-stat-label">Layer 1 MAE / ทิศทางแม่นยำ</div><div class="mini-stat-val mono">${acc.layer1_mae_pct.toFixed(3)}% <span style="font-size:13px;color:var(--ink-muted)">(${acc.layer1_directional_acc_pct.toFixed(1)}%)</span></div></div>
      <div class="mini-stat"><div class="mini-stat-label">Auto-Detected FX Hedging</div><div class="mini-stat-val mono" style="color:var(--accent)">~${acc.implied_fx_hedge_pct.toFixed(1)}% <span style="font-size:12px;color:var(--ink-muted)">(βfx=${acc.beta_fx.toFixed(2)})</span></div></div>
      <div class="mini-stat"><div class="mini-stat-label">Layer 2 Holdings (1D R² / 5D Corr)</div><div class="mini-stat-val mono">${acc.layer2_1d_r2.toFixed(3)} / ${acc.layer2_5d_corr.toFixed(3)}</div></div>
    `;

    $("accTableBody").innerHTML = (acc.recent_validation_rows || [])
      .map((r) => {
        const errCls = Math.abs(r.error_pct) <= 0.25 ? "text-pos" : "text-warn";
        return `
          <tr>
            <td class="mono">${r.date}</td>
            <td class="num mono">${fmt(r.actual_nav, 4)}</td>
            <td class="num mono">${fmt(r.pred_nav, 4)}</td>
            <td class="num mono">${fmtSigned(r.actual_ret_pct, 2)}</td>
            <td class="num mono">${fmtSigned(r.pred_ret_pct, 2)}</td>
            <td class="num mono ${errCls}">${fmtSigned(r.error_pct, 3)}</td>
          </tr>
        `;
      })
      .join("");

    drawScatterChart();
  }

  const TH_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."];
  function fmtThaiShort(iso) {
    const m = parseInt(iso.slice(5, 7), 10) - 1;
    const d = parseInt(iso.slice(8, 10), 10);
    return `${d} ${TH_MONTHS[m] || iso.slice(5, 7)}`;
  }

  // Canvas helpers
  function setupCanvas(canvas) {
    const rect = canvas.parentElement.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(300, Math.floor(rect.width));
    const h = Math.max(220, Math.floor(rect.height));
    canvas.width = w * dpr;
    canvas.height = h * dpr;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function drawMainChart() {
    const a = state.analysis;
    const pts = getVisibleSeries();
    if (!a || pts.length < 2) return;
    const canvas = $("mainChart");
    const { ctx, w, h } = setupCanvas(canvas);
    const z = a.zone;

    const isDetailed = pts.length <= 15;
    const showEma20 = $("chkEma20").checked && pts.length > 15;
    const showEma50 = $("chkEma50").checked && pts.length > 15;
    const showEma200 = $("chkEma200").checked && pts.length > 15;
    const showBb = $("chkBb").checked && pts.length > 15;
    const showZones = $("chkZones").checked;

    const pad = { l: 58, r: 30, t: 22, b: 30 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    const vals = [];
    pts.forEach((p) => {
      vals.push(p.estimated_nav);
      if (p.lower_ci != null) vals.push(p.lower_ci);
      if (p.upper_ci != null) vals.push(p.upper_ci);
      if (showBb && p.bb_upper != null) vals.push(p.bb_upper, p.bb_lower);
      if (showEma200 && p.ema_200 != null) vals.push(p.ema_200);
    });
    let minV = Math.min(...vals);
    let maxV = Math.max(...vals);
    const span = maxV - minV || 0.01;
    minV -= span * 0.08;
    maxV += span * 0.11;
    const yDec = span < 0.8 ? 3 : 2;

    const xOf = (i) => pad.l + (i / (pts.length - 1)) * cw;
    const yOf = (v) => pad.t + ((maxV - v) / (maxV - minV)) * ch;

    ctx.clearRect(0, 0, w, h);

    // Zone background bands
    if (showZones) {
      const yBuyTop = Math.max(pad.t, yOf(z.buy_zone_high));
      const yBuyBot = Math.min(pad.t + ch, yOf(z.deep_value_price));
      if (yBuyBot > yBuyTop && yBuyTop < pad.t + ch && yBuyBot > pad.t) {
        ctx.fillStyle = "rgba(4, 120, 87, 0.09)";
        ctx.fillRect(pad.l, yBuyTop, cw, yBuyBot - yBuyTop);
      }
      const yTpBot = Math.min(pad.t + ch, yOf(z.take_profit_price));
      if (yTpBot > pad.t) {
        ctx.fillStyle = "rgba(190, 18, 60, 0.07)";
        ctx.fillRect(pad.l, pad.t, cw, yTpBot - pad.t);
      }
    }

    // Horizontal grid + Y labels
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#64748b";
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.textAlign = "right";
    for (let g = 0; g <= 5; g++) {
      const v = minV + ((maxV - minV) * g) / 5;
      const y = yOf(v);
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      ctx.fillText(v.toFixed(yDec), pad.l - 6, y + 4);
    }

    // X labels
    ctx.font = isDetailed ? "11px 'IBM Plex Sans Thai', sans-serif" : "11px 'JetBrains Mono', monospace";
    if (isDetailed) {
      const stepX = cw < 420 && pts.length > 8 ? 2 : 1;
      pts.forEach((p, idx) => {
        if (idx === 0 || idx === pts.length - 1 || idx % stepX === 0) {
          ctx.textAlign = idx === 0 ? "left" : idx === pts.length - 1 ? "right" : "center";
          ctx.fillText(fmtThaiShort(p.date), xOf(idx), h - 8);
        }
      });
    } else {
      const xTicks = Math.min(6, pts.length);
      for (let k = 0; k < xTicks; k++) {
        const idx = Math.floor((k * (pts.length - 1)) / Math.max(1, xTicks - 1));
        ctx.textAlign = k === 0 ? "left" : k === xTicks - 1 ? "right" : "center";
        ctx.fillText(pts.length <= 35 ? fmtThaiShort(pts[idx].date) : pts[idx].date.slice(2), xOf(idx), h - 8);
      }
    }

    // Bollinger shaded + lines
    if (showBb) {
      ctx.beginPath();
      pts.forEach((p, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(p.bb_upper)) : ctx.lineTo(xOf(i), yOf(p.bb_upper))));
      for (let i = pts.length - 1; i >= 0; i--) ctx.lineTo(xOf(i), yOf(pts[i].bb_lower));
      ctx.closePath();
      ctx.fillStyle = "rgba(148, 163, 184, 0.12)";
      ctx.fill();

      [ "bb_upper", "bb_lower" ].forEach((key) => {
        ctx.beginPath();
        pts.forEach((p, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(p[key])) : ctx.lineTo(xOf(i), yOf(p[key]))));
        ctx.strokeStyle = "rgba(148, 163, 184, 0.65)";
        ctx.lineWidth = 1;
        ctx.stroke();
      });
    }

    const drawOverlay = (key, color, width = 1.4) => {
      ctx.beginPath();
      pts.forEach((p, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(p[key])) : ctx.lineTo(xOf(i), yOf(p[key]))));
      ctx.strokeStyle = color;
      ctx.lineWidth = width;
      ctx.stroke();
    };
    if (showEma20) drawOverlay("ema_20", "#6366f1", 1.2);
    if (showEma50) drawOverlay("ema_50", "#0f766e", 1.5);
    if (showEma200) drawOverlay("ema_200", "#475569", 1.5);

    // Split official vs unannounced bridge
    let lastOffIdx = -1;
    pts.forEach((p, i) => {
      if (p.official_nav != null) lastOffIdx = i;
    });

    // Official NAV solid line
    if (lastOffIdx >= 0) {
      ctx.beginPath();
      for (let i = 0; i <= lastOffIdx; i++) {
        const x = xOf(i);
        const y = yOf(pts[i].official_nav);
        i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      }
      ctx.strokeStyle = "#1d4ed8";
      ctx.lineWidth = 2.2;
      ctx.stroke();
    }

    // Unannounced Bridge CI cone + dashed amber line
    if (lastOffIdx < pts.length - 1) {
      const startI = Math.max(0, lastOffIdx);
      ctx.beginPath();
      for (let i = startI; i < pts.length; i++) {
        const yUp = yOf(pts[i].upper_ci ?? pts[i].estimated_nav);
        i === startI ? ctx.moveTo(xOf(i), yUp) : ctx.lineTo(xOf(i), yUp);
      }
      for (let i = pts.length - 1; i >= startI; i--) {
        const yLo = yOf(pts[i].lower_ci ?? pts[i].estimated_nav);
        ctx.lineTo(xOf(i), yLo);
      }
      ctx.closePath();
      ctx.fillStyle = "rgba(217, 119, 6, 0.22)";
      ctx.fill();

      ctx.beginPath();
      ctx.setLineDash([5, 4]);
      for (let i = startI; i < pts.length; i++) {
        const x = xOf(i);
        const y = yOf(pts[i].estimated_nav);
        i === startI ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      }
      ctx.strokeStyle = "#d97706";
      ctx.lineWidth = 2.5;
      ctx.stroke();
      ctx.setLineDash([]);
    }

    if (isDetailed) {
      const lblStep = cw < 420 && pts.length > 8 ? 2 : 1;
      pts.forEach((p, idx) => {
        const cx = xOf(idx);
        const cy = yOf(p.estimated_nav);
        const isEst = p.official_nav == null;
        ctx.beginPath();
        ctx.arc(cx, cy, isEst ? 4.5 : 3.8, 0, Math.PI * 2);
        ctx.fillStyle = isEst ? "#d97706" : "#1d4ed8";
        ctx.fill();
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.stroke();

        if (idx === 0 || idx === pts.length - 1 || idx % lblStep === 0) {
          ctx.fillStyle = isEst ? "#b45309" : "#0f172a";
          ctx.font = "600 10px 'JetBrains Mono', monospace";
          ctx.textAlign = idx === 0 ? "left" : idx === pts.length - 1 ? "right" : "center";
          const ty = cy - 9 < pad.t + 10 ? cy + 16 : cy - 8;
          ctx.fillText(p.estimated_nav.toFixed(yDec === 3 ? 3 : 2), cx, ty);
        }
      });
    } else if (lastOffIdx >= 0 && lastOffIdx < pts.length - 1) {
      // Endpoint markers
      pts.slice(lastOffIdx).forEach((p, k) => {
        const idx = lastOffIdx + k;
        ctx.beginPath();
        ctx.arc(xOf(idx), yOf(p.estimated_nav), k === 0 ? 4 : 4.5, 0, Math.PI * 2);
        ctx.fillStyle = k === 0 ? "#1d4ed8" : "#d97706";
        ctx.fill();
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.5;
        ctx.stroke();
      });
    }

    // Hover crosshair
    if (state.hoverIdx >= 0 && state.hoverIdx < pts.length) {
      const i = state.hoverIdx;
      const p = pts[i];
      const hx = xOf(i);
      const hy = yOf(p.estimated_nav);
      ctx.strokeStyle = "rgba(15, 23, 42, 0.35)";
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(hx, pad.t);
      ctx.lineTo(hx, pad.t + ch);
      ctx.stroke();
      ctx.setLineDash([]);

      ctx.beginPath();
      ctx.arc(hx, hy, 5, 0, Math.PI * 2);
      ctx.fillStyle = p.official_nav != null ? "#1d4ed8" : "#d97706";
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      ctx.stroke();
    }
  }

  function bindMainChartEvents() {
    const canvas = $("mainChart");
    const tip = $("mainTooltip");
    function showMainTipAt(clientX) {
      const pts = getVisibleSeries();
      if (!state.analysis || !pts.length) return;
      const rect = canvas.getBoundingClientRect();
      const x = clientX - rect.left;
      const padL = 58;
      const padR = 30;
      const cw = rect.width - padL - padR;
      const ratio = Math.max(0, Math.min(1, (x - padL) / Math.max(1, cw)));
      const idx = Math.round(ratio * (pts.length - 1));
      state.hoverIdx = idx;
      drawMainChart();

      const p = pts[idx];
      const layerMap = {
        official: "Official NAV",
        master_bridge: "Layer 1 (Master+FX)",
        holdings_nowcast: "Layer 2 (Holdings)",
        intraday_futures: "Layer 2+ (Futures)",
      };
      tip.style.display = "block";
      tip.innerHTML = `
        <div class="mono" style="font-weight:700;margin-bottom:3px">${p.date} (${layerMap[p.source_layer] || p.source_layer})</div>
        <div>NAV: <strong class="mono">${fmt(p.estimated_nav, 4)} ฿</strong> ${p.daily_return_pct != null ? `(${fmtSigned(p.daily_return_pct, 2)})` : ""}</div>
        ${p.official_nav == null && p.lower_ci != null ? `<div style="color:#fcd34d">95% CI: ${fmt(p.lower_ci, 3)} – ${fmt(p.upper_ci, 3)}</div>` : ""}
        ${p.fx_rate != null ? `<div>FX USD/THB: <span class="mono">${fmt(p.fx_rate, 2)}</span></div>` : ""}
        <div>Drawdown: <span class="mono">${p.drawdown_pct != null ? p.drawdown_pct.toFixed(2) + "%" : "-"}</span> | RSI: <span class="mono">${p.rsi_14 != null ? p.rsi_14.toFixed(1) : "-"}</span></div>
        <div>Zone Score: <strong class="mono">${p.buy_score != null ? p.buy_score.toFixed(1) : "-"}</strong> (${p.zone_label || "-"})</div>
      `;
      const leftPos = x + 16 + 225 > rect.width ? x - 230 : x + 16;
      tip.style.left = `${Math.max(8, leftPos)}px`;
      tip.style.top = `14px`;
    }
    canvas.addEventListener("mousemove", (e) => showMainTipAt(e.clientX));
    canvas.addEventListener("touchstart", (e) => {
      if (e.touches && e.touches[0]) showMainTipAt(e.touches[0].clientX);
    }, { passive: true });
    canvas.addEventListener("touchmove", (e) => {
      if (e.touches && e.touches[0]) showMainTipAt(e.touches[0].clientX);
    }, { passive: true });
    canvas.addEventListener("mouseleave", () => {
      state.hoverIdx = -1;
      tip.style.display = "none";
      drawMainChart();
    });
  }

  function drawBacktestChart() {
    const bt = state.backtest;
    if (!bt || !bt.strategies || !bt.strategies.length) return;
    const canvas = $("btChart");
    const { ctx, w, h } = setupCanvas(canvas);
    const pad = { l: 64, r: 34, t: 18, b: 28 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    const colors = {
      pre_nav: "#1d4ed8",
      delayed_official: "#d97706",
      dca: "#047857",
      buy_hold: "#64748b",
    };

    const allVals = [];
    bt.strategies.forEach((s) => s.equity_curve.forEach((pt) => allVals.push(pt.value)));
    let minV = Math.min(...allVals);
    let maxV = Math.max(...allVals);
    const span = maxV - minV || 1;
    minV -= span * 0.04;
    maxV += span * 0.04;

    const n = bt.strategies[0].equity_curve.length;
    const xOf = (i) => pad.l + (i / Math.max(1, n - 1)) * cw;
    const yOf = (v) => pad.t + ((maxV - v) / (maxV - minV)) * ch;

    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = "#e2e8f0";
    ctx.fillStyle = "#64748b";
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.textAlign = "right";
    for (let g = 0; g <= 4; g++) {
      const v = minV + ((maxV - minV) * g) / 4;
      const y = yOf(v);
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      ctx.fillText(Math.round(v).toLocaleString("en-US"), pad.l - 6, y + 4);
    }

    const curve0 = bt.strategies[0].equity_curve;
    for (let k = 0; k < 5; k++) {
      const idx = Math.floor((k * (n - 1)) / 4);
      ctx.textAlign = k === 0 ? "left" : k === 4 ? "right" : "center";
      ctx.fillText(curve0[idx].date.slice(2), xOf(idx), h - 8);
    }

    bt.strategies.forEach((s) => {
      ctx.beginPath();
      s.equity_curve.forEach((pt, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(pt.value)) : ctx.lineTo(xOf(i), yOf(pt.value))));
      ctx.strokeStyle = colors[s.key] || "#0f172a";
      ctx.lineWidth = s.key === "pre_nav" ? 2.4 : 1.7;
      ctx.stroke();
    });

    // Legend top-left
    let lx = pad.l + 10;
    bt.strategies.forEach((s) => {
      ctx.fillStyle = colors[s.key] || "#0f172a";
      ctx.fillRect(lx, pad.t + 4, 12, 3);
      ctx.fillStyle = "#334155";
      ctx.textAlign = "left";
      ctx.font = "11.5px 'IBM Plex Sans Thai', sans-serif";
      const lbl = s.key === "pre_nav" ? "Pre-NAV" : s.key === "delayed_official" ? "Delayed T+lag" : s.key === "dca" ? "DCA" : "Buy & Hold";
      ctx.fillText(lbl, lx + 16, pad.t + 9);
      lx += ctx.measureText(lbl).width + 32;
    });
  }

  function drawScatterChart() {
    const acc = state.analysis?.accuracy;
    if (!acc || !acc.scatter_points?.length) return;
    const canvas = $("scatterChart");
    const { ctx, w, h } = setupCanvas(canvas);
    const pad = { l: 48, r: 18, t: 18, b: 34 };
    const cw = w - pad.l - pad.r;
    const ch = h - pad.t - pad.b;

    const pts = acc.scatter_points;
    const absMax = Math.max(
      2.5,
      ...pts.map((p) => Math.max(Math.abs(p.actual_ret_pct), Math.abs(p.pred_ret_pct)))
    );
    const lim = Math.ceil(absMax * 1.1);
    const xOf = (v) => pad.l + ((v + lim) / (2 * lim)) * cw;
    const yOf = (v) => pad.t + ((lim - v) / (2 * lim)) * ch;

    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    // Zero axes
    ctx.beginPath();
    ctx.moveTo(pad.l, yOf(0));
    ctx.lineTo(w - pad.r, yOf(0));
    ctx.moveTo(xOf(0), pad.t);
    ctx.lineTo(xOf(0), pad.t + ch);
    ctx.stroke();

    // y = x ideal line
    ctx.beginPath();
    ctx.setLineDash([4, 4]);
    ctx.moveTo(xOf(-lim), yOf(-lim));
    ctx.lineTo(xOf(lim), yOf(lim));
    ctx.strokeStyle = "#94a3b8";
    ctx.stroke();
    ctx.setLineDash([]);

    // Points
    ctx.fillStyle = "rgba(29, 78, 216, 0.65)";
    pts.forEach((p) => {
      ctx.beginPath();
      ctx.arc(xOf(p.actual_ret_pct), yOf(p.pred_ret_pct), 3.3, 0, Math.PI * 2);
      ctx.fill();
    });

    ctx.fillStyle = "#64748b";
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.textAlign = "center";
    ctx.fillText(`Actual Return % (±${lim}%)`, pad.l + cw / 2, h - 8);
  }

  // Event bindings
  function initEvents() {
    $("rangeSeg").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-range]");
      if (!btn) return;
      const nextRange = btn.dataset.range;
      const prevFetched = state.fetchedRange || "1Y";
      state.range = nextRange;
      state.hoverIdx = -1;
      $("mainTooltip").style.display = "none";
      document.querySelectorAll("#rangeSeg .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if (!state.analysis || (nextRange === "3Y" && prevFetched !== "3Y")) {
        selectFund(state.currentCode);
      } else {
        drawMainChart();
      }
    });

    ["chkEma20", "chkEma50", "chkEma200", "chkBb", "chkZones"].forEach((id) => {
      $(id).addEventListener("change", drawMainChart);
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${btn.dataset.tab}`));
        if (btn.dataset.tab === "backtest") drawBacktestChart();
        if (btn.dataset.tab === "accuracy") drawScatterChart();
      });
    });

    document.querySelectorAll("th.sortable").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.dataset.sort;
        if (state.sortCol === col) state.sortAsc = !state.sortAsc;
        else {
          state.sortCol = col;
          state.sortAsc = false;
        }
        renderHoldingsTable();
      });
    });

    ["simUs", "simAsia", "simEu", "simFx"].forEach((id) => {
      $(id).addEventListener("input", () => {
        updateSimulatorLabels();
        clearTimeout(simTimer);
        simTimer = setTimeout(runSimulation, 90);
      });
    });

    document.querySelectorAll(".sim-preset").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("simUs").value = btn.dataset.us;
        $("simAsia").value = btn.dataset.asia;
        $("simEu").value = btn.dataset.eu;
        $("simFx").value = btn.dataset.fx;
        updateSimulatorLabels();
        runSimulation();
      });
    });

    $("btnRunBacktest").addEventListener("click", loadBacktest);
    $("btnRefresh").addEventListener("click", () => selectFund(state.currentCode, true));

    // Modal
    $("btnAddFund").addEventListener("click", () => $("customModal").classList.add("open"));
    $("btnCloseModal").addEventListener("click", () => $("customModal").classList.remove("open"));
    $("btnSearchFund").addEventListener("click", async () => {
      const q = $("searchFundInput").value.trim();
      const res = await apiJson(`/api/search-funds?q=${encodeURIComponent(q)}`);
      $("searchResults").innerHTML = (res.results || [])
        .map(
          (r) => `<div class="search-item" data-code="${r.short_code}" data-id="${r.fund_id}">
            <strong class="mono">${r.short_code}</strong> (${r.fund_id}) — ${r.name_th || ""}
          </div>`
        )
        .join("");
    });
    $("searchResults").addEventListener("click", (e) => {
      const item = e.target.closest(".search-item");
      if (!item) return;
      $("custCode").value = item.dataset.code;
      $("custFundId").value = item.dataset.id;
    });
    $("btnSaveCustom").addEventListener("click", async () => {
      const code = $("custCode").value.trim();
      const fid = $("custFundId").value.trim();
      const master = $("custMaster").value.trim();
      if (!code || !fid || !master) {
        $("custMsg").textContent = "กรุณาระบุ Short Code, Fund ID และ Master Yahoo Ticker ให้ครบ";
        return;
      }
      $("custMsg").textContent = "กำลังบันทึก...";
      try {
        await apiJson("/api/funds/custom", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            short_code: code,
            fund_id: fid,
            master_yahoo: master,
            valuation_style: $("custStyle").value,
          }),
        });
        $("customModal").classList.remove("open");
        await loadFunds();
        await selectFund(code.toUpperCase());
      } catch (err) {
        $("custMsg").textContent = `ไม่สำเร็จ: ${err.message}`;
      }
    });

    bindMainChartEvents();
    window.addEventListener("resize", () => {
      drawMainChart();
      drawBacktestChart();
      drawScatterChart();
    });
  }

  (async function boot() {
    initEvents();
    await loadFunds();
    await selectFund("B-INNOTECH");
  })();
})();
