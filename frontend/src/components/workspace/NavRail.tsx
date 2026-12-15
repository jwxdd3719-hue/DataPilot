"use client";
import Link from "next/link";
import { FolderKanban, LogOut, FlaskConical, ArrowUpRight } from "lucide-react";
import { useAuth } from "@/lib/store";
import { Brand } from "./Brand";
export function NavRail({ project = false }: { project?: boolean }) {
  const { user, logout } = useAuth();
  return <nav className="nav-rail" aria-label="主导航">
    <Link href="/" aria-label="DataPilot 首页" className="mb-8"><Brand compact /></Link>
    <Link href="/" title="学习主题" aria-label="学习主题" className={`rail-link ${!project ? "rail-link-active" : ""}`}><FolderKanban size={21} /></Link>
    {project && <span title="教学空间" className="rail-link rail-link-active" aria-current="page"><FlaskConical size={21} /></span>}
    <div className="mt-auto flex flex-col items-center gap-4">
      <a href="https://github.com/shadcn-ui/ui/tree/main/apps/v4/registry/new-york-v4/blocks/dashboard-01" target="_blank" rel="noreferrer" title="界面模板来源" aria-label="查看界面模板来源" className="rail-link"><ArrowUpRight size={18} /></a>
      <span title={user?.email} className="flex h-9 w-9 items-center justify-center rounded-full border border-white/15 bg-white/10 text-xs font-semibold text-white">{user?.email?.slice(0, 1).toUpperCase() ?? "D"}</span>
      <button onClick={logout} title="退出登录" aria-label="退出登录" className="rail-link"><LogOut size={19} /></button>
    </div>
  </nav>;
}
