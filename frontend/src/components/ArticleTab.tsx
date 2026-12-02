import { echoApi } from "@/lib/api";
import { useSession } from "@/store/useSession";
import type { ArticleSummary, Language } from "@/types/echo";
import { BookOpenText, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { ErrorLine, PrimaryButton, Segmented, TextField } from "./source/parts";

type LangOpt = "auto" | Language;

export function ArticleStep({ onDone }: { onDone: () => void }) {
  const [articles, setArticles] = useState<ArticleSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);

  const [title, setTitle] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [content, setContent] = useState("");
  const [lang, setLang] = useState<LangOpt>("auto");
  const [submitting, setSubmitting] = useState(false);
  const [curating, setCurating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadList = () => {
    setLoadingList(true);
    echoApi
      .listArticles()
      .then((res) => setArticles(res))
      .catch(() => setArticles([]))
      .finally(() => setLoadingList(false));
  };

  useEffect(() => {
    loadList();
  }, []);

  const handleOpenSaved = async (item: ArticleSummary) => {
    try {
      const detail = await echoApi.getSession(item.session_id);
      useSession.getState().applySessionDetail(detail);
      onDone();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "打开文章失败");
    }
  };

  const handleDeleteSaved = async (sessionId: string) => {
    setArticles((prev) => prev.filter((a) => a.session_id !== sessionId));
    try {
      await echoApi.deleteSession(sessionId, "single");
      void useSession.getState().refreshCatalog();
    } catch {
      // ignore
    }
  };

  const handleCreate = async () => {
    if (!content.trim()) {
      setError("请粘贴需要精读的英文或日文正文");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const detail = await echoApi.createArticle({
        title: title.trim(),
        content: content.trim(),
        language: lang === "auto" ? null : lang,
        source_url: sourceUrl.trim(),
        category: "精读文章",
      });
      useSession.getState().applySessionDetail(detail);
      void useSession.getState().refreshCatalog();
      toast.success(`已载入《${detail.title}》`);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建精读文章失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCurateFresh = async () => {
    setCurating(true);
    try {
      const updated = await echoApi.curateArticles(1);
      setArticles(updated);
      toast.success("已拉取新英文选篇");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "拉取失败");
    } finally {
      setCurating(false);
    }
  };

  return (
    <div className="space-y-7">
      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-medium text-muted-foreground">已存文章</h3>
          <button
            type="button"
            disabled={curating}
            onClick={() => void handleCurateFresh()}
            data-ocid="article.curate.button"
            className="inline-flex h-7 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted disabled:opacity-50"
          >
            {curating ? (
              <Loader2 className="size-3 animate-spin text-primary" />
            ) : (
              <RefreshCw className="size-3 text-primary" />
            )}
            <span>{curating ? "抓取中…" : "抓取新篇"}</span>
          </button>
        </div>

        {!loadingList && articles.length > 0 && (
          <div className="max-h-44 divide-y divide-border/60 overflow-y-auto rounded-md border bg-background/50 scrollbar-thin">
            {articles.map((art) => (
              <div
                key={art.session_id}
                className="flex items-center justify-between gap-3 px-3.5 py-2.5 transition-smooth hover:bg-secondary/40"
              >
                <button
                  type="button"
                  onClick={() => void handleOpenSaved(art)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="flex items-center gap-2">
                    <BookOpenText className="size-3.5 shrink-0 text-primary" />
                    <span className="truncate text-xs font-medium text-foreground">
                      {art.title}
                    </span>
                    <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                      {art.language.toUpperCase()}
                    </span>
                  </div>
                </button>
                <button
                  type="button"
                  aria-label="删除"
                  onClick={() => void handleDeleteSaved(art.session_id)}
                  className="flex size-7 shrink-0 items-center justify-center rounded text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  <Trash2 className="size-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-medium text-muted-foreground">新建文章</h3>
          <Segmented<LangOpt>
            label="语言"
            value={lang}
            onChange={setLang}
            ocidPrefix="article.lang"
            options={[
              { value: "auto", label: "自动" },
              { value: "en", label: "英语" },
              { value: "ja", label: "日语" },
            ]}
          />
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          <TextField
            value={title}
            onChange={setTitle}
            ariaLabel="标题"
            ocid="article.title.input"
            placeholder="标题（选填）"
          />
          <TextField
            value={sourceUrl}
            onChange={setSourceUrl}
            ariaLabel="链接"
            ocid="article.url.input"
            placeholder="来源链接（选填）"
          />
        </div>

        <textarea
          value={content}
          onChange={(e) => {
            setContent(e.target.value);
            if (error) setError(null);
          }}
          rows={7}
          placeholder="粘贴英文或日文正文…"
          className="w-full resize-y rounded-md border bg-background px-3 py-2.5 text-xs leading-relaxed text-foreground placeholder:text-muted-foreground/55 focus:border-ring/70 focus:outline-none"
        />

        {error && <ErrorLine ocid="article.error">{error}</ErrorLine>}

        <div className="flex justify-end">
          <PrimaryButton
            ocid="article.submit.button"
            onClick={() => void handleCreate()}
            disabled={submitting || !content.trim()}
          >
            {submitting ? "载入中…" : "开始精读"}
          </PrimaryButton>
        </div>
      </section>
    </div>
  );
}
