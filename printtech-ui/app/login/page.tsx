"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";

const DEFAULT_LOCAL_API = "http://localhost:8000";

function getApiBaseUrl() {
  const envApi = process.env.NEXT_PUBLIC_API_BASE;
  if (envApi) {
    return envApi;
  }
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1") {
      return DEFAULT_LOCAL_API;
    }
    return `${window.location.protocol}//${window.location.host}`;
  }
  return DEFAULT_LOCAL_API;
}

export default function LoginPage() {
  const API = getApiBaseUrl();
  const router = useRouter();
  const [form, setForm] = useState({ employee_id: "", password: "" });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  function handleChange(e: React.ChangeEvent<HTMLInputElement>) {
    setForm((prev) => ({ ...prev, [e.target.name]: e.target.value }));
    setError("");
  }

  async function handleSubmit() {
    setError("");
    if (!form.employee_id.trim()) return setError("Employee ID is required.");
    if (!form.password) return setError("Password is required.");

    setLoading(true);
    try {
      const res = await fetch(`${API}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          employee_id: form.employee_id,
          password: form.password,
        }),
      });
      const data = await res.json();

      if (data.error) {
        setError(data.error);
        setLoading(false);
        return;
      }

      localStorage.setItem("token", data.token);
      localStorage.setItem("user", JSON.stringify(data.user));
      router.push("/");
    } catch {
      setError("Could not connect to server. Make sure it is running.");
      setLoading(false);
    }
  }

  function handleKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter") handleSubmit();
  }

  function Label({ text }: { text: string }) {
    return (
      <label className="text-xs text-white/50 mb-1 flex items-center gap-0.5">
        {text}
        <span className="text-red-400 text-xs">*</span>
      </label>
    );
  }

  return (
    <div className="min-h-screen bg-black flex items-center justify-center px-4">
      <div className="w-full max-w-sm">

        {/* Logo */}
        <div className="flex flex-col items-center mb-10">
          <div className="w-14 h-14 rounded-2xl bg-white flex items-center justify-center mb-4">
            <svg width="30" height="30" viewBox="0 0 18 18" fill="none">
              <rect x="2" y="2" width="6" height="6" fill="black" />
              <rect x="10" y="2" width="6" height="6" fill="black" />
              <rect x="2" y="10" width="6" height="6" fill="black" />
              <rect x="10" y="10" width="3" height="3" fill="black" />
              <rect x="13" y="13" width="3" height="3" fill="black" />
            </svg>
          </div>
          <h1 className="text-white font-semibold text-xl tracking-wide">
            PrintTech
          </h1>
          <p className="text-white/50 text-sm tracking-widest uppercase mt-1">
            Assistant
          </p>
        </div>

        {/* Card */}
        <div className="bg-white/5 border border-white/10 rounded-2xl p-6">
          <h2 className="text-white font-semibold text-base mb-5 text-center">
            Sign In
          </h2>

          <div className="space-y-3">
            <div>
              <Label text="Employee ID" />
              <input
                name="employee_id"
                value={form.employee_id}
                onChange={handleChange}
                onKeyDown={handleKeyDown}
                placeholder="EMP001"
                className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
              />
            </div>

            <div>
              <Label text="Password" />
              <input
                name="password"
                type="password"
                value={form.password}
                onChange={handleChange}
                onKeyDown={handleKeyDown}
                placeholder="••••••••"
                className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
              />
            </div>
          </div>

          {error && (
            <div className="mt-4 px-3 py-2.5 bg-red-500/10 border border-red-500/20 rounded-xl">
              <p className="text-red-400 text-xs">{error}</p>
            </div>
          )}

          <button
            onClick={handleSubmit}
            disabled={loading}
            className="w-full mt-5 py-3 bg-white hover:bg-white/90 disabled:opacity-50 disabled:cursor-not-allowed text-black text-sm font-semibold rounded-xl transition-all"
          >
            {loading ? "Signing in..." : "Sign In"}
          </button>
        </div>

        <p className="text-center mt-6">
          <a
            href="/admin"
            className="text-white/50 text-xs hover:text-white/70 transition-colors"
          >
            Admin?
          </a>
        </p>
        <p className="text-center text-white/50 text-xs mt-2">
          PrintTech Packages (Pvt.) Ltd. · Internal Use Only
        </p>
      </div>
    </div>
  );
}