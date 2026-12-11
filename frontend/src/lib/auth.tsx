/* Authentication state.
 *
 * The session is an HttpOnly cookie that /auth/login sets and /auth/logout clears
 * (lib/api/auth.py). Scripts cannot read it, so "signed in" is whatever /auth/me says:
 * a user, or a 401. There is no refresh, so an expired session simply starts failing
 * and we bounce back to the login screen.
 */
import React, { createContext, useCallback, useContext, useEffect } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { loginAuthLoginPost, logoutAuthLogoutPost } from '@/api/generated'
import type { UserResp } from '@/api/generated/types.gen'
import { API_BASE_URL, onUnauthorized } from '@/lib/api'

export const MIN_PASSWORD_LENGTH = 8

// Mirrors _EMAIL_RE in lib/models/user.py so the client rejects the same
// addresses the API would.
export const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

interface AuthContextValue {
  user: UserResp | null
  signedIn: boolean
  isLoading: boolean
  signIn: (email: string, password: string) => Promise<void>
  signOut: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

const ME_KEY = ['auth', 'me'] as const

/* The signed-in user, or null when there is no valid session. A plain fetch rather
 * than the SDK: a 401 here is the ordinary answer when signed out, not an expired
 * session, so it must not reach the 401 interceptor, which signs out. */
async function fetchMe(): Promise<UserResp | null> {
  const response = await fetch(`${API_BASE_URL}/auth/me`, { credentials: 'include' })
  if (response.status === 401) return null
  if (!response.ok) throw new Error(`GET /auth/me failed: ${response.status}`)
  return (await response.json()) as UserResp
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient()

  const { data: user, isPending } = useQuery({
    queryKey: ME_KEY,
    queryFn: fetchMe,
    retry: false,
    staleTime: 5 * 60 * 1000,
  })

  // Forget everything fetched as the previous user, then record "signed out".
  // Removing rather than clearing the cache keeps the /auth/me query from
  // refetching while the cookie may still be on its way out.
  const forgetSession = useCallback(() => {
    queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'auth' })
    queryClient.setQueryData(ME_KEY, null)
  }, [queryClient])

  const signOut = useCallback(async () => {
    // Clears the HttpOnly cookie, which only the server can do. A failure still
    // signs out here: the cookie then expires on its own.
    await logoutAuthLogoutPost().catch(() => {})
    forgetSession()
  }, [forgetSession])

  // A 401 from any endpoint means the session expired or was revoked. Signing out
  // re-renders the guard, which sends the user to /login.
  useEffect(
    () =>
      onUnauthorized(() => {
        void signOut()
      }),
    [signOut],
  )

  // The SDK's static return type is the full response envelope, but the client is
  // configured with responseStyle: 'data', so at runtime this is the body. The rest
  // of the app casts the same way (see hooks/usePaperPatients.ts).
  const signIn = useCallback(
    async (email: string, password: string) => {
      const signedInUser = (await loginAuthLoginPost({
        body: { email, password },
      })) as unknown as UserResp
      queryClient.setQueryData(ME_KEY, signedInUser)
    },
    [queryClient],
  )

  return (
    <AuthContext.Provider
      value={{
        user: user ?? null,
        signedIn: user != null,
        isLoading: isPending,
        signIn,
        signOut,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used within an AuthProvider')
  return ctx
}

/** Pull the FastAPI `detail` string out of a thrown error, else a fallback. */
export function errorDetail(err: unknown, fallback: string): string {
  const detail = (err as { detail?: unknown })?.detail
  if (typeof detail === 'string') return detail
  const message = (err as { message?: unknown })?.message
  if (typeof message === 'string') return message
  return fallback
}
