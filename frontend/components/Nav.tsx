"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { clearToken } from "@/lib/api";
import clsx from "clsx";

const LINKS = [
  { href: "/dashboard", label: "Portfolio" },
  { href: "/dashboard/signals", label: "Signals" },
  { href: "/dashboard/accuracy", label: "Accuracy" },
];

export default function Nav() {
  const pathname = usePathname();
  const router = useRouter();

  function handleLogout() {
    clearToken();
    router.push("/login");
  }

  return (
    <nav className="border-b border-gray-800 px-6 py-4">
      <div className="mx-auto flex max-w-6xl items-center justify-between">
        <div className="flex items-center gap-8">
          <span className="text-sm font-semibold">Stock Broker Agent</span>
          <div className="flex gap-1">
            {LINKS.map((link) => (
              <Link
                key={link.href}
                href={link.href}
                className={clsx(
                  "rounded-md px-3 py-1.5 text-sm transition",
                  pathname === link.href
                    ? "bg-gray-800 text-white"
                    : "text-gray-400 hover:text-white"
                )}
              >
                {link.label}
              </Link>
            ))}
          </div>
        </div>
        <button
          onClick={handleLogout}
          className="text-xs text-gray-400 hover:text-white"
        >
          Sign out
        </button>
      </div>
    </nav>
  );
}
