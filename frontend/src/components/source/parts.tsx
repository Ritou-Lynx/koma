import { cn } from "@/lib/utils";
import { ChevronRight, Loader2, X } from "lucide-react";
import { type ReactNode, useState } from "react";

const FOCUS =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60";

interface BtnProps {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  loading?: boolean;
  type?: "button" | "submit";
  ocid: string;
  className?: string;
}

export function PrimaryButton({
  children,
  onClick,
  disabled,
  loading,
  type = "button",
  ocid,
  className,
}: BtnProps) {
  return (
    <button
      type={type === "submit" ? "submit" : "button"}
      onClick={onClick}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      data-ocid={ocid}
      className={cn(
        "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-md bg-primary px-4 text-xs font-medium text-primary-foreground transition-smooth hover:bg-primary/90 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45",
        FOCUS,
        className,
      )}
    >
      {loading && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
      {children}
    </button>
  );
}

export function GhostButton({
  children,
  onClick,
  disabled,
  ocid,
  className,
}: BtnProps) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      data-ocid={ocid}
      className={cn(
        "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md px-2.5 text-xs text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-45",
        FOCUS,
        className,
      )}
    >
      {children}
    </button>
  );
}

export function Disclosure({
  label,
  ocid,
  defaultOpen = false,
  children,
}: {
  label: string;
  ocid: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        data-ocid={ocid}
        className={cn(
          "-ml-1 inline-flex h-7 items-center gap-1 rounded-md px-1 text-xs text-muted-foreground transition-smooth hover:text-foreground",
          FOCUS,
        )}
      >
        {label}
        <ChevronRight
          className={cn(
            "size-3.5 transition-transform duration-200",
            open && "rotate-90",
          )}
          aria-hidden
        />
      </button>
      {open && <div className="animate-fade-in pt-2">{children}</div>}
    </div>
  );
}

export function ErrorLine({
  children,
  ocid,
}: {
  children: ReactNode;
  ocid: string;
}) {
  return (
    <p className="text-xs text-destructive" role="alert" data-ocid={ocid}>
      {children}
    </p>
  );
}

export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  disabled,
  ocidPrefix,
}: {
  options: { value: T; label: string }[];
  value: T | null;
  onChange: (v: T) => void;
  label: string;
  disabled?: boolean;
  ocidPrefix: string;
}) {
  return (
    <fieldset
      aria-label={label}
      className="m-0 inline-flex rounded-md border-0 bg-muted p-0.5"
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          disabled={disabled}
          onClick={() => onChange(o.value)}
          data-ocid={`${ocidPrefix}.${o.value}.toggle`}
          className={cn(
            "h-7 rounded-[5px] px-3 text-xs transition-smooth disabled:cursor-not-allowed",
            FOCUS,
            value === o.value
              ? "bg-card text-foreground shadow-subtle dark:bg-secondary"
              : "text-muted-foreground hover:text-foreground",
          )}
        >
          {o.label}
        </button>
      ))}
    </fieldset>
  );
}

/** Visible trigger wrapping a real (visually hidden) file input. */
export function FilePick({
  label,
  ariaLabel,
  accept,
  onFile,
  disabled,
  ocid,
}: {
  label: string;
  ariaLabel: string;
  accept: string;
  onFile: (f: File) => void;
  disabled?: boolean;
  ocid: string;
}) {
  return (
    <label
      className={cn(
        "inline-flex h-8 shrink-0 cursor-pointer items-center rounded-md px-2.5 text-xs text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-within:ring-2 focus-within:ring-ring/60",
        disabled && "pointer-events-none opacity-45",
      )}
    >
      {label}
      <input
        type="file"
        accept={accept}
        aria-label={ariaLabel}
        disabled={disabled}
        data-ocid={ocid}
        className="sr-only"
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) onFile(f);
        }}
      />
    </label>
  );
}

export function FileChip({
  name,
  meta,
  onRemove,
  disabled,
  ocid,
}: {
  name: string;
  meta?: string;
  onRemove: () => void;
  disabled?: boolean;
  ocid: string;
}) {
  return (
    <div
      className="flex h-9 min-w-0 items-center gap-2 rounded-md bg-muted px-3 text-xs"
      data-ocid={`${ocid}.item`}
    >
      <span className="min-w-0 truncate text-foreground">{name}</span>
      {meta && <span className="shrink-0 text-muted-foreground">{meta}</span>}
      <button
        type="button"
        aria-label={`移除 ${name}`}
        disabled={disabled}
        onClick={onRemove}
        data-ocid={`${ocid}.delete_button`}
        className={cn(
          "ml-auto grid size-6 shrink-0 place-items-center rounded text-muted-foreground transition-smooth hover:text-foreground",
          FOCUS,
        )}
      >
        <X className="size-3.5" />
      </button>
    </div>
  );
}

export function TextField({
  value,
  onChange,
  placeholder,
  ariaLabel,
  disabled,
  invalid,
  ocid,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  ariaLabel: string;
  disabled?: boolean;
  invalid?: boolean;
  ocid: string;
}) {
  return (
    <input
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      aria-label={ariaLabel}
      aria-invalid={invalid || undefined}
      disabled={disabled}
      autoComplete="off"
      spellCheck={false}
      data-ocid={ocid}
      className="h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-3 font-mono text-xs text-foreground transition-smooth placeholder:font-body placeholder:text-muted-foreground focus:border-primary focus:outline-none disabled:opacity-60 aria-[invalid=true]:border-destructive/60"
    />
  );
}

export function FieldLabel({ children }: { children: ReactNode }) {
  return <p className="mb-2 text-xs text-muted-foreground">{children}</p>;
}
