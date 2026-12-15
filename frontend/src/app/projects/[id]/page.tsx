"use client";
import {useEffect} from "react";
import {useParams,useRouter} from "next/navigation";
import Link from "next/link";
import {useAuth} from "@/lib/store";
import {ArchiveView} from "@/components/learning/ArchiveView";
export default function HistoricalProject(){
 const {id}=useParams<{id:string}>();const {user,hydrated}=useAuth();const router=useRouter();
 useEffect(()=>{if(hydrated&&!user)router.replace("/login");},[hydrated,user,router]);
 if(!hydrated||!user)return <p className="p-8 text-sm text-slate-400">加载中…</p>;
 return <main className="mx-auto min-h-screen max-w-3xl px-5 py-8"><Link href="/" className="mb-8 inline-block text-sm text-indigo-600">← 返回主对话</Link><ArchiveView id={id}/></main>;
}
