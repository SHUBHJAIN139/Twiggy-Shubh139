"use strict";

// Pure DOM-safe Split-Table UI (uses textContent / createElement only — zero innerHTML).

const STORAGE_KEY = "twiggy_split_state_v1";
const HOST_TOKEN_KEY = "twiggy_token";

const state = {
  bearerToken: localStorage.getItem(HOST_TOKEN_KEY) || "",
  hostProfileKey: "",
  memberToken: "",
  tableId: "",
  isHost: false,
  shareUrl: "",
  confirmationId: "",
  requiresSecondConfirmation: false,
  excludedWarningText: "",
  uncheckableAllergens: [],
  knownSharerIds: new Set(),
  checkedSharerIds: new Set(),
  lastTable: null,
  restaurants: [],
};

function el(tag, attrs = {}, text = "") {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "className") {
      node.className = v;
    } else if (k === "dataset") {
      for (const [dk, dv] of Object.entries(v)) node.dataset[dk] = String(dv);
    } else if (v === true) {
      node.setAttribute(k, "");
    } else if (v !== false && v != null) {
      node.setAttribute(k, String(v));
    }
  }
  if (text !== "") node.textContent = text;
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function fmtInr(paise) {
  const p = Number(paise || 0);
  if (p % 100 === 0) return `₹${p / 100}`;
  return `₹${(p / 100).toFixed(2)}`;
}

function saveState() {
  sessionStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      memberToken: state.memberToken,
      tableId: state.tableId,
      isHost: state.isHost,
      shareUrl: state.shareUrl,
      confirmationId: state.confirmationId,
      requiresSecondConfirmation: state.requiresSecondConfirmation,
      excludedWarningText: state.excludedWarningText,
      uncheckableAllergens: state.uncheckableAllergens,
    })
  );
}

function loadState() {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    state.memberToken = saved.memberToken || "";
    state.tableId = saved.tableId || "";
    state.isHost = Boolean(saved.isHost);
    state.shareUrl = saved.shareUrl || "";
    state.confirmationId = saved.confirmationId || "";
    state.requiresSecondConfirmation = Boolean(saved.requiresSecondConfirmation);
    state.excludedWarningText = saved.excludedWarningText || "";
    state.uncheckableAllergens = Array.isArray(saved.uncheckableAllergens) ? saved.uncheckableAllergens : [];
  } catch {
    // ignore corrupt storage
  }
}

function renderExcludedWarning() {
  const warnBox = document.getElementById("excludedWarning");
  const parts = [];
  if (state.excludedWarningText) parts.push(state.excludedWarningText);
  if (state.uncheckableAllergens && state.uncheckableAllergens.length) {
    parts.push(
      `Warning — uncheckable allergen(s) not tracked in dataset: ${state.uncheckableAllergens.join(", ")}. Please verify ingredients manually.`
    );
  }
  if (parts.length) {
    warnBox.classList.remove("hidden");
    warnBox.textContent = parts.join(" | ");
  } else {
    warnBox.classList.add("hidden");
    warnBox.textContent = "";
  }
}

function showBanner(msg, kind = "") {
  const box = document.getElementById("statusBanner");
  if (!msg) {
    box.classList.add("hidden");
    box.textContent = "";
    return;
  }
  box.className = "banner" + (kind ? ` ${kind}` : "");
  box.textContent = msg;
}

async function apiFetch(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (options.useBearer && state.bearerToken) {
    headers.Authorization = `Bearer ${state.bearerToken}`;
  }
  if (options.useMember && state.memberToken) {
    headers["X-Member-Token"] = state.memberToken;
  }
  const resp = await fetch(path, {
    method: options.method || "GET",
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = { message: resp.statusText };
  }
  if (!resp.ok) {
    const err = new Error(data.message || data.error || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.code = data.error || "ERROR";
    err.details = data.details || {};
    throw err;
  }
  return data;
}

function parseAllergens(raw) {
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function getHostProfileInput() {
  const city = document.getElementById("hostCity").value;
  const diet = document.getElementById("hostDiet").value;
  const allergens = parseAllergens(document.getElementById("hostAllergens").value).sort();
  const key = JSON.stringify({ city, diet, allergens });
  return { city, diet, allergens, key };
}

async function mintHostToken(profile) {
  const data = await apiFetch("/api/eval/token", {
    method: "POST",
    body: { city: profile.city, diet: profile.diet, allergens: profile.allergens, budget: 5000 },
  });
  state.bearerToken = data.token;
  state.hostProfileKey = profile.key;
  localStorage.setItem(HOST_TOKEN_KEY, state.bearerToken);
}

async function ensureHostSession() {
  const profile = getHostProfileInput();
  if (!state.bearerToken || (state.hostProfileKey && state.hostProfileKey !== profile.key)) {
    await mintHostToken(profile);
  }
  let restData;
  try {
    restData = await apiFetch("/api/restaurants", { useBearer: true });
  } catch (err) {
    if (err.status === 401) {
      localStorage.removeItem(HOST_TOKEN_KEY);
      state.bearerToken = "";
      await mintHostToken(profile);
      restData = await apiFetch("/api/restaurants", { useBearer: true });
    } else {
      throw err;
    }
  }
  state.hostProfileKey = profile.key;
  state.restaurants = restData.restaurants || [];
  const sel = document.getElementById("hostRestaurant");
  const prevVal = sel.value;
  clearNode(sel);
  sel.appendChild(el("option", { value: "" }, "Choose on first dish"));
  for (const r of state.restaurants) {
    const label = `${r.name} (${r.city})${r.is_open_now ? "" : " [CLOSED]"}`;
    sel.appendChild(el("option", { value: r.id }, label));
  }
  if (prevVal && state.restaurants.some((r) => r.id === prevVal)) {
    sel.value = prevVal;
  }
  showBanner(`Host session ready. Loaded ${state.restaurants.length} restaurants.`, "ok");
}

function renderSharerChecks(table) {
  const wrap = document.getElementById("sharerChecks");
  const existingCbs = wrap.querySelectorAll('input[data-sharer-cb="1"]');
  if (existingCbs.length) {
    state.checkedSharerIds = new Set([...existingCbs].filter((cb) => cb.checked).map((cb) => cb.value));
    for (const cb of existingCbs) state.knownSharerIds.add(cb.value);
  }
  const isShared = document.getElementById("sharedToggle").checked;
  if (!isShared) {
    wrap.classList.add("hidden");
    return;
  }
  wrap.classList.remove("hidden");
  clearNode(wrap);
  wrap.appendChild(el("div", { className: "small" }, "Select sharers (all selected must pass safety):"));
  const row = el("div", { className: "row", style: "margin-top:4px;" });
  const isClosed = ["PLACED", "CANCELLED", "EXPIRED"].includes(table.status);
  for (const m of table.members) {
    const isChecked = state.knownSharerIds.has(m.member_id)
      ? state.checkedSharerIds.has(m.member_id)
      : true;
    state.knownSharerIds.add(m.member_id);
    if (isChecked) state.checkedSharerIds.add(m.member_id);
    const lbl = el("label", { className: "tag", style: "cursor:pointer;" });
    const cb = el("input", {
      type: "checkbox",
      value: m.member_id,
      checked: isChecked,
      disabled: isClosed,
      dataset: { sharerCb: "1" },
      style: "margin-right:4px;",
    });
    cb.addEventListener("change", () => {
      if (cb.checked) state.checkedSharerIds.add(m.member_id);
      else state.checkedSharerIds.delete(m.member_id);
    });
    lbl.appendChild(cb);
    lbl.appendChild(document.createTextNode(m.nickname));
    row.appendChild(lbl);
  }
  wrap.appendChild(row);
}

function renderTable(table) {
  state.lastTable = table;
  document.getElementById("setupSection").classList.add("hidden");
  document.getElementById("tableSection").classList.remove("hidden");

  document.getElementById("roleBadge").textContent = state.isHost ? "Host (Phone A)" : "Guest (Phone B)";
  document.getElementById("activeTitle").textContent = table.title;
  document.getElementById("activeMeta").textContent = `Table ID: ${table.table_id} · Mode: ${table.split_mode} · Address: ${table.delivery_address || "hidden"}`;
  document.getElementById("statusPill").textContent = table.status;
  document.getElementById("statusPill").className = table.status === "PLACED" ? "pill" : "pill warn";
  document.getElementById("versionPill").textContent = `v${table.version}`;

  const shareBox = document.getElementById("shareBox");
  if (state.shareUrl && state.isHost) {
    shareBox.classList.remove("hidden");
    document.getElementById("shareUrlInput").value = `${window.location.origin}${state.shareUrl}`;
  } else {
    shareBox.classList.add("hidden");
  }

  document.getElementById("restLabel").textContent = table.restaurant
    ? `${table.restaurant.name} (${table.restaurant.is_open_now ? "Open" : "Closed"})`
    : "No restaurant locked yet";

  // Host controls & closed-table disabling
  const isClosed = ["PLACED", "CANCELLED", "EXPIRED"].includes(table.status);
  const hostModeWrap = document.getElementById("hostModeWrap");
  const hostActionsBox = document.getElementById("hostActionsBox");
  const leaveBtn = document.getElementById("leaveTableBtn");
  const liveSplitMode = document.getElementById("liveSplitMode");
  const approveShareBtn = document.getElementById("approveShareBtn");
  const previewOrderBtn = document.getElementById("previewOrderBtn");
  approveShareBtn.disabled = isClosed;
  leaveBtn.disabled = isClosed;
  previewOrderBtn.disabled = isClosed;
  liveSplitMode.disabled = isClosed;
  if (state.isHost) {
    hostModeWrap.classList.remove("hidden");
    liveSplitMode.value = table.split_mode;
    hostActionsBox.classList.remove("hidden");
    leaveBtn.classList.add("hidden");
  } else {
    hostModeWrap.classList.add("hidden");
    hostActionsBox.classList.add("hidden");
    leaveBtn.classList.remove("hidden");
  }
  renderExcludedWarning();

  // Clear preview UI if table returned to OPEN
  if (table.status !== "PREVIEWED") {
    state.confirmationId = "";
    state.requiresSecondConfirmation = false;
    document.getElementById("placeOrderBtn").classList.add("hidden");
    document.getElementById("secondConfirmBtn").classList.add("hidden");
    document.getElementById("previewInfo").classList.add("hidden");
  } else if (state.confirmationId && state.isHost) {
    const req2 = Boolean(table.requires_second_confirmation);
    document.getElementById("placeOrderBtn").classList.toggle("hidden", req2);
    document.getElementById("secondConfirmBtn").classList.toggle("hidden", !req2);
    const pi = document.getElementById("previewInfo");
    pi.classList.remove("hidden");
    pi.textContent = req2
      ? `Preview ready (${state.confirmationId}). Total exceeds ₹2,000 — click Confirm Again.`
      : `Preview ready (${state.confirmationId}). Click Place Group Order to finalize.`;
  }

  // Placed banner
  const placedBox = document.getElementById("placedOrderBox");
  if (table.status === "PLACED" && table.placed_order_id) {
    placedBox.classList.remove("hidden");
    placedBox.textContent = `Order PLACED! Order ID: ${table.placed_order_id}. Payment requests below are self-reported only (never verified).`;
  } else {
    placedBox.classList.add("hidden");
  }

  // Items
  const itemsList = document.getElementById("itemsList");
  clearNode(itemsList);
  if (!table.items.length) {
    itemsList.appendChild(el("p", { className: "small" }, "No dishes added yet."));
  } else {
    const nameMap = Object.fromEntries(table.members.map((m) => [m.member_id, m.nickname]));
    for (const it of table.items) {
      const card = el("div", { className: "card-item" });
      const top = el("div", { className: "row", style: "justify-content:space-between;" });
      const title = el("strong", {}, `${it.dish_name} × ${it.quantity}`);
      const price = el("span", {}, fmtInr(it.line_total_paise));
      top.appendChild(title);
      top.appendChild(price);
      card.appendChild(top);

      const meta = el("div", { className: "meta" });
      const vTag = el("span", { className: `tag ${it.veg_type}` }, it.jain_friendly ? "jain" : it.veg_type);
      meta.appendChild(vTag);
      const sharerNames = it.sharer_member_ids.map((id) => nameMap[id] || id).join(", ");
      meta.appendChild(document.createTextNode(`${it.is_shared ? "Shared" : "Personal"}: ${sharerNames}`));
      if (it.allergens.length) {
        meta.appendChild(document.createTextNode(` · Allergens: ${it.allergens.join(", ")}`));
      }
      card.appendChild(meta);

      const myMember = table.members.find((m) => m.is_me);
      const canRemove =
        !isClosed &&
        (state.isHost || (myMember && it.added_by_member_id === myMember.member_id));
      if (canRemove) {
        const rm = el("button", { className: "btn btn-ghost", type: "button", style: "margin-top:4px;" }, "Remove");
        rm.addEventListener("click", async () => {
          try {
            const res = await apiFetch(`/api/split/tables/${table.table_id}/items/${it.item_id}?expected_version=${table.version}`, {
              method: "DELETE",
              useMember: true,
            });
            showBanner("Item removed. All approvals cleared for the updated version.", "warn");
            renderTable(res.table);
          } catch (err) {
            showBanner(err.message, "err");
          }
        });
        card.appendChild(rm);
      }
      itemsList.appendChild(card);
    }
  }

  // Totals
  const t = table.totals;
  document.getElementById("totalsBox").textContent =
    `Subtotal: ${fmtInr(t.subtotal_paise)} · ${t.gst_label}: ${fmtInr(t.gst_paise)} · ${t.delivery_fee_label}: ${fmtInr(t.delivery_fee_paise)} · Grand Total: ${fmtInr(t.grand_total_paise)}`;

  const bucketsBox = document.getElementById("bucketsBox");
  if (t.buckets) {
    bucketsBox.classList.remove("hidden");
    bucketsBox.textContent =
      `Veg bucket: ${fmtInr(t.buckets.veg.total_paise)} (sub ${fmtInr(t.buckets.veg.subtotal_paise)} + GST ${fmtInr(t.buckets.veg.gst_paise)}) · ` +
      `Non-veg/Egg bucket: ${fmtInr(t.buckets.nonveg_egg.total_paise)} (sub ${fmtInr(t.buckets.nonveg_egg.subtotal_paise)} + GST ${fmtInr(t.buckets.nonveg_egg.gst_paise)})`;
  } else {
    bucketsBox.classList.add("hidden");
  }

  // Members table
  const tbody = document.getElementById("membersBody");
  clearNode(tbody);
  for (const m of table.members) {
    const tr = el("tr");

    const tdName = el("td");
    tdName.appendChild(el("strong", {}, m.nickname));
    if (m.is_host) tdName.appendChild(el("span", { className: "tag ok", style: "margin-left:4px;" }, "host"));
    if (m.is_me) tdName.appendChild(el("span", { className: "tag", style: "margin-left:4px;" }, "you"));
    if (m.is_zero_item_member) {
      tdName.appendChild(el("div", { className: "meta" }, "zero-item member"));
    }
    tr.appendChild(tdName);

    const tdSafe = el("td", {}, `${m.diet}${m.allergens.length ? ` · no ${m.allergens.join(", ")}` : ""}`);
    tr.appendChild(tdSafe);

    const sh = m.share;
    tr.appendChild(
      el("td", {}, `${fmtInr(sh.subtotal_paise)} / ${fmtInr(sh.gst_paise)} / ${fmtInr(sh.delivery_fee_paise)}`)
    );
    tr.appendChild(el("td", {}, fmtInr(sh.total_paise)));

    const tdApp = el("td");
    if (!m.approval_required) {
      tdApp.appendChild(el("span", { className: "tag" }, "not required (₹0)"));
    } else if (m.has_approved_current_version) {
      tdApp.appendChild(el("span", { className: "tag ok" }, `approved v${m.approved_version}`));
    } else {
      tdApp.appendChild(el("span", { className: "tag warn" }, "pending"));
    }
    tr.appendChild(tdApp);

    const tdPay = el("td");
    const statusLabel = m.payment_status === "self_marked_paid" ? "self-marked paid" : "requested";
    tdPay.appendChild(
      el("span", { className: m.payment_status === "self_marked_paid" ? "tag ok" : "tag warn" }, statusLabel)
    );
    const canShowPayment =
      !["CANCELLED", "EXPIRED"].includes(table.status) && sh.total_paise > 0;
    if (canShowPayment && m.upi_deep_link && m.upi_deep_link.startsWith("upi://pay?")) {
      tdPay.appendChild(el("br"));
      tdPay.appendChild(
        el("a", { href: m.upi_deep_link, className: "upi-link" }, `Pay ${fmtInr(sh.total_paise)} (UPI)`)
      );
    }
    if (canShowPayment && (m.is_me || state.isHost)) {
      const nextStatus = m.payment_status === "self_marked_paid" ? "requested" : "self_marked_paid";
      const btnLabel = nextStatus === "self_marked_paid" ? "Mark Paid (Self-Reported)" : "Revert to Requested";
      const payBtn = el("button", { className: "btn btn-ghost", type: "button", style: "display:block;margin-top:4px;padding:2px 0;" }, btnLabel);
      payBtn.addEventListener("click", async () => {
        try {
          const res = await apiFetch(`/api/split/tables/${table.table_id}/payments`, {
            method: "POST",
            useMember: true,
            body: { status: nextStatus, target_member_id: m.member_id },
          });
          showBanner(`Updated payment status to '${nextStatus}' (self-reported only; never verified).`, "ok");
          renderTable(res.table);
        } catch (err) {
          showBanner(err.message, "err");
        }
      });
      tdPay.appendChild(payBtn);
    }
    tr.appendChild(tdPay);
    tbody.appendChild(tr);
  }

  document.getElementById("invariantCheck").textContent =
    `Sum of member shares: ${fmtInr(t.sum_of_shares_paise)} · Grand Total: ${fmtInr(t.grand_total_paise)} ` +
    `(${t.sum_of_shares_paise === t.grand_total_paise ? "EXACT MATCH" : "MISMATCH"})`;

  renderSharerChecks(table);
  saveState();
}

async function loadMenu(restaurantId = "") {
  if (!state.tableId || !state.memberToken) return;
  const q = restaurantId ? `?restaurant_id=${encodeURIComponent(restaurantId)}` : "";
  const data = await apiFetch(`/api/split/tables/${state.tableId}/menu${q}`, { useMember: true });
  const restWrap = document.getElementById("restaurantPickerWrap");
  const list = document.getElementById("menuList");
  clearNode(list);

  if (!data.restaurant && data.restaurants) {
    restWrap.classList.remove("hidden");
    const sel = document.getElementById("dishRestSelect");
    const prevRid = sel.value;
    clearNode(sel);
    for (const r of data.restaurants) {
      sel.appendChild(el("option", { value: r.id }, `${r.name} (${r.city})${r.is_open_now ? "" : " [CLOSED]"}`));
    }
    if (prevRid && data.restaurants.some((r) => r.id === prevRid)) {
      sel.value = prevRid;
    }
    list.appendChild(el("p", { className: "small" }, "Pick a restaurant above to browse dishes."));
    return;
  }

  const isClosed = state.lastTable && ["PLACED", "CANCELLED", "EXPIRED"].includes(state.lastTable.status);
  restWrap.classList.add("hidden");
  for (const d of data.dishes || []) {
    const card = el("div", { className: `card-item${d.safe_for_me ? "" : " unsafe"}` });
    const top = el("div", { className: "row", style: "justify-content:space-between;" });
    top.appendChild(el("strong", {}, d.name));
    top.appendChild(el("span", {}, fmtInr(d.price_paise)));
    card.appendChild(top);

    const meta = el("div", { className: "meta" });
    meta.appendChild(el("span", { className: `tag ${d.veg_type}` }, d.jain_friendly ? "jain" : d.veg_type));
    meta.appendChild(document.createTextNode(`Spice ${d.spice_level}/5`));
    if (d.allergens.length) {
      meta.appendChild(document.createTextNode(` · Allergens: ${d.allergens.join(", ")}`));
    }
    card.appendChild(meta);

    if (!d.safe_for_me) {
      card.appendChild(el("div", { className: "meta", style: "color:var(--danger);" }, `Blocked: ${d.safety_reasons.join("; ")}`));
    } else {
      const addBtn = el(
        "button",
        {
          className: "btn btn-secondary",
          type: "button",
          disabled: Boolean(isClosed),
          style: "margin-top:6px;padding:5px 10px;font-size:12px;",
        },
        "Add to Table"
      );
      addBtn.addEventListener("click", async () => {
        const isShared = document.getElementById("sharedToggle").checked;
        let sharers = null;
        if (isShared) {
          sharers = [...document.querySelectorAll('input[data-sharer-cb="1"]:checked')].map((x) => x.value);
        }
        try {
          const res = await apiFetch(`/api/split/tables/${state.tableId}/items`, {
            method: "POST",
            useMember: true,
            body: {
              dish_id: d.id,
              quantity: 1,
              is_shared: isShared,
              sharer_member_ids: sharers,
              expected_version: state.lastTable ? state.lastTable.version : null,
            },
          });
          showBanner(`Added ${d.name}. All approvals cleared for the new version.`, "ok");
          renderTable(res.table);
          await loadMenu();
        } catch (err) {
          showBanner(err.message, "err");
          if (err.status === 409) await refreshTable();
        }
      });
      card.appendChild(addBtn);
    }
    list.appendChild(card);
  }
}

async function refreshTable() {
  if (!state.tableId || !state.memberToken) return;
  try {
    const table = await apiFetch(`/api/split/tables/${state.tableId}`, { useMember: true });
    renderTable(table);
    await loadMenu();
  } catch (err) {
    showBanner(err.message, "err");
  }
}

function wireEvents() {
  for (const id of ["hostCity", "hostDiet", "hostAllergens"]) {
    document.getElementById(id).addEventListener("change", () => {
      state.hostProfileKey = "__dirty__";
    });
  }

  document.getElementById("hostStartBtn").addEventListener("click", async () => {
    try {
      await ensureHostSession();
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  document.getElementById("createForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await ensureHostSession();
      const nickRaw = document.getElementById("hostNickname").value.trim();
      const res = await apiFetch("/api/split/tables", {
        method: "POST",
        useBearer: true,
        body: {
          title: document.getElementById("tableTitle").value,
          nickname: nickRaw || null,
          host_upi_id: document.getElementById("hostUpi").value,
          split_mode: document.getElementById("splitMode").value,
          restaurant_id: document.getElementById("hostRestaurant").value || null,
          delivery_address: document.getElementById("hostAddress").value || "City Center",
        },
      });
      state.tableId = res.table.table_id;
      state.memberToken = res.host_member_token;
      state.isHost = true;
      state.shareUrl = res.share_url;
      state.confirmationId = "";
      state.requiresSecondConfirmation = false;
      state.excludedWarningText = "";
      state.uncheckableAllergens = [];
      state.knownSharerIds = new Set();
      state.checkedSharerIds = new Set();
      showBanner("Table created! Share the link with Phone B.", "ok");
      renderTable(res.table);
      await loadMenu();
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  document.getElementById("joinForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/api/split/join", {
        method: "POST",
        body: {
          share_token: document.getElementById("joinToken").value.trim(),
          nickname: document.getElementById("joinNickname").value,
          diet: document.getElementById("joinDiet").value,
          allergens: parseAllergens(document.getElementById("joinAllergens").value),
        },
      });
      state.tableId = res.table.table_id;
      state.memberToken = res.member_token;
      state.isHost = false;
      state.shareUrl = "";
      state.confirmationId = "";
      state.requiresSecondConfirmation = false;
      state.knownSharerIds = new Set();
      state.checkedSharerIds = new Set();
      const excluded = res.unsafe_shared_items_excluded || [];
      state.excludedWarningText = excluded.length
        ? `Excluded from unsafe shared dish(es): ${excluded.map((x) => `${x.dish_name} (${x.reasons.join(", ")})`).join(" | ")}`
        : "";
      state.uncheckableAllergens = res.uncheckable_allergens || [];
      showBanner(`Joined as '${res.nickname}'${res.nickname_sanitized ? " (nickname sanitized)" : ""}.`, "ok");
      renderTable(res.table);
      await loadMenu();
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  document.getElementById("sharedToggle").addEventListener("change", () => {
    if (state.lastTable) renderSharerChecks(state.lastTable);
  });

  document.getElementById("loadMenuBtn").addEventListener("click", async () => {
    const rid = document.getElementById("dishRestSelect").value;
    if (!rid) return;
    try {
      await loadMenu(rid);
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  document.getElementById("refreshBtn").addEventListener("click", refreshTable);

  document.getElementById("copyShareBtn").addEventListener("click", async () => {
    const val = document.getElementById("shareUrlInput").value;
    try {
      await navigator.clipboard.writeText(val);
      showBanner("Share link copied to clipboard!", "ok");
    } catch {
      showBanner("Select and copy the link from the box.", "warn");
    }
  });

  document.getElementById("liveSplitMode").addEventListener("change", async (e) => {
    if (!state.lastTable) return;
    try {
      const res = await apiFetch(`/api/split/tables/${state.tableId}/mode`, {
        method: "PATCH",
        useMember: true,
        body: { split_mode: e.target.value, expected_version: state.lastTable.version },
      });
      showBanner(`Split mode changed to ${e.target.value}. Approvals cleared.`, "warn");
      renderTable(res.table);
    } catch (err) {
      showBanner(err.message, "err");
      e.target.value = state.lastTable.split_mode;
    }
  });

  document.getElementById("approveShareBtn").addEventListener("click", async () => {
    if (!state.lastTable) return;
    try {
      const res = await apiFetch(`/api/split/tables/${state.tableId}/approve`, {
        method: "POST",
        useMember: true,
        body: { expected_version: state.lastTable.version },
      });
      showBanner(`Approved version v${res.approved_version}!`, "ok");
      renderTable(res.table);
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  document.getElementById("leaveTableBtn").addEventListener("click", async () => {
    try {
      await apiFetch(`/api/split/tables/${state.tableId}/leave`, {
        method: "POST",
        useMember: true,
      });
      sessionStorage.removeItem(STORAGE_KEY);
      state.memberToken = "";
      state.tableId = "";
      document.getElementById("tableSection").classList.add("hidden");
      document.getElementById("setupSection").classList.remove("hidden");
      document.getElementById("roleBadge").textContent = "Not joined";
      showBanner("You left the table. Your personal items were removed and approvals cleared.", "warn");
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  document.getElementById("previewOrderBtn").addEventListener("click", async () => {
    try {
      const res = await apiFetch(`/api/split/tables/${state.tableId}/preview`, {
        method: "POST",
        useMember: true,
        body: {},
      });
      state.confirmationId = res.confirmation_id;
      state.requiresSecondConfirmation = Boolean(res.requires_second_confirmation);
      saveState();
      renderTable(res.table);
      showBanner(
        res.requires_second_confirmation
          ? "Preview ready — order exceeds ₹2,000, so explicit second confirmation is required!"
          : "Preview ready! Click Place Group Order to finalize.",
        "warn"
      );
    } catch (err) {
      showBanner(err.message, "err");
    }
  });

  async function placeOrder(secondConfirm) {
    try {
      const res = await apiFetch(`/api/split/tables/${state.tableId}/place`, {
        method: "POST",
        useMember: true,
        body: {
          confirmation_id: state.confirmationId,
          second_confirmation: secondConfirm,
        },
      });
      renderTable(res.table);
      showBanner(`Group order placed! Order ID: ${res.order.order_id}`, "ok");
    } catch (err) {
      showBanner(err.message, "err");
      if (err.status === 409) await refreshTable();
    }
  }

  document.getElementById("placeOrderBtn").addEventListener("click", () => placeOrder(false));
  document.getElementById("secondConfirmBtn").addEventListener("click", () => placeOrder(true));

  document.getElementById("resetSessionBtn").addEventListener("click", () => {
    sessionStorage.removeItem(STORAGE_KEY);
    window.location.href = "/split";
  });
}

(async function init() {
  wireEvents();
  const params = new URLSearchParams(window.location.search);
  const urlToken = params.get("token");
  if (urlToken) {
    document.getElementById("joinToken").value = urlToken;
    showBanner("Share token detected from link. Enter your nickname & safety profile to join!", "ok");
    return;
  }
  loadState();
  if (state.tableId && state.memberToken) {
    await refreshTable();
  }
})();
