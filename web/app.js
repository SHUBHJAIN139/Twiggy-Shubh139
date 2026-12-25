(() => {
  "use strict";

  const state = {
    token: localStorage.getItem("twiggy_token") || "",
    profile: null,
    pendingPreview: null,
    authMode: "eval",
    sessionId: "web-" + Math.random().toString(36).slice(2, 10),
  };

  const $ = (id) => document.getElementById(id);

  function headers(extra = {}) {
    const h = { "Content-Type": "application/json", ...extra };
    if (state.token) h["Authorization"] = `Bearer ${state.token}`;
    return h;
  }

  function appendMessage(role, text) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.textContent = text;
    $("messages").appendChild(div);
    $("messages").scrollTop = $("messages").scrollHeight;
    return div;
  }

  function renderProfile() {
    if (!state.profile) {
      $("profileBadge").textContent = "Not signed in";
      return;
    }
    const p = state.profile;
    const budget = p.budget_paise != null ? ` · ₹${Math.round(p.budget_paise / 100)}` : "";
    const alg = p.allergens && p.allergens.length ? ` · no ${p.allergens.join(",")}` : "";
    $("profileBadge").textContent = `${p.city} · ${p.diet}${alg}${budget}`;
  }

  function renderCart(cart) {
    const box = $("cartView");
    box.textContent = "";
    if (!cart || !cart.items || cart.items.length === 0) {
      box.textContent = "Cart is empty.";
      return;
    }
    const hdr = document.createElement("div");
    hdr.style.marginBottom = "8px";
    const strong = document.createElement("strong");
    strong.textContent = cart.restaurant_name || cart.restaurant_id;
    hdr.appendChild(strong);
    box.appendChild(hdr);

    for (const item of cart.items) {
      const row = document.createElement("div");
      row.className = "cart-item";
      row.textContent = `${item.quantity}× ${item.dish_name} (${item.dish_id}) — ₹${item.line_total_rupees}`;
      box.appendChild(row);
    }
    const tot = document.createElement("div");
    tot.style.fontWeight = "700";
    tot.textContent = `Total: ₹${cart.total_rupees} · ETA ~${cart.eta_minutes ?? "?"} min (est.)`;
    box.appendChild(tot);
  }

  function renderPreview(preview) {
    state.pendingPreview = preview;
    const card = $("previewCard");
    if (!preview) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const box = $("previewDetails");
    box.textContent = "";

    const lines = [
      `Restaurant: ${preview.restaurant_name}`,
      `Deliver to: ${preview.delivery_address}`,
      `Total: ₹${preview.total_rupees} (ETA ~${preview.eta_minutes} min est.)`,
      `Confirmation ID: ${preview.confirmation_id}`,
    ];
    for (const line of lines) {
      const p = document.createElement("div");
      p.style.fontSize = "13px";
      p.textContent = line;
      box.appendChild(p);
    }
    if (preview.requires_second_confirmation) {
      const warn = document.createElement("p");
      warn.className = "error-text";
      warn.textContent = (preview.second_confirmation_reasons || []).join(" ");
      box.appendChild(warn);
      $("approveBtn").classList.add("hidden");
      $("secondConfirmBtn").classList.remove("hidden");
    } else {
      $("approveBtn").classList.remove("hidden");
      $("secondConfirmBtn").classList.add("hidden");
    }
  }

  function addTraceEntry(tc) {
    const box = $("toolTrace");
    if (box.textContent === "No tool calls yet.") box.textContent = "";
    const item = document.createElement("div");
    item.className = "trace-item";
    const title = document.createElement("strong");
    title.textContent = tc.tool;
    const args = document.createElement("code");
    args.textContent = `args: ${JSON.stringify(tc.args || {})}`;
    const res = document.createElement("code");
    const ok = tc.result && tc.result.ok !== false ? "ok" : (tc.result && tc.result.error_code) || "error";
    res.textContent = `status: ${ok}`;
    item.appendChild(title);
    item.appendChild(args);
    item.appendChild(res);
    box.prepend(item);
  }

  function renderOrders(orders) {
    const box = $("ordersView");
    box.textContent = "";
    if (!orders || !orders.length) {
      box.textContent = "No orders yet.";
      return;
    }
    for (const o of orders) {
      const card = document.createElement("div");
      card.className = "order-card";
      const top = document.createElement("strong");
      top.textContent = `${o.order_id} · ${o.status}`;
      const detail = document.createElement("div");
      detail.textContent = `${o.restaurant_name} · ₹${o.total_rupees} · ETA ~${o.eta_minutes}m`;
      card.appendChild(top);
      card.appendChild(detail);
      if (o.status === "PLACED" || o.status === "ACCEPTED") {
        const btn = document.createElement("button");
        btn.className = "btn btn-ghost";
        btn.type = "button";
        btn.textContent = "Cancel Order";
        btn.addEventListener("click", async () => {
          await fetch(`/api/orders/${encodeURIComponent(o.order_id)}/cancel`, {
            method: "POST",
            headers: headers(),
          });
          await refreshOrders();
        });
        card.appendChild(btn);
      }
      box.appendChild(card);
    }
  }

  async function refreshState() {
    if (!state.token) return;
    const pr = await fetch("/api/profile", { headers: headers() });
    if (pr.status === 401) {
      state.token = "";
      localStorage.removeItem("twiggy_token");
      renderProfile();
      return;
    }
    state.profile = await pr.json();
    renderProfile();
    const cr = await fetch("/api/cart", { headers: headers() });
    if (cr.ok) renderCart(await cr.json());
    await refreshOrders();
  }

  async function refreshOrders() {
    if (!state.token) return;
    const r = await fetch("/api/orders", { headers: headers() });
    if (r.ok) renderOrders(await r.json());
  }

  async function sendChat(message, extra = {}) {
    if (!state.token) {
      $("authDialog").showModal();
      return;
    }
    appendMessage("user", message);
    const botMsg = appendMessage("assistant", "…");
    $("modelBadge").textContent = "streaming";
    botMsg.textContent = "";

    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({
        message,
        session_id: state.sessionId,
        ...extra,
      }),
    });
    if (!resp.ok || !resp.body) {
      botMsg.textContent = `Request failed (HTTP ${resp.status}).`;
      $("modelBadge").textContent = "error";
      return;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let eventName = "message";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";
      for (const block of parts) {
        let dataLine = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) eventName = line.slice(6).trim();
          if (line.startsWith("data:")) dataLine += line.slice(5).trim();
        }
        if (!dataLine) continue;
        const payload = JSON.parse(dataLine);
        if (eventName === "token") {
          botMsg.textContent += payload.text;
          $("messages").scrollTop = $("messages").scrollHeight;
        } else if (eventName === "tool_call") {
          addTraceEntry(payload);
        } else if (eventName === "cart") {
          renderCart(payload);
        } else if (eventName === "preview") {
          renderPreview(payload);
        } else if (eventName === "order") {
          renderPreview(null);
          await refreshOrders();
        } else if (eventName === "done") {
          $("modelBadge").textContent = `${payload.provider} · ${payload.latency_ms}ms`;
        }
      }
    }
  }

  // Event wiring
  $("chatForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = $("chatInput");
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    await sendChat(msg);
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => sendChat(chip.dataset.prompt || ""));
  });

  $("clearCartBtn").addEventListener("click", async () => {
    if (!state.token) return;
    const r = await fetch("/api/cart", { method: "DELETE", headers: headers() });
    if (r.ok) {
      renderCart(await r.json());
      renderPreview(null);
    }
  });

  $("previewBtn").addEventListener("click", async () => {
    if (!state.token) return;
    const r = await fetch("/api/orders/preview", { method: "POST", headers: headers(), body: "{}" });
    const data = await r.json();
    if (r.ok) {
      renderPreview(data);
    } else {
      appendMessage("assistant", `Preview failed: ${data.message || data.error}`);
    }
  });

  $("approveBtn").addEventListener("click", async () => {
    if (!state.pendingPreview) return;
    await sendChat("yes, place order", {
      approval_confirmation_id: state.pendingPreview.confirmation_id,
      second_confirmation: false,
    });
  });

  $("secondConfirmBtn").addEventListener("click", async () => {
    if (!state.pendingPreview) return;
    await sendChat("yes confirm again, place order", {
      approval_confirmation_id: state.pendingPreview.confirmation_id,
      second_confirmation: true,
    });
  });

  $("refreshOrdersBtn").addEventListener("click", refreshOrders);

  $("authBtn").addEventListener("click", () => $("authDialog").showModal());
  $("authCancelBtn").addEventListener("click", () => $("authDialog").close());

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      tab.classList.add("active");
      state.authMode = tab.dataset.mode;
      $("emailFields").classList.toggle("hidden", state.authMode === "eval");
      $("profileFields").classList.toggle("hidden", state.authMode === "login");
      $("addrWrap").classList.toggle("hidden", state.authMode !== "signup");
      $("authSubmitBtn").textContent =
        state.authMode === "eval" ? "Start Session" : state.authMode === "login" ? "Log in" : "Create Account";
    });
  });

  $("authForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("authError");
    errEl.classList.add("hidden");
    const allergens = $("authAllergens").value
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const budgetVal = $("authBudget").value ? Number($("authBudget").value) : null;

    let url = "/api/eval/token";
    let body = {
      city: $("authCity").value,
      diet: $("authDiet").value,
      allergens,
      budget: budgetVal,
    };
    if (state.authMode === "login") {
      url = "/api/auth/login";
      body = { email: $("authEmail").value, password: $("authPassword").value };
    } else if (state.authMode === "signup") {
      url = "/api/auth/signup";
      body = {
        email: $("authEmail").value,
        password: $("authPassword").value,
        address: $("authAddress").value || "City Center",
        city: $("authCity").value,
        diet: $("authDiet").value,
        allergens,
        budget_rupees: budgetVal,
      };
    }

    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) {
      errEl.textContent = data.message || data.error || "Authentication failed.";
      errEl.classList.remove("hidden");
      return;
    }
    state.token = data.token;
    localStorage.setItem("twiggy_token", state.token);
    $("authDialog").close();
    await refreshState();
  });

  appendMessage(
    "assistant",
    "Welcome to Twiggy Genie! Sign in or start a Quick Guest session to search menus, manage your live cart, and place orders safely with code-enforced guardrails."
  );
  if (state.token) {
    refreshState();
  } else {
    $("authDialog").showModal();
  }
})();
