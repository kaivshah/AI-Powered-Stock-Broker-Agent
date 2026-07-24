"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import {
  login,
  register,
  ApiError,
  RiskTolerance,
  RegisterPayload,
} from "@/lib/api";

const RISK_OPTIONS: { value: RiskTolerance; label: string }[] = [
  { value: "conservative", label: "Conservative" },
  { value: "moderate", label: "Moderate" },
  { value: "aggressive", label: "Aggressive" },
];

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");

  // Optional portfolio preferences -- pre-filled with the same defaults
  // the backend applies if these are omitted entirely (moderate / 3yr / 20%).
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [riskTolerance, setRiskTolerance] = useState<RiskTolerance>("moderate");
  const [investmentHorizon, setInvestmentHorizon] = useState(3);
  const [maxSingleStockPct, setMaxSingleStockPct] = useState(20);

  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "register") {
        const payload: RegisterPayload = { email, password, full_name: fullName };
        // Only send these if the user opened Advanced settings and changed
        // something -- otherwise let the backend apply its own defaults.
        if (showAdvanced) {
          payload.risk_tolerance = riskTolerance;
          payload.investment_horizon_years = investmentHorizon;
          payload.max_single_stock_pct = maxSingleStockPct;
        }
        await register(payload);
        await login(email, password);
      } else {
        await login(email, password);
      }
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Something went wrong");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-10">
      <div className="panel w-full max-w-sm p-8">
        <h1 className="mb-1 text-xl font-semibold">Stock Broker Agent</h1>
        <p className="mb-6 text-sm text-gray-400">
          {mode === "login" ? "Sign in to your account" : "Create an account"}
        </p>

        <form onSubmit={handleSubmit} className="space-y-4">
          {mode === "register" && (
            <div>
              <label className="mb-1 block text-xs text-gray-400">
                Full name
              </label>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full rounded-lg border border-gray-700 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-500"
              />
            </div>
          )}
          <div>
            <label className="mb-1 block text-xs text-gray-400">Email</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full rounded-lg border border-gray-700 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-500"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-gray-400">
              Password {mode === "register" && "(min 8 characters)"}
            </label>
            <input
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-lg border border-gray-700 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-500"
            />
          </div>

          {mode === "register" && (
            <div className="border-t border-gray-800 pt-3">
              <button
                type="button"
                onClick={() => setShowAdvanced(!showAdvanced)}
                className="text-xs text-gray-400 hover:text-white"
              >
                {showAdvanced ? "− Hide" : "+ Show"} portfolio preferences
                (optional)
              </button>

              {showAdvanced && (
                <div className="mt-3 space-y-3">
                  <div>
                    <label className="mb-1 block text-xs text-gray-400">
                      Risk tolerance
                    </label>
                    <select
                      value={riskTolerance}
                      onChange={(e) =>
                        setRiskTolerance(e.target.value as RiskTolerance)
                      }
                      className="w-full rounded-lg border border-gray-700 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-500"
                    >
                      {RISK_OPTIONS.map((opt) => (
                        <option
                          key={opt.value}
                          value={opt.value}
                          className="bg-gray-900"
                        >
                          {opt.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="mb-1 block text-xs text-gray-400">
                      Investment horizon (years)
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={30}
                      value={investmentHorizon}
                      onChange={(e) =>
                        setInvestmentHorizon(Number(e.target.value))
                      }
                      className="w-full rounded-lg border border-gray-700 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-500"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-xs text-gray-400">
                      Max single-stock position (%)
                    </label>
                    <input
                      type="number"
                      min={1}
                      max={100}
                      step={1}
                      value={maxSingleStockPct}
                      onChange={(e) =>
                        setMaxSingleStockPct(Number(e.target.value))
                      }
                      className="w-full rounded-lg border border-gray-700 bg-transparent px-3 py-2 text-sm outline-none focus:border-gray-500"
                    />
                    <p className="mt-1 text-xs text-gray-600">
                      Used by the risk agent to flag over-concentrated
                      positions in your signals.
                    </p>
                  </div>
                </div>
              )}
            </div>
          )}

          {error && (
            <p className="rounded-lg bg-red-950/40 px-3 py-2 text-xs text-red-400">
              {error}
            </p>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-lg bg-white py-2 text-sm font-medium text-black transition hover:bg-gray-200 disabled:opacity-50"
          >
            {loading
              ? "Please wait..."
              : mode === "login"
              ? "Sign in"
              : "Create account"}
          </button>
        </form>

        <button
          onClick={() => {
            setMode(mode === "login" ? "register" : "login");
            setError(null);
          }}
          className="mt-4 w-full text-center text-xs text-gray-400 hover:text-gray-200"
        >
          {mode === "login"
            ? "Don't have an account? Register"
            : "Already have an account? Sign in"}
        </button>
      </div>
    </div>
  );
}
