"use client";

/** 登录页（/login）。 */

import { useRouter } from "next/navigation";
import Link from "next/link";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { login, useAuth } from "@/lib/store";
import { AuthShell } from "@/components/workspace/AuthShell";
import { RequestError } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const setUser = useAuth((s) => s.setUser);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const r = await login(email, password);
      setUser(r.user);
      router.push("/");
    } catch (err) {
      setError(err instanceof RequestError ? err.message : "登录失败，请稍后重试");
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthShell>
      <Card className="w-full max-w-sm">
        <CardHeader>
          <h1 className="text-3xl font-semibold tracking-tight text-slate-900">欢迎回来</h1>
          <CardDescription>
            登录账号，继续你的学习
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={onSubmit} className="space-y-5">
            <div className="space-y-2">
              <Label htmlFor="email">邮箱</Label>
              <Input
                id="email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="password">密码</Label>
              <Input
                id="password"
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </div>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <Button type="submit" className="w-full" disabled={loading}>
              {loading ? "登录中…" : "登录"}
            </Button>
            <div className="rounded-xl border border-indigo-100 bg-indigo-50/60 p-3 text-xs leading-6 text-slate-500">体验演示账号<br /><span className="font-mono text-indigo-700">demo@datapilot.local</span><br />密码：demo123456</div>
            <p className="text-center text-sm text-gray-500">
              没有账号？
              <Link href="/register" className="ml-1 font-medium text-indigo-600 hover:underline">
                注册
              </Link>
            </p>
          </form>
        </CardContent>
      </Card>
    </AuthShell>
  );
}
