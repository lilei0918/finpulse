/** OMS v1 接口封装：统一超时、错误解析与「状态未知」语义。 */
import type {
  Account, ConditionalOrder, Depth, ExchangeCapability, FillRow, OmsOrder,
  OrderPayload, Portfolio, Preview, TradingStatus,
} from "./types";

const TIMEOUT_MS = 12_000;

export class TradingApiError extends Error {
  status: number;
  body: unknown;
  constructor(message: string, status: number, body: unknown) {
    super(message);
    this.name = "TradingApiError";
    this.status = status;
    this.body = body;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const response = await fetch(path, { cache: "no-store", ...init, signal: controller.signal });
    const text = await response.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      body = { error: text.slice(0, 200) };
    }
    if (!response.ok) {
      const detail = (body as { error?: string } | null)?.error;
      throw new TradingApiError(detail || `HTTP ${response.status}`, response.status, body);
    }
    return body as T;
  } catch (exc) {
    if (exc instanceof TradingApiError) throw exc;
    if ((exc as Error)?.name === "AbortError") {
      throw new TradingApiError("请求超时（12s）", 0, null);
    }
    throw new TradingApiError(String((exc as Error)?.message || exc), 0, null);
  } finally {
    window.clearTimeout(timer);
  }
}

const jsonPost = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const tradingApi = {
  status: () => request<TradingStatus>("/api/trading/v1/status"),
  account: (id: string) => request<Account>(`/api/trading/v1/account/${encodeURIComponent(id)}`),
  orders: (id: string) => request<{ orders?: OmsOrder[] }>(`/api/trading/v1/orders/${encodeURIComponent(id)}`),
  fills: (id: string) => request<{ fills?: FillRow[] }>(`/api/trading/v1/fills/${encodeURIComponent(id)}`),
  conditionals: (id: string) =>
    request<{ orders?: ConditionalOrder[] }>(`/api/trading/v1/conditional?account_id=${encodeURIComponent(id)}`),
  capabilities: () => request<{ capabilities?: ExchangeCapability[] }>("/api/trading/v1/capabilities"),
  portfolio: () => request<Portfolio>("/api/trading/v1/portfolio"),
  depth: (id: string, symbol: string, limit = 15) =>
    request<Depth>(`/api/trading/v1/market/${encodeURIComponent(id)}/depth?symbol=${encodeURIComponent(symbol)}&limit=${limit}`),
  preview: (payload: OrderPayload) => request<Preview>("/api/trading/v1/risk-preview", jsonPost(payload)),
  submit: (payload: OrderPayload) =>
    request<{ quality: string; order?: OmsOrder & { reason?: string }; error?: string }>(
      "/api/trading/v1/order", jsonPost(payload)),
  close: (payload: { account_id: string; symbol: string; qty?: string; fraction?: number;
    position_side?: string }) =>
    request<{ quality: string; order?: OmsOrder; error?: string }>("/api/trading/v1/close", jsonPost(payload)),
  cancel: (accountId: string, localId: string) =>
    request<{ quality: string; order?: OmsOrder; error?: string }>(
      `/api/trading/v1/orders/${encodeURIComponent(accountId)}/${encodeURIComponent(localId)}/cancel`,
      { method: "POST" }),
  reconcile: (accountId: string, localId: string) =>
    request<{ quality: string; order?: OmsOrder; error?: string }>(
      `/api/trading/v1/orders/${encodeURIComponent(accountId)}/${encodeURIComponent(localId)}/reconcile`,
      { method: "POST" }),
  cancelAll: (accountId: string) =>
    request<{ quality: string; canceled?: number; error?: string }>(
      `/api/trading/v1/cancel-all/${encodeURIComponent(accountId)}`, { method: "POST" }),
  modify: (accountId: string, localId: string, body: { price: string; qty: string }) =>
    request<{ quality: string; order?: OmsOrder; error?: string }>(
      `/api/trading/v1/orders/${encodeURIComponent(accountId)}/${encodeURIComponent(localId)}/modify`,
      jsonPost(body)),
  createConditional: (payload: Record<string, unknown>) =>
    request<{ quality: string; conditional?: ConditionalOrder; error?: string }>(
      "/api/trading/v1/conditional", jsonPost(payload)),
  cancelConditional: (id: string) =>
    request<{ quality: string; error?: string }>(
      `/api/trading/v1/conditional/${encodeURIComponent(id)}`, { method: "DELETE" }),
  cancelAllConditionals: (accountId: string) =>
    request<{ quality: string; canceled?: number; error?: string }>(
      `/api/trading/v1/conditional/cancel-all/${encodeURIComponent(accountId)}`, { method: "POST" }),
  emergencyStop: (enabled: boolean) =>
    request<{ emergency_stop?: boolean; error?: string }>(
      "/api/trading/v1/risk/emergency-stop", jsonPost({ enabled })),
};
