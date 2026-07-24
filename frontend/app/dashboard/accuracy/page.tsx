"use client";

import { useEffect, useState } from "react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Cell,
  LineChart,
  Line,
  Legend,
} from "recharts";
import {
  getAccuracyReport,
  getAgentWeights,
  getSignalHistory,
  AccuracyReport,
  AgentWeights,
  SignalHistoryItem,
  ApiError,
} from "@/lib/api";

const AGENT_COLORS: Record<string, string> = {
  analyst: "#3B82F6",
  sentiment: "#A78BFA",
  risk: "#F59E0B",
  catalyst: "#10B981",
};

export default function AccuracyPage() {
  const [report, setReport] = useState<AccuracyReport | null>(null);
  const [weights, setWeights] = useState<AgentWeights | null>(null);
  const [history, setHistory] = useState<SignalHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    load();
  }, []);

  async function load() {
    setLoading(true);
    try {
      const [r, w, h] = await Promise.all([
        getAccuracyReport(90),
        getAgentWeights(),
        getSignalHistory(30),
      ]);
      setReport(r);
      setWeights(w);
      setHistory(h.signals);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load accuracy data");
    } finally {
      setLoading(false);
    }
  }

  if (loading) return <p className="text-gray-500">Loading accuracy report...</p>;
  if (error)
    return (
      <p className="rounded-lg bg-red-950/40 px-3 py-2 text-xs text-red-400">
        {error}
      </p>
    );
  if (!report) return null;

  const agentChartData = Object.entries(report.by_agent).map(
    ([agent, stats]) => ({
      agent,
      accuracy: stats.accuracy != null ? Math.round(stats.accuracy * 100) : 0,
      evaluated: stats.evaluated,
    })
  );

  const bandOrder = ["50-60", "60-70", "70-80", "80-90", "90+"];
  const bandChartData = bandOrder
    .filter((b) => report.by_confidence_band[b])
    .map((b) => ({
      band: b,
      accuracy: Math.round((report.by_confidence_band[b].accuracy ?? 0) * 100),
      evaluated: report.by_confidence_band[b].evaluated,
    }));

  // Rolling accuracy over time from signal history, oldest first
  const rollingData = [...history]
    .filter((h) => h.was_correct !== null)
    .reverse()
    .map((h, i, arr) => {
      const upToHere = arr.slice(0, i + 1);
      const correct = upToHere.filter((x) => x.was_correct).length;
      return {
        index: i + 1,
        ticker: h.ticker,
        rollingAccuracy: Math.round((correct / upToHere.length) * 100),
      };
    });

  return (
    <div className="space-y-8">
      <h1 className="text-lg font-semibold">Accuracy Report</h1>

      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <StatCard
          label="Overall accuracy"
          value={`${(report.overall_accuracy * 100).toFixed(0)}%`}
        />
        <StatCard
          label="Follow-through rate"
          value={`${(report.follow_through_rate * 100).toFixed(0)}%`}
        />
        <StatCard
          label="Avg alpha vs S&P"
          value={
            report.avg_alpha_pct != null
              ? `${report.avg_alpha_pct >= 0 ? "+" : ""}${report.avg_alpha_pct.toFixed(1)}%`
              : "—"
          }
          positive={report.avg_alpha_pct != null ? report.avg_alpha_pct >= 0 : undefined}
        />
        <StatCard label="Total signals" value={String(report.total_signals)} />
      </div>

      {rollingData.length > 1 && (
        <div className="panel p-5">
          <h2 className="mb-4 text-sm font-medium text-gray-300">
            Rolling hit rate over time
          </h2>
          <ResponsiveContainer width="100%" height={220}>
            <LineChart data={rollingData}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
              <XAxis dataKey="index" tick={{ fontSize: 11, fill: "#6B7280" }} />
              <YAxis
                domain={[0, 100]}
                tick={{ fontSize: 11, fill: "#6B7280" }}
                unit="%"
              />
              <Tooltip
                contentStyle={{
                  background: "#111722",
                  border: "1px solid #1F2937",
                  borderRadius: 8,
                  fontSize: 12,
                }}
                formatter={(v: number) => [`${v}%`, "Rolling accuracy"]}
                labelFormatter={(i) => `Signal #${i}`}
              />
              <Line
                type="monotone"
                dataKey="rollingAccuracy"
                stroke="#3B82F6"
                strokeWidth={2}
                dot={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <div className="panel p-5">
          <h2 className="mb-4 text-sm font-medium text-gray-300">
            Accuracy by agent
          </h2>
          {agentChartData.length === 0 ? (
            <p className="text-xs text-gray-500">
              Not enough evaluated signals yet.
            </p>
          ) : (
            <ResponsiveContainer width="100%" height={200}>
              <BarChart data={agentChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                <XAxis
                  dataKey="agent"
                  tick={{ fontSize: 11, fill: "#6B7280" }}
                />
                <YAxis
                  domain={[0, 100]}
                  tick={{ fontSize: 11, fill: "#6B7280" }}
                  unit="%"
                />
                <Tooltip
                  contentStyle={{
                    background: "#111722",
                    border: "1px solid #1F2937",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="accuracy" radius={[4, 4, 0, 0]}>
                  {agentChartData.map((entry) => (
                    <Cell
                      key={entry.agent}
                      fill={AGENT_COLORS[entry.agent] || "#6B7280"}
                    />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        <div className="panel p-5">
          <h2 className="mb-4 text-sm font-medium text-gray-300">
            Accuracy by confidence band
          </h2>
          {bandChartData.length === 0 ? (
            <p className="text-xs text-gray-500">
              Not enough evaluated signals yet.
            </p>
          ) : (
            <ResponsiveContainer width="100%" height={200}>
              <BarChart data={bandChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                <XAxis dataKey="band" tick={{ fontSize: 11, fill: "#6B7280" }} />
                <YAxis
                  domain={[0, 100]}
                  tick={{ fontSize: 11, fill: "#6B7280" }}
                  unit="%"
                />
                <Tooltip
                  contentStyle={{
                    background: "#111722",
                    border: "1px solid #1F2937",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="accuracy" fill="#3B82F6" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      {weights && (
        <div className="panel p-5">
          <h2 className="mb-1 text-sm font-medium text-gray-300">
            Personalized agent weights
          </h2>
          <p className="mb-4 text-xs text-gray-500">
            How much each agent influences your signals, vs the global
            default. Drift shows how the personalization engine has adjusted
            weights based on your accuracy history.
          </p>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            {Object.entries(weights.weights).map(([agent, w]) => (
              <div key={agent} className="rounded-lg border border-gray-800 p-3">
                <p className="text-xs capitalize text-gray-400">{agent}</p>
                <p className="mt-1 text-lg font-semibold">
                  {(w.current_weight * 100).toFixed(0)}%
                </p>
                <p
                  className={`text-xs ${
                    w.drift > 0
                      ? "text-emerald-400"
                      : w.drift < 0
                      ? "text-red-400"
                      : "text-gray-500"
                  }`}
                >
                  {w.drift > 0 ? "+" : ""}
                  {(w.drift * 100).toFixed(1)}pp vs default
                </p>
                <p className="mt-1 text-xs text-gray-600">
                  {w.sample_size} samples
                </p>
              </div>
            ))}
          </div>
        </div>
      )}

      {Object.keys(report.skip_reasons).length > 0 && (
        <div className="panel p-5">
          <h2 className="mb-3 text-sm font-medium text-gray-300">
            Skip reasons
          </h2>
          <div className="flex flex-wrap gap-2">
            {Object.entries(report.skip_reasons).map(([reason, count]) => (
              <span
                key={reason}
                className="rounded-md bg-gray-800 px-3 py-1.5 text-xs text-gray-300"
              >
                {reason.replace(/_/g, " ")}: {count}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function StatCard({
  label,
  value,
  positive,
}: {
  label: string;
  value: string;
  positive?: boolean;
}) {
  return (
    <div className="panel p-4">
      <p className="text-xs text-gray-500">{label}</p>
      <p
        className={`mt-1 text-xl font-semibold ${
          positive === true
            ? "text-emerald-400"
            : positive === false
            ? "text-red-400"
            : ""
        }`}
      >
        {value}
      </p>
    </div>
  );
}
