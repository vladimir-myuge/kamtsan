/* Kamtsan beer map. Data: window.BEER_DATA from data/beer.js (python -m kamtsan.export_web). */
(function () {
  const D = window.BEER_DATA;
  const $ = (id) => document.getElementById(id);
  const PILL_ZOOM = 12;          // below this zoom ordinary stores are dots, not price pills
  const LIST_SIZE = 15;
  const CHAIN_NAMES = { SHUFERSAL: "Shufersal", DOR_ALON: "Dor Alon", SUPER_YUDA: "Super Yuda", TIV_TAAM: "Tiv Taam", VICTORY_NEW_SOURCE: "Victory",
    RAMI_LEVY: "Rami Levy", OSHER_AD: "Osher Ad", KESHET: "Keshet Teamim", YOHANANOF: "Yochananof",
    HAZI_HINAM: "Hazi Hinam", MAHSANI_ASHUK_NEW_SOURCE: "Mahsanei HaShuk", ZOL_VEBEGADOL: "Zol VeBegadol" };

  // brands: [] = any beer (D.offers.all); otherwise per store the cheapest offer among the chosen brands
  const state = { brands: [], promos: true, userLoc: null };

  // ---------- helpers ----------
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const money = (v) => (v == null ? "—" : "₪" + Number(v).toFixed(2));
  const chainLabel = (st) => (st.sub && st.sub !== "1" && !/^\d+$/.test(st.sub) ? st.sub : CHAIN_NAMES[st.chain] || st.chain);
  const value = (o) => (state.promos ? o.ppl : o.shelf_ppl);
  const hasDeal = (o) => state.promos && o.promo && o.best < o.shelf;

  // Stores geocoded only to the city centre share one point: spread them on a small
  // deterministic circle so they don't hide each other.
  const coords = D.stores.map((st, i) => {
    if (st.precise) return [st.lat, st.lon];
    const a = (i * 2.399963) % (2 * Math.PI);
    const r = 0.0025 + 0.0012 * (i % 5);
    return [st.lat + r * Math.sin(a), st.lon + r * Math.cos(a) * 1.2];
  });

  // green -> amber -> red by rank within the visible set
  function colorFor(rank01) {
    const stops = [[0, [22, 150, 80]], [0.5, [230, 160, 20]], [1, [205, 50, 45]]];
    let i = 0;
    while (i < stops.length - 2 && rank01 > stops[i + 1][0]) i++;
    const [t0, c0] = stops[i], [t1, c1] = stops[i + 1];
    const t = Math.min(1, Math.max(0, (rank01 - t0) / (t1 - t0)));
    const c = c0.map((v, k) => Math.round(v + (c1[k] - v) * t));
    return `rgb(${c[0]},${c[1]},${c[2]})`;
  }

  // ---------- map ----------
  const map = L.map("map", { zoomControl: true, preferCanvas: false });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19, className: "tiles-muted",
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  const layer = L.layerGroup().addTo(map);
  const markerByStore = new Map();

  function popupHtml(o) {
    const st = D.stores[o.s];
    const deal = hasDeal(o)
      ? `<div class="deal">Deal: <span class="he">${esc(o.promo)}</span><br>
         ${money(o.best)} per pack${o.promo_qty > 1 ? ` when buying ${o.promo_qty}+` : ""}${o.promo_until ? `, until ${o.promo_until}` : ""}</div>`
      : "";
    const club = o.club && o.club < (state.promos ? o.best : o.shelf)
      ? `<div class="club">Club price ${money(o.club)}: <span class="he">${esc(o.club_desc)}</span></div>` : "";
    const approx = st.precise ? "" : `<div class="approx">Exact address not found; the pin is approximate (town centre).</div>`;
    return `<div class="popup">
      <div class="t">${esc(chainLabel(st))} · <span class="he">${esc(st.name)}</span></div>
      <div class="a he">${esc(st.address || "")}${st.city ? ", " + esc(st.city) : ""}</div>
      <div class="pr">${money(value(o))} <small>/ liter</small></div>
      <div class="row he">${esc(o.product)}</div>
      <div class="row">${o.vol ? o.vol + " L" : ""} · shelf price ${money(o.shelf)}</div>
      ${deal}${club}${approx}
    </div>`;
  }

  function render() {
    layer.clearLayers();
    markerByStore.clear();
    const offers = currentOffers();
    const bounds = map.getBounds().pad(0.05);
    // cheapest first; among equal prices the store nearest the map centre comes first
    const centre = map.getCenter();
    const dist = (o) => centre.distanceTo(coords[o.s]);
    const visible = offers.filter((o) => bounds.contains(coords[o.s]) && value(o) != null)
                          .sort((a, b) => value(a) - value(b) || dist(a) - dist(b));
    const n = visible.length;
    const zoom = map.getZoom();
    const minVal = n ? value(visible[0]) : null;   // every store at this price gets a gold star

    // draw most expensive first so the cheap ones end up on top
    for (let i = n - 1; i >= 0; i--) {
      const o = visible[i];
      const st = D.stores[o.s];
      const rank01 = n > 1 ? i / (n - 1) : 0;
      const isTop = value(o) === minVal;
      const color = colorFor(rank01);
      let m;
      if (isTop || zoom >= PILL_ZOOM) {
        const cls = "pin" + (isTop ? " top" : "") + (st.precise ? "" : " approx");
        const label = (isTop ? "★ " : "") + money(value(o));
        m = L.marker(coords[o.s], {
          icon: L.divIcon({ className: "pin-wrap", html: `<span class="${cls}" style="background:${color};border-top-color:${isTop ? "" : color}">${label}</span>`, iconSize: [0, 0] }),
          zIndexOffset: isTop ? 10000 : Math.round((1 - rank01) * 1000),
          riseOnHover: true,
        });
      } else {
        m = L.circleMarker(coords[o.s], {
          radius: 6, weight: 1.5, color: "#fff", fillColor: color, fillOpacity: 0.95,
          dashArray: st.precise ? null : "2 2",
        });
      }
      m.bindPopup(() => popupHtml(o), { maxWidth: 300 });
      m.bindTooltip(`${money(value(o))}/L · ${esc(chainLabel(st))} ${esc(st.name)}`, { direction: "top", offset: [0, -12] });
      m.addTo(layer);
      markerByStore.set(o.s, m);
    }
    renderPanel(visible);
  }

  function currentOffers() {
    if (!state.brands.length) return D.offers.all || [];
    const best = new Map();
    for (const b of state.brands) {
      for (const o of D.offers[b] || []) {
        const cur = best.get(o.s);
        if (value(o) != null && (!cur || value(o) < value(cur))) best.set(o.s, o);
      }
    }
    return [...best.values()];
  }

  const tiesOf = (visible) => visible.filter((x) => value(x) === value(visible[0])).length - 1;

  function focus(o) {
    const m = markerByStore.get(o.s);
    map.flyTo(coords[o.s], Math.max(map.getZoom(), 14), { duration: 0.6 });
    map.once("moveend", () => { const mm = markerByStore.get(o.s) || m; if (mm) mm.openPopup(); });
  }

  function renderPanel(visible) {
    const best = $("best");
    $("count").textContent = visible.length ? `(${visible.length})` : "";
    if (!visible.length) {
      best.className = "best empty";
      best.innerHTML = "No stores with the chosen beer in this part of the map. Zoom out.";
      best.onclick = null;
      $("list").innerHTML = "";
      return;
    }
    const o = visible[0], st = D.stores[o.s];
    best.className = "best";
    best.innerHTML = `
      <div class="label">★ Cheapest on the map</div>
      <div class="ppl">${money(value(o))} <small>/ liter</small></div>
      <div class="where">${esc(chainLabel(st))} · <span class="he">${esc(st.name)}</span></div>
      <div class="what"><span class="he">${esc(o.product)}</span> · ${money(state.promos ? o.best : o.shelf)} per pack${o.vol ? " · " + o.vol + " L" : ""}</div>
      ${hasDeal(o) ? `<div class="deal">deal price${o.promo_qty > 1 ? `, buy ${o.promo_qty}+` : ""}</div>` : ""}
      ${tiesOf(visible) > 0 ? `<div class="deal">★ ${tiesOf(visible) + 1} stores on the map share this price</div>` : ""}`;
    best.onclick = () => focus(o);

    $("list").innerHTML = "";
    visible.slice(0, LIST_SIZE).forEach((x) => {
      const s = D.stores[x.s];
      const li = document.createElement("li");
      li.innerHTML = `<span class="p">${money(value(x))}</span>
        <span class="n">${esc(chainLabel(s))} · <span class="he">${esc(s.name)}</span></span>
        <span class="s"><span class="he">${esc(x.product)}</span>${hasDeal(x) ? " · deal" : ""}${s.city ? " · " + esc(s.city) : ""}</span>`;
      li.onclick = () => focus(x);
      $("list").appendChild(li);
    });
  }

  // ---------- controls ----------
  // beer filter: "Any beer" + one checkbox per brand; several brands can be ticked
  const menu = $("brand-menu"), btn = $("brand-btn");
  const brandName = (id) => { const b = D.brands.find((x) => x.brand_id === id); return b ? b.name_en : id; };
  D.brands.forEach((b) => {
    const row = document.createElement("label");
    row.className = "opt" + (b.brand_id === "all" ? " any" : "");
    row.innerHTML = `<input type="checkbox" value="${esc(b.brand_id)}">
      <span>${b.brand_id === "all" ? "Any beer (cheapest)" : `${esc(b.name_en)} <span class="he muted">${esc(b.name_he)}</span>`}</span>`;
    menu.appendChild(row);
  });
  const boxes = [...menu.querySelectorAll("input")];
  function syncFilterUi() {
    boxes.forEach((x) => { x.checked = x.value === "all" ? !state.brands.length : state.brands.includes(x.value); });
    btn.textContent = (state.brands.length ? state.brands.map(brandName).join(", ") : "Any beer") + " ▾";
  }
  menu.addEventListener("change", (e) => {
    const v = e.target.value;
    if (v === "all") state.brands = [];
    else state.brands = boxes.filter((x) => x.value !== "all" && x.checked).map((x) => x.value);
    syncFilterUi(); render(); writeHash();
  });
  btn.onclick = (e) => { e.stopPropagation(); menu.hidden = !menu.hidden; };
  menu.onclick = (e) => e.stopPropagation();
  document.addEventListener("click", () => { menu.hidden = true; });
  $("promos").onchange = (e) => { state.promos = e.target.checked; render(); };
  $("locate").onclick = () => {
    if (!navigator.geolocation) return alert("Your browser does not provide location");
    navigator.geolocation.getCurrentPosition(
      (p) => {
        const ll = [p.coords.latitude, p.coords.longitude];
        if (state.userLoc) state.userLoc.remove();
        state.userLoc = L.circleMarker(ll, { radius: 7, color: "#fff", weight: 2, fillColor: "#2a6df4", fillOpacity: 1 }).addTo(map);
        map.setView(ll, 14);
      },
      () => alert("Could not get your location"),
      { enableHighAccuracy: true, timeout: 10000 }
    );
  };
  $("snapshot").textContent = D.snapshot ? `snapshot of ${D.snapshot}` : "";
  $("chains").textContent = [...new Set(D.stores.map((s) => CHAIN_NAMES[s.chain] || s.chain))].join(", ");

  // ---------- shareable state in the URL: #b=goldstar,maccabi&p=1&z=14&ll=32.08,34.78 ----------
  function writeHash() {
    const c = map.getCenter();
    const h = `b=${state.brands.join(",") || "all"}&p=${state.promos ? 1 : 0}&z=${map.getZoom()}&ll=${c.lat.toFixed(4)},${c.lng.toFixed(4)}`;
    history.replaceState(null, "", "#" + h);
  }
  function readHash() {
    const h = new URLSearchParams(location.hash.slice(1));
    state.brands = (h.get("b") || "").split(",").filter((b) => b && b !== "all" && D.offers[b]);
    if (h.get("p") === "0") state.promos = false;
    syncFilterUi();
    $("promos").checked = state.promos;
    const ll = (h.get("ll") || "").split(",").map(Number);
    return ll.length === 2 && ll.every(Number.isFinite) ? { ll, z: Number(h.get("z")) || 13 } : null;
  }

  map.on("moveend", () => { render(); writeHash(); });
  $("promos").addEventListener("change", writeHash);
  const view = readHash();
  const all = L.latLngBounds(coords);
  if (view) map.setView(view.ll, view.z);
  else if (all.isValid()) map.fitBounds(all, { padding: [30, 30] });
  else map.setView([32.08, 34.78], 12);
})();
