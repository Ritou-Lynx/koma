import { Workspace } from "@/components/Workspace";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { echoApi } from "@/lib/api";
import { useSession } from "@/store/useSession";
import { useEffect } from "react";
import { toast } from "sonner";

declare global {
  interface Window {
    pywebview?: {
      api?: {
        set_theme?: (mode: "dark" | "light") => Promise<boolean>;
      };
    };
  }
}

export default function App() {
  const theme = useSession((s) => s.theme);

  useEffect(() => {
    const el = document.documentElement;
    el.classList.toggle("dark", theme === "dark");
    el.removeAttribute("data-palette");
    el.removeAttribute("data-mark");

    // Sync PWA / browser status bar color
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      metaTheme.setAttribute("content", theme === "dark" ? "#100E0B" : "#FAFAF9");
    }

    // Sync Windows 10/11 native DWM title bar dynamically when running in desktop_app.py
    const syncNativeTitleBar = () => {
      void window.pywebview?.api?.set_theme?.(theme);
    };
    syncNativeTitleBar();
    window.addEventListener("pywebviewready", syncNativeTitleBar);
    return () => {
      window.removeEventListener("pywebviewready", syncNativeTitleBar);
    };
  }, [theme]);

  // First-run hint on a fresh install: point the user to settings when no AI channel is configured yet.
  useEffect(() => {
    const hintKey = "koma-ai-setup-hint-v1";
    try {
      if (localStorage.getItem(hintKey)) return;
    } catch {
      return;
    }
    echoApi
      .getSettings()
      .then((server) => {
        const hasChannel = Object.values(server.ai_channels ?? {}).some(Boolean);
        if (hasChannel) return;
        try {
          localStorage.setItem(hintKey, "1");
        } catch {
          // ignore storage errors
        }
        toast("尚未配置 AI 通道", {
          description:
            "在右上角「设置」中填写 API Key 或登录本机 CLI，即可启用 AI 翻译、批注与追问；不配置也能离线看字幕、跟读与复习。",
          duration: 15000,
          action: {
            label: "打开设置",
            onClick: () => useSession.getState().setOpen("settingsOpen", true),
          },
        });
      })
      .catch(() => {
        // Offline standalone mode
      });
  }, []);

  // Restore last watched episode & catalog + mirror bookmarks from local DB
  useEffect(() => {
    void useSession.getState().bootstrapSession();
    void useSession.getState().syncBookmarksFromServer();

    // Pick up bookmarks merged from other devices after a background sync.
    const refreshBookmarks = () => {
      void useSession.getState().syncBookmarksFromServer();
    };
    const timer = window.setInterval(refreshBookmarks, 60_000);
    window.addEventListener("focus", refreshBookmarks);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refreshBookmarks);
    };
  }, []);

  return (
    <TooltipProvider delayDuration={300}>
      <Workspace />
      <Toaster theme={theme} position="bottom-center" />
    </TooltipProvider>
  );
}
