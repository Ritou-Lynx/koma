import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import type { ReactNode } from "react";

interface Props {
  label: string;
  shortcut?: string;
  pressed?: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
  ocid?: string;
  className?: string;
}

/** Ghost icon/text control with a hover tooltip that carries its keyboard shortcut. */
export function ToolButton({
  label,
  shortcut,
  pressed,
  disabled,
  onClick,
  children,
  ocid,
  className,
}: Props) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={label}
          aria-pressed={pressed}
          disabled={disabled}
          data-ocid={ocid}
          onClick={onClick}
          className={cn(
            "flex h-8 min-w-8 items-center justify-center gap-1.5 rounded-md px-2 text-xs transition-smooth focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-40",
            pressed
              ? "bg-secondary text-foreground"
              : "text-muted-foreground hover:bg-secondary/60 hover:text-foreground",
            className,
          )}
        >
          {children}
        </button>
      </TooltipTrigger>
      <TooltipContent
        side="top"
        sideOffset={6}
        className="flex items-center gap-2 border bg-popover text-popover-foreground shadow-elevated"
      >
        <span>{label}</span>
        {shortcut && (
          <kbd className="rounded-sm border px-1 font-mono text-[10px]">
            {shortcut}
          </kbd>
        )}
      </TooltipContent>
    </Tooltip>
  );
}
