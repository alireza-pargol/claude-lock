export type Mode = 'auto' | 'quality' | 'balanced' | 'saver' | 'off'
export type Limit = { kind: string; percentUsed: number; resetsAt?: string }
export type Live = { context: number; trigger: number; limits: Limit[]; expiresAt: number; ttl: string }
export type Session = { deferred: number; isFresh: boolean; offset: number; isBusy: boolean; lastAt: number; used: string[] }
export type Totals = {
  requests: number
  contextSum: number
  spent: number
  saved: number
  compactions: number
  sessions: number
}
/** Mean context per request before the mod, measured by claude-lock; 0 when unknown. */
export type Baseline = number

declare module 'claude-code' {
  interface PluginState {
    tokenban: {
      mode: Shaped<Mode>
      baseline: Shaped<Baseline>
      live: Shaped<Live>
      session: Shaped<Session>
      totals: Shaped<Totals>
    }
  }
}
