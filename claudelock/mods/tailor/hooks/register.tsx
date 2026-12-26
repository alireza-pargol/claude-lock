import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, ToolCallResult } from 'claude-code'

import type { Batch, Command, Item, Mode, Rule, Sitting, View } from '../types'
import {
  addItem,
  brief,
  clip,
  countCommand,
  GENERAL,
  inUse,
  parse,
  pending,
  project as projectKey,
  projectName,
  provenCommands,
  prune,
  record,
  remember,
  render,
  SCHEMA,
  sorted,
  strength,
  SYSTEM,
  trend,
  visible,
  worth,
  apply,
  commandKey,
} from './learn'

const PANE = 'tailor'
const TITLE = 'What Claude learned'
const BLOCK = 'learned'
const MINUTE = 60_000
/** Quiet this long after an answer, the session's new messages are read. */
const QUIET = 4 * MINUTE
/** A batch untouched this long belongs to a session that ended without saying so. */
const STALE = 12 * 60 * MINUTE
const CLAIM = 10 * MINUTE
const MODES: readonly Mode[] = ['on', 'frozen', 'off']
const NAMES: Record<Mode, string> = { on: 'Learning', frozen: 'Frozen', off: 'Off' }
const HUMAN = new Set(['composer', 'bridge', 'sdk'])

type Meta = { spent: number; learnedAt: number; resetAt: number }
const NO_META: Meta = { spent: 0, learnedAt: 0, resetAt: 0 }
const NO_VIEW: View = {
  rules: [],
  project: '',
  commands: [],
  sessions: 0,
  prompts: 0,
  corrections: 0,
  trend: null,
  spent: 0,
  learnedAt: 0,
  isBusy: false,
  note: '',
  isWiping: false,
}
const mode = atom({ plugin: 'tailor', key: 'mode' } as const, 'on', { shape: '1' })
const view = atom({ plugin: 'tailor', key: 'view' } as const, NO_VIEW, { shape: '1' })

/** Several sessions share the store, so a write lands only on what it read. */
async function change<T>($: EngineInterface, key: string, initial: T, fn: (now: T) => T): Promise<T> {
  for (let tries = 0; tries < 8; tries++) {
    const held = await $.store.get(key, { isVersioned: true })
    const next = fn((held.value as T | undefined) ?? initial)
    const { isSet } = await $.store.set(key, next, { ifVersion: held.version })
    if (isSet) return next
  }
  throw new Error(`${key} is busy in another session`)
}

async function stored<T>($: EngineInterface, key: string, initial: T): Promise<T> {
  return ((await $.store.get(key)) as T | undefined) ?? initial
}

const isMode = (value: unknown): value is Mode => MODES.includes(value as Mode)
const log = ($: EngineInterface, text: string) => $.ui.log(`tailor: ${text}`, { to: 'debug' })

// Options, read at registration: claude-lock's state folder, the reading model, the block size.
let dir = ''
let model = 'haiku'
let budget = 2400
// This process: whether a reading runs, the end of the last answer, the idle timer.
let isBusy = false
let isHeadless = false
let queue: Promise<unknown> = Promise.resolve()
let lastAnswer = ''
let idle: { cancel: () => void } | undefined
let serial = 0

async function here($: EngineInterface): Promise<string> {
  try {
    return projectKey(await $.session.root())
  } catch {
    return ''
  }
}

async function scrub($: EngineInterface, text: string): Promise<string> {
  try {
    return await $.session.redact(text)
  } catch {
    return text.replace(/\b(sk-[\w-]{12,}|gh[pousr]_\w{20,}|xox[abp]-[\w-]{10,}|AKIA\w{12,})\b/g, '[redacted]')
  }
}

function newId(sessionId: string, now: number): () => string {
  return () => `${sessionId.replace(/[^a-z0-9]/gi, '').slice(0, 3)}${(now % 1e9).toString(36)}${(serial++).toString(36)}`
}

// ---------------------------------------------------------------- claude-lock's files

type Shared = { mode?: unknown; resetAt?: unknown; forget?: unknown }

async function readShared($: EngineInterface): Promise<Shared> {
  if (!dir) return {}
  try {
    const value = JSON.parse(await $.fs.read(`${dir}/learn.json`))
    return value && typeof value === 'object' ? (value as Shared) : {}
  } catch {
    return {}
  }
}

async function wipe($: EngineInterface, at: number): Promise<void> {
  for (const key of ['rules', 'inbox', 'sittings', 'commands']) await $.store.delete(key)
  await $.store.set('meta', { ...NO_META, resetAt: at })
}

/** Takes up what claude-lock asked for since the last look: a mode, a reset, rules to forget. */
async function sync($: EngineInterface): Promise<void> {
  const shared = await readShared($)
  if (isMode(shared.mode) && shared.mode !== (await read($, mode))) {
    const next = shared.mode
    await $.store.set('mode', next)
    await update($, mode, () => next)
  }
  const meta = await stored($, 'meta', NO_META)
  if (typeof shared.resetAt === 'number' && shared.resetAt > (meta.resetAt ?? 0)) await wipe($, shared.resetAt)
  const gone = Array.isArray(shared.forget) ? new Set(shared.forget.map(String)) : new Set<string>()
  if (gone.size > 0) {
    const rules = await stored<Rule[]>($, 'rules', [])
    if (rules.some(r => gone.has(r.id))) await change<Rule[]>($, 'rules', [], now => now.filter(r => !gone.has(r.id)))
  }
}

async function publish($: EngineInterface): Promise<void> {
  if (!dir) return
  const now = await $.clock.now()
  const [rules, sittings, meta, commands] = [
    await stored<Rule[]>($, 'rules', []),
    await stored<Sitting[]>($, 'sittings', []),
    await stored($, 'meta', NO_META),
    await stored<Record<string, Command[]>>($, 'commands', {}),
  ]
  const body = {
    updatedAt: now,
    mode: await read($, mode),
    rules: sorted(rules, now).map(r => ({
      id: r.id,
      text: r.text,
      scope: r.scope === GENERAL ? GENERAL : projectName(r.scope),
      project: r.scope === GENERAL ? '' : r.scope,
      strength: strength(r, now),
      pinned: r.pinned,
      inUse: inUse(r, now),
    })),
    commands: Object.fromEntries(
      Object.entries(commands)
        .map(([key, list]) => [projectName(key), provenCommands(list, now)] as const)
        .filter(([, list]) => list.length > 0),
    ),
    sessions: sittings.length,
    prompts: sittings.reduce((n, s) => n + s.prompts, 0),
    corrections: sittings.reduce((n, s) => n + s.corrections, 0),
    trend: trend(sittings),
    spent: meta.spent,
    learnedAt: meta.learnedAt,
  }
  try {
    await $.fs.write(`${dir}/learn-live.json`, `${JSON.stringify(body, null, 2)}\n`)
  } catch (error) {
    log($, `learn-live.json not written: ${String(error)}`)
  }
}

/** Redraws the pane from the store, for the folder this session works in. */
async function refresh($: EngineInterface, note?: string): Promise<void> {
  const now = await $.clock.now()
  const where = await here($)
  const [rules, sittings, meta, commands] = [
    await stored<Rule[]>($, 'rules', []),
    await stored<Sitting[]>($, 'sittings', []),
    await stored($, 'meta', NO_META),
    await stored<Record<string, Command[]>>($, 'commands', {}),
  ]
  await update($, view, v => ({
    ...v,
    rules: sorted(visible(rules, where), now),
    project: where,
    commands: provenCommands(commands[where], now),
    sessions: sittings.length,
    prompts: sittings.reduce((n, s) => n + s.prompts, 0),
    corrections: sittings.reduce((n, s) => n + s.corrections, 0),
    trend: trend(sittings),
    spent: meta.spent,
    learnedAt: meta.learnedAt,
    isBusy,
    note: note ?? v.note,
  }))
}

// ---------------------------------------------------------------- observing

async function observe($: EngineInterface, item: Omit<Item, 'at'>): Promise<void> {
  if ((await read($, mode)) !== 'on') return
  const [sessionId, where, now] = [await $.session.id(), await here($), await $.clock.now()]
  await change<Record<string, Batch>>($, 'inbox', {}, inbox => addItem(inbox, sessionId, where, { ...item, at: now }, now))
}

function arm($: EngineInterface): void {
  idle?.cancel()
  idle = $.clock.after(QUIET, async () => {
    idle = undefined
    try {
      await learn($, await $.session.id(), false, false)
    } catch (error) {
      log($, `reading the session failed: ${String(error)}`)
    }
  })
}

// ---------------------------------------------------------------- learning

/**
 * Reads what a session showed since the last reading and turns it into rule
 * changes. `isLast`: the session is over, so whatever it left is read.
 * `force`: the user asked, so even one message is read. Returns what changed.
 */
function learn($: EngineInterface, sessionId: string, isLast: boolean, force: boolean): Promise<string> {
  // One reading at a time in this process; a second waits its turn.
  const run = queue.then(() => readSession($, sessionId, isLast, force))
  queue = run.catch(() => undefined)
  return run
}

async function readSession($: EngineInterface, sessionId: string, isLast: boolean, force: boolean): Promise<string> {
  isBusy = true
  await refresh($)
  try {
    await sync($)
    if ((await read($, mode)) !== 'on') return 'Learning is paused'
    const me = await $.session.id()
    const now = await $.clock.now()
    let batch: Batch | undefined
    await change<Record<string, Batch>>($, 'inbox', {}, inbox => {
      const b = inbox[sessionId]
      batch = undefined
      if (!b || (b.claim && b.claim !== me && now - b.claimAt < CLAIM)) return inbox
      batch = b
      return { ...inbox, [sessionId]: { ...b, claim: me, claimAt: now } }
    })
    const held = batch as Batch | undefined
    if (!held) return 'Nothing new to learn from'
    const items = pending(held)
    const release = (fn: (b: Batch) => Batch | null) =>
      change<Record<string, Batch>>($, 'inbox', {}, inbox => {
        const b = inbox[sessionId]
        if (!b) return inbox
        const out = { ...inbox }
        const next = fn({ ...b, claim: '', claimAt: 0 })
        if (next) out[sessionId] = next
        else delete out[sessionId]
        return out
      })
    const upTo = held.items.length
    const done = (b: Batch) => {
      const left = { ...b, done: Math.min(upTo, b.items.length), tries: 0 }
      return left.ended && left.done >= left.items.length ? null : left
    }
    if (!items.some(i => i.kind === 'prompt')) {
      await release(done)
      return 'Nothing new to learn from'
    }
    if (!force && !worth(items, isLast)) {
      await release(b => b)
      return 'Not enough yet'
    }

    const rules = await stored<Rule[]>($, 'rules', [])
    const name = projectName(held.project)
    const answer = await $.model.complete({
      model,
      system: SYSTEM,
      prompt: brief(rules, items, held.project, name, now),
      maxTokens: 2000,
      effort: 'low',
      schema: SCHEMA,
      timeoutMs: 120_000,
    })
    const cost = answer.usage
      ? (answer.usage.input_tokens ?? 0) +
        (answer.usage.output_tokens ?? 0) +
        (answer.usage.cache_creation_input_tokens ?? 0) +
        (answer.usage.cache_read_input_tokens ?? 0)
      : 0
    await change($, 'meta', NO_META, m => ({ ...NO_META, ...m, spent: (m.spent ?? 0) + cost }))
    const reply = answer.isAnswered ? parse(answer.text) : null
    if (!reply) {
      log($, `no usable answer: ${answer.isAnswered ? 'not JSON' : answer.reason}`)
      // Three failures in a row and the batch is let go, so one bad session cannot cost forever.
      await release(b => (b.tries + 1 >= 3 ? done(b) : { ...b, tries: b.tries + 1 }))
      return 'The model gave no usable answer; it is tried again later'
    }

    let summary = { added: 0, confirmed: 0, weakened: 0, rewritten: 0, refused: 0 }
    const at = await $.clock.now()
    await change<Rule[]>($, 'rules', [], now => {
      const out = apply(now, reply.ops, { project: held.project, sessionId, now: at, newId: newId(sessionId, at) })
      summary = out.change
      return prune(out.rules, at)
    })
    await release(done)
    const add = {
      prompts: items.filter(i => i.kind === 'prompt').length,
      corrections: reply.corrections,
      stops: items.filter(i => i.kind === 'stop').length,
    }
    await change<Sitting[]>($, 'sittings', [], s => record(s, sessionId, held.items[0]?.at ?? at, add))
    await change($, 'meta', NO_META, m => ({ ...NO_META, ...m, learnedAt: at }))
    if (summary.refused > 0) log($, `${summary.refused} proposed rule(s) refused by the safety check`)
    const parts = [
      summary.added && `${summary.added} new`,
      summary.confirmed && `${summary.confirmed} confirmed`,
      summary.rewritten && `${summary.rewritten} refined`,
      summary.weakened && `${summary.weakened} weakened`,
    ].filter(Boolean)
    return parts.length ? `Learned: ${parts.join(', ')}` : 'Read the session: nothing lasting to learn'
  } finally {
    isBusy = false
    await refresh($)
    await publish($)
  }
}

/** Sessions that ended (or went silent) with messages nobody read yet: read up to three. */
async function leftovers($: EngineInterface): Promise<void> {
  if ((await read($, mode)) !== 'on') return
  const [me, now] = [await $.session.id(), await $.clock.now()]
  const inbox = await stored<Record<string, Batch>>($, 'inbox', {})
  const old = Object.entries(inbox)
    .filter(([id, b]) => id !== me && (b.ended || now - b.at > STALE))
    .sort((a, b) => a[1].at - b[1].at)
  const empty = old.filter(([, b]) => !pending(b).some(i => i.kind === 'prompt')).map(([id]) => id)
  if (empty.length > 0) {
    await change<Record<string, Batch>>($, 'inbox', {}, all => {
      const out = { ...all }
      for (const id of empty) if (out[id] && (out[id].ended || now - out[id].at > STALE)) delete out[id]
      return out
    })
  }
  let n = 0
  for (const [id, b] of old) {
    if (n >= 3 || empty.includes(id)) continue
    if (b.claim && now - b.claimAt < CLAIM) continue
    n += 1
    try {
      const said = await learn($, id, true, false)
      log($, `an earlier session: ${said}`)
    } catch (error) {
      log($, `an earlier session was not read: ${String(error)}`)
    }
  }
}

async function setMode($: EngineInterface, next: Mode): Promise<void> {
  await $.store.set('mode', next)
  await update($, mode, () => next)
  if (next !== 'on') {
    idle?.cancel()
    idle = undefined
  }
  if (dir) {
    const shared = await readShared($)
    try {
      await $.fs.write(`${dir}/learn.json`, `${JSON.stringify({ ...shared, mode: next }, null, 2)}\n`)
    } catch (error) {
      log($, `learn.json not written: ${String(error)}`)
    }
  }
  await publish($)
}

async function forgetRule($: EngineInterface, id: string): Promise<void> {
  await change<Rule[]>($, 'rules', [], rules => rules.filter(r => r.id !== id))
  await refresh($)
  await publish($)
}

async function pin($: EngineInterface, id: string): Promise<void> {
  const now = await $.clock.now()
  await change<Rule[]>($, 'rules', [], rules =>
    rules.map(r => (r.id === id ? { ...r, pinned: !r.pinned, weight: Math.max(r.weight, strength(r, now), 1), seenAt: now } : r)),
  )
  await refresh($)
  await publish($)
}

async function teach($: EngineInterface, text: string, isHere: boolean): Promise<string> {
  const [sessionId, where, now] = [await $.session.id(), await here($), await $.clock.now()]
  const scope = isHere && where ? where : GENERAL
  let said = ''
  await change<Rule[]>($, 'rules', [], rules => {
    const out = remember(rules, text, scope, { project: where, sessionId, now, newId: newId(sessionId, now) })
    if (typeof out === 'string') {
      said = out
      return rules
    }
    said = ''
    return out
  })
  await refresh($)
  await publish($)
  return said || `Remembered${scope === GENERAL ? '' : ` for ${projectName(scope)}`}; new conversations start with it`
}

function listing(v: View, now: number): string {
  if (v.rules.length === 0) return 'Nothing learned yet.'
  return v.rules
    .map((r, i) => {
      const tag = r.pinned ? 'set by you' : inUse(r, now) ? `strength ${strength(r, now)}` : 'waiting for a second sighting'
      return `${i + 1}. ${r.text}  (${r.scope === GENERAL ? 'general' : projectName(r.scope)}, ${tag})`
    })
    .join('\n')
}

const HELP = [
  '/tailor                 open the panel',
  '/tailor list            what was learned, numbered',
  '/tailor remember <text> a rule for every project',
  '/tailor here <text>     a rule for this project only',
  '/tailor forget <n>      drop rule n of the list',
  '/tailor learn           read this session now',
  '/tailor on|frozen|off   learn · keep using but stop learning · stop both',
].join('\n')

/** A tool call of the main conversation: a refusal at the permission prompt, or a command that worked. */
async function notice($: EngineInterface, e: { tool: string; agentId?: string }, answer: ToolCallResult): Promise<void> {
  if (e.agentId !== undefined || (await read($, mode)) !== 'on') return
  const input = e as unknown as { command?: unknown; file_path?: unknown }
  // A call the person turned down at the permission prompt, with what they said.
  const said = 'deny' in answer ? String(answer.deny) : answer.isError ? JSON.stringify(answer.result ?? '').slice(0, 2000) : ''
  if (/\buser\b[^.]{0,60}\b(doesn't|does not|didn't|did not|rejected|declined|denied|refused)\b/i.test(said)) {
    const what = typeof input.command === 'string' ? input.command : typeof input.file_path === 'string' ? input.file_path : ''
    const why = said.match(/(?:user said|feedback|reason)[:\s]+([\s\S]{1,300})/i)?.[1]?.trim()
    const text = clip(await scrub($, `${e.tool}${what ? ` ${what}` : ''}${why ? ` — the user said: ${why}` : ''}`), 300, 100)
    await observe($, { kind: 'refused', text }).catch(() => undefined)
    return
  }
  if ((e.tool === 'Bash' || e.tool === 'PowerShell') && !('deny' in answer) && !answer.isError && typeof input.command === 'string') {
    const key = commandKey(input.command)
    if (key) {
      const [sessionId, where, now] = [await $.session.id(), await here($), await $.clock.now()]
      if (where) await change<Record<string, Command[]>>($, 'commands', {}, all => countCommand(all, where, key, sessionId, now)).catch(() => undefined)
    }
  }
}

// ---------------------------------------------------------------- hooks

export const register: Register = (on, options) => {
  dir = String(options?.stateDir ?? '').trim().replace(/[\\/]+$/, '')
  model = String(options?.model ?? '').trim() || 'haiku'
  const size = Number(options?.budget)
  budget = Number.isFinite(size) && size >= 400 ? Math.min(Math.round(size), 12_000) : 2400

  on('session.start', async ($, e, next) => {
    const kept = await stored<Mode>($, 'mode', 'on')
    await update($, mode, () => (isMode(kept) ? kept : 'on'))
    await sync($)
    await $.command.register({ name: 'tailor', description: 'What Claude learned about how you work' })
    await refresh($)
    // Not in the way of the first prompt: earlier sessions are read a little later.
    // A `claude -p` run may be over by then, so there they are read at once and
    // the exit waits for it (30 seconds at most).
    isHeadless = !e.isInteractive
    if (isHeadless) $.session.waitUntil(leftovers($).catch(error => log($, String(error))), { label: 'tailor' })
    else $.clock.after(20_000, () => leftovers($).catch(error => log($, String(error))))
    return next(e)
  })

  // Every conversation opens with what was learned, once: steady for the prompt
  // cache, and read again after a compaction or /clear.
  on('prompt.context', async ($, e, next) => {
    const answer = await next(e)
    if ((await read($, mode)) === 'off') return answer
    await sync($)
    const [now, where] = [await $.clock.now(), await here($)]
    const rules = await stored<Rule[]>($, 'rules', [])
    const commands = await stored<Record<string, Command[]>>($, 'commands', {})
    const text = render(rules, provenCommands(commands[where], now), where, projectName(where), now, budget)
    const blocks = answer.blocks.filter(b => b.name !== BLOCK)
    return text ? { ...answer, blocks: [...blocks, { name: BLOCK, text }] } : answer
  })

  // Only what the person typed (at the terminal, through Remote Control, in the
  // desktop app or an SDK host) is learned from; not notifications, schedules,
  // other sessions or plugins.
  on('prompt.submit', async ($, e, next) => {
    idle?.cancel()
    idle = undefined
    const answer = await next(e)
    if ('drop' in answer || e.command || e.isMeta || !HUMAN.has(e.origin.kind)) return answer
    try {
      const text = clip(await scrub($, e.text))
      const before = lastAnswer ? await scrub($, lastAnswer) : undefined
      if (text) await observe($, { kind: 'prompt', text, before })
    } catch (error) {
      log($, `message not kept: ${String(error)}`)
    }
    return answer
   }).catch(($, e, next) => next(e)) // an observer: if it fails, the prompt goes on as typed

  on('session.stop', async ($, e, next) => {
    const isPerson = (e.source ?? 'user') === 'user'
    const answer = await next(e)
    if (isPerson && e.isTurnRunning) await observe($, { kind: 'stop', text: '' }).catch(() => undefined)
    return answer
  })

  on('tool.call', async ($, e, next) => {
    const answer = await next(e)
    try {
      await notice($, e, answer)
    } catch (error) {
      log($, `tool call not noted: ${String(error)}`)
    }
    return answer
   }).catch(($, e, next) => next(e)) // an observer: if it fails, the call goes on untouched

  on('turn.complete', async ($, e, next) => {
    const answer = await next(e)
    if (e.agentId !== undefined) return answer
    const text = String(answer.text ?? e.answer ?? '').trim()
    lastAnswer = text.length > 300 ? `…${text.slice(-300)}` : text
    if ((await read($, mode)) !== 'on') return answer
    arm($)
    if (isHeadless) {
      const work = learn($, await $.session.id(), false, false).catch(error => log($, String(error)))
      $.session.waitUntil(work, { label: 'tailor' })
    }
    return answer
  })

  on('session.end', async ($, e, next) => {
    idle?.cancel()
    idle = undefined
    lastAnswer = ''
    try {
      const id = e.sessionId
      await change<Record<string, Batch>>($, 'inbox', {}, inbox =>
        inbox[id] ? { ...inbox, [id]: { ...inbox[id], ended: true } } : inbox,
      )
    } catch (error) {
      log($, `end not noted: ${String(error)}`)
    }
    return next(e)
  })

  on('command.run', { command: 'tailor' }, async ($, e) => {
    const [verb = '', ...rest] = e.args.trim().split(/\s+/)
    const text = rest.join(' ')
    const now = await $.clock.now()
    switch (verb.toLowerCase()) {
      case '':
      case 'open':
        await $.ui.open({ id: PANE, title: TITLE })
        return { text: 'Opened what Claude learned.' }
      case 'list':
        await refresh($)
        return { text: listing(await read($, view), now) }
      case 'remember':
        return { text: await teach($, text, false) }
      case 'here':
        return { text: await teach($, text, true) }
      case 'forget': {
        await refresh($)
        const v = await read($, view)
        const n = Number(text)
        const r = Number.isInteger(n) ? v.rules[n - 1] : undefined
        if (!r) return { text: `No rule ${text || ''} — /tailor list shows the numbers` }
        await forgetRule($, r.id)
        return { text: `Forgot: ${r.text}` }
      }
      case 'learn':
        return { text: await learn($, await $.session.id(), true, true) }
      case 'on':
      case 'frozen':
      case 'off':
        await setMode($, verb.toLowerCase() as Mode)
        return { text: `tailor: ${NAMES[verb.toLowerCase() as Mode]}` }
      default:
        return { text: HELP }
    }
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const [now, v, m] = [await $.clock.now(), await read($, view), await read($, mode)]
    const live = v.rules.filter(r => inUse(r, now))
    const waiting = v.rules.length - live.length
    const general = live.filter(r => r.scope === GENERAL)
    const local = live.filter(r => r.scope !== GENERAL)

    const line = (name: string, value: string, color?: string) => (
      <Box justifyContent="space-between" gap="sm">
        <Text>{name}</Text>
        <Text tabular weight="semibold" color={color}>{value}</Text>
      </Box>
    )
    const row = (r: Rule) => (
      <Box flexDirection="column" gap="xs">
        <Text>{r.text}</Text>
        <Box justifyContent="space-between" alignItems="center" gap="sm">
          <Text size="footnote" dimColor>{r.pinned ? 'set by you' : `strength ${strength(r, now)}`}</Text>
          <Box gap="xs">
            <Button key={`pin-${r.id}`} plain label={r.pinned ? 'Unpin' : 'Pin'} onPress={() => pin($, r.id)} />
            <Button key={`forget-${r.id}`} plain label="Forget" onPress={() => forgetRule($, r.id)} />
          </Box>
        </Box>
      </Box>
    )
    const group = (title: string, list: Rule[]) =>
      list.length > 0 && (
        <Box flexDirection="column" gap="sm">
          <Text weight="semibold">{title}</Text>
          {list.map(row)}
        </Box>
      )
    const t = v.trend

    return (
      <Box flexDirection="column" gap="lg">
        <Box flexDirection="column" gap="xs">
          {line('Rules in use', String(live.length))}
          {waiting > 0 && line('Waiting for a second sighting', String(waiting))}
          {line('Sessions learned from', String(v.sessions))}
          {t && line('Corrections per 10 messages', `${t.first} → ${t.lately}`, t.lately <= t.first ? 'success' : 'warning')}
          {!t && <Text size="footnote" dimColor>The trend shows after 8 sessions of two messages or more.</Text>}
          {v.spent > 0 && <Text size="footnote" dimColor>{`Reading sessions has used ${Math.round(v.spent / 1000)}k tokens so far.`}</Text>}
        </Box>

        {live.length === 0 && (
          <Text dimColor>
            Nothing in use yet. Corrections, stops and what you ask to remember turn into rules here; a rule
            seen once waits for a second session, one you ask for counts at once.
          </Text>
        )}
        {group('How you work', general)}
        {group(`In ${projectName(v.project) || 'this project'}`, local)}
        {v.commands.length > 0 && (
          <Box flexDirection="column" gap="xs">
            <Text weight="semibold">Commands that worked here</Text>
            <Box mono flexDirection="column">
              {v.commands.map(c => (
                <Text>{c}</Text>
              ))}
            </Box>
          </Box>
        )}

        <Box flexDirection="column" gap="xs">
          <Text>{`Mode: ${NAMES[m]}`}</Text>
          <Box gap="xs" flexWrap="wrap">
            {MODES.map(one => (
              <Button
                key={`mode-${one}`}
                label={NAMES[one]}
                variant={one === m ? 'primary' : 'secondary'}
                onPress={() => setMode($, one)}
              />
            ))}
          </Box>
          <Box gap="xs" flexWrap="wrap">
            <Button
              key="learn"
              label={v.isBusy ? 'Reading…' : 'Learn from this session now'}
              onPress={async () => {
                const said = await learn($, await $.session.id(), true, true)
                await update($, view, x => ({ ...x, note: said }))
              }}
            />
            <Button
              key="wipe"
              label={v.isWiping ? 'Press again to forget everything' : 'Forget everything'}
              variant={v.isWiping ? 'primary' : 'secondary'}
              onPress={async () => {
                if (!(await read($, view)).isWiping) {
                  await update($, view, x => ({ ...x, isWiping: true }))
                  $.clock.after(5000, () => update($, view, x => ({ ...x, isWiping: false })))
                  return
                }
                await wipe($, await $.clock.now())
                await update($, view, x => ({ ...x, isWiping: false }))
                await refresh($, 'Everything learned was forgotten')
                await publish($)
              }}
            />
          </Box>
          {v.note && <Text size="footnote" dimColor>{v.note}</Text>}
          <Text size="footnote" dimColor>
            {m === 'frozen'
              ? 'Frozen: conversations still open with these rules; nothing new is learned.'
              : m === 'off'
                ? 'Off: nothing is learned and conversations open without these rules.'
                : 'Learns only from what you type, stop or turn down; never from files or tool output.'}
          </Text>
        </Box>
      </Box>
    )
  })
}
