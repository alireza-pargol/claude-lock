import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, SessionCompacted } from 'claude-code'

import type { Limit, Live, Mode, Session, Totals } from '../types'
import {
  avoided,
  boundary,
  contextOf,
  engineTrigger,
  idleMin,
  isLive,
  isMode,
  pick,
  QUIET,
  type Profile,
  projected,
  weigh,
} from './policy'
import { deferredTokens, type Habits, isHabit, mayDefer, ON_DEMAND } from './tools'

const PANE = 'tokenban'
const TITLE = 'Token saver'

const KEEP = [
  'Write the summary so work continues with no loss of quality. Keep verbatim:',
  "the user's goals, constraints, corrections and decisions, with reasons;",
  'exact file paths, commands, identifiers, versions, numbers and error texts still in play;',
  'what is done and verified, what is not, and the next step;',
  'approaches that failed and why. Drop raw tool output that can be read again.',
].join(' ')

const NO_TOTALS: Totals = { requests: 0, contextSum: 0, spent: 0, saved: 0, compactions: 0, sessions: 0 }
const NO_LIVE: Live = { context: 0, trigger: 0, limits: [], expiresAt: 0, ttl: '' }
const mode = atom({ plugin: 'tokenban', key: 'mode' } as const, 'auto', { shape: '1' })
const baseline = atom({ plugin: 'tokenban', key: 'baseline' } as const, 0, { shape: '1' })
const live = atom({ plugin: 'tokenban', key: 'live' } as const, NO_LIVE, { shape: '2' })
const session = atom(
  { plugin: 'tokenban', key: 'session' } as const,
  { deferred: 0, isFresh: false, offset: 0, isBusy: false, lastAt: 0, used: [] },
  { shape: '1' },
)
const totals = atom({ plugin: 'tokenban', key: 'totals' } as const, NO_TOTALS, { shape: '1' })

/** Several sessions share the store, so a write lands only on what it read. */
async function change<T>($: EngineInterface, key: string, initial: T, fn: (now: T) => T): Promise<T> {
  for (let tries = 0; tries < 5; tries++) {
    const held = await $.store.get(key, { isVersioned: true })
    const next = fn((held.value as T | undefined) ?? initial)
    const { isSet } = await $.store.set(key, next, { ifVersion: held.version })
    if (isSet) return next
  }
  return ((await $.store.get(key)) as T | undefined) ?? initial
}

async function stored<T>($: EngineInterface, key: string, initial: T): Promise<T> {
  return ((await $.store.get(key)) as T | undefined) ?? initial
}

const NAMES: Record<Mode, string> = {
  auto: 'Auto',
  quality: 'Quality',
  balanced: 'Balanced',
  saver: 'Saver',
  off: 'Off',
}
const kilo = (tokens: number) => `${Math.round(tokens / 1000)}k`
const level = (percent: number) => (percent >= 85 ? 'error' : percent >= 60 ? 'warning' : 'success')
const share = (t: Totals) => (t.spent + t.saved > 0 ? Math.round((100 * t.saved) / (t.spent + t.saved)) : 0)

function left(ms: number): string {
  const minutes = Math.max(0, Math.round(ms / 60_000))
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  return hours < 24 ? `${hours} h` : `${Math.floor(hours / 24)} d ${hours % 24} h`
}

// claude-lock's state folder, from the plugin's `stateDir` option: it writes
// tokens.json (mode, baseline) and reads tokens-live.json. Empty when the mod
// was installed without claude-lock; then the store alone holds the mode.
let dir = ''
let pending = { requests: 0, contextSum: 0, spent: 0, saved: 0 }
let ours = false
let idle: { cancel: () => void } | undefined
let measured = { size: -1, trigger: 0 }

type Shared = { mode?: unknown; baseline?: unknown }

async function readShared($: EngineInterface): Promise<Shared> {
  if (!dir) return {}
  try {
    const value = JSON.parse(await $.fs.read(`${dir}/tokens.json`))
    return value && typeof value === 'object' ? (value as Shared) : {}
  } catch {
    return {}
  }
}

/** Takes up a mode or baseline claude-lock changed since the last look. */
async function sync($: EngineInterface): Promise<void> {
  const shared = await readShared($)
  if (isMode(shared.mode) && shared.mode !== (await read($, mode))) {
    const next = shared.mode
    await $.store.set('mode', next)
    await update($, mode, () => next)
  }
  const base = typeof shared.baseline === 'number' && shared.baseline > 0 ? Math.round(shared.baseline) : 0
  if (base !== (await read($, baseline))) await update($, baseline, () => base)
}

async function publish($: EngineInterface): Promise<void> {
  if (!dir) return
  const [now, seen, all] = [await read($, mode), await read($, live), await read($, totals)]
  const at = await $.clock.now()
  const body = {
    updatedAt: at,
    mode: now,
    profile: pick(now, seen.limits, at),
    context: seen.context,
    trigger: seen.trigger,
    limits: seen.limits,
    totals: all,
    savedPercent: share(all),
  }
  try {
    await $.fs.write(`${dir}/tokens-live.json`, `${JSON.stringify(body, null, 2)}\n`)
  } catch (error) {
    $.ui.log(`tokens-live.json not written: ${String(error)}`, { to: 'debug' })
  }
}

let names: Promise<Set<string>> | undefined

/** The tools of this session, read once: whether ToolSearch and Bash exist. */
function toolNames($: EngineInterface): Promise<Set<string>> {
  names ??= $.tool.list().then(
    all => new Set(all.map(t => t.name)),
    () => new Set<string>(),
  )
  return names
}

async function profile($: EngineInterface): Promise<Profile | null> {
  return pick(await read($, mode), (await read($, live)).limits, await $.clock.now())
}

/**
 * Where the engine compacts by itself in this session: the compaction window
 * (the model's, or a smaller `autoCompactWindow`) less the buffer it keeps,
 * read from the /context breakdown once per window size.
 */
async function triggerFor($: EngineInterface, size: number): Promise<number> {
  if (size === measured.size) return measured.trigger
  let trigger = engineTrigger(size)
  try {
    const parts = (await $.session.usage({ breakdown: 'summary' })).context.breakdown
    if (parts && parts.rawMaxTokens > 0) {
      const buffer = parts.categories.find(c => c.id === 'autocompact_buffer')?.tokens ?? 0
      trigger = engineTrigger(parts.rawMaxTokens, buffer)
    }
  } catch (error) {
    $.ui.log(`context breakdown not read: ${String(error)}`, { to: 'debug' })
  }
  measured = { size, trigger }
  return trigger
}

async function record($: EngineInterface, done: SessionCompacted, isOurs: boolean): Promise<void> {
  const before = done.tokensBefore ?? 0
  const freed = Math.max(0, before - (done.tokensAfter ?? before))
  const cost = done.usage ? weigh(done.usage) : 0
  const add = { spent: cost, saved: 0 }
  if (freed > 0) {
    const seen = await update($, live, l => ({ ...l, context: done.tokensAfter ?? 0 }))
    // Only what the mod brought forward is credited, less what it cost.
    if (isOurs || before < seen.trigger - 20_000) {
      await update($, session, s => ({ ...s, offset: s.offset + freed }))
      add.saved = -cost
    }
  }
  const all = await change($, 'totals', NO_TOTALS, t => ({
    ...t,
    compactions: t.compactions + 1,
    spent: t.spent + add.spent,
    saved: t.saved + add.saved,
  }))
  await update($, totals, () => all)
  await publish($)
}

async function compact($: EngineInterface): Promise<boolean> {
  if ((await read($, session)).isBusy) return false
  await update($, session, s => ({ ...s, isBusy: true }))
  try {
    // The mod's own compact hook does not hear the mod's own call.
    const done = await $.session.compact({ instructions: KEEP })
    if (done.skip !== undefined) return false
    await record($, done, true)
    return true
  } catch (error) {
    $.ui.log(`direct compaction did not run: ${String(error)}`, { to: 'debug' })
    if (!/headless|SDK/.test(String(error))) return false
  } finally {
    await update($, session, s => ({ ...s, isBusy: false }))
  }
  // Sessions hosted through the SDK (the desktop app, VS Code) compact only
  // through the `/compact` command; the compact hook below hears that one.
  try {
    ours = true
    await $.command.run({ command: 'compact', args: KEEP })
    return true
  } catch (error) {
    ours = false
    $.ui.log(`/compact was not taken: ${String(error)}`, { to: 'debug' })
    return false
  }
}

// Two quiet moments to compact in. A long conversation, a few minutes after an
// answer: the task is done and nobody waits. A medium one, just before its
// cache expires: a cold cache makes the next message pay for all of it again.
async function arm($: EngineInterface): Promise<void> {
  idle?.cancel()
  idle = undefined
  const { context, expiresAt, ttl, trigger } = await read($, live)
  const chosen = await profile($)
  const least = idleMin(trigger)
  if (chosen === null || context < least) return
  const isLong = context >= boundary(chosen, trigger)
  if (!isLong && ttl !== '1h') return
  const wait = isLong ? QUIET : expiresAt - (await $.clock.now()) - 5 * 60_000
  if (wait <= 0) return
  idle = $.clock.after(wait, async () => {
    await sync($)
    const seen = await $.session.usage()
    const isSpent = seen.rateLimits.some(l => l.percentUsed >= 97)
    // A computer that slept wakes to a cold cache: too late to save anything.
    if (!seen.promptCache?.isWarm || isSpent || (await profile($)) === null) return
    if ((seen.context.tokens ?? 0) >= least) await compact($)
  })
}

async function setMode($: EngineInterface, next: Mode): Promise<void> {
  await $.store.set('mode', next)
  await update($, mode, () => next)
  if (dir) {
    const shared = await readShared($)
    try {
      await $.fs.write(`${dir}/tokens.json`, `${JSON.stringify({ ...shared, mode: next }, null, 2)}\n`)
    } catch (error) {
      $.ui.log(`tokens.json not written: ${String(error)}`, { to: 'debug' })
    }
  }
  await publish($)
  await arm($)
}

export const register: Register = (on, options) => {
  dir = String(options?.stateDir ?? '').trim().replace(/[\\/]+$/, '')
  let habits: Promise<Habits> | undefined
  const moved = new Set<string>()
  let used = new Set<string>()

  on('session.start', async ($, e, next) => {
    const kept = await stored<Mode>($, 'mode', 'auto')
    await update($, mode, () => (isMode(kept) ? kept : 'auto'))
    await sync($)
    const all = { ...NO_TOTALS, ...(await stored($, 'totals', NO_TOTALS)) }
    await update($, totals, () => all)
    const limits = await stored<Limit[]>($, 'limits', [])
    await update($, live, l => (l.limits.length > 0 ? l : { ...l, limits }))
    await $.command.register({ name: 'tokenban', description: 'Open the token saver' })
    return next(e)
  })

  on('command.run', { command: 'tokenban' }, async $ => {
    await $.ui.open({ id: PANE, title: TITLE })
    return { text: 'Token saver opened.' }
  })

  // Lean start: rarely used definitions load on demand, where ToolSearch exists.
  on('tool.describe', async ($, e, next) => {
    const answer = await next(e)
    if (!(e.tool in ON_DEMAND) || e.isDeferred || answer.isDeferred) return answer
    const now = await read($, mode)
    if (now === 'off' || (now === 'quality' && e.tool === 'PowerShell')) return answer
    if (!mayDefer(e.tool, await toolNames($))) return answer
    habits ??= stored<Habits>($, 'habits', { sessions: 0, used: {} })
    if (isHabit(e.tool, await habits)) return answer
    moved.add(e.tool)
    return { ...answer, isDeferred: true }
  })

  on('tool.call', ($, e, next) => {
    if (e.tool in ON_DEMAND) used.add(e.tool)
    return next(e)
  })

  on('session.measure', async ($, e, next) => {
    const limits = e.rateLimits.map(l => ({ kind: l.kind, percentUsed: l.percentUsed, resetsAt: l.resetsAt }))
    const seen: Live = {
      context: e.context.tokens ?? 0,
      trigger: await triggerFor($, e.context.window),
      limits: limits.length > 0 ? limits : (await read($, live)).limits,
      expiresAt: e.promptCache?.expiresAt ?? 0,
      ttl: e.promptCache?.ttl ?? '',
    }
    await update($, live, () => seen)
    if (limits.length > 0) await $.store.set('limits', limits)
    await sync($)
    await arm($)
    return next(e)
  })

  on('prompt.submit', async ($, e, next) => {
    idle?.cancel()
    idle = undefined
    await sync($)
    return next(e)
  })

  on('session.compact', async ($, e, next) => {
    if (e.agentId !== undefined || (await read($, mode)) === 'off') return next(e)
    const isOurs = ours || e.trigger === 'plugin'
    ours = false
    const instructions = isOurs ? KEEP : [e.instructions, KEEP].filter(Boolean).join('\n\n')
    const done = await next({ ...e, instructions })
    if (done.skip !== undefined || e.trigger === 'precompute') return done
    await record($, done, isOurs)
    return done
  })

  on('turn.step', async function* ($, e, next) {
    // The first request of a new conversation, not of a resumed one, whose tools
    // were already sent.
    const isFirst =
      e.agentId === undefined &&
      e.index === 0 &&
      !(await $.session.messages()).some(message => message.role === 'assistant')
    const result = yield* next(e)
    if (!result.usage) return result
    pending.spent += weigh(result.usage)
    if (e.agentId !== undefined) return result

    const context = contextOf(result.usage)
    const deferred = deferredTokens(moved)
    const at = await $.clock.now()
    const { trigger } = await read($, live)
    const { lastAt } = await read($, session)
    const s = await update($, session, was => {
      const isFresh = was.isFresh || isFirst
      const kept = Math.max(was.deferred, deferred)
      // Past the engine's own trigger it would have compacted by itself.
      const isPast = trigger > 0 && context + was.offset + kept > trigger
      return { ...was, lastAt: at, isFresh, deferred: kept, offset: isPast ? 0 : was.offset }
    })
    pending.requests += 1
    pending.contextSum += context
    pending.saved += avoided(s.offset + (s.isFresh ? s.deferred : 0), lastAt === 0 ? 0 : at - lastAt)
    if (isFirst) {
      await change<Habits>($, 'habits', { sessions: 0, used: {} }, h => ({ ...h, sessions: h.sessions + 1 }))
      await change($, 'totals', NO_TOTALS, t => ({ ...t, sessions: t.sessions + 1 }))
    }
    return result
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId !== undefined) return next(e)
    const add = pending
    pending = { requests: 0, contextSum: 0, spent: 0, saved: 0 }
    const all = await change($, 'totals', NO_TOTALS, t => ({
      ...t,
      requests: t.requests + add.requests,
      contextSum: t.contextSum + add.contextSum,
      spent: t.spent + add.spent,
      saved: t.saved + add.saved,
    }))
    await update($, totals, () => all)
    const known = (await read($, session)).used
    const fresh = [...used].filter(tool => !known.includes(tool))
    used = new Set()
    await update($, session, s => ({ ...s, used: [...s.used, ...fresh] }))
    if (fresh.length > 0) {
      await change<Habits>($, 'habits', { sessions: 0, used: {} }, h => ({
        ...h,
        used: fresh.reduce((sum, tool) => ({ ...sum, [tool]: (sum[tool] ?? 0) + 1 }), h.used),
      }))
    }
    await publish($)
    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    const [now, seen, all, s] = [await read($, mode), await read($, live), await read($, totals), await read($, session)]
    const five = seen.limits.find(l => l.kind === 'five_hour')?.percentUsed
    const week = seen.limits.find(l => l.kind === 'seven_day')?.percentUsed

    return (
      <Box gap="md" alignItems="center">
        <Button key="open" plain label="Tokens" onPress={() => $.ui.open({ id: PANE, title: TITLE })} />
        {five !== undefined && <Text size="footnote" color={level(five)}>{`5h ${Math.round(five)}%`}</Text>}
        {week !== undefined && <Text size="footnote" color={level(week)}>{`week ${Math.round(week)}%`}</Text>}
        {seen.context > 0 && <Text size="footnote" dimColor>{`context ${kilo(seen.context)}`}</Text>}
        {all.requests > 0 && now !== 'off' && <Text size="footnote" dimColor>{`saved ${share(all)}%`}</Text>}
        {s.isBusy && <Text size="footnote" color="warning">compacting…</Text>}
        {now === 'off' && <Text size="footnote" dimColor>off</Text>}
      </Box>
    )
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const [now, seen, all, s, base] = [
      await read($, mode),
      await read($, live),
      await read($, totals),
      await read($, session),
      await read($, baseline),
    ]
    const at = await $.clock.now()
    const chosen = pick(now, seen.limits, at)
    const trigger = seen.trigger || engineTrigger(0)
    const limitAt = chosen ? boundary(chosen, trigger) : trigger
    const isTerminal = e.surface === 'terminal'

    const bar = (percent: number, color: string) => (
      <Box width="100%" height={isTerminal ? 1 : 0.3} backgroundColor={isTerminal ? 'userMessageBackground' : 'promptBorder'}>
        <Box
          width={`${Math.max(1, Math.min(100, Math.round(percent)))}%`}
          height={isTerminal ? 1 : 0.3}
          backgroundColor={color}
        />
      </Box>
    )
    const line = (name: string, value: string, color?: string) => (
      <Box justifyContent="space-between" gap="sm">
        <Text>{name}</Text>
        <Text tabular weight="semibold" color={color}>{value}</Text>
      </Box>
    )
    const limit = (kind: string, name: string) => {
      const l = seen.limits.find(one => one.kind === kind && isLive(one, at))
      if (!l) return null
      const pace = projected(l, at)
      const reset = l.resetsAt ? `resets in ${left(Date.parse(l.resetsAt) - at)}` : ''
      const ahead = pace === null ? '' : ` · ${Math.min(pace, 999)}% at this pace`
      return (
        <Box flexDirection="column" gap="xs">
          {line(name, `${Math.round(l.percentUsed)}%`, level(l.percentUsed))}
          {bar(l.percentUsed, level(l.percentUsed))}
          <Text size="footnote" color={pace !== null && pace > 100 ? 'warning' : undefined} dimColor={pace === null || pace <= 100}>
            {reset + ahead}
          </Text>
        </Box>
      )
    }
    const mean = all.requests > 0 ? all.contextSum / all.requests : 0
    const drop = base > 0 ? Math.round(100 * (1 - mean / base)) : 0

    return (
      <Box flexDirection="column" gap="lg">
        {limit('five_hour', '5-hour limit')}
        {limit('seven_day', 'Weekly limit')}
        {seen.limits.length === 0 && <Text dimColor>Usage shows here after the first answer.</Text>}

        <Box flexDirection="column" gap="xs">
          {line('Context of this conversation', kilo(seen.context))}
          {bar((100 * seen.context) / limitAt, level((100 * seen.context) / limitAt))}
          <Text size="footnote" dimColor>
            {chosen ? `Compacts between tasks from ${kilo(limitAt)}` : 'Token saver is off'}
          </Text>
          <Button
            key="compact"
            label="Compact now"
            onPress={async () => {
              if (!(await compact($))) $.ui.toast('Not possible right now; try again after the answer ends')
            }}
          />
        </Box>

        <Box flexDirection="column" gap="xs">
          {line('Estimated saving', `${share(all)}%`, 'success')}
          {line('Mean context per request', mean > 0 ? kilo(mean) : 'not yet')}
          {base > 0 && line('Before the token saver', kilo(base))}
          {base > 0 && all.requests >= 50 &&
            line('Measured change', `${Math.abs(drop)}% ${drop >= 0 ? 'less' : 'more'}`, drop >= 0 ? 'success' : 'warning')}
          {line('Tools loaded on demand', s.isFresh ? `${kilo(s.deferred)} tokens` : 'from the next conversation')}
          {line('Compactions', String(all.compactions))}
        </Box>

        <Box flexDirection="column" gap="xs">
          <Text>{`Mode: ${NAMES[now]}${now === 'auto' && chosen ? ` (now ${NAMES[chosen]})` : ''}`}</Text>
          <Box gap="xs" flexWrap="wrap">
            {(['auto', 'quality', 'balanced', 'saver', 'off'] as const).map(one => (
              <Button
                key={`mode-${one}`}
                label={NAMES[one]}
                variant={one === now ? 'primary' : 'secondary'}
                onPress={() => setMode($, one)}
              />
            ))}
          </Box>
        </Box>
      </Box>
    )
  })
}
