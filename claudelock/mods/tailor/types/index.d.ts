export type Mode = 'on' | 'frozen' | 'off'
/** One thing learned about the user; `scope` is 'general' or a project folder. */
export type Rule = {
  id: string
  text: string
  scope: string
  weight: number
  pinned: boolean
  explicit: boolean
  createdAt: number
  seenAt: number
  lastSession: string
}
/** What a session showed, waiting to be read: a message, a stop, a refused tool call. */
export type Item = { kind: 'prompt' | 'stop' | 'refused'; text: string; before?: string; at: number }
export type Batch = {
  project: string
  at: number
  ended: boolean
  items: Item[]
  done: number
  tries: number
  claim: string
  claimAt: number
}
/** One session's count, for the trend. */
export type Sitting = { sessionId: string; at: number; prompts: number; corrections: number; stops: number }
export type Command = { command: string; runs: number; sessions: number; seenAt: number; lastSession: string }
export type View = {
  rules: Rule[]
  project: string
  commands: string[]
  sessions: number
  prompts: number
  corrections: number
  trend: { first: number; lately: number } | null
  spent: number
  learnedAt: number
  isBusy: boolean
  note: string
  isWiping: boolean
}

declare module 'claude-code' {
  interface PluginState {
    tailor: {
      mode: Shaped<Mode>
      view: Shaped<View>
    }
  }
}
