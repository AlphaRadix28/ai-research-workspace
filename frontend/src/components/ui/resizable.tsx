import type { ComponentProps } from "react";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";
import { cn } from "@/lib/utils";

export function ResizablePanelGroup({
  className,
  ...props
}: ComponentProps<typeof PanelGroup>) {
  return (
    <PanelGroup
      className={cn(
        "flex h-full w-full data-[panel-group-direction=vertical]:flex-col",
        className,
      )}
      {...props}
    />
  );
}

export const ResizablePanel = Panel;

export function ResizableHandle({
  className,
  ...props
}: ComponentProps<typeof PanelResizeHandle>) {
  return (
    <PanelResizeHandle
      className={cn(
        "group relative flex w-3 items-center justify-center bg-transparent focus-visible:outline-none",
        className,
      )}
      {...props}
    >
      <div className="h-10 w-1 rounded-full bg-[#2f2e29] transition-colors group-hover:bg-[#d97757]/80 group-data-[resize-handle-active]:bg-[#d97757]" />
    </PanelResizeHandle>
  );
}
