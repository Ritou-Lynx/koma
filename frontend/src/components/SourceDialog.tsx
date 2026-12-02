import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import { ChevronLeft, X } from "lucide-react";
import { useEffect, useState } from "react";
import { RecognizeStep } from "./AISubtitleTab";
import { ArticleStep } from "./ArticleTab";
import { SubtitleStep } from "./SubtitleTab";
import { OpenNewSource } from "./VideoSourceTab";
import { ContinueWatching } from "./source/ContinueWatching";

type Step = "main" | "article" | "subtitle" | "recognize";

const STEP_TITLE: Record<Step, string> = {
  main: "载入片源与精读",
  article: "图文精读",
  subtitle: "导入字幕",
  recognize: "无字幕识别",
};

const LINK =
  "h-8 rounded-md px-2 text-xs text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60";

function SourceBody({ onDone }: { onDone: () => void }) {
  const sourceTab = useSession((s) => s.sourceTab);
  const refreshCatalog = useSession((s) => s.refreshCatalog);

  const [step, setStep] = useState<Step>(
    sourceTab === "article"
      ? "article"
      : sourceTab === "subtitle"
        ? "subtitle"
        : sourceTab === "recognize"
          ? "recognize"
          : "main",
  );
  const [returned, setReturned] = useState(false);

  useEffect(() => {
    setStep(
      sourceTab === "article"
        ? "article"
        : sourceTab === "subtitle"
          ? "subtitle"
          : sourceTab === "recognize"
            ? "recognize"
            : "main",
    );
  }, [sourceTab]);

  useEffect(() => {
    void refreshCatalog();
  }, [refreshCatalog]);

  const back = () => {
    setReturned(true);
    setStep("main");
  };

  return (
    <>
      <header className="flex h-14 shrink-0 items-center gap-3 px-6">
        {(step === "subtitle" || step === "recognize") && (
          <button
            type="button"
            onClick={back}
            aria-label="返回"
            data-ocid="source.back.button"
            className="-ml-2 inline-flex h-8 items-center gap-0.5 rounded-md pr-2 pl-1 text-sm text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            <ChevronLeft className="size-4" aria-hidden />
            返回
          </button>
        )}
        <DialogTitle className="font-display text-lg font-medium tracking-wide text-foreground">
          {step === "subtitle" || step === "recognize" ? (
            <>
              <span className="mr-2 text-border" aria-hidden>
                /
              </span>
              {STEP_TITLE[step]}
            </>
          ) : (
            "载入"
          )}
        </DialogTitle>

        {(step === "main" || step === "article") && (
          <div className="inline-flex rounded-md bg-secondary/70 p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setStep("main")}
              className={cn(
                "rounded px-2.5 py-1 transition-smooth",
                step === "main"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              视频
            </button>
            <button
              type="button"
              onClick={() => setStep("article")}
              className={cn(
                "rounded px-2.5 py-1 transition-smooth",
                step === "article"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              文章
            </button>
          </div>
        )}

        <DialogDescription className="sr-only">
          打开视频、链接、字幕或文章
        </DialogDescription>
        <DialogClose
          className="ml-auto grid size-8 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          aria-label="关闭"
          data-ocid="source.close_button"
        >
          <X className="size-4" />
        </DialogClose>
      </header>

      <div className="min-h-0 flex-1 overflow-y-auto scrollbar-thin px-6 pb-6">
        {step === "main" ? (
          <div
            key="main"
            className={
              returned ? "animate-step-back space-y-9 pt-1" : "space-y-9 pt-1"
            }
          >
            <ContinueWatching onDone={onDone} />
            <OpenNewSource onDone={onDone} />
            <nav
              aria-label="字幕工具"
              className="-mx-2 flex items-center justify-between"
            >
              <button
                type="button"
                className={LINK}
                onClick={() => setStep("subtitle")}
                data-ocid="source.subtitle.open_modal_button"
              >
                导入字幕
              </button>
              <button
                type="button"
                className={LINK}
                onClick={() => setStep("recognize")}
                data-ocid="source.ai.open_modal_button"
              >
                无字幕识别
              </button>
            </nav>
          </div>
        ) : (
          <div key={step} className="animate-step-in pt-2">
            {step === "article" ? (
              <ArticleStep onDone={onDone} />
            ) : step === "subtitle" ? (
              <SubtitleStep onDone={onDone} />
            ) : (
              <RecognizeStep onDone={onDone} />
            )}
          </div>
        )}
      </div>
    </>
  );
}

export function SourceDialog() {
  const open = useSession((s) => s.sourceOpen);
  const setOpen = useSession((s) => s.setOpen);

  return (
    <Dialog open={open} onOpenChange={(v) => setOpen("sourceOpen", v)}>
      <DialogContent
        showCloseButton={false}
        className="source-dialog flex h-[min(640px,85vh)] max-w-3xl flex-col gap-0 overflow-hidden border-0 p-0 sm:max-w-3xl"
        data-ocid="source.dialog"
      >
        {open && <SourceBody onDone={() => setOpen("sourceOpen", false)} />}
      </DialogContent>
    </Dialog>
  );
}
