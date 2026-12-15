import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "cn";
import { Slot } from "radix-ui";
const buttonVariants = cva("inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-300 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-45 [&_svg]:shrink-0 [&_svg]:h-4 [&_svg]:w-4", {
 variants: { variant: { default:"bg-indigo-600 text-white shadow-sm hover:bg-indigo-700", outline:"border bg-white text-slate-600 hover:border-indigo-200 hover:bg-indigo-50", secondary:"bg-indigo-50 text-indigo-700 hover:bg-indigo-100", ghost:"text-slate-500 hover:bg-slate-100 hover:text-slate-900", destructive:"bg-red-50 text-red-600 hover:bg-red-100", link:"text-indigo-600 underline-offset-4 hover:underline" }, size:{default:"h-10 px-4",xs:"h-7 px-2 text-xs",sm:"h-8 px-3 text-xs",lg:"h-11 px-6",icon:"h-10 w-10","icon-xs":"h-7 w-7","icon-sm":"h-8 w-8","icon-lg":"h-11 w-11"}}, defaultVariants:{variant:"default",size:"default"}
});
const Button = React.forwardRef<HTMLButtonElement, React.ComponentPropsWithoutRef<"button"> & VariantProps<typeof buttonVariants> & {asChild?:boolean}>(function Button({className,variant,size,asChild=false,...props},ref) {
  const Comp=asChild?Slot.Root:"button";
  return <Comp ref={ref} data-slot="button" className={cn(buttonVariants({variant,size,className}))} {...props}/>;
});
export {Button,buttonVariants};
