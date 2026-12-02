interface Props {
  stages: string[];
  stage: number;
  progress: number;
  ocid: string;
}

/** h-1 lime bar + one line naming the current stage. */
export function StagedProgress({ stages, stage, progress, ocid }: Props) {
  const pct = Math.round(progress * 100);
  return (
    <div className="space-y-2" data-ocid={ocid} aria-busy="true">
      <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
        <div
          className="h-full origin-left rounded-full bg-primary transition-transform duration-100 ease-linear"
          style={{ transform: `scaleX(${progress})` }}
        />
      </div>
      <p className="flex justify-between text-xs text-muted-foreground">
        <span>
          {stages[Math.max(0, Math.min(stage, stages.length - 1))]}…
          <span className="ml-2 text-muted-foreground/70">
            {Math.max(0, Math.min(stage, stages.length - 1)) + 1} /{" "}
            {stages.length}
          </span>
        </span>
        <span className="font-mono tabular">{pct}%</span>
      </p>
    </div>
  );
}
