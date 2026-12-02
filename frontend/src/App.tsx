import { Workspace } from "@/components/Workspace";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { echoApi } from "@/lib/api";
import { useSession } from "@/store/useSession";
import { useEffect } from "react";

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

  // Restore last watched episode & catalog + sync persisted bookmarks
  useEffect(() => {
    void useSession.getState().bootstrapSession();

    echoApi
      .listBookmarks()
      .then((items) => {
        if (!Array.isArray(items) || items.length === 0) return;
        useSession.setState((curr) => {
          const merged = { ...curr.bookmarks };
          for (const item of items) {
            if (item.key) merged[item.key] = item;
          }
          return { bookmarks: merged };
        });
      })
      .catch(() => {
        // Offline standalone mode
      });
  }, []);

  return (
    <TooltipProvider delayDuration={300}>
      <Workspace />
      <Toaster theme={theme} position="bottom-center" />
    </TooltipProvider>
  );
}
