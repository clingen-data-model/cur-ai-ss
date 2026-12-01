/* The app's route table, assembled by hand.
 *
 * TanStack Router ships a codegen plugin that writes this file from the
 * filenames under routes/. It is not installed -- vite.config.ts loads only
 * react() and tailwindcss() -- so adding a component under routes/ does nothing
 * on its own. A new route needs three edits here: import it, declare a Route,
 * and list it in addChildren below.
 *
 * Previously named routeTree.gen.ts, which said the opposite: the docs told
 * people not to edit a file that nothing generates, and adding a route is
 * impossible without editing it. Not named routes.ts either -- that would sit
 * beside the routes/ directory and its index.tsx, and the two resolve
 * differently for the same import specifier.
 *
 * Every route nests under rootRoute, whose component is RootLayout -- which is
 * why the header, footer, auth gate and toaster render on every page.
 */
import { RootRoute, Route } from '@tanstack/react-router'
import { isPaperState, type PaperState, isReviewState, type ReviewState } from './lib/paperState'

import { RootLayout } from './routes/__root'
import { HomePage } from './routes/index'
import { LoginPage } from './routes/login'
import { ExtractionPage } from './routes/papers.$paperId.extraction'
import { parseExtractionTab, type ExtractionTab } from './lib/extractionTabs'
import { SettingsPage } from './routes/settings'
import { AdminPage } from './routes/admin'

const rootRoute = new RootRoute({
  component: RootLayout,
})

/** `?worked_by=` narrows the papers table to one person's work.
 *
 * In the URL rather than component state so a personal view is a link someone
 * can bookmark -- which is what replaced a separate "My Papers" tab -- and so
 * it survives a reload.
 *
 * Values: absent or 'anyone' for everything, 'me' for the signed-in user, or a
 * numeric user id. 'me' is a distinct value rather than that user's id so a
 * bookmarked link keeps meaning "mine" for whoever opens it.
 */
export interface IndexSearch {
  worked_by?: 'anyone' | 'me' | number
  /** A PaperState, or absent for every state. */
  status?: PaperState
  /** A ReviewState, or absent for every review state. */
  review_status?: ReviewState
  /** A specific reviewer's user id, independent of review_status -- the two
   * compose (e.g. "In progress" + this) rather than one replacing the other.
   * Matches every paper that person is one of the assignees of. */
  review_assignee?: number
  /** Which of the two Curations-home tabs was last open. Absent means
   * 'genes' -- the default is left out of the URL rather than written
   * explicitly, same as 'anyone' for worked_by below. */
  tab?: 'genes' | 'papers'
}

const indexRoute = new Route({
  getParentRoute: () => rootRoute,
  path: '/',
  component: HomePage,
  validateSearch: (search: Record<string, unknown>): IndexSearch => {
    const parsed: IndexSearch = {}

    const who = search.worked_by
    if (who === 'me' || who === 'anyone') {
      parsed.worked_by = who
    } else {
      const id = Number(who)
      if (Number.isInteger(id) && id > 0) parsed.worked_by = id
    }

    // The four states the table speaks in, not the six the API reports -- see
    // lib/paperState. An old link carrying 'pending' or 'partial' simply falls
    // through to showing everything, which is the same forgiving behaviour as
    // any other unreadable filter below.
    const status = search.status
    if (isPaperState(status)) parsed.status = status

    // Review states for curation workflow filtering.
    const reviewStatus = search.review_status
    if (isReviewState(reviewStatus)) parsed.review_status = reviewStatus

    // A specific reviewer, independent of review_status above.
    const reviewAssignee = search.review_assignee
    const reviewAssigneeId = Number(reviewAssignee)
    if (Number.isInteger(reviewAssigneeId) && reviewAssigneeId > 0) {
      parsed.review_assignee = reviewAssigneeId
    }

    // Anything unreadable falls through to showing everything rather than
    // erroring: these are filters, and a broken one should not be a broken page.

    const tab = search.tab
    if (tab === 'genes' || tab === 'papers') parsed.tab = tab

    return parsed
  },
})

const loginRoute = new Route({
  getParentRoute: () => rootRoute,
  path: '/login',
  component: LoginPage,
})

const settingsRoute = new Route({
  getParentRoute: () => rootRoute,
  path: '/settings',
  component: SettingsPage,
})

const adminRoute = new Route({
  getParentRoute: () => rootRoute,
  path: '/admin',
  component: AdminPage,
})

export interface ExtractionSearch {
  /** The open tab. Absent means 'occurrences', the default, which is left
   * out of the URL the same way the index route leaves out its defaults. */
  tab?: ExtractionTab
  /** The occurrence open on the Occurrences tab: its row's panel in the
   * table or, with `review`, its step in the occurrence review. In the URL so
   * a link or a refresh lands on it. */
  occurrence?: number
  /** Which of that row's panels is open. Absent means the Individual one. */
  panel?: 'variant'
  /** The occurrence review is open. */
  review?: 'occurrences'
}

const papersExtractionRoute = new Route({
  getParentRoute: () => rootRoute,
  path: '/papers/$paperId/extraction',
  component: ExtractionPage,
  validateSearch: (search: Record<string, unknown>): ExtractionSearch => {
    const parsed: ExtractionSearch = {}
    const tab = parseExtractionTab(search.tab)
    if (tab !== undefined && tab !== 'occurrences') parsed.tab = tab
    // The rest belongs to the Occurrences tab and means nothing on another.
    if (parsed.tab !== undefined) return parsed
    const occurrence = Number(search.occurrence)
    if (Number.isInteger(occurrence) && occurrence > 0) parsed.occurrence = occurrence
    if (parsed.occurrence !== undefined && search.panel === 'variant') parsed.panel = 'variant'
    if (search.review === 'occurrences') parsed.review = 'occurrences'
    return parsed
  },
})

export const routeTree = rootRoute.addChildren([
  indexRoute,
  loginRoute,
  settingsRoute,
  adminRoute,
  papersExtractionRoute,
])

export { papersExtractionRoute }
