"use client";
import { useState } from "react";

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

export default function AdminPage() {
  const API = getApiBaseUrl();

  // ── Admin login state ──
  const [adminToken, setAdminToken] = useState<string | null>(null);
  const [adminForm, setAdminForm] = useState({
    employee_id: "",
    password: "",
  });
  const [adminError, setAdminError] = useState("");
  const [adminLoading, setAdminLoading] = useState(false);

  // ── Create user state ──
  const [userForm, setUserForm] = useState({
    employee_id: "",
    first_name: "",
    last_name: "",
    password: "",
    confirm_password: "",
    access_receivable: false,
    access_payable: false,
    access_sales_tax: false,
    access_stock_p1: false,
    access_stock_p3: false,
    access_sale_order_p1: false,
    access_sale_order_p3: false,
  });
  const [userError, setUserError] = useState("");
  const [userSuccess, setUserSuccess] = useState("");
  const [userLoading, setUserLoading] = useState(false);

  // ── Admin login ──
  async function handleAdminLogin() {
    setAdminError("");
    if (!adminForm.employee_id.trim()) return setAdminError("Employee ID is required.");
    if (!adminForm.password) return setAdminError("Password is required.");

    setAdminLoading(true);
    try {
      const res = await fetch(`${API}/auth/admin/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(adminForm),
      });
      const data = await res.json();
      if (data.error) {
        setAdminError(data.error);
        setAdminLoading(false);
        return;
      }
      setAdminToken(data.token);
    } catch {
      setAdminError("Could not connect to server.");
    }
    setAdminLoading(false);
  }

  // ── Create user ──
  async function handleCreateUser() {
    setUserError("");
    setUserSuccess("");

    if (!userForm.first_name.trim()) return setUserError("First name is required.");
    if (!userForm.last_name.trim()) return setUserError("Last name is required.");
    if (!userForm.employee_id.trim()) return setUserError("Employee ID is required.");
    if (!userForm.password) return setUserError("Password is required.");
    if (userForm.password !== userForm.confirm_password)
      return setUserError("Passwords do not match.");
    if (!userForm.access_receivable && !userForm.access_payable && !userForm.access_sales_tax && !userForm.access_stock_p1 && !userForm.access_stock_p3 && !userForm.access_sale_order_p1 && !userForm.access_sale_order_p3)
      return setUserError("Please select at least one agent.");

    const agents: string[] = [];
    if (userForm.access_receivable) agents.push("receivable");
    if (userForm.access_payable) agents.push("payable");
    if (userForm.access_sales_tax) agents.push("sales_tax");
    if (userForm.access_stock_p1) agents.push("stock_p1");
    if (userForm.access_stock_p3) agents.push("stock_p3");
    if (userForm.access_sale_order_p1) agents.push("sale_order_p1");
    if (userForm.access_sale_order_p3) agents.push("sale_order_p3");
    setUserLoading(true);
    try {
      const res = await fetch(`${API}/auth/signup`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${adminToken}`,
        },
        body: JSON.stringify({
          employee_id: userForm.employee_id,
          first_name: userForm.first_name,
          last_name: userForm.last_name,
          password: userForm.password,
          agents,
        }),
      });
      const data = await res.json();

      if (data.error) {
        // Admin session expired
        if (data.error.includes("expired") || data.error.includes("Invalid or expired")) {
          setAdminToken(null);
          setUserError("Admin session expired. Please log in again.");
        } else {
          setUserError(data.error);
        }
        setUserLoading(false);
        return;
      }

      setUserSuccess(
        `✓ Account created for ${userForm.first_name} ${userForm.last_name} (${userForm.employee_id}) with access to: ${agents.join(", ")}.`
      );
      // Reset form
      setUserForm({
        employee_id: "",
        first_name: "",
        last_name: "",
        password: "",
        confirm_password: "",
        access_receivable: false,
        access_payable: false,
        access_sales_tax: false,
        access_stock_p1: false,
        access_stock_p3: false,
        access_sale_order_p1: false,
        access_sale_order_p3: false,
      });
    } catch {
      setUserError("Could not connect to server.");
    }
    setUserLoading(false);
  }

  function handleAdminKeyDown(e: React.KeyboardEvent) {
    if (e.key === "Enter") handleAdminLogin();
  }

  function Label({ text }: { text: string }) {
    return (
      <label className="text-xs text-white/50 mb-1 flex items-center gap-0.5">
        {text}
        <span className="text-red-400 text-xs">*</span>
      </label>
    );
  }

  // ── ADMIN LOGIN SCREEN ──
  if (!adminToken) {
    return (
      <div className="min-h-screen bg-black flex items-center justify-center px-4">
        <div className="w-full max-w-sm">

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
            <h1 className="text-white font-semibold text-xl tracking-wide">PrintTech</h1>
            <p className="text-white/50 text-sm tracking-widest uppercase mt-1">
              Admin Panel
            </p>
          </div>

          <div className="bg-white/5 border border-white/10 rounded-2xl p-6">
            <h2 className="text-white font-semibold text-base mb-1 text-center">
              Administrator Login
            </h2>
            <p className="text-white/35 text-xs text-center mb-5">
              Only administrators can access this panel
            </p>

            <div className="space-y-3">
              <div>
                <Label text="Admin ID" />
                <input
                  value={adminForm.employee_id}
                  onChange={(e) => {
                    setAdminForm((p) => ({ ...p, employee_id: e.target.value }));
                    setAdminError("");
                  }}
                  onKeyDown={handleAdminKeyDown}
                  placeholder="administrator"
                  className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
                />
              </div>
              <div>
                <Label text="Password" />
                <input
                  type="password"
                  value={adminForm.password}
                  onChange={(e) => {
                    setAdminForm((p) => ({ ...p, password: e.target.value }));
                    setAdminError("");
                  }}
                  onKeyDown={handleAdminKeyDown}
                  placeholder="••••••••"
                  className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
                />
              </div>
            </div>

            {adminError && (
              <div className="mt-4 px-3 py-2.5 bg-red-500/10 border border-red-500/20 rounded-xl">
                <p className="text-red-400 text-xs">{adminError}</p>
              </div>
            )}

            <button
              onClick={handleAdminLogin}
              disabled={adminLoading}
              className="w-full mt-5 py-3 bg-white hover:bg-white/90 disabled:opacity-50 text-black text-sm font-semibold rounded-xl transition-all"
            >
              {adminLoading ? "Verifying..." : "Access Admin Panel"}
            </button>
          </div>

          <p className="text-center text-white/30 text-xs mt-6">
            PrintTech Packages (Pvt.) Ltd. · Internal Use Only
          </p>
        </div>
      </div>
    );
  }

  // ── USER CREATION SCREEN (shown after admin login) ──
  return (
    <div className="min-h-screen bg-black flex items-center justify-center px-4 py-10">
      <div className="w-full max-w-sm">

        <div className="flex flex-col items-center mb-8">
          <div className="w-14 h-14 rounded-2xl bg-white flex items-center justify-center mb-4">
            <svg width="30" height="30" viewBox="0 0 18 18" fill="none">
              <rect x="2" y="2" width="6" height="6" fill="black" />
              <rect x="10" y="2" width="6" height="6" fill="black" />
              <rect x="2" y="10" width="6" height="6" fill="black" />
              <rect x="10" y="10" width="3" height="3" fill="black" />
              <rect x="13" y="13" width="3" height="3" fill="black" />
            </svg>
          </div>
          <h1 className="text-white font-semibold text-xl tracking-wide">PrintTech</h1>
          <p className="text-white/50 text-sm tracking-widest uppercase mt-1">
            Admin Panel
          </p>
        </div>

        <div className="bg-white/5 border border-white/10 rounded-2xl p-6">
          <div className="flex items-center justify-between mb-5">
            <div>
              <h2 className="text-white font-semibold text-base">
                Create User Account
              </h2>
              <p className="text-white/35 text-xs mt-0.5">
                Fill in details and assign data access
              </p>
            </div>
            <button
              onClick={() => setAdminToken(null)}
              className="text-xs text-white/30 hover:text-white/60 transition-colors border border-white/10 rounded-lg px-2 py-1"
            >
              Log out
            </button>
          </div>

          <div className="space-y-3">

            {/* Name row */}
            <div className="flex gap-3">
              <div className="flex-1">
                <Label text="First Name" />
                <input
                  value={userForm.first_name}
                  onChange={(e) => {
                    setUserForm((p) => ({ ...p, first_name: e.target.value }));
                    setUserError(""); setUserSuccess("");
                  }}
                  placeholder="Ali"
                  className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
                />
              </div>
              <div className="flex-1">
                <Label text="Last Name" />
                <input
                  value={userForm.last_name}
                  onChange={(e) => {
                    setUserForm((p) => ({ ...p, last_name: e.target.value }));
                    setUserError(""); setUserSuccess("");
                  }}
                  placeholder="Khan"
                  className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
                />
              </div>
            </div>

            {/* Employee ID */}
            <div>
              <Label text="Employee ID" />
              <input
                value={userForm.employee_id}
                onChange={(e) => {
                  setUserForm((p) => ({ ...p, employee_id: e.target.value }));
                  setUserError(""); setUserSuccess("");
                }}
                placeholder="EMP001"
                className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
              />
            </div>

            {/* Password */}
            <div>
              <Label text="Password" />
              <input
                type="password"
                value={userForm.password}
                onChange={(e) => {
                  setUserForm((p) => ({ ...p, password: e.target.value }));
                  setUserError(""); setUserSuccess("");
                }}
                placeholder="••••••••"
                className="w-full bg-white/5 border border-white/10 rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none focus:border-white/30 transition-colors"
              />
            </div>

            {/* Confirm Password */}
            <div>
              <Label text="Confirm Password" />
              <input
                type="password"
                value={userForm.confirm_password}
                onChange={(e) => {
                  setUserForm((p) => ({ ...p, confirm_password: e.target.value }));
                  setUserError(""); setUserSuccess("");
                }}
                placeholder="••••••••"
                className={`w-full bg-white/5 border rounded-xl px-3 py-2.5 text-sm text-white placeholder-white/20 outline-none transition-colors ${userForm.confirm_password && userForm.password !== userForm.confirm_password
                  ? "border-red-500/50"
                  : userForm.confirm_password && userForm.password === userForm.confirm_password
                    ? "border-green-500/50"
                    : "border-white/10 focus:border-white/30"
                  }`}
              />
              {userForm.confirm_password &&
                userForm.password !== userForm.confirm_password && (
                  <p className="text-red-400 text-xs mt-1">Passwords do not match</p>
                )}
              {userForm.confirm_password &&
                userForm.password === userForm.confirm_password && (
                  <p className="text-green-400 text-xs mt-1">Passwords match ✓</p>
                )}
            </div>

            {/* Access Scope Checkboxes */}
            <div>
              <label className="text-xs text-white/50 mb-2 flex items-center gap-0.5">
                Data Access
                <span className="text-red-400 text-xs">*</span>
              </label>
              <div className="space-y-2">

                {/* Aging Receivables */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_receivable
                  ? "border-blue-500/50 bg-blue-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_receivable
                    ? "border-blue-400 bg-blue-400"
                    : "border-white/30"
                    }`}>
                    {userForm.access_receivable && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input
                    type="checkbox"
                    className="hidden"
                    checked={userForm.access_receivable}
                    onChange={(e) => {
                      setUserForm((p) => ({ ...p, access_receivable: e.target.checked }));
                      setUserError(""); setUserSuccess("");
                    }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Aging Receivables</p>
                    <p className="text-xs text-white/40">
                      Customers, invoices, collections, salesmen
                    </p>
                  </div>
                </label>

                {/* Aging Payables */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_payable
                  ? "border-purple-500/50 bg-purple-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_payable
                    ? "border-purple-400 bg-purple-400"
                    : "border-white/30"
                    }`}>
                    {userForm.access_payable && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input
                    type="checkbox"
                    className="hidden"
                    checked={userForm.access_payable}
                    onChange={(e) => {
                      setUserForm((p) => ({ ...p, access_payable: e.target.checked }));
                      setUserError(""); setUserSuccess("");
                    }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Aging Payables</p>
                    <p className="text-xs text-white/40">
                      Suppliers, bills, payment vouchers, advances
                    </p>
                  </div>
                </label>

                {/* Sales Tax Invoices */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_sales_tax
                  ? "border-emerald-500/50 bg-emerald-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_sales_tax
                    ? "border-emerald-400 bg-emerald-400"
                    : "border-white/30"
                    }`}>
                    {userForm.access_sales_tax && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input
                    type="checkbox"
                    className="hidden"
                    checked={userForm.access_sales_tax}
                    onChange={(e) => {
                      setUserForm((p) => ({ ...p, access_sales_tax: e.target.checked }));
                      setUserError(""); setUserSuccess("");
                    }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Sales Tax Invoices</p>
                    <p className="text-xs text-white/40">
                      Sales tax records by customer or date
                    </p>
                  </div>
                </label>

                {/* Stock Report P1 */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_stock_p1
                  ? "border-amber-500/50 bg-amber-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_stock_p1 ? "border-amber-400 bg-amber-400" : "border-white/30"
                    }`}>
                    {userForm.access_stock_p1 && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input
                    type="checkbox"
                    className="hidden"
                    checked={userForm.access_stock_p1}
                    onChange={(e) => {
                      setUserForm((p) => ({ ...p, access_stock_p1: e.target.checked }));
                      setUserError(""); setUserSuccess("");
                    }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Stock Report — Plant 1</p>
                    <p className="text-xs text-white/40">Item trial balance, stock movement, areas</p>
                  </div>
                </label>
                {/* Stock Report P3 */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_stock_p3
                  ? "border-green-500/50 bg-green-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_stock_p3 ? "border-green-400 bg-green-400" : "border-white/30"
                    }`}>
                    {userForm.access_stock_p3 && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input
                    type="checkbox"
                    className="hidden"
                    checked={userForm.access_stock_p3}
                    onChange={(e) => {
                      setUserForm((p) => ({ ...p, access_stock_p3: e.target.checked }));
                      setUserError(""); setUserSuccess("");
                    }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Stock Report — Plant 3</p>
                    <p className="text-xs text-white/40">Item trial balance, stock movement, PT-3</p>
                  </div>
                </label>
                {/* Sale Orders P1 */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_sale_order_p1
                  ? "border-cyan-500/50 bg-cyan-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_sale_order_p1 ? "border-cyan-400 bg-cyan-400" : "border-white/30"}`}>
                    {userForm.access_sale_order_p1 && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input type="checkbox" className="hidden" checked={userForm.access_sale_order_p1}
                    onChange={(e) => { setUserForm((p) => ({ ...p, access_sale_order_p1: e.target.checked })); setUserError(""); setUserSuccess(""); }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Sale Orders — Plant 1</p>
                    <p className="text-xs text-white/40">Order listing, dispatch status, overdue tracking</p>
                  </div>
                </label>
                {/* Sale Orders P3 */}
                <label className={`flex items-center gap-3 p-3 rounded-xl border cursor-pointer transition-all ${userForm.access_sale_order_p3
                  ? "border-orange-500/50 bg-orange-500/10"
                  : "border-white/10 bg-white/5 hover:border-white/20"
                  }`}>
                  <div className={`w-4 h-4 rounded border-2 flex items-center justify-center shrink-0 transition-all ${userForm.access_sale_order_p3 ? "border-orange-400 bg-orange-400" : "border-white/30"}`}>
                    {userForm.access_sale_order_p3 && (
                      <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                        <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    )}
                  </div>
                  <input type="checkbox" className="hidden" checked={userForm.access_sale_order_p3}
                    onChange={(e) => { setUserForm((p) => ({ ...p, access_sale_order_p3: e.target.checked })); setUserError(""); setUserSuccess(""); }}
                  />
                  <div>
                    <p className="text-sm text-white font-medium">Sale Orders — Plant 3</p>
                    <p className="text-xs text-white/40">Order listing, dispatch status, overdue tracking (PT-3)</p>
                  </div>
                </label>
              </div>

              {/* Access scope preview */}
              {(userForm.access_receivable || userForm.access_payable || userForm.access_sales_tax || userForm.access_stock_p1 || userForm.access_stock_p3 || userForm.access_sale_order_p1 || userForm.access_sale_order_p3) && (
                <p className="text-xs text-white/40 mt-2 px-1">
                  Access will be set to:{" "}
                  <span className="text-white font-medium">
                    {[
                      userForm.access_receivable ? "Receivables" : null,
                      userForm.access_payable ? "Payables" : null,
                      userForm.access_sales_tax ? "Sales Tax" : null,
                      userForm.access_stock_p1 ? "Stock P1" : null,
                      userForm.access_stock_p3 ? "Stock P3" : null,
                      userForm.access_sale_order_p1 ? "Sale Orders P1" : null,
                      userForm.access_sale_order_p3 ? "Sale Orders P3" : null,
                    ].filter(Boolean).join(" + ")}
                  </span>
                </p>
              )}
            </div>

          </div>

          {/* Error */}
          {userError && (
            <div className="mt-4 px-3 py-2.5 bg-red-500/10 border border-red-500/20 rounded-xl">
              <p className="text-red-400 text-xs">{userError}</p>
            </div>
          )}

          {/* Success */}
          {userSuccess && (
            <div className="mt-4 px-3 py-2.5 bg-green-500/10 border border-green-500/20 rounded-xl">
              <p className="text-green-400 text-xs">{userSuccess}</p>
            </div>
          )}

          <button
            onClick={handleCreateUser}
            disabled={userLoading}
            className="w-full mt-5 py-3 bg-white hover:bg-white/90 disabled:opacity-50 disabled:cursor-not-allowed text-black text-sm font-semibold rounded-xl transition-all"
          >
            {userLoading ? "Creating account..." : "Create Account"}
          </button>
        </div>

        <p className="text-center text-white/30 text-xs mt-6">
          PrintTech Packages (Pvt.) Ltd. · Internal Use Only
        </p>
      </div>
    </div>
  );
}