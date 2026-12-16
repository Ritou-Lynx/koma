import { StrictMode } from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

function syncPlatformSafeAreaClass() {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  const ua = navigator.userAgent || "";
  const isAppleTouch =
    /iPad|iPhone|iPod/.test(ua) ||
    (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const navStandalone = Boolean(
    (navigator as Navigator & { standalone?: boolean }).standalone,
  );
  const mediaStandalone =
    window.matchMedia("(display-mode: standalone)").matches ||
    window.matchMedia("(display-mode: minimal-ui)").matches ||
    window.matchMedia("(display-mode: window-controls-overlay)").matches;
  const chromelessAppleWindow =
    isAppleTouch &&
    window.outerHeight > 0 &&
    window.outerHeight - window.innerHeight < 48;

  const root = document.documentElement;
  root.classList.toggle("apple-touch", isAppleTouch);
  root.classList.toggle(
    "ios-standalone",
    isAppleTouch && (navStandalone || mediaStandalone || chromelessAppleWindow),
  );
}

syncPlatformSafeAreaClass();
window.addEventListener("resize", syncPlatformSafeAreaClass, { passive: true });

ReactDOM.createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
