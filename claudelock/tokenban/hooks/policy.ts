import type { Limit, Mode } from '../types'

export type Profile = 'quality' | 'balanced' | 'saver'

// Context size past which a quiet moment between two tasks compacts, for a
// window that compacts by itself at 250k or later. Smaller windows scale down
// (see `boundary`). Mid-task, the engine compacts by its own trigger.
const BOUNDARY: Record<Profile, number> = {
  quality: 220_000,
  balanced: 160_000,
  saver: 130_000,
}
const SHARE: Record<Profile, number> = { quality: 0.75, balanced: 0.65, saver: 0.55 }

// The engine keeps this much of the window free before it compacts by itself,
// when the breakdown that says so exactly is not at hand.
export const RESERVE = 33_000
export const QUIET = 4 * 60_000

/** Where the engine compacts by itself: the compaction window less its buffer. */
export function engineTrigger(window: number, buffer?: number): number {
  const w = window > 0 ? window : 200_000
  return Math.max(50_000, w - (buffer ?? RESERVE))
}

export function boundary(profile: Profile, trigger: number): number {
  return Math.min(BOUNDARY[profile], Math.round(SHARE[profile] * trigger))
}

/** Below this, a conversation is too short to be worth a summary. */
export function idleMin(trigger: number): number {
  return Math.min(120_000, Math.round(0.5 * trigger))
}

const SPAN: Record<string, number> = {
  five_hour: 5 * 3_600_000,
  seven_day: 7 * 24 * 3_600_000,
}

/** Percent the window reaches at its reset if the pace so far holds. */
export function projected(limit: Limit | undefined, now: number): number | null {
  const span = limit && SPAN[limit.kind]
  const resets = limit?.resetsAt ? Date.parse(limit.resetsAt) : NaN
  if (!limit || !span || !Number.isFinite(resets) || resets <= now) return null
  const elapsed = 1 - (resets - now) / span
  // Too early in the window for its pace to mean anything.
  if (elapsed < 0.1) return null
  return Math.round(limit.percentUsed / elapsed)
}

export function isLive(limit: Limit, now: number): boolean {
  return !limit.resetsAt || Date.parse(limit.resetsAt) > now
}

export function pick(mode: Mode, limits: Limit[], now: number): Profile | null {
  if (mode === 'off') return null
  if (mode !== 'auto') return mode
  const five = limits.find(l => l.kind === 'five_hour' && isLive(l, now))
  const week = limits.find(l => l.kind === 'seven_day' && isLive(l, now))
  const pace = projected(week, now)
  if ((five?.percentUsed ?? 0) >= 75 || (week?.percentUsed ?? 0) >= 90) return 'saver'
  if (pace !== null && pace > 100) return 'saver'
  if (pace !== null && pace < 50 && (five?.percentUsed ?? 0) < 50) return 'quality'
  return 'balanced'
}

export const MODES: readonly Mode[] = ['auto', 'quality', 'balanced', 'saver', 'off']
export const isMode = (value: unknown): value is Mode => MODES.includes(value as Mode)

type Usage = {
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
  ephemeral_5m_input_tokens?: number
}

export const contextOf = (u: Usage) =>
  u.input_tokens + u.cache_read_input_tokens + u.cache_creation_input_tokens

/** Tokens weighted by API price ratios, in units of one uncached input token. */
export function weigh(u: Usage): number {
  const short = u.ephemeral_5m_input_tokens ?? 0
  const long = u.cache_creation_input_tokens - short
  return (
    u.input_tokens + 0.1 * u.cache_read_input_tokens + 1.25 * short + 2 * long + 5 * u.output_tokens
  )
}

/**
 * What `extra` more tokens of context would have cost one request: a cache read,
 * or a full write when over an hour had passed. A request that is written anew
 * for another reason, a compaction above all, is not credited as a write.
 */
export function avoided(extra: number, sinceLast: number): number {
  return extra * (sinceLast > 3_600_000 ? 2 : 0.1)
}
