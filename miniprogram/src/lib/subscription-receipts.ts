import { API_BASE } from "../config";

export type SubscriptionReceipt = {
  kind: string;
  templateId: string;
  receiptId: string;
  legacyGrantId?: string;
};

type AccountReceipts = {
  loaded: boolean;
  pending: Map<string, SubscriptionReceipt>;
};

const accounts = new Map<string, AccountReceipts>();
const active = new Set<string>();
const isUuid = (value: unknown): value is string =>
  typeof value === "string" && /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(value);
const storageKey = (memberId: string) => `intel-subscriptions:${API_BASE}:${memberId}`;
let sequence = 0;

function receiptId() {
  const hex = Array.from({ length: 24 }, () => Math.floor(Math.random() * 16).toString(16)).join("");
  const variant = (8 | (parseInt(hex[17], 16) & 3)).toString(16);
  const suffix = (++sequence).toString(16).padStart(8, "0").slice(-8);
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-${variant}${hex.slice(17, 20)}-${hex.slice(20)}${suffix}`;
}

function account(memberId: string): AccountReceipts {
  let state = accounts.get(memberId);
  if (!state) {
    state = { loaded: false, pending: new Map() };
    accounts.set(memberId, state);
  }
  if (state.loaded) return state;
  try {
    const stored = wx.getStorageSync(storageKey(memberId));
    if (stored?.version === 2 && Array.isArray(stored.pending)) {
      for (const item of stored.pending) {
        if (typeof item?.kind !== "string" || typeof item.templateId !== "string" || !isUuid(item.receiptId)) continue;
        if (!state.pending.has(item.receiptId)) state.pending.set(item.receiptId, item);
      }
    } else if (stored && typeof stored === "object") {
      for (const [kind, value] of Object.entries(stored)) {
        const legacy = value as { templateId?: unknown; grantId?: unknown } | null;
        if (typeof legacy?.templateId !== "string") continue;
        const legacyGrantId = isUuid(legacy.grantId) ? legacy.grantId.toLowerCase() : undefined;
        const id = legacyGrantId ?? receiptId();
        if (!state.pending.has(id))
          state.pending.set(id, { kind, templateId: legacy.templateId, receiptId: id, legacyGrantId });
      }
    }
    state.loaded = true;
  } catch {
    return state;
  }
  return state;
}

function persist(memberId: string, state: AccountReceipts) {
  if (!state.loaded) return;
  try {
    wx.setStorageSync(storageKey(memberId), { version: 2, pending: [...state.pending.values()] });
  } catch {
    return;
  }
  if (!state.pending.size) accounts.delete(memberId);
}

export function pendingSubscriptions(memberId: string, templates: Record<string, string>) {
  return [...account(memberId).pending.values()].filter(
    ({ kind, templateId }) => Object.prototype.hasOwnProperty.call(templates, kind) && templates[kind] === templateId,
  );
}

export function rememberSubscription(memberId: string, kind: string, templateId: string) {
  const state = account(memberId);
  const receipt = { kind, templateId, receiptId: receiptId() };
  state.pending.set(receipt.receiptId, receipt);
  persist(memberId, state);
  return receipt;
}

export function persistSubscriptions(memberId: string) {
  persist(memberId, account(memberId));
}

export function finishSubscription(memberId: string, receipt: SubscriptionReceipt) {
  const state = account(memberId);
  state.pending.delete(receipt.receiptId);
  persist(memberId, state);
}

export function lockSubscription(memberId: string, kind: string, templateId: string) {
  const key = JSON.stringify([memberId, kind, templateId]);
  if (active.has(key)) return null;
  active.add(key);
  return () => active.delete(key);
}
