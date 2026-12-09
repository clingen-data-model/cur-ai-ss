/* A paper's extraction-status badge, clickable for pipeline detail.
 *
 * Shared between the gene table's cards and the all-papers table's rows, so
 * both give the same "click the badge -> progress bars" flow rather than two
 * independent takes on it. Lifted out of
 * GeneTable, which was its only caller until the papers table needed the same
 * click target on its own status cell.
 */
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { RefreshCw } from 'lucide-react'
import { getTaskStatsStatsGet, listTasksPapersPaperIdTasksGet } from '@/api/generated'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Spinner } from '@/components/ui/spinner'
import { TaskTimeline } from '@/components/TaskTimeline'
import { RerunTaskDialog } from '@/components/PaperActions'
import { Hint } from '@/components/Hint'
import type { PaperSummaryResp, TaskType } from '@/api/generated/types.gen'

/** The badge's click target: the pipeline's progress bars.
 *
 * A popover rather than a hover card because it holds a button, and hover cards
 * are keyboard- and touch-hostile. Its queries are disabled until it opens, so
 * a table or grid of papers does not fetch tasks for every row on screen.
 */
/** Narrower than PaperSummaryResp so a PaperResp (the paper-detail page's
 * shape, which has no precomputed `status` -- see PaperTaskStatus's
 * docstring) can supply this one field itself, computed from its own
 * `tasks`, without a fake/partial PaperSummaryResp. Mirrors PaperActions.tsx's
 * RerunnablePaper. */
type ProgressPaper = Pick<PaperSummaryResp, 'id' | 'title' | 'filename' | 'status'>

export function PaperProgressPopover({
  paper,
  children,
}: {
  paper: ProgressPaper
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const [rerunOpen, setRerunOpen] = useState(false)
  // The step the re-run dialog opens on: the one clicked in the timeline,
  // or the dialog's own default from the header button.
  const [rerunType, setRerunType] = useState<TaskType | undefined>(undefined)
  const isRunning = paper.status === 'running'

  const tasksQuery = useQuery({
    queryKey: ['paper-tasks', paper.id],
    queryFn: () =>
      listTasksPapersPaperIdTasksGet({
        path: { paper_id: paper.id },
        throwOnError: true,
      }),
    enabled: open,
    // Faster than the worker's own 5s claim cadence -- a popover someone is
    // actively watching is worth the occasional repeated-rows fetch for the
    // snappier feel. Off entirely once nothing is in flight -- a finished
    // paper's popover has nothing left to learn by polling. "In flight" must
    // include Pending, not just Running: a successor task is created Pending
    // the instant its predecessor completes, and only flips to Running once
    // the worker's next poll starts it (up to 5s later). Checking Running
    // alone meant that gap could be the exact moment a fetch landed --
    // nothing yet Running, so this returned false and polling stopped for
    // good, leaving a real (if not-yet-started) successor stuck showing gray
    // until the popover was closed and reopened.
    refetchInterval: (query) =>
      query.state.data?.some((t) => t.status !== 'Completed' && t.status !== 'Failed')
        ? 3_000
        : false,
  })

  // Shared across every badge on screen: one response backs all of them.
  const statsQuery = useQuery({
    queryKey: ['task-stats'],
    queryFn: () => getTaskStatsStatsGet(),
    enabled: open,
    staleTime: 30 * 60 * 1000,
  })

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger type="button" className="cursor-pointer">
          {children}
        </PopoverTrigger>
        <PopoverContent className="w-80 space-y-3">
          <div className="flex items-center gap-1.5">
            <p className="flex-1 truncate text-sm font-medium leading-tight">
              {paper.title ?? paper.filename}
            </p>
            <Hint label="Re-run agents">
              <button
                type="button"
                disabled={isRunning}
                onClick={() => {
                  setRerunType(undefined)
                  setRerunOpen(true)
                }}
                className="flex items-center justify-center size-6 shrink-0 rounded text-muted-foreground hover:text-foreground hover:bg-muted cursor-pointer transition-colors disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <RefreshCw className="size-3.5" />
              </button>
            </Hint>
          </div>
          {tasksQuery.isPending ? (
            <div className="flex justify-center py-6">
              <Spinner />
            </div>
          ) : tasksQuery.isError ? (
            <p className="text-sm text-destructive">Could not load progress.</p>
          ) : (
            <TaskTimeline
              tasks={tasksQuery.data ?? []}
              stats={statsQuery.data}
              onRerun={(type) => {
                setRerunType(type)
                setRerunOpen(true)
              }}
            />
          )}
        </PopoverContent>
      </Popover>

      <RerunTaskDialog paper={paper} open={rerunOpen} onOpenChange={setRerunOpen} initialTaskType={rerunType} />
    </>
  )
}
