/* A paper's extraction progress, as one live row per pipeline task type,
 * grouped into the pipeline's stages (lib/tasks/tracks.py: Reading the paper,
 * Individuals and phenotypes, Variants, ...).
 *
 * Each stage is one expandable row saying whether it is done; a stage that is
 * running or has failed starts open, so what a curator needs to see is shown
 * and the finished or waiting stages stay one line each. Inside, a step goes
 * pending -> shimmering-with-a-counter while running -> checked off once
 * complete, the moment its own work lands. Where the caller offers a re-run,
 * a step that is not running is a button that opens the re-run dialog on that
 * step. The grouping and completion rules
 * live in lib/taskTimeline; this file only renders them.
 */
import { useState } from 'react'
import type { CSSProperties } from 'react'
import { Check, ChevronRight, RefreshCw, X, Zap } from 'lucide-react'
import { useNow } from '@/hooks/useNow'
import { formatElapsedLive, taskTypeProgress } from '@/lib/taskTimeline'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import type { TaskResp, TaskStatsResp, TaskType } from '@/api/generated/types.gen'
import { RERUNNABLE_TASK_TYPES } from '@/components/PaperActions'
import { stageProgress } from '@/lib/taskTimeline'
import type { StageProgress, TaskRowProgress, TaskRowStatus } from '@/lib/taskTimeline'
import { QUICK_RUN_LABEL } from '@/components/QuickRunCheckbox'
import { taskLabel } from '@/lib/taskLabel'

// Same palette PipelineProgress used, keyed by the track ids in
// lib/tasks/tracks.py -- one colour per track so the list reads as four
// grouped phases rather than one long undifferentiated column.
const TRACK_ACCENT: Record<string, string> = {
  paper: 'var(--color-chart-1)',
  patients: 'var(--color-chart-2)',
  variants: 'var(--color-chart-3)',
  analysis: 'var(--color-chart-4)',
  verification: 'var(--color-chart-5)',
}

function StatusMarker({
  row,
  accent,
}: {
  row: { status: TaskRowStatus; errorMessage: string | null }
  accent: string
}) {
  if (row.status === 'complete') {
    return <Check className="size-3.5" style={{ color: accent }} />
  }
  if (row.status === 'failed') {
    const icon = <X className="size-3.5 text-destructive" />
    if (!row.errorMessage) return icon
    return (
      <Tooltip>
        <TooltipTrigger render={<span className="cursor-help" />}>{icon}</TooltipTrigger>
        <TooltipContent className="max-w-72">{row.errorMessage}</TooltipContent>
      </Tooltip>
    )
  }
  if (row.status === 'running') {
    return (
      <span
        className="size-2 rounded-full animate-pulse"
        style={{ backgroundColor: accent }}
      />
    )
  }
  return <span className="size-1.5 rounded-full bg-muted-foreground/30" />
}

function TaskRow({ row, onRerun }: { row: TaskRowProgress; onRerun?: (type: TaskType) => void }) {
  const accent = TRACK_ACCENT[row.trackId] ?? 'var(--color-primary)'
  // A step is the way to its own re-run: a click opens the re-run dialog on
  // it. Not while it is running (there is nothing to re-run yet), and not
  // where the caller offers no re-run at all.
  const rerun =
    onRerun && row.status !== 'running' && RERUNNABLE_TASK_TYPES.includes(row.type)
      ? () => onRerun(row.type)
      : undefined

  const content = (
    <>
      <span className="flex size-4 shrink-0 items-center justify-center">
        <StatusMarker row={row} accent={accent} />
      </span>

      <span
        className={cn(
          'truncate',
          row.status === 'pending' && 'text-muted-foreground',
          row.status === 'complete' && 'text-foreground',
          row.status === 'running' && 'shimmer-text',
        )}
      >
        {taskLabel(row.type)}
        {row.instanceCount > 1 && (
          <span className="text-muted-foreground"> ({row.instanceCount})</span>
        )}
      </span>

      {/* A quick run looks like any other row once it is done; the marker is
        * how a curator tells a result they should read with that in mind. */}
      {row.quick && (
        <Tooltip>
          <TooltipTrigger render={<span className="flex shrink-0 cursor-help" />}>
            <Zap className="size-3 text-muted-foreground" />
          </TooltipTrigger>
          <TooltipContent>{QUICK_RUN_LABEL}</TooltipContent>
        </Tooltip>
      )}

      <span className="ml-auto flex shrink-0 items-center gap-2">
        {rerun && (
          // The icon alone: the popover is narrow, and a word here cut the
          // step's own name short. The button's label says "Re-run <step>".
          <RefreshCw className="size-3 text-muted-foreground opacity-0 transition-opacity group-hover/step:opacity-100 group-focus-visible/step:opacity-100" />
        )}
        {row.elapsedSeconds !== null && (
          <span className="text-xs tabular-nums text-muted-foreground">
            {formatElapsedLive(row.elapsedSeconds)}
          </span>
        )}
      </span>
    </>
  )

  const style = { '--shimmer-text-tint': accent } as CSSProperties
  if (!rerun) {
    return (
      <div className="flex items-center gap-2.5 py-1 text-sm" style={style}>
        {content}
      </div>
    )
  }
  return (
    <button
      type="button"
      onClick={rerun}
      aria-label={`Re-run ${taskLabel(row.type)}`}
      className="group/step -mx-1.5 flex w-[calc(100%+0.75rem)] cursor-pointer items-center gap-2.5 rounded px-1.5 py-1 text-left text-sm hover:bg-muted/50"
      style={style}
    >
      {content}
    </button>
  )
}

const STAGE_STATUS_TEXT: Record<TaskRowStatus, string> = {
  complete: 'Done',
  running: 'In progress',
  failed: 'Needs attention',
  pending: 'Waiting',
}

function StageRow({
  stage,
  open,
  onToggle,
  onRerun,
}: {
  stage: StageProgress
  open: boolean
  onToggle: () => void
  onRerun?: (type: TaskType) => void
}) {
  const accent = TRACK_ACCENT[stage.id] ?? 'var(--color-primary)'
  // Collapsed and under way: name the step it is on, so the one line still
  // says what is happening.
  const current = stage.rows.find((row) => row.status === 'running')
  const failedRow = stage.rows.find((row) => row.status === 'failed')
  return (
    <div>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex w-full items-center gap-2.5 rounded py-1 text-left text-sm hover:bg-muted/50"
        style={{ '--shimmer-text-tint': accent } as CSSProperties}
      >
        <span className="flex size-4 shrink-0 items-center justify-center">
          <StatusMarker
            row={{ status: stage.status, errorMessage: failedRow?.errorMessage ?? null }}
            accent={accent}
          />
        </span>
        <span
          className={cn(
            'truncate font-medium',
            stage.status === 'pending' && 'text-muted-foreground',
          )}
        >
          {stage.label}
        </span>
        <span className="ml-auto flex shrink-0 items-center gap-1 text-xs text-muted-foreground">
          {!open && current ? (
            <span className="max-w-40 truncate">{taskLabel(current.type)}…</span>
          ) : (
            STAGE_STATUS_TEXT[stage.status]
          )}
          <ChevronRight className={cn('size-3.5 transition-transform', open && 'rotate-90')} />
        </span>
      </button>
      {open && (
        <div className="ml-2 border-l pl-3.5">
          {stage.rows.map((row) => (
            <TaskRow key={row.type} row={row} onRerun={onRerun} />
          ))}
        </div>
      )}
    </div>
  )
}

export function TaskTimeline({
  tasks,
  stats,
  className,
  onRerun,
}: {
  tasks: TaskResp[]
  stats?: TaskStatsResp
  className?: string
  /** Given, a step that can be re-run is a button that asks for it: the
   * caller opens its re-run dialog on that step. */
  onRerun?: (type: TaskType) => void
}) {
  const anyRunning = tasks.some((t) => t.status === 'Running')
  const now = useNow(anyRunning)
  const rows = taskTypeProgress(tasks, stats, now)
  const stages = stageProgress(rows, stats)
  // A stage the curator opened or closed stays that way; the rest follow
  // their status (open while running or failed).
  const [toggled, setToggled] = useState<Record<string, boolean>>({})

  return (
    <div className={cn('max-h-80 space-y-0.5 overflow-y-auto', className)}>
      {stages
        ? stages.map((stage) => {
            const open =
              toggled[stage.id] ?? (stage.status === 'running' || stage.status === 'failed')
            return (
              <StageRow
                key={stage.id}
                stage={stage}
                open={open}
                onToggle={() => setToggled((prev) => ({ ...prev, [stage.id]: !open }))}
                onRerun={onRerun}
              />
            )
          })
        : rows.map((row) => <TaskRow key={row.type} row={row} onRerun={onRerun} />)}
    </div>
  )
}
