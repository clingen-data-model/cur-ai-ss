/* Admin: every account and its paper upload allowance.
 *
 * `max_papers` is uploads left, not a lifetime cap (each upload takes one
 * off), so the action grants more rather than setting a number: a grant can
 * never take away uploads someone had. There is no unlimited.
 *
 * The page is only linked for admins, but the server is what enforces it:
 * every endpoint behind it answers 403 to anyone else.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import {
  grantPapersAdminUsersUserIdPaperGrantPost,
  listUsersForAdminAdminUsersGet,
} from '@/api/generated'
import type { UserAdminResp } from '@/api/generated/types.gen'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { errorDetail, useAuth } from '@/lib/auth'

/** The server's bound on one grant (`MAX_PAPER_GRANT` in lib/models/user.py). */
const MAX_GRANT = 1000
const DEFAULT_GRANT = 10
const USERS_KEY = ['admin', 'users']

function displayName(user: UserAdminResp): string {
  return `${user.first_name} ${user.last_name}`.trim() || user.email
}

function uploads(count: number): string {
  return `${count} upload${count !== 1 ? 's' : ''}`
}

function UserRow({ user }: { user: UserAdminResp }) {
  const queryClient = useQueryClient()
  const { user: me } = useAuth()
  const [amount, setAmount] = useState(String(DEFAULT_GRANT))
  const count = Number(amount)
  const valid = Number.isInteger(count) && count >= 1 && count <= MAX_GRANT

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: USERS_KEY })
    // An admin changing their own allowance: the header's count reads /auth/me.
    if (me?.id === user.id) queryClient.invalidateQueries({ queryKey: ['auth', 'me'] })
  }

  const grant = useMutation({
    mutationFn: () =>
      grantPapersAdminUsersUserIdPaperGrantPost({
        path: { user_id: user.id },
        body: { papers: count },
        throwOnError: true,
      }),
    onSuccess: () => {
      refresh()
      toast.success(`Gave ${displayName(user)} ${uploads(count)} more.`)
    },
    onError: (err) => toast.error(errorDetail(err, 'Could not grant uploads.')),
  })

  return (
    <TableRow>
      <TableCell>
        <p className="font-medium leading-tight">{displayName(user)}</p>
        <p className="text-xs text-muted-foreground">{user.email}</p>
      </TableCell>
      <TableCell>
        <div className="flex gap-1">
          {!user.is_active && <Badge variant="outline">Pending</Badge>}
          {user.is_admin && <Badge variant="secondary">Admin</Badge>}
        </div>
      </TableCell>
      <TableCell className="tabular-nums">{uploads(user.max_papers)}</TableCell>
      <TableCell>
        <form
          className="flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (valid) grant.mutate()
          }}
        >
          <Input
            type="number"
            min={1}
            max={MAX_GRANT}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            aria-label={`Uploads for ${displayName(user)}`}
            className="h-8 w-20"
          />
          <Button
            type="submit"
            size="sm"
            variant="outline"
            disabled={!valid || grant.isPending}
          >
            {grant.isPending && <Spinner className="mr-2" />}
            Add
          </Button>
        </form>
      </TableCell>
    </TableRow>
  )
}

export function AdminPage() {
  const { user } = useAuth()
  const usersQuery = useQuery({
    queryKey: USERS_KEY,
    queryFn: () =>
      listUsersForAdminAdminUsersGet({ throwOnError: true }) as unknown as Promise<
        UserAdminResp[]
      >,
    enabled: user?.is_admin === true,
  })

  if (!user) return null
  if (!user.is_admin) {
    return <p className="text-sm text-muted-foreground">This page is for admins.</p>
  }

  return (
    <div className="max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Admin</h1>
        <p className="text-sm text-muted-foreground">
          Paper uploads each account has left. Add grants that many more.
        </p>
      </div>
      {usersQuery.isLoading && <Spinner />}
      {usersQuery.isError && (
        <p className="text-sm text-destructive">
          {errorDetail(usersQuery.error, 'Could not load users.')}
        </p>
      )}
      {usersQuery.data && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>User</TableHead>
              <TableHead>Account</TableHead>
              <TableHead>Uploads left</TableHead>
              <TableHead>Grant uploads</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {usersQuery.data.map((row) => (
              <UserRow key={row.id} user={row} />
            ))}
          </TableBody>
        </Table>
      )}
    </div>
  )
}
