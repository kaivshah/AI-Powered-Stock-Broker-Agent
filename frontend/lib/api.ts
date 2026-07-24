/**
 * lib/api.ts
 *
 * Typed client for the Stock Broker Agent FastAPI backend.
 * All requests go to /api/* which Next.js rewrites to the backend
 * (see next.config.js) so no CORS setup is needed.
 *
 * Auth: JWT stored in localStorage under "sba_token". Every authenticated
 * request attaches `Authorization: Bearer <token>`.
 *
 * Notifications are email-only in this build (Phase 3 implements Resend
 * email delivery; Telegram/push were never wired up). The registration
 * payload therefore never sends notification_channel -- the backend
 * defaults every new account to "email".
 */

const TOKEN_KEY = "sba_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string) {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

/**
 * FastAPI/Pydantic validation errors come back as:
 *   { "detail": [ { "type": "...", "loc": ["body","password"], "msg": "...", "input": ... } ] }
 * Flatten that into a single human-readable string instead of letting the
 * raw array/objects leak into a UI that expects a plain string.
 */
function flattenDetail(body: any): string {
  const detail = body?.detail;
  if (Array.isArray(detail)) {
    return detail
      .map((e: any) => {
        const field = Array.isArray(e?.loc) ? e.loc[e.loc.length - 1] : "";
        const msg = e?.msg || JSON.stringify(e);
        return field ? `${field}: ${msg}` : msg;
      })
      .join(" | ");
  }
  if (typeof detail === "string") return detail;
  if (detail) return JSON.stringify(detail);
  return "Something went wrong";
}

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string>),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (!(options.body instanceof FormData) && options.body) {
    headers["Content-Type"] = "application/json";
  }

  const res = await fetch(`/api/v1${path}`, { ...options, headers });

  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new ApiError(401, "Session expired");
  }

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = flattenDetail(body);
    } catch {
      /* response wasn't JSON -- keep statusText */
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) return {} as T;
  return res.json();
}

// ── Auth ──────────────────────────────────────────────────────────────────────

export type RiskTolerance = "conservative" | "moderate" | "aggressive";

export interface User {
  id: string;
  email: string;
  full_name: string;
  risk_tolerance: RiskTolerance;
  investment_horizon_years: number;
  max_single_stock_pct: number;
  notification_channel: string;
  min_confidence_threshold: number;
  is_active: boolean;
  created_at: string;
}

export async function login(email: string, password: string) {
  const res = await request<{ access_token: string; token_type: string }>(
    "/auth/login",
    { method: "POST", body: JSON.stringify({ email, password }) }
  );
  setToken(res.access_token);
  return res;
}

export interface RegisterPayload {
  email: string;
  password: string;
  full_name: string;
  // Optional portfolio-preference fields -- all have backend defaults
  // (moderate / 3 years / 20%), so callers may omit them entirely.
  risk_tolerance?: RiskTolerance;
  investment_horizon_years?: number;
  max_single_stock_pct?: number;
  // NOTE: notification_channel is intentionally NOT exposed here.
  // Only email notifications are implemented; the backend defaults
  // every new account to "email" automatically.
}

export async function register(payload: RegisterPayload) {
  return request<User>("/auth/register", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getMe() {
  return request<User>("/auth/me");
}

// ── Holdings ──────────────────────────────────────────────────────────────────

export interface HoldingRow {
  id: string;
  ticker: string;
  company_name: string | null;
  quantity: number;
  average_cost: number;
  current_price: number | null;
  sector: string | null;
  exchange: string | null;
  invested_value: number;
  current_value: number | null;
  pnl: number | null;
  pnl_pct: number;
  weight_pct: number | null;
  rsi?: number | null;
  macd_signal?: string | null;
}

export interface PortfolioMetrics {
  total_value_inr: number;
  total_invested_inr: number;
  total_unrealised_pnl: number;
  total_unrealised_pnl_pct: number;
  portfolio_beta: number;
  diversification_score: number;
  concentration_risk: string;
  sector_distribution: Record<string, number>;
  top_holding_weight: number;
  holdings_count: number;
}

export interface UploadResponse {
  snapshot_id: string;
  filename: string;
  parsed_at: string;
  parse_confidence: number;
  parse_warnings: string[];
  metrics: PortfolioMetrics;
  holdings: HoldingRow[];
}

export async function uploadHoldings(file: File) {
  const form = new FormData();
  form.append("file", file);
  return request<UploadResponse>("/holdings/upload", {
    method: "POST",
    body: form,
  });
}

export interface SnapshotSummary {
  id: string;
  filename: string;
  file_type: string;
  total_value: number | null;
  total_holdings: number;
  parse_status: string;
  created_at: string;
}

export async function listSnapshots() {
  return request<{ snapshots: SnapshotSummary[] }>("/holdings/snapshots");
}

export async function getSnapshot(snapshotId: string) {
  return request<{ snapshot: any; holdings: HoldingRow[] }>(
    `/holdings/snapshots/${snapshotId}`
  );
}

// ── Signals ───────────────────────────────────────────────────────────────────

export interface AgentScore {
  agent: string;
  action: string;
  confidence_pct: number;
  score?: number;
  weight_used?: number;
  weighted_contribution?: number;
  key_factors?: string[];
  reasoning_snippet?: string;
}

export interface TopReason {
  rank: number;
  reason: string;
  source: string;
  weight: number;
  bullish: boolean;
}

export interface Signal {
  id: string;
  ticker: string;
  company_name: string | null;
  action: "buy" | "hold" | "sell" | "reduce";
  confidence_pct: number;
  signal_price: number;
  target_price: number | null;
  stop_loss: number | null;
  rsi: number | null;
  macd_signal: string | null;
  sector: string | null;
  primary_reason: string | null;
  rationale: string | null;
  counter_argument: string | null;
  risk_flags: string | null;
  agent_agreement: number | null;
  news_sentiment_score: number | null;
  news_headline_count: number | null;
  top_3_reasons_json: string | null;
  status: "pending" | "sent" | "expired" | "acknowledged";
  expires_at: string | null;
  created_at: string;
}

export interface StructuredSignal {
  ticker: string;
  action: string;
  confidence_pct: number;
  signal_price: number;
  target_price: number | null;
  stop_loss: number | null;
  risk_reward_ratio: number | null;
  agent_agreement: number;
  weighted_score: number;
  agent_scores: AgentScore[];
  dissenting_agents: string[];
  primary_reason: string;
  top_3_reasons: TopReason[];
  full_rationale: string;
  counter_argument: string;
  risk_flags: string[];
  signal_id: string;
  data_sources: string[];
}

export async function generateSignals(snapshotId: string) {
  return request<{
    signals: Signal[];
    structured: StructuredSignal[];
    total_count: number;
  }>(`/signals/generate/${snapshotId}`, { method: "POST" });
}

export async function listSignals(statusFilter?: string) {
  const qs = statusFilter ? `?status=${statusFilter}` : "";
  return request<{ signals: Signal[]; total_count: number }>(
    `/signals/${qs}`
  );
}

export async function getSignal(signalId: string) {
  return request<Signal>(`/signals/${signalId}`);
}

export async function submitFeedback(
  signalId: string,
  payload: {
    action_taken: "traded" | "skipped";
    qty_traded?: number;
    price_traded?: number;
    skip_reason?: "too_risky" | "already_held" | "disagree" | "saw_too_late";
  }
) {
  return request(`/signals/${signalId}/feedback`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

// ── Evaluation (Phase 4) ─────────────────────────────────────────────────────

export interface AccuracyBucket {
  signals: number;
  evaluated: number;
  correct: number;
  accuracy: number | null;
  avg_alpha: number | null;
}

export interface AccuracyReport {
  total_signals: number;
  total_traded: number;
  total_skipped: number;
  total_expired: number;
  follow_through_rate: number;
  overall_accuracy: number;
  avg_alpha_pct: number | null;
  avg_pnl_pct: number | null;
  by_agent: Record<string, AccuracyBucket>;
  by_sector: Record<string, AccuracyBucket>;
  by_confidence_band: Record<string, AccuracyBucket>;
  by_action: Record<string, AccuracyBucket>;
  skip_reasons: Record<string, number>;
  rolling_30d_accuracy: number | null;
  rolling_30d_alpha_pct: number | null;
}

export async function getAccuracyReport(lookbackDays = 90) {
  return request<AccuracyReport>(
    `/evaluation/accuracy?lookback_days=${lookbackDays}`
  );
}

export interface AgentWeights {
  user_id: string;
  min_confidence_threshold: number;
  weights: Record<
    string,
    {
      current_weight: number;
      default_weight: number;
      drift: number;
      sample_size: number;
      rolling_accuracy: number | null;
      last_updated: string | null;
    }
  >;
  weights_sum: number;
}

export async function getAgentWeights() {
  return request<AgentWeights>("/evaluation/weights");
}

export interface SignalHistoryItem {
  signal_id: string;
  ticker: string;
  action: string;
  confidence_pct: number;
  signal_price: number;
  sector: string | null;
  action_taken: string | null;
  skip_reason: string | null;
  pnl_pct: number | null;
  alpha_pct: number | null;
  was_correct: boolean | null;
  confidence_band: string | null;
  created_at: string | null;
}

export async function getSignalHistory(limit = 50, offset = 0) {
  return request<{ total: number; signals: SignalHistoryItem[] }>(
    `/evaluation/signals/history?limit=${limit}&offset=${offset}`
  );
}

// ── Notifications (Phase 3, email-only) ──────────────────────────────────────
// Telegram/push were never implemented -- these preferences only ever
// govern email delivery via Resend.

export interface NotificationPrefs {
  email_notifications_enabled: boolean;
  notify_on_buy: boolean;
  notify_on_sell: boolean;
  notify_on_hold: boolean;
  notify_on_reduce: boolean;
  daily_digest_enabled: boolean;
  min_confidence_for_email: number;
}

export async function getNotificationPrefs() {
  return request<NotificationPrefs>("/notifications/preferences");
}

export async function updateNotificationPrefs(
  payload: Partial<NotificationPrefs>
) {
  return request<NotificationPrefs>("/notifications/preferences", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export { ApiError };