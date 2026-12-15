import { ChartNoAxesCombined } from "lucide-react";
export function Brand({ compact = false, light = false }: { compact?: boolean; light?: boolean }) {
  return <span className={`inline-flex items-center gap-3 ${light ? "text-white" : "text-slate-900"}`}>
    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-indigo-600 text-white shadow-lg shadow-indigo-600/20"><ChartNoAxesCombined className="h-6 w-6" /></span>
    {!compact && <span className="text-xl font-bold tracking-tight">DataPilot<span className={`ml-1.5 text-xs font-medium ${light ? "text-indigo-300" : "text-indigo-500"}`}>AI</span></span>}
  </span>;
}
