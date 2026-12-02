(() => {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";

  const KIND_DEFS = {
    residential: { label: "Residential homes", short: "Homes", color: "#e3b82a", icon: "ic-home" },
    business: { label: "Offices", short: "Offices", color: "#f4f5f7", icon: "ic-office" },
    transit: { label: "Transit", short: "Transit", color: "#c9cdd6", icon: "ic-transit" },
    leisure: { label: "Parks & leisure", short: "Parks", color: "#24ae66", icon: "ic-leisure" },
  };

  const KIND_LETTER = { residential: "R", business: "O", transit: "T", leisure: "P" };

  const KIND_ALIASES = {
    res: "residential",
    biz: "business",
    hub: "transit",
    mall: "business",
    uni: "transit",
    park: "leisure",
    night: "leisure",
  };


  const TRUCK_COLORS = [
    "#ffffff", "#5ee29b", "#24ae66", "#e3b82a", "#f2d06b",
    "#9be7be", "#178a4c", "#a8861a", "#d7d9e0", "#2fc97a",
  ];

  const $ = (selector) => document.querySelector(selector);
  const stage = $("#mapStage");
  const svgRoot = $("#citySvg");
  const tooltip = $("#tooltip");
  const toast = $("#toast");

  const view = { baseK: 1, baseTx: 0, baseTy: 0, zoom: 1, panX: 0, panY: 0 };
  const runtime = { time: 0, playing: false, raf: 0, last: 0, speed: 1 };
  const hiddenKinds = new Set();
  const levelMeta = new Map();
  const optimize = { timer: 0, controller: null, request: 0 };

  let model = null;
  let drag = null;
  let toastTimer = 0;
  let lastSize = { w: 0, h: 0 };

  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  const num = (value, fallback = 0) => (Number.isFinite(Number(value)) ? Number(value) : fallback);

  function svgEl(tag, attrs = {}, parent = null) {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value !== null && value !== undefined) node.setAttribute(key, value);
    }
    if (parent) parent.appendChild(node);
    return node;
  }

  function htmlEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function toPointsString(points) {
    return points.map(([x, y]) => `${x.toFixed(4)},${y.toFixed(4)}`).join(" ");
  }

  function showToast(message, isError = false) {
    toast.textContent = message;
    toast.className = "toast" + (isError ? " error" : "");
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => { toast.hidden = true; }, 4600);
  }

  function normalizeKind(kind) {
    const key = String(kind || "").toLowerCase();
    if (KIND_DEFS[key]) return key;
    return KIND_ALIASES[key] || "business";
  }

  /* ------------------------------------------------------------------ */
  /* Data normalization                                                  */
  /* ------------------------------------------------------------------ */

  function normalizeCase(raw) {
    if (!raw || typeof raw !== "object") throw new Error("Empty scenario JSON");

    const period = raw.period || "morning";
    const rawNodes = Array.isArray(raw.nodes) ? raw.nodes : [];
    if (!rawNodes.length) throw new Error("The scenario has no nodes (nodes)");

    const hasCoords = rawNodes.every(
      (node) => Number.isFinite(Number(node.x ?? node.x_km)) && Number.isFinite(Number(node.y ?? node.y_km)),
    );

    const nodes = rawNodes.map((node, index) => ({
      id: String(node.id ?? `n${index}`),
      x: num(node.x ?? node.x_km, 0),
      y: num(node.y ?? node.y_km, 0),
    }));

    if (!hasCoords) {
      const cols = Math.max(1, Math.ceil(Math.sqrt(nodes.length)));
      nodes.forEach((node, index) => {
        node.x = (index % cols) * 0.65;
        node.y = Math.floor(index / cols) * 0.65;
      });
    }

    const nodeIds = new Set(nodes.map((node) => node.id));

    const edges = (raw.edges || []).map((edge, index) => {
      const from = String(edge.from ?? edge.source ?? "");
      const to = String(edge.to ?? edge.target ?? "");
      return {
        id: String(edge.id ?? `${from}_${to}_${index}`),
        from,
        to,
        km: num(edge.distance_km ?? edge.km, 1),
        minutes: num(edge.min ?? edge.travel_minutes?.[period] ?? edge.minutes, 1),
      };
    }).filter((edge) => edge.from && edge.to && edge.from !== edge.to && nodeIds.has(edge.from) && nodeIds.has(edge.to));

    const stations = (raw.stations || []).map((station, index) => ({
      id: String(station.id ?? `s${index}`),
      node: String(station.node_id ?? station.node ?? ""),
      kind: normalizeKind(station.kind),
      available: Math.max(0, Math.round(num(station.available ?? station.current, 0))),
      target: Math.max(0, Math.round(num(station.target, 0))),
      chargeNeeded: Math.max(0, Math.round(num(station.charge_needed, 0))),
      chargerSlots: Math.max(0, Math.round(num(station.charger_slots, 0))),
    })).filter((station) => nodeIds.has(station.node));

    if (!stations.length) throw new Error("The scenario has no parking hubs (stations)");

    const trucks = (raw.trucks || []).map((truck, index) => ({
      id: String(truck.id ?? `v${index}`),
      start: String(truck.start_node_id ?? truck.start ?? nodes[index % nodes.length].id),
      capacity: num(truck.capacity, 10),
      initialLoad: num(truck.initial_load, 0),
    }));

    const events = (raw.events || []).map((event, index) => ({
      id: index,
      at: num(event.at_minute ?? event.at, 0),
      edges: (event.edge_ids ?? event.edges ?? []).map(String),
    })).filter((event) => event.edges.length);

    return {
      id: String(raw.id ?? "custom"),
      difficulty: raw.difficulty || "",
      period,
      dayType: raw.day_type || "weekday",
      deadline: num(raw.deadline_minutes ?? raw.deadline, 180),
      nodes,
      edges,
      stations,
      trucks,
      events,
    };
  }

  function normalizeEval(raw) {
    if (!raw || typeof raw !== "object") return null;
    if (raw.evaluation && typeof raw.evaluation === "object") raw = raw.evaluation;
    if (!Array.isArray(raw.routes)) return null;

    const metrics = raw.metrics || raw;
    const routes = raw.routes.map((route) => ({
      truck_id: String(route.truck_id ?? ""),
      minutes: num(route.minutes, 0),
      distance_km: num(route.distance_km, 0),
      traversals: (route.traversals || []).map((traversal) => ({
        edge: String(traversal.edge ?? traversal.edge_id ?? ""),
        depart: num(traversal.depart ?? traversal.depart_minute, 0),
        arrive: num(traversal.arrive ?? traversal.arrive_minute, 0),
      })).filter((traversal) => traversal.edge),
      visits: (route.visits || []).map((visit) => ({
        station: String(visit.station ?? visit.station_id ?? ""),
        at: num(visit.at ?? visit.at_minute, 0),
        pickup: num(visit.pickup, 0),
        drop: num(visit.drop, 0),
      })).filter((visit) => visit.station),
    }));

    return {
      metrics: {
        makespan: num(metrics.makespan_minutes ?? metrics.makespan, 0),
        distance: num(metrics.distance_km ?? metrics.distance, 0),
        vehicleMinutes: num(metrics.vehicle_minutes ?? metrics.vehicleMinutes, 0),
        complete: Boolean(metrics.complete),
        unmetTarget: num(metrics.unmet_target ?? metrics.unmetTarget, 0),
        coverage: num(metrics.target_coverage ?? metrics.coverage, metrics.complete ? 1 : 0),
        reroutes: num(metrics.reroute_count ?? metrics.reroutes, 0),
      },
      routes,
      hasTimings: routes.some((route) => route.traversals.length > 0),
    };
  }

  /* ------------------------------------------------------------------ */
  /* Model                                                               */
  /* ------------------------------------------------------------------ */

  function buildModel(data, evaluation) {
    const nodes = new Map(data.nodes.map((node) => [node.id, node]));
    const edges = new Map(data.edges.map((edge) => [edge.id, edge]));

    const stations = data.stations.map((station, index) => {
      const node = nodes.get(station.node);
      return {
        ...station,
        index,
        x: node ? node.x : 0,
        y: node ? node.y : 0,
        def: KIND_DEFS[station.kind],
        visits: [],
        stock: station.available,
        rowEl: null,
        els: null,
      };
    });
    const stationById = new Map(stations.map((station) => [station.id, station]));

    const evalByTruck = new Map();
    if (evaluation) {
      for (const route of evaluation.routes) evalByTruck.set(route.truck_id, route);
    }

    const routes = data.trucks.map((truck, index) => {
      const route = evalByTruck.get(truck.id);
      return {
        truck,
        truckId: truck.id,
        color: TRUCK_COLORS[index % TRUCK_COLORS.length],
        traversals: (route ? route.traversals : []).slice().sort((a, b) => a.depart - b.depart),
        visits: (route ? route.visits : []).slice().sort((a, b) => a.at - b.at),
        minutes: route ? route.minutes : 0,
        distance: route ? route.distance_km : 0,
        plannedEl: null,
        traveledEl: null,
        glowEl: null,
        truckEl: null,
      };
    });

    for (const route of routes) {
      for (const visit of route.visits) {
        const station = stationById.get(visit.station);
        if (station) station.visits.push(visit);
      }
    }
    for (const station of stations) station.visits.sort((a, b) => a.at - b.at);

    const maxTime = evaluation && evaluation.metrics.makespan > 0
      ? evaluation.metrics.makespan
      : Math.max(1, data.deadline);

    const kindCounts = {};
    for (const station of stations) {
      kindCounts[station.kind] = (kindCounts[station.kind] || 0) + 1;
    }

    const sortedStations = stations.slice().sort((a, b) => {
      const delta = (a.available - a.target) - (b.available - b.target);
      if (delta !== 0) return delta;
      return a.id.localeCompare(b.id);
    });

    return {
      caseData: data,
      evaluation,
      nodes,
      edges,
      stations,
      stationById,
      sortedStations,
      trucks: data.trucks,
      routes,
      events: data.events,
      kindCounts,
      maxTime,
      hasTimings: Boolean(evaluation && evaluation.hasTimings),
      viewport: null,
      layers: null,
      roads: [],
      edgeToRoad: new Map(),
      closedKey: null,
      selectedId: null,
      totalVisits: routes.reduce((sum, route) => sum + route.visits.length, 0),
    };
  }

  /* ------------------------------------------------------------------ */
  /* Map rendering                                                       */
  /* ------------------------------------------------------------------ */

  function addSymbol(defs, id, content) {
    const symbol = svgEl("symbol", { id, viewBox: "0 0 24 24" }, defs);
    symbol.innerHTML = content;
  }

  const ICONS = {
    "ic-home": '<path d="M12 2.4 2.6 10.5V21.6h18.8V10.5Z" fill="currentColor"/><rect x="9.4" y="14.3" width="5.2" height="7.3" fill="#191a20"/>',
    "ic-office": '<path d="M5 2.4h14v19.2H5z" fill="currentColor"/><rect x="8" y="6" width="3" height="2.4" fill="#191a20"/><rect x="13" y="6" width="3" height="2.4" fill="#191a20"/><rect x="8" y="10.4" width="3" height="2.4" fill="#191a20"/><rect x="13" y="10.4" width="3" height="2.4" fill="#191a20"/><rect x="8" y="14.8" width="3" height="2.4" fill="#191a20"/><rect x="13" y="14.8" width="3" height="2.4" fill="#191a20"/>',
    "ic-transit": '<path d="M5 3h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-1v2.6h-3.2V17H9.2v2.6H6V17H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z" fill="currentColor"/><rect x="5.8" y="6" width="4.6" height="4" rx="0.6" fill="#191a20"/><rect x="13.6" y="6" width="4.6" height="4" rx="0.6" fill="#191a20"/><circle cx="7.6" cy="12.7" r="1.1" fill="#191a20"/><circle cx="16.4" cy="12.7" r="1.1" fill="#191a20"/>',
    "ic-leisure": '<path d="M12 2 6.2 10h3.1L4.5 16.8h5.3V21.6h4.4v-4.8h5.3L14.7 10h3.1Z" fill="currentColor"/>',
    "ic-van": '<path d="M3 7h10v8H3zM13 9h4l3 3v3h-7z" fill="currentColor"/><circle cx="7" cy="17.4" r="1.7" fill="currentColor"/><circle cx="16.5" cy="17.4" r="1.7" fill="currentColor"/>',
    "ic-scooter": '<path d="M5 17h8.4a2 2 0 0 0 1.9-1.4L17 10"/><path d="M14 7h2l1 2"/><circle cx="7" cy="17" r="2.4"/><circle cx="16.6" cy="17" r="2.4"/><path d="M9.5 17h4.6"/>',
  };

  function buildMap() {
    svgRoot.innerHTML = "";
    const defs = svgEl("defs", {}, svgRoot);
    for (const [id, content] of Object.entries(ICONS)) addSymbol(defs, id, content);

    const viewport = svgEl("g", { id: "viewport" }, svgRoot);
    model.viewport = viewport;

    const layers = {};
    for (const name of ["blocks", "roadCasing", "roads", "roadCenters", "nodes", "streetLabels", "routesPlanned", "routesTraveled", "closures", "stations", "trucks"]) {
      layers[name] = svgEl("g", { class: "layer layer-" + name }, viewport);
    }
    model.layers = layers;
    model.grid = computeGrid();

    drawBlocks(layers.blocks);
    drawRoads(layers);
    drawNodes(layers.nodes);
    drawStreetLabels(layers.streetLabels);
    drawRoutes(layers);
    drawStations(layers.stations);
    drawTrucks(layers.trucks);
  }

  function mainIndexSet(length) {
    const result = new Set();
    if (length <= 0) return result;
    result.add(0);
    result.add(length - 1);
    if (length >= 5) result.add(Math.floor((length - 1) / 2));
    else if (length >= 3) result.add(Math.floor(length / 2));
    return result;
  }

  function computeGrid() {
    const xs = [...new Set([...model.nodes.values()].map((node) => Number(node.x.toFixed(3))))].sort((a, b) => a - b);
    const ys = [...new Set([...model.nodes.values()].map((node) => Number(node.y.toFixed(3))))].sort((a, b) => a - b);
    return {
      xs,
      ys,
      mainCols: new Set([...mainIndexSet(xs.length)].map((index) => xs[index])),
      mainRows: new Set([...mainIndexSet(ys.length)].map((index) => ys[index])),
    };
  }

  function drawBlocks(layer) {
    const { xs: uniqueX, ys: uniqueY } = model.grid;
    if (uniqueX.length < 2 || uniqueY.length < 2 || uniqueX.length > 14 || uniqueY.length > 14) return;

    for (let i = 0; i < uniqueX.length - 1; i += 1) {
      for (let j = 0; j < uniqueY.length - 1; j += 1) {
        const x0 = uniqueX[i];
        const x1 = uniqueX[i + 1];
        const y0 = uniqueY[j];
        const y1 = uniqueY[j + 1];
        const dx = x1 - x0;
        const dy = y1 - y0;
        if (dx <= 0.05 || dy <= 0.05) continue;

        const inset = Math.min(dx, dy) * 0.15;
        const blockX = x0 + inset;
        const blockY = y0 + inset;
        const blockW = dx - inset * 2;
        const blockH = dy - inset * 2;

        svgEl("rect", {
          class: "block",
          x: blockX,
          y: blockY,
          width: blockW,
          height: blockH,
          rx: Math.min(dx, dy) * 0.05,
        }, layer);

        const inside = model.stations.filter(
          (station) => station.x >= x0 - 1e-6 && station.x <= x1 + 1e-6 && station.y >= y0 - 1e-6 && station.y <= y1 + 1e-6,
        );

        let dominant = null;
        if (inside.length) {
          const counts = {};
          for (const station of inside) counts[station.kind] = (counts[station.kind] || 0) + 1;
          dominant = Object.entries(counts).sort((a, b) => b[1] - a[1])[0][0];
        }

        if (dominant === "leisure") {
          svgEl("rect", {
            class: "park",
            x: blockX,
            y: blockY,
            width: blockW,
            height: blockH,
            rx: Math.min(dx, dy) * 0.08,
          }, layer);

          const treeSize = Math.min(dx, dy) * 0.36;
          const slots = [
            [0.22, 0.56],
            [0.65, 0.54],
            [0.44, 0.8],
          ];
          for (let k = 0; k < slots.length; k += 1) {
            addFir(
              layer,
              blockX + blockW * slots[k][0],
              blockY + blockH * slots[k][1],
              treeSize * (0.9 + hash2(i, j, k + 13) * 0.18),
            );
          }
          continue;
        }

        if (dominant === "residential") {
          const houseW = blockW * 0.34;
          const houseH = blockH * 0.3;
          const slots = [
            [0.08, 0.14],
            [0.56, 0.48],
          ];
          for (let k = 0; k < slots.length; k += 1) {
            addHouse(
              layer,
              blockX + blockW * slots[k][0],
              blockY + blockH * slots[k][1],
              houseW * (0.92 + hash2(i, j, k + 21) * 0.16),
              houseH * (0.92 + hash2(i, j, k + 31) * 0.16),
            );
          }
          continue;
        }

        if (dominant === "business") {
          addOffice(layer, blockX + blockW * 0.08, blockY + blockH * 0.12, blockW * 0.4, blockH * 0.46);
          addOffice(layer, blockX + blockW * 0.56, blockY + blockH * 0.42, blockW * 0.36, blockH * 0.46);
          continue;
        }

        if (dominant === "transit") {
          svgEl("rect", {
            class: "plaza",
            x: blockX,
            y: blockY,
            width: blockW,
            height: blockH,
            rx: Math.min(dx, dy) * 0.05,
          }, layer);
          addOffice(layer, blockX + blockW * 0.22, blockY + blockH * 0.24, blockW * 0.56, blockH * 0.5);
          continue;
        }

        addOffice(layer, blockX + blockW * 0.1, blockY + blockH * 0.18, blockW * 0.34, blockH * 0.42);
        addOffice(layer, blockX + blockW * 0.58, blockY + blockH * 0.48, blockW * 0.3, blockH * 0.36);
      }
    }
  }

  function addHouse(layer, x, y, w, h) {
    const roofH = h * 0.45;
    svgEl("rect", {
      class: "house",
      x,
      y: y + roofH,
      width: w,
      height: h - roofH,
      rx: 0.012,
    }, layer);
    svgEl("path", {
      class: "house-roof",
      d: `M${x - 0.02} ${y + roofH} L${x + w / 2} ${y} L${x + w + 0.02} ${y + roofH} Z`,
    }, layer);
    svgEl("rect", {
      class: "house-door",
      x: x + w * 0.42,
      y: y + h * 0.68,
      width: w * 0.16,
      height: h * 0.32,
    }, layer);
  }

  function addFir(layer, x, y, size) {
    const half = size * 0.34;
    const tiers = [
      { top: y - size, bottom: y - size * 0.58, half: half * 0.6 },
      { top: y - size * 0.78, bottom: y - size * 0.3, half: half * 0.82 },
      { top: y - size * 0.55, bottom: y, half },
    ];
    for (const tier of tiers) {
      svgEl("path", {
        class: "fir",
        d: `M${x} ${tier.top} L${x - tier.half} ${tier.bottom} L${x + tier.half} ${tier.bottom} Z`,
      }, layer);
    }
    svgEl("rect", {
      class: "fir-trunk",
      x: x - size * 0.035,
      y,
      width: size * 0.07,
      height: size * 0.14,
    }, layer);
  }

  function addOffice(layer, x, y, w, h) {
    svgEl("rect", { class: "office", x, y, width: w, height: h, rx: 0.012 }, layer);
    const cols = w > 0.2 ? 3 : 2;
    const rows = h > 0.2 ? 3 : 2;
    for (let row = 0; row < rows; row += 1) {
      for (let col = 0; col < cols; col += 1) {
        svgEl("rect", {
          class: "office-window",
          x: x + (w * (col + 0.27)) / cols,
          y: y + (h * (row + 0.3)) / rows,
          width: (w / cols) * 0.46,
          height: (h / rows) * 0.4,
        }, layer);
      }
    }
  }

  function hash2(i, j, salt) {
    let h = Math.imul(i + 1, 374761393) ^ Math.imul(j + 1, 668265263) ^ Math.imul(salt + 1, 2246822519);
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
  }

  function drawRoads(layers) {
    const roads = new Map();
    for (const edge of model.edges.values()) {
      const key = [edge.from, edge.to].sort().join("|");
      let road = roads.get(key);
      if (!road) {
        const a = model.nodes.get(edge.from);
        const b = model.nodes.get(edge.to);
        if (!a || !b) continue;
        road = { key, a, b, ids: [] };
        roads.set(key, road);
        model.roads.push(road);
      }
      road.ids.push(edge.id);
      model.edgeToRoad.set(edge.id, key);
    }

    for (const road of model.roads) {
      const horizontal = Math.abs(road.a.y - road.b.y) < 1e-6;
      const vertical = Math.abs(road.a.x - road.b.x) < 1e-6;
      const main = horizontal
        ? model.grid.mainRows.has(Number(road.a.y.toFixed(3)))
        : vertical && model.grid.mainCols.has(Number(road.a.x.toFixed(3)));
      road.main = Boolean(main);
      const suffix = main ? " main" : "";

      road.casing = svgEl("line", {
        class: "road-casing" + suffix,
        x1: road.a.x, y1: road.a.y, x2: road.b.x, y2: road.b.y,
      }, layers.roadCasing);
      road.roadEl = svgEl("line", {
        class: "road" + suffix,
        x1: road.a.x, y1: road.a.y, x2: road.b.x, y2: road.b.y,
      }, layers.roads);

      if (main) {
        svgEl("line", {
          class: "road-center",
          x1: road.a.x, y1: road.a.y, x2: road.b.x, y2: road.b.y,
        }, layers.roadCenters);
      }
    }
  }

  function drawNodes(layer) {
    for (const node of model.nodes.values()) {
      const x = Number(node.x.toFixed(3));
      const y = Number(node.y.toFixed(3));
      const main = model.grid.mainCols.has(x) || model.grid.mainRows.has(y);
      svgEl("circle", {
        class: "node-dot" + (main ? " main" : ""),
        cx: node.x,
        cy: node.y,
        r: main ? 0.024 : 0.018,
      }, layer);
    }
  }

  function drawStreetLabels(layer) {
    const { xs, ys } = model.grid;
    if (xs.length < 3 || ys.length < 3 || xs.length > 14 || ys.length > 14) return;

    const middleX = Math.floor(xs.length / 2);
    const middleY = Math.floor(ys.length / 2);
    const gapX = (xs[middleX - 1] + xs[middleX]) / 2;
    const gapY = (ys[middleY - 1] + ys[middleY]) / 2;
    if (!Number.isFinite(gapX) || !Number.isFinite(gapY)) return;

    for (const x of model.grid.mainCols) {
      const index = xs.indexOf(x) + 1;
      const group = svgEl("g", { class: "world-marker", "data-x": x, "data-y": gapY }, layer);
      const text = svgEl("text", { class: "street-label", transform: "rotate(-90)" }, group);
      text.textContent = `LINE ${index}`;
    }

    for (const y of model.grid.mainRows) {
      const index = ys.indexOf(y) + 1;
      const group = svgEl("g", { class: "world-marker", "data-x": gapX, "data-y": y }, layer);
      const text = svgEl("text", { class: "street-label" }, group);
      text.textContent = `DRIVE ${index}`;
    }
  }

  function drawRoutes(layers) {
    for (const route of model.routes) {
      const start = model.nodes.get(route.truck.start);
      const points = [];
      if (start) points.push([start.x, start.y]);
      for (const traversal of route.traversals) {
        const edge = model.edges.get(traversal.edge);
        if (!edge) continue;
        const target = model.nodes.get(edge.to);
        if (target) points.push([target.x, target.y]);
      }
      route.fullPoints = points;

      if (points.length < 2) continue;

      route.plannedEl = svgEl("polyline", {
        class: "route-planned",
        stroke: route.color,
        points: toPointsString(points),
      }, layers.routesPlanned);

      route.glowEl = svgEl("polyline", {
        class: "route-glow",
        stroke: route.color,
      }, layers.routesTraveled);

      route.traveledEl = svgEl("polyline", {
        class: "route-traveled",
        stroke: route.color,
      }, layers.routesTraveled);
    }
  }

  function drawStations(layer) {
    for (const station of model.stations) {
      const def = station.def;
      const group = svgEl("g", {
        class: "world-marker station",
        "data-x": station.x,
        "data-y": station.y,
      }, layer);
      group.dataset.id = station.id;

      const pulse = svgEl("circle", { class: "st-pulse", cx: 0, cy: -25, r: 30 }, group);
      pulse.style.display = "none";

      svgEl("rect", { class: "st-select", x: -33, y: -41, width: 66, height: 33, rx: 10 }, group);
      svgEl("line", { class: "st-stem", x1: 0, y1: -12, x2: 0, y2: 0 }, group);
      svgEl("circle", { class: "st-node", cx: 0, cy: 0, r: 2.5, fill: def.color }, group);

      const sign = svgEl("rect", {
        class: "st-sign",
        x: -30, y: -38, width: 60, height: 26, rx: 9,
        stroke: "#24ae66",
      }, group);

      svgEl("rect", {
        class: "st-type-bg",
        x: -26, y: -34, width: 14, height: 14, rx: 3,
        fill: def.color,
      }, group);

      const typeLetter = svgEl("text", {
        class: "st-type",
        x: -19,
        y: -27,
        fill: "#191a20",
      }, group);
      typeLetter.textContent = KIND_LETTER[station.kind] || "•";

      svgEl("use", {
        href: "#ic-scooter",
        x: -8, y: -31, width: 13, height: 13,
        class: "st-scooter",
      }, group);

      const countText = svgEl("text", { class: "st-count-text", x: 16, y: -25 }, group);

      station.els = { group, sign, countText, pulse };
      refreshStation(station, station.available);

      group.addEventListener("pointerenter", (event) => showTooltip(station, event));
      group.addEventListener("pointermove", moveTooltip);
      group.addEventListener("pointerleave", hideTooltip);
      group.addEventListener("pointerdown", (event) => event.stopPropagation());
      group.addEventListener("click", (event) => {
        event.stopPropagation();
        selectStation(station.id, false);
      });
    }
  }

  function drawTrucks(layer) {
    for (const route of model.routes) {
      const start = model.nodes.get(route.truck.start);
      const group = svgEl("g", {
        class: "world-marker truck",
        "data-x": start ? start.x : 0,
        "data-y": start ? start.y : 0,
      }, layer);

      svgEl("line", { class: "st-stem", x1: 0, y1: -9, x2: 0, y2: 0 }, group);
      svgEl("rect", {
        class: "tr-pill",
        x: -19, y: -28, width: 38, height: 18, rx: 9,
      }, group);
      svgEl("rect", {
        class: "tr-accent",
        x: -19, y: -28, width: 4, height: 18, rx: 2,
        fill: route.color,
      }, group);
      svgEl("use", {
        href: "#ic-van",
        x: -12, y: -23, width: 10, height: 10,
        class: "tr-icon",
      }, group);
      const label = svgEl("text", { class: "tr-label-text", x: 1, y: -19 }, group);
      label.textContent = route.truckId;

      route.truckEl = group;
    }
  }

  /* ------------------------------------------------------------------ */
  /* Markers                                                             */
  /* ------------------------------------------------------------------ */

  function refreshStation(station, stock) {
    if (!station.els) return;
    const { group, sign, countText, pulse } = station.els;
    const delta = stock - station.target;

    station.stock = stock;
    station.delta = delta;

    countText.textContent = String(stock);
    sign.setAttribute("stroke", delta < 0 ? "#e3b82a" : "#24ae66");
    group.classList.toggle("deficit", delta < 0);
    pulse.style.display = delta < 0 ? "" : "none";
  }

  function showTooltip(station, event) {
    tooltip.innerHTML = "";
    const head = htmlEl("div", "tt-kind");
    const dot = htmlEl("span", "dot");
    dot.style.background = station.def.color;
    head.append(dot, htmlEl("span", "", station.def.label));
    tooltip.appendChild(head);

    const rows = [
      ["Parking", station.id, ""],
      ["Now", String(station.stock), ""],
      ["Target", String(station.target), ""],
      ["Balance", formatDelta(station.delta), station.delta < 0 ? "neg" : station.delta > 0 ? "pos" : ""],
    ];
    for (const [label, value, cls] of rows) {
      const row = htmlEl("div", "tt-row");
      row.appendChild(htmlEl("span", "", label));
      row.appendChild(htmlEl("b", cls, value));
      tooltip.appendChild(row);
    }

    tooltip.hidden = false;
    moveTooltip(event);
  }

  function moveTooltip(event) {
    const rect = stage.getBoundingClientRect();
    const x = clamp(event.clientX - rect.left, 96, rect.width - 96);
    const y = clamp(event.clientY - rect.top, 120, rect.height - 12);
    tooltip.style.left = x + "px";
    tooltip.style.top = y + "px";
  }

  function hideTooltip() {
    tooltip.hidden = true;
  }

  function formatDelta(delta) {
    if (delta > 0) return "+" + delta;
    if (delta < 0) return "−" + Math.abs(delta);
    return "0";
  }

  function plural(n, one, many) {
    return Math.abs(n) === 1 ? one : many;
  }

  function selectStation(id, center) {
    if (!model) return;
    model.selectedId = id;
    for (const station of model.stations) {
      const active = station.id === id;
      if (station.els) station.els.group.classList.toggle("selected", active);
      if (station.rowEl) station.rowEl.classList.toggle("selected", active);
    }
    const station = model.stationById.get(id);
    if (!station) return;
    if (center) centerOn(station.x, station.y);
    if (station.rowEl) station.rowEl.scrollIntoView({ block: "nearest" });
  }

  function centerOn(x, y) {
    const rect = stage.getBoundingClientRect();
    const k = view.baseK * view.zoom;
    view.panX = rect.width / 2 - x * k - view.baseTx;
    view.panY = rect.height / 2 - y * k - view.baseTy;
    applyView();
  }

  /* ------------------------------------------------------------------ */
  /* View transform                                                      */
  /* ------------------------------------------------------------------ */

  function fitView() {
    if (!model || !model.viewport) return;
    const rect = stage.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 20) {
      requestAnimationFrame(fitView);
      return;
    }

    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const node of model.nodes.values()) {
      minX = Math.min(minX, node.x);
      maxX = Math.max(maxX, node.x);
      minY = Math.min(minY, node.y);
      maxY = Math.max(maxY, node.y);
    }
    if (!Number.isFinite(minX)) return;

    const pad = rect.width < 700 ? 0.5 : 0.32;
    const worldW = Math.max(0.5, maxX - minX) + pad * 2;
    const worldH = Math.max(0.5, maxY - minY) + pad * 2;
    const k = Math.min(rect.width / worldW, rect.height / worldH);

    view.baseK = k;
    view.baseTx = (rect.width - worldW * k) / 2 - (minX - pad) * k;
    view.baseTy = (rect.height - worldH * k) / 2 - (minY - pad) * k;
    view.zoom = 1;
    view.panX = 0;
    view.panY = 0;

    lastSize = { w: rect.width, h: rect.height };
    applyView();
  }

  function markerScale() {
    const compact = stage.clientWidth < 700;
    const k = view.baseK * view.zoom;
    return (compact ? 0.7 : 1) / k;
  }

  function applyView() {
    if (!model || !model.viewport) return;
    const k = view.baseK * view.zoom;
    model.viewport.setAttribute(
      "transform",
      `translate(${view.baseTx + view.panX} ${view.baseTy + view.panY}) scale(${k})`,
    );

    svgRoot.classList.toggle("compact", stage.clientWidth < 700);
    const scale = markerScale();

    for (const group of model.viewport.querySelectorAll(".world-marker")) {
      const x = Number(group.dataset.x) || 0;
      const y = Number(group.dataset.y) || 0;
      group.setAttribute("transform", `translate(${x} ${y}) scale(${scale})`);
    }
  }

  function zoomAt(factor, x, y) {
    if (!model) return;
    const oldK = view.baseK * view.zoom;
    const nextZoom = clamp(view.zoom * factor, 0.55, 8);
    const nextK = view.baseK * nextZoom;
    const worldX = (x - (view.baseTx + view.panX)) / oldK;
    const worldY = (y - (view.baseTy + view.panY)) / oldK;

    view.zoom = nextZoom;
    view.panX = x - worldX * nextK - view.baseTx;
    view.panY = y - worldY * nextK - view.baseTy;
    applyView();
  }

  /* ------------------------------------------------------------------ */
  /* Time and simulation                                                 */
  /* ------------------------------------------------------------------ */

  function setTime(value) {
    if (!model) return;
    runtime.time = clamp(value, 0, model.maxTime);
    updateTimeUI();
    updateStocks(runtime.time);
    updateRoutes(runtime.time);
    updateTrucks(runtime.time);
    updateClosures(runtime.time);
    updateProgress(runtime.time);
    for (const event of model.events) {
      if (!event.rowEl) continue;
      event.rowEl.classList.toggle("passed", event.at <= runtime.time + 1e-6);
      event.rowEl.classList.toggle("pending", event.at > runtime.time + 1e-6);
    }
  }

  function updateTimeUI() {
    const max = model ? model.maxTime : 0;
    $("#timeNow").textContent = runtime.time.toFixed(1) + " min";
    $("#timeTotal").textContent = "/ " + max.toFixed(1) + " min";
    const range = $("#timeRange");
    range.max = String(max || 1);
    range.value = String(runtime.time);
    range.style.setProperty("--fill", `${(max ? (runtime.time / max) * 100 : 0).toFixed(2)}%`);
  }

  function updateStocks(time) {
    for (const station of model.stations) {
      let stock = station.available;
      for (const visit of station.visits) {
        if (visit.at <= time + 1e-6) stock += visit.drop - visit.pickup;
        else break;
      }
      refreshStation(station, Math.max(0, stock));
      if (station.rowEl) {
        station.rowEl.stockEl.textContent = String(station.stock);
        station.rowEl.deltaEl.textContent = formatDelta(station.delta);
        station.rowEl.deltaEl.className = "s-delta" + (station.delta < 0 ? " neg" : station.delta > 0 ? " pos" : "");
      }
    }
  }

  function updateRoutes(time) {
    for (const route of model.routes) {
      if (!route.traveledEl) continue;
      const points = traveledPoints(route, time);
      route.traveledEl.setAttribute("points", toPointsString(points));
      route.glowEl.setAttribute("points", toPointsString(points));
    }
  }

  function traveledPoints(route, time) {
    const points = [];
    let started = false;
    for (const traversal of route.traversals) {
      const edge = model.edges.get(traversal.edge);
      if (!edge) continue;
      const a = model.nodes.get(edge.from);
      const b = model.nodes.get(edge.to);
      if (!a || !b) continue;

      if (!started) {
        points.push([a.x, a.y]);
        started = true;
      }
      if (traversal.depart >= time) break;
      if (traversal.arrive <= time) {
        points.push([b.x, b.y]);
      } else {
        const span = Math.max(1e-6, traversal.arrive - traversal.depart);
        const f = (time - traversal.depart) / span;
        points.push([a.x + (b.x - a.x) * f, a.y + (b.y - a.y) * f]);
        break;
      }
    }
    return points;
  }

  function updateTrucks(time) {
    const scale = markerScale();
    for (const route of model.routes) {
      if (!route.truckEl) continue;
      const position = truckPosition(route, time);
      route.truckEl.dataset.x = position.x;
      route.truckEl.dataset.y = position.y;
      route.truckEl.setAttribute("transform", `translate(${position.x} ${position.y}) scale(${scale})`);
    }
  }

  function truckPosition(route, time) {
    let last = null;
    for (const traversal of route.traversals) {
      const edge = model.edges.get(traversal.edge);
      if (!edge) continue;
      const a = model.nodes.get(edge.from);
      const b = model.nodes.get(edge.to);
      if (!a || !b) continue;
      last = b;
      if (time <= traversal.depart) return a;
      if (time < traversal.arrive) {
        const span = Math.max(1e-6, traversal.arrive - traversal.depart);
        const f = (time - traversal.depart) / span;
        return { x: a.x + (b.x - a.x) * f, y: a.y + (b.y - a.y) * f };
      }
    }
    if (last) return last;
    return model.nodes.get(route.truck.start) || { x: 0, y: 0 };
  }

  function updateClosures(time) {
    const closed = new Set();
    for (const event of model.events) {
      if (event.at > time + 1e-6) continue;
      for (const edgeId of event.edges) closed.add(edgeId);
    }
    const key = [...closed].sort().join("|");
    if (key === model.closedKey) return;
    model.closedKey = key;

    const closedRoads = new Set();
    for (const edgeId of closed) {
      const roadKey = model.edgeToRoad.get(edgeId);
      if (roadKey) closedRoads.add(roadKey);
    }

    for (const road of model.roads) {
      const isClosed = closedRoads.has(road.key);
      road.roadEl.classList.toggle("closed", isClosed);
      road.casing.classList.toggle("closed", isClosed);
    }

    model.layers.closures.innerHTML = "";
    for (const road of model.roads) {
      if (!closedRoads.has(road.key)) continue;
      const mx = (road.a.x + road.b.x) / 2;
      const my = (road.a.y + road.b.y) / 2;
      const group = svgEl("g", {
        class: "world-marker closure-marker",
        "data-x": mx,
        "data-y": my,
      }, model.layers.closures);
      svgEl("circle", { class: "cm-ring", r: 9 }, group);
      svgEl("path", { class: "cm-x", d: "M-3.2 -3.2 L3.2 3.2 M3.2 -3.2 L-3.2 3.2" }, group);
    }
    applyView();
  }

  function updateProgress(time) {
    const total = model.totalVisits;
    let done = 0;
    for (const route of model.routes) {
      for (const visit of route.visits) {
        if (visit.at <= time + 1e-6) done += 1;
        else break;
      }
    }

    const pct = total ? (done / total) * 100 : 0;
    $("#planFill").style.width = pct.toFixed(1) + "%";
    $("#planStops").textContent = `${done} / ${total} stops`;

    let targetTotal = 0;
    let achieved = 0;
    for (const station of model.stations) {
      targetTotal += station.target;
      achieved += Math.min(station.stock, station.target);
    }
    const currentCoverage = targetTotal ? achieved / targetTotal : 0;
    $("#planCoverage").textContent = `${Math.round(currentCoverage * 100)}% target`;

    const badge = $("#planBadge");
    badge.className = "badge";
    if (!model.hasTimings) {
      badge.textContent = "no routes";
    } else if (time >= model.maxTime - 1e-6 && model.evaluation?.metrics.complete) {
      badge.textContent = "plan complete";
      badge.classList.add("ok");
    } else if (model.evaluation?.metrics.complete === false) {
      badge.textContent = "deficit " + model.evaluation.metrics.unmetTarget;
      badge.classList.add("warn");
    } else {
      badge.textContent = "in progress";
    }
  }

  /* ------------------------------------------------------------------ */
  /* Panels                                                              */
  /* ------------------------------------------------------------------ */

  function renderMapMeta() {
    const meta = $("#mapMeta");
    if (!meta) return;
    const nodesWord = plural(model.nodes.size, "intersection", "intersections");
    const roadsWord = plural(model.roads.length, "street", "streets");
    const step = model.grid && model.grid.xs.length > 1
      ? (model.grid.xs[1] - model.grid.xs[0]).toFixed(2)
      : null;
    const stepLabel = step ? ` · step ${step} km` : "";
    meta.textContent = `${model.nodes.size} ${nodesWord} · ${model.roads.length} ${roadsWord}${stepLabel}`;
  }

  function renderChips() {
    const container = $("#scenarioChips");
    container.innerHTML = "";
    if (model.method === "optimizer") {
      container.appendChild(htmlEl("span", "chip accent", "optimizer plan"));
    }
    container.appendChild(htmlEl("span", "chip dim", `window ${Math.round(model.caseData.deadline)} min`));
    container.appendChild(htmlEl("span", "chip id", model.caseData.id));
  }

  function renderMetrics() {
    const total = model.stations.reduce((sum, station) => sum + station.available, 0);
    const metrics = model.evaluation?.metrics;
    const cards = [
      [String(total), "", `${plural(total, "scooter", "scooters")} in the city`],
      [String(model.stations.length), "", plural(model.stations.length, "parking hub", "parking hubs")],
      [String(model.trucks.length), "", plural(model.trucks.length, "van", "vans")],
      [metrics && metrics.makespan > 0 ? String(Math.round(metrics.makespan)) : "—", metrics && metrics.makespan > 0 ? "min" : "", "to complete the plan"],
    ];

    const container = $("#metrics");
    container.innerHTML = "";
    for (const [value, unit, label] of cards) {
      const card = htmlEl("div", "metric");
      const valueEl = htmlEl("div", "metric-value");
      valueEl.appendChild(document.createTextNode(value));
      if (unit) valueEl.appendChild(htmlEl("span", "unit", unit));
      card.appendChild(valueEl);
      card.appendChild(htmlEl("div", "metric-label", label));
      container.appendChild(card);
    }

    const extra = $("#metricsExtra");
    extra.innerHTML = "";
    const chips = [];
    if (metrics) {
      chips.push(["distance", Math.round(metrics.distance) + " km"]);
      chips.push(["coverage", Math.round(metrics.coverage * 100) + "%"]);
    }
    chips.push(["closures", String(model.events.length)]);
    if (metrics) chips.push(["reroutes", String(metrics.reroutes)]);

    for (const [label, value] of chips) {
      const chip = htmlEl("span", "mini-chip");
      chip.appendChild(document.createTextNode(label));
      chip.appendChild(htmlEl("b", "", value));
      extra.appendChild(chip);
    }
  }

  function renderLegend() {
    const container = $("#legend");
    container.innerHTML = "";
    for (const kind of Object.keys(KIND_DEFS)) {
      const count = model.kindCounts[kind] || 0;
      if (!count) continue;
      const def = KIND_DEFS[kind];
      const button = htmlEl("button", "legend-item");
      button.type = "button";
      button.setAttribute("aria-pressed", hiddenKinds.has(kind) ? "false" : "true");
      const icon = htmlEl("span", "licon");
      icon.style.color = def.color;
      icon.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#${def.icon}"/></svg>`;
      button.append(icon, htmlEl("span", "", def.short), htmlEl("span", "count", String(count)));
      button.addEventListener("click", () => toggleKind(kind));
      container.appendChild(button);
    }

    const note = htmlEl("span", "legend-note");
    note.appendChild(htmlEl("span", "dot"));
    note.appendChild(document.createTextNode("deficit"));
    container.appendChild(note);
  }

  function toggleKind(kind) {
    if (hiddenKinds.has(kind)) hiddenKinds.delete(kind);
    else hiddenKinds.add(kind);

    for (const station of model.stations) {
      if (station.els) station.els.group.style.display = hiddenKinds.has(station.kind) ? "none" : "";
      if (station.rowEl) station.rowEl.classList.toggle("hidden-kind", hiddenKinds.has(station.kind));
    }
    renderLegend();
  }

  function roadLabel(edgeIds) {
    const seen = new Set();
    const labels = [];
    for (const edgeId of edgeIds) {
      const parts = edgeId.split("_");
      if (parts.length !== 2) {
        if (!seen.has(edgeId)) {
          seen.add(edgeId);
          labels.push(edgeId);
        }
        continue;
      }
      const key = [parts[0], parts[1]].sort().join("_");
      if (seen.has(key)) continue;
      seen.add(key);
      labels.push(`${parts[0]} ↔ ${parts[1]}`);
    }
    return labels.join(", ");
  }

  function renderEvents() {
    const container = $("#events");
    container.innerHTML = "";
    if (!model.events.length) {
      container.appendChild(htmlEl("div", "empty-note", "No road closures in this scenario"));
      return;
    }

    const events = model.events.slice().sort((a, b) => a.at - b.at);
    for (const event of events) {
      const row = htmlEl("div", "event pending");
      row.appendChild(htmlEl("span", "ev-time", `${event.at.toFixed(0)} min`));
      row.appendChild(htmlEl("span", "ev-road", roadLabel(event.edges)));
      container.appendChild(row);
      event.rowEl = row;
    }
  }

  function renderStations() {
    const container = $("#stationList");
    container.innerHTML = "";
    $("#stationsCount").textContent = String(model.stations.length);

    for (const station of model.sortedStations) {
      const row = htmlEl("button", "station-row");
      row.type = "button";
      row.title = `${station.def.label} · ${station.id}`;

      const icon = htmlEl("span", "s-icon");
      icon.style.setProperty("--c", station.def.color);
      icon.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><use href="#${station.def.icon}"/></svg>`;

      const main = htmlEl("span", "s-main");
      main.append(htmlEl("span", "s-title", station.def.label));
      main.append(htmlEl("span", "s-sub", `${station.id} · ${station.node}`));

      const nums = htmlEl("span", "s-nums");
      const stockEl = htmlEl("span", "s-stock", String(station.available));
      const targetEl = htmlEl("span", "s-target", `/ ${station.target}`);
      const delta = station.available - station.target;
      const deltaEl = htmlEl("span", "s-delta" + (delta < 0 ? " neg" : delta > 0 ? " pos" : ""), formatDelta(delta));
      nums.append(stockEl, targetEl, deltaEl);

      row.append(icon, main, nums);
      row.stockEl = stockEl;
      row.deltaEl = deltaEl;
      row.addEventListener("click", () => selectStation(station.id, true));
      row.addEventListener("pointerenter", () => {
        if (station.els) station.els.group.classList.add("selected");
      });
      row.addEventListener("pointerleave", () => {
        if (station.els && model.selectedId !== station.id) station.els.group.classList.remove("selected");
      });

      station.rowEl = row;
      container.appendChild(row);
    }
  }

  function renderTruckLegend() {
    const container = $("#truckLegend");
    container.innerHTML = "";
    if (!model.hasTimings) return;
    for (const route of model.routes) {
      if (!route.traversals.length) continue;
      const chip = htmlEl("span", "truck-chip");
      const dot = htmlEl("span", "dot");
      dot.style.background = route.color;
      chip.append(dot, document.createTextNode(route.truckId));
      container.appendChild(chip);
    }
  }

  function renderTimeline() {
    $("#timeRange").max = String(model.maxTime || 1);
    $("#timeRange").disabled = !model.hasTimings;
    $("#playBtn").disabled = !model.hasTimings;
    $("#speedSelect").disabled = !model.hasTimings;
    updateTimeUI();
  }

  function setPlayIcon() {
    const button = $("#playBtn");
    button.innerHTML = runtime.playing
      ? '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>'
      : '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M8 5.2v13.6c0 .8.9 1.3 1.6.9l10.2-6.8c.6-.4.6-1.4 0-1.8L9.6 4.3C8.9 3.9 8 4.4 8 5.2z"/></svg>';
    button.setAttribute("aria-label", runtime.playing ? "Pause" : "Play");
  }

  function togglePlay() {
    if (!model || !model.hasTimings) return;
    if (runtime.playing) {
      pause();
      return;
    }
    if (runtime.time >= model.maxTime - 1e-6) setTime(0);
    runtime.playing = true;
    runtime.last = 0;
    setPlayIcon();
    runtime.raf = requestAnimationFrame(tick);
  }

  function tick(timestamp) {
    if (!runtime.playing || !model) return;
    if (!runtime.last) runtime.last = timestamp;
    const dt = Math.min(0.12, (timestamp - runtime.last) / 1000);
    runtime.last = timestamp;

    const next = runtime.time + dt * 8 * runtime.speed;
    if (next >= model.maxTime) {
      setTime(model.maxTime);
      pause();
      return;
    }
    setTime(next);
    runtime.raf = requestAnimationFrame(tick);
  }

  function pause() {
    runtime.playing = false;
    runtime.last = 0;
    cancelAnimationFrame(runtime.raf);
    setPlayIcon();
  }

  /* ------------------------------------------------------------------ */
  /* Load and UI wiring                                                  */
  /* ------------------------------------------------------------------ */

  function loadData(caseRaw, evalRaw, options = {}) {
    try {
      const data = normalizeCase(caseRaw);
      const evaluation = normalizeEval(evalRaw);

      pause();
      hiddenKinds.clear();
      runtime.time = 0;

      model = buildModel(data, evaluation);
      model.method = options.method || null;
      model.applied = options.applied || null;
      buildMap();
      renderMapMeta();
      renderChips();
      renderMetrics();
      renderLegend();
      renderEvents();
      renderStations();
      renderTruckLegend();
      renderTimeline();
      setPlayIcon();

      runtime.time = 0;
      fitView();
      setTime(0);
      updateProgress(0);
      renderLevelDetails();

      if (!evaluation) {
        showToast("Scenario loaded. Add an evaluation JSON to see routes and animation.");
      } else if (!evaluation.hasTimings) {
        showToast("The evaluation has no traversals, so routes cannot be shown.", true);
      } else if (options.toast) {
        showToast(options.toast);
      }
    } catch (error) {
      showToast("Could not open data: " + error.message, true);
    }
  }

  function renderLevelDetails() {
    const container = $("#levelDetails");
    const select = $("#levelSelect");
    if (!container || !select) return;
    const level = levelMeta.get(select.value);
    if (!level) {
      container.textContent = "";
      container.classList.remove("warn");
      return;
    }

    const applied = model && model.applied;
    const dirty = Boolean(
      applied &&
        (applied.level !== select.value ||
          applied.transition !== Number($("#transitionSelect").value) ||
          applied.day_type !== $("#dayTypeSelect").value ||
          applied.seed !== Number($("#seedInput").value)),
    );
    const label = dirty ? "Selected preset (not applied)" : "Preset";
    container.textContent =
      `${label}: ${level.label} — ${level.scooters} scooters · ${level.vans} vans · ` +
      `${level.zones} hubs · ${level.cols}×${level.rows} grid · imbalance ${level.imbalance}`;
    container.classList.toggle("warn", dirty);
  }

  async function loadLevels() {
    try {
      const response = await fetch("/api/levels");
      if (!response.ok) return;
      const levels = await response.json();
      if (!Array.isArray(levels)) return;
      levelMeta.clear();
      for (const level of levels) {
        if (level && typeof level.id === "string") levelMeta.set(level.id, level);
      }
      renderLevelDetails();
    } catch (error) {
      renderLevelDetails();
    }
  }

  function setOptimizing(active) {
    const status = $("#optStatus");
    if (status) status.hidden = !active;
  }

  function scheduleOptimize(delay = 0) {
    clearTimeout(optimize.timer);
    optimize.timer = window.setTimeout(runOptimizer, delay);
  }

  async function runOptimizer() {
    const rawSeed = $("#seedInput").value.trim();
    if (!/^\d+$/.test(rawSeed)) {
      if (optimize.controller) optimize.controller.abort();
      setOptimizing(false);
      showToast("Seed must be a non-negative integer.", true);
      return;
    }

    const requestId = ++optimize.request;
    if (optimize.controller) optimize.controller.abort();
    const controller = new AbortController();
    optimize.controller = controller;
    setOptimizing(true);

    const payload = {
      level: $("#levelSelect").value,
      transition: Number($("#transitionSelect").value),
      day_type: $("#dayTypeSelect").value,
      seed: Number(rawSeed),
    };

    try {
      const response = await fetch("/api/solve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      if (requestId !== optimize.request) return;
      if (!response.ok) {
        const detail = data && (
          typeof data.detail === "string"
            ? data.detail
            : Array.isArray(data.detail)
              ? data.detail[0] && data.detail[0].msg
              : data.error && data.error.message
        );
        throw new Error(detail || `HTTP ${response.status}`);
      }
      if (!data || !data.case || !data.evaluation) throw new Error("Unexpected API response");
      loadData(data.case, data.evaluation, {
        method: "optimizer",
        applied: data.meta || null,
      });
    } catch (error) {
      if (error.name === "AbortError") return;
      if (requestId === optimize.request) showToast("Optimizer failed: " + error.message, true);
    } finally {
      if (requestId === optimize.request) {
        optimize.controller = null;
        setOptimizing(false);
      }
    }
  }

  async function runStationPlacement() {
    const button = $("#spRunBtn");
    const resultEl = $("#spResult");
    const statusEl = $("#spStatus");
    if (button) button.disabled = true;
    if (statusEl) statusEl.textContent = "working…";
    try {
      const payload = {
        level: $("#levelSelect").value,
        transition: Number($("#transitionSelect").value),
        day_type: $("#dayTypeSelect").value,
        seed: Number($("#seedInput").value),
      };
      const response = await fetch("/api/station-place", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      if (!response.ok) {
        const detail = data && typeof data.detail === "string" ? data.detail : `HTTP ${response.status}`;
        throw new Error(detail);
      }
      if (!resultEl) return;
      resultEl.hidden = false;
      const pct = (value) => Math.round(Number(value) * 100) + "%";
      resultEl.innerHTML = [
        `<div class="sp-metric">Coverage <b>${pct(data.coverage_before)} → ${pct(data.coverage_after)}</b></div>`,
        `<div class="sp-metric">Covered requests <b>${data.covered_before} → ${data.covered_after}</b> of ${data.requests}</div>`,
        `<div class="sp-metric">Van work proxy <b>${Math.round(data.van_probe_before)} → ${Math.round(data.van_probe_after)}</b></div>`,
        `<div class="sp-metric">Full makespan <b>${Math.round(data.full_before.makespan_min)} → ${Math.round(data.full_after.makespan_min)} min</b></div>`,
      ].join("");
      if (data.n_relocations > 0) {
        resultEl.innerHTML += `<div class="sp-metric">Relocations <b>${data.n_relocations}</b>:</div>` +
          data.relocations
            .map((mv) => `<div class="sp-move">S${mv.station_id} → node ${mv.to_node} (from ${mv.from_node})</div>`)
            .join("");
      } else {
        resultEl.innerHTML += `<div class="sp-note">No relocation improves coverage within budget.</div>`;
      }
      if (statusEl) statusEl.textContent = "";
    } catch (error) {
      if (statusEl) statusEl.textContent = "";
      showToast("Station placement failed: " + error.message, true);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function bindUI() {
    $("#levelSelect").addEventListener("change", () => {
      renderLevelDetails();
      scheduleOptimize();
    });
    $("#transitionSelect").addEventListener("change", () => {
      renderLevelDetails();
      scheduleOptimize();
    });
    $("#dayTypeSelect").addEventListener("change", () => {
      renderLevelDetails();
      scheduleOptimize();
    });
    $("#seedInput").addEventListener("input", () => {
      renderLevelDetails();
      scheduleOptimize(450);
    });

    const spButton = $("#spRunBtn");
    if (spButton) spButton.addEventListener("click", runStationPlacement);

    $("#zoomIn").addEventListener("click", () => {
      const rect = stage.getBoundingClientRect();
      zoomAt(1.25, rect.width / 2, rect.height / 2);
    });
    $("#zoomOut").addEventListener("click", () => {
      const rect = stage.getBoundingClientRect();
      zoomAt(1 / 1.25, rect.width / 2, rect.height / 2);
    });
    $("#zoomReset").addEventListener("click", fitView);

    stage.addEventListener("wheel", (event) => {
      if (!model) return;
      event.preventDefault();
      const rect = stage.getBoundingClientRect();
      zoomAt(Math.exp(-event.deltaY * 0.0013), event.clientX - rect.left, event.clientY - rect.top);
    }, { passive: false });

    stage.addEventListener("pointerdown", (event) => {
      if (!model || event.button !== 0 || event.target.closest(".station")) return;
      drag = { x: event.clientX, y: event.clientY, panX: view.panX, panY: view.panY };
      stage.setPointerCapture(event.pointerId);
      stage.classList.add("dragging");
      hideTooltip();
    });

    stage.addEventListener("pointermove", (event) => {
      if (!drag) return;
      view.panX = drag.panX + (event.clientX - drag.x);
      view.panY = drag.panY + (event.clientY - drag.y);
      applyView();
    });

    const endDrag = (event) => {
      if (!drag) return;
      drag = null;
      stage.classList.remove("dragging");
      if (stage.hasPointerCapture(event.pointerId)) stage.releasePointerCapture(event.pointerId);
    };
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", endDrag);

    $("#playBtn").addEventListener("click", togglePlay);
    $("#timeRange").addEventListener("input", (event) => {
      pause();
      setTime(Number(event.target.value));
    });
    $("#speedSelect").addEventListener("change", (event) => {
      runtime.speed = Number(event.target.value) || 1;
    });

    document.addEventListener("keydown", (event) => {
      const tag = event.target.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (event.code === "Space") {
        event.preventDefault();
        togglePlay();
      } else if (event.code === "ArrowRight" && model) {
        pause();
        setTime(runtime.time + 2);
      } else if (event.code === "ArrowLeft" && model) {
        pause();
        setTime(runtime.time - 2);
      }
    });

    const observer = new ResizeObserver(() => {
      if (!model) return;
      const rect = stage.getBoundingClientRect();
      if (rect.width < 20 || rect.height < 20) return;
      if (Math.abs(rect.width - lastSize.w) < 2 && Math.abs(rect.height - lastSize.h) < 2) return;
      fitView();
    });
    observer.observe(stage);
  }

  /* ------------------------------------------------------------------ */
  /* Public API for embedding                                            */
  /* ------------------------------------------------------------------ */

  window.ScooterCity = {
    load(caseData, evaluationData) {
      loadData(caseData, evaluationData || null);
    },
    play() {
      if (!runtime.playing) togglePlay();
    },
    pause,
    seek(minutes) {
      setTime(Number(minutes) || 0);
    },
    get state() {
      return {
        scenario: model ? model.caseData.id : null,
        time: runtime.time,
        maxTime: model ? model.maxTime : 0,
      };
    },
  };

  function boot() {
    bindUI();
    setPlayIcon();
    loadLevels();
    scheduleOptimize();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
