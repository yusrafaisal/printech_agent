"use client";
import { useEffect, useState } from "react";
import { Fragment } from "react";

const DEFAULT_LOCAL_API = "http://localhost:8000";

function getApiBaseUrl() {
    const envApi = process.env.NEXT_PUBLIC_API_BASE;
    if (envApi) return envApi;
    if (typeof window !== "undefined") {
        const host = window.location.hostname;
        if (host === "localhost" || host === "127.0.0.1") return DEFAULT_LOCAL_API;
        return `${window.location.protocol}//${window.location.host}`;
    }
    return DEFAULT_LOCAL_API;
}

const AGENT_LABELS: Record<string, string> = {
    receivable: "Receivables",
    payable: "Payables",
    sales_tax: "Sales Tax",
    stock_p1: "Stock P1",
    stock_p3: "Stock P3",
    sale_order_p1: "Sale Orders P1",
    sale_order_p3: "Sale Orders P3",
    material_availability: "Material Availability P1",
    material_availability_pt3: "Material Availability P3",
    whisper: "Whisper (Voice)",
};

const AGENT_COLORS: Record<string, string> = {
    receivable: "#3b82f6",
    payable: "#a855f7",
    sales_tax: "#10b981",
    stock_p1: "#f59e0b",
    stock_p3: "#22c55e",
    sale_order_p1: "#06b6d4",
    sale_order_p3: "#f97316",
    material_availability: "#14b8a6",
    material_availability_pt3: "#a3e635",
    whisper: "#ec4899",
};

type UserStat = {
    id: number;
    first_name: string;
    last_name: string;
    employee_id: string;
    total_input_tokens: number;
    total_output_tokens: number;
    total_cost_usd: number;
    last_login: string | null;
};

type AgentStat = {
    agent: string;
    input_tokens: number;
    output_tokens: number;
    cost_usd: number;
};

type DailyStat = {
    date: string;
    cost_usd: number;
};

type UserAgentStat = {
    first_name: string;
    last_name: string;
    agent: string;
    cost_usd: number;
    input_tokens: number;
    output_tokens: number;
};

export default function UsagePage() {
    const API = getApiBaseUrl();
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [users, setUsers] = useState<UserStat[]>([]);
    const [byAgent, setByAgent] = useState<AgentStat[]>([]);
    const [daily, setDaily] = useState<DailyStat[]>([]);
    const [userAgent, setUserAgent] = useState<UserAgentStat[]>([]);
    const [selectedUser, setSelectedUser] = useState<string | null>(null);

    useEffect(() => {
        const params = new URLSearchParams(window.location.search);
        const token = params.get("token");
        if (!token) {
            setError("Not authenticated. Go back to admin panel and log in.");
            setLoading(false);
            return;
        }
        fetch(`${API}/admin/usage-data`, {
            headers: { Authorization: `Bearer ${token}` },
        })
            .then((r) => r.json())
            .then((data) => {
                if (data.detail) { setError(data.detail); setLoading(false); return; }
                setUsers(data.users);
                setByAgent(data.by_agent);
                setDaily(data.daily);
                setUserAgent(data.user_agent);
                setLoading(false);
            })
            .catch(() => { setError("Failed to load usage data."); setLoading(false); });
    }, [API]);

    const totalCost = users.reduce((s, u) => s + Number(u.total_cost_usd), 0);
    const totalInput = users.reduce((s, u) => s + u.total_input_tokens, 0);
    const totalOutput = users.reduce((s, u) => s + u.total_output_tokens, 0);

    // Daily sparkline — simple bar chart using divs
    const maxDaily = Math.max(...daily.map((d) => d.cost_usd), 0.0001);

    // Per-user agent breakdown for selected user
    const userBreakdown = selectedUser
        ? userAgent.filter((r) => `${r.first_name} ${r.last_name}` === selectedUser)
        : [];

    if (loading) return (
        <div className="min-h-screen bg-black flex items-center justify-center">
            <p className="text-white/40 text-sm">Loading usage data...</p>
        </div>
    );

    if (error) return (
        <div className="min-h-screen bg-black flex items-center justify-center">
            <div className="text-center">
                <p className="text-red-400 text-sm mb-4">{error}</p>
                <button onClick={() => window.location.href = "/admin"}
                    className="text-white/60 text-xs hover:text-white transition-all">
                    ← Back to Admin
                </button>
            </div>
        </div>
    );

    return (
        <div className="min-h-screen w-full bg-black text-white px-6 py-8">
            <div className="max-w-6xl mx-auto">

                {/* Header */}
                <div className="flex items-center justify-between mb-8">
                    <div>
                        <button onClick={() => window.location.href = "/admin"}
                            className="text-white/50 text-xs hover:text-white transition-all mb-2 flex items-center gap-1">
                            ← Back to Admin
                        </button>
                        <h1 className="text-xl font-semibold">API Usage</h1>
                        <p className="text-white/30 text-xs mt-0.5">Printech Packages (Pvt.) Ltd. · Azure OpenAI Cost Tracking</p>
                    </div>
                    <div className="text-right">
                        <p className="text-2xl font-bold text-white">${totalCost.toFixed(4)}</p>
                        <p className="text-white/30 text-xs">Total Cost (All Time)</p>
                    </div>
                </div>

                {/* Summary cards */}
                <div className="grid grid-cols-3 gap-4 mb-8">
                    <div className="bg-white/5 border border-white/10 rounded-2xl p-4">
                        <p className="text-white/40 text-xs mb-1">Total Input Tokens</p>
                        <p className="text-lg font-semibold">{totalInput.toLocaleString()}</p>
                    </div>
                    <div className="bg-white/5 border border-white/10 rounded-2xl p-4">
                        <p className="text-white/40 text-xs mb-1">Total Output Tokens</p>
                        <p className="text-lg font-semibold">{totalOutput.toLocaleString()}</p>
                    </div>
                    <div className="bg-white/5 border border-white/10 rounded-2xl p-4">
                        <p className="text-white/40 text-xs mb-1">Total Users</p>
                        <p className="text-lg font-semibold">{users.length}</p>
                    </div>
                </div>

                <div className="grid grid-cols-2 gap-6 mb-8">

                    {/* Cost by Agent */}
                    <div className="bg-white/5 border border-white/10 rounded-2xl p-5">
                        <h2 className="text-sm font-medium mb-4">Cost by Agent</h2>
                        <div className="space-y-3">
                            {byAgent.map((a) => {
                                const pct = totalCost > 0 ? (Number(a.cost_usd) / totalCost) * 100 : 0;
                                const color = AGENT_COLORS[a.agent] || "#6b7280";
                                return (
                                    <div key={a.agent}>
                                        <div className="flex justify-between text-xs mb-1">
                                            <span className="text-white/70">{AGENT_LABELS[a.agent] || a.agent}</span>
                                            <span className="text-white/50">${Number(a.cost_usd).toFixed(4)}</span>
                                        </div>
                                        <div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
                                            <div className="h-full rounded-full transition-all"
                                                style={{ width: `${pct}%`, backgroundColor: color }} />
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    </div>

                    {/* Daily trend */}
                    <div className="bg-white/5 border border-white/10 rounded-2xl p-5">
                        <h2 className="text-sm font-medium mb-4">Daily Cost — Last 30 Days</h2>
                        {daily.length === 0 ? (
                            <p className="text-white/30 text-xs">No data yet.</p>
                        ) : (
                            <div className="flex items-end gap-1 h-24">
                                {daily.map((d) => {
                                    const heightPct = (d.cost_usd / maxDaily) * 100;
                                    return (
                                        <div key={d.date} className="flex-1 flex flex-col items-center gap-1 group relative">
                                            <div className="absolute -top-6 left-1/2 -translate-x-1/2 bg-white/10 text-white text-[10px] px-1.5 py-0.5 rounded opacity-0 group-hover:opacity-100 transition-all whitespace-nowrap z-10">
                                                {d.date}<br />${Number(d.cost_usd).toFixed(4)}
                                            </div>
                                            <div className="w-full rounded-t"
                                                style={{ height: `${heightPct}%`, backgroundColor: "#3b82f6", minHeight: "2px" }} />
                                        </div>
                                    );
                                })}
                            </div>
                        )}
                        {daily.length > 0 && (
                            <div className="flex justify-between mt-2">
                                <span className="text-white/20 text-[10px]">{daily[0]?.date}</span>
                                <span className="text-white/20 text-[10px]">{daily[daily.length - 1]?.date}</span>
                            </div>
                        )}
                    </div>
                </div>

                {/* Per-user table */}
                <div className="bg-white/5 border border-white/10 rounded-2xl p-5 mb-6">
                    <h2 className="text-sm font-medium mb-4">Usage per User</h2>
                    <div className="overflow-x-auto -mx-5 px-5">
                        <table className="w-full text-xs min-w-[640px]">
                            <thead>
                                <tr className="text-white/30 border-b border-white/10">
                                    <th className="text-left pb-2 font-medium whitespace-nowrap">User</th>
                                    <th className="text-left pb-2 font-medium whitespace-nowrap">Employee ID</th>
                                    <th className="text-right pb-2 font-medium whitespace-nowrap">Input Tokens</th>
                                    <th className="text-right pb-2 font-medium whitespace-nowrap">Output Tokens</th>
                                    <th className="text-right pb-2 font-medium whitespace-nowrap">Cost (USD)</th>
                                    <th className="text-right pb-2 font-medium whitespace-nowrap">Last Login</th>
                                    <th className="pb-2"></th>
                                </tr>
                            </thead>
                            <tbody>
                                {users.map((u) => {
                                    const name = `${u.first_name} ${u.last_name}`;
                                    const isSelected = selectedUser === name;
                                    return (
                                        <Fragment key={u.id}>
                                            <tr
                                                className="border-b border-white/5 hover:bg-white/5 transition-all cursor-pointer"
                                                onClick={() => setSelectedUser(isSelected ? null : name)}
                                            >
                                                <td className="py-2.5 text-white font-medium whitespace-nowrap">{name}</td>
                                                <td className="py-2.5 text-white/40 whitespace-nowrap">{u.employee_id}</td>
                                                <td className="py-2.5 text-right text-white/70 whitespace-nowrap">{u.total_input_tokens.toLocaleString()}</td>
                                                <td className="py-2.5 text-right text-white/70 whitespace-nowrap">{u.total_output_tokens.toLocaleString()}</td>
                                                <td className="py-2.5 text-right font-medium text-white whitespace-nowrap">${Number(u.total_cost_usd).toFixed(4)}</td>
                                                <td className="py-2.5 text-right text-white/30 whitespace-nowrap">
                                                    {u.last_login ? new Date(u.last_login).toLocaleDateString() : "Never"}
                                                </td>
                                                <td className="py-2.5 text-right text-white/30 pl-2 whitespace-nowrap">
                                                    {isSelected ? "▲" : "▼"}
                                                </td>
                                            </tr>
                                            {isSelected && userBreakdown.length > 0 && (
                                                <tr>
                                                    <td colSpan={7} className="pb-3 pt-1 px-2">
                                                        <div className="bg-white/5 rounded-xl p-3 grid grid-cols-4 gap-2 min-w-[560px]">
                                                            {userBreakdown.map((b) => (
                                                                <div key={b.agent} className="bg-black/30 rounded-lg p-2.5">
                                                                    <div className="flex items-center gap-1.5 mb-1">
                                                                        <div
                                                                            className="w-2 h-2 rounded-full"
                                                                            style={{ backgroundColor: AGENT_COLORS[b.agent] || "#6b7280" }}
                                                                        />
                                                                        <span className="text-white/60 text-[10px]">{AGENT_LABELS[b.agent] || b.agent}</span>
                                                                    </div>
                                                                    <p className="text-white text-xs font-medium">${Number(b.cost_usd).toFixed(4)}</p>
                                                                    <p className="text-white/30 text-[10px]">{b.input_tokens.toLocaleString()} in · {b.output_tokens.toLocaleString()} out</p>
                                                                </div>
                                                            ))}
                                                        </div>
                                                    </td>
                                                </tr>
                                            )}
                                        </Fragment>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                </div>

                <p className="text-center text-white/20 text-xs">
                    Printech Packages (Pvt.) Ltd. · Internal Use Only
                </p>
            </div>
        </div>
    );
}