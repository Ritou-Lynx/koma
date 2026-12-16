import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { usePlaybackEngine } from "@/hooks/usePlaybackEngine";
import { useShortcuts } from "@/hooks/useShortcuts";
import { useSession } from "@/store/useSession";
import { useEffect, useRef } from "react";
import { AIDrawer } from "./AIDrawer";
import { ArticleStage } from "./ArticleStage";
import { FloatingSelectionBar } from "./FloatingSelectionBar";
import { GrammarDialog } from "./GrammarDialog";
import { NotebookDialog } from "./NotebookDialog";
import { ReadingPanel } from "./ReadingPanel";
import { SettingsDialog } from "./SettingsDialog";
import { ShortcutsOverlay } from "./ShortcutsOverlay";
import { SourceDialog } from "./SourceDialog";
import { Stage } from "./Stage";
import { SubtitleBand } from "./SubtitleBand";
import { TopBar } from "./TopBar";
import { Transcript } from "./Transcript";
import { Transport } from "./Transport";

const HANDLE =
  "resize-handle bg-[oklch(var(--handle))] hover:bg-[oklch(var(--handle-hover))] data-[resize-handle-state=drag]:bg-[oklch(var(--handle-hover))]";

const PAD = "p-[calc(var(--panel-gap)/2)]";

export function Workspace() {
  usePlaybackEngine();
  useShortcuts();

  const aiOpen = useSession((s) => s.aiOpen);
  const mediaUrl = useSession((s) => s.mediaUrl);
  const sourceKind = useSession((s) => s.sourceKind);
  const hasCues = useSession((s) => s.data.cues.length > 0);
  const setOpen = useSession((s) => s.setOpen);
  const isWide = useMediaQuery("(min-width: 1280px)");
  const prevWideRef = useRef(isWide);
  const isArticleMode =
    hasCues && (sourceKind === "article" || !mediaUrl);

  useEffect(() => {
    if (prevWideRef.current && !isWide && aiOpen) {
      setOpen("aiOpen", false);
    }
    prevWideRef.current = isWide;
  }, [isWide, aiOpen, setOpen]);

  return (
    <div className="app-viewport flex h-dvh w-full flex-col overflow-hidden bg-background">
      <TopBar />

      <div className={`relative flex min-h-0 flex-1 ${PAD}`}>
        <ResizablePanelGroup
          direction="horizontal"
          autoSaveId="echo-main-cols-v2"
          className="min-w-0 flex-1"
        >
          <ResizablePanel
            defaultSize={66}
            minSize={46}
            className={`min-w-0 ${PAD}`}
          >
            <main
              className="panel-surface h-full dark:bg-background"
              data-ocid="workspace.page"
            >
              <div className="flex h-full flex-col overflow-hidden">
                {isArticleMode ? (
                  <ArticleStage />
                ) : (
                  <>
                    <Stage />
                    <Transport />
                    <SubtitleBand />
                  </>
                )}
              </div>
            </main>
          </ResizablePanel>

          <ResizableHandle
            className={HANDLE}
            data-ocid="workspace.columns.drag_handle"
          />

          <ResizablePanel
            defaultSize={34}
            minSize={22}
            maxSize={52}
            className="min-w-0"
          >
            {isArticleMode ? (
              <ResizablePanelGroup
                direction="vertical"
                autoSaveId="echo-article-right-rows"
              >
                <ResizablePanel defaultSize={46} minSize={24} className={PAD}>
                  <div className="panel-surface h-full">
                    <ReadingPanel />
                  </div>
                </ResizablePanel>

                <ResizableHandle
                  className={HANDLE}
                  data-ocid="workspace.article_rows.drag_handle"
                />

                <ResizablePanel defaultSize={54} minSize={26} className={PAD}>
                  <div className="panel-surface h-full">
                    <AIDrawer embedded />
                  </div>
                </ResizablePanel>
              </ResizablePanelGroup>
            ) : (
              <ResizablePanelGroup
                direction="vertical"
                autoSaveId="echo-mid-rows"
              >
                <ResizablePanel defaultSize={50} minSize={22} className={PAD}>
                  <div className="panel-surface h-full">
                    <Transcript />
                  </div>
                </ResizablePanel>

                <ResizableHandle
                  className={HANDLE}
                  data-ocid="workspace.rows.drag_handle"
                />

                <ResizablePanel defaultSize={50} minSize={26} className={PAD}>
                  <div className="panel-surface h-full">
                    <ReadingPanel />
                  </div>
                </ResizablePanel>
              </ResizablePanelGroup>
            )}
          </ResizablePanel>
        </ResizablePanelGroup>

        {/* Video-mode AI Drawer; hidden in Article Mode because AIDrawer is docked on the bottom-right */}
        {!isArticleMode &&
          aiOpen &&
          (isWide ? (
            <div className={`flex shrink-0 ${PAD}`}>
              <AIDrawer />
            </div>
          ) : (
            <>
              <div
                role="presentation"
                onClick={() => setOpen("aiOpen", false)}
                className="absolute inset-0 z-20 bg-foreground/10 backdrop-blur-[1px] animate-fade-in dark:bg-black/45"
              />
              <div
                className={`absolute bottom-0 right-0 top-0 z-30 flex ${PAD}`}
              >
                <AIDrawer overlayMode />
              </div>
            </>
          ))}
      </div>

      <SourceDialog />
      <NotebookDialog />
      <GrammarDialog />
      <SettingsDialog />
      <ShortcutsOverlay />
      <FloatingSelectionBar />
    </div>
  );
}
