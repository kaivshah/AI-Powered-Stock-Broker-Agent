"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  uploadHoldings,
  listSnapshots,
  getSnapshot,
  generateSignals,
  UploadResponse,
  HoldingRow,
  SnapshotSummary,
  ApiError,
} from "@/lib/api";

export default function PortfolioPage() {
  const router = useRouter();
  const fileRef = useRef<HTMLInputElement>(null);

  const [snapshots, setSnapshots] = useState<SnapshotSummary[]>([]);
  const [activeSnapshotId, setActiveSnapshotId] = useState<string | null>(
    null
  );
  const [holdings, setHoldings] = useState<HoldingRow[]>([]);
  const [metrics, setMetrics] = useState<UploadResponse["metrics"] | null>(
    null
  );
  const [uploading, setUploading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    loadSnapshots();
  }, []);

  async function loadSnapshots() {
    try {
      const res = await listSnapshots();
      setSnapshots(res.snapshots);
      if (res.snapshots.length > 0 && !activeSnapshotId) {
        selectSnapshot(res.snapshots[0].id);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load snapshots");
    }
  }

  async function selectSnapshot(id: string) {
    setActiveSnapshotId(id);
    try {
      const res = await getSnapshot(id);
      setHoldings(res.holdings);
      setMetrics(null); // full metrics only available right after upload
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load snapshot");
    }
  }

  async function handleUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    setMessage(null);
    try {
      const res = await uploadHoldings(file);
      setHoldings(res.holdings);
      setMetrics(res.metrics);
      setActiveSnapshotId(res.snapshot_id);
      setMessage(
        `Uploaded ${res.holdings.length} holdings (parse confidence ${(
          res.parse_confidence * 100
        ).toFixed(0)}%)`
      );
      await loadSnapshots();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Upload failed");
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  async function handleGenerateSignals() {
    if (!activeSnapshotId) return;
    setGenerating(true);
    setError(null);
    setMessage(null);
    try {
      const res = await generateSignals(activeSnapshotId);
      setMessage(`Generated ${res.total_count} signal(s).`);
      router.push("/dashboard/signals");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Signal generation failed");
    } finally {
      setGenerating(false);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-semibold">Portfolio</h1>
        <div className="flex gap-2">
          <input
            ref={fileRef}
            type="file"
            accept=".csv,.pdf,.xlsx,.xls"
            onChange={handleUpload}
            className="hidden"
            id="file-upload"
          />
          <label
            htmlFor="file-upload"
            className="cursor-pointer rounded-lg border border-gray-700 px-4 py-2 text-sm hover:bg-gray-800"
          >
            {uploading ? "Uploading..." : "Upload holdings"}
          </label>
          <button
            onClick={handleGenerateSignals}
            disabled={!activeSnapshotId || generating}
            className="rounded-lg bg-white px-4 py-2 text-sm font-medium text-black hover:bg-gray-200 disabled:opacity-40"
          >
            {generating ? "Generating..." : "Generate signals"}
          </button>
        </div>
      </div>

      {error && (
        <p className="rounded-lg bg-red-950/40 px-3 py-2 text-xs text-red-400">
          {error}
        </p>
      )}
      {message && (
        <p className="rounded-lg bg-emerald-950/40 px-3 py-2 text-xs text-emerald-400">
          {message}
        </p>
      )}

      {snapshots.length > 1 && (
        <div className="flex gap-2 overflow-x-auto pb-1">
          {snapshots.map((s) => (
            <button
              key={s.id}
              onClick={() => selectSnapshot(s.id)}
              className={`whitespace-nowrap rounded-lg border px-3 py-1.5 text-xs ${
                activeSnapshotId === s.id
                  ? "border-white text-white"
                  : "border-gray-800 text-gray-400 hover:text-white"
              }`}
            >
              {s.filename} · {new Date(s.created_at).toLocaleDateString()}
            </button>
          ))}
        </div>
      )}

      {metrics && (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
          <MetricCard
            label="Total value"
            value={`$${metrics.total_value_inr.toLocaleString(undefined, {
              maximumFractionDigits: 0,
            })}`}
          />
          <MetricCard
            label="Unrealised P&L"
            value={`${metrics.total_unrealised_pnl_pct >= 0 ? "+" : ""}${(
              metrics.total_unrealised_pnl_pct * 100
            ).toFixed(1)}%`}
            positive={metrics.total_unrealised_pnl_pct >= 0}
          />
          <MetricCard
            label="Portfolio beta"
            value={metrics.portfolio_beta.toFixed(2)}
          />
          <MetricCard
            label="Diversification"
            value={metrics.diversification_score.toFixed(2)}
          />
          <MetricCard
            label="Concentration risk"
            value={metrics.concentration_risk}
            capitalize
          />
        </div>
      )}

      <div className="panel overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-gray-800 text-left text-xs uppercase text-gray-500">
              <th className="px-4 py-3">Ticker</th>
              <th className="px-4 py-3">Qty</th>
              <th className="px-4 py-3">Avg cost</th>
              <th className="px-4 py-3">Current</th>
              <th className="px-4 py-3">P&L</th>
              <th className="px-4 py-3">Weight</th>
              <th className="px-4 py-3">RSI</th>
            </tr>
          </thead>
          <tbody>
            {holdings.map((h) => (
              <tr key={h.id} className="border-b border-gray-900">
                <td className="px-4 py-3 font-medium">{h.ticker}</td>
                <td className="px-4 py-3 text-gray-400">{h.quantity}</td>
                <td className="px-4 py-3 text-gray-400">
                  ${h.average_cost.toFixed(2)}
                </td>
                <td className="px-4 py-3">
                  {h.current_price ? `$${h.current_price.toFixed(2)}` : "—"}
                </td>
                <td
                  className={`px-4 py-3 ${
                    (h.pnl_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  {h.pnl_pct != null
                    ? `${h.pnl_pct >= 0 ? "+" : ""}${h.pnl_pct.toFixed(1)}%`
                    : "—"}
                </td>
                <td className="px-4 py-3 text-gray-400">
                  {h.weight_pct != null ? `${h.weight_pct.toFixed(1)}%` : "—"}
                </td>
                <td className="px-4 py-3 text-gray-400">
                  {h.rsi != null ? h.rsi.toFixed(0) : "—"}
                </td>
              </tr>
            ))}
            {holdings.length === 0 && (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-center text-gray-500">
                  No holdings yet — upload a CSV, PDF, or XLSX to get started.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function MetricCard({
  label,
  value,
  positive,
  capitalize,
}: {
  label: string;
  value: string;
  positive?: boolean;
  capitalize?: boolean;
}) {
  return (
    <div className="panel p-4">
      <p className="text-xs text-gray-500">{label}</p>
      <p
        className={`mt-1 text-lg font-semibold ${
          positive === true
            ? "text-emerald-400"
            : positive === false
            ? "text-red-400"
            : ""
        } ${capitalize ? "capitalize" : ""}`}
      >
        {value}
      </p>
    </div>
  );
}
