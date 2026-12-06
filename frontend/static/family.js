import {
  approveSolanaDelegate,
  createMandate,
  decideHitl,
  disputeEscrowSign,
  esc,
  formatTime,
  freezeSolanaWallet,
  gel,
  getMandate,
  getMandateId,
  getSolanaStatus,
  listAudit,
  listCards,
  listHitl,
  listMandates,
  listPayments,
  patchMandate,
  setMandateId,
  submitRefundOrDispute,
  topUpSolana,
} from "/static/api.js";

const I18N = {
  ka: {
    pageTitle: "1nabiji — ოჯახის კაბინეტი",
    familyTitle: "ოჯახის კაბინეტი",
    backToChat: "ყიდვის ჩატი",
    tabLimits: "ლიმიტები",
    tabApprovals: "დადასტურებები",
    tabOrders: "შეკვეთები",
    tabAudit: "აუდიტი",
    tabCategories: "კატეგორიები",
    tabShops: "მაღაზიები",
    tabCard: "ბარათები",
    limitsHeading: "ხარჯვის ლიმიტები",
    limitsSub: "უსაფრთხო წესები მშობლის შეკვეთებისთვის.",
    dailyLimit: "დღიური ლიმიტი",
    dailyLimitHint: "მაქსიმალური ხარჯი დღეში",
    autoLimit: "ავტო-დადასტურება",
    autoLimitHint: "ამ თანხის ზემოთ საჭიროა თქვენი თანხმობა",
    ordersPerDay: "შეკვეთები დღეში",
    ordersPerDayHint: "შეკვეთების მაქსიმალური რაოდენობა",
    refundCap: "ავტო-დაბრუნების ლიმიტი",
    refundCapHint: "მაქსიმალური თანხა ავტომატური დაბრუნებისთვის",
    payRailLabel: "გადახდის მეთოდი",
    payRailHint: "საბანკო ბარათი ან საოჯახო ანგარიში (Solana Devnet USDC)",
    railOptionCard: "საბანკო ბარათი (TBC)",
    railOptionFamily: "საოჯახო ანგარიში (Solana USDC)",
    openDispute: "დავის გახსნა",
    disputeTitle: "დავის გახსნა და დაბრუნება",
    disputeOrderLabel: "შეკვეთის ნომერი",
    disputeAmountLabel: "დაბრუნების თანხა (₾)",
    disputeNoteLabel: "რა პრობლემაა?",
    disputePhotoLabel: "ფოტო (არასავალდებულო)",
    disputeSubmit: "დავის გაგზავნა",
    disputeSending: "მოწმდება…",
    signEscrowDispute: "ხელმოწერა 2-of-3 (Child + Guard)",
    back: "უკან",
    approvalsHeading: "ელოდება დადასტურებას",
    approvalsSub: "შეკვეთები, რომლებმაც გადააჭარბა ავტო-ლიმიტს.",
    ordersHeading: "შეკვეთების ისტორია",
    ordersSub: "გადახდილი შეკვეთები და დაბრუნებები.",
    categoriesHeading: "აკრძალული კატეგორიები",
    categoriesSub: "მონიშნული კატეგორიები იბლოკება გადახდამდე.",
    shopsHeading: "ნებადართული მაღაზიები",
    shopsSub: "მინიმუმ ერთი მაღაზია უნდა იყოს არჩეული.",
    cardHeading: "საბანკო ბარათები",
    cardSub: "ნაჩვენებია მხოლოდ ბოლო 4 ციფრი (Sandbox).",
    approve: "დადასტურება",
    decline: "უარყოფა",
    saved: "შენახულია",
    emptyApprovals: "მოთხოვნები არ არის.",
    emptyOrders: "შეკვეთები ჯერ არ არის.",
    emptyCards: "ბარათები ჯერ არ არის დამატებული.",
    unfreezeBtn: "ლიმიტის გაცემა (25 USDC)",
    freezeBtn: "გაყინვა (Freeze)",
    auditHeading: "აუდიტი და უსაფრთხოება",
    auditSub: "დაბლოკილი შეტევები და SHA-256 აუდიტის ჯაჭვი.",
    auditIntact: "აუდიტის ჯაჭვი მთელია ✅",
    auditBroken: "აუდიტის ჯაჭვი დარღვეულია ❌",
    blockedLabel: (n) => `დაბლოკილი შეტევა: ${n}`,
    walletFrozen: "ანგარიში გაყინულია",
    walletActive: "ანგარიში აქტიურია",
    delegateLimit: "დელეგატის ლიმიტი",
  },
  ru: {
    pageTitle: "1nabiji — Кабинет семьи",
    familyTitle: "Кабинет семьи",
    backToChat: "Чат покупок",
    tabLimits: "Лимиты",
    tabApprovals: "Подтверждения",
    tabOrders: "Заказы",
    tabAudit: "Аудит",
    tabCategories: "Категории",
    tabShops: "Магазины",
    tabCard: "Карты",
    limitsHeading: "Лимиты расходов",
    limitsSub: "Настройте безопасные правила покупок. Изменения применяются сразу.",
    dailyLimit: "Дневной лимит",
    dailyLimitHint: "Максимум расходов за сутки",
    autoLimit: "Авто-одобрение заказа",
    autoLimitHint: "Выше этой суммы потребуется ваше подтверждение",
    ordersPerDay: "Заказов в день",
    ordersPerDayHint: "Максимальное количество заказов в сутки",
    refundCap: "Лимит авто-возврата",
    refundCapHint: "Максимальный возврат без ручной проверки",
    payRailLabel: "Способ оплаты по умолчанию",
    payRailHint: "Банковская карта или семейный счёт (Solana Devnet USDC)",
    railOptionCard: "Банковская карта (TBC)",
    railOptionFamily: "Семейный счёт (Solana USDC)",
    openDispute: "Открыть спор",
    disputeTitle: "Открытие спора и возврат",
    disputeOrderLabel: "Номер заказа",
    disputeAmountLabel: "Сумма возврата (₾)",
    disputeNoteLabel: "В чём проблема?",
    disputePhotoLabel: "Фото (необязательно)",
    disputeSubmit: "Отправить спор",
    disputeSending: "Проверяем…",
    signEscrowDispute: "Подписать спор 2-of-3 (Child + Guard)",
    back: "Назад",
    approvalsHeading: "Ожидают подтверждения",
    approvalsSub: "Заказы, превысившие лимит автоматической оплаты.",
    ordersHeading: "История заказов",
    ordersSub: "Все оплаченные заказы и возвраты.",
    categoriesHeading: "Запрещённые категории",
    categoriesSub: "Отмеченные категории блокируются системой контроля до оплаты.",
    shopsHeading: "Разрешённые магазины",
    shopsSub: "Должен остаться хотя бы один активный магазин.",
    cardHeading: "Платёжные карты",
    cardSub: "Показываются только последние 4 цифры привязанных карт (Sandbox).",
    approve: "Одобрить",
    decline: "Отклонить",
    saved: "Сохранено",
    emptyApprovals: "Нет запросов, ожидающих подтверждения.",
    emptyOrders: "Заказов пока нет.",
    emptyCards: "Привязанных карт пока нет.",
    unfreezeBtn: "Выдать лимит (25 USDC)",
    freezeBtn: "Заморозить (Freeze)",
    auditHeading: "Аудит и безопасность",
    auditSub: "Заблокированные атаки и целостность SHA-256 цепочки.",
    auditIntact: "Хэш-цепочка аудита цела ✅",
    auditBroken: "Цепочка аудита нарушена ❌",
    blockedLabel: (n) => `Заблокировано атак: ${n}`,
    walletFrozen: "Счёт заморожен",
    walletActive: "Счёт активен",
    delegateLimit: "Лимит делегата",
  },
  en: {
    pageTitle: "1nabiji — Family Panel",
    familyTitle: "Family panel",
    backToChat: "Shopping chat",
    tabLimits: "Limits",
    tabApprovals: "Approvals",
    tabOrders: "Orders",
    tabAudit: "Audit",
    tabCategories: "Categories",
    tabShops: "Shops",
    tabCard: "Cards",
    limitsHeading: "Spending limits",
    limitsSub: "Configure safe spending rules. Changes apply immediately.",
    dailyLimit: "Daily limit",
    dailyLimitHint: "Total allowed per day",
    autoLimit: "Automatic approval",
    autoLimitHint: "Orders above this require your approval",
    ordersPerDay: "Orders per day",
    ordersPerDayHint: "Maximum number of orders per day",
    refundCap: "Auto-refund cap",
    refundCapHint: "Maximum automatic refund without manual review",
    payRailLabel: "Default payment rail",
    payRailHint: "Bank card or Family account (Solana Devnet USDC)",
    railOptionCard: "Bank card (TBC)",
    railOptionFamily: "Family account (Solana USDC)",
    openDispute: "Open dispute",
    disputeTitle: "Open dispute & refund",
    disputeOrderLabel: "Order ID",
    disputeAmountLabel: "Refund amount (₾)",
    disputeNoteLabel: "What went wrong?",
    disputePhotoLabel: "Photo (optional)",
    disputeSubmit: "Submit dispute",
    disputeSending: "Checking…",
    signEscrowDispute: "Sign dispute 2-of-3 (Child + Guard)",
    back: "Back",
    approvalsHeading: "Waiting for approval",
    approvalsSub: "Orders that exceeded the automatic limit.",
    ordersHeading: "Order history",
    ordersSub: "Completed payments and refunds.",
    categoriesHeading: "Blocked categories",
    categoriesSub: "Selected categories are blocked before checkout.",
    shopsHeading: "Allowed shops",
    shopsSub: "At least one shop must remain active.",
    cardHeading: "Payment cards",
    cardSub: "Only last 4 digits are displayed (Sandbox).",
    approve: "Approve",
    decline: "Decline",
    saved: "Saved",
    emptyApprovals: "No pending approvals.",
    emptyOrders: "No orders yet.",
    emptyCards: "No saved cards yet.",
    unfreezeBtn: "Approve limit (25 USDC)",
    freezeBtn: "Emergency Freeze",
    auditHeading: "Audit & Security",
    auditSub: "Blocked attacks and SHA-256 audit hash chain.",
    auditIntact: "Audit chain intact ✅",
    auditBroken: "Audit chain tampered ❌",
    blockedLabel: (n) => `Blocked attacks: ${n}`,
    walletFrozen: "Wallet frozen",
    walletActive: "Wallet active",
    delegateLimit: "Delegate allowance",
  },
};

const ALL_CATEGORIES = ["alcohol", "tobacco", "gift_card", "electronics", "pharmacy"];
const ALL_SHOPS = ["carrefour_ge", "goodwill_ge", "agrohub_ge", "wolt_market_ge", "2nabiji_ge"];

let lang = localStorage.getItem("1nabiji_lang");
if (!I18N[lang]) lang = "ka";

let mandate = null;
const el = (id) => document.getElementById(id);
const tr = () => I18N[lang] || I18N.ru;

function toast(msg, ms = 2600) {
  const n = el("toast");
  n.textContent = msg;
  n.classList.remove("hidden");
  clearTimeout(n._t);
  n._t = setTimeout(() => n.classList.add("hidden"), ms);
}

function applyLanguage() {
  const dict = tr();
  document.documentElement.lang = lang;
  document.title = dict.pageTitle;
  el("langSelect").value = lang;
  localStorage.setItem("1nabiji_lang", lang);
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    const k = node.dataset.i18n;
    if (dict[k]) node.textContent = dict[k];
  });
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("on", b.dataset.tab === tabName);
  });
  document.querySelectorAll("[data-panel]").forEach((p) => {
    p.classList.toggle("hidden", p.dataset.panel !== tabName);
  });
  if (tabName === "limits") { loadMandate(); loadWalletStatus(); }
  if (tabName === "orders") loadOrders();
  if (tabName === "approvals") loadApprovals();
  if (tabName === "audit") loadAudit();
  if (tabName === "card") loadCards();
}

async function loadWalletStatus() {
  const res = await getSolanaStatus();
  if (!res.ok || !res.data) return;
  const w = res.data;
  const gelEq = Number(w.gel_equivalent ?? 0).toFixed(2);
  const usdc = Number(w.usdc_balance ?? 0).toFixed(2);
  el("walletGel").textContent = `${gelEq} ₾ (${usdc} USDC)`;
  const stateTxt = w.frozen ? tr().walletFrozen : tr().walletActive;
  const allowTxt = `${tr().delegateLimit}: ${Number(w.delegated_allowance_usdc ?? 0).toFixed(2)} USDC (${Number(w.delegated_allowance_gel ?? 0).toFixed(2)} ₾)`;
  el("walletSub").textContent = `${stateTxt} · ${allowTxt}`;
  el("walletMeta").innerHTML = w.owner_explorer_url
    ? `Owner: <span class="mono">${esc(w.child_owner_pubkey)}</span> · <a href="${esc(w.owner_explorer_url)}" target="_blank" rel="noopener">Solana Explorer ↗</a>`
    : `Owner: <span class="mono">${esc(w.child_owner_pubkey || "")}</span>`;
}

async function loadMandate() {
  const id = getMandateId();
  if (id) {
    const res = await getMandate(id);
    if (res.ok && res.data) {
      mandate = res.data;
      renderMandate();
      return;
    }
  }
  const listed = await listMandates(1);
  const newest = Array.isArray(listed.data) ? listed.data[0] : null;
  if (newest?.mandate_id) {
    setMandateId(newest.mandate_id);
    mandate = newest;
    renderMandate();
    return;
  }
  const created = await createMandate({});
  if (created.ok && created.data?.mandate_id) {
    setMandateId(created.data.mandate_id);
    mandate = created.data;
    renderMandate();
  }
}

function renderMandate() {
  if (!mandate) return;
  el("v-daily").textContent = gel(mandate.daily_limit_gel);
  el("v-auto").textContent = gel(mandate.per_order_auto_limit_gel);
  el("v-orders").textContent = String(mandate.max_orders_per_day ?? 2);
  el("v-refund").textContent = gel(mandate.auto_refund_limit_gel);
  el("railSelect").value = mandate.payment_rail || "tbc_sandbox_gel";
  el("limitsNote").textContent = `Mandate ID: ${mandate.mandate_id} · Rail: ${mandate.payment_rail || "tbc_sandbox_gel"}`;

  // Categories
  const blocked = new Set(mandate.categories_blocked || []);
  const catWrap = el("catChips");
  catWrap.innerHTML = "";
  for (const cat of ALL_CATEGORIES) {
    const btn = document.createElement("button");
    btn.className = "toggle-chip" + (blocked.has(cat) ? " blocked" : "");
    btn.textContent = (blocked.has(cat) ? "✕ " : "") + cat;
    btn.addEventListener("click", async () => {
      if (blocked.has(cat)) blocked.delete(cat);
      else blocked.add(cat);
      await savePatch({ categories_blocked: Array.from(blocked) });
    });
    catWrap.appendChild(btn);
  }

  // Shops
  const shops = new Set(mandate.merchants_allowed || ALL_SHOPS);
  const shopWrap = el("shopChips");
  shopWrap.innerHTML = "";
  for (const s of ALL_SHOPS) {
    const btn = document.createElement("button");
    btn.className = "toggle-chip" + (shops.has(s) ? " active" : "");
    btn.textContent = s.replace(/_ge$/, "").replace(/_/g, " ");
    btn.addEventListener("click", async () => {
      if (shops.has(s) && shops.size <= 1) return;
      if (shops.has(s)) shops.delete(s);
      else shops.add(s);
      await savePatch({ merchants_allowed: Array.from(shops) });
    });
    shopWrap.appendChild(btn);
  }
}

async function savePatch(patch) {
  if (!mandate?.mandate_id) return;
  const res = await patchMandate(mandate.mandate_id, patch);
  if (res.ok && res.data) {
    mandate = res.data;
    renderMandate();
    toast(tr().saved);
  } else {
    toast("Error updating mandate");
  }
}

let lastHitlFingerprint = "";
let hitlInFlight = false;

async function loadApprovals(force = false) {
  if (hitlInFlight && !force) return;
  const res = await listHitl(25);
  const wrap = el("approvalsList");
  const items = res.ok && Array.isArray(res.data) ? res.data : (res.data?.requests || []);
  const pendingCount = items.filter((i) => String(i.status || "PENDING").toUpperCase() === "PENDING").length;
  const badge = el("hitlBadge");
  if (badge) {
    badge.textContent = String(pendingCount);
    badge.classList.toggle("hidden", pendingCount === 0);
  }
  const fp = items.map((i) => `${i.hitl_id || i.id}:${i.status}`).join("|");
  if (!force && fp === lastHitlFingerprint && wrap.children.length > 0) return;
  lastHitlFingerprint = fp;

  wrap.innerHTML = "";
  if (!items.length) {
    wrap.innerHTML = `<div class="setting-hint">${esc(tr().emptyApprovals)}</div>`;
    return;
  }
  for (const item of items) {
    const id = item.hitl_id || item.request_id || item.id;
    const status = String(item.status || "PENDING");
    const pending = status.toUpperCase() === "PENDING";
    const cm = item.request?.cart_mandate || {};
    const total = Number(item.canonical_total_gel ?? item.amount_gel ?? item.total_gel ?? cm.total_gel ?? 0);
    const venue = cm.venue_name ? `${cm.venue_name} · ` : "";
    const itemsSummary = Array.isArray(cm.items) && cm.items.length
      ? cm.items.map((it) => `${(lang === "ka" ? it.name?.ka : it.name?.en) || it.name?.en || it.item_id} × ${it.quantity}`).join(", ")
      : "";
    const card = document.createElement("div");
    card.className = "list-card";
    card.innerHTML = `
      <div class="list-card-info">
        <strong>${esc(venue)}${gel(total)} <span class="mono" style="font-size:12px;color:var(--ink-muted)">(${esc(id)})</span></strong>
        ${itemsSummary ? `<span style="color:var(--ink)">${esc(itemsSummary)}</span>` : ""}
        <span>${esc(status)} · ${esc(formatTime(item.created_at))}</span>
      </div>
      <div class="basket-actions">
        ${pending ? `
          <button class="btn btn-primary" data-act="approve">${esc(tr().approve)}</button>
          <button class="btn btn-danger-outline" data-act="decline">${esc(tr().decline)}</button>
        ` : `<span class="status-tag ended">${esc(status)}</span>`}
      </div>
    `;
    if (pending) {
      const appBtn = card.querySelector('[data-act="approve"]');
      const decBtn = card.querySelector('[data-act="decline"]');
      const runDecision = async (approve) => {
        hitlInFlight = true;
        appBtn.disabled = true;
        decBtn.disabled = true;
        try {
          const r = await decideHitl(id, { approve, biometricVerified: approve });
          if (r.ok) {
            toast(tr().saved);
          } else {
            const msg = r.error?.detail || r.data?.detail || r.data?.reason || "Error";
            toast(String(msg).slice(0, 90), 4500);
          }
        } finally {
          hitlInFlight = false;
          await loadApprovals(true);
        }
      };
      appBtn.addEventListener("click", () => runDecision(true));
      decBtn.addEventListener("click", () => runDecision(false));
    }
    wrap.appendChild(card);
  }
}

async function loadOrders() {
  const [paysRes, auditRes] = await Promise.all([listPayments(25), listAudit(25)]);
  const wrap = el("ordersList");
  wrap.innerHTML = "";
  const payments = paysRes.ok && Array.isArray(paysRes.data?.payments) ? paysRes.data.payments : [];
  const refunds = paysRes.ok && Array.isArray(paysRes.data?.refunds) ? paysRes.data.refunds : [];
  const refundedOrderIds = new Set(
    refunds.filter((rf) => rf.status === "Succeeded" || rf.status === "Refunded").map((rf) => rf.order_id)
  );
  if (!payments.length) {
    const entries = auditRes.ok && Array.isArray(auditRes.data?.entries) ? auditRes.data.entries : [];
    if (!entries.length) {
      wrap.innerHTML = `<div class="setting-hint">${esc(tr().emptyOrders)}</div>`;
      return;
    }
    for (const r of entries.slice(0, 12)) {
      const card = document.createElement("div");
      card.className = "list-card";
      card.innerHTML = `
        <div class="list-card-info">
          <strong>${esc(r.action)} · ${esc(r.decision)}</strong>
          <span>${esc(r.actor)} · ${esc(formatTime(r.timestamp || r.created_at))}</span>
        </div>
      `;
      wrap.appendChild(card);
    }
    return;
  }

  for (const p of payments) {
    const card = document.createElement("div");
    card.className = "list-card";
    const alreadyRefunded = refundedOrderIds.has(p.order_id) || p.status === "Refunded";
    const canDispute = p.status === "Succeeded" && !alreadyRefunded;
    const expUrl = p.solana_explorer_url || p.explorer_url;
    card.innerHTML = `
      <div class="list-card-info">
        <strong>${esc(p.order_id || p.pay_id)}</strong>
        <span>${esc(p.status)} · ${esc(p.payment_rail || "tbc")} · ${esc(formatTime(p.created_at))}${expUrl ? ` · <a href="${esc(expUrl)}" target="_blank" rel="noopener">Explorer ↗</a>` : ""}</span>
      </div>
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        <div class="mono" style="font-weight:700">${gel(p.amount_gel)}</div>
        ${canDispute ? `<button class="btn" data-dispute-order="${esc(p.order_id || "")}">${esc(tr().openDispute)}</button>` : ""}
        ${alreadyRefunded ? `<span class="status-tag ended">Refunded</span>` : ""}
      </div>
    `;
    if (canDispute) {
      card.querySelector("[data-dispute-order]").addEventListener("click", () => {
        openDisputeModal(p);
      });
    }
    wrap.appendChild(card);
  }
}

let activeDisputePayment = null;

function readFileAsBase64(file) {
  return new Promise((resolve) => {
    if (!file) return resolve({ base64: "", mime: "image/png" });
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || "");
      const idx = result.indexOf(",");
      resolve({
        base64: idx >= 0 ? result.slice(idx + 1) : result,
        mime: file.type || "image/png",
      });
    };
    reader.onerror = () => resolve({ base64: "", mime: "image/png" });
    reader.readAsDataURL(file);
  });
}

function openDisputeModal(p) {
  activeDisputePayment = p;
  el("disputeOrderInput").value = p.order_id || p.pay_id || "";
  el("disputeAmountInput").value = p.amount_gel ? Number(p.amount_gel).toFixed(2) : "";
  el("disputeNoteInput").value = "";
  el("disputeFileInput").value = "";
  el("disputeResultBox").className = "dispute-result hidden";
  el("disputeResultBox").innerHTML = "";
  el("disputeSubmitBtn").disabled = false;
  el("disputeSubmitBtn").textContent = tr().disputeSubmit;
  el("disputeModal").classList.remove("hidden");
}

function closeDisputeModal() {
  el("disputeModal").classList.add("hidden");
}

async function submitDispute() {
  if (!activeDisputePayment) return;
  const orderId = el("disputeOrderInput").value.trim();
  const amount = Number(el("disputeAmountInput").value);
  const note = el("disputeNoteInput").value.trim();
  if (!orderId || !amount || amount <= 0) return;

  el("disputeSubmitBtn").disabled = true;
  el("disputeSubmitBtn").textContent = tr().disputeSending;
  const file = el("disputeFileInput").files?.[0] || null;
  const img = await readFileAsBase64(file);

  const res = await submitRefundOrDispute({
    order_id: orderId,
    pay_id: activeDisputePayment.pay_id || null,
    mandate_id: mandate?.mandate_id || getMandateId() || "m_default",
    requested_refund_gel: amount,
    image_base64: img.base64,
    image_mime: img.mime,
    user_note: note || "Defect reported from Family panel",
    execute_refund: true,
  });

  const box = el("disputeResultBox");
  if (!res.ok || !res.data) {
    el("disputeSubmitBtn").disabled = false;
    el("disputeSubmitBtn").textContent = tr().disputeSubmit;
    box.className = "dispute-result err";
    box.textContent = "Error submitting dispute";
    return;
  }

  const d = res.data;
  const dec = String(d.policy_decision || "");
  const isFinal = dec.includes("APPROV") || dec.includes("REFUND") || dec.includes("EXECUTED") || (d.blocked_rules || []).some((r) => String(r).includes("duplicate_refund"));
  if (isFinal) {
    el("disputeSubmitBtn").disabled = true;
    el("disputeSubmitBtn").textContent = dec;
  } else {
    el("disputeSubmitBtn").disabled = false;
    el("disputeSubmitBtn").textContent = tr().disputeSubmit;
  }
  const tone = dec.includes("APPROV") || dec.includes("REFUND") ? "ok" : dec.includes("BLOCK") ? "err" : "warn";
  box.className = `dispute-result ${tone}`;
  const summary = lang === "ka" ? (d.vision_verdict?.summary_ka || d.reason) : d.reason;
  box.innerHTML = `
    <strong>${esc(dec)}</strong>
    <span>${esc(summary || "")}</span>
    ${d.dispute_dossier?.dispute_id ? `<span class="mono">Dispute ID: ${esc(d.dispute_dossier.dispute_id)}</span>` : ""}
  `;

  if (d.dispute_dossier || activeDisputePayment.payment_rail === "solana_x402_escrow") {
    const signBtn = document.createElement("button");
    signBtn.className = "btn btn-primary";
    signBtn.style.marginTop = "6px";
    signBtn.textContent = tr().signEscrowDispute;
    signBtn.addEventListener("click", async () => {
      signBtn.disabled = true;
      const usdc = Math.max(0.01, Number((amount / 2.6).toFixed(4)));
      const sr = await disputeEscrowSign({
        order_id: orderId,
        refund_id: d.dispute_dossier?.dispute_id || `disp_${Date.now()}`,
        amount_usdc: usdc,
        signer_roles: ["child", "guard"],
      });
      toast(sr.ok ? tr().saved : "Escrow sign error");
      if (sr.ok && sr.data?.explorer_url) {
        box.innerHTML += `<a href="${esc(sr.data.explorer_url)}" target="_blank" rel="noopener">Solana Explorer ↗</a>`;
      }
      loadOrders();
    });
    box.appendChild(signBtn);
  }

  loadOrders();
}

async function loadAudit() {
  const res = await listAudit(40);
  const banner = el("auditBanner");
  const wrap = el("auditList");
  wrap.innerHTML = "";
  if (!res.ok || !res.data) {
    banner.className = "audit-banner err";
    banner.textContent = "Failed to load audit log";
    return;
  }
  const intact = Boolean(res.data.chain?.ok);
  const blockedCount = Number(res.data.blocked_count ?? 0);
  banner.className = `audit-banner ${intact ? "ok" : "err"}`;
  banner.innerHTML = `
    <span>${esc(intact ? tr().auditIntact : tr().auditBroken)}</span>
    <span>${esc(tr().blockedLabel(blockedCount))}</span>
  `;

  const entries = Array.isArray(res.data.entries) ? res.data.entries : [];
  for (const r of entries.slice(0, 25)) {
    const card = document.createElement("div");
    card.className = "list-card";
    const det = r.details || {};
    const reason = det.reason ? ` · ${String(det.reason).slice(0, 80)}` : "";
    card.innerHTML = `
      <div class="list-card-info">
        <strong>${esc(r.action)} · ${esc(r.decision)}</strong>
        <span>${esc(r.actor)}${esc(reason)} · ${esc(formatTime(r.timestamp || r.created_at))}</span>
      </div>
      <span class="mono" style="font-size:11.5px;color:var(--ink-muted)">${esc(String(r.entry_hash || "").slice(0, 12))}</span>
    `;
    wrap.appendChild(card);
  }
}

async function loadCards() {
  const res = await listCards();
  const wrap = el("cardsList");
  wrap.innerHTML = "";
  const cards = res.ok && Array.isArray(res.data?.cards) ? res.data.cards : (Array.isArray(res.data) ? res.data : []);
  if (!cards.length) {
    wrap.innerHTML = `<div class="setting-hint">${esc(tr().emptyCards)}</div>`;
    return;
  }
  for (const c of cards) {
    const card = document.createElement("div");
    card.className = "list-card";
    card.innerHTML = `
      <div class="list-card-info">
        <strong>${esc(c.brand || "Card")} •••• ${esc(c.last4 || "0000")}</strong>
        <span>${esc(c.provider || "Sandbox")} · ${esc(c.status || "active")}</span>
      </div>
    `;
    wrap.appendChild(card);
  }
}

/* --- Events ------------------------------------------------------------- */

el("langSelect").addEventListener("change", (e) => {
  lang = e.target.value;
  if (window.Telegram?.WebApp) {
  try {
    window.Telegram.WebApp.ready();
    window.Telegram.WebApp.expand();
  } catch {}
}

applyLanguage();
  loadWalletStatus();
});

el("topUp25Btn").addEventListener("click", async () => {
  const r = await topUpSolana(25);
  toast(r.ok ? tr().saved : "Error");
  loadWalletStatus();
});

el("topUp50Btn").addEventListener("click", async () => {
  const r = await topUpSolana(50);
  toast(r.ok ? tr().saved : "Error");
  loadWalletStatus();
});

el("approveDelegateBtn").addEventListener("click", async () => {
  const r = await approveSolanaDelegate(25);
  toast(r.ok ? tr().saved : "Error");
  loadWalletStatus();
});

el("freezeWalletBtn").addEventListener("click", async () => {
  const r = await freezeSolanaWallet();
  toast(r.ok ? tr().saved : "Error");
  loadWalletStatus();
});

el("closeDisputeModalBtn").addEventListener("click", closeDisputeModal);
el("disputeCancelBtn").addEventListener("click", closeDisputeModal);
el("disputeModal").addEventListener("click", (e) => {
  if (e.target === el("disputeModal")) closeDisputeModal();
});
el("disputeSubmitBtn").addEventListener("click", submitDispute);

el("railSelect").addEventListener("change", async (e) => {
  const nextRail = e.target.value;
  localStorage.setItem("1nabiji_pay_rail", nextRail);
  await savePatch({ payment_rail: nextRail });
});

el("tabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab-btn");
  if (btn) switchTab(btn.dataset.tab);
});

document.querySelectorAll("[data-step]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    if (!mandate) return;
    const field = btn.dataset.step;
    const delta = Number(btn.dataset.delta);
    const min = field === "max_orders_per_day" ? 1 : 5;
    const next = Math.max(min, Number(mandate[field] ?? 0) + delta);
    await savePatch({ [field]: next });
  });
});

if (window.Telegram?.WebApp) {
  try {
    window.Telegram.WebApp.ready();
    window.Telegram.WebApp.expand();
  } catch {}
}

applyLanguage();
loadMandate();
loadWalletStatus();
loadApprovals();
setInterval(loadApprovals, 4000);
if (window.location.hash === "#approvals") switchTab("approvals");
