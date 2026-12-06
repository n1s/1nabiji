import {
  endSession,
  esc,
  formatTime,
  gel,
  getMandateId,
  getSessionHistory,
  getSessionState,
  listAudit,
  listHitl,
  listPayments,
  listSessions,
  patchMandate,
  sendChat,
  setMandateId,
  submitRefundOrDispute,
} from "/static/api.js";

/* --- i18n --------------------------------------------------------------- */

const I18N = {
  ka: {
    pageTitle: "1nabiji — პროდუქტები",
    newChat: "ახალი ჩატი",
    historyTitle: "მიმოწერის ისტორია",
    historyEmpty: "ისტორია ჯერ ცარიელია",
    myOrders: "ჩემი შეკვეთები",
    familyPanel: "ოჯახის კაბინეტი",
    sessionHeading: "პროდუქტების შეძენა",
    statusActive: "აქტიური დიალოგი",
    statusEnded: "ჩატი დასრულებულია",
    tagActive: "აქტიური",
    tagEnded: "დასრულებული",
    endChat: "დასრულება",
    inputPlaceholder: "დაწერეთ, რა პროდუქტები გჭირდებათ…",
    emptyTitle: "რა ვიყიდოთ დღეს?",
    emptySub: "მითხარით პროდუქტები ტექსტით ან ხმით — შევადარებ ფასებს და მოვამზადებ კალათას.",
    chips: ["პური, რძე და ყველი", "ვაშლი და ბანანი", "მაწონი და კვერცხი"],
    thinking: "ვეძებ პროდუქტებს…",
    netError: "სერვისთან კავშირი ვერ მოხერხდა. სცადეთ ხელახლა.",
    cancel: "გაუქმება",
    reviewPay: "დადასტურება და გადახდა",
    payModalTitle: "გადახდის დადასტურება",
    payMethodLabel: "გადახდის მეთოდი",
    railCardTitle: "საბანკო ბარათი",
    railCardSub: "მიბმული ბარათი",
    railFamilyTitle: "საოჯახო ანგარიში",
    railFamilySub: "სწრაფი და საკომისიოს გარეშე",
    receiptLink: "ქვითარი ↗",
    storeLabel: "მაღაზია",
    addressLabel: "მისამართი",
    deliveryLabel: "მიტანა",
    totalLabel: "სულ გადასახდელი",
    trustNote: "გადახდა შემოწმდება ოჯახის ლიმიტებით. ლიმიტის გადაჭარბებისას მოთხოვნა გაიგზავნება ოჯახთან დასადასტურებლად.",
    back: "უკან",
    confirmPayNow: "გადახდა",
    paying: "მიმდინარეობს გადახდა…",
    endedTitle: "ჩატი დასრულდა",
    endedSub: "მიმოწერა შენახულია ისტორიაში. შეგიძლიათ დაიწყოთ ახალი შეკვეთა.",
    endedPaidTitle: "შეკვეთა გადახდილია · ჩატი დასრულდა",
    startNewOrder: "ახალი ჩატის დაწყება",
    confirmWord: "დიახ",
    cancelWord: "გააუქმე კალათა",
    noOrders: "შეკვეთები ჯერ არ არის.",
    yourOrders: "თქვენი ბოლო შეკვეთები:",
    decisionLabel: "სტატუსი",
    familyApproval: "ელოდება ოჯახის დადასტურებას",
    openFamily: "გახსნა ↗",
    checkoutLink: "გადახდის გვერდი ↗",
    listening: "გისმენთ… დასასრულებლად ისევ დააჭირეთ",
    sttUnavailable: "ხმის ამოცნობა მიუწვდომელია — გამოიყენეთ ტექსტი",
    chatEndedToast: "ჩატი დასრულდა",
    orderPaidToast: (id) => `შეკვეთა ${id} გადახდილია`,
    msgsCount: (n) => `${n} შეტყ.`,
    openDispute: "დავის გახსნა",
    disputeTitle: "დავის გახსნა და დაბრუნება",
    disputeOrderLabel: "შეკვეთის ნომერი",
    disputeAmountLabel: "დაბრუნების თანხა (₾)",
    disputeNoteLabel: "რა პრობლემაა?",
    disputeNotePlaceholder: "მაგ: პროდუქტი გაფუჭებულია ან აკლია",
    disputePhotoLabel: "ფოტო (არასავალდებულო)",
    disputeSubmit: "დავის გაგზავნა",
    disputeSending: "მოწმდება…",
    disputeMissingOrder: "მიუთითეთ შეკვეთის ნომერი და თანხა.",
    hitlApprovedMsg: "ოჯახმა დაადასტურა შეკვეთა და გადახდა შესრულდა!",
    hitlDeclinedMsg: "ოჯახმა უარყო ეს შეკვეთა.",
    stWaiting: "ელოდება ოჯახის დადასტურებას",
    stApproved: "დადასტურებულია",
    stPaid: "გადახდილია",
    stBlocked: "დაბლოკილია",
    stDeclined: "უარყოფილია",
  },
  ru: {
    pageTitle: "1nabiji — Покупки",
    newChat: "Новый чат",
    historyTitle: "История переписки",
    historyEmpty: "История пока пуста",
    myOrders: "Мои заказы",
    familyPanel: "Кабинет семьи",
    sessionHeading: "Покупки продуктов",
    statusActive: "Активный диалог",
    statusEnded: "Чат завершён",
    tagActive: "Активный",
    tagEnded: "Завершён",
    endChat: "Завершить чат",
    inputPlaceholder: "Напишите, какие продукты нужны…",
    emptyTitle: "Что купим сегодня?",
    emptySub: "Напишите или продиктуйте список — я сравню цены в магазинах и соберу корзину.",
    chips: ["Хлеб, молоко и сыр", "Яблоки и бананы", "Мацони и яйца"],
    thinking: "Ищу товары и цены…",
    netError: "Не удалось связаться с сервером. Попробуйте ещё раз.",
    cancel: "Отменить",
    reviewPay: "Подтвердить и оплатить",
    payModalTitle: "Подтверждение оплаты",
    payMethodLabel: "Способ оплаты",
    railCardTitle: "Банковская карта",
    railCardSub: "Привязанная карта",
    railFamilyTitle: "Семейный счёт",
    railFamilySub: "Быстро и без комиссии",
    receiptLink: "Квитанция ↗",
    storeLabel: "Магазин",
    addressLabel: "Адрес доставки",
    deliveryLabel: "Доставка",
    totalLabel: "Итого к оплате",
    trustNote: "Оплата пройдёт проверку по семейным лимитам. При превышении лимита запрос уйдёт на подтверждение семье.",
    back: "Назад",
    confirmPayNow: "Оплатить",
    paying: "Проводим оплату…",
    endedTitle: "Чат завершён",
    endedSub: "История переписки сохранена. Вы можете начать новый заказ.",
    endedPaidTitle: "Заказ оплачен · Чат завершён",
    startNewOrder: "Начать новый чат",
    confirmWord: "да",
    cancelWord: "отмени корзину",
    noOrders: "Заказов пока нет.",
    yourOrders: "Ваши последние заказы:",
    decisionLabel: "Статус",
    familyApproval: "Ожидает подтверждения семьи",
    openFamily: "Открыть ↗",
    checkoutLink: "Страница оплаты ↗",
    listening: "Слушаю… нажмите ещё раз, чтобы остановить",
    sttUnavailable: "Распознавание речи недоступно — введите текстом",
    chatEndedToast: "Чат завершён",
    orderPaidToast: (id) => `Заказ ${id} оплачен`,
    msgsCount: (n) => `${n} сообщ.`,
    openDispute: "Открыть спор",
    disputeTitle: "Открытие спора и возврат",
    disputeOrderLabel: "Номер заказа",
    disputeAmountLabel: "Сумма возврата (₾)",
    disputeNoteLabel: "В чём проблема?",
    disputeNotePlaceholder: "Например: товар испорчен или не довезли",
    disputePhotoLabel: "Фото (необязательно)",
    disputeSubmit: "Отправить спор",
    disputeSending: "Проверяем…",
    disputeMissingOrder: "Укажите номер заказа и сумму.",
    hitlApprovedMsg: "Семья одобрила заказ, оплата успешно выполнена!",
    hitlDeclinedMsg: "Семья отклонила этот заказ.",
    stWaiting: "Ожидает подтверждения семьи",
    stApproved: "Одобрено",
    stPaid: "Оплачено",
    stBlocked: "Отклонено защитой",
    stDeclined: "Отклонено семьёй",
  },
  en: {
    pageTitle: "1nabiji — Shopping",
    newChat: "New chat",
    historyTitle: "Chat history",
    historyEmpty: "No conversations yet",
    myOrders: "My orders",
    familyPanel: "Family panel",
    sessionHeading: "Grocery shopping",
    statusActive: "Active conversation",
    statusEnded: "Chat ended",
    tagActive: "Active",
    tagEnded: "Ended",
    endChat: "End chat",
    inputPlaceholder: "Type what groceries you need…",
    emptyTitle: "What should we buy today?",
    emptySub: "Type or speak your list — I will compare store prices and prepare your basket.",
    chips: ["Bread, milk and cheese", "Apples and bananas", "Yogurt and eggs"],
    thinking: "Checking stores and prices…",
    netError: "Could not reach the service. Please try again.",
    cancel: "Cancel",
    reviewPay: "Confirm & pay",
    payModalTitle: "Confirm payment",
    payMethodLabel: "Payment method",
    railCardTitle: "Bank card",
    railCardSub: "Saved family card",
    railFamilyTitle: "Family account",
    railFamilySub: "Instant, zero fee",
    receiptLink: "Receipt ↗",
    storeLabel: "Store",
    addressLabel: "Delivery address",
    deliveryLabel: "Delivery",
    totalLabel: "Total to pay",
    trustNote: "Payment is checked against family spending limits. Orders above the auto limit will ask family for approval.",
    back: "Back",
    confirmPayNow: "Pay now",
    paying: "Processing payment…",
    endedTitle: "Chat ended",
    endedSub: "Conversation saved to history. You can start a new order anytime.",
    endedPaidTitle: "Order paid · Chat completed",
    startNewOrder: "Start new chat",
    confirmWord: "yes",
    cancelWord: "cancel cart",
    noOrders: "No orders yet.",
    yourOrders: "Your recent orders:",
    decisionLabel: "Status",
    familyApproval: "Waiting for family approval",
    openFamily: "Open ↗",
    checkoutLink: "Checkout page ↗",
    listening: "Listening… tap again to stop",
    sttUnavailable: "Voice transcription unavailable — type instead",
    chatEndedToast: "Chat ended",
    orderPaidToast: (id) => `Order ${id} paid`,
    msgsCount: (n) => `${n} msgs`,
    openDispute: "Open dispute",
    disputeTitle: "Open dispute & refund",
    disputeOrderLabel: "Order ID",
    disputeAmountLabel: "Refund amount (₾)",
    disputeNoteLabel: "What went wrong?",
    disputeNotePlaceholder: "e.g. item is damaged or missing",
    disputePhotoLabel: "Photo (optional)",
    disputeSubmit: "Submit dispute",
    disputeSending: "Checking…",
    disputeMissingOrder: "Please enter order ID and amount.",
    hitlApprovedMsg: "Family approved the order and payment is complete!",
    hitlDeclinedMsg: "Family declined this order.",
    stWaiting: "Waiting for family approval",
    stApproved: "Approved",
    stPaid: "Paid",
    stBlocked: "Blocked",
    stDeclined: "Declined by family",
  },
};

/* --- State -------------------------------------------------------------- */

const SESSION_KEY = "1nabiji_session_id";
const LANG_KEY = "1nabiji_lang";
const TTS_KEY = "1nabiji_tts_enabled";
const RAIL_KEY = "1nabiji_pay_rail";

let lang = localStorage.getItem(LANG_KEY);
if (!I18N[lang]) lang = "ka";

let payRail = localStorage.getItem(RAIL_KEY);
if (payRail !== "tbc_sandbox_gel" && payRail !== "solana_x402_escrow") {
  payRail = "tbc_sandbox_gel";
}

let ttsEnabled = localStorage.getItem(TTS_KEY) !== "false";
let sessionId = localStorage.getItem(SESSION_KEY) || createSessionId();
localStorage.setItem(SESSION_KEY, sessionId);

let sessionEnded = false;
let endedByPayment = false;
let lastOrderId = "";
let lastOrderPayId = "";
let lastOrderAmount = 0;
let currentTurn = null;
let sessionsCache = [];
let inFlight = false;
let audioEl = null;
let hitlPollTimer = null;

const el = (id) => document.getElementById(id);
const tr = () => I18N[lang] || I18N.ru;

function createSessionId() {
  return "senior_" + Date.now().toString(36).slice(-4) + Math.random().toString(36).slice(2, 6);
}

function localeCode() {
  return lang === "ka" ? "ka-GE" : lang === "ru" ? "ru-RU" : "en-US";
}

function toast(msg, ms = 3000) {
  const node = el("toast");
  node.textContent = msg;
  node.classList.remove("hidden");
  clearTimeout(node._timer);
  node._timer = setTimeout(() => node.classList.add("hidden"), ms);
}

/* --- Language & Static UI Labels ---------------------------------------- */

function applyLanguage() {
  const dict = tr();
  document.documentElement.lang = lang;
  document.title = dict.pageTitle;
  el("langSelect").value = lang;
  localStorage.setItem(LANG_KEY, lang);

  document.querySelectorAll("[data-i18n]").forEach((node) => {
    const key = node.dataset.i18n;
    if (typeof dict[key] === "string") node.textContent = dict[key];
  });

  el("chatInput").placeholder = dict.inputPlaceholder;
  el("disputeNoteInput").placeholder = dict.disputeNotePlaceholder;
  el("sessionHeading").textContent = dict.sessionHeading;
  el("payModalTitle").textContent = dict.payModalTitle;
  el("modalTrustText").textContent = dict.trustNote;

  updateSessionChrome();
  renderHistoryList();
  if (currentTurn) renderBasket(currentTurn);

  const emptyNode = el("emptyState");
  if (emptyNode) renderEmptyState();
}

function updateTtsButton() {
  el("ttsIconOn").classList.toggle("hidden", !ttsEnabled);
  el("ttsIconOff").classList.toggle("hidden", ttsEnabled);
  el("ttsToggleBtn").style.opacity = ttsEnabled ? "1" : "0.65";
}

function updateSessionChrome() {
  const dict = tr();
  el("sessionSub").textContent = sessionEnded ? dict.statusEnded : dict.statusActive;
  el("endChatBtn").disabled = sessionEnded;
  el("composerWrap").classList.toggle("hidden", sessionEnded);
  el("endedBanner").classList.toggle("hidden", !sessionEnded);
  el("endedDisputeBtn").classList.toggle("hidden", !(endedByPayment || lastOrderId));
  el("endedTitle").textContent = endedByPayment ? dict.endedPaidTitle : dict.endedTitle;
  el("endedSub").textContent = dict.endedSub;
}

/* --- Sidebar History ---------------------------------------------------- */

async function refreshHistory() {
  const res = await listSessions(40);
  if (res.ok && Array.isArray(res.data?.sessions)) {
    sessionsCache = res.data.sessions;
    renderHistoryList();
  }
}

function renderHistoryList() {
  const dict = tr();
  const container = el("historyList");
  container.innerHTML = "";

  if (!sessionsCache.length) {
    const empty = document.createElement("div");
    empty.className = "history-empty";
    empty.textContent = dict.historyEmpty;
    container.appendChild(empty);
    return;
  }

  for (const s of sessionsCache) {
    const btn = document.createElement("button");
    btn.className = "history-item" + (s.session_id === sessionId ? " active" : "");
    const isEnded = Boolean(s.ended_at);
    const preview = (s.last_message_preview || "").trim() || s.session_id;
    const when = formatTime(s.updated_at || s.started_at, localeCode());
    const tagClass = isEnded ? "ended" : "active";
    const tagText = isEnded ? dict.tagEnded : dict.tagActive;

    btn.innerHTML = `
      <div class="history-item-top">
        <span class="history-preview">${esc(preview)}</span>
        <span class="status-tag ${tagClass}">${esc(tagText)}</span>
      </div>
      <div class="history-meta">
        <span>${esc(when)}</span>
        <span>${esc(dict.msgsCount(s.message_count || 0))}</span>
      </div>
    `;
    btn.addEventListener("click", () => {
      closeSidebar();
      openSession(s.session_id);
    });
    container.appendChild(btn);
  }
}

function openSidebar() {
  el("sidebar").classList.add("open");
  el("sidebarBackdrop").classList.add("open");
}

function closeSidebar() {
  el("sidebar").classList.remove("open");
  el("sidebarBackdrop").classList.remove("open");
}

/* --- Chat Rendering ----------------------------------------------------- */

function scrollBottom() {
  const sc = el("chatScroll");
  sc.scrollTop = sc.scrollHeight;
}

function renderEmptyState() {
  const dict = tr();
  const log = el("chatLog");
  log.innerHTML = "";
  const box = document.createElement("div");
  box.id = "emptyState";
  box.className = "empty-state";
  box.innerHTML = `
    <h1>${esc(dict.emptyTitle)}</h1>
    <p>${esc(dict.emptySub)}</p>
    <div class="quick-chips">
      ${dict.chips.map((c) => `<button class="chip-btn" type="button">${esc(c)}</button>`).join("")}
    </div>
  `;
  box.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendMessage(btn.textContent));
  });
  log.appendChild(box);
}

function removeEmptyState() {
  const node = el("emptyState");
  if (node) node.remove();
}

function appendBubble(role, text, meta = "") {
  removeEmptyState();
  const row = document.createElement("div");
  row.className = `msg-row ${role}`;

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  bubble.innerHTML = esc(text).replace(/\n/g, "<br>");
  row.appendChild(bubble);

  if (meta) {
    const m = document.createElement("div");
    m.className = "msg-meta";
    m.textContent = meta;
    row.appendChild(m);
  }

  el("chatLog").appendChild(row);
  scrollBottom();
  return row;
}

function appendThinking() {
  removeEmptyState();
  const row = document.createElement("div");
  row.className = "msg-row agent thinking";
  row.innerHTML = `
    <div class="msg-bubble">
      <span class="dots"><i></i><i></i><i></i></span>
      <span>${esc(tr().thinking)}</span>
    </div>
  `;
  el("chatLog").appendChild(row);
  scrollBottom();
  return row;
}

/* --- Basket & Payment Confirmation Modal -------------------------------- */

function humanStatus(code) {
  const c = String(code || "").toUpperCase();
  if (!c) return "";
  if (c === "HITL_REQUIRED" || c === "PENDING") return tr().stWaiting;
  if (c === "APPROVED" || c === "AUTO_APPROVED") return tr().stApproved;
  if (c === "SUCCEEDED" || c === "PAID") return tr().stPaid;
  if (c === "BLOCKED") return tr().stBlocked;
  if (c === "DECLINED" || c === "REJECTED" || c === "DENIED") return tr().stDeclined;
  return code;
}
function pickLineName(line) {
  if (lang === "ka") return line.name_ka || line.name_en || line.item_id;
  return line.name_en || line.name_ka || line.item_id;
}

function renderBasket(data) {
  currentTurn = data;
  const dock = el("basketDock");
  const basket = data && data.basket;

  if (!basket) {
    dock.classList.add("hidden");
    return;
  }

  dock.classList.remove("hidden");
  el("basketVenue").textContent = basket.venue_name || "1nabiji";
  el("basketAddr").textContent = basket.delivery_address || "";
  el("basketTotal").textContent = gel(basket.total_gel);

  const linesEl = el("basketLines");
  linesEl.innerHTML = "";
  (basket.lines || []).forEach((line) => {
    const li = document.createElement("li");
    li.innerHTML = `
      <span><strong>${esc(pickLineName(line))}</strong> × ${line.quantity}</span>
      <span class="mono">${gel(line.line_total_gel)}</span>
    `;
    linesEl.appendChild(li);
  });

  const canConfirm = Boolean(data.awaiting_confirmation) && data.policy_decision !== "HITL_REQUIRED" && !sessionEnded;
  el("openPayModalBtn").disabled = !canConfirm;
  el("openPayModalBtn").textContent = `${tr().reviewPay} · ${gel(basket.total_gel)}`;
  el("cancelBasketBtn").classList.toggle("hidden", !canConfirm);
  el("openPayModalBtn").classList.toggle("hidden", !canConfirm);

  const metaParts = [];
  if (basket.delivery_fee_gel) metaParts.push(`${tr().deliveryLabel}: ${gel(basket.delivery_fee_gel)}`);
  const activeRail = data.payment_rail || payRail;
  metaParts.push(activeRail === "solana_x402_escrow" ? tr().railFamilyTitle : tr().railCardTitle);
  el("basketMeta").textContent = metaParts.join(" · ");

  const banner = el("decisionBanner");
  banner.className = "decision-banner hidden";
  banner.innerHTML = "";

  if (data.policy_decision || data.payment_status) {
    const decision = String(data.policy_decision || data.payment_status || "");
    let tone = "ok";
    if (decision.includes("APPROVAL") || decision.includes("HITL") || decision.includes("PENDING")) {
      tone = "warn";
    } else if (decision.includes("BLOCK") || decision.includes("DECLIN") || decision.includes("FAIL")) {
      tone = "err";
    }
    banner.className = `decision-banner ${tone}`;

    const parts = [`<strong>${esc(tr().decisionLabel)}: ${esc(humanStatus(decision))}</strong>`];
    if (data.order_id) parts.push(`<span class="mono">${esc(data.order_id)}</span>`);
    if (data.hitl_request_id) {
      parts.push(`<span>${esc(tr().familyApproval)} · <a href="/family#approvals">${esc(tr().openFamily)}</a></span>`);
    }
    if (data.checkout_url) {
      parts.push(`<a href="${esc(data.checkout_url)}" target="_blank" rel="noopener">${esc(tr().checkoutLink)}</a>`);
    }
    if (data.solana_explorer_url) {
      parts.push(`<a href="${esc(data.solana_explorer_url)}" target="_blank" rel="noopener">${esc(tr().receiptLink)}</a>`);
    }
    banner.innerHTML = parts.join(" ");
  }
}

function syncPayMethodButtons() {
  document.querySelectorAll(".pay-method-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.rail === payRail);
  });
}

function openPaymentModal() {
  if (!currentTurn || !currentTurn.basket || !currentTurn.awaiting_confirmation) return;
  syncPayMethodButtons();
  const b = currentTurn.basket;
  el("modalStore").textContent = b.venue_name || "1nabiji";
  el("modalAddr").textContent = b.delivery_address || "—";
  el("modalDelivery").textContent = gel(b.delivery_fee_gel || 0);
  el("modalTotal").textContent = gel(b.total_gel);
  el("modalConfirmPayBtn").textContent = `${tr().confirmPayNow} · ${gel(b.total_gel)}`;
  el("modalConfirmPayBtn").disabled = false;

  const itemsWrap = el("modalItems");
  itemsWrap.innerHTML = "";
  (b.lines || []).forEach((line) => {
    const row = document.createElement("div");
    row.className = "summary-row";
    row.innerHTML = `
      <span>${esc(pickLineName(line))} × ${line.quantity}</span>
      <span class="mono">${gel(line.line_total_gel)}</span>
    `;
    itemsWrap.appendChild(row);
  });

  el("payModal").classList.remove("hidden");
}

function closePaymentModal() {
  el("payModal").classList.add("hidden");
}

/* --- Session Lifecycle -------------------------------------------------- */

async function openSession(targetId) {
  sessionId = targetId;
  localStorage.setItem(SESSION_KEY, sessionId);
  currentTurn = null;
  el("basketDock").classList.add("hidden");
  el("chatLog").innerHTML = "";

  const [histRes, sessRes] = await Promise.all([
    getSessionHistory(sessionId, 200),
    getSessionState(sessionId),
  ]);

  const sessMeta = histRes.ok ? histRes.data?.session : null;
  sessionEnded = Boolean(sessMeta?.ended_at);
  endedByPayment = Boolean(sessionEnded && sessMeta?.last_order_id);

  stopHitlPolling();
  const msgs = histRes.ok && Array.isArray(histRes.data?.messages) ? histRes.data.messages : [];
  let lastDecision = "";
  let lastHitlId = "";
  let lastCartId = "";
  if (msgs.length) {
    for (const m of msgs) {
      const role = m.role === "user" ? "user" : "agent";
      const cleanText = role === "agent" ? cleanAgentDisplay(m.text) : m.text;
      const meta = [humanStatus(m.policy_decision), formatTime(m.created_at, localeCode())].filter(Boolean).join(" · ");
      appendBubble(role, cleanText, meta);
      if (m.policy_decision) lastDecision = m.policy_decision;
      if (m.metadata?.hitl_request_id) lastHitlId = m.metadata.hitl_request_id;
      if (m.cart_id) lastCartId = m.cart_id;
    }
  } else {
    renderEmptyState();
  }

  if (sessRes.ok && sessRes.data?.exists) {
    if (sessRes.data.mandate_id && !getMandateId()) {
      setMandateId(sessRes.data.mandate_id);
    }
    if (sessRes.data.pending_basket && !sessionEnded) {
      lastCartId = sessRes.data.pending_basket.cart_id || lastCartId;
      renderBasket({
        basket: sessRes.data.pending_basket,
        awaiting_confirmation: lastDecision !== "HITL_REQUIRED",
        policy_decision: lastDecision || undefined,
        hitl_request_id: lastHitlId || undefined,
      });
    }
  }

  updateSessionChrome();
  renderHistoryList();

  if (!sessionEnded && lastDecision === "HITL_REQUIRED") {
    await checkHitlOnce(lastHitlId, lastCartId);
    if (!sessionEnded) {
      startHitlPolling(lastHitlId, lastCartId);
    }
  }
}

function startNewChat() {
  sessionId = createSessionId();
  localStorage.setItem(SESSION_KEY, sessionId);
  sessionEnded = false;
  endedByPayment = false;
  currentTurn = null;
  el("basketDock").classList.add("hidden");
  renderEmptyState();
  updateSessionChrome();
  renderHistoryList();
  el("chatInput").focus();
}

async function finishCurrentChat(paid = false) {
  if (sessionEnded) return;
  await endSession(sessionId);
  sessionEnded = true;
  endedByPayment = paid;
  updateSessionChrome();
  if (currentTurn) renderBasket(currentTurn);
  if (!paid) toast(tr().chatEndedToast);
  await refreshHistory();
}

/* --- Send Message / Confirm Payment ------------------------------------- */

function cleanAgentDisplay(text) {
  return String(text || "")
    .replace(/\s*\([^)]*(?:USDC|Solana|\/approve)[^)]*\)/gi, "")
    .trim();
}

function pickReply(data) {
  let raw = "";
  if (lang === "ka") raw = data.reply_ka || data.reply_ru || data.reply_en;
  else if (lang === "ru") raw = data.reply_ru || data.reply_en || data.reply_ka;
  else raw = data.reply_en || data.reply_ru || data.reply_ka;
  return cleanAgentDisplay(raw);
}

async function sendMessage(overrideText, confirmIntent = false) {
  if (inFlight || sessionEnded) return;
  const text = overrideText !== undefined ? String(overrideText).trim() : el("chatInput").value.trim();
  if (!text && !confirmIntent) return;

  inFlight = true;
  if (!confirmIntent) {
    el("chatInput").value = "";
    appendBubble("user", text);
  }

  el("sendBtn").disabled = true;
  el("openPayModalBtn").disabled = true;
  el("cancelBasketBtn").disabled = true;
  const thinking = appendThinking();

  let res;
  try {
    res = await sendChat({
      session_id: sessionId,
      message: confirmIntent ? tr().confirmWord : text,
      language: lang,
      mandate_id: getMandateId() || null,
      preferred_rail: payRail,
      confirm_intent: confirmIntent,
      checkout_mode: "recurring",
    });
  } finally {
    inFlight = false;
    thinking.remove();
    el("sendBtn").disabled = false;
    el("cancelBasketBtn").disabled = false;
  }

  if (!res.ok || !res.data) {
    if (currentTurn) renderBasket(currentTurn);
    appendBubble("agent error", tr().netError);
    return;
  }

  const data = res.data;
  if (data.mandate_id) setMandateId(data.mandate_id);

  const reply = pickReply(data);
  const meta = [humanStatus(data.policy_decision), humanStatus(data.payment_status)].filter(Boolean).join(" · ");
  appendBubble("agent", reply, meta);
  renderBasket(data);
  refreshHistory();

  if (data.order_id) {
    lastOrderId = data.order_id;
    lastOrderPayId = data.pay_id || lastOrderPayId;
    lastOrderAmount = data.basket?.total_gel || lastOrderAmount;
  }

  if (data.order_id && data.payment_status === "Succeeded") {
    stopHitlPolling();
    toast(tr().orderPaidToast(data.order_id));
    await finishCurrentChat(true);
  } else if (data.hitl_request_id) {
    startHitlPolling(data.hitl_request_id, data.basket?.cart_id || "");
  }

  if (ttsEnabled) speak(reply);
}

function stopHitlPolling() {
  if (hitlPollTimer) {
    clearInterval(hitlPollTimer);
    hitlPollTimer = null;
  }
}

async function checkHitlOnce(hitlId, cartId) {
  if (sessionEnded) return;
  const res = await listHitl(25);
  const items = res.ok && Array.isArray(res.data?.requests) ? res.data.requests : [];
  const found = items.find((r) => {
    const rid = r.hitl_id || r.request_id || r.id;
    if (hitlId && rid === hitlId) return true;
    if (cartId && r.cart_id === cartId) return true;
    return false;
  });
  if (!found) return;
  const status = String(found.status || "").toUpperCase();
  if (status === "PENDING") return;

  stopHitlPolling();
  if (status === "APPROVED" || status === "EXECUTED" || status === "PAID") {
    appendBubble("agent", tr().hitlApprovedMsg, `${tr().stApproved} · ${tr().stPaid}`);
    if (currentTurn) {
      currentTurn.awaiting_confirmation = false;
      currentTurn.policy_decision = "APPROVED";
      currentTurn.payment_status = "Succeeded";
      renderBasket(currentTurn);
    }
    if (ttsEnabled) speak(tr().hitlApprovedMsg);
    await finishCurrentChat(true);
  } else if (status === "DECLINED" || status === "REJECTED" || status === "DENIED") {
    appendBubble("agent", tr().hitlDeclinedMsg, tr().stDeclined);
    if (currentTurn) {
      currentTurn.awaiting_confirmation = false;
      currentTurn.policy_decision = status;
      renderBasket(currentTurn);
    }
    if (ttsEnabled) speak(tr().hitlDeclinedMsg);
  }
}

function startHitlPolling(hitlId, cartId = "") {
  stopHitlPolling();
  hitlPollTimer = setInterval(() => checkHitlOnce(hitlId, cartId), 2500);
}

/* --- Orders Quick View -------------------------------------------------- */

async function showOrders() {
  closeSidebar();
  const [paysRes, auditRes] = await Promise.all([listPayments(15), listAudit(20)]);
  const payments = paysRes.ok && Array.isArray(paysRes.data?.payments) ? paysRes.data.payments : [];
  const refunds = paysRes.ok && Array.isArray(paysRes.data?.refunds) ? paysRes.data.refunds : [];
  const auditEntries = (auditRes.ok && Array.isArray(auditRes.data?.entries) ? auditRes.data.entries : [])
    .filter((r) => ["authorize_payment", "authorize_refund", "hitl_decision"].includes(r.action));

  const lines = [];
  for (const p of payments.slice(0, 8)) {
    const when = formatTime(p.created_at, localeCode());
    lines.push(`• ${p.order_id || p.pay_id} · ${gel(p.amount_gel)} · ${p.status}${when ? ` (${when})` : ""}`);
  }
  for (const rf of refunds.slice(0, 4)) {
    lines.push(`• ↩ ${rf.order_id || rf.refund_id} · ${gel(rf.refunded_gel ?? rf.requested_refund_gel)} · ${rf.status}`);
  }
  if (!lines.length) {
    for (const r of auditEntries.slice(0, 6)) {
      const det = r.details || {};
      lines.push(`• ${r.action} · ${det.order_id || det.cart_id || r.event_id} · ${r.decision}`);
    }
  }

  appendBubble(
    "agent",
    lines.length ? `${tr().yourOrders}\n${lines.join("\n")}` : tr().noOrders
  );
}

/* --- Voice (STT & TTS) -------------------------------------------------- */

function cleanSpeech(text) {
  const gelWord = lang === "ka" ? " ლარი" : lang === "ru" ? " лари" : " GEL";
  return String(text || "")
    .replace(/₾/g, gelWord)
    .replace(/[\u{1F300}-\u{1FAFF}\u2600-\u27BF\u2190-\u21FF\uFE0E\uFE0F]/gu, " ")
    .replace(/\s+/g, " ")
    .trim();
}

async function speak(text) {
  const clean = cleanSpeech(text);
  if (!clean) return;
  try {
    if (audioEl) {
      audioEl.pause();
      if (audioEl._blobUrl) URL.revokeObjectURL(audioEl._blobUrl);
      audioEl = null;
    }
    const r = await fetch("/api/voice/tts/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: clean, language: lang, provider: "auto" }),
    });
    if (!r.ok) return browserSpeak(clean);
    const blob = await r.blob();
    if (!blob.size) return browserSpeak(clean);
    const url = URL.createObjectURL(blob);
    audioEl = new Audio(url);
    audioEl._blobUrl = url;
    await audioEl.play();
  } catch {
    browserSpeak(clean);
  }
}

function browserSpeak(text) {
  if (!("speechSynthesis" in window)) return;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = localeCode();
  speechSynthesis.speak(u);
}

let mediaRecorder = null;
let recChunks = [];
let recStream = null;

function setMicVisual(recording) {
  el("micBtn").classList.toggle("recording", recording);
  el("micIconIdle").classList.toggle("hidden", recording);
  el("micIconRec").classList.toggle("hidden", !recording);
}

async function toggleMic() {
  if (sessionEnded) return;
  if (mediaRecorder && mediaRecorder.state === "recording") {
    mediaRecorder.stop();
    setMicVisual(false);
    return;
  }

  if (!navigator.mediaDevices || !window.MediaRecorder) {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { toast(tr().sttUnavailable); return; }
    const rec = new SR();
    rec.lang = localeCode();
    setMicVisual(true);
    rec.onresult = (ev) => {
      el("chatInput").value = ev.results[0][0].transcript;
      sendMessage();
    };
    rec.onerror = () => setMicVisual(false);
    rec.onend = () => setMicVisual(false);
    rec.start();
    return;
  }

  try {
    recStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    recChunks = [];
    mediaRecorder = new MediaRecorder(recStream);
    mediaRecorder.ondataavailable = (ev) => { if (ev.data?.size) recChunks.push(ev.data); };
    mediaRecorder.onstop = async () => {
      recStream?.getTracks().forEach((t) => t.stop());
      const mime = (mediaRecorder.mimeType || "audio/webm").split(";")[0].trim();
      const ext = mime.includes("ogg") ? "ogg" : mime.includes("mp4") ? "mp4" : "webm";
      const blob = new Blob(recChunks, { type: mime });
      if (!blob.size) return;
      const fd = new FormData();
      fd.append("file", blob, `voice.${ext}`);
      fd.append("language", lang);
      fd.append("provider", "auto");
      try {
        const r = await fetch("/api/voice/stt", { method: "POST", body: fd });
        if (!r.ok) { toast(tr().sttUnavailable); return; }
        const d = await r.json();
        const transcript = (d.text || "").trim();
        if (transcript) {
          el("chatInput").value = transcript;
          sendMessage();
        }
      } catch {
        toast(tr().sttUnavailable);
      }
    };
    mediaRecorder.start();
    setMicVisual(true);
    toast(tr().listening, 2200);
  } catch {
    toast(tr().sttUnavailable);
  }
}

/* --- Wire Events -------------------------------------------------------- */

el("langSelect").addEventListener("change", (e) => {
  lang = e.target.value;
  applyLanguage();
});

el("ttsToggleBtn").addEventListener("click", () => {
  ttsEnabled = !ttsEnabled;
  localStorage.setItem(TTS_KEY, String(ttsEnabled));
  if (!ttsEnabled && audioEl) audioEl.pause();
  updateTtsButton();
});

el("openSidebarBtn").addEventListener("click", openSidebar);
el("closeSidebarBtn").addEventListener("click", closeSidebar);
el("sidebarBackdrop").addEventListener("click", closeSidebar);

el("newChatBtn").addEventListener("click", () => {
  closeSidebar();
  startNewChat();
});
el("startFreshBtn").addEventListener("click", startNewChat);
el("endChatBtn").addEventListener("click", () => finishCurrentChat(false));
el("ordersBtn").addEventListener("click", showOrders);
el("openDisputeNavBtn").addEventListener("click", () => {
  closeSidebar();
  openDisputeModal();
});
el("endedDisputeBtn").addEventListener("click", () => openDisputeModal());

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

async function openDisputeModal() {
  let ord = lastOrderId;
  let amt = lastOrderAmount;
  if (!ord) {
    const pays = await listPayments(5);
    const list = pays.ok && Array.isArray(pays.data?.payments) ? pays.data.payments : [];
    const hit = list.find((p) => p.status === "Succeeded") || list[0];
    if (hit) {
      ord = hit.order_id || "";
      amt = hit.amount_gel || 0;
      lastOrderPayId = hit.pay_id || "";
    }
  }
  el("disputeOrderInput").value = ord || "";
  el("disputeAmountInput").value = amt ? String(Number(amt).toFixed(2)) : "";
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
  const orderId = el("disputeOrderInput").value.trim();
  const amount = Number(el("disputeAmountInput").value);
  const note = el("disputeNoteInput").value.trim();
  if (!orderId || !amount || amount <= 0) {
    toast(tr().disputeMissingOrder);
    return;
  }

  el("disputeSubmitBtn").disabled = true;
  el("disputeSubmitBtn").textContent = tr().disputeSending;
  const file = el("disputeFileInput").files?.[0] || null;
  const img = await readFileAsBase64(file);

  const res = await submitRefundOrDispute({
    order_id: orderId,
    pay_id: lastOrderPayId || null,
    mandate_id: getMandateId() || "m_default",
    requested_refund_gel: amount,
    image_base64: img.base64,
    image_mime: img.mime,
    user_note: note || "Defect reported by user",
    execute_refund: true,
  });

  const box = el("disputeResultBox");
  if (!res.ok || !res.data) {
    el("disputeSubmitBtn").disabled = false;
    el("disputeSubmitBtn").textContent = tr().disputeSubmit;
    box.className = "dispute-result err";
    box.textContent = tr().netError;
    return;
  }

  const d = res.data;
  const dec = String(d.policy_decision || "");
  const isFinal = dec.includes("APPROV") || dec.includes("REFUND") || dec.includes("EXECUTED") || (d.blocked_rules || []).some((r) => String(r).includes("duplicate_refund"));
  if (isFinal) {
    el("disputeSubmitBtn").disabled = true;
    el("disputeSubmitBtn").textContent = dec;
    if (orderId === lastOrderId) {
      el("endedDisputeBtn").classList.add("hidden");
    }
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
    ${d.dispute_dossier?.dispute_id ? `<span class="mono">Dispute: ${esc(d.dispute_dossier.dispute_id)}</span>` : ""}
  `;
  appendBubble("agent", `${tr().disputeTitle}: ${dec}\n${summary || ""}`, orderId);
}

el("closeDisputeModalBtn").addEventListener("click", closeDisputeModal);
el("disputeCancelBtn").addEventListener("click", closeDisputeModal);
el("disputeModal").addEventListener("click", (e) => {
  if (e.target === el("disputeModal")) closeDisputeModal();
});
el("disputeSubmitBtn").addEventListener("click", submitDispute);

el("sendBtn").addEventListener("click", () => sendMessage());
el("chatInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});
el("micBtn").addEventListener("click", toggleMic);

el("openPayModalBtn").addEventListener("click", openPaymentModal);
el("cancelBasketBtn").addEventListener("click", () => sendMessage(tr().cancelWord, false));

el("closePayModalBtn").addEventListener("click", closePaymentModal);
el("modalBackBtn").addEventListener("click", closePaymentModal);
document.querySelectorAll(".pay-method-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    payRail = btn.dataset.rail;
    localStorage.setItem(RAIL_KEY, payRail);
    syncPayMethodButtons();
    if (currentTurn) renderBasket(currentTurn);
    const mid = getMandateId();
    if (mid) {
      await patchMandate(mid, { payment_rail: payRail });
    }
  });
});
el("payModal").addEventListener("click", (e) => {
  if (e.target === el("payModal")) closePaymentModal();
});
el("modalConfirmPayBtn").addEventListener("click", async () => {
  el("modalConfirmPayBtn").disabled = true;
  el("modalConfirmPayBtn").textContent = tr().paying;
  closePaymentModal();
  await sendMessage("", true);
});

/* --- Init --------------------------------------------------------------- */

if (window.Telegram?.WebApp) {
  try {
    window.Telegram.WebApp.ready();
    window.Telegram.WebApp.expand();
  } catch {}
}

updateTtsButton();
applyLanguage();
await Promise.all([refreshHistory(), openSession(sessionId)]);
