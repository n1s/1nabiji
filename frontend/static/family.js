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
  listAuditFriendly,
  listCards,
  listHitl,
  listMandates,
  listPayments,
  patchMandate,
  setMandateId,
  submitRefundOrDispute,
  topUpSolana,
} from "/static/api.js?v=20261206_3";

const I18N = {
  ka: {
    pageTitle: "1nabiji — ოჯახის კაბინეტი",
    familyTitle: "ოჯახის კაბინეტი",
    backToChat: "ყიდვის ჩატი",
    tabLimits: "ლიმიტები",
    tabApprovals: "დადასტურებები",
    tabOrders: "შეკვეთები",
    tabAudit: "უსაფრთხოება",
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
    payRailHint: "აირჩიეთ ძირითადი გადახდის საშუალება",
    railOptionCard: "საბანკო ბარათი",
    railOptionFamily: "საოჯახო ანგარიში",
    topUpSmall: "+ 65 ₾",
    topUpBig: "+ 130 ₾",
    openDispute: "დავის გახსნა",
    disputeTitle: "დავის გახსნა და დაბრუნება",
    disputeOrderLabel: "შეკვეთის ნომერი",
    disputeAmountLabel: "დაბრუნების თანხა (₾)",
    disputeNoteLabel: "რა პრობლემაა?",
    disputePhotoLabel: "ფოტო (არასავალდებულო)",
    disputeSubmit: "დავის გაგზავნა",
    disputeSending: "მოწმდება…",
    signEscrowDispute: "ხელმოწერა და დაბრუნება",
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
    cardSub: "ნაჩვენებია მხოლოდ მიბმული ბარათის ბოლო 4 ციფრი.",
    approve: "დადასტურება",
    decline: "უარყოფა",
    saved: "შენახულია",
    emptyApprovals: "მოთხოვნები არ არის.",
    emptyOrders: "შეკვეთები ჯერ არ არის.",
    emptyCards: "ბარათები ჯერ არ არის დამატებული.",
    unfreezeBtn: "განბლოკვა",
    freezeBtn: "გაყინვა",
    auditHeading: "უსაფრთხოების ჟურნალი",
    auditSub: "შემოწმებული ოპერაციები და დაბლოკილი მცდელობები.",
    auditIntact: "ყველა ოპერაცია დაცულია ✅",
    auditBroken: "საჭიროებს შემოწმებას ⚠️",
    blockedLabel: (n) => `დაბლოკილი მცდელობა: ${n}`,
    walletFrozen: "ანგარიში გაყინულია",
    walletActive: "ანგარიში აქტიურია",
    delegateLimit: "ხელმისაწვდომი ლიმიტი",
    stPending: "ელოდება დადასტურებას",
    stApproved: "დადასტურებულია",
    stDeclined: "უარყოფილია",
    stPaid: "გადახდილია",
    stRefunded: "დაბრუნებულია",
    receiptLink: "ქვითარი ↗",
    cardActive: "აქტიური",
    bioOnlyTg: "დადასტურება თითის ანაბეჭდით მუშაობს მხოლოდ Telegram Mini App-ში.",
    bioCancelled: "ბიომეტრიული შემოწმება გაუქმდა ან ვერ მოხერხდა.",
    bioPrompt: (amt) => `დაადასტურეთ შეკვეთა: ${amt}`,
  },
  ru: {
    pageTitle: "1nabiji — Кабинет семьи",
    familyTitle: "Кабинет семьи",
    backToChat: "Чат покупок",
    tabLimits: "Лимиты",
    tabApprovals: "Подтверждения",
    tabOrders: "Заказы",
    tabAudit: "Безопасность",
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
    payRailHint: "Выберите основной способ оплаты",
    railOptionCard: "Банковская карта",
    railOptionFamily: "Семейный счёт",
    topUpSmall: "+ 65 ₾",
    topUpBig: "+ 130 ₾",
    openDispute: "Открыть спор",
    disputeTitle: "Открытие спора и возврат",
    disputeOrderLabel: "Номер заказа",
    disputeAmountLabel: "Сумма возврата (₾)",
    disputeNoteLabel: "В чём проблема?",
    disputePhotoLabel: "Фото (необязательно)",
    disputeSubmit: "Отправить спор",
    disputeSending: "Проверяем…",
    signEscrowDispute: "Подтвердить возврат",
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
    cardSub: "Показываются только последние 4 цифры привязанных карт.",
    approve: "Одобрить",
    decline: "Отклонить",
    saved: "Сохранено",
    emptyApprovals: "Нет запросов, ожидающих подтверждения.",
    emptyOrders: "Заказов пока нет.",
    emptyCards: "Привязанных карт пока нет.",
    unfreezeBtn: "Разморозить",
    freezeBtn: "Заморозить",
    auditHeading: "Журнал безопасности",
    auditSub: "Проверенные операции и остановленные попытки.",
    auditIntact: "Все операции защищены ✅",
    auditBroken: "Требуется проверка журнала ⚠️",
    blockedLabel: (n) => `Остановлено попыток: ${n}`,
    walletFrozen: "Счёт заморожен",
    walletActive: "Счёт активен",
    delegateLimit: "Доступный лимит",
    stPending: "Ожидает подтверждения",
    stApproved: "Одобрено",
    stDeclined: "Отклонено",
    stPaid: "Оплачено",
    stRefunded: "Возвращён",
    receiptLink: "Квитанция ↗",
    cardActive: "Активна",
    bioOnlyTg: "Подтверждение отпечатком пальца доступно только в Telegram Mini App.",
    bioCancelled: "Проверка отпечатка отменена или не пройдена.",
    bioPrompt: (amt) => `Подтвердите заказ на ${amt}`,
  },
  en: {
    pageTitle: "1nabiji — Family Panel",
    familyTitle: "Family panel",
    backToChat: "Shopping chat",
    tabLimits: "Limits",
    tabApprovals: "Approvals",
    tabOrders: "Orders",
    tabAudit: "Security",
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
    payRailLabel: "Default payment method",
    payRailHint: "Choose your primary payment method",
    railOptionCard: "Bank card",
    railOptionFamily: "Family account",
    topUpSmall: "+ 65 ₾",
    topUpBig: "+ 130 ₾",
    openDispute: "Open dispute",
    disputeTitle: "Open dispute & refund",
    disputeOrderLabel: "Order ID",
    disputeAmountLabel: "Refund amount (₾)",
    disputeNoteLabel: "What went wrong?",
    disputePhotoLabel: "Photo (optional)",
    disputeSubmit: "Submit dispute",
    disputeSending: "Checking…",
    signEscrowDispute: "Confirm refund",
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
    cardSub: "Only the last 4 digits of linked cards are shown.",
    approve: "Approve",
    decline: "Decline",
    saved: "Saved",
    emptyApprovals: "No pending approvals.",
    emptyOrders: "No orders yet.",
    emptyCards: "No saved cards yet.",
    unfreezeBtn: "Unfreeze",
    freezeBtn: "Freeze",
    auditHeading: "Security log",
    auditSub: "Verified activity and stopped attempts.",
    auditIntact: "All activity verified ✅",
    auditBroken: "Needs attention ⚠️",
    blockedLabel: (n) => `Stopped attempts: ${n}`,
    walletFrozen: "Account frozen",
    walletActive: "Account active",
    delegateLimit: "Available limit",
    stPending: "Waiting for approval",
    stApproved: "Approved",
    stDeclined: "Declined",
    stPaid: "Paid",
    stRefunded: "Refunded",
    receiptLink: "Receipt ↗",
    cardActive: "Active",
    bioOnlyTg: "Fingerprint approval is only available inside the Telegram Mini App.",
    bioCancelled: "Biometric verification was cancelled or failed.",
    bioPrompt: (amt) => `Approve order for ${amt}`,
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

const CATEGORY_NAMES = {
  ka: { alcohol: "ალკოჰოლი", tobacco: "თამბაქო", gift_card: "სასაჩუქრე ბარათები", electronics: "ელექტრონიკა", pharmacy: "აფთიაქი" },
  ru: { alcohol: "Алкоголь", tobacco: "Табак", gift_card: "Подарочные карты", electronics: "Электроника", pharmacy: "Аптека" },
  en: { alcohol: "Alcohol", tobacco: "Tobacco", gift_card: "Gift cards", electronics: "Electronics", pharmacy: "Pharmacy" },
};

const SHOP_NAMES = {
  carrefour_ge: "Carrefour",
  goodwill_ge: "Goodwill",
  agrohub_ge: "Agrohub",
  wolt_market_ge: "Wolt Market",
  "2nabiji_ge": "2Nabiji",
};

function catLabel(c) {
  return (CATEGORY_NAMES[lang] && CATEGORY_NAMES[lang][c]) || c;
}

function shopLabel(s) {
  return SHOP_NAMES[s] || s.replace(/_ge$/, "").replace(/_/g, " ");
}

function humanStatusLabel(s) {
  const u = String(s || "").toUpperCase();
  if (u === "PENDING") return tr().stPending;
  if (u === "APPROVED" || u === "AUTO_APPROVED") return tr().stApproved;
  if (u === "DECLINED" || u === "REJECTED" || u === "DENIED") return tr().stDeclined;
  if (u === "SUCCEEDED" || u === "PAID") return tr().stPaid;
  if (u === "REFUNDED") return tr().stRefunded;
  return s;
}

function railLabel(r) {
  return r === "solana_x402_escrow" ? tr().railOptionFamily : tr().railOptionCard;
}

async function loadWalletStatus() {
  const res = await getSolanaStatus();
  if (!res.ok || !res.data) return;
  const w = res.data;
  const gelEq = Number(w.gel_equivalent ?? 0).toFixed(2);
  const usdc = Number(w.usdc_balance ?? 0).toFixed(2);
  const sol = Number(w.sol_balance ?? 0).toFixed(4);
  const delSol = Number(w.delegate_sol_balance ?? 0).toFixed(3);
  const escUsdc = Number(w.escrow_usdc_balance ?? 0).toFixed(2);
  el("walletGel").innerHTML = `${gelEq} ₾ <span style="font-size:0.7em;font-weight:600;color:var(--ink-muted)">(${usdc} USDC)</span> &nbsp;·&nbsp; <span style="color:#7c3aed">${sol} SOL</span>`;
  const stateTxt = w.frozen ? tr().walletFrozen : tr().walletActive;
  const allowTxt = `${tr().delegateLimit}: ${Number(w.delegated_allowance_gel ?? 0).toFixed(2)} ₾ (${Number(w.delegated_allowance_usdc ?? 0).toFixed(2)} USDC) · Gas: ${delSol} SOL · Escrow: ${escUsdc} USDC`;
  el("walletSub").textContent = `${stateTxt} · ${allowTxt}`;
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
  el("limitsNote").textContent = "";

  // Categories
  const blocked = new Set(mandate.categories_blocked || []);
  const catWrap = el("catChips");
  catWrap.innerHTML = "";
  for (const cat of ALL_CATEGORIES) {
    const btn = document.createElement("button");
    btn.className = "toggle-chip" + (blocked.has(cat) ? " blocked" : "");
    btn.textContent = (blocked.has(cat) ? "✕ " : "") + catLabel(cat);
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
    btn.textContent = shopLabel(s);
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

function requireTelegramBiometricApproval(amountText) {
  return new Promise((resolve) => {
    const wa = window.Telegram && window.Telegram.WebApp;
    const bm = wa && wa.BiometricManager;
    if (!wa || !bm) {
      resolve({ ok: false, reason: tr().bioOnlyTg });
      return;
    }
    const reason = tr().bioPrompt(amountText);
    const runAuth = () => {
      if (!bm.isBiometricAvailable) {
        resolve({ ok: false, reason: tr().bioOnlyTg });
        return;
      }
      const doAuth = () => {
        bm.authenticate({ reason }, (authenticated, token) => {
          if (authenticated) {
            resolve({ ok: true, token: token || "" });
          } else {
            resolve({ ok: false, reason: tr().bioCancelled });
          }
        });
      };
      if (bm.isAccessGranted) {
        doAuth();
      } else {
        bm.requestAccess({ reason }, (granted) => {
          if (!granted) {
            resolve({ ok: false, reason: tr().bioCancelled });
            return;
          }
          doAuth();
        });
      }
    };
    if (bm.isInited) {
      runAuth();
    } else {
      bm.init(() => runAuth());
    }
  });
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
        <strong>${esc(venue)}${gel(total)}</strong>
        ${itemsSummary ? `<span style="color:var(--ink)">${esc(itemsSummary)}</span>` : ""}
        <span>${esc(humanStatusLabel(status))} · ${esc(formatTime(item.created_at))}</span>
      </div>
      <div class="basket-actions">
        ${pending ? `
          <button class="btn btn-primary" data-act="approve">${esc(tr().approve)}</button>
          <button class="btn btn-danger-outline" data-act="decline">${esc(tr().decline)}</button>
        ` : `<span class="status-tag ended">${esc(humanStatusLabel(status))}</span>`}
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
          if (approve) {
            const bio = await requireTelegramBiometricApproval(gel(total));
            if (!bio.ok) {
              toast(bio.reason || tr().bioCancelled, 4200);
              return;
            }
          }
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
        <span>${esc(humanStatusLabel(p.status))} · ${esc(railLabel(p.payment_rail))} · ${esc(formatTime(p.created_at))}${expUrl ? ` · <a href="${esc(expUrl)}" target="_blank" rel="noopener">${esc(tr().receiptLink)}</a>` : ""}</span>
      </div>
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        <div class="mono" style="font-weight:700">${gel(p.amount_gel)}</div>
        ${canDispute ? `<button class="btn" data-dispute-order="${esc(p.order_id || "")}">${esc(tr().openDispute)}</button>` : ""}
        ${alreadyRefunded ? `<span class="status-tag ended">${esc(tr().stRefunded)}</span>` : ""}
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
    <strong>${esc(humanStatusLabel(dec))}</strong>
    <span>${esc(summary || "")}</span>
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
      toast(sr.ok ? tr().saved : "Error");
      if (sr.ok && sr.data?.explorer_url) {
        box.innerHTML += `<a href="${esc(sr.data.explorer_url)}" target="_blank" rel="noopener">${esc(tr().receiptLink)}</a>`;
      }
      loadOrders();
    });
    box.appendChild(signBtn);
  }

  loadOrders();
}

async function loadAudit() {
  const res = await listAuditFriendly(lang, 20);
  const banner = el("auditBanner");
  const wrap = el("auditList");
  wrap.innerHTML = "";
  if (!res.ok || !res.data) {
    banner.className = "audit-banner err";
    banner.textContent = "—";
    return;
  }
  const intact = Boolean(res.data.intact);
  const blockedCount = Number(res.data.blocked_count ?? 0);
  banner.className = `audit-banner ${intact ? "ok" : "err"}`;
  banner.innerHTML = `
    <span>${esc(intact ? tr().auditIntact : tr().auditBroken)}</span>
    <span>${esc(tr().blockedLabel(blockedCount))}</span>
  `;

  const items = Array.isArray(res.data.items) ? res.data.items : [];
  for (const r of items) {
    const card = document.createElement("div");
    card.className = "list-card";
    const detail = r.detail ? `${r.detail} · ` : "";
    card.innerHTML = `
      <div class="list-card-info">
        <strong>${esc(r.title || "")}</strong>
        <span>${esc(detail)}${esc(formatTime(r.timestamp))}</span>
      </div>
      <span class="status-tag ${r.tone === "ok" ? "active" : "ended"}">${esc(r.status || "")}</span>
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
        <span>${esc(tr().cardActive)}</span>
      </div>
    `;
    wrap.appendChild(card);
  }
}

/* --- Events ------------------------------------------------------------- */

el("langSelect").addEventListener("change", (e) => {
  lang = e.target.value;
  applyLanguage();
  renderMandate();
  loadWalletStatus();
  loadApprovals(true);
  loadOrders();
  loadAudit();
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
