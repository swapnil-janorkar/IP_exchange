"use client"

import React, { createContext, useContext, useState, useCallback, useEffect, useRef } from "react"
import { registerRefreshHandler } from "@/lib/api"

export type UserRole = "innovator" | "organisation" | "admin" | null

export interface AuthUser {
  id: number
  email: string
  role: UserRole
  full_name: string | null
  is_active: boolean
  is_verified: boolean
  access_token: string
  refresh_token: string
}

interface AuthContextValue {
  user: AuthUser | null
  isAuthenticated: boolean
  signIn: (email: string, password: string) => Promise<AuthUser>
  signUp: (data: { email: string; password: string; full_name: string; role: "innovator" | "organisation" }) => Promise<void>
  signOut: () => void
  setRole: (role: "innovator" | "organisation" | "admin") => void
  isLoading: boolean
  error: string | null
  clearError: () => void
}

const AuthContext = createContext<AuthContextValue | null>(null)

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const userRef = useRef<AuthUser | null>(null)
  const inflightRefresh = useRef<Promise<string | null> | null>(null)

  useEffect(() => {
    userRef.current = user
  }, [user])

  const refreshAccessToken = useCallback(async (): Promise<string | null> => {
    const current = userRef.current
    if (!current?.refresh_token) return null
    if (inflightRefresh.current) return inflightRefresh.current

    const job = (async () => {
      try {
        const res = await fetch(`${API_BASE}/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: current.refresh_token }),
        })
        if (!res.ok) {
          setUser(null)
          return null
        }
        const tokens = await res.json()
        setUser((prev) =>
          prev
            ? {
                ...prev,
                access_token: tokens.access_token,
                refresh_token: tokens.refresh_token,
              }
            : null,
        )
        return tokens.access_token as string
      } catch {
        return null
      } finally {
        inflightRefresh.current = null
      }
    })()

    inflightRefresh.current = job
    return job
  }, [])

  useEffect(() => {
    registerRefreshHandler(refreshAccessToken)
    return () => registerRefreshHandler(null)
  }, [refreshAccessToken])

  const clearError = useCallback(() => setError(null), [])

  const signIn = useCallback(async (email: string, password: string): Promise<AuthUser> => {
    setIsLoading(true)
    setError(null)
    try {
      const res = await fetch(`${API_BASE}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      })

      if (!res.ok) {
        const data = await res.json().catch(() => ({}))
        throw new Error(data?.detail ?? "Invalid email or password.")
      }

      const tokens = await res.json()

      const profileRes = await fetch(`${API_BASE}/auth/me`, {
        headers: { Authorization: `Bearer ${tokens.access_token}` },
      })

      if (!profileRes.ok) throw new Error("Failed to load user profile.")

      const profile = await profileRes.json()

      const authUser: AuthUser = {
        ...profile,
        access_token: tokens.access_token,
        refresh_token: tokens.refresh_token,
      }
      setUser(authUser)
      return authUser
    } catch (err) {
      const message = err instanceof Error ? err.message : "Something went wrong."
      setError(message)
      throw new Error(message)
    } finally {
      setIsLoading(false)
    }
  }, [])

  const setRole = useCallback(
    (role: "innovator" | "organisation" | "admin") => {
      if (user) setUser({ ...user, role })
    },
    [user],
  )

  const signOut = useCallback(() => {
    const refreshToken = userRef.current?.refresh_token
    if (refreshToken) {
      void fetch(`${API_BASE}/auth/logout`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      }).catch(() => {})
    }
    setUser(null)
    setError(null)
  }, [])

  const signUp = useCallback(async (data: {
    email: string
    password: string
    full_name: string
    role: "innovator" | "organisation"
  }) => {
    setIsLoading(true)
    setError(null)
    try {
      const res = await fetch(`${API_BASE}/auth/register`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        const detail = body?.detail
        const message =
          typeof detail === "string"
            ? detail
            : Array.isArray(detail)
              ? detail.map((d: { msg?: string }) => d.msg).join(", ")
              : "Registration failed."
        throw new Error(message)
      }
      const loginRes = await fetch(`${API_BASE}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: data.email, password: data.password }),
      })
      if (!loginRes.ok) throw new Error("Account created! Please sign in.")
      const tokens = await loginRes.json()
      const profileRes = await fetch(`${API_BASE}/auth/me`, {
        headers: { Authorization: `Bearer ${tokens.access_token}` },
      })
      if (!profileRes.ok) throw new Error("Account created! Please sign in.")
      const profile = await profileRes.json()
      setUser({
        ...profile,
        access_token: tokens.access_token,
        refresh_token: tokens.refresh_token,
      })
    } catch (err) {
      const message = err instanceof Error ? err.message : "Something went wrong."
      setError(message)
      throw new Error(message)
    } finally {
      setIsLoading(false)
    }
  }, [])

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated: !!user,
        signIn,
        signUp,
        signOut,
        setRole,
        isLoading,
        error,
        clearError,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>")
  return ctx
}
