"use client";

import { useEffect, useState } from "react";
import { listSignals, submitFeedback, Signal, ApiError } from "@/lib/api";
import ActionBadge from "@/components/ActionBadge";

const SKIP_REASONS = [
  { value: "too_risky", label: "Too risky" },
  { value: "already_held", label: "Already held" },
  { value: "disagree", label: "Disagree" },
  { value: "saw_too_late", label: "Saw too late" },
] as const;

export default function SignalsPage() {
  const [signals, setSignals] = useState<Signal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [skipMenuId, setSkipMenuId] = useState<string | null>(null);
  const [feedbackDone, setFeedbackDone] = useState<Record<string, string>>(
    {}
  );

  useEffect(() => {
    load();
  }, []);

  async function load() {
    setLoading(true);
    try {
      const res = await listSignals();
      setSignals(res.signals);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load signals");
    } finally {
      setLoading(false);
    }
  }

  async function handleTraded(signal: Signal) {
    try {
      await submitFeedback(signal.id, {
        action_taken: "traded",
        qty_traded: 1,
        price_traded: signal.signal_price,
      });
      setFeedbackDone((f) => ({ ...f, [signal.id]: "traded" }));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Feedback failed");
    }
  }

  async function handleSkip(signal: Signal, reason: string) {
    try {
      await submitFeedback(signal.id, {
        action_taken: "skipped",
        skip_reason: reason as any,
      });
      setFeedbackDone((f) => ({ ...f, [signal.id]: "skipped" }));
      setSkipMenuId(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Feedback failed");
    }
  }

  function parseTopReasons(signal: Signal) {
    if (!signal.top_3_reasons_json) return [];
    try {
      return JSON.parse(signal.top_3_reasons_json);
    } catch {
      return [];
    }
  }

  if (loading) {
    return <p className="text-gray-500">Loading signals...</p>;
  }

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold">Signals</h1>

      {error && (
        <p className="rounded-lg bg-red-950/40 px-3 py-2 text-xs text-red-400">
          {error}
        </p>
      )}

      {signals.length === 0 && (
        <p className="panel p-8 text-center text-sm text-gray-500">
          No signals yet — upload holdings and generate signals from the
          Portfolio tab.
        </p>
      )}

      <div className="space-y-3">
        {signals.map((s) => {
          const isExpanded = expandedId === s.id;
          const topReasons = parseTopReasons(s);
          const done = feedbackDone[s.id];

          return (
            <div key={s.id} className="panel p-4">
              <div className="flex items-start justify-between gap-4">
                <div className="flex-1">
                  <div className="flex items-center gap-2">
                    <ActionBadge action={s.action} />
                    <span className="font-semibold">{s.ticker}</span>
                    <span className="text-xs text-gray-500">
                      {s.confidence_pct.toFixed(0)}% confidence
                    </span>
                  </div>
                  <p className="mt-2 text-sm text-gray-300">
                    {s.primary_reason}
                  </p>

                  <div className="mt-3 flex gap-4 text-xs text-gray-500">
                    <span>Price: ${s.signal_price.toFixed(2)}</span>
                    {s.target_price && (
                      <span className="text-emerald-400">
                        Target: ${s.target_price.toFixed(2)}
                      </span>
                    )}
                    {s.stop_loss && (
                      <span className="text-red-400">
                        Stop: ${s.stop_loss.toFixed(2)}
                      </span>
                    )}
                    {s.agent_agreement != null && (
                      <span>
                        Agreement: {(s.agent_agreement * 100).toFixed(0)}%
                      </span>
                    )}
                  </div>

                  <button
                    onClick={() => setExpandedId(isExpanded ? null : s.id)}
                    className="mt-2 text-xs text-gray-400 hover:text-white"
                  >
                    {isExpanded ? "Hide details" : "Show details"}
                  </button>

                  {isExpanded && (
                    <div className="mt-3 space-y-3 border-t border-gray-800 pt-3">
                      {topReasons.length > 0 && (
                        <div>
                          <p className="mb-1 text-xs font-medium text-gray-400">
                            Key drivers
                          </p>
                          {topReasons.map((r: any, i: number) => (
                            <p key={i} className="text-xs text-gray-400">
                              <span
                                className={
                                  r.bullish
                                    ? "text-emerald-400"
                                    : "text-red-400"
                                }
                              >
                                {r.bullish ? "▲" : "▼"}
                              </span>{" "}
                              {r.reason}{" "}
                              <span className="text-gray-600">
                                — {r.source}
                              </span>
                            </p>
                          ))}
                        </div>
                      )}
                      {s.rationale && (
                        <div>
                          <p className="mb-1 text-xs font-medium text-gray-400">
                            Rationale
                          </p>
                          <p className="text-xs text-gray-400">
                            {s.rationale}
                          </p>
                        </div>
                      )}
                      {s.counter_argument && (
                        <div className="rounded-lg bg-amber-950/20 p-3">
                          <p className="mb-1 text-xs font-medium text-amber-500">
                            Bear case
                          </p>
                          <p className="text-xs text-amber-200/80">
                            {s.counter_argument}
                          </p>
                        </div>
                      )}
                    </div>
                  )}
                </div>

                <div className="flex flex-col items-end gap-2">
                  {done ? (
                    <span className="rounded-md bg-gray-800 px-3 py-1.5 text-xs capitalize text-gray-400">
                      {done}
                    </span>
                  ) : (
                    <div className="relative flex gap-2">
                      <button
                        onClick={() => handleTraded(s)}
                        className="rounded-md bg-emerald-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-600"
                      >
                        Traded
                      </button>
                      <button
                        onClick={() =>
                          setSkipMenuId(skipMenuId === s.id ? null : s.id)
                        }
                        className="rounded-md border border-gray-700 px-3 py-1.5 text-xs text-gray-300 hover:bg-gray-800"
                      >
                        Skipped
                      </button>

                      {skipMenuId === s.id && (
                        <div className="absolute right-0 top-9 z-10 w-40 rounded-lg border border-gray-700 bg-gray-900 p-1 shadow-xl">
                          {SKIP_REASONS.map((r) => (
                            <button
                              key={r.value}
                              onClick={() => handleSkip(s, r.value)}
                              className="block w-full rounded-md px-2 py-1.5 text-left text-xs text-gray-300 hover:bg-gray-800"
                            >
                              {r.label}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
