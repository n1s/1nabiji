/* 1nabiji frontend — shared API helpers.
 * Matches backend monolith routes without any build step.
 */

const MANDATE_KEY = "1nabiji_mandate_id";

export function getMandateId() {
  return localStorage.getItem(MANDATE_KEY) || "";
}

export function setMandateId(id) {
  if (id) localStorage.setItem(MANDATE_KEY, id);
  return id;
}

async function request(method, path, body) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  try {
    const res = await fetch(path, init);
    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    return { ok: res.ok, status: res.status, data, error: res.ok ? null : data };
  } catch (err) {
    return { ok: false, status: 0, data: null, error: String(err) };
  }
}

export const api = {
  get: (p) => request("GET", p),
  post: (p, b) => request("POST", p, b),
  patch: (p, b) => request("PATCH", p, b),
};

/* --- Chat & History ----------------------------------------------------- */

export const sendChat = (payload) => api.post("/agent/chat", payload);

export const listSessions = (limit = 40) =>
  api.get(`/agent/history?limit=${limit}`);

export const getSessionHistory = (sessionId, limit = 200) =>
  api.get(`/agent/history/${encodeURIComponent(sessionId)}?limit=${limit}`);

export const getSessionState = (sessionId) =>
  api.get(`/agent/sessions/${encodeURIComponent(sessionId)}`);

export const endSession = (sessionId) =>
  api.post(`/agent/history/${encodeURIComponent(sessionId)}/end`, {});

/* --- Policy / Mandates -------------------------------------------------- */

export const getMandate = (id) => api.get(`/guard/mandates/${id}`);
export const listMandates = (limit = 20) => api.get(`/guard/mandates?limit=${limit}`);
export const patchMandate = (mandateId, patch) =>
  api.patch(`/guard/mandates/${mandateId}`, patch);

export const createMandate = (patch = {}) =>
  api.post("/guard/mandates", {
    principal: patch.principal || "family",
    beneficiary: patch.beneficiary || "parent",
    payment_rail: patch.payment_rail || "tbc_sandbox_gel",
    daily_limit_gel: Number(patch.daily_limit_gel ?? 60),
    per_order_auto_limit_gel: Number(patch.per_order_auto_limit_gel ?? 40),
    auto_refund_limit_gel: Number(patch.auto_refund_limit_gel ?? 25),
    max_orders_per_day: Number(patch.max_orders_per_day ?? 2),
    delivery_address: patch.delivery_address || "Tbilisi, Rustaveli Ave 12",
    categories_allowed: patch.categories_allowed,
    categories_blocked: patch.categories_blocked,
    merchants_allowed: patch.merchants_allowed,
  });

/* --- Approvals / Orders / Cards ----------------------------------------- */

export const listHitl = (limit = 25) => api.get(`/guard/hitl?limit=${limit}`);

export const decideHitl = (hitlId, { approve, decidedBy, note, biometricVerified }) =>
  api.post(`/policy/hitl/${hitlId}/approve-and-execute`, {
    approve,
    decided_by: decidedBy || "family",
    note: note || (approve ? "Approved from family panel" : "Declined from family panel"),
    biometric_verified: !!biometricVerified,
    sync_merchant_checkout: true,
  });

export const listAudit = (limit = 40) => api.get(`/guard/audit?limit=${limit}`);
export const listPayments = (limit = 25) => api.get(`/payment/history?limit=${limit}`);
export const listCards = () => api.get("/payment/cards");

/* --- Disputes & Refunds ------------------------------------------------- */

export const submitRefundOrDispute = (payload) => api.post("/agent/refund", payload);

export const disputeEscrowSign = (payload) =>
  api.post("/solana/escrow/dispute-refund", payload);

/* --- Wallet / Solana Devnet --------------------------------------------- */

export const getSolanaStatus = () => api.get("/solana/wallet/status");

export const topUpSolana = (amountUsdc = 25) =>
  api.post("/solana/devnet/bootstrap", { amount_usdc: Number(amountUsdc) });

export const approveSolanaDelegate = (amountUsdc = 25) =>
  api.post("/solana/wallet/approve", { amount_usdc: Number(amountUsdc) });

export const freezeSolanaWallet = () => api.post("/solana/wallet/revoke", {});

/* --- Formatting --------------------------------------------------------- */

export const gel = (v) => `${Number(v ?? 0).toFixed(2)} ₾`;

export function formatTime(iso, locale) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16);
  return d.toLocaleString(locale || undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[c]);
}
