import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useSession } from "@/store/useSession";

const KEYS: [string, string][] = [
  ["Space", "播放 / 暂停"],
  ["←  →", "上一句 / 下一句"],
  ["R", "单句循环"],
  ["B", "盲听遮罩"],
  ["T", "显示 / 隐藏译文"],
  ["F", "显示 / 隐藏振假名"],
  ["E", "句末停顿"],
  ["/", "展开提问框"],
  ["Tab", "在提问框内填入当前选中词条"],
  ["?", "快捷键"],
];

export function ShortcutsOverlay() {
  const open = useSession((s) => s.shortcutsOpen);
  const setOpen = useSession((s) => s.setOpen);

  return (
    <Dialog open={open} onOpenChange={(v) => setOpen("shortcutsOpen", v)}>
      <DialogContent
        className="max-w-xs rounded-lg border bg-popover p-5 shadow-elevated sm:max-w-xs"
        data-ocid="shortcuts.dialog"
      >
        <DialogHeader>
          <DialogTitle className="text-sm font-normal">键盘快捷键</DialogTitle>
          <DialogDescription className="sr-only">
            Echo 工作台键盘快捷键列表
          </DialogDescription>
        </DialogHeader>
        <dl className="divide-y text-xs">
          {KEYS.map(([k, v]) => (
            <div
              key={k}
              className="flex items-center justify-between gap-3 py-2"
            >
              <dt className="text-muted-foreground">{v}</dt>
              <dd className="shrink-0">
                <kbd className="rounded-sm border bg-background px-1.5 py-0.5 font-mono text-[11px] text-foreground">
                  {k}
                </kbd>
              </dd>
            </div>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  );
}
