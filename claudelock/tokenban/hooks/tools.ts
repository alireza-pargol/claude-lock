// Definitions sent with every request that most conversations never use, with
// their size in characters as measured in a real session. They stay available:
// Claude loads one through ToolSearch when it needs it. A name a surface does
// not have is simply never seen (the Claude_Browser, visualize and ccd tools
// exist only in the desktop app). Not listed, so left loaded: the core tools,
// the task list and the page readers.
export const ON_DEMAND: Readonly<Record<string, number>> = {
  PowerShell: 18720,
  ScheduleWakeup: 7718,
  SuggestPluginInstall: 3858,
  ListAgents: 3516,
  ReportFindings: 3282,
  SearchPlugins: 3208,
  SuggestSkills: 2596,
  'mcp__claude-artifacts__publish_files': 7420,
  'mcp__claude-artifacts__edit_version': 4975,
  'mcp__claude-artifacts__publish_version': 4958,
  'mcp__claude-artifacts__read_artifact': 3686,
  'mcp__claude-artifacts__list_artifacts': 2883,
  'mcp__claude-artifacts__guide': 2281,
  'mcp__claude-artifacts__get_artifact': 1281,
  mcp__Claude_Browser__computer: 6906,
  mcp__Claude_Browser__preview_start: 3776,
  mcp__Claude_Browser__browser_batch: 3522,
  mcp__Claude_Browser__resize_window: 3091,
  mcp__Claude_Browser__navigate: 1822,
  mcp__Claude_Browser__tabs_context: 1507,
  mcp__Claude_Browser__form_input: 1336,
  mcp__Claude_Browser__javascript_tool: 1299,
  mcp__Claude_Browser__preview_logs: 1203,
  mcp__Claude_Browser__find: 1060,
  mcp__Claude_Browser__tabs_select: 1059,
  mcp__Claude_Browser__tabs_create: 997,
  mcp__Claude_Browser__read_network_requests: 963,
  mcp__Claude_Browser__read_console_messages: 874,
  mcp__Claude_Browser__request_access: 796,
  mcp__Claude_Browser__tabs_close: 611,
  mcp__Claude_Browser__preview_list: 495,
  mcp__Claude_Browser__preview_stop: 481,
  mcp__visualize__show_widget: 2562,
  mcp__visualize__read_me: 1538,
  mcp__terminal__read_terminal: 1989,
  mcp__ccd_session__dismiss_task: 1659,
  mcp__ccd_session__hand_off_to_session: 1630,
  mcp__ccd_session__read_widget_context: 855,
}

// Measured: two tools of 22,002 characters took 4,903 tokens off a request.
export const CHARS_PER_TOKEN = 4.5

export type Habits = { sessions: number; used: Record<string, number> }

/** A tool used in most recent sessions is worth keeping loaded. */
export function isHabit(tool: string, habits: Habits): boolean {
  return habits.sessions >= 10 && (habits.used[tool] ?? 0) / habits.sessions >= 0.6
}

/**
 * Whether a tool may wait behind ToolSearch in this session: only when the
 * session has ToolSearch, and never the only shell (PowerShell where Bash is
 * missing).
 */
export function mayDefer(tool: string, names: ReadonlySet<string>): boolean {
  if (!(tool in ON_DEMAND) || !names.has('ToolSearch')) return false
  return tool !== 'PowerShell' || names.has('Bash')
}

export function deferredTokens(tools: Iterable<string>): number {
  let chars = 0
  for (const tool of tools) chars += ON_DEMAND[tool] ?? 0
  return Math.round(chars / CHARS_PER_TOKEN)
}
