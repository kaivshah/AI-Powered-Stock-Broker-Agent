import clsx from "clsx";

const STYLES: Record<string, string> = {
  buy: "bg-emerald-950/50 text-emerald-400 border-emerald-800",
  sell: "bg-red-950/50 text-red-400 border-red-800",
  reduce: "bg-amber-950/50 text-amber-400 border-amber-800",
  hold: "bg-gray-800/50 text-gray-400 border-gray-700",
};

export default function ActionBadge({ action }: { action: string }) {
  return (
    <span
      className={clsx(
        "inline-block rounded-md border px-2 py-0.5 text-xs font-semibold uppercase tracking-wide",
        STYLES[action] || STYLES.hold
      )}
    >
      {action}
    </span>
  );
}
