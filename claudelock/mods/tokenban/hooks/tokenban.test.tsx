import { describe, expect, mock, test } from 'claude-code/testing'

import { avoided, boundary, engineTrigger, idleMin, pick, projected, weigh } from './policy'
import { deferredTokens, mayDefer } from './tools'

const NOW = Date.parse('2026-12-21T12:00:00Z')
const MINUTE = 60_000
// Absolute on the system the tests run on: elsewhere 'C:/…' counts as a relative path.
const STATE = import.meta.url.match(/^file:\/\/\/[a-z]:/i) ? 'C:/state/claude-lock' : '/state/claude-lock'
const iso = (hours: number) => new Date(NOW + hours * 3_600_000).toISOString()
const five = (percentUsed: number, hours = 2) => ({ kind: 'five_hour', percentUsed, resetsAt: iso(hours) })
const week = (percentUsed: number, hours = 84) => ({ kind: 'seven_day', percentUsed, resetsAt: iso(hours) })
const usage = (read: number, write = 1000, output = 100) => ({
  input_tokens: 0,
  output_tokens: output,
  cache_read_input_tokens: read,
  cache_creation_input_tokens: write,
  model: 'claude-opus-5-5',
})
const tools = (...names: string[]) => names.map(name => ({ name, description: name, mcp: false }))

describe('policy', () => {
  test('pace is read from the part of the window that passed', () => {
    expect(projected(week(30), NOW)).toBe(60)
    expect(projected(week(5, 167), NOW)).toBe(null)
  })
  test('auto tightens when a limit is close and relaxes when there is room', () => {
    expect(pick('auto', [five(80), week(10)], NOW)).toBe('saver')
    expect(pick('auto', [five(20), week(60)], NOW)).toBe('saver')
    expect(pick('auto', [five(20), week(20)], NOW)).toBe('quality')
    expect(pick('auto', [five(20), week(35)], NOW)).toBe('balanced')
    expect(pick('auto', [], NOW)).toBe('balanced')
    expect(pick('auto', [five(99, -1), week(35)], NOW)).toBe('balanced')
    expect(pick('off', [five(99)], NOW)).toBe(null)
  })
  test('boundaries follow the window the engine compacts at', () => {
    expect(engineTrigger(1_000_000)).toBe(967_000)
    expect(engineTrigger(283_000, 33_000)).toBe(250_000)
    expect(engineTrigger(200_000)).toBe(167_000)
    expect(boundary('quality', 967_000)).toBe(220_000)
    expect(boundary('balanced', 167_000)).toBe(108_550)
    expect(boundary('saver', 167_000)).toBe(91_850)
    expect(idleMin(967_000)).toBe(120_000)
    expect(idleMin(167_000)).toBe(83_500)
  })
  test('costs weigh by kind of token', () => {
    expect(weigh(usage(1000, 100, 10))).toBe(350)
    expect(avoided(1000, 60_000)).toBe(100)
    expect(avoided(1000, 2 * 3_600_000)).toBe(2000)
  })
  test('tools wait behind ToolSearch only where it exists, never the only shell', () => {
    const all = new Set(['ToolSearch', 'Bash', 'PowerShell'])
    expect(mayDefer('ReportFindings', all)).toBe(true)
    expect(mayDefer('Read', all)).toBe(false)
    expect(mayDefer('ReportFindings', new Set(['Bash']))).toBe(false)
    expect(mayDefer('PowerShell', new Set(['ToolSearch', 'PowerShell']))).toBe(false)
    expect(mayDefer('PowerShell', all)).toBe(true)
    expect(deferredTokens(['PowerShell', 'Unknown'])).toBe(4160)
  })
})

type Setup = {
  store?: Record<string, unknown>
  window?: number
  breakdown?: { rawMaxTokens: number; buffer: number }
  isCold?: boolean
  names?: string[]
  files?: Record<string, string>
}

async function begin($: any, on: any, context: number, setup: Setup = {}) {
  const window = setup.window ?? 1_000_000
  const files: Record<string, string> = setup.files ?? {}
  const log = { compacted: 0, instructions: '', toasts: 0, files, clock: mock.clock(on, { now: NOW }) }
  mock.store(on, setup.store ?? {})
  on('command.register', () => ({ value: { command: 'tokenban' } }))
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('session.measure', (_: any, e: any) => ({ changed: e.changed }))
  on('prompt.submit', (_: any, e: any) => ({ text: e.text }))
  on('ui.toast', () => ((log.toasts += 1), { value: undefined }))
  on('tool.list', () => ({ value: tools(...(setup.names ?? ['Bash', 'Read', 'ToolSearch', 'PowerShell'])) }))
  // The engine hands paths over in the platform's spelling.
  const key = (path: string) => path.replace(/\\/g, '/')
  on('fs.read', (_: any, e: any) => {
    if (!(key(e.path) in files)) throw new Error(`ENOENT: ${e.path}`)
    return { value: files[key(e.path)] }
  })
  on('fs.write', (_: any, e: any) => ((files[key(e.path)] = e.text), { value: undefined }))
  const breakdown = setup.breakdown && {
    rawMaxTokens: setup.breakdown.rawMaxTokens,
    maxTokens: setup.breakdown.rawMaxTokens,
    totalTokens: context,
    categories: [{ id: 'autocompact_buffer', name: 'buffer', tokens: setup.breakdown.buffer, color: 'x', isDeferred: false, kind: 'buffer' }],
  }
  on('session.usage', () => ({
    value: {
      startedAt: NOW,
      context: { tokens: context, window, breakdown },
      rateLimits: [five(25), week(35)],
      promptCache: { isWarm: !setup.isCold, ttl: '1h', expiresAt: NOW + 3_600_000 },
    },
  }))
  on('tool.describe', (_: any, e: any) => ({ description: e.description }))
  on('session.compact', (_: any, e: any) => {
    log.compacted += 1
    log.instructions = e.instructions ?? ''
    return { messages: [{ role: 'user', text: 'summary', content: [], toolUses: [], toolResults: [] }] as any, tokensBefore: context, tokensAfter: 60_000, usage: usage(context, 0, 3000) }
  })
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await $.session.measure({
    context: { tokens: context, window },
    rateLimits: [five(25), week(35)],
    promptCache: { isWarm: true, ttl: '1h', expiresAt: NOW + 3_600_000 },
    changed: ['context'],
  })
  return log
}
const PROMPT = { text: 'next task', wait: false, origin: { kind: 'human' } } as any
const ask = ($: any, tool: string) =>
  $.tool.describe({ tool, description: 'x', provider: { plugin: 'engine', tier: 'core' } } as any)

test('a long conversation compacts in a quiet moment, with the keep list', async ($, on) => {
  const log = await begin($, on, 180_000)
  await log.clock.advance(3 * MINUTE)
  expect(log.compacted).toBe(0)
  await log.clock.advance(2 * MINUTE)
  expect(log.compacted).toBe(1)
  expect(log.instructions).toContain('Keep verbatim')
})

test('a new prompt calls the compaction off', async ($, on) => {
  const log = await begin($, on, 180_000)
  await log.clock.advance(3 * MINUTE)
  await $.prompt.submit(PROMPT)
  await log.clock.advance(30 * MINUTE)
  expect(log.compacted).toBe(0)
})

test('a medium conversation waits until its cache is about to expire', async ($, on) => {
  const log = await begin($, on, 130_000)
  await log.clock.advance(50 * MINUTE)
  expect(log.compacted).toBe(0)
  await log.clock.advance(6 * MINUTE)
  expect(log.compacted).toBe(1)
})

test('a short conversation is left alone', async ($, on) => {
  const log = await begin($, on, 90_000)
  await log.clock.advance(120 * MINUTE)
  expect(log.compacted).toBe(0)
})

test('a 200k window compacts earlier, before the engine would', async ($, on) => {
  const log = await begin($, on, 115_000, { window: 200_000 })
  await log.clock.advance(5 * MINUTE)
  expect(log.compacted).toBe(1)
})

test('a smaller compaction window from settings is read from the breakdown', async ($, on) => {
  const log = await begin($, on, 100_000, { breakdown: { rawMaxTokens: 150_000, buffer: 20_000 } })
  // trigger 130k: balanced boundary 84.5k, so 100k counts as long
  await log.clock.advance(5 * MINUTE)
  expect(log.compacted).toBe(1)
})

test('a cache gone cold is not paid for', async ($, on) => {
  const log = await begin($, on, 180_000, { isCold: true })
  await log.clock.advance(10 * MINUTE)
  expect(log.compacted).toBe(0)
})

test('off changes nothing', async ($, on) => {
  const log = await begin($, on, 300_000, { store: { mode: 'off' } })
  await log.clock.advance(120 * MINUTE)
  expect(log.compacted).toBe(0)
  expect((await ask($, 'ReportFindings')).isDeferred).toBe(undefined)
})

test('rare tools load on demand, core tools stay', async ($, on) => {
  await begin($, on, 0)
  expect((await ask($, 'ReportFindings')).isDeferred).toBe(true)
  expect((await ask($, 'Read')).isDeferred).toBe(undefined)
})

test('without ToolSearch every tool stays loaded', async ($, on) => {
  await begin($, on, 0, { names: ['Bash', 'Read', 'PowerShell'] })
  expect((await ask($, 'ReportFindings')).isDeferred).toBe(undefined)
})

test('PowerShell stays loaded where it is the only shell', async ($, on) => {
  await begin($, on, 0, { names: ['ToolSearch', 'Read', 'PowerShell'] })
  expect((await ask($, 'PowerShell')).isDeferred).toBe(undefined)
  expect((await ask($, 'ReportFindings')).isDeferred).toBe(true)
})

test('a habitual tool stays loaded', async ($, on) => {
  await begin($, on, 0, { store: { habits: { sessions: 10, used: { PowerShell: 8 } } } })
  expect((await ask($, 'PowerShell')).isDeferred).toBe(undefined)
})

test('claude-lock sets the mode and baseline through its state folder', { options: { stateDir: STATE } }, async ($, on) => {
  const files: Record<string, string> = { [`${STATE}/tokens.json`]: JSON.stringify({ mode: 'off', baseline: 200_000 }) }
  const log = await begin($, on, 300_000, { files })
  await log.clock.advance(30 * MINUTE)
  expect(log.compacted).toBe(0)
  files[`${STATE}/tokens.json`] = JSON.stringify({ mode: 'saver', baseline: 200_000 })
  await $.prompt.submit(PROMPT)
  await $.session.measure({
    context: { tokens: 300_000, window: 1_000_000 },
    rateLimits: [five(25), week(35)],
    promptCache: { isWarm: true, ttl: '1h', expiresAt: NOW + 3_600_000 },
    changed: ['context'],
  })
  await log.clock.advance(5 * MINUTE)
  expect(log.compacted).toBe(1)
  const shown = JSON.parse(files[`${STATE}/tokens-live.json`]!)
  expect(shown.mode).toBe('saver')
  expect(shown.totals.compactions).toBe(1)
  expect(shown.limits.length).toBe(2)
})

test('a mode pressed in the pane reaches claude-lock', { options: { stateDir: STATE } }, async ($, on) => {
  const files: Record<string, string> = { [`${STATE}/tokens.json`]: JSON.stringify({ mode: 'auto', baseline: 150_000 }) }
  await begin($, on, 120_000, { files })
  const pane = await $.ui.mount({
    plugin: 'tokenban', component: 'Pane', requestId: 'tokenban', surface: 'terminal',
    props: { title: 'x', isFocused: false, bodyColumns: 40, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
  } as any)
  expect(await pane.find({ type: 'Text', text: /Before the token saver/ })).toBeDefined()
  await pane.press({ key: 'mode-quality' })
  expect(JSON.parse(files[`${STATE}/tokens.json`]!)).toEqual({ mode: 'quality', baseline: 150_000 })
  await pane.unmount()
})

test('the band and the pane draw on every surface, and a mode press is kept', async ($, on) => {
  await begin($, on, 120_000)
  for (const surface of ['desktop', 'terminal', 'mobile', 'vscode'] as const) {
    const band = await $.ui.mount({
      plugin: 'tokenban', component: 'AbovePrompt', requestId: 'band', surface,
      props: { hasSurvey: false, isCollapsed: false },
    } as any)
    expect(await band.find({ type: 'Text', text: /week 35%/ })).toBeDefined()
    await band.unmount()
    const pane = await $.ui.mount({
      plugin: 'tokenban', component: 'Pane', requestId: 'tokenban', surface,
      props: { title: 'x', isFocused: false, bodyColumns: 40, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
    } as any)
    expect(await pane.find({ type: 'Text', text: /Weekly limit/ })).toBeDefined()
    expect(await pane.find({ type: 'Text', text: /Before the token saver/ })).toBe(undefined)
    await pane.press({ key: 'mode-saver' })
    expect(await pane.find({ type: 'Text', text: /Mode: Saver/ })).toBeDefined()
    await pane.unmount()
  }
})
